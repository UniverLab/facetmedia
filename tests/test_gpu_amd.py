"""AMD GPU probing and vendor rules. Fake amdgpu sysfs trees; no real hardware."""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

import facetmedia.doctor as doctor_module
import facetmedia.probes as probes_module
from facetmedia import plan, runner
from facetmedia.home import Home
from facetmedia.manifest import RegistryLoader
from facetmedia.registry import load_registry
from facetmedia.registry_types import Package, Requirements

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "registry"
MIB = 1024 * 1024
GIB = 1024 * MIB
AMD_24G = 24 * GIB
AMD_8G = 8 * GIB
AMD_2G = 2 * GIB
AMD_24G_MIB = 24576
NVIDIA_5060_MIB = 8151
FREE_24G_MIB = 23552
NVIDIA_TEXT = "NVIDIA GeForce RTX 5060, 8151 MiB, 931 MiB"
NVIDIA_24G_TEXT = "NVIDIA RTX 6000, 24576 MiB, 1 MiB"
AMD_RX_NAME = "AMD Radeon RX 7900 XTX"
PCI_NAME = "Navi 31 [Radeon RX 7900 XT/7900 XTX]"
PCI_IDS = (
    "# comment\n"
    "1002  Advanced Micro Devices, Inc. [AMD/ATI]\n"
    "\t744c  Navi 31 [Radeon RX 7900 XT/7900 XTX]\n"
    "\t\t1002 0e3a  Sub device\n"
    "10de  NVIDIA Corporation\n"
    "\t2684  AD102 [GeForce RTX 4090]\n"
)


def _card(
    root: Path, name: str, *, vram_total: int | None, vram_used: int = 0, **extra: str
) -> Path:
    """A ``card<N>/device`` folder shaped like the amdgpu sysfs entry."""
    device = root / name / "device"
    device.mkdir(parents=True)
    (device / "vendor").write_text("0x1002\n", encoding="utf-8")
    (device / "device").write_text("0x744c\n", encoding="utf-8")
    if vram_total is not None:
        (device / "mem_info_vram_total").write_text(f"{vram_total}\n", encoding="utf-8")
        (device / "mem_info_vram_used").write_text(f"{vram_used}\n", encoding="utf-8")
    for filename, body in extra.items():
        (device / filename).write_text(body, encoding="utf-8")
    return device


@pytest.fixture
def sysfs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """An empty fake sysfs root with no NVIDIA card and no pci.ids database."""
    root = tmp_path / "drm"
    root.mkdir()
    monkeypatch.setattr(probes_module, "SYSFS_ROOT", root)
    monkeypatch.setattr(probes_module, "PCI_IDS_PATHS", (tmp_path / "absent.ids",))
    monkeypatch.setattr(probes_module, "_nvidia_text", lambda: None)
    return root


def _nvidia(monkeypatch: pytest.MonkeyPatch, text: str | None) -> None:
    monkeypatch.setattr(probes_module, "_nvidia_text", lambda: text)


def _amd_machine(monkeypatch: pytest.MonkeyPatch, sysfs: Path, total: int = AMD_24G) -> None:
    _card(sysfs, "card0", vram_total=total, vram_used=GIB, product_name=AMD_RX_NAME + "\n")


def _package(name: str = "echo", **changes: object) -> Package:
    package = load_registry(FIXTURES).packages[name]
    requirements = dataclasses.replace(package.requirements, **changes)
    return dataclasses.replace(package, requirements=requirements)


def test_one_amd_card_is_probed_from_sysfs(sysfs: Path) -> None:
    _card(sysfs, "card0", vram_total=AMD_24G, vram_used=GIB, product_name=AMD_RX_NAME + "\n")
    [card] = probes_module.gpus()
    assert card == probes_module.Gpu("amd", AMD_RX_NAME, 24576, 1024)
    assert card.free_mib == FREE_24G_MIB


def test_two_amd_cards_the_larger_is_the_machine_gpu(sysfs: Path) -> None:
    _card(sysfs, "card0", vram_total=AMD_8G, product_name="Small")
    _card(sysfs, "card1", vram_total=AMD_24G, product_name="Big")
    assert probes_module.gpu_total_mib() == AMD_24G_MIB
    assert probes_module.gpu_info() == "Big, 24576 MiB, 0 MiB"
    assert probes_module.gpu_vendor() == "amd"


