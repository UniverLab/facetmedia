"""``facet run --dry-run`` with no stored credentials: preview plus warnings.

A dry run sends nothing and needs no account: it skips the secret gate, the
runner gets only the values that are stored, the request names the declared
secrets that are absent (which the runner reads through ``missing_secrets``),
and every absent required secret rides home as a warning naming the command
that stores it. A locked vault warns instead of refusing. A real run without
secrets is refused exactly as today, before the runner starts.
"""

from __future__ import annotations

import dataclasses
import io
import json
import os
import shutil
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from facetmedia import doctor as doctor_module
from facetmedia import plan as plan_module
from facetmedia import run as run_module
from facetmedia import secrets as secrets_module
from facetmedia.cli import main
from facetmedia.home import Home
from facetmedia.registry import load_registry
from facetmedia.registry_types import Secret
from facetmedia.runner_sdk import Request
from tests.conftest import link_python

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "outward-registry"
EXIT_OK = 0
EXIT_MACHINE_CANNOT = 5

_DRY_RUN_LOOSE = """@runner.verb("dry-run")
def dry_run(req: Request) -> dict[str, Any]:
    _logged("dry-run")
    missing = req.missing_secrets()
    text = str(req.inputs["text"])
    media = [str(item["image"]) for item in req.inputs.get("media", [])]
    warnings = (
        [f"the text is over the network's {MAX_TEXT} limit"] if len(text) > MAX_TEXT else []
    )
    notes = [f"no stored value for {name}" for name in missing]
    return {
        "posts": [
            {
                "text": text,
                "account": ACCOUNT,
                "media": media,
                "warnings": warnings + notes,
                "cost": COST,
            }
        ],
        "warnings": [],
    }


"""

_DRY_RUN_STRICT = """@runner.verb("dry-run")
def dry_run(req: Request) -> dict[str, Any]:
    _logged("dry-run")
    secret("app-password")
    missing = req.missing_secrets()
    text = str(req.inputs["text"])
    media = [str(item["image"]) for item in req.inputs.get("media", [])]
    notes = [f"no stored value for {name}" for name in missing]
    return {
        "posts": [
            {
                "text": text,
                "account": ACCOUNT,
                "media": media,
                "warnings": notes,
                "cost": COST,
            }
        ],
        "warnings": [],
    }


"""


@pytest.fixture(scope="module")
def seed_home(
    tmp_path_factory: pytest.TempPathFactory,
    shared_python: Path,
    request: pytest.FixtureRequest,
) -> Iterator[Path]:
    """One home with bluesky installed and no credentials stored."""
    root = tmp_path_factory.mktemp("facet-home-dry-secrets-seed")
    link_python(root, shared_python)
    previous = {name: os.environ.get(name) for name in ("FACET_HOME", "FACET_REGISTRY")}
    os.environ["FACET_HOME"] = str(root)
    os.environ["FACET_REGISTRY"] = str(FIXTURES)
    try:
        assert main(["pull", "bluesky", "--json"]) == 0
    finally:
        for name, value in previous.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
    yield root
    if request.session.testsfailed == 0:
        shutil.rmtree(root, ignore_errors=True)


