"""The facet locks: one ``flock`` guards environments, another serializes runs.

``<home>/state/lock`` protects environments from being removed under a run:
every run holds it shared, and removing, cleaning, pulling or updating takes
it exclusively. ``<home>/state/run.lock`` serializes heavy (``exclusive``)
work: only a non-dry run of an ``exclusive`` package takes it exclusively,
so light runs and dry runs start without waiting. ``<home>/state/install.lock``
serializes first-time installs: a pull of a package with no environment yet,
and the model fetch of that same install. ``hold_install`` takes ``state/lock``
shared and ``install.lock`` exclusively, so an install never waits behind a
render, and a render never waits behind an install it does not use. A
rebuild of an installed, stale environment still takes ``state/lock``
exclusively, because a running job may be using that folder. The kernel
releases a ``flock`` when its process dies, so a crash never leaves a lock
stuck.

Each lock file is opened ``O_CREAT | O_RDWR`` and never truncated by a
waiter. A facet of the previous version shares ``state/lock`` during an
upgrade: it only knows that file, and every new run still holds it, so an
old remove can never delete an environment a new run is using.
"""

from __future__ import annotations

import contextlib
import fcntl
import logging
import os
import sys
import time
from collections.abc import Iterator
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal

from facetmedia.contract import FacetError
from facetmedia.home import Home, atomic_write_json, read_json
from facetmedia.progress import verbose

LockMode = Literal["exclusive", "shared"]
logger: Final[logging.Logger] = logging.getLogger("facetmedia")

#: How long a waiter sleeps between two non-blocking attempts.
POLL_S = 0.5


@dataclass(frozen=True)
class _LockFile:
    """One lock: its ``flock`` path, its holder-info path, and a fallback.

    The fallback names a live holder when this lock's own info file does
    not: a waiter on ``state/lock`` names the exclusive run in
    ``run.lock.json`` when no exclusive ``state/lock`` holder wrote one.
    """

    path: Path
    info: Path
    fallback: Path | None = None


@contextlib.contextmanager
def hold(
    mode: LockMode,
    purpose: str,
    wait: bool = True,
    timeout_s: float = 3600.0,
) -> Iterator[None]:
    """Hold ``<home>/state/lock`` for the duration of the ``with`` block.

    ``exclusive`` serializes heavy work; ``shared`` lets light runs overlap.
    With ``wait=False`` a busy lock fails at once with ``lock_busy``; otherwise
    the caller waits at most ``timeout_s`` seconds, polling every ``POLL_S``.
    """
    home = Home.from_env()
    spec = _LockFile(home.lock_file, home.lock_json, home.run_lock_json)
    with _hold_file(spec, mode, purpose, wait, _deadline(timeout_s)):
        yield


@contextlib.contextmanager
def hold_install(
    purpose: str,
    wait: bool = True,
    timeout_s: float = 3600.0,
) -> Iterator[None]:
    """Hold ``state/lock`` shared and ``state/install.lock`` exclusively.

    Only a first-time install or model fetch takes this: nothing a running
    job uses is touched, so the install need not wait for renders. The
    caller re-checks, under the lock, whether a concurrent installer already
    did the work. One shared deadline bounds both waits together.
    """
    home = Home.from_env()
    deadline = _deadline(timeout_s)
    state = _LockFile(home.lock_file, home.lock_json, home.run_lock_json)
    install = _LockFile(home.install_lock_file, home.install_lock_json)
    with ExitStack() as stack:
        stack.enter_context(_hold_file(state, "shared", purpose, wait, deadline))
        stack.enter_context(_hold_file(install, "exclusive", purpose, wait, deadline))
        yield


@contextlib.contextmanager
def hold_run(
    purpose: str,
    exclusive: bool,
    wait: bool = True,
    timeout_s: float = 3600.0,
) -> Iterator[None]:
    """Hold what one run needs: ``run.lock`` for exclusive runs, ``state/lock`` always.

    An exclusive, non-dry run takes ``run.lock`` exclusively first, so two
    exclusive runs never overlap while light runs and dry runs proceed. Then
    the run takes ``state/lock`` shared, so nothing can remove, update or
    clean the environment it is using. One shared deadline bounds both waits.
    """
    home = Home.from_env()
    deadline = _deadline(timeout_s)
    run = _LockFile(home.run_lock_file, home.run_lock_json)
    state = _LockFile(home.lock_file, home.lock_json, home.run_lock_json)
    with ExitStack() as stack:
        if exclusive:
            stack.enter_context(_hold_file(run, "exclusive", purpose, wait, deadline))
        stack.enter_context(_hold_file(state, "shared", purpose, wait, deadline))
        yield


def _deadline(timeout_s: float) -> float:
    """The monotonic instant one wait — across both locks — must end by."""
    return time.monotonic() + timeout_s


@contextlib.contextmanager
def _hold_file(
    spec: _LockFile,
    mode: LockMode,
    purpose: str,
    wait: bool,
    deadline: float,
) -> Iterator[None]:
    """Open ``spec``'s lock file, hold it in ``mode``, and release it after."""
    fd = os.open(spec.path, os.O_CREAT | os.O_RDWR, 0o600)
    acquired = False
    try:
        _acquire(fd, spec, mode, purpose, wait, deadline)
        acquired = True
        yield
    finally:
        if acquired:
            _release(fd, spec, mode)
        else:
            os.close(fd)


