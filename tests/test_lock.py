"""Two-process tests for the facet locks (``state/lock`` and ``state/run.lock``)."""

from __future__ import annotations

import json
import multiprocessing as mp
import os
import shutil
import time
import types
from argparse import Namespace
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from facetmedia import run as run_module
from facetmedia.cli import _lock_params, build_parser, main
from facetmedia.contract import FacetError
from facetmedia.home import Home, atomic_write_json
from facetmedia.lock import POLL_S, hold, hold_run
from tests.conftest import link_python

CTX = mp.get_context("spawn")
JOIN_S = 30.0
EXIT_USAGE = 2

# One real sleep of POLL_S (0.5 s) separates every non-blocking retry.
SHORT_WAIT_S = 0.7

LOCKING_VERBS = [
    ["update"],
    ["pull", "echo"],
    ["run", "echo.text", "piece.toml"],
    ["remove", "echo"],
    ["clean"],
    ["license", "accept", "termsy-weights"],
    ["secret", "set", "poster", "app-password"],
    ["secret", "rm", "poster", "app-password"],
    ["auth", "poster"],
]

LIGHT_VERBS = [
    ["list"],
    ["describe"],
    # `check` takes no lock flags: without an asset it takes no lock at all,
    # and with one it holds the lock itself with the default wait.
    ["check", "echo.text"],
    ["preview"],
    ["license", "list"],
    ["secret", "list"],
]

HolderStart = Callable[[str, str], tuple[mp.Process, Any]]


def _noop() -> None:
    pass


def _hold_exclusive(purpose: str, ready: Any, release: Any) -> None:
    _run_holder("exclusive", purpose, ready, release)


def _hold_shared(purpose: str, ready: Any, release: Any) -> None:
    _run_holder("shared", purpose, ready, release)


def _run_holder(mode: str, purpose: str, ready: Any, release: Any) -> None:
    """Hold the lock in a child process until the parent releases it."""
    try:
        with hold(mode, purpose, wait=True, timeout_s=JOIN_S):
            ready.put(("held", os.getpid()))
            release.wait(JOIN_S)
    except FacetError as exc:
        ready.put(("busy", exc.code))


def _dead_pid() -> int:
    """A pid that has exited and been reaped, so ``os.kill`` finds it gone."""
    proc = CTX.Process(target=_noop)
    proc.start()
    pid = proc.pid
    proc.join(timeout=JOIN_S)
    assert pid is not None
    assert not proc.is_alive()
    return pid


@pytest.fixture
def holder_factory() -> Iterator[HolderStart]:
    """Start exclusive/shared holders in real child processes; clean them up."""
    started: list[tuple[mp.Process, Any]] = []

    def start(mode: str, purpose: str) -> tuple[mp.Process, Any]:
        ready: Any = CTX.Queue()
        release: Any = CTX.Event()
        target = _hold_exclusive if mode == "exclusive" else _hold_shared
        proc = CTX.Process(target=target, args=(purpose, ready, release), daemon=True)
        proc.start()
        started.append((proc, release))
        status, pid = ready.get(timeout=JOIN_S)
        assert status == "held", f"holder process {pid} could not take the lock"
        return proc, release

    yield start

    for proc, release in started:
        if proc.is_alive():
            # Never set() an event whose child is dead: a child SIGKILLed while
            # sleeping on wait() cannot answer notify_all, and set() would hang.
            release.set()
        proc.join(timeout=JOIN_S)
        if proc.is_alive():
            proc.kill()
            proc.join(timeout=JOIN_S)


