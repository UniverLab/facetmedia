"""A catalog's ``min_facet`` gate: an older facet keeps the catalog it already has.

Every GitHub call is served by ``tests/registry_server.FakeGitHub``; nothing
here touches the network.
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import pytest

from facetmedia import __version__, update
from facetmedia.cli import main
from facetmedia.contract import FacetError
from facetmedia.home import Home
from facetmedia.registry import load_registry, registry_dir, validate_findings
from tests.registry_server import (
    COMMIT,
    FIXTURE_ROOT,
    OTHER_COMMIT,
    FakeGitHub,
    build_archive,
)

NEWER_FACET = "99.0.0"
BLOCKED_LINE = (
    f"catalog needs facet {NEWER_FACET} or newer; run `uv tool upgrade facetmedia` to update facet"
)


def _home() -> Path:
    return Path(os.environ["FACET_HOME"])


def _state_commit() -> object:
    state = json.loads((_home() / "state" / "registry.json").read_text(encoding="utf-8"))
    return state["commit"]


def _registry_dirs() -> list[str]:
    root = _home() / "registry"
    return sorted(path.name for path in root.iterdir()) if root.is_dir() else []


def _catalog(tmp_path: Path, name: str, index_header: str) -> Path:
    """The fixture registry with ``index_header`` prepended to its index.toml."""
    root = tmp_path / name
    shutil.copytree(FIXTURE_ROOT, root)
    index = root / "index.toml"
    index.write_text(index_header + index.read_text(encoding="utf-8"), encoding="utf-8")
    return root


def _min_facet_catalog(tmp_path: Path, min_facet: str) -> Path:
    return _catalog(tmp_path, f"min-{min_facet}", f'min_facet = "{min_facet}"\n')


def _broken_catalog(tmp_path: Path) -> Path:
    """A catalog whose index version is not one facet can read."""
    root = _catalog(tmp_path, "broken-catalog", "")
    index = root / "index.toml"
    index.write_text(index.read_text(encoding="utf-8").replace("version = 1", "version = 2", 1))
    return root


def _serve_next(fake_github: FakeGitHub, root: Path, commit: str = OTHER_COMMIT) -> None:
    """Point the fake GitHub at ``root`` as the catalog for ``commit``."""
    fake_github.commit = commit
    fake_github.archive_commit = commit
    fake_github.archive = build_archive(root)


def _first_install(fake_github: FakeGitHub) -> dict[str, object]:
    """Install the plain fixture catalog so there is a previous one to keep."""
    data = update.update_registry(Home.from_env(), "main")
    assert _state_commit() == COMMIT
    return data


def test_catalog_needing_a_newer_facet_keeps_the_previous_commit(
    fake_github: FakeGitHub, tmp_path: Path
) -> None:
    _first_install(fake_github)
    _serve_next(fake_github, _min_facet_catalog(tmp_path, NEWER_FACET))

    data = update.update_registry(Home.from_env(), "main")

    assert _state_commit() == COMMIT, "the state still names the previous catalog"
    assert _registry_dirs() == [COMMIT], "the blocked snapshot is not installed"
    assert list((_home() / "tmp").iterdir()) == []
    assert data["commit"] == COMMIT
    assert data["previous_commit"] == COMMIT
    assert data["catalog_blocked"] == {"min_facet": NEWER_FACET, "facet": __version__}


def test_blocked_catalog_reports_the_previous_packages_unchanged(
    fake_github: FakeGitHub, tmp_path: Path
) -> None:
    _first_install(fake_github)
    _serve_next(fake_github, _min_facet_catalog(tmp_path, NEWER_FACET))

    data = update.update_registry(Home.from_env(), "main")

    packages = data["packages"]
    assert isinstance(packages, list)
    assert [package["name"] for package in packages] == ["echo", "future", "termsy"]
    assert all(package["changed"] is False for package in packages)
    assert registry_dir() == _home() / "registry" / COMMIT


def test_cli_blocked_update_exits_zero_with_the_stderr_line(
    fake_github: FakeGitHub, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _first_install(fake_github)
    _serve_next(fake_github, _min_facet_catalog(tmp_path, NEWER_FACET))

    assert main(["update"]) == 0

    captured = capsys.readouterr()
    assert BLOCKED_LINE in captured.err
    assert _state_commit() == COMMIT


def test_cli_blocked_update_json_carries_catalog_blocked(
    fake_github: FakeGitHub, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _first_install(fake_github)
    _serve_next(fake_github, _min_facet_catalog(tmp_path, NEWER_FACET))

    assert main(["update", "--json"]) == 0

    captured = capsys.readouterr()
    envelope = json.loads(captured.out)
    assert envelope["ok"] is True
    assert envelope["data"]["catalog_blocked"] == {
        "min_facet": NEWER_FACET,
        "facet": __version__,
    }
    assert envelope["data"]["commit"] == COMMIT
    assert BLOCKED_LINE in captured.err


def test_catalog_whose_min_facet_is_this_version_activates(
    fake_github: FakeGitHub, tmp_path: Path
) -> None:
    _first_install(fake_github)
    _serve_next(fake_github, _min_facet_catalog(tmp_path, __version__))

    data = update.update_registry(Home.from_env(), "main")

    assert _state_commit() == OTHER_COMMIT
    assert "catalog_blocked" not in data


def test_catalog_without_min_facet_activates_as_before(fake_github: FakeGitHub) -> None:
    _first_install(fake_github)
    _serve_next(fake_github, Path(FIXTURE_ROOT))

    data = update.update_registry(Home.from_env(), "main")

    assert _state_commit() == OTHER_COMMIT
    assert data["commit"] == OTHER_COMMIT
    assert "catalog_blocked" not in data


def test_first_install_of_a_newer_catalog_still_activates(
    fake_github: FakeGitHub, tmp_path: Path
) -> None:
    fake_github.archive = build_archive(_min_facet_catalog(tmp_path, NEWER_FACET))

    data = update.update_registry(Home.from_env(), "main")

    assert data["previous_commit"] is None
    assert "catalog_blocked" not in data
    assert _state_commit() == COMMIT


def test_broken_catalog_does_not_replace_the_valid_one(
    fake_github: FakeGitHub, tmp_path: Path
) -> None:
    _first_install(fake_github)
    before = (_home() / "state" / "registry.json").read_text(encoding="utf-8")
    _serve_next(fake_github, _broken_catalog(tmp_path))

    with pytest.raises(FacetError) as exc:
        update.update_registry(Home.from_env(), "main")

    assert exc.value.code == "download_failed"
    assert "does not validate" in exc.value.message
    assert (_home() / "state" / "registry.json").read_text(encoding="utf-8") == before
    assert _registry_dirs() == [COMMIT]


def test_malformed_min_facet_is_a_download_failure_that_names_the_key(
    fake_github: FakeGitHub, tmp_path: Path
) -> None:
    _first_install(fake_github)
    _serve_next(fake_github, _min_facet_catalog(tmp_path, "not a version"))

    with pytest.raises(FacetError) as exc:
        update.update_registry(Home.from_env(), "main")

    assert exc.value.code == "download_failed"
    assert "index.toml: min_facet" in exc.value.message
    assert _state_commit() == COMMIT
    assert _registry_dirs() == [COMMIT]


def test_loader_reads_min_facet_and_defaults_to_empty(tmp_path: Path) -> None:
    assert load_registry(_min_facet_catalog(tmp_path, NEWER_FACET)).min_facet == NEWER_FACET
    assert load_registry(FIXTURE_ROOT).min_facet == ""


def test_validate_flags_a_malformed_min_facet(tmp_path: Path) -> None:
    root = _min_facet_catalog(tmp_path, "1.0.0.not")

    errors, _drift = validate_findings(root, strict=True)

    assert ("index.toml", "min_facet", "value") in [
        (problem.file, problem.key, problem.problem) for problem in errors
    ]


def test_validate_accepts_a_well_formed_min_facet(tmp_path: Path) -> None:
    root = _min_facet_catalog(tmp_path, NEWER_FACET)

    errors, _drift = validate_findings(root, strict=True)

    assert not [problem for problem in errors if problem.key == "min_facet"]
