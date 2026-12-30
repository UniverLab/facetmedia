"""Capability discovery keys: task, recommended tiers, when and timing."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from facetmedia import introspect
from facetmedia.registry import load_registry, validate_registry
from facetmedia.registry_types import TASKS, TIERS

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "registry"

BASE = """name = "pkg"
version = "0.1.0"
requires_facet = ">=0.1.0b1,<0.2"
protocol = 1
provider = "test"
tool_name = "Test"
description = "a test package"
facet = "text"

[engine]
type = "python-env"
python = "3.12"

[transport]
type = "cli"
entry = "runner.py"

[requirements]
gpu = false
ram_gb = 1
disk_gb = 1
"""

CAPABILITY_HEAD = """
[capabilities.speech]
kind = "audio"
"""


def _manifest(summary: str = '"speaks"', extra: str = "") -> str:
    return (
        BASE
        + CAPABILITY_HEAD
        + f"summary = {summary}\n"
        + extra
        + '\n[capabilities.speech.preview]\nviewer = "generic"\n'
    )


def _problems(manifest: str, root: Path) -> set[tuple[str, str, str]]:
    (root / "index.toml").write_text('version = 1\n[[packages]]\nname = "pkg"\n')
    pkg_dir = root / "packages" / "pkg"
    pkg_dir.mkdir(parents=True)
    (pkg_dir / "package.toml").write_text(manifest, encoding="utf-8")
    for name in ("pyproject.toml", "uv.lock", "runner.py"):
        (pkg_dir / name).write_text("", encoding="utf-8")
    return {
        (problem["file"], problem["key"], problem["problem"]) for problem in validate_registry(root)
    }


def _tasks_message() -> str:
    return f"value: one of {', '.join(sorted(TASKS))}"


def _tiers_message() -> str:
    return f"value: one of {', '.join(sorted(TIERS))}"


ERROR_CASES = [
    pytest.param(
        _manifest(extra='task = "dance"\n'),
        "capabilities.speech.task",
        _tasks_message(),
        id="bad-task",
    ),
    pytest.param(
        _manifest(extra="task = 5\n"),
        "capabilities.speech.task",
        "type",
        id="task-type",
    ),
    pytest.param(
        _manifest(extra="[capabilities.speech.recommended]\ncpu = true\n"),
        "capabilities.speech.recommended.cpu",
        _tiers_message(),
        id="bad-tier",
    ),
    pytest.param(
        _manifest(extra="[capabilities.speech.recommended]\nno-gpu = false\n"),
        "capabilities.speech.recommended.no-gpu",
        "value: must be true",
        id="recommended-not-true",
    ),
    pytest.param(
        _manifest(extra='recommended = "no-gpu"\n'),
        "capabilities.speech.recommended",
        "type",
        id="recommended-type",
    ),
    pytest.param(
        _manifest(extra=f'when = "{"x" * 161}"\n'),
        "capabilities.speech.when",
        "value: 1 to 160 characters",
        id="when-long",
    ),
    pytest.param(
        _manifest(extra="when = 5\n"),
        "capabilities.speech.when",
        "type",
        id="when-type",
    ),
    pytest.param(
        _manifest(summary=f'"{"x" * 121}"'),
        "capabilities.speech.summary",
        "value: 1 to 120 characters",
        id="summary-long",
    ),
    pytest.param(
        _manifest(extra="timing = 5\n"),
        "capabilities.speech.timing",
        "type",
        id="timing-type",
    ),
    pytest.param(
        _manifest(extra=f'timing = "{"x" * 241}"\n'),
        "capabilities.speech.timing",
        "value: 1 to 240 characters",
        id="timing-long",
    ),
]


@pytest.mark.parametrize(("manifest", "key", "problem"), ERROR_CASES)
def test_capability_meta_problems(manifest: str, key: str, problem: str, tmp_path: Path) -> None:
    assert ("packages/pkg/package.toml", key, problem) in _problems(manifest, tmp_path)


def _write_package(manifest: str, root: Path, name: str = "pkg") -> None:
    pkg_dir = root / "packages" / name
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / "package.toml").write_text(manifest, encoding="utf-8")
    for filename in ("pyproject.toml", "uv.lock", "runner.py"):
        (pkg_dir / filename).write_text("", encoding="utf-8")


def _write_index(root: Path, *names: str) -> None:
    lines = ["version = 1"]
    for name in names:
        lines.append("[[packages]]")
        lines.append(f'name = "{name}"')
    (root / "index.toml").write_text("\n".join(lines) + "\n", encoding="utf-8")


DECLARED = _manifest(
    extra="""task = "narrate"
