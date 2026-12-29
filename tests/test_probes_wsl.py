"""WSL2 display-adapter probes. Fake child commands and a fake reg.exe; no hardware."""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

import pytest

import facetmedia.probes as probes_module
from facetmedia import probes_wsl
from facetmedia.probes_wsl import WslAdapter

#: The real ``adapters()``: conftest neuters ``probes_wsl.adapters`` everywhere.
_REAL_ADAPTERS = probes_wsl.adapters

GIB = 1024**3
AMD_LINE = f"1002\t{24 * GIB}\tAMD Radeon RX 7900 XTX\n"
IGPU_LINE = f"1002\t{2 * GIB}\tAMD Radeon 780M Graphics\n"
NVIDIA_LINE = "10de\t8278507520\tNVIDIA GeForce RTX 5060\n"
AMD_MIB = 24 * 1024
REG_TEXT = (
    "\r\n"
    "HKEY_LOCAL_MACHINE\\SYSTEM\\ControlSet001\\Control\\Class"
    "\\{4d36e968-e325-11ce-bfc1-08002be10318}\\0000\r\n"
    "    DriverDesc    REG_SZ    AMD Radeon RX 7900 XTX\r\n"
    "    ProviderName    REG_SZ    Advanced Micro Devices, Inc.\r\n"
    "    HardwareInformation.qwMemorySize    REG_QWORD    0x600000000\r\n"
    "\r\n"
    "HKEY_LOCAL_MACHINE\\SYSTEM\\ControlSet001\\Control\\Class"
    "\\{4d36e968-e325-11ce-bfc1-08002be10318}\\0001\r\n"
    "    DriverDesc    REG_SZ    NVIDIA GeForce RTX 5060\r\n"
    "    ProviderName    REG_SZ    NVIDIA\r\n"
    "    HardwareInformation.qwMemorySize    REG_QWORD    0x1f0600000\r\n"
)


