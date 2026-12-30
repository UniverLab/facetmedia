"""Probes tests: WSL2 nvidia-smi fallback. No GPU hardware needed."""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

import facetmedia.probes as probes_module

SINGLE_GPU_MIB = 8151
TWO_GPU_LARGEST_MIB = 24564


@pytest.fixture(autouse=True)
def _fresh_nvidia_state(monkeypatch: pytest.MonkeyPatch) -> None:
    """Start every test with no ``nvidia-smi`` cool-down.

    The probe keeps its last timeout in global state, so a timed-out probe
    from an earlier test in the same run would suppress these stub spawns
    for ``NVIDIA_COOLDOWN_S``. The timeout tests reset the same state.
    """
    monkeypatch.setattr(probes_module, "_NVIDIA_STATE", probes_module._NvidiaState())


def _fake_wsl_home(monkeypatch, tmp_path: Path) -> Path:
    lib = tmp_path / "lib"
    lib.mkdir()
    dxg = tmp_path / "dxg"
    version = tmp_path / "version"
    monkeypatch.setattr(probes_module, "WSL_LIB_PATH", lib)
    monkeypatch.setattr(probes_module, "WSL_DXG_DEVICE", dxg)
    monkeypatch.setattr(probes_module, "WSL_VERSION_SOURCE", version)
    return lib


def _write_stub(path: Path, *, exit_code: int = 0) -> Path:
    if exit_code == 0:
        body = "#!/bin/sh\necho 'Fake GPU, 99 MiB, 1 MiB'\n"
    else:
        body = "#!/bin/sh\nexit 1\n"
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    assert os.access(path, os.X_OK)
    return path


def test_path_stub_wins_over_wsl(monkeypatch, tmp_path) -> None:
    lib = _fake_wsl_home(monkeypatch, tmp_path)
    _write_stub(lib / "nvidia-smi")
    (tmp_path / "dxg").touch()
    (tmp_path / "version").write_text("Microsoft", encoding="utf-8")
    path_stub = tmp_path / "path-smi"
    _write_stub(path_stub)
    monkeypatch.setattr(probes_module.shutil, "which", lambda _name: str(path_stub))
    assert probes_module.gpu_info() == "Fake GPU, 99 MiB, 1 MiB"


def test_path_miss_no_wsl_markers(monkeypatch, tmp_path) -> None:
    lib = _fake_wsl_home(monkeypatch, tmp_path)
    _write_stub(lib / "nvidia-smi")
    (tmp_path / "version").write_text("Linux generic", encoding="utf-8")
    monkeypatch.setattr(probes_module.shutil, "which", lambda _name: None)
    assert probes_module.gpu_info() is None


def test_path_miss_wsl_stub_runs(monkeypatch, tmp_path) -> None:
    lib = _fake_wsl_home(monkeypatch, tmp_path)
    _write_stub(lib / "nvidia-smi")
    (tmp_path / "dxg").touch()
    (tmp_path / "version").write_text("Microsoft", encoding="utf-8")
    monkeypatch.setattr(probes_module.shutil, "which", lambda _name: None)
    assert probes_module.gpu_info() == "Fake GPU, 99 MiB, 1 MiB"


def test_wsl_stub_exit_nonzero(monkeypatch, tmp_path) -> None:
    lib = _fake_wsl_home(monkeypatch, tmp_path)
    _write_stub(lib / "nvidia-smi", exit_code=1)
    (tmp_path / "dxg").touch()
    (tmp_path / "version").write_text("Microsoft", encoding="utf-8")
    monkeypatch.setattr(probes_module.shutil, "which", lambda _name: None)
    assert probes_module.gpu_info() is None


def test_gpu_total_mib_single_gpu(monkeypatch) -> None:
    monkeypatch.setattr(
        probes_module,
        "gpu_info",
        lambda: f"NVIDIA GeForce RTX 5060, {SINGLE_GPU_MIB} MiB, 931 MiB",
    )
    assert probes_module.gpu_total_mib() == SINGLE_GPU_MIB


def test_gpu_total_mib_largest_wins(monkeypatch) -> None:
    monkeypatch.setattr(
        probes_module,
        "gpu_info",
        lambda: f"GPU-A, 8192 MiB, 100 MiB\nGPU-B, {TWO_GPU_LARGEST_MIB} MiB, 200 MiB",
    )
    assert probes_module.gpu_total_mib() == TWO_GPU_LARGEST_MIB


def test_gpu_total_mib_unparsable_line_is_none(monkeypatch) -> None:
    monkeypatch.setattr(probes_module, "gpu_info", lambda: "Fake GPU, N/A, 1 MiB")
    assert probes_module.gpu_total_mib() is None


def test_gpu_total_mib_no_gpu_is_none(monkeypatch) -> None:
    monkeypatch.setattr(probes_module, "gpu_info", lambda: None)
    assert probes_module.gpu_total_mib() is None


@pytest.mark.parametrize(
    ("reported_mib", "needs_gb"),
    [
        (24560, 24),
        (24564, 24),
        (16376, 16),
        (8151, 8),
        (24576, 24),
    ],
)
def test_vram_fits_accepts_commercial_size_cards(reported_mib: int, needs_gb: float) -> None:
    assert probes_module.vram_fits(reported_mib, needs_gb) is True


@pytest.mark.parametrize(
    ("reported_mib", "needs_gb"),
    [
        (22528, 24),
        (8151, 16),
    ],
)
def test_vram_fits_refuses_cards_below_the_tolerance(reported_mib: int, needs_gb: float) -> None:
    assert probes_module.vram_fits(reported_mib, needs_gb) is False


def test_vram_fits_zero_need_passes_even_without_a_reading() -> None:
    assert probes_module.vram_fits(None, 0) is True
    assert probes_module.vram_fits(0, 0) is True


def test_vram_fits_missing_reading_fails_when_vram_is_needed() -> None:
    assert probes_module.vram_fits(None, 8) is False
    assert probes_module.vram_fits(0, 8) is False
