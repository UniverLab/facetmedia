"""``[requirements] experimental_vendors``: the manifest key and its warning.

The sysfs helpers below are copies of the ones in ``test_gpu_amd.py``; the two
files stay independent so either can change without the other.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
from pathlib import Path

import pytest

import facetmedia.doctor as doctor_module
import facetmedia.probes as probes_module
from facetmedia import plan, probes_experimental, run
from facetmedia.home import Home
from facetmedia.manifest import RegistryLoader
from facetmedia.registry import load_registry
from facetmedia.registry_types import Package

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "registry"
GIB = 1024 * 1024 * 1024
AMD_24G = 24 * GIB
AMD_RX_NAME = "AMD Radeon RX 7900 XTX"
NVIDIA_TEXT = "NVIDIA GeForce RTX 5060, 8151 MiB, 931 MiB"
AMD_NOTICE = "echo is experimental on AMD GPUs: it has not been run on this card yet"
NVIDIA_NOTICE = "echo is experimental on NVIDIA GPUs: it has not been run on this card yet"
BOTH_VENDORS = ("nvidia", "amd")


def _card(root: Path, name: str, *, vram_total: int) -> None:
    """A ``card<N>/device`` folder shaped like the amdgpu sysfs entry."""
    device = root / name / "device"
    device.mkdir(parents=True)
    (device / "vendor").write_text("0x1002\n", encoding="utf-8")
    (device / "device").write_text("0x744c\n", encoding="utf-8")
    (device / "mem_info_vram_total").write_text(f"{vram_total}\n", encoding="utf-8")
    (device / "mem_info_vram_used").write_text("0\n", encoding="utf-8")
    (device / "product_name").write_text(AMD_RX_NAME + "\n", encoding="utf-8")


@pytest.fixture
def sysfs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """An empty fake sysfs root with no NVIDIA card and no pci.ids database."""
    root = tmp_path / "drm"
    root.mkdir()
    monkeypatch.setattr(probes_module, "SYSFS_ROOT", root)
    monkeypatch.setattr(probes_module, "PCI_IDS_PATHS", (tmp_path / "absent.ids",))
    monkeypatch.setattr(probes_module, "_nvidia_text", lambda: None)
    return root


@pytest.fixture
def home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Home:
    """A scratch FACET_HOME so nothing touches the user's own home."""
    monkeypatch.setenv("FACET_HOME", str(tmp_path / "facet-home"))
    return Home(tmp_path / "facet-home")


def _amd_machine(monkeypatch: pytest.MonkeyPatch, sysfs: Path) -> None:
    _card(sysfs, "card0", vram_total=AMD_24G)


def _nvidia_machine(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(probes_module, "_nvidia_text", lambda: NVIDIA_TEXT)


def _package(**changes: object) -> Package:
    package = load_registry(FIXTURES).packages["echo"]
    requirements = dataclasses.replace(package.requirements, **changes)
    return dataclasses.replace(package, requirements=requirements)


def _experimental_amd() -> Package:
    return _package(gpu=True, gpu_vendors=BOTH_VENDORS, experimental_vendors=("amd",))


def _readiness() -> dict[str, dict[str, object]]:
    return {
        name: {"ok": True, "detail": "", "fix": "", "severity": "error"}
        for name in ("installed", "models", "browser", "ffmpeg", "node", "shared_modules")
    }


# The manifest key -------------------------------------------------------------


def test_manifest_accepts_experimental_vendors_from_gpu_vendors(tmp_path: Path) -> None:
    loader = RegistryLoader(tmp_path)
    table = {"gpu": True, "gpu_vendors": list(BOTH_VENDORS), "experimental_vendors": ["amd"]}
    requirements = loader.requirements({"requirements": table}, "package.toml")
    assert requirements.experimental_vendors == ("amd",)
    assert loader.problems == []


def test_manifest_defaults_experimental_vendors_to_empty(tmp_path: Path) -> None:
    loader = RegistryLoader(tmp_path)
    requirements = loader.requirements({"requirements": {"gpu": True}}, "package.toml")
    assert requirements.experimental_vendors == ()
    assert loader.problems == []


@pytest.mark.parametrize(
    "table",
    [
        {"gpu": True, "experimental_vendors": ["amd"]},
        {"gpu": False, "experimental_vendors": ["nvidia"]},
        {"gpu": True, "gpu_vendors": list(BOTH_VENDORS), "experimental_vendors": ["vulkan"]},
        {"gpu": True, "gpu_vendors": list(BOTH_VENDORS), "experimental_vendors": "amd"},
    ],
)
def test_manifest_rejects_bad_experimental_vendors(tmp_path: Path, table: dict) -> None:
    loader = RegistryLoader(tmp_path)
    loader.requirements({"requirements": table}, "package.toml")
    problems = [(p.file, p.key, p.problem) for p in loader.problems]
    problem = "type" if isinstance(table["experimental_vendors"], str) else "value"
    assert problems == [("package.toml", "requirements.experimental_vendors", problem)]


# The notice -------------------------------------------------------------------


def test_notice_names_the_amd_card(monkeypatch: pytest.MonkeyPatch, sysfs: Path) -> None:
    _amd_machine(monkeypatch, sysfs)
    assert probes_experimental.experimental_notice(_experimental_amd()) == AMD_NOTICE


def test_notice_is_silent_on_an_nvidia_card(monkeypatch: pytest.MonkeyPatch, sysfs: Path) -> None:
    _nvidia_machine(monkeypatch)
    assert probes_experimental.experimental_notice(_experimental_amd()) is None


def test_notice_names_an_nvidia_card_when_nvidia_is_experimental(
    monkeypatch: pytest.MonkeyPatch, sysfs: Path
) -> None:
    _nvidia_machine(monkeypatch)
    package = _package(gpu=True, gpu_vendors=BOTH_VENDORS, experimental_vendors=("nvidia",))
    assert probes_experimental.experimental_notice(package) == NVIDIA_NOTICE


def test_no_key_prints_nothing_and_never_probes(
    monkeypatch: pytest.MonkeyPatch, sysfs: Path
) -> None:
    _amd_machine(monkeypatch, sysfs)

    def refuse(vendors: tuple[str, ...]) -> None:
        raise AssertionError("a package without the key must not probe the GPU")

    monkeypatch.setattr(probes_module, "gpu_for", refuse)
    package = _package(gpu=True, gpu_vendors=BOTH_VENDORS)
    assert probes_experimental.experimental_notice(package) is None
    assert probes_experimental.plan_notices([package]) == []


# plan --plan ------------------------------------------------------------------


def _plan_args(*, as_json: bool) -> argparse.Namespace:
    return argparse.Namespace(plan=True, json=as_json, cpu=False, tier=None)


def _plan_envelope(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], home: Home
) -> dict[str, object]:
    package = _experimental_amd()
    monkeypatch.setattr(plan, "build_plan", lambda *args, **kwargs: [])
    plan._planned_pull(_plan_args(as_json=True), home, [package], confirmed=True)
    envelope = json.loads(capsys.readouterr().out)
    assert isinstance(envelope, dict)
    return envelope