@pytest.fixture(autouse=True)
def _fresh_routes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Clear both route cool-downs so every test starts unthrottled."""
    monkeypatch.setattr(probes_wsl._DXCORE_STATE, "last_failure", None)
    monkeypatch.setattr(probes_wsl._REG_STATE, "last_failure", None)


@pytest.fixture
def wsl_box(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """An empty sysfs tree on a WSL2 box with no NVIDIA card."""
    root = tmp_path / "drm"
    root.mkdir()
    monkeypatch.setattr(probes_module, "SYSFS_ROOT", root)
    monkeypatch.setattr(probes_module, "PCI_IDS_PATHS", (tmp_path / "absent.ids",))
    monkeypatch.setattr(probes_module, "_nvidia_text", lambda: None)
    monkeypatch.setattr(probes_wsl, "is_wsl2", lambda: True)
    return root


def _child_printing(body: str) -> list[str]:
    """A fake DXCore child printing ``body`` on stdout."""
    return [sys.executable, "-I", "-c", f"import sys; sys.stdout.write({body!r})"]


def _child_failing() -> list[str]:
    """A fake DXCore child that exits non-zero without printing."""
    return [sys.executable, "-I", "-c", "import sys; sys.exit(1)"]


def _reg_stub(tmp_path: Path, body: str) -> Path:
    """A fake reg.exe printing ``body`` and ignoring its arguments."""
    stub = tmp_path / "reg.py"
    stub.write_text(f"import sys; sys.stdout.write({body!r})\n", encoding="utf-8")
    return stub


def _quiet_reg(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[list[str]]:
    """Point route B at a failing stub; return its recorded invocations."""
    calls: list[list[str]] = []
    stub = _reg_stub(tmp_path, "")

    def _command() -> list[str]:
        calls.append(["reg"])
        return [sys.executable, "-I", "-c", "import sys; sys.exit(1)", str(stub)]

    monkeypatch.setattr(probes_wsl, "reg_command", _command)
    return calls


def _card(root: Path, name: str, total: int) -> None:
    """A ``card<N>/device`` folder shaped like the amdgpu sysfs entry."""
    device = root / name / "device"
    device.mkdir(parents=True)
    (device / "vendor").write_text("0x1002\n", encoding="utf-8")
    (device / "device").write_text("0x744c\n", encoding="utf-8")
    (device / "mem_info_vram_total").write_text(f"{total}\n", encoding="utf-8")
    (device / "mem_info_vram_used").write_text("0\n", encoding="utf-8")


def test_dxcore_lists_only_the_discrete_amd_card(
    monkeypatch: pytest.MonkeyPatch, wsl_box: Path
) -> None:
    monkeypatch.setattr(
        probes_wsl, "child_command", lambda: _child_printing(AMD_LINE + IGPU_LINE + NVIDIA_LINE)
    )
    _quiet_reg(monkeypatch, wsl_box.parent)
    assert _REAL_ADAPTERS() == [
        WslAdapter("AMD Radeon RX 7900 XTX", 0x1002, 24 * GIB),
        WslAdapter("AMD Radeon 780M Graphics", 0x1002, 2 * GIB),
        WslAdapter("NVIDIA GeForce RTX 5060", 0x10DE, 8278507520),
    ]
    monkeypatch.setattr(probes_wsl, "adapters", _REAL_ADAPTERS)
    assert probes_module.gpus() == [
        probes_module.Gpu("amd", "AMD Radeon RX 7900 XTX", AMD_MIB, 0, wsl=True)
    ]
    assert probes_module.gpu_vendor() == "amd"
    assert probes_module.gpu_total_mib() == AMD_MIB
    assert probes_module.gpu_info() == f"AMD Radeon RX 7900 XTX (WSL2), {AMD_MIB} MiB, 0 MiB"


def test_nvidia_only_list_yields_no_amd_card(
    monkeypatch: pytest.MonkeyPatch, wsl_box: Path
) -> None:
    monkeypatch.setattr(probes_wsl, "child_command", lambda: _child_printing(NVIDIA_LINE))
    _quiet_reg(monkeypatch, wsl_box.parent)
    assert _REAL_ADAPTERS() == [WslAdapter("NVIDIA GeForce RTX 5060", 0x10DE, 8278507520)]
    monkeypatch.setattr(probes_wsl, "adapters", _REAL_ADAPTERS)
    assert probes_module.gpus() == []
    assert probes_module.gpu_info() is None


def test_hanging_child_yields_no_card_within_timeout(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(probes_wsl, "is_wsl2", lambda: True)
    monkeypatch.setattr(
        probes_wsl,
        "child_command",
        lambda: [sys.executable, "-I", "-c", "import time; time.sleep(10)"],
    )
    _quiet_reg(monkeypatch, tmp_path)
    started = time.monotonic()
    assert _REAL_ADAPTERS() == []
    assert time.monotonic() - started < probes_wsl.TIMEOUT_S + 1


def test_garbage_child_output_yields_no_card(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(probes_wsl, "is_wsl2", lambda: True)
    monkeypatch.setattr(probes_wsl, "child_command", lambda: _child_printing("not-a-gpu-line\n"))
    _quiet_reg(monkeypatch, tmp_path)
    assert _REAL_ADAPTERS() == []


def test_registry_route_runs_only_when_dxcore_is_empty(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(probes_wsl, "is_wsl2", lambda: True)
    monkeypatch.setattr(probes_wsl, "child_command", lambda: _child_printing(NVIDIA_LINE))
    stub = _reg_stub(tmp_path, REG_TEXT)
    calls: list[list[str]] = []
    monkeypatch.setattr(
        probes_wsl,
        "reg_command",
        lambda: calls.append(["reg"]) or [sys.executable, "-I", str(stub)],
    )
    assert _REAL_ADAPTERS() == [WslAdapter("NVIDIA GeForce RTX 5060", 0x10DE, 8278507520)]
    assert calls == []


def test_registry_route_reports_the_same_adapter(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(probes_wsl, "is_wsl2", lambda: True)
    monkeypatch.setattr(probes_wsl, "child_command", lambda: _child_printing(""))
    stub = _reg_stub(tmp_path, REG_TEXT)
    monkeypatch.setattr(probes_wsl, "reg_command", lambda: [sys.executable, "-I", str(stub)])
    assert _REAL_ADAPTERS() == [WslAdapter("AMD Radeon RX 7900 XTX", 0x1002, 24 * GIB)]
    monkeypatch.setattr(probes_wsl, "adapters", _REAL_ADAPTERS)
    monkeypatch.setattr(probes_module, "SYSFS_ROOT", tmp_path / "drm-missing")
    monkeypatch.setattr(probes_module, "_nvidia_text", lambda: None)
    [card] = probes_module.gpus()
    assert (card.vendor, card.name, card.total_mib, card.used_mib, card.wsl) == (
        "amd",
        "AMD Radeon RX 7900 XTX",
        AMD_MIB,
        0,
        True,
    )


def test_registry_output_decodes_utf16() -> None:
    raw = REG_TEXT.encode("utf-16-le")
    assert probes_wsl._decode_reg(raw) == REG_TEXT
    assert probes_wsl._parse_registry(probes_wsl._decode_reg(raw)) == [
        WslAdapter("AMD Radeon RX 7900 XTX", 0x1002, 24 * GIB)
    ]


def test_no_child_spawns_outside_wsl2(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(probes_wsl, "is_wsl2", lambda: False)
    spawns: list[list[str]] = []

    def _command() -> list[str]:
        spawns.append(["child"])
        return _child_printing(AMD_LINE)

    monkeypatch.setattr(probes_wsl, "child_command", _command)
    assert _REAL_ADAPTERS() == []
    assert spawns == []


def test_sysfs_card_suppresses_the_child(monkeypatch: pytest.MonkeyPatch, wsl_box: Path) -> None:
    _card(wsl_box, "card0", 24 * GIB)
    spawns: list[list[str]] = []

    def _command() -> list[str]:
        spawns.append(["child"])
        return _child_printing(AMD_LINE)

    monkeypatch.setattr(probes_wsl, "child_command", _command)
    monkeypatch.setattr(probes_wsl, "adapters", _REAL_ADAPTERS)
    [card] = probes_module.gpus()
    assert card.wsl is False
    assert spawns == []


def test_failed_routes_cool_down_then_retry(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    now = [1000.0]
    monkeypatch.setattr(probes_wsl, "_now", lambda: now[0])
    monkeypatch.setattr(probes_wsl, "is_wsl2", lambda: True)
    child_spawns: list[list[str]] = []
    reg_spawns: list[list[str]] = []

    def _child() -> list[str]:
        child_spawns.append(["child"])
        return _child_failing()

    def _reg() -> list[str]:
        reg_spawns.append(["reg"])
        return _child_failing()

    monkeypatch.setattr(probes_wsl, "child_command", _child)
    monkeypatch.setattr(probes_wsl, "reg_command", _reg)
    assert _REAL_ADAPTERS() == []
    assert (len(child_spawns), len(reg_spawns)) == (1, 1)
    now[0] += 30
    assert _REAL_ADAPTERS() == []
    assert (len(child_spawns), len(reg_spawns)) == (1, 1)
    now[0] += 31
    assert _REAL_ADAPTERS() == []
    assert (len(child_spawns), len(reg_spawns)) == (2, 2)


def test_broken_pipe_yields_no_card_and_cools_down(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """An ``OSError`` from ``communicate`` is a failed route, not an exception."""
    monkeypatch.setattr(probes_wsl, "is_wsl2", lambda: True)
    spawns: list[str] = []

    class _Broken:
        stdout = None
        returncode = 0

        def __init__(self, *args: object, **kwargs: object) -> None:
            argv = args[0]
            assert isinstance(argv, list)
            spawns.append(argv[0])

        def communicate(self, timeout: float | None = None) -> tuple[bytes, bytes]:
            raise OSError("broken pipe")

        def kill(self) -> None:
            return None

    monkeypatch.setattr(subprocess, "Popen", _Broken)
    _quiet_reg(monkeypatch, tmp_path)
    assert _REAL_ADAPTERS() == []
    assert _REAL_ADAPTERS() == []
    assert spawns == [sys.executable, sys.executable]


def test_successful_route_has_no_cooldown(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(probes_wsl, "is_wsl2", lambda: True)
    spawns: list[list[str]] = []

    def _child() -> list[str]:
        spawns.append(["child"])
        return _child_printing(AMD_LINE)

    monkeypatch.setattr(probes_wsl, "child_command", _child)
    _quiet_reg(monkeypatch, tmp_path)
    expected = [WslAdapter("AMD Radeon RX 7900 XTX", 0x1002, 24 * GIB)]
    assert _REAL_ADAPTERS() == expected
    assert _REAL_ADAPTERS() == expected
    assert spawns == [["child"], ["child"]]
