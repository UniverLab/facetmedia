"""``nvidia-smi`` probes never wait on a child that cannot be reaped, and retry after a cool-down.

A child stuck in uninterruptible sleep (state D) never exits, so the probe
must kill it and walk away instead of waiting for it.  The fake Popen below
makes ``wait()`` fail the test if the code ever calls it.  A timeout cools the
GPU down for ``NVIDIA_COOLDOWN_S``; the clock is faked, so nothing sleeps for it.
"""

from __future__ import annotations

import dataclasses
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

from facetmedia import doctor, env, plan, probes
from facetmedia import introspect_find as find
from facetmedia import run as run_module
from facetmedia.contract import EXIT_CODES, FacetError
from facetmedia.home import Home
from facetmedia.registry import load_registry
from facetmedia.registry_types import Capability, Package, Registry, Server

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
if [ -e "$OUT_FILE" ]; then cat "$OUT_FILE"; exit 0; fi
echo "RTX 4090, 24564 MiB, 512 MiB"
"""
UPDATED_READING = "RTX 4090, 24564 MiB, 1024 MiB"
EXPECTED_TIMEOUT_S = 10.0
VRAM_MIB = 24564
SPAWNS_AFTER_SECOND_RETRY = 3
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "registry"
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
        self.out_file = root / "out.txt"
        monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
        monkeypatch.setenv("SPAWN_LOG", str(self.log))
        monkeypatch.setenv("SLOW_FLAG", str(self.slow_flag))
        monkeypatch.setenv("HANG_FLAG", str(self.hang_flag))
        monkeypatch.setenv("OUT_FILE", str(self.out_file))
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


def test_failed_exit_keeps_the_last_good_reading(
    fresh_probe: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A nonzero ``nvidia-smi`` exit answers ``None`` without clearing the cached reading."""
    monkeypatch.setattr(probes.subprocess, "Popen", finished_popen(NORMAL_READING, 0))
    assert probes._nvidia_text() == NORMAL_READING
    monkeypatch.setattr(probes.subprocess, "Popen", finished_popen(NORMAL_READING, 1))
    assert probes._nvidia_text() is None
    assert probes._NVIDIA_STATE.last_good == NORMAL_READING
    assert probes.nvidia_unanswered() is False
    assert probes.nvidia_unknown() is False