def _acquire(
    fd: int,
    spec: _LockFile,
    mode: LockMode,
    purpose: str,
    wait: bool,
    deadline: float,
) -> None:
    """Poll ``flock`` until it is taken, the caller gives up, or time runs out."""
    operation = fcntl.LOCK_EX if mode == "exclusive" else fcntl.LOCK_SH
    announced = False
    while True:
        try:
            fcntl.flock(fd, operation | fcntl.LOCK_NB)
            break
        except BlockingIOError:
            if not wait or time.monotonic() >= deadline:
                raise _busy_error(spec) from None
            if not announced:
                _announce_wait(spec)
                announced = True
            time.sleep(POLL_S)
    if mode == "exclusive":
        _write_holder(spec, purpose)


def _release(fd: int, spec: _LockFile, mode: LockMode) -> None:
    """Drop the lock: an exclusive holder removes its info file first."""
    try:
        if mode == "exclusive":
            with contextlib.suppress(OSError):
                os.unlink(spec.info)
        fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _write_holder(spec: _LockFile, purpose: str) -> None:
    """Record who holds the lock exclusively, atomically."""
    atomic_write_json(
        spec.info,
        {
            "mode": "exclusive",
            "pid": os.getpid(),
            "purpose": purpose,
            "since": _now(),
        },
    )


def holder_info(home: Home, info_path: Path | str | None = None) -> tuple[str | None, str | None]:
    """``(live holder text, stale note)`` from one info file; each may be ``None``.

    Only the ``flock`` decides who holds the lock; this names the holder when
    the file is truthful and reports — never removes — stale information.
    Defaults to ``state/lock.json``.
    """
    return _read_holder(home.lock_json if info_path is None else Path(info_path))


def _read_holder(info: Path) -> tuple[str | None, str | None]:
    """``(live holder text, stale note)`` from ``info``; never removes anything."""
    try:
        found = read_json(info, None)
    except FacetError as exc:
        return None, f"stale info: {info.name} is unreadable ({exc.message})"
    if not isinstance(found, dict):
        return None, None
    pid = found.get("pid")
    if type(pid) is int and _pid_alive(pid):
        since = found.get("since", "unknown time")
        purpose = found.get("purpose", "unknown purpose")
        return f"pid {pid} since {since}: {purpose}", None
    return None, f"stale info: {info.name} records pid {pid}, which is not alive"


def _busy_holder(spec: _LockFile) -> tuple[str | None, str | None]:
    """The live holder blocking ``spec``, falling back to the run lock's.

    The fallback's live holder is used only when ``spec``'s own info file
    names none: an exclusive run holds ``state/lock`` shared without writing
    ``lock.json``, so a waiter names it through ``run.lock.json`` instead.
    """
    holder, stale = _read_holder(spec.info)
    if holder is not None:
        return holder, None
    if spec.fallback is not None:
        fallback_holder, fallback_stale = _read_holder(spec.fallback)
        if fallback_holder is not None:
            return fallback_holder, None
        return None, stale or fallback_stale
    return None, stale


def _announce_wait(spec: _LockFile) -> None:
    """Record the one waiting line, and show it before any progress line."""
    holder, stale = _busy_holder(spec)
    if holder is not None:
        message = f"waiting for the facet lock, held by {holder}"
    elif stale is not None:
        message = f"waiting for the facet lock ({stale}, the flock is the truth)"
    else:
        message = "waiting for the facet lock, held by another process"
    logger.info("%s", message)
    if verbose():
        print(message, file=sys.stderr)


def _busy_error(spec: _LockFile) -> FacetError:
    """The ``lock_busy`` failure, naming the holder when an info file knows it."""
    holder, stale = _busy_holder(spec)
    if holder is not None:
        return FacetError(
            "lock_busy",
            f"the facet lock is busy, held by {holder}",
            details={"holder": holder},
        )
    note = stale if stale is not None else "held by another process"
    return FacetError("lock_busy", f"the facet lock is busy, {note}")


def probe_state(home: Home) -> tuple[bool, str, str]:
    """The doctor's lock check as ``(ok, detail, fix)``; never removes anything.

    A busy ``state/lock`` names its live holder; a free one with a leftover
    info file is stale. Otherwise the ``run.lock`` says the same, and a free
    pair is simply free.
    """
    state = _LockFile(home.lock_file, home.lock_json, home.run_lock_json)
    busy = _probe_busy(state)
    if busy is not None:
        return busy
    free = _free_info(home.lock_json, "state/lock.json")
    if free is not None:
        return free
    run = _LockFile(home.run_lock_file, home.run_lock_json)
    busy = _probe_busy(run)
    if busy is not None:
        return busy
    free = _free_info(home.run_lock_json, "state/run.lock.json")
    if free is not None:
        return free
    return True, "free", ""


def _free_info(info: Path, label: str) -> tuple[bool, str, str] | None:
    """The ``(ok, detail, fix)`` when a free lock's info file is leftover, else ``None``."""
    holder, stale = _read_holder(info)
    if holder is not None:
        return False, f"free, but {label} still names {holder}", f"remove {info}"
    if stale is not None:
        return False, f"free, but {stale}", f"remove {info}"
    return None


def _probe_busy(spec: _LockFile) -> tuple[bool, str, str] | None:
    """The ``(ok, detail, fix)`` when ``spec``'s lock is held, else ``None``."""
    fd = os.open(spec.path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            holder, stale = _busy_holder(spec)
            if holder is not None:
                return True, f"held by {holder}", ""
            note = stale or "held by another process"
            return True, f"busy: {note}; the flock is the truth", ""
        fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)
    return None


def _pid_alive(pid: int) -> bool:
    """Whether ``pid`` names a living process; signal 0 probes without sending."""
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _now() -> str:
    """A UTC timestamp for an info file's ``since`` field."""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
