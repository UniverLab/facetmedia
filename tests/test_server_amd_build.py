"""The AMD server build and its completion marker. Fake GPU vendors; no network, no uv runs."""

from __future__ import annotations

import dataclasses
import hashlib
from pathlib import Path

import pytest
import uv

from facetmedia import env as env_module
from facetmedia import plan
from facetmedia import probes as probes_module
from facetmedia.contract import FacetError
from facetmedia.home import Home
from facetmedia.registry import load_registry
from facetmedia.registry_types import AmdBuild, Package, Server

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "registry"
REPO_URL = "https://example.invalid/tool.git"
REV = "a" * 40
ROCM_URL = "https://download.pytorch.org/whl/rocm6.2"
LOCK_TEXT = f"torch==2.5.1+rocm6.2 --hash=sha256:{'a' * 64}\n"
OTHER_LOCK_TEXT = f"torch==2.6.0+rocm6.3 --hash=sha256:{'b' * 64}\n"
REQUIREMENTS_TEXT = "torch\n"
AMD_BUILD = AmdBuild("amd.lock", ROCM_URL)


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _machine(monkeypatch: pytest.MonkeyPatch, vendor: str | None) -> None:
    """Make ``vendor`` the only GPU vendor the probes see (``None`` for no GPU)."""

    def gpu_for(vendors: tuple[str, ...]) -> probes_module.Gpu | None:
        if vendor is None or vendor not in vendors:
            return None
        return probes_module.Gpu(vendor, "card", 24576, 0)

    monkeypatch.setattr(probes_module, "gpu_for", gpu_for)
    monkeypatch.setattr(probes_module, "gpu_vendor", lambda: vendor)


def _package(
    directory: Path,
    *,
    amd: AmdBuild | None = AMD_BUILD,
    vendors: tuple[str, ...] = ("nvidia", "amd"),
    lock: str = LOCK_TEXT,
) -> Package:
    """The echo fixture on a server with its AMD build; the lock sits in ``directory``."""
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "amd.lock").write_text(lock, encoding="utf-8")
    package = load_registry(FIXTURES).packages["echo"]
    server = Server(
        REPO_URL,
        REV,
        "requirements.txt",
        ("python", "{{port}}"),
        "http://127.0.0.1:{{port}}/health",
        amd=amd,
    )
    requirements = dataclasses.replace(
        package.requirements, gpu=True, gpu_vendors=vendors, vram_gb=0.0
    )
    return dataclasses.replace(
        package, server=server, requirements=requirements, directory=directory
    )


def _checkout(tmp_path: Path) -> Path:
    target = tmp_path / "checkout"
    target.mkdir()
    (target / "requirements.txt").write_text(REQUIREMENTS_TEXT, encoding="utf-8")
    return target


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    recorded: list[list[str]] = []
    monkeypatch.setattr(env_module, "_stream_output", lambda argv, env: recorded.append(list(argv)))
    return recorded


def test_amd_machine_installs_the_lock_with_hashes_and_its_index(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, calls: list[list[str]]
) -> None:
    _machine(monkeypatch, "amd")
    package = _package(tmp_path / "pkg")
    target = _checkout(tmp_path)
    uv_bin = uv.find_uv_bin()

    env_module._server_build(Home.from_env(), target, package, package.server)

    assert calls == [
        [uv_bin, "venv", "--python", package.python, str(target / "venv")],
        [
            uv_bin,
            "pip",
            "install",
            "--python",
            str(target / "venv" / "bin" / "python"),
            "--require-hashes",
            "--no-deps",
            "--index-strategy",
            "unsafe-best-match",
            "--extra-index-url",
            ROCM_URL,
            "-r",
            str(tmp_path / "pkg" / "amd.lock"),
        ],
    ]
    assert all("requirements.txt" not in token for argv in calls for token in argv)


def test_nvidia_machine_builds_from_the_checkout_as_today(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, calls: list[list[str]]
) -> None:
    _machine(monkeypatch, "nvidia")
    package = _package(tmp_path / "pkg")
    target = _checkout(tmp_path)
    uv_bin = uv.find_uv_bin()

    env_module._server_build(Home.from_env(), target, package, package.server)

    assert calls[-1] == [
        uv_bin,
        "pip",
        "install",
        "--python",
        str(target / "venv" / "bin" / "python"),
        "-r",
        str(target / "requirements.txt"),
    ]
    assert "--require-hashes" not in calls[-1]