def test_plan_json_carries_the_notice_on_an_amd_card(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    sysfs: Path,
    home: Home,
) -> None:
    _amd_machine(monkeypatch, sysfs)
    envelope = _plan_envelope(monkeypatch, capsys, home)
    assert envelope["data"]["warnings"] == [AMD_NOTICE]
    assert envelope["ok"] is True


def test_plan_human_output_prints_the_notice_to_stderr(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    sysfs: Path,
    home: Home,
) -> None:
    _amd_machine(monkeypatch, sysfs)
    monkeypatch.setattr(plan, "build_plan", lambda *args, **kwargs: [])
    plan._planned_pull(_plan_args(as_json=False), home, [_experimental_amd()], confirmed=True)
    assert AMD_NOTICE in capsys.readouterr().err


def test_plan_json_is_silent_on_an_nvidia_card(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    sysfs: Path,
    home: Home,
) -> None:
    _nvidia_machine(monkeypatch)
    envelope = _plan_envelope(monkeypatch, capsys, home)
    assert "plan" in envelope["data"]
    assert "warnings" not in envelope["data"]


# doctor <package> -------------------------------------------------------------


def _doctor_section(monkeypatch: pytest.MonkeyPatch, package: Package, home: Home) -> dict:
    monkeypatch.setattr(doctor_module, "machine_checks", lambda pkg, h: (_readiness(), []))
    monkeypatch.setattr(doctor_module, "package_doctor", lambda *args: ([], None, []))
    section = doctor_module._package_section(package, home, "doctor-1", "quick", "")
    return section.as_data()


def test_doctor_section_warns_on_an_amd_card(
    monkeypatch: pytest.MonkeyPatch, sysfs: Path, home: Home
) -> None:
    _amd_machine(monkeypatch, sysfs)
    assert _doctor_section(monkeypatch, _experimental_amd(), home)["warnings"] == [AMD_NOTICE]


def test_doctor_section_is_silent_on_an_nvidia_card(
    monkeypatch: pytest.MonkeyPatch, sysfs: Path, home: Home
) -> None:
    _nvidia_machine(monkeypatch)
    assert "warnings" not in _doctor_section(monkeypatch, _experimental_amd(), home)


# run ----------------------------------------------------------------------------


def _run_gate(monkeypatch: pytest.MonkeyPatch, package: Package) -> list[str]:
    monkeypatch.setattr(run.doctor, "requirement_errors", lambda *args, **kwargs: ([], []))
    return run._require_machine(package, "run-1")


def test_run_gate_warns_on_an_amd_card(
    monkeypatch: pytest.MonkeyPatch, sysfs: Path, home: Home, capsys: pytest.CaptureFixture[str]
) -> None:
    _amd_machine(monkeypatch, sysfs)
    warnings = _run_gate(monkeypatch, _experimental_amd())
    assert warnings == [AMD_NOTICE]
    assert AMD_NOTICE in capsys.readouterr().err


def test_run_gate_is_silent_on_an_nvidia_card(
    monkeypatch: pytest.MonkeyPatch, sysfs: Path, home: Home
) -> None:
    _nvidia_machine(monkeypatch)
    assert _run_gate(monkeypatch, _experimental_amd()) == []
