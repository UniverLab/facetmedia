"""Start a package runner verb and leave it running.

This mirrors :func:`facetmedia.runner.call` without the wait: the same
renewals handoff, request file, argv and environment, but the process is
returned as a :class:`ToolProcess` instead of being waited on. It exists
so the gallery can start a package's ``serve`` verb and poll its own
health endpoint. ``runner.py`` itself is never edited.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import signal
import subprocess
import threading
import time
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from facetmedia import renewals, runner, secrets
from facetmedia.contract import FacetError

__all__ = ["ToolProcess", "start"]

logger: Final[logging.Logger] = logging.getLogger("facetmedia")


@dataclass
class ToolProcess:
    """A running verb: its process, its reader and its renewals handoff."""

    process: subprocess.Popen[str]
    reader: threading.Thread
    tail: deque[str] = field(default_factory=lambda: deque(maxlen=runner.TAIL_LINES))
    values: tuple[str, ...] = ()
    inv: runner.Invocation | None = None
    renewals_dir: Path | None = None
    renewals_path: Path | None = None
    result_path: Path | None = None

    def poll(self) -> int | None:
        """The process exit code, or ``None`` while it still runs."""
        return self.process.poll()

    def lines(self) -> str:
        """The masked tail of what the process printed so far."""
        return secrets.mask("".join(self.tail), self.values)

    def stop(self) -> str:
        """Kill the process group, keep renewals, return the masked output."""
        _kill_group(self.process)
        self.reader.join(timeout=runner.KILL_GRACE_S)
        output = self.lines()
        if self.renewals_dir is not None and self.renewals_path is not None:
            _finish_renewals(self)
        return output


def start(inv: runner.Invocation, verb: str, request: Mapping[str, object]) -> ToolProcess:
    """Start ``verb`` with ``request`` and return without waiting for it."""
    renewals_dir, renewals_path = renewals.create(inv.home, inv.run_id, verb)
    request_copy = dict(request)
    request_copy["renewals_file"] = str(renewals_path)
    request_copy["package"] = inv.package.name
    input_path = inv.temp_dir / runner.REQUEST_NAME
    result_path = inv.temp_dir / runner.RESULT_NAME
    inv.temp_dir.mkdir(parents=True, exist_ok=True)
    input_path.write_text(json.dumps(request_copy, ensure_ascii=False, indent=2), encoding="utf-8")
    result_path.unlink(missing_ok=True)
    argv = runner.build_argv(inv.package, inv.home, inv.env_dir, verb, input_path, result_path)
    env_vars = runner.runner_env(inv.home, inv.package)
    logger.info("runner %s (tool): %s", verb, " ".join(argv))
    tail: deque[str] = deque(maxlen=runner.TAIL_LINES)
    values = secrets.mask_values(inv.home, inv.package)
    try:
        process = subprocess.Popen(
            argv,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env_vars,
            start_new_session=True,
        )
    except OSError as exc:
        renewals.cleanup(renewals_dir)
        raise _start_error(inv, exc) from exc
    if process.stdout is None:
        raise RuntimeError("runner stdout pipe is missing")
    reader = threading.Thread(
        target=runner._stream,
        args=(process.stdout, tail, values, inv.allow_open),
        daemon=True,
    )
    reader.start()
    return ToolProcess(process, reader, tail, values, inv, renewals_dir, renewals_path, result_path)


def _start_error(inv: runner.Invocation, exc: OSError) -> Exception:
    """The startup failure as a contract error naming the package."""
    return FacetError(
        "runner_failed",
        f"cannot start the runner: {exc}",
        details={"package": inv.package.name, "temp": str(inv.temp_dir)},
    )


def _finish_renewals(tool: ToolProcess) -> None:
    """Store the verb's renewed secrets, scrub them, clean the directory."""
    if tool.renewals_dir is None or tool.renewals_path is None or tool.inv is None:
        raise RuntimeError("tool renewals context is missing")
    try:
        values = renewals.parse(tool.renewals_path)
        extra = tuple(values.values())
        try:
            _stored, _skipped = renewals.store(tool.inv.home, tool.inv.package, values)
        except FacetError as exc:
            logger.warning("lost renewal for %s: %s", tool.inv.package.name, exc)
        renewals.scrub(tool.inv.run_id, extra)
    finally:
        renewals.cleanup(tool.renewals_dir)


def _kill_group(process: subprocess.Popen[str]) -> None:
    """SIGTERM the process group, SIGKILL it after the grace period."""
    with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
        os.killpg(process.pid, signal.SIGTERM)
    deadline = time.monotonic() + runner.KILL_GRACE_S
    while _group_alive(process.pid) and time.monotonic() < deadline:
        time.sleep(runner.POLL_S)
    with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
        os.killpg(process.pid, signal.SIGKILL)
    with contextlib.suppress(subprocess.TimeoutExpired, OSError):
        process.wait(timeout=runner.KILL_GRACE_S)


def _group_alive(pgid: int) -> bool:
    """Whether the process group still answers a signal."""
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True