def test_exclusive_blocks_exclusive(
    holder_factory: HolderStart, capsys: pytest.CaptureFixture[str]
) -> None:
    proc, release = holder_factory("exclusive", "installing kokoro")
    info = json.loads(Home.from_env().lock_json.read_text(encoding="utf-8"))
    assert info == {
        "mode": "exclusive",
        "pid": proc.pid,
        "purpose": "installing kokoro",
        "since": info["since"],
    }
    started = time.monotonic()
    with (
        pytest.raises(FacetError) as exc_info,
        hold("exclusive", "clean", wait=True, timeout_s=SHORT_WAIT_S),
    ):
        pass
    waited = time.monotonic() - started
    assert exc_info.value.code == "lock_busy"
    assert waited >= POLL_S, "the waiter did not poll; it grabbed the lock at once"
    err = capsys.readouterr().err
    assert f"waiting for the facet lock, held by pid {proc.pid} since " in err
    assert "installing kokoro" in err
    assert err.count("waiting for the facet lock") == 1, "the waiting line prints once"
    release.set()
    with hold("exclusive", "clean", wait=True, timeout_s=JOIN_S):
        pass  # free again now that the holder released


def test_exclusive_blocks_shared(holder_factory: HolderStart) -> None:
    _proc, release = holder_factory("exclusive", "removing an environment")
    with (
        pytest.raises(FacetError) as exc_info,
        hold("shared", "run", wait=True, timeout_s=SHORT_WAIT_S),
    ):
        pass
    assert exc_info.value.code == "lock_busy"
    release.set()
    with hold("shared", "run", wait=True, timeout_s=JOIN_S):
        pass


def test_shared_allows_shared(holder_factory: HolderStart) -> None:
    _proc, _release = holder_factory("shared", "light run")
    with hold("shared", "another light run", wait=False, timeout_s=0.0):
        assert not Home.from_env().lock_json.exists(), "shared holders write no lock.json"


def test_no_wait_fails_at_once_naming_the_holder(holder_factory: HolderStart) -> None:
    proc, _release = holder_factory("exclusive", "installing kokoro")
    started = time.monotonic()
    with (
        pytest.raises(FacetError) as exc_info,
        hold("exclusive", "clean", wait=False, timeout_s=3600.0),
    ):
        pass
    assert time.monotonic() - started < 1.0, "--no-wait must not sit out the timeout"
    assert exc_info.value.code == "lock_busy"
    assert "installing kokoro" in exc_info.value.message
    assert str(proc.pid) in exc_info.value.message


def test_sigkill_of_the_holder_frees_the_lock(holder_factory: HolderStart) -> None:
    proc, _release = holder_factory("exclusive", "stuck heavy job")
    proc.kill()  # SIGKILL: the holder's cleanup never runs
    proc.join(timeout=JOIN_S)
    assert not proc.is_alive()
    with hold("exclusive", "after the crash", wait=False, timeout_s=0.0):
        pass  # the kernel dropped the dead process's flock
    assert not Home.from_env().lock_json.exists(), "the new holder cleaned up"


def test_stale_lock_json_is_reported_and_ignored(
    holder_factory: HolderStart, capsys: pytest.CaptureFixture[str]
) -> None:
    home = Home.from_env()
    stale = {
        "mode": "exclusive",
        "pid": _dead_pid(),
        "purpose": "ghost job",
        "since": "2020-01-01T00:00:00Z",
    }
    atomic_write_json(home.lock_json, stale)
    # The flock itself is the truth: a free lock with a stale file does not block.
    with hold("exclusive", "real work", wait=False, timeout_s=0.0):
        pass
    assert not home.lock_json.exists()
    # While a lock really is held, the stale file is reported, not trusted.
    atomic_write_json(home.lock_json, stale)
    _proc, release = holder_factory("shared", "light run")
    with (
        pytest.raises(FacetError) as exc_info,
        hold("exclusive", "blocked", wait=True, timeout_s=SHORT_WAIT_S),
    ):
        pass
    assert exc_info.value.code == "lock_busy"
    err = capsys.readouterr().err
    assert "waiting for the facet lock" in err
    assert "stale info" in err
    assert str(stale["pid"]) in err
    release.set()