def test_failed_exit_without_a_reading_is_unknown_not_missing(
    fresh_probe: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failing invocation cannot prove that the machine has no GPU."""
    monkeypatch.setattr(probes.subprocess, "Popen", finished_popen(NORMAL_READING, 1))
    assert probes._nvidia_text() is None
    assert probes.nvidia_unanswered() is False
    assert probes.nvidia_unknown() is True
    error, _hint = probes.no_gpu_failure("comfy")
    assert error.code == "lock_busy"
    assert error.details == {"gpu": "unknown"}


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


def _gpu_and_cpu_registry() -> tuple[Registry, Package, Package]:
    base_reg = load_registry(FIXTURES)
    base_pkg = next(iter(base_reg.packages.values()))
    gpu_req = dataclasses.replace(
        base_pkg.requirements, gpu=True, gpu_vendors=("nvidia",), vram_gb=8.0, ram_gb=0.0
    )
    cpu_req = dataclasses.replace(base_pkg.requirements, gpu=False, vram_gb=0.0, ram_gb=0.0)
    gpu_cap = Capability(
        id="a_gpu.speak",
        package="a_gpu",
        summary="narrate with GPU",
        kind="audio",
        task="narrate",
    )
    cpu_cap = Capability(
        id="z_cpu.speak",
        package="z_cpu",
        summary="narrate with CPU",
        kind="audio",
        task="narrate",
    )
    gpu_pkg = dataclasses.replace(
        base_pkg, name="a_gpu", requirements=gpu_req, capabilities=(gpu_cap,)
    )
    cpu_pkg = dataclasses.replace(
        base_pkg, name="z_cpu", requirements=cpu_req, capabilities=(cpu_cap,)
    )
    registry = dataclasses.replace(base_reg, packages={"a_gpu": gpu_pkg, "z_cpu": cpu_pkg})
    return registry, gpu_pkg, cpu_pkg


def _scratch_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Home:
    root = tmp_path / "facet-scratch-home-for-probes-tests"
    root.mkdir()
    monkeypatch.setenv("FACET_HOME", str(root))
    return Home.from_env()


def test_good_reading_then_timeout_keeps_last_good_reading(
    smi: FakeSmi, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(probes, "_amd_gpus", lambda: [])
    assert probes._nvidia_text() == NORMAL_READING
    assert probes.nvidia_unknown() is False
    assert smi.spawns() == 1

    smi.hang_flag.touch()
    assert probes._nvidia_text() == NORMAL_READING
    assert probes.gpu_info() == NORMAL_READING
    assert probes.gpu_total_mib() == VRAM_MIB
    assert len(probes.gpus()) == 1
    assert probes.nvidia_unanswered() is True
    assert probes.nvidia_unknown() is False
    assert smi.spawns() == SPAWNS_AFTER_RETRY

    clock.now = probes.NVIDIA_COOLDOWN_S - 1.0
    assert probes._nvidia_text() == NORMAL_READING
    assert smi.spawns() == SPAWNS_AFTER_RETRY

    smi.hang_flag.unlink()
    smi.out_file.write_text(f"{UPDATED_READING}\n", encoding="utf-8")
    clock.now = probes.NVIDIA_COOLDOWN_S
    assert probes._nvidia_text() == UPDATED_READING
    assert probes.nvidia_unanswered() is False
    assert smi.spawns() == SPAWNS_AFTER_SECOND_RETRY

    smi.out_file.write_text("", encoding="utf-8")
    assert probes._nvidia_text() is None
    smi.hang_flag.touch()
    assert probes._nvidia_text() is None
    assert probes.nvidia_unknown() is True


def test_timeout_with_no_prior_reading_in_find_plan_and_doctor(
    smi: FakeSmi, clock: FakeClock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(probes, "_amd_gpus", lambda: [])
    home = _scratch_home(tmp_path, monkeypatch)
    registry, gpu_pkg, cpu_pkg = _gpu_and_cpu_registry()
    smi.hang_flag.touch()
    assert probes._nvidia_text() is None
    assert probes.nvidia_unknown() is True
    msg = probes.nvidia_no_answer_msg()
    assert "could not read the GPU now, try again" in msg

    found = find.find_data(registry, "narrate", None, find.tier_now(), home, "")
    assert [row["capability"] for row in found["options"]] == ["a_gpu.speak", "z_cpu.speak"]
    gpu_row = found["options"][0]
    assert gpu_row["runnable"] is True
    assert gpu_row["reason"] == msg
    assert "needs an NVIDIA GPU" not in gpu_row["reason"]
    assert find._runs_line(gpu_row) == f"yes ({msg})"

    entries = plan.build_plan([gpu_pkg], home, cpu=False, tier=None)
    assert entries[0].install is False
    assert entries[0].reason == msg
    assert "needs an NVIDIA GPU" not in entries[0].reason
    nothing = plan._nothing_fits(SimpleNamespace(json=True), entries, [entries[0].as_dict()])
    assert nothing.code == "lock_busy"
    assert nothing.code != "machine_cannot"
    assert nothing.exit_code == EXIT_CODES["lock_busy"]
    assert nothing.message == msg
    assert nothing.hint == "try again once nvidia-smi responds"

    checks, failures = doctor.machine_checks(gpu_pkg, home)
    assert checks["gpu"]["ok"] is False
    assert checks["gpu"]["detail"] == msg
    assert "needs an NVIDIA GPU" not in str(checks["gpu"]["detail"])
    assert "needs an NVIDIA GPU" not in str(checks["gpu"]["fix"])
    assert failures[0].code == "lock_busy"
    assert failures[0].details == {"gpu": "unknown"}

    cpu_checks, _ = doctor.machine_checks(cpu_pkg, home)
    assert cpu_checks["gpu"]["ok"] is True
    assert cpu_checks["gpu"]["detail"] == msg

    facet_gpu = next(row for row in doctor.facet_checks(home) if row["name"] == "gpu")
    assert facet_gpu["detail"] == msg
    assert facet_gpu["detail"] != "none"

    server = Server(
        repo="https://example.invalid/repo",
        rev="0" * 40,
        requirements="requirements.txt",
        launch=("python", "server.py"),
        health_url="http://127.0.0.1:8000/health",
    )
    with pytest.raises(FacetError) as exc:
        env.server_amd.refuse(dataclasses.replace(gpu_pkg, server=server))
    assert exc.value.code == "lock_busy"
    assert exc.value.message == msg


def test_amd_card_with_unknown_nvidia_still_reports_unknown(
    smi: FakeSmi, clock: FakeClock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    amd_card = probes.Gpu(probes.AMD, "RX 7900", 24576, 0)
    monkeypatch.setattr(probes, "_amd_gpus", lambda: [amd_card])
    home = _scratch_home(tmp_path, monkeypatch)
    _registry, gpu_pkg, _cpu_pkg = _gpu_and_cpu_registry()
    smi.hang_flag.touch()
    assert probes._nvidia_text() is None
    msg = probes.nvidia_no_answer_msg()

    entries = plan.build_plan([gpu_pkg], home, cpu=False, tier=None)
    assert entries[0].reason == msg
    checks, failures = doctor.machine_checks(gpu_pkg, home)
    assert checks["gpu"]["detail"] == msg
    assert failures[0].code == "lock_busy"
    assert failures[0].details == {"gpu": "unknown"}


def test_real_absence_reports_no_gpu(
    smi: FakeSmi, clock: FakeClock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(probes, "_amd_gpus", lambda: [])
    home = _scratch_home(tmp_path, monkeypatch)
    _registry, gpu_pkg, _cpu_pkg = _gpu_and_cpu_registry()
    smi.out_file.write_text("", encoding="utf-8")

    assert probes._nvidia_text() is None
    assert probes.nvidia_unanswered() is False
    assert probes.nvidia_unknown() is False
    assert plan._no_gpu_refusal() == "needs an NVIDIA GPU"
    entries = plan.build_plan([gpu_pkg], home, cpu=False, tier=None)
    assert entries[0].reason == "needs an NVIDIA GPU"
    checks, failures = doctor.machine_checks(gpu_pkg, home)
    assert checks["gpu"]["ok"] is False
    assert failures[0].code == "machine_cannot"
    assert failures[0].message == f"{gpu_pkg.name} needs a GPU but nvidia-smi reports none"
    assert failures[0].details == {"gpu": "none"}
    facet_gpu = next(row for row in doctor.facet_checks(home) if row["name"] == "gpu")
    assert facet_gpu["detail"] == "none"


def test_nvidia_smi_timeout_is_ten_seconds() -> None:
    assert probes.NVIDIA_SMI_TIMEOUT_S == EXPECTED_TIMEOUT_S


def test_three_second_smi_still_answers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, clock: FakeClock
) -> None:
    """A 3 s nvidia-smi (past the old 2 s limit) answers under the 10 s timeout."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    script = bin_dir / "nvidia-smi"
    script.write_text('#!/bin/sh\nsleep 3\necho "RTX 4090, 24564 MiB, 512 MiB"\n', encoding="utf-8")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(probes, "_amd_gpus", lambda: [])
    started = time.monotonic()
    assert probes._nvidia_text() == NORMAL_READING
    assert time.monotonic() - started < probes.NVIDIA_SMI_TIMEOUT_S
    assert probes.nvidia_unanswered() is False


def _recheck_package(vram_gb: float) -> Package:
    _registry, gpu_pkg, _cpu_pkg = _gpu_and_cpu_registry()
    return dataclasses.replace(
        gpu_pkg, requirements=dataclasses.replace(gpu_pkg.requirements, vram_gb=vram_gb)
    )


def test_recheck_launches_on_a_fresh_good_reading(
    smi: FakeSmi, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(probes, "_amd_gpus", lambda: [])
    assert run_module._recheck_gpu(_recheck_package(8.0)) is None
    assert smi.spawns() == 1


def test_recheck_skips_packages_without_gpu(
    smi: FakeSmi, clock: FakeClock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(probes, "_amd_gpus", lambda: [])
    smi.hang_flag.touch()
    _registry, _gpu_pkg, cpu_pkg = _gpu_and_cpu_registry()
    assert run_module._recheck_gpu(cpu_pkg) is None
    assert smi.spawns() == 0


def test_recheck_refuses_like_the_gate_when_memory_is_short(
    smi: FakeSmi, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(probes, "_amd_gpus", lambda: [])
    package = _recheck_package(32.0)
    expected = doctor._vram_check(package, NORMAL_READING).error
    assert expected is not None
    with pytest.raises(FacetError) as exc:
        run_module._recheck_gpu(package)
    assert exc.value.code == expected.code == "machine_cannot"
    assert exc.value.message == expected.message
    assert exc.value.details == expected.details


def test_recheck_refuses_when_free_memory_is_short_but_total_fits(
    smi: FakeSmi, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(probes, "_amd_gpus", lambda: [])
    smi.out_file.write_text("RTX 4090, 24564 MiB, 23000 MiB\n", encoding="utf-8")
    package = _recheck_package(8.0)
    with pytest.raises(FacetError) as exc:
        run_module._recheck_gpu(package)
    assert exc.value.code == "machine_cannot"
    assert "free" in exc.value.message
    assert exc.value.details == {"required_gb": 8.0, "available_gb": round(1564 / 1024, 3)}


def test_recheck_with_no_answer_launches(
    smi: FakeSmi, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(probes, "_amd_gpus", lambda: [])
    smi.hang_flag.touch()
    assert run_module._recheck_gpu(_recheck_package(8.0)) is None


def test_recheck_good_reading_then_hang_launches_on_last_good_total(
    smi: FakeSmi, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(probes, "_amd_gpus", lambda: [])
    assert run_module._recheck_gpu(_recheck_package(8.0)) is None
    assert smi.spawns() == 1
    smi.hang_flag.touch()
    assert run_module._recheck_gpu(_recheck_package(8.0)) is None


def test_recheck_stale_short_free_then_hang_launches_on_last_good_total(
    smi: FakeSmi, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When a re-measurement hangs, stale used memory from last_good must not refuse launch."""
    monkeypatch.setattr(probes, "_amd_gpus", lambda: [])
    smi.out_file.write_text("RTX 4090, 24564 MiB, 23000 MiB\n", encoding="utf-8")
    assert probes._nvidia_text() == "RTX 4090, 24564 MiB, 23000 MiB"
    smi.hang_flag.touch()
    assert run_module._recheck_gpu(_recheck_package(8.0)) is None
    assert probes.nvidia_unanswered() is True


def test_absent_smi_reports_no_gpu(
    clock: FakeClock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(probes, "_amd_gpus", lambda: [])
    monkeypatch.setattr(probes, "_resolve_smi", lambda: None)
    home = _scratch_home(tmp_path, monkeypatch)
    _registry, gpu_pkg, _cpu_pkg = _gpu_and_cpu_registry()
    assert probes._nvidia_text() is None
    assert probes.nvidia_unanswered() is False
    assert probes.nvidia_unknown() is False
    entries = plan.build_plan([gpu_pkg], home, cpu=False, tier=None)
    assert entries[0].reason == "needs an NVIDIA GPU"
    checks, failures = doctor.machine_checks(gpu_pkg, home)
    assert checks["gpu"]["ok"] is False
    assert failures[0].code == "machine_cannot"
    assert failures[0].details == {"gpu": "none"}


def test_run_require_machine_with_no_prior_reading_and_hang_is_unknown(
    smi: FakeSmi, clock: FakeClock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(probes, "_amd_gpus", lambda: [])
    _scratch_home(tmp_path, monkeypatch)
    _registry, gpu_pkg, _cpu_pkg = _gpu_and_cpu_registry()
    smi.hang_flag.touch()
    assert probes._nvidia_text() is None
    assert probes.nvidia_unknown() is True
    with pytest.raises(FacetError) as exc:
        run_module._require_machine(gpu_pkg, "run-unknown-gpu")
    assert exc.value.code == "lock_busy"
    assert exc.value.code != "machine_cannot"
    assert exc.value.details == {"gpu": "unknown"}
    assert "needs an NVIDIA GPU" not in exc.value.message


def test_recheck_with_real_absence_refuses(
    smi: FakeSmi, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(probes, "_amd_gpus", lambda: [])
    smi.out_file.write_text("", encoding="utf-8")
    with pytest.raises(FacetError) as exc:
        run_module._recheck_gpu(_recheck_package(8.0))
    assert exc.value.code == "machine_cannot"
    assert exc.value.details == {"gpu": "none"}


def test_produce_measures_the_gpu_before_launch(
    smi: FakeSmi, clock: FakeClock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A real absence fails the run before anything launches."""
    monkeypatch.setattr(probes, "_amd_gpus", lambda: [])
    smi.out_file.write_text("", encoding="utf-8")
    home = _scratch_home(tmp_path, monkeypatch)
    _registry, gpu_pkg, _cpu_pkg = _gpu_and_cpu_registry()
    job = run_module.RunJob(
        capability=gpu_pkg.capabilities[0],
        package=gpu_pkg,
        home=home,
        inputs={},
        piece_dir=tmp_path,
        out_dir=tmp_path / "out",
        run_id="recheck",
        timeout_s=None,
        verify=True,
        piece_path=None,
        input_paths=(),
        input_entries={},
    )
    with pytest.raises(FacetError) as exc:
        run_module._produce_any(SimpleNamespace(), job)
    assert exc.value.code == "machine_cannot"
    assert exc.value.details == {"gpu": "none"}