@pytest.fixture
def facet_home(seed_home: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The shared home and registry, with no stored credential by default."""
    monkeypatch.setenv("FACET_HOME", str(seed_home))
    monkeypatch.setenv("FACET_REGISTRY", str(FIXTURES))
    monkeypatch.delenv("FIXTURE_POST_STATE", raising=False)
    monkeypatch.delenv("FIXTURE_READ_BACK", raising=False)
    monkeypatch.delenv("FIXTURE_DROP_MEDIA", raising=False)
    monkeypatch.delenv("FIXTURE_CALL_LOG", raising=False)
    monkeypatch.delenv("FIXTURE_BAD_RUN", raising=False)
    monkeypatch.delenv("FIXTURE_RENEW_DRY_RUN", raising=False)
    monkeypatch.delenv("FIXTURE_RENEW_RUN", raising=False)
    _clear_secrets(seed_home)
    return seed_home


@pytest.fixture
def piece(tmp_path: Path) -> Path:
    """A piece and the one source asset it carries, both in ``tmp_path``."""
    (tmp_path / "card.png").write_bytes(b"pixels")
    piece = tmp_path / "talk.toml"
    piece.write_text(
        '[inputs]\ntext = "We shipped it."\nmedia = [{ image = "card.png" }]\n',
        encoding="utf-8",
    )
    return piece


@pytest.fixture
def swap_runner(facet_home: Path) -> Iterator[Any]:
    """Replace the installed bluesky dry-run verb for one test, then restore it."""
    target = facet_home / "envs" / "bluesky" / "0.1.0" / "package" / "runner.py"
    original = target.read_text(encoding="utf-8")
    marker = '@runner.verb("dry-run")'
    end = '@runner.verb("run")'
    start = original.index(marker)
    stop = original.index(end)

    def swap(variant: str) -> None:
        target.write_text(original[:start] + variant + original[stop:], encoding="utf-8")

    yield swap
    target.write_text(original, encoding="utf-8")


def _envelope(capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    parsed: Any = json.loads(capsys.readouterr().out)
    assert isinstance(parsed, dict)
    return parsed


def _clear_secrets(home: Path) -> None:
    """Remove the vault and every legacy store: the no-credentials starting point."""
    secrets_dir = home / "secrets"
    (secrets_dir / "vault.enc").unlink(missing_ok=True)
    for leftover in secrets_dir.glob("*.json"):
        leftover.unlink(missing_ok=True)


def _store(home: Path, values: dict[str, str]) -> None:
    secrets_dir = home / "secrets"
    secrets_dir.mkdir(parents=True, exist_ok=True)
    (secrets_dir / "bluesky.json").write_text(json.dumps(values), encoding="utf-8")


def _attach_bluesky_secrets(monkeypatch: pytest.MonkeyPatch, *declared: Secret) -> None:
    registry = load_registry(FIXTURES)
    bluesky = dataclasses.replace(registry.package("bluesky"), secrets=list(declared))
    patched = dataclasses.replace(registry, packages={**registry.packages, "bluesky": bluesky})
    monkeypatch.setattr(plan_module, "load_active_registry", lambda: patched)
    monkeypatch.setattr(run_module, "load_active_registry", lambda: patched)
    monkeypatch.setattr(doctor_module, "load_registry", lambda _path: patched)


def _required(name: str) -> Secret:
    return Secret(name=name, description=f"{name} credential", required=True)


def test_dry_run_without_secrets_previews_and_warns(
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    facet_home: Path,
    piece: Path,
    swap_runner: Any,
) -> None:
    """No stored secrets: the preview lands, with one warning naming the secret."""
    swap_runner(_DRY_RUN_LOOSE)
    out = tmp_path / "out"
    out.mkdir()

    code = main(["run", "bluesky.send", str(piece), "--out", str(out), "--dry-run", "--json"])

    assert code == EXIT_OK
    data = _envelope(capsys)["data"]
    assert data["dry_run"] is True
    posts = data["preview"]["posts"]
    assert len(posts) == 1
    assert posts[0]["account"] == "lab.test"
    assert posts[0]["warnings"] == ["no stored value for app-password"]
    missing_warning = "bluesky app-password not set; facet secret set bluesky app-password"
    assert data["warnings"] == [missing_warning]
    assert missing_warning in data["preview"]["warnings"]
    assert list(out.iterdir()) == []
    assert not secrets_module.vault_file(Home.from_env()).exists()


def test_dry_run_with_partial_secrets_passes_only_what_is_stored(
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    facet_home: Path,
    piece: Path,
    swap_runner: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One secret stored, one missing: the runner reads the first, warns the second."""
    _attach_bluesky_secrets(monkeypatch, _required("app-password"), _required("handle"))
    _store(facet_home, {"app-password": "fixture-app-password"})
    swap_runner(_DRY_RUN_STRICT)

    code = main(["run", "bluesky.send", str(piece), "--out", str(tmp_path), "--dry-run", "--json"])

    assert code == EXIT_OK
    data = _envelope(capsys)["data"]
    assert data["preview"]["posts"][0]["account"] == "lab.test"
    assert data["preview"]["posts"][0]["warnings"] == ["no stored value for handle"]
    missing_warning = "bluesky handle not set; facet secret set bluesky handle"
    assert data["warnings"] == [missing_warning]
    assert missing_warning in data["preview"]["warnings"]


def test_dry_run_with_locked_vault_warns_and_succeeds(
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    facet_home: Path,
    piece: Path,
    swap_runner: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unreadable vault never stops a dry run: its hint rides along as a warning."""
    vault = secrets_module.vault_file(Home.from_env())
    vault.parent.mkdir(parents=True, exist_ok=True)
    vault.write_bytes(b"not-a-vault")
    monkeypatch.delenv(secrets_module.PASSPHRASE_ENV, raising=False)
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    swap_runner(_DRY_RUN_LOOSE)
    try:
        code = main(
            ["run", "bluesky.send", str(piece), "--out", str(tmp_path), "--dry-run", "--json"]
        )
    finally:
        vault.unlink(missing_ok=True)

    assert code == EXIT_OK
    data = _envelope(capsys)["data"]
    assert len(data["preview"]["posts"]) == 1
    assert any(secrets_module.PASSPHRASE_ENV in warning for warning in data["warnings"])
    missing_warning = "bluesky app-password not set; facet secret set bluesky app-password"
    assert missing_warning in data["warnings"]
    assert missing_warning in data["preview"]["warnings"]


def test_real_run_without_secrets_is_refused_before_the_runner(
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    facet_home: Path,
    piece: Path,
    swap_runner: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No ``--dry-run``: the same refusal as today, and the runner never starts."""
    swap_runner(_DRY_RUN_LOOSE)
    log = tmp_path / "calls.log"
    monkeypatch.setenv("FIXTURE_CALL_LOG", str(log))
    out = tmp_path / "out"
    out.mkdir()

    code = main(["run", "bluesky.send", str(piece), "--out", str(out), "--yes", "--json"])

    assert code == EXIT_MACHINE_CANNOT
    error = _envelope(capsys)["error"]
    assert error["code"] == "machine_cannot"
    assert error["message"] == "bluesky needs a secret that is not set: app-password"
    assert error["hint"] == "facet secret set bluesky app-password"
    assert not log.exists()
    assert list(out.iterdir()) == []


def test_request_names_missing_secrets_for_the_runner() -> None:
    """The request carries absent secrets so a runner can preview instead of failing."""
    assert Request({"missing_secrets": ["app-password"]}).missing_secrets() == ("app-password",)
    assert Request({}).missing_secrets() == ()