def test_integrated_amd_part_below_four_gib_is_never_a_gpu(sysfs: Path) -> None:
    _card(sysfs, "card0", vram_total=AMD_2G, product_name="iGPU")
    assert probes_module.gpus() == []
    assert probes_module.gpu_info() is None


def test_non_amd_vendor_is_ignored(sysfs: Path) -> None:
    device = _card(sysfs, "card0", vram_total=AMD_24G)
    (device / "vendor").write_text("0x10de\n", encoding="utf-8")
    assert probes_module.gpus() == []


def test_card_without_vram_total_is_ignored(sysfs: Path) -> None:
    _card(sysfs, "card0", vram_total=None)
    assert probes_module.gpus() == []


def test_connector_entries_are_never_read(sysfs: Path) -> None:
    _card(sysfs, "card0-DP-1", vram_total=AMD_24G, product_name="Connector")
    assert probes_module.gpus() == []


def test_missing_used_memory_counts_as_zero(sysfs: Path) -> None:
    device = _card(sysfs, "card0", vram_total=AMD_24G, product_name="Solo")
    (device / "mem_info_vram_used").unlink()
    assert probes_module.gpus() == [probes_module.Gpu("amd", "Solo", 24576, 0)]


def test_name_falls_back_to_pci_ids_database(
    monkeypatch: pytest.MonkeyPatch, sysfs: Path, tmp_path: Path
) -> None:
    _card(sysfs, "card0", vram_total=AMD_24G)
    ids = tmp_path / "pci.ids"
    ids.write_text(PCI_IDS, encoding="utf-8")
    monkeypatch.setattr(probes_module, "PCI_IDS_PATHS", (ids,))
    assert probes_module.gpus()[0].name == PCI_NAME


def test_name_falls_back_to_device_id_without_database(sysfs: Path) -> None:
    _card(sysfs, "card0", vram_total=AMD_24G)
    assert probes_module.gpus()[0].name == "AMD GPU 0x744c"


def test_nvidia_wins_a_memory_tie(monkeypatch: pytest.MonkeyPatch, sysfs: Path) -> None:
    _card(sysfs, "card0", vram_total=AMD_24G, product_name="Tie")
    _nvidia(monkeypatch, NVIDIA_24G_TEXT)
    assert probes_module.gpu_vendor() == "nvidia"
    assert probes_module.gpu_info() == NVIDIA_24G_TEXT


def test_nvidia_only_machine_is_unchanged(monkeypatch: pytest.MonkeyPatch, sysfs: Path) -> None:
    _nvidia(monkeypatch, NVIDIA_TEXT)
    assert probes_module.gpu_info() == NVIDIA_TEXT
    assert probes_module.gpu_total_mib() == NVIDIA_5060_MIB
    assert probes_module.gpu_vendor() == "nvidia"


def test_larger_amd_card_is_reported_as_the_machine_gpu(
    monkeypatch: pytest.MonkeyPatch, sysfs: Path
) -> None:
    _card(sysfs, "card0", vram_total=AMD_24G, product_name="Big AMD")
    _nvidia(monkeypatch, NVIDIA_TEXT)
    assert probes_module.gpu_info() == "Big AMD, 24576 MiB, 0 MiB"
    assert probes_module.gpu_for(("nvidia",)).vendor == "nvidia"
    assert probes_module.gpu_for(("amd",)).name == "Big AMD"


def test_vendor_refusal_names_both_sides() -> None:
    refusal = probes_module.vendor_refusal("pkg", ("nvidia",), "amd")
    assert refusal == "pkg does not support AMD GPUs yet (it supports: nvidia)"
    assert probes_module.vendor_refusal("pkg", ("amd",), "nvidia") == (
        "pkg does not support NVIDIA GPUs yet (it supports: amd)"
    )
    assert probes_module.vendor_refusal("pkg", ("nvidia", "amd"), "amd") is None
    assert probes_module.vendor_refusal("pkg", ("nvidia",), None) is None