when = "Use it for a single dry narrator over slides."
timing = "12s for 500 words on a laptop (2026-12)."

[capabilities.speech.recommended]
no-gpu = true

[capabilities.speech.i18n.es]
summary = "Habla."
timing = "12 s para 500 palabras en un portatil (2026-12)."
"""
)


def test_declared_fields_load(tmp_path: Path) -> None:
    _write_index(tmp_path, "pkg")
    _write_package(DECLARED, tmp_path)
    (capability,) = load_registry(tmp_path).package("pkg").capabilities
    assert capability.task == "narrate"
    assert capability.recommended == {"no-gpu": True}
    assert capability.when == "Use it for a single dry narrator over slides."
    assert capability.timing == "12s for 500 words on a laptop (2026-12)."
    assert capability.timing_i18n == {"es": "12 s para 500 palabras en un portatil (2026-12)."}


def test_declared_fields_surface_in_list_and_describe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_index(tmp_path, "pkg")
    _write_package(DECLARED, tmp_path)
    monkeypatch.setenv("FACET_REGISTRY", str(tmp_path))
    rows = introspect.list_data(available=True)["packages"]
    (row,) = [item for item in rows if item["name"] == "pkg"]
    (capability_row,) = row["capabilities"]
    assert capability_row["task"] == "narrate"
    assert capability_row["recommended"] == ["no-gpu"]
    assert capability_row["when"] == "Use it for a single dry narrator over slides."
    assert capability_row["timing"] == "12s for 500 words on a laptop (2026-12)."
    data = introspect.describe_data("pkg.speech")
    assert data["task"] == "narrate"
    assert data["recommended"] == ["no-gpu"]
    assert data["when"] == "Use it for a single dry narrator over slides."
    assert data["timing"] == "12s for 500 words on a laptop (2026-12)."
    assert data["timing_i18n"] == {"es": "12 s para 500 palabras en un portatil (2026-12)."}


def _copied_registry(tmp_path: Path) -> Path:
    registry = tmp_path / "registry"
    shutil.copytree(FIXTURES, registry)
    return registry


def _declare(path: Path, capability: str, task: str) -> None:
    text = path.read_text(encoding="utf-8")
    text = text.replace(f"[{capability}]\n", f'[{capability}]\ntask = "{task}"\n')
    text += f"\n[{capability}.recommended]\nno-gpu = true\n"
    path.write_text(text, encoding="utf-8")


def test_duplicate_recommended_names_both_packages(tmp_path: Path) -> None:
    registry = _copied_registry(tmp_path)
    _declare(registry / "packages" / "echo" / "package.toml", "capabilities.text", "narrate")
    _declare(registry / "packages" / "termsy" / "package.toml", "capabilities.make", "narrate")
    problems = {
        (problem["file"], problem["key"], problem["problem"])
        for problem in validate_registry(registry)
    }
    assert (
        "packages/termsy/package.toml",
        "capabilities.make.recommended.no-gpu",
        "already recommended for no-gpu: echo.text",
    ) in problems
    loaded = load_registry(registry)
    assert loaded.package("echo").capabilities[0].recommended == {"no-gpu": True}
    assert loaded.package("termsy").capabilities[0].recommended == {"no-gpu": True}


def test_undeclared_capability_rows_are_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FACET_REGISTRY", str(FIXTURES))
    rows = introspect.list_data(available=True)["packages"]
    (row,) = [item for item in rows if item["name"] == "echo"]
    assert row["capabilities"] == [
        {
            "id": "echo.text",
            "summary": "Echo text back, repeated.",
            "kind": "text",
            "paid": False,
        }
    ]
    data = introspect.describe_data("echo.text")
    assert {"task", "recommended", "when", "timing", "timing_i18n"}.isdisjoint(data)
