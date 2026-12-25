"""A stale shared module makes an installed package stale, everywhere it is decided.

Registry A and registry B are the same fixture except ``lib/textnorm.py``, the
shared module echo declares in ``uses``. Echo is installed from A; then
``FACET_REGISTRY`` points at B. ``run``, ``--no-pull``, the plan, ``check`` and
``doctor`` must all treat that exactly like a changed package file.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from facetmedia import env as env_module
from facetmedia import shared as shared_module
from facetmedia.cli import main
from facetmedia.home import Home
from facetmedia.registry import load_registry

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "registry"
EXIT_NOT_INSTALLED = 7
ALREADY = "already installed"
STALE_MESSAGE = "echo 0.1.0 changed in the registry since it was installed"
STALE_HINT = "run facet pull echo, or drop --no-pull"


@pytest.fixture
def registries(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    """Registry A (the fixture as is) and B (its shared module changed)."""
    monkeypatch.setenv("FACET_HOME", str(tmp_path / "facet-home"))
    registry_a = tmp_path / "registry-a"
    registry_b = tmp_path / "registry-b"
    shutil.copytree(FIXTURES, registry_a)
    shutil.copytree(FIXTURES, registry_b)
    # A comment only: the fingerprint changes, echo's output does not.
    module = registry_b / "lib" / "textnorm.py"
    module.write_text(
        module.read_text(encoding="utf-8") + "# edited in registry B\n", encoding="utf-8"
    )
    monkeypatch.setenv("FACET_REGISTRY", str(registry_a))
    return registry_a, registry_b


def _envelope(capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    parsed: Any = json.loads(capsys.readouterr().out)
    assert isinstance(parsed, dict)
    return parsed


def _data(envelope: dict[str, Any]) -> dict[str, Any]:
    data = envelope["data"]
    assert isinstance(data, dict)
    return data


def _error(envelope: dict[str, Any]) -> dict[str, Any]:
    assert envelope["ok"] is False
    error: dict[str, Any] = envelope["error"]
    return error


def _piece(directory: Path) -> Path:
    piece = directory / "piece.toml"
    piece.write_text('[inputs]\ntext = "hello"\nrepeat = 2\n', encoding="utf-8")
    return piece


def _install_from_a(capsys: pytest.CaptureFixture[str], registry_b: Path) -> Path:
    """Install echo from registry A; then point FACET_REGISTRY at B. Returns B."""
    assert main(["pull", "echo", "--json"]) == 0
    assert _data(_envelope(capsys))["already_installed"] is False
    return registry_b


def _switch(monkeypatch: pytest.MonkeyPatch, registry: Path) -> None:
    monkeypatch.setenv("FACET_REGISTRY", str(registry))


def test_run_pulls_again_when_a_shared_module_changed(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    registries: tuple[Path, Path],
) -> None:
    _, registry_b = registries
    _install_from_a(capsys, registry_b)
    _switch(monkeypatch, registry_b)
    package = load_registry(registry_b).packages["echo"]
    env_dir = Home.from_env().env_dir("echo", "0.1.0")
    assert not shared_module.matches(package, env_dir)

    code = main(
        ["run", "echo.text", str(_piece(tmp_path)), "--out", str(tmp_path / "out"), "--json"]
    )
    assert code == 0
    assert _data(_envelope(capsys))["pulled"] is True
    marker = (env_dir / ".registry").read_text(encoding="utf-8").strip()
    assert marker == shared_module.fingerprint(package)


def test_run_no_pull_refuses_a_stale_shared_module(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    registries: tuple[Path, Path],
) -> None:
    _, registry_b = registries
    _install_from_a(capsys, registry_b)
    _switch(monkeypatch, registry_b)
    env_dir = Home.from_env().env_dir("echo", "0.1.0")
    before = (env_dir / ".registry").read_text(encoding="utf-8")

    code = main(["run", "echo.text", str(_piece(tmp_path)), "--no-pull", "--json"])
    error = _error(_envelope(capsys))
    assert code == EXIT_NOT_INSTALLED
    assert error["code"] == "not_installed"
    assert error["message"] == STALE_MESSAGE
    assert error["hint"] == STALE_HINT
    # Refusing touches nothing: the environment still carries registry A's marker.
    assert (env_dir / ".registry").read_text(encoding="utf-8") == before


def test_plan_pulls_instead_of_reporting_already_installed(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    registries: tuple[Path, Path],
) -> None:
    _, registry_b = registries
    _install_from_a(capsys, registry_b)
    _switch(monkeypatch, registry_b)

    assert main(["pull", "--package", "echo", "--plan", "--json"]) == 0
    entries = _data(_envelope(capsys))["plan"]
    assert isinstance(entries, list)
    assert entries[0]["reason"] != ALREADY
    assert entries[0]["install"] is True


def test_check_refuses_an_asset_when_a_shared_module_changed(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    registries: tuple[Path, Path],
) -> None:
    _, registry_b = registries
    assert main(["pull", "echo", "--json"]) == 0
    capsys.readouterr()
    out = tmp_path / "out"
    assert main(["run", "echo.text", str(_piece(tmp_path)), "--out", str(out), "--json"]) == 0
    capsys.readouterr()
    _switch(monkeypatch, registry_b)

    code = main(["check", str(out / "echo.txt"), "--json"])
    error = _error(_envelope(capsys))
    assert code == EXIT_NOT_INSTALLED
    assert error["code"] == "not_installed"
    assert error["message"] == STALE_MESSAGE


def test_doctor_fails_when_a_shared_module_changed(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    registries: tuple[Path, Path],
) -> None:
    _, registry_b = registries
    _install_from_a(capsys, registry_b)
    _switch(monkeypatch, registry_b)

    code = main(["doctor", "echo.text", "--json"])
    data = _data(_envelope(capsys))
    assert code == EXIT_NOT_INSTALLED
    section = data["packages"]["echo"]
    assert section["installed"] is False
    assert section["readiness"]["installed"]["ok"] is False


def test_package_with_uses_and_a_matching_marker_is_not_stale(
    capsys: pytest.CaptureFixture[str], registries: tuple[Path, Path]
) -> None:
    registry_a, _ = registries
    assert main(["pull", "echo", "--json"]) == 0
    capsys.readouterr()
    home = Home.from_env()
    package = load_registry(registry_a).packages["echo"]
    assert package.uses
    assert env_module.package_stale(package, home) is False


def test_package_with_uses_and_a_missing_package_marker_is_stale(
    capsys: pytest.CaptureFixture[str], registries: tuple[Path, Path]
) -> None:
    registry_a, _ = registries
    assert main(["pull", "echo", "--json"]) == 0
    capsys.readouterr()
    home = Home.from_env()
    package = load_registry(registry_a).packages["echo"]
    marker = home.env_dir("echo", "0.1.0") / ".package"
    original = marker.read_bytes()
    marker.unlink()
    try:
        assert env_module.package_stale(package, home) is True
    finally:
        marker.write_bytes(original)


def _paid_piece(directory: Path) -> Path:
    piece = directory / "paid-piece.toml"
    piece.write_text('[inputs]\ntext = "hello"\n', encoding="utf-8")
    return piece


PAID_FIXTURES = Path(__file__).resolve().parent / "fixtures" / "paid-registry"


@pytest.fixture
def paid_registries(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    """Paid registries A and B: paidecho uses textnorm, which differs in B."""
    monkeypatch.setenv("FACET_HOME", str(tmp_path / "facet-home"))
    shared_lib = FIXTURES / "lib" / "textnorm.py"
    registries: list[Path] = []
    for name in ("paid-a", "paid-b"):
        root = tmp_path / name
        shutil.copytree(PAID_FIXTURES, root)
        manifest = root / "packages" / "paidecho" / "package.toml"
        manifest.write_text(
            manifest.read_text(encoding="utf-8").replace(
                'facet = "text"', 'facet = "text"\nuses = ["textnorm"]', 1
            ),
            encoding="utf-8",
        )
        (root / "lib").mkdir()
        shutil.copy(shared_lib, root / "lib" / "textnorm.py")
        registries.append(root)
    module = registries[1] / "lib" / "textnorm.py"
    module.write_text(
        module.read_text(encoding="utf-8") + "# edited in registry B\n", encoding="utf-8"
    )
    monkeypatch.setenv("FACET_REGISTRY", str(registries[0]))
    return registries[0], registries[1]


def test_run_dry_run_refreshes_a_stale_shared_module(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    paid_registries: tuple[Path, Path],
) -> None:
    """A paid capability's dry run refreshes the stale copy and never says 'already installed'."""
    _, registry_b = paid_registries
    assert main(["pull", "paidecho", "--json"]) == 0
    capsys.readouterr()
    _switch(monkeypatch, registry_b)
    package = load_registry(registry_b).packages["paidecho"]
    env_dir = Home.from_env().env_dir("paidecho", "0.1.0")
    assert not shared_module.matches(package, env_dir)

    code = main(
        [
            "run",
            "paidecho.render",
            str(_paid_piece(tmp_path)),
            "--out",
            str(tmp_path / "out"),
            "--dry-run",
            "--json",
        ]
    )
    data = _data(_envelope(capsys))
    assert code == 0
    assert data["pulled"] is True
    assert ALREADY not in json.dumps(data)
    marker = (env_dir / ".registry").read_text(encoding="utf-8").strip()
    assert marker == shared_module.fingerprint(package)