def test_amd_machine_without_an_amd_build_is_refused_before_any_install(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, calls: list[list[str]]
) -> None:
    _machine(monkeypatch, "amd")
    package = _package(tmp_path / "pkg", amd=None, vendors=("nvidia",))

    with pytest.raises(FacetError) as raised:
        env_module._server_build(Home.from_env(), _checkout(tmp_path), package, package.server)

    assert raised.value.code == "machine_cannot"
    assert raised.value.message == "echo does not support AMD GPUs yet (it supports: nvidia)"
    assert calls == []


def test_amd_listed_package_without_an_amd_build_is_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, calls: list[list[str]]
) -> None:
    _machine(monkeypatch, "amd")
    package = _package(tmp_path / "pkg", amd=None)

    with pytest.raises(FacetError) as raised:
        env_module._server_build(Home.from_env(), _checkout(tmp_path), package, package.server)

    assert raised.value.code == "machine_cannot"
    assert raised.value.message == "echo has no [engine.server.amd] for AMD GPUs yet"
    assert calls == []


def test_nvidia_marker_keeps_its_value(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _machine(monkeypatch, "nvidia")
    package = _package(tmp_path / "pkg")
    target = _checkout(tmp_path)

    value = env_module.server_amd.marker(package, package.server, target)

    assert value == f"{REV}\n{_sha(REQUIREMENTS_TEXT)}"


def test_amd_marker_records_vendor_lock_hash_and_index(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _machine(monkeypatch, "amd")
    package = _package(tmp_path / "pkg")
    target = _checkout(tmp_path)

    value = env_module.server_amd.marker(package, package.server, target)

    assert value == (f"{REV}\n{_sha(REQUIREMENTS_TEXT)}\namd\n{_sha(LOCK_TEXT)}\n{ROCM_URL}")


def test_marker_verifies_then_a_changed_lock_rebuilds(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _machine(monkeypatch, "amd")
    package = _package(tmp_path / "pkg")
    home = Home(tmp_path / "home")
    target = env_module.server_dir(package, home)
    target.mkdir(parents=True)
    (target / "requirements.txt").write_text(REQUIREMENTS_TEXT, encoding="utf-8")
    (target / env_module.COMPLETE).write_text(
        env_module.server_amd.marker(package, package.server, target), encoding="utf-8"
    )
    assert env_module.server_present(package, home) is True

    (tmp_path / "pkg" / "amd.lock").write_text(OTHER_LOCK_TEXT, encoding="utf-8")

    assert env_module.server_present(package, home) is False


def test_changing_vendor_rebuilds_the_server(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    package = _package(tmp_path / "pkg")
    home = Home(tmp_path / "home")
    target = env_module.server_dir(package, home)
    target.mkdir(parents=True)
    (target / "requirements.txt").write_text(REQUIREMENTS_TEXT, encoding="utf-8")
    _machine(monkeypatch, "amd")
    (target / env_module.COMPLETE).write_text(
        env_module.server_amd.marker(package, package.server, target), encoding="utf-8"
    )
    _machine(monkeypatch, "nvidia")

    assert env_module.server_present(package, home) is False
    assert env_module.server_amd.marker(package, package.server, target) == (
        f"{REV}\n{_sha(REQUIREMENTS_TEXT)}"
    )


def test_amd_only_package_on_nvidia_has_no_amd_marker(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _machine(monkeypatch, "nvidia")
    package = _package(tmp_path / "pkg", vendors=("amd",))
    target = _checkout(tmp_path)

    assert env_module.server_amd.amd_build(package) is None
    env_module.server_amd.refuse(package)
    assert env_module.server_amd.marker(package, package.server, target) == (
        f"{REV}\n{_sha(REQUIREMENTS_TEXT)}"
    )


def test_plan_refuses_amd_listed_package_without_an_amd_build(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _machine(monkeypatch, "amd")
    package = _package(tmp_path / "pkg", amd=None)
    cards = (probes_module.Gpu("amd", "Radeon", 24576, 0),)
    machine = plan.Machine(cpu=False, gpu_mib=24576, ram_gb=64.0, gpus=cards)

    reason = plan.requirement_reason(package, machine, Home(tmp_path / "home"))

    assert reason == "echo has no [engine.server.amd] for AMD GPUs yet"
