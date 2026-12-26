"""``nvidia-smi`` probes never wait on a child that cannot be reaped.

A child stuck in uninterruptible sleep (state D) never exits, so the probe
must kill it and walk away instead of waiting for it.  The fake Popen below
makes ``wait()`` fail the test if the code ever calls it.
"""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from facetmedia import probes

FAKE_SMI = "/fake/nvidia-smi"
SPAWNED: list[list[str]] = []
MEASURE_TOLERANCE_S = 1.0
SHORT_TIMEOUT_S = 0.3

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


@pytest.fixture
def fresh_probe(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each test starts with no hung latch and a known ``nvidia-smi`` path."""
    SPAWNED.clear()
    monkeypatch.setitem(probes._NVIDIA_HUNG, "hung", False)
    monkeypatch.setattr(probes, "_resolve_smi", lambda: FAKE_SMI)


def test_hung_child_returns_none_without_waiting(
    fresh_probe, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(probes.subprocess, "Popen", HungPopen)
    assert probes._nvidia_text() is None
    assert probes._NVIDIA_HUNG["hung"] is True


def test_hung_child_is_killed_and_latched(fresh_probe, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[HungPopen] = []

    def spawn(args: list[str], **kwargs: Any) -> HungPopen:
        process = HungPopen(args, **kwargs)
        seen.append(process)
        return process

    monkeypatch.setattr(probes.subprocess, "Popen", spawn)
    assert probes._nvidia_text() is None
    assert seen[0].killed is True
    assert probes._NVIDIA_HUNG["hung"] is True


def test_later_probe_does_not_spawn_again(fresh_probe, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(probes.subprocess, "Popen", HungPopen)
    probes._nvidia_text()
    assert probes._nvidia_text() is None
    assert len(SPAWNED) == 1


def test_real_hung_child_returns_within_the_timeout(
    fresh_probe, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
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
        assert probes._NVIDIA_HUNG["hung"] is True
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
    fresh_probe,
    monkeypatch: pytest.MonkeyPatch,
    stdout: str,
    returncode: int,
    expected: str | None,
) -> None:
    monkeypatch.setattr(probes.subprocess, "Popen", finished_popen(stdout, returncode))
    assert probes._nvidia_text() == expected
    assert probes._NVIDIA_HUNG["hung"] is False


def test_missing_binary_returns_none_and_does_not_latch(
    fresh_probe, monkeypatch: pytest.MonkeyPatch
) -> None:
    def missing(*_args: Any, **_kwargs: Any) -> None:
        raise FileNotFoundError(FAKE_SMI)

    monkeypatch.setattr(probes.subprocess, "Popen", missing)
    assert probes._nvidia_text() is None
    assert probes._NVIDIA_HUNG["hung"] is False