def test_corrupt_lock_json_does_not_block(
    holder_factory: HolderStart, capsys: pytest.CaptureFixture[str]
) -> None:
    home = Home.from_env()
    # Free lock with a corrupt file: the flock is the truth, acquire works.
    home.lock_json.write_text("{not json", encoding="utf-8")
    with hold("exclusive", "real work", wait=False, timeout_s=0.0):
        pass
    assert not home.lock_json.exists()
    # Held lock with a corrupt file: the waiter still reports lock_busy,
    # never an internal error from the unreadable file.
    _proc, release = holder_factory("exclusive", "installing kokoro")
    home.lock_json.write_text("{not json", encoding="utf-8")
    with (
        pytest.raises(FacetError) as exc_info,
        hold("exclusive", "blocked", wait=False, timeout_s=0.0),
    ):
        pass
    assert exc_info.value.code == "lock_busy"
    with (
        pytest.raises(FacetError),
        hold("exclusive", "blocked", wait=True, timeout_s=SHORT_WAIT_S),
    ):
        pass
    err = capsys.readouterr().err
    assert "waiting for the facet lock" in err
    release.set()


@pytest.mark.parametrize("argv", LOCKING_VERBS, ids=" ".join)
def test_locking_verbs_take_the_lock_flags(argv: list[str]) -> None:
    assert _lock_params(build_parser().parse_args([*argv, "--no-wait"])) == (False, 3600.0)
    assert _lock_params(build_parser().parse_args([*argv, "--wait-timeout", "5"])) == (True, 5.0)


def test_lock_flags_default_to_waiting_an_hour() -> None:
    assert _lock_params(build_parser().parse_args(["pull", "echo"])) == (True, 3600.0)


