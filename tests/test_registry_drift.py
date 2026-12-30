"""A registry a little ahead still loads: drift warns, strict fails."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from facetmedia.cli import main
from facetmedia.contract import _WARNINGS, add_warnings, pending_warnings
from facetmedia.registry import load_registry, validate_findings, validate_registry, warning_lines
from facetmedia.registry_types import Problem

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "registry"

LONG_SUMMARY = "x" * 121
EXIT_INVALID_INPUT = 2

DRIFT_TOML = f"""
[capabilities.ahead]
summary = "{LONG_SUMMARY}"
kind = "text"

[capabilities.ahead.preview]
viewer = "generic"

[capabilities.ahead.i18n.es]
summary = "Repite el texto."
bogus = "from the next facet"
"""

DRIFT_LINES = [
    "packages/echo/package.toml: capabilities.ahead.i18n.es.bogus: unknown",
    "packages/echo/package.toml: capabilities.ahead.summary: value: 1 to 120 characters",
]


@pytest.fixture(autouse=True)
def _clean_warnings() -> object:
    """Warning lines accumulate per process; each test starts clean."""

    token = _WARNINGS.set(())
    yield
    _WARNINGS.reset(token)


@pytest.fixture
def drift_registry(tmp_path: Path) -> Path:
    """The fixture registry plus drift: a long summary and a bogus i18n key."""
    root = tmp_path / "drift-registry"
    shutil.copytree(FIXTURES, root)
    manifest = root / "packages" / "echo" / "package.toml"
    with manifest.open("a", encoding="utf-8") as handle:
        handle.write(DRIFT_TOML)
    skill = root / "packages" / "echo" / "skill" / "SKILL.md"
    with skill.open("a", encoding="utf-8") as handle:
        handle.write("\nThe `echo.ahead` capability is the drift fixture.\n")
    return root


def test_drift_loads_and_lists_the_capability(drift_registry: Path) -> None:
    registry = load_registry(drift_registry)
    capability = registry.capability("echo.ahead")
    assert capability.summary == LONG_SUMMARY
    assert capability.i18n == {"es": "Repite el texto."}
    assert "echo.ahead" in [item.id for item in registry.capabilities()]
    assert pending_warnings() == DRIFT_LINES


def test_drift_warns_once_per_command(
    drift_registry: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FACET_REGISTRY", str(drift_registry))
    assert main(["describe", "echo.ahead", "--json"]) == 0
    out = capsys.readouterr()
    envelope = json.loads(out.out)
    assert envelope["ok"] is True
    assert envelope["data"]["summary"] == LONG_SUMMARY
    assert envelope["warnings"] == DRIFT_LINES
    for line in DRIFT_LINES:
        assert out.err.count(f"warning: {line}") == 1


def test_validate_reports_drift_as_warnings(drift_registry: Path) -> None:
    errors, warnings = validate_findings(drift_registry)
    assert errors == []
    assert {(item.file, item.key, item.problem) for item in warnings} == {
        ("packages/echo/package.toml", "capabilities.ahead.summary", "value: 1 to 120 characters"),
        ("packages/echo/package.toml", "capabilities.ahead.i18n.es.bogus", "unknown"),
    }


def test_strict_validation_reports_drift_as_errors(drift_registry: Path) -> None:
    errors, warnings = validate_findings(drift_registry, strict=True)
    assert warnings == []
    assert {(item.file, item.key, item.problem) for item in errors} == {
        ("packages/echo/package.toml", "capabilities.ahead.summary", "value: 1 to 120 characters"),
        ("packages/echo/package.toml", "capabilities.ahead.i18n.es.bogus", "unknown"),
    }


def test_warning_lines_group_keys_per_file_and_problem() -> None:
    warnings = [
        Problem("packages/a/package.toml", "capabilities.x.b", "unknown"),
        Problem("packages/a/package.toml", "capabilities.x.a", "unknown"),
        Problem("packages/a/package.toml", "capabilities.y.summary", "value: 1 to 120 characters"),
    ]
    assert warning_lines(warnings) == [
        "packages/a/package.toml: capabilities.x.a, capabilities.x.b: unknown",
        "packages/a/package.toml: capabilities.y.summary: value: 1 to 120 characters",
    ]


def test_add_warnings_dedupes() -> None:
    add_warnings(["packages/a/package.toml: k: unknown"])
    add_warnings(["packages/a/package.toml: k: unknown", "packages/b/package.toml: k: unknown"])
    assert pending_warnings() == [
        "packages/a/package.toml: k: unknown",
        "packages/b/package.toml: k: unknown",
    ]


def test_validate_cli_exit_0_and_strict_exit_2(
    drift_registry: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["registry", "validate", str(drift_registry)]) == 0
    err = capsys.readouterr().err
    for line in DRIFT_LINES:
        assert f"warning: {line}" in err
    assert main(["registry", "validate", str(drift_registry), "--strict"]) == EXIT_INVALID_INPUT
    err = capsys.readouterr().err
    assert "capabilities.ahead.summary" in err
    assert "capabilities.ahead.i18n.es.bogus" in err


def test_manifest_errors_still_fail(tmp_path: Path) -> None:
    (tmp_path / "index.toml").write_text(
        'version = 1\n[[packages]]\nname = "bad"\n', encoding="utf-8"
    )
    pkg_dir = tmp_path / "packages" / "bad"
    pkg_dir.mkdir(parents=True)
    (pkg_dir / "package.toml").write_text('name = "bad"\nversion = "x"\n', encoding="utf-8")
    with pytest.raises(Exception, match="description"):
        load_registry(tmp_path)
    assert validate_registry(tmp_path)
