"""``nvidia-smi`` probes never wait on a child that cannot be reaped, and retry after a cool-down.

A child stuck in uninterruptible sleep (state D) never exits, so the probe
must kill it and walk away instead of waiting for it.  The fake Popen below
makes ``wait()`` fail the test if the code ever calls it.  A timeout cools the
GPU down for ``NVIDIA_COOLDOWN_S``; the clock is faked, so nothing sleeps for it.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from facetmedia import doctor, plan, probes
from facetmedia.registry_types import Package

FAKE_SMI = "/fake/nvidia-smi"
SPAWNED: list[list[str]] = []
MEASURE_TOLERANCE_S = 1.0
SHORT_TIMEOUT_S = 0.3
FAKE_TIMEOUT_S = 1.0
SPAWNS_AFTER_RETRY = 2
NORMAL_READING = "RTX 4090, 24564 MiB, 512 MiB"
FAKE_SCRIPT = """#!/bin/sh
echo started >> "$SPAWN_LOG"
if [ -e "$SLOW_FLAG" ]; then rm -f "$SLOW_FLAG"; exec sleep 30; fi
if [ -e "$HANG_FLAG" ]; then exec sleep 30; fi
echo "RTX 4090, 24564 MiB, 512 MiB"
"""
PACKAGE = cast("Package", SimpleNamespace(name="comfy"))

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell script")


class HungPopen:
    """A child whose ``communicate`` times out and which must never be waited on."""

    def __init__(self, args: list[str], **_kwargs: Any) -> None:
        SPAWNED.append(list(args))
        self.stdout = None
        self.returncode: int | None = None
        self.killed = False

    def communicate(self, timeout: float | None = None) -> tuple[str, str]:
        raise subprocess.TimeoutExpired(cmd=FAKE_SMI, timeout=timeout or 0.0)

    def kill(self) -> None:
        self.killed = True

    def wait(self, timeout: float | None = None) -> int:
        raise AssertionError("the probe must never wait for a hung nvidia-smi")


def finished_popen(stdout: str, returncode: int) -> type:
    """A Popen fake whose child has already finished with ``stdout`` and ``returncode``."""

    class Finished:
        def __init__(self, args: list[str], **_kwargs: Any) -> None:
            SPAWNED.append(list(args))
            self.stdout = None
            self.returncode = returncode

        def communicate(self, timeout: float | None = None) -> tuple[str, str]:
            return stdout, ""

    return Finished


class FakeClock:
    """The monotonic clock the cool-down reads; the test moves ``now`` by hand."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class FakeSmi:
    """A shell ``nvidia-smi`` first on PATH that logs one line per start."""

    def __init__(self, root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        bin_dir = root / "bin"
        bin_dir.mkdir()
        script = bin_dir / "nvidia-smi"
        script.write_text(FAKE_SCRIPT, encoding="utf-8")
        script.chmod(0o755)
        self.log = root / "spawns.log"
        self.slow_flag = root / "slow.flag"
        self.hang_flag = root / "hang.flag"
        monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
        monkeypatch.setenv("SPAWN_LOG", str(self.log))
        monkeypatch.setenv("SLOW_FLAG", str(self.slow_flag))
        monkeypatch.setenv("HANG_FLAG", str(self.hang_flag))
        monkeypatch.setattr(probes, "NVIDIA_SMI_TIMEOUT_S", FAKE_TIMEOUT_S)

    def spawns(self) -> int:
        return len(self.log.read_text(encoding="utf-8").splitlines()) if self.log.exists() else 0


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> FakeClock:
    """A fresh probe state and a fake clock, so every test starts with no cool-down."""
    SPAWNED.clear()
    fake = FakeClock()
    monkeypatch.setattr(probes, "_now", fake)
    monkeypatch.setattr(probes, "_NVIDIA_STATE", probes._NvidiaState())
    return fake


@pytest.fixture
def fresh_probe(clock: FakeClock, monkeypatch: pytest.MonkeyPatch) -> FakeClock:
    """The clock, with a known ``nvidia-smi`` path that spawns are recorded against."""
    monkeypatch.setattr(probes, "_resolve_smi", lambda: FAKE_SMI)
    return clock


@pytest.fixture
def smi(clock: FakeClock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FakeSmi:
    return FakeSmi(tmp_path, monkeypatch)


def _off_thread(call: Callable[[], Any]) -> list[Any]:
    """Run ``call`` on another thread; its result, or ``[]`` when it never returns."""
    box: list[Any] = []
    thread = threading.Thread(target=lambda: box.append(call()), daemon=True)
    thread.start()
    thread.join(timeout=5)
    return box


def test_hung_child_returns_none_without_waiting(
    fresh_probe: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(probes.subprocess, "Popen", HungPopen)
    assert probes._nvidia_text() is None
    assert probes.nvidia_unanswered() is True


def test_hung_child_is_killed_and_cooled_down(
    fresh_probe: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[HungPopen] = []

    def spawn(args: list[str], **kwargs: Any) -> HungPopen:
        process = HungPopen(args, **kwargs)
        seen.append(process)
        return process

    monkeypatch.setattr(probes.subprocess, "Popen", spawn)
    assert probes._nvidia_text() is None
    assert seen[0].killed is True
    assert probes.nvidia_unanswered() is True


def test_later_probe_in_cooldown_does_not_spawn(
    fresh_probe: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(probes.subprocess, "Popen", HungPopen)
    probes._nvidia_text()
    assert probes._nvidia_text() is None
    assert len(SPAWNED) == 1


def test_hung_child_is_spawned_again_after_the_cooldown(
    fresh_probe: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(probes.subprocess, "Popen", HungPopen)
    probes._nvidia_text()
    fresh_probe.now = probes.NVIDIA_COOLDOWN_S
    assert probes._nvidia_text() is None
    assert len(SPAWNED) == SPAWNS_AFTER_RETRY


def test_real_hung_child_returns_within_the_timeout(
    fresh_probe: FakeClock, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    script = tmp_path / "nvidia-smi"
    script.write_text("#!/bin/sh\nexec sleep 30\n", encoding="utf-8")
    script.chmod(0o755)
    children: list[subprocess.Popen[str]] = []

    class Recording(subprocess.Popen[str]):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            children.append(self)

    monkeypatch.setattr(probes, "_resolve_smi", lambda: str(script))
    monkeypatch.setattr(probes, "NVIDIA_SMI_TIMEOUT_S", SHORT_TIMEOUT_S)
    monkeypatch.setattr(probes.subprocess, "Popen", Recording)
    try:
        started = time.monotonic()
        assert probes._nvidia_text() is None
        elapsed = time.monotonic() - started
        assert elapsed < SHORT_TIMEOUT_S + MEASURE_TOLERANCE_S
        assert probes.nvidia_unanswered() is True
        assert len(children) == 1
    finally:
        for child in children:
            if child.poll() is None:
                child.kill()
            child.wait()


@pytest.mark.parametrize(
    ("stdout", "returncode", "expected"),
    [
        ("  RTX 4090, 24564 MiB, 512 MiB\n", 0, "RTX 4090, 24564 MiB, 512 MiB"),
        ("RTX 4090, 24564 MiB, 512 MiB\n", 1, None),
        ("   \n", 0, None),
    ],
)
def test_finished_probe_keeps_the_old_reading(
    fresh_probe: FakeClock,
    monkeypatch: pytest.MonkeyPatch,
    stdout: str,
    returncode: int,
    expected: str | None,
) -> None:
    monkeypatch.setattr(probes.subprocess, "Popen", finished_popen(stdout, returncode))
    assert probes._nvidia_text() == expected
    assert probes.nvidia_unanswered() is False


def test_fast_error_after_the_cooldown_spawns_on_every_call(
    fresh_probe: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(probes.subprocess, "Popen", HungPopen)
    assert probes._nvidia_text() is None
    fresh_probe.now = probes.NVIDIA_COOLDOWN_S
    monkeypatch.setattr(probes.subprocess, "Popen", finished_popen("x", 1))
    assert probes._nvidia_text() is None
    assert probes._nvidia_text() is None
    assert len(SPAWNED) == 1 + 2
    assert probes.nvidia_unanswered() is False


def test_missing_binary_returns_none_and_does_not_cool_down(
    fresh_probe: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    def missing(*_args: Any, **_kwargs: Any) -> None:
        raise FileNotFoundError(FAKE_SMI)

    monkeypatch.setattr(probes.subprocess, "Popen", missing)
    assert probes._nvidia_text() is None
    assert probes.nvidia_unanswered() is False


def test_no_nvidia_smi_on_the_machine_is_not_unanswered(clock: FakeClock, monkeypatch) -> None:
    monkeypatch.setattr(probes, "_resolve_smi", lambda: None)
    assert probes._nvidia_text() is None
    assert probes.nvidia_unanswered() is False


def test_slow_once_then_normal_gives_no_reading_then_a_reading(smi: FakeSmi, clock) -> None:
    smi.slow_flag.touch()
    assert probes._nvidia_text() is None
    assert smi.spawns() == 1
    clock.now = probes.NVIDIA_COOLDOWN_S - 1.0
    assert probes._nvidia_text() is None
    assert smi.spawns() == 1
    clock.now = probes.NVIDIA_COOLDOWN_S
    assert probes._nvidia_text() == NORMAL_READING
    assert smi.spawns() == SPAWNS_AFTER_RETRY
    assert probes.nvidia_unanswered() is False


def test_always_hung_spawns_at_most_once_per_cooldown(smi: FakeSmi, clock) -> None:
    smi.hang_flag.touch()
    spawned_at: list[int] = []
    for second in range(0, 181, 10):
        clock.now = float(second)
        before = smi.spawns()
        assert probes._nvidia_text() is None
        if smi.spawns() > before:
            spawned_at.append(second)
    assert spawned_at == [0, 60, 120, 180]


def test_unanswered_is_true_during_an_attempt_and_false_after_the_cooldown(
    smi: FakeSmi, clock
) -> None:
    smi.hang_flag.touch()
    assert probes._nvidia_text() is None
    assert probes.nvidia_unanswered() is True
    clock.now = probes.NVIDIA_COOLDOWN_S
    assert probes.nvidia_unanswered() is False


def test_concurrent_caller_neither_waits_nor_spawns(
    fresh_probe: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    started = threading.Event()
    release = threading.Event()

    class Blocking:
        def __init__(self, args: list[str], **_kwargs: Any) -> None:
            SPAWNED.append(list(args))
            self.stdout = None
            self.returncode = 0

        def communicate(self, timeout: float | None = None) -> tuple[str, str]:
            started.set()
            release.wait(timeout=5)
            return NORMAL_READING, ""

    monkeypatch.setattr(probes.subprocess, "Popen", Blocking)
    results: list[str | None] = []
    worker = threading.Thread(target=lambda: results.append(probes._nvidia_text()))
    worker.start()
    assert started.wait(timeout=5)
    assert _off_thread(probes.nvidia_unanswered) == [True]
    assert _off_thread(probes._nvidia_text) == [None]
    assert len(SPAWNED) == 1
    release.set()
    worker.join(timeout=5)
    assert results == [NORMAL_READING]
    assert probes.nvidia_unanswered() is False


def test_failed_spawn_leaves_no_attempt_in_flight(
    fresh_probe: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_args: Any, **_kwargs: Any) -> None:
        raise OSError("exec format error")

    monkeypatch.setattr(probes.subprocess, "Popen", broken)
    assert probes._nvidia_text() is None
    assert probes.nvidia_unanswered() is False


def test_no_answer_message_names_both_limits_and_differs_from_missing_gpu() -> None:
    message = probes.nvidia_no_answer_msg()
    assert "gave no usable answer yet" in message
    assert f"within {probes.NVIDIA_SMI_TIMEOUT_S:g} seconds" in message
    assert f"after {probes.NVIDIA_COOLDOWN_S:g} seconds" in message
    assert "reports none" not in message
    assert "needs an NVIDIA GPU" not in message


def test_doctor_and_plan_say_no_answer_during_the_cooldown(smi: FakeSmi, clock) -> None:
    smi.hang_flag.touch()
    assert probes._nvidia_text() is None
    assert plan._no_gpu_refusal() == probes.nvidia_no_answer_msg()
    assert doctor._no_gpu_check(PACKAGE).error.message == probes.nvidia_no_answer_msg()
    smi.hang_flag.unlink()
    clock.now = probes.NVIDIA_COOLDOWN_S
    assert plan._no_gpu_refusal() == "needs an NVIDIA GPU"
    assert doctor._no_gpu_check(PACKAGE).error.message == (
        "comfy needs a GPU but nvidia-smi reports none"
    )