def test_plan_refuses_nvidia_only_package_on_amd_machine() -> None:
    cards = (probes_module.Gpu("amd", AMD_RX_NAME, 24576, 0),)
    machine = plan.Machine(cpu=False, gpu_mib=24576, ram_gb=64.0, gpus=cards)
    package = _package(gpu=True)
    reason = plan.requirement_reason(package, machine, Home(Path("/tmp/unused")))
    assert reason == "echo does not support AMD GPUs yet (it supports: nvidia)"


def test_plan_accepts_amd_package_on_amd_machine() -> None:
    cards = (probes_module.Gpu("amd", AMD_RX_NAME, 24576, 0),)
    machine = plan.Machine(cpu=False, gpu_mib=24576, ram_gb=64.0, gpus=cards)
    package = _package(gpu=True, gpu_vendors=("amd",), vram_gb=16.0)
    assert plan.requirement_reason(package, machine, Home(Path("/tmp/unused"))) == ""


def test_plan_checks_vram_against_the_amd_card() -> None:
    cards = (probes_module.Gpu("amd", AMD_RX_NAME, 8192, 0),)
    machine = plan.Machine(cpu=False, gpu_mib=8192, ram_gb=64.0, gpus=cards)
    package = _package(gpu=True, gpu_vendors=("amd",), vram_gb=24.0)
    reason = plan.requirement_reason(package, machine, Home(Path("/tmp/unused")))
    assert reason == "needs 24 GB VRAM, this machine has 8.00 GB"


def test_plan_refuses_amd_only_package_on_nvidia_machine() -> None:
    cards = (probes_module.Gpu("nvidia", "RTX", 8151, 0),)
    machine = plan.Machine(cpu=False, gpu_mib=8151, ram_gb=64.0, gpus=cards)
    package = _package(gpu=True, gpu_vendors=("amd",))
    reason = plan.requirement_reason(package, machine, Home(Path("/tmp/unused")))
    assert reason == "echo does not support NVIDIA GPUs yet (it supports: amd)"


def test_plan_cpu_package_is_unaffected_on_amd_machine() -> None:
    cards = (probes_module.Gpu("amd", AMD_RX_NAME, 24576, 0),)
    machine = plan.Machine(cpu=False, gpu_mib=24576, ram_gb=64.0, gpus=cards)
    package = _package(gpu=False)
    assert plan.requirement_reason(package, machine, Home(Path("/tmp/unused"))) == ""


def test_doctor_gpu_passes_for_a_supporting_package(
    monkeypatch: pytest.MonkeyPatch, sysfs: Path
) -> None:
    _amd_machine(monkeypatch, sysfs)
    package = _package(gpu=True, gpu_vendors=("amd",), vram_gb=16.0)
    check = doctor_module._gpu(package)
    assert check.ok is True
    assert "24.0 GB" in str(check.detail)


def test_doctor_gpu_refuses_a_non_supporting_package(
    monkeypatch: pytest.MonkeyPatch, sysfs: Path
) -> None:
    _amd_machine(monkeypatch, sysfs)
    package = _package(gpu=True)
    check = doctor_module._gpu(package)
    assert check.ok is False
    assert "does not support AMD GPUs yet (it supports: nvidia)" in check.detail
    assert check.error is not None
    assert check.error.code == "machine_cannot"


def test_doctor_gpu_uses_the_supported_card_on_a_hybrid_machine(
    monkeypatch: pytest.MonkeyPatch, sysfs: Path
) -> None:
    _amd_machine(monkeypatch, sysfs)
    _nvidia(monkeypatch, NVIDIA_TEXT)
    check = doctor_module._gpu(_package(gpu=True, vram_gb=4.0))
    assert check.ok is True
    assert "8.0 GB" in str(check.detail)


def test_run_gate_refuses_a_non_supporting_package(
    monkeypatch: pytest.MonkeyPatch, sysfs: Path, tmp_path: Path
) -> None:
    _amd_machine(monkeypatch, sysfs)
    errors, _ = doctor_module.requirement_errors(
        _package(gpu=True), Home(tmp_path), "run-1", timeout_warns=True
    )
    assert [error.code for error in errors] == ["machine_cannot"]
    assert "does not support AMD GPUs yet" in errors[0].message


