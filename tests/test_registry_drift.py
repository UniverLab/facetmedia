"""A registry a little ahead still loads: consumers stay silent, validate lists it."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from facetmedia import doctor as doctor_module
from facetmedia import plan
from facetmedia import update as update_module
from facetmedia.cli import main
from facetmedia.contract import _WARNINGS, add_warnings, pending_warnings
from facetmedia.home import Home
from facetmedia.registry import load_registry, validate_findings, validate_registry, warning_lines
from facetmedia.registry_notice import (
    announce,
    attach_doctor,
    attach_update,
    drift_count,
    drift_line,
)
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
    assert pending_warnings() == []


def test_describe_stays_silent_about_drift(
    drift_registry: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FACET_REGISTRY", str(drift_registry))
    assert main(["describe", "echo.ahead", "--json"]) == 0
    out = capsys.readouterr()
    envelope = json.loads(out.out)
    assert envelope["ok"] is True
    assert envelope["data"]["summary"] == LONG_SUMMARY
    assert "warnings" not in envelope
    assert out.err == ""


def test_consuming_commands_print_no_warning_line(
    drift_registry: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FACET_REGISTRY", str(drift_registry))
    assert main(["list", "--available"]) == 0
    out = capsys.readouterr()
    assert "echo.ahead" in out.out
    assert "warning:" not in out.out
    assert "warning:" not in out.err
    assert main(["describe", "echo.ahead"]) == 0
    out = capsys.readouterr()
    assert out.out.startswith(f"summary: {LONG_SUMMARY}")
    assert "warning:" not in out.out
    assert "warning:" not in out.err


def test_pull_plan_prints_no_warning_line(
    drift_registry: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FACET_REGISTRY", str(drift_registry))
    monkeypatch.setattr(plan.env, "pull", _fake_pull)
    monkeypatch.setattr(plan.probes, "gpu_total_mib", lambda: None)
    monkeypatch.setattr(plan.probes, "gpus", lambda: [])
    monkeypatch.setattr(plan.probes, "mem_total_gb", lambda: 8.0)
    assert main(["pull", "text", "--plan"]) == 0
    out = capsys.readouterr()
    assert "warning:" not in out.out
    assert "warning:" not in out.err


def _fake_pull(package, home, verify_models=False, run_id="", progress=None) -> dict[str, object]:
    """A pull that installs nothing, as in test_pull_plan's fake_pull."""
    return {
        "package": package.name,
        "version": package.version,
        "env": "env",
        "python": "3.12",
        "already_installed": False,
        "downloaded_bytes": 10,
        "seconds": 0.0,
        "models": [],
    }


def test_announce_queues_the_count_line() -> None:
    announce({"registry_warnings": 2})
    assert pending_warnings() == [drift_line(2)]


def test_announce_queues_nothing_without_drift() -> None:
    announce({"registry_warnings": 0})
    assert pending_warnings() == []
    announce({})
    assert pending_warnings() == []


def test_drift_count_counts_both_cases(drift_registry: Path) -> None:
    assert drift_count(drift_registry) == len(DRIFT_LINES)


def test_drift_line_names_the_validate_command() -> None:
    assert drift_line(2) == "registry has 2 warning(s); list them with `facet registry validate`"


def test_attach_update_counts_drift_and_queues_one_line(
    drift_registry: Path, tmp_path: Path
) -> None:
    home = Home(tmp_path / "facet-home")
    shutil.copytree(drift_registry, home.registry_dir("driftcommit"))
    data: dict[str, object] = {"commit": "driftcommit"}
    attach_update(data, home)
    assert data["registry_warnings"] == len(DRIFT_LINES)
    assert pending_warnings() == [drift_line(len(DRIFT_LINES))]


def test_attach_update_ignores_a_result_without_a_commit(tmp_path: Path) -> None:
    data: dict[str, object] = {"ref": "main"}
    attach_update(data, Home(tmp_path / "facet-home"))
    assert "registry_warnings" not in data
    assert pending_warnings() == []