@pytest.mark.parametrize("argv", LIGHT_VERBS, ids=" ".join)
def test_light_verbs_reject_the_lock_flags(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        build_parser().parse_args([*argv, "--no-wait"])
    assert exit_info.value.code == EXIT_USAGE


# --- two locks: ``state/lock`` guards environments, ``state/run.lock`` serializes exclusive runs.

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "registry"
OUTWARD_FIXTURES = Path(__file__).resolve().parent / "fixtures" / "outward-registry"
#: How long the overlap probe holds its exclusive run.
HOLD_S = 2.0
#: ``lock_busy`` leaves the shell with this exit code.
EXIT_LOCK_BUSY = 6

RunHolderStart = Callable[[str, bool, bool], tuple[mp.Process, Any]]


def _hold_run(purpose: str, exclusive: bool, ephemeral: bool, ready: Any, release: Any) -> None:
    """Hold the run locks in a child until the parent releases them."""
    try:
        with hold_run(purpose, exclusive, ephemeral, wait=True, timeout_s=JOIN_S):
            ready.put(("held", os.getpid()))
            release.wait(JOIN_S * 6)
    except FacetError as exc:
        ready.put(("busy", exc.code))


def _hold_run_briefly(
    purpose: str, exclusive: bool, ephemeral: bool, ready: Any, hold_s: float
) -> None:
    """Hold the run locks for ``hold_s`` seconds, then exit and free them."""
    with hold_run(purpose, exclusive, ephemeral, wait=True, timeout_s=JOIN_S):
        ready.put(("held", os.getpid()))
        time.sleep(hold_s)


@pytest.fixture
def run_holder() -> Iterator[RunHolderStart]:
    """Start run-lock holders in real child processes; clean them up."""
    started: list[tuple[mp.Process, Any]] = []

    def start(purpose: str, exclusive: bool, ephemeral: bool) -> tuple[mp.Process, Any]:
        ready: Any = CTX.Queue()
        release: Any = CTX.Event()
        proc = CTX.Process(
            target=_hold_run, args=(purpose, exclusive, ephemeral, ready, release), daemon=True
        )
        proc.start()
        started.append((proc, release))
        status, pid = ready.get(timeout=JOIN_S)
        assert status == "held", f"holder process {pid} could not take the run locks"
        return proc, release

    yield start

    for proc, release in started:
        if proc.is_alive():
            # Never set() an event whose child is dead: a SIGKILLed child
            # cannot answer notify_all, and set() would hang.
            release.set()
        proc.join(timeout=JOIN_S)
        if proc.is_alive():
            proc.kill()
            proc.join(timeout=JOIN_S)


@pytest.fixture(scope="module")
def echo_seed(
    tmp_path_factory: pytest.TempPathFactory,
    shared_python: Path,
    request: pytest.FixtureRequest,
) -> Iterator[Path]:
    """One home with echo installed; shared by the CLI concurrency tests."""
    root = tmp_path_factory.mktemp("facet-home-echo-seed")
    link_python(root, shared_python)
    previous = {name: os.environ.get(name) for name in ("FACET_HOME", "FACET_REGISTRY")}
    os.environ["FACET_HOME"] = str(root)
    os.environ["FACET_REGISTRY"] = str(FIXTURES)
    try:
        assert main(["pull", "echo", "--json"]) == 0
    finally:
        for name, value in previous.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
    yield root
    if request.session.testsfailed == 0:
        shutil.rmtree(root, ignore_errors=True)


@pytest.fixture(scope="module")
def outward_seed(
    tmp_path_factory: pytest.TempPathFactory,
    shared_python: Path,
    request: pytest.FixtureRequest,
) -> Iterator[Path]:
    """One home with bluesky installed; shared by the dry-run concurrency test."""
    root = tmp_path_factory.mktemp("facet-home-outward-seed")
    link_python(root, shared_python)
    previous = {name: os.environ.get(name) for name in ("FACET_HOME", "FACET_REGISTRY")}
    os.environ["FACET_HOME"] = str(root)
    os.environ["FACET_REGISTRY"] = str(OUTWARD_FIXTURES)
    try:
        assert main(["pull", "bluesky", "--json"]) == 0
    finally:
        for name, value in previous.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
    yield root
    if request.session.testsfailed == 0:
        shutil.rmtree(root, ignore_errors=True)


@pytest.fixture
def echo_home(echo_seed: Path, monkeypatch: pytest.MonkeyPatch, _facet_home_tmp: None) -> Path:
    """The shared echo home, after the per-test temp home has been replaced."""
    monkeypatch.setenv("FACET_HOME", str(echo_seed))
    monkeypatch.setenv("FACET_REGISTRY", str(FIXTURES))
    return echo_seed


@pytest.fixture
def outward_home(
    outward_seed: Path, monkeypatch: pytest.MonkeyPatch, _facet_home_tmp: None
) -> Path:
    """The shared bluesky home, after the per-test temp home has been replaced."""
    monkeypatch.setenv("FACET_HOME", str(outward_seed))
    monkeypatch.setenv("FACET_REGISTRY", str(OUTWARD_FIXTURES))
    store = outward_seed / "secrets" / "bluesky.json"
    store.parent.mkdir(parents=True, exist_ok=True)
    store.write_text(json.dumps({"app-password": "fixture-app-password"}), encoding="utf-8")
    return outward_seed


def test_light_run_starts_while_an_exclusive_run_is_held(
    run_holder: RunHolderStart,
    echo_home: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A light run of an installed package finishes while an exclusive run holds on."""
    _proc, release = run_holder("cloning voicestudio", True, False)
    assert echo_home.is_dir()
    piece = tmp_path / "piece.toml"
    piece.write_text('[inputs]\ntext = "hello"\nrepeat = 2\n', encoding="utf-8")
    try:
        code = main(["run", "echo.text", str(piece), "--out", str(tmp_path / "out"), "--json"])
    finally:
        release.set()
    assert code == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True


def test_dry_run_starts_while_an_exclusive_run_is_held(
    run_holder: RunHolderStart,
    outward_home: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A ``--dry-run`` finishes while an exclusive run holds on; it touches nothing."""
    _proc, release = run_holder("cloning voicestudio", True, False)
    assert outward_home.is_dir()
    (tmp_path / "card.png").write_bytes(b"pixels")
    piece = tmp_path / "talk.toml"
    piece.write_text(
        '[inputs]\ntext = "We shipped it."\nmedia = [{ image = "card.png" }]\n',
        encoding="utf-8",
    )
    try:
        code = main(
            [
                "run",
                "bluesky.send",
                str(piece),
                "--out",
                str(tmp_path / "out"),
                "--dry-run",
                "--json",
            ]
        )
    finally:
        release.set()
    assert code == 0
    envelope = json.loads(capsys.readouterr().out)
    assert envelope["data"]["dry_run"] is True


def test_dry_run_of_an_exclusive_package_skips_the_run_lock(
    run_holder: RunHolderStart, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A dry run of an exclusive package takes no run lock: it starts while one is held."""
    _proc, release = run_holder("cloning voicestudio", True, False)
    try:
        monkeypatch.setattr(run_module, "_produce", lambda job: ([], 0, []))
        package = types.SimpleNamespace(
            requirements=types.SimpleNamespace(exclusive=True), name="x", version="1"
        )
        capability = types.SimpleNamespace(outward=False, paid=False)
        args = Namespace(wait=False, wait_timeout=0.0)
        home = Home.from_env()

        def make_job(dry_run: bool) -> run_module.RunJob:
            return run_module.RunJob(
                capability=capability,
                package=package,
                home=home,
                inputs={},
                piece_dir=tmp_path,
                out_dir=tmp_path,
                run_id="dry-run-probe",
                timeout_s=None,
                verify=False,
                piece_path=None,
                input_paths=(),
                input_entries={},
                dry_run=dry_run,
            )

        _, code, _ = run_module._run_locked(args, make_job(True), False)
        assert code == 0
        # Without the dry-run bypass the same call would take the run lock
        # and fail at once while the exclusive run holds it.
        with pytest.raises(FacetError) as exc_info:
            run_module._run_locked(args, make_job(False), False)
        assert exc_info.value.code == "lock_busy"
    finally:
        release.set()


def test_remove_refuses_while_an_exclusive_run_is_held(
    run_holder: RunHolderStart, echo_home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``remove --no-wait`` fails with ``lock_busy`` (exit 6), naming the run."""
    proc, release = run_holder("installing termsy", True, False)
    assert echo_home.is_dir()
    try:
        code = main(["remove", "echo", "--no-wait", "--json"])
    finally:
        release.set()
    assert code == EXIT_LOCK_BUSY
    envelope = json.loads(capsys.readouterr().out)
    assert envelope["ok"] is False
    assert envelope["error"]["code"] == "lock_busy"
    assert "installing termsy" in envelope["error"]["message"]
    assert str(proc.pid) in envelope["error"]["message"]


def test_clean_refuses_while_an_exclusive_run_is_held(
    run_holder: RunHolderStart, echo_home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``clean --no-wait`` fails with ``lock_busy`` (exit 6), naming the run."""
    proc, release = run_holder("installing termsy", True, False)
    assert echo_home.is_dir()
    try:
        code = main(["clean", "--no-wait", "--json"])
    finally:
        release.set()
    assert code == EXIT_LOCK_BUSY
    envelope = json.loads(capsys.readouterr().out)
    assert envelope["ok"] is False
    assert envelope["error"]["code"] == "lock_busy"
    assert "installing termsy" in envelope["error"]["message"]
    assert str(proc.pid) in envelope["error"]["message"]


def test_remove_waits_for_a_light_run_using_the_environment(
    run_holder: RunHolderStart,
) -> None:
    """Nobody removes an environment while even a light run is using it."""
    _proc, release = run_holder("light echo run", False, False)
    with (
        pytest.raises(FacetError) as exc_info,
        hold("exclusive", "facet remove", wait=False, timeout_s=0.0),
    ):
        pass
    assert exc_info.value.code == "lock_busy"
    release.set()
    with hold("exclusive", "facet remove", wait=True, timeout_s=JOIN_S):
        pass


def test_two_exclusive_runs_never_overlap() -> None:
    """A second exclusive run enters only after the first releases the run lock."""
    ready: Any = CTX.Queue()
    proc = CTX.Process(
        target=_hold_run_briefly,
        args=("first exclusive", True, False, ready, HOLD_S),
        daemon=True,
    )
    proc.start()
    try:
        status, _pid = ready.get(timeout=JOIN_S)
        assert status == "held"
        started = time.monotonic()
        with hold_run("second exclusive", True, False, wait=True, timeout_s=JOIN_S):
            pass
        waited = time.monotonic() - started
    finally:
        proc.join(timeout=JOIN_S)
    assert waited >= HOLD_S / 2, "the second run entered while the first still held the lock"


def test_exclusive_run_lock_times_out_naming_the_holder(
    run_holder: RunHolderStart, capsys: pytest.CaptureFixture[str]
) -> None:
    """A timed-out exclusive run names its holder once, then proceeds when free."""
    proc, release = run_holder("cloning voicestudio", True, False)
    started = time.monotonic()
    with (
        pytest.raises(FacetError) as exc_info,
        hold_run("second exclusive", True, False, wait=True, timeout_s=SHORT_WAIT_S),
    ):
        pass
    waited = time.monotonic() - started
    assert exc_info.value.code == "lock_busy"
    assert waited >= POLL_S, "the waiter did not poll; it failed at once"
    assert "cloning voicestudio" in exc_info.value.message
    assert str(proc.pid) in exc_info.value.message
    err = capsys.readouterr().err
    assert "waiting for the facet lock" in err
    assert err.count("waiting for the facet lock") == 1, "the waiting line prints once"
    release.set()
    with hold_run("second exclusive", True, False, wait=True, timeout_s=JOIN_S):
        pass
    assert not Home.from_env().run_lock_json.exists(), "the new holder cleaned up"


def test_stale_run_lock_json_is_ignored_and_dropped() -> None:
    """A dead holder's ``run.lock.json`` neither blocks nor survives."""
    home = Home.from_env()
    atomic_write_json(
        home.run_lock_json,
        {
            "mode": "exclusive",
            "pid": _dead_pid(),
            "purpose": "ghost job",
            "since": "2020-01-01T00:00:00Z",
        },
    )
    with hold_run("real work", True, False, wait=False, timeout_s=0.0):
        pass
    assert not home.run_lock_json.exists()


def test_sigkill_of_an_exclusive_run_frees_both_locks() -> None:
    """SIGKILL drops both flocks; the next run takes them and cleans up."""
    ready: Any = CTX.Queue()
    release: Any = CTX.Event()
    proc = CTX.Process(
        target=_hold_run, args=("stuck exclusive", True, True, ready, release), daemon=True
    )
    proc.start()
    try:
        status, _pid = ready.get(timeout=JOIN_S)
        assert status == "held"
        proc.kill()  # SIGKILL: the holder's cleanup never runs
        proc.join(timeout=JOIN_S)
        assert not proc.is_alive()
        with hold_run("after the crash", True, True, wait=False, timeout_s=0.0):
            pass  # the kernel dropped the dead process's flocks
    finally:
        if proc.is_alive():
            proc.kill()
            proc.join(timeout=JOIN_S)
    home = Home.from_env()
    assert not home.run_lock_json.exists(), "the new holder cleaned up"
    assert not home.lock_json.exists(), "the new holder cleaned up"


def test_ephemeral_run_blocks_remove_and_light_runs(run_holder: RunHolderStart) -> None:
    """An ephemeral run holds ``state/lock`` exclusively until its removal lands."""
    _proc, release = run_holder("ephemeral termsy", False, True)
    with (
        pytest.raises(FacetError) as remove_info,
        hold("exclusive", "facet remove", wait=False, timeout_s=0.0),
    ):
        pass
    assert remove_info.value.code == "lock_busy"
    with (
        pytest.raises(FacetError) as light_info,
        hold("shared", "facet check", wait=False, timeout_s=0.0),
    ):
        pass
    assert light_info.value.code == "lock_busy"
    release.set()
    with hold("exclusive", "facet remove", wait=True, timeout_s=JOIN_S):
        pass
    with hold("shared", "facet check", wait=True, timeout_s=JOIN_S):
        pass
