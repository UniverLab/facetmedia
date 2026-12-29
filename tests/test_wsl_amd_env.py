"""The WSL2 AMD environment, library directories and refusals. Fake GPUs, temp dirs; no network."""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from facetmedia import doctor, runner
from facetmedia import probes as probes_module
from facetmedia.contract import FacetError
from facetmedia.env import server_amd
from facetmedia.home import Home
from facetmedia.registry import Package, load_registry

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "registry"
ROCDXG_URL = (
    "https://github.com/ROCm/librocdxg/releases/download/v1.2.2/rocdxg-roct_1.2.2_amd64.deb"
)
ATOMIC_OWNER = "sudo apt install libatomic1"
ATOMIC_NOROOT = "apt-get download libatomic1, unpack it with dpkg -x"


def _card(monkeypatch: pytest.MonkeyPatch, vendor: str | None, wsl: bool) -> None:
    """Make one card of ``vendor`` (``wsl`` says whether WSL2 reports it) the only GPU."""

    def gpu_for(vendors: tuple[str, ...]) -> probes_module.Gpu | None:
        if vendor is None or vendor not in vendors:
            return None
        return probes_module.Gpu(vendor, "card", 24576, 0, wsl=wsl)

    monkeypatch.setattr(probes_module, "gpu_for", gpu_for)


def _package(vendors: tuple[str, ...] = ("nvidia", "amd")) -> Package:
    package = load_registry(FIXTURES).packages["echo"]
    requirements = dataclasses.replace(package.requirements, gpu=True, gpu_vendors=vendors)
    return dataclasses.replace(package, requirements=requirements)


@pytest.fixture
def dirs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, Path]:
    """Empty stand-ins for /opt/rocm/lib and /usr/lib/wsl/lib, and no caller directories."""
    rocm = tmp_path / "rocm" / "lib"
    wsl = tmp_path / "wsl" / "lib"
    rocm.mkdir(parents=True)
    wsl.mkdir(parents=True)
    monkeypatch.setattr(server_amd, "ROCM_LIB", rocm)
    monkeypatch.setattr(server_amd, "WSL_LIB", wsl)
    monkeypatch.delenv(server_amd.ROCDXG_LIB_ENV, raising=False)
    monkeypatch.delenv("LD_LIBRARY_PATH", raising=False)
    return {"rocm": rocm, "wsl": wsl, "root": tmp_path}


@pytest.fixture
def device(tmp_path: Path) -> tuple[Path, Path]:
    """A readable stand-in for /dev/dxg and for libdxcore.so."""
    dxg = tmp_path / "dxg"
    dxcore = tmp_path / "libdxcore.so"
    dxg.write_text("", encoding="utf-8")
    dxcore.write_text("", encoding="utf-8")
    return dxg, dxcore


def _rocdxg(dirs: dict[str, Path]) -> None:
    (dirs["rocm"] / server_amd.LIBRDXG).write_text("", encoding="utf-8")


def test_versioned_librocdxg_so1_counts_as_present(
    monkeypatch: pytest.MonkeyPatch,
    dirs: dict[str, Path],
    device: tuple[Path, Path],
) -> None:
    (dirs["rocm"] / "librocdxg.so.1").write_text("", encoding="utf-8")
    _atomic_loads(monkeypatch, True)

    assert server_amd.check_wsl_amd_libs(*device) is None


def _atomic_loads(monkeypatch: pytest.MonkeyPatch, loads: bool) -> None:
    monkeypatch.setattr(server_amd, "_can_load", lambda path: loads)


def test_env_is_set_only_for_an_amd_card_found_through_wsl2(
    monkeypatch: pytest.MonkeyPatch, dirs: dict[str, Path]
) -> None:
    _card(monkeypatch, "amd", wsl=True)
    env = runner.runner_env(Home.from_env(), _package(), override={})

    assert env["HSA_ENABLE_DXG_DETECTION"] == "1"
    assert env["ROCPROFILER_REGISTER_ENABLED"] == "0"
    assert str(dirs["rocm"]) in env["LD_LIBRARY_PATH"].split(":")


@pytest.mark.parametrize(
    ("vendor", "wsl"),
    [("nvidia", False), ("amd", False), (None, False)],
    ids=["nvidia", "native-amd", "no-gpu"],
)
def test_nvidia_and_native_environments_are_unchanged(
    monkeypatch: pytest.MonkeyPatch,
    dirs: dict[str, Path],
    vendor: str | None,
    wsl: bool,
) -> None:
    _card(monkeypatch, vendor, wsl=wsl)

    def refuse(_env: dict[str, str]) -> dict[str, str]:
        raise AssertionError("the WSL2 AMD environment must not apply here")

    monkeypatch.setattr(server_amd, "apply_wsl_amd_env", refuse)
    env = runner.runner_env(Home.from_env(), _package(), override={})

    assert "HSA_ENABLE_DXG_DETECTION" not in env
    assert "ROCPROFILER_REGISTER_ENABLED" not in env
    assert "LD_LIBRARY_PATH" not in env


