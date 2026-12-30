"""A package whose secrets come from a sign-in step is not set until they are stored.

The fixture mirrors an Instagram-like package: one typed required secret, two
secrets the sign-in step produces (optional, so one of them is enough), and an
optional typed secret.
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest

from facetmedia import auth as auth_module
from facetmedia import secrets
from facetmedia.cli import main
from facetmedia.home import Home
from facetmedia.registry import load_registry
from tests.test_auth_wizard import (
    RUNNER_WITH_AUTH,
    make_installed,
    plain_prompts,
)
from tests.test_pull_plan import write_registry

INSTAGRAM_SECRETS = (
    '\n[[secrets]]\nname = "redirect-uri"\ndescription = "the redirect"\nrequired = true\n'
    '\n[[secrets]]\nname = "signin-method"\ndescription = "how to sign in"\n'
    'required = false\nproduced_by = "auth"\n'
    '\n[[secrets]]\nname = "access-token"\ndescription = "the access token"\n'
    'required = false\nproduced_by = "auth"\n'
    '\n[[secrets]]\nname = "client-secret"\ndescription = "the app secret"\nrequired = false\n'
)


@pytest.fixture
def use_registry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Point facet at a registry built inside the test."""

    def select(packages: list[str]) -> Path:
        root = write_registry(tmp_path / "registry", packages)
        monkeypatch.setenv("FACET_REGISTRY", str(root))
        return root

    return select


def _instagram_registry(use_registry, *, with_verb: bool = True) -> Path:
    root = use_registry(["a"])
    manifest = root / "packages" / "a" / "package.toml"
    manifest.write_text(manifest.read_text(encoding="utf-8") + INSTAGRAM_SECRETS, encoding="utf-8")
    if with_verb:
        (root / "packages" / "a" / "runner.py").write_text(RUNNER_WITH_AUTH, encoding="utf-8")
    return root


def _package(root: Path, name: str = "a"):
    return load_registry(root).packages[name]


def _store(home: Home, package, name: str, value: str = "v") -> None:
    secrets.set_value(home, package, name, value)


def test_instagram_like_package_is_partly_set_and_names_what_is_missing(use_registry) -> None:
    root = _instagram_registry(use_registry)
    home = Home.from_env()
    package = _package(root)
    _store(home, package, "redirect-uri")
    assert auth_module._package_state(home, package) == "partly set"
    assert auth_module.missing_secrets(home, package) == ["signin-method", "access-token"]


def test_instagram_like_package_is_offered_with_its_missing_secrets(
    use_registry, monkeypatch, capsys
) -> None:
    root = _instagram_registry(use_registry)
    home = Home.from_env()
    make_installed(home, root, "a")
    monkeypatch.setattr("facetmedia.env.is_installed", lambda package, home: True)
    _store(home, _package(root), "redirect-uri")
    plain_prompts(monkeypatch, [""], [])
    assert main(["auth"]) == 0
    out = capsys.readouterr().out
    assert "1. a" in out
    assert "1. a: partly set: missing signin-method, access-token" in out
    assert auth_module.ALL_SIGNED_IN not in out


def test_secret_list_names_the_missing_secrets_in_text_and_json(use_registry, capsys) -> None:
    root = _instagram_registry(use_registry)
    home = Home.from_env()
    _store(home, _package(root), "redirect-uri")
    assert main(["secret", "list", "a"]) == 0
    plain = capsys.readouterr().out
    assert "a: partly set: missing signin-method, access-token" in plain
    assert main(["secret", "list", "a", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["data"]["states"] == [
        {"package": "a", "state": "partly set", "missing": ["signin-method", "access-token"]}
    ]


def test_produced_secret_stored_by_hand_makes_it_set_and_not_offered(
    use_registry, monkeypatch, capsys
) -> None:
    root = _instagram_registry(use_registry)
    home = Home.from_env()
    make_installed(home, root, "a")
    monkeypatch.setattr("facetmedia.env.is_installed", lambda package, home: True)
    _store(home, _package(root), "redirect-uri")
    monkeypatch.setattr(sys, "stdin", io.StringIO("minted-token\n"))
    assert main(["secret", "set", "a", "access-token"]) == 0
    capsys.readouterr()
    package = _package(root)
    assert auth_module._package_state(home, package) == "set"
    assert auth_module.missing_secrets(home, package) == []
    plain_prompts(monkeypatch, [""], [])
    assert main(["auth"]) == 0
    assert auth_module.ALL_SIGNED_IN in capsys.readouterr().out


def test_nothing_stored_is_not_set_and_lists_every_secret_it_needs(use_registry) -> None:
    root = _instagram_registry(use_registry)
    home = Home.from_env()
    package = _package(root)
    assert auth_module._package_state(home, package) == "not set"
    assert auth_module.missing_secrets(home, package) == [
        "redirect-uri",
        "signin-method",
        "access-token",
    ]


def test_package_without_produced_secrets_keeps_the_required_rule(use_registry) -> None:
    root = use_registry(["a"])
    manifest = root / "packages" / "a" / "package.toml"
    manifest.write_text(
        manifest.read_text(encoding="utf-8")
        + '\n[[secrets]]\nname = "token"\ndescription = "the test token"\nrequired = true\n'
        + '\n[[secrets]]\nname = "handle"\ndescription = "the handle"\nrequired = false\n',
        encoding="utf-8",
    )
    home = Home.from_env()
    package = _package(root)
    assert auth_module._package_state(home, package) == "not set"
    assert auth_module.missing_secrets(home, package) == ["token"]
    _store(home, package, "handle")
    assert auth_module._package_state(home, package) == "not set"
    assert auth_module.missing_secrets(home, package) == ["token"]
    _store(home, package, "token")
    assert auth_module._package_state(home, package) == "set"
    assert auth_module.missing_secrets(home, package) == []