def test_run_gate_accepts_a_supporting_package(
    monkeypatch: pytest.MonkeyPatch, sysfs: Path, tmp_path: Path
) -> None:
    _amd_machine(monkeypatch, sysfs)
    errors, _ = doctor_module.requirement_errors(
        _package(gpu=True, gpu_vendors=("amd",)), Home(tmp_path), "run-1", timeout_warns=True
    )
    assert not [error for error in errors if "GPU" in error.message]


def test_manifest_accepts_known_vendors(tmp_path: Path) -> None:
    loader = RegistryLoader(tmp_path)
    requirements = loader.requirements(
        {"requirements": {"gpu": True, "gpu_vendors": ["nvidia", "amd"]}}, "package.toml"
    )
    assert requirements.gpu_vendors == ("nvidia", "amd")
    assert loader.problems == []


def test_manifest_defaults_to_nvidia(tmp_path: Path) -> None:
    loader = RegistryLoader(tmp_path)
    requirements = loader.requirements({"requirements": {"gpu": True}}, "package.toml")
    assert requirements == Requirements(gpu=True)
    assert loader.problems == []


@pytest.mark.parametrize(
    ("table", "problem"),
    [
        ({"gpu": True, "gpu_vendors": ["vulkan"]}, "value"),
        ({"gpu": True, "gpu_vendors": []}, "value"),
        ({"gpu": False, "gpu_vendors": ["amd"]}, "value"),
        ({"gpu": True, "gpu_vendors": "amd"}, "type"),
    ],
)
def test_manifest_rejects_bad_vendors(tmp_path: Path, table: dict, problem: str) -> None:
    loader = RegistryLoader(tmp_path)
    loader.requirements({"requirements": table}, "package.toml")
    assert [(p.file, p.key, p.problem) for p in loader.problems] == [
        ("package.toml", "requirements.gpu_vendors", problem)
    ]


def test_runner_env_hides_every_gpu_for_a_cpu_package(tmp_path: Path) -> None:
    package = _package(gpu=False)
    env_vars = runner.runner_env(Home(tmp_path), package)
    assert env_vars["CUDA_VISIBLE_DEVICES"] == ""
    assert env_vars["HIP_VISIBLE_DEVICES"] == ""
    assert env_vars["ROCR_VISIBLE_DEVICES"] == ""


def test_runner_env_leaves_gpu_visible_for_a_gpu_package(tmp_path: Path) -> None:
    env_vars = runner.runner_env(Home(tmp_path), _package(gpu=True))
    assert "HIP_VISIBLE_DEVICES" not in env_vars
    assert "ROCR_VISIBLE_DEVICES" not in env_vars


def test_plan_accepts_commercial_size_card_for_a_24_gb_package() -> None:
    cards = (probes_module.Gpu("amd", AMD_RX_NAME, 24560, 0),)
    machine = plan.Machine(cpu=False, gpu_mib=24560, ram_gb=64.0, gpus=cards)
    package = _package(gpu=True, gpu_vendors=("amd",), vram_gb=24.0)
    assert plan.requirement_reason(package, machine, Home(Path("/tmp/unused"))) == ""


def test_plan_refuses_a_card_below_the_commercial_size_with_its_real_figure() -> None:
    cards = (probes_module.Gpu("amd", AMD_RX_NAME, 22528, 0),)
    machine = plan.Machine(cpu=False, gpu_mib=22528, ram_gb=64.0, gpus=cards)
    package = _package(gpu=True, gpu_vendors=("amd",), vram_gb=24.0)
    reason = plan.requirement_reason(package, machine, Home(Path("/tmp/unused")))
    assert reason == "needs 24 GB VRAM, this machine has 22.00 GB"


def test_doctor_vram_check_uses_the_commercial_size_rule() -> None:
    package = _package(gpu=True, gpu_vendors=("amd",), vram_gb=24.0)
    passing = doctor_module._vram_check(package, "Radeon RX 7900 XTX, 24560 MiB, 0 MiB")
    assert passing.ok is True
    refused = doctor_module._vram_check(package, "Radeon RX 7900 XTX, 22528 MiB, 0 MiB")
    assert refused.ok is False
    assert refused.error is not None
    assert refused.error.details["available_gb"] == round(22528 / 1024, 3)