def test_directory_order_puts_the_caller_directories_first(
    monkeypatch: pytest.MonkeyPatch, dirs: dict[str, Path]
) -> None:
    first = dirs["root"] / "first"
    second = dirs["root"] / "second"
    first.mkdir()
    second.mkdir()
    monkeypatch.setenv(server_amd.ROCDXG_LIB_ENV, f"{first}:{dirs['root'] / 'absent'}:{second}")

    assert server_amd.lib_dirs() == [str(first), str(second), str(dirs["rocm"]), str(dirs["wsl"])]


def test_library_path_keeps_the_callers_entries_and_appends_the_directories(
    monkeypatch: pytest.MonkeyPatch, dirs: dict[str, Path]
) -> None:
    first = dirs["root"] / "first"
    first.mkdir()
    monkeypatch.setenv(server_amd.ROCDXG_LIB_ENV, str(first))
    monkeypatch.setenv("LD_LIBRARY_PATH", "/caller/lib")

    env = server_amd.apply_wsl_amd_env({"KEEP": "yes"})

    assert env["KEEP"] == "yes"
    assert env["LD_LIBRARY_PATH"] == f"/caller/lib:{first}:{dirs['rocm']}:{dirs['wsl']}"


def test_missing_librocdxg_refuses_with_both_fixes(
    monkeypatch: pytest.MonkeyPatch,
    dirs: dict[str, Path],
    device: tuple[Path, Path],
) -> None:
    _atomic_loads(monkeypatch, True)
    error = server_amd.check_wsl_amd_libs(*device)

    assert isinstance(error, FacetError)
    assert error.code == "machine_cannot"
    assert ROCDXG_URL in error.message
    assert "sudo dpkg -i rocdxg-roct_1.2.2_amd64.deb" in error.message
    assert "unpack that .deb with dpkg -x into a folder and set FACET_ROCDXG_LIB" in error.message


def test_librocdxg_found_in_a_caller_directory_passes(
    monkeypatch: pytest.MonkeyPatch,
    dirs: dict[str, Path],
    device: tuple[Path, Path],
) -> None:
    unpacked = dirs["root"] / "unpacked"
    unpacked.mkdir()
    (unpacked / server_amd.LIBRDXG).write_text("", encoding="utf-8")
    monkeypatch.setenv(server_amd.ROCDXG_LIB_ENV, str(unpacked))
    _atomic_loads(monkeypatch, True)

    assert server_amd.check_wsl_amd_libs(*device) is None


def test_missing_libatomic_refuses_with_both_fixes(
    monkeypatch: pytest.MonkeyPatch,
    dirs: dict[str, Path],
    device: tuple[Path, Path],
) -> None:
    _rocdxg(dirs)
    _atomic_loads(monkeypatch, False)
    error = server_amd.check_wsl_amd_libs(*device)

    assert error is not None
    assert error.code == "machine_cannot"
    assert ATOMIC_OWNER in error.message
    assert ATOMIC_NOROOT in error.message
    assert "usr/lib/x86_64-linux-gnu to FACET_ROCDXG_LIB" in error.message


def test_libatomic_loaded_from_a_caller_directory_passes(
    monkeypatch: pytest.MonkeyPatch,
    dirs: dict[str, Path],
    device: tuple[Path, Path],
) -> None:
    _rocdxg(dirs)
    atomic_dir = dirs["root"] / "atomic"
    atomic_dir.mkdir()
    (atomic_dir / server_amd.LIBATOMIC).write_text("", encoding="utf-8")
    monkeypatch.setenv(server_amd.ROCDXG_LIB_ENV, str(atomic_dir))
    monkeypatch.setattr(
        server_amd, "_can_load", lambda path: path == str(atomic_dir / server_amd.LIBATOMIC)
    )

    assert server_amd.check_wsl_amd_libs(*device) is None


def test_missing_device_or_dxcore_says_to_update_wsl_and_the_driver(
    monkeypatch: pytest.MonkeyPatch,
    dirs: dict[str, Path],
    device: tuple[Path, Path],
) -> None:
    _rocdxg(dirs)
    _atomic_loads(monkeypatch, True)
    dxg, dxcore = device

    missing_dxg = server_amd.check_wsl_amd_libs(dxg.parent / "absent", dxcore)
    missing_core = server_amd.check_wsl_amd_libs(dxg, dxg.parent / "absent.so")

    for error in (missing_dxg, missing_core):
        assert error is not None
        assert "update WSL (wsl --update in Windows) and the AMD driver" in error.message


def test_doctor_check_is_skipped_ok_off_wsl2_and_fails_with_the_fix_on_it(
    monkeypatch: pytest.MonkeyPatch,
    dirs: dict[str, Path],
    device: tuple[Path, Path],
) -> None:
    monkeypatch.setattr(server_amd, "DXG_DEVICE", device[0])
    monkeypatch.setattr(server_amd, "WSL_LIB", device[1].parent)
    device[1].rename(device[1].parent / server_amd.LIBDXCORE)
    _card(monkeypatch, "amd", wsl=False)
    skipped = doctor._wsl_amd_libs(_package())
    assert skipped.ok is True
    assert skipped.detail == "not a WSL2 AMD package"

    _card(monkeypatch, "amd", wsl=True)
    _atomic_loads(monkeypatch, True)
    refused = doctor._wsl_amd_libs(_package())
    assert refused.ok is False
    assert refused.error is not None
    assert ROCDXG_URL in refused.detail
    assert "wsl_amd_libs" in doctor.CAN_RUN_CHECKS