def test_attach_doctor_counts_drift(
    drift_registry: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(doctor_module, "_registry_path", lambda home: drift_registry)
    data: dict[str, object] = {}
    attach_doctor(data, Home(tmp_path / "facet-home"))
    assert data["registry_warnings"] == len(DRIFT_LINES)
    assert pending_warnings() == [drift_line(len(DRIFT_LINES))]


def test_attach_doctor_is_silent_without_a_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(doctor_module, "_registry_path", lambda home: None)
    data: dict[str, object] = {}
    attach_doctor(data, Home(tmp_path / "facet-home"))
    assert data["registry_warnings"] == 0
    assert pending_warnings() == []


def test_update_command_carries_the_drift_count(
    drift_registry: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    home = Home.from_env()
    shutil.copytree(drift_registry, home.registry_dir("driftcommit"))

    def _fake_update(
        home_arg: Home, ref: str | None = None, *, ref_source: str | None = None
    ) -> dict[str, object]:
        return {"commit": "driftcommit", "ref": "main", "previous_commit": None, "packages": []}

    monkeypatch.setattr(update_module, "update_registry", _fake_update)
    assert main(["update", "--json"]) == 0
    out = capsys.readouterr()
    envelope = json.loads(out.out)
    assert envelope["data"]["registry_warnings"] == len(DRIFT_LINES)
    assert envelope["warnings"] == [drift_line(len(DRIFT_LINES))]
    assert out.err.count("warning:") == 1
    for line in DRIFT_LINES:
        assert line not in out.out
        assert line not in out.err


def test_doctor_command_carries_the_drift_count(
    drift_registry: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FACET_REGISTRY", str(drift_registry))
    main(["doctor", "--json"])
    out = capsys.readouterr()
    envelope = json.loads(out.out)
    assert envelope["data"]["registry_warnings"] == len(DRIFT_LINES)
    assert envelope["warnings"] == [drift_line(len(DRIFT_LINES))]
    for line in DRIFT_LINES:
        assert line not in out.out


def test_doctor_human_output_prints_one_drift_line(
    drift_registry: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FACET_REGISTRY", str(drift_registry))
    main(["doctor"])
    out = capsys.readouterr()
    assert out.err.count("warning:") == 1
    assert drift_line(len(DRIFT_LINES)) in out.err
    for line in DRIFT_LINES:
        assert line not in out.err
        assert line not in out.out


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


AUTH_OBTAIN = "Stored by facet auth login; run it once, then paste nothing."
AUTH_FINDING = (
    "packages/echo/package.toml",
    "secrets[0].produced_by",
    "value: obtain says auth stores it",
)


def _secret_registry(tmp_path: Path, obtain: str, *, produced_by_auth: bool) -> Path:
    """The fixture registry plus one secret whose obtain text names the auth verb."""
    root = tmp_path / "auth-obtain-registry"
    shutil.copytree(FIXTURES, root)
    manifest = root / "packages" / "echo" / "package.toml"
    with manifest.open("a", encoding="utf-8") as handle:
        handle.write(
            '\n[[secrets]]\nname = "token"\ndescription = "the test token"\n'
            f"required = true\nobtain = {json.dumps(obtain)}\n"
        )
        if produced_by_auth:
            handle.write('produced_by = "auth"\n')
    return root


def test_auth_obtain_without_mark_is_a_strict_error(tmp_path: Path) -> None:
    errors, warnings = validate_findings(
        _secret_registry(tmp_path, AUTH_OBTAIN, produced_by_auth=False), strict=True
    )
    assert AUTH_FINDING in {(item.file, item.key, item.problem) for item in errors}
    assert warnings == []


def test_auth_obtain_without_mark_is_a_warning_that_still_loads(tmp_path: Path) -> None:
    root = _secret_registry(tmp_path, AUTH_OBTAIN, produced_by_auth=False)
    errors, warnings = validate_findings(root)
    assert errors == []
    assert AUTH_FINDING in {(item.file, item.key, item.problem) for item in warnings}
    assert load_registry(root).packages["echo"].secrets[0].obtain == AUTH_OBTAIN


@pytest.mark.parametrize(
    "obtain",
    [
        "Produced by facet auth login; run it once.",
        "stored by facet auth login.",
        "PRODUCED BY FACET AUTH LOGIN.",
    ],
)
def test_auth_obtain_phrases_are_case_insensitive(tmp_path: Path, obtain: str) -> None:
    root = _secret_registry(tmp_path, obtain, produced_by_auth=False)
    errors, warnings = validate_findings(root)
    assert errors == []
    assert AUTH_FINDING in {(item.file, item.key, item.problem) for item in warnings}
    strict_errors, strict_warnings = validate_findings(root, strict=True)
    assert strict_warnings == []
    assert AUTH_FINDING in {(item.file, item.key, item.problem) for item in strict_errors}


def test_auth_obtain_cli_warns_and_strict_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _secret_registry(tmp_path, AUTH_OBTAIN, produced_by_auth=False)
    line = "packages/echo/package.toml: secrets[0].produced_by: value: obtain says auth stores it"
    assert main(["registry", "validate", str(root)]) == 0
    assert f"warning: {line}" in capsys.readouterr().err
    assert main(["registry", "validate", str(root), "--strict"]) == EXIT_INVALID_INPUT
    err = capsys.readouterr().err
    assert line in err
    assert "warning:" not in err


def test_auth_obtain_marked_produced_by_passes(tmp_path: Path) -> None:
    root = _secret_registry(tmp_path, AUTH_OBTAIN, produced_by_auth=True)
    assert validate_findings(root) == ([], [])
    assert validate_findings(root, strict=True) == ([], [])


def test_plain_obtain_without_mark_passes(tmp_path: Path) -> None:
    root = _secret_registry(
        tmp_path, "Account settings > Security > App passwords.", produced_by_auth=False
    )
    assert validate_findings(root) == ([], [])
    assert validate_findings(root, strict=True) == ([], [])


def test_spanish_obtain_without_mark_passes(tmp_path: Path) -> None:
    root = _secret_registry(tmp_path, "Almacenado por facet auth login.", produced_by_auth=False)
    assert validate_findings(root) == ([], [])
    assert validate_findings(root, strict=True) == ([], [])
