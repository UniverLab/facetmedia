"""Renewing an already signed-in package at a terminal: ``facet auth login <package>``.

The wizard runs the package's ``auth`` verb again, keeps typed secrets, and
replaces a produced secret only when the verb returns one. Nothing here
touches the network: the runner and the doctor are stubbed.
"""

from __future__ import annotations

import getpass
import sys

import pytest

from facetmedia import auth as auth_module
from facetmedia import auth_wizard as wizard_module
from facetmedia import secrets
from facetmedia.cli import main
from facetmedia.contract import FacetError
from facetmedia.home import Home
from facetmedia.registry import load_registry
from tests.test_auth_wizard import (
    _append_secret,
    _auth_registry,
    _logged_in,
    _produced_registry,
    _TtyIn,
    _TtyProxy,
    make_installed,
    plain_prompts,
    stub_doctor,
    stub_runner,
    use_registry,
)

__all__ = ["use_registry"]


def test_named_login_on_a_signed_in_package_renews_the_sign_in(
    use_registry, monkeypatch, capsys
) -> None:
    root = _produced_registry(use_registry)
    _append_secret(root, "a", "client", "the client id")
    home = Home.from_env()
    make_installed(home, root, "a")
    _logged_in(home, root, {"token": "old-token", "client": "typed-client"})
    stub_runner(monkeypatch, {"token": "new-token"})
    stub_doctor(monkeypatch, 0)
    # Nothing is typed: the stored client id is kept and never asked for again.
    plain_prompts(monkeypatch, [], [])
    assert main(["auth", "login", "a"]) == 0
    out = capsys.readouterr().out
    assert "already signed in" not in out
    assert "a: stored token" in out
    assert f"a: {wizard_module.SIGNED_IN}" in out
    assert secrets.env_for(home, load_registry(root).packages["a"]) == {
        "FACET_SECRET_TOKEN": "new-token",
        "FACET_SECRET_CLIENT": "typed-client",
    }


def test_a_cancelled_renewal_keeps_the_old_token(use_registry, monkeypatch, capsys) -> None:
    root = _produced_registry(use_registry)
    home = Home.from_env()
    make_installed(home, root, "a")
    _logged_in(home, root, {"token": "old-token"})
    attempted = False

    def crash(inv: object, verb: str, request: object) -> object:
        nonlocal attempted
        attempted = True
        raise FacetError("runner_failed", "the browser flow timed out")

    monkeypatch.setattr("facetmedia.runner.call", crash)
    stub_doctor(monkeypatch, 0)
    plain_prompts(monkeypatch, ["quit"], [])
    assert main(["auth", "login", "a"]) == 0
    out = capsys.readouterr().out
    assert attempted, "the renewal must run the auth verb before it can be cancelled"
    assert "sign-in failed" in out
    assert "a: signed in" not in out
    assert "old-token" not in out
    assert secrets.env_for(home, load_registry(root).packages["a"]) == {
        "FACET_SECRET_TOKEN": "old-token"
    }


def test_a_renewal_that_returns_nothing_keeps_the_stored_values(
    use_registry, monkeypatch, capsys
) -> None:
    root = _produced_registry(use_registry)
    home = Home.from_env()
    make_installed(home, root, "a")
    _logged_in(home, root, {"token": "old-token"})
    stub_runner(monkeypatch, {})
    stub_doctor(monkeypatch, 0)
    plain_prompts(monkeypatch, [], [])
    assert main(["auth", "login", "a"]) == 0
    out = capsys.readouterr().out
    assert "a: nothing renewed; stored values kept" in out
    assert secrets.env_for(home, load_registry(root).packages["a"]) == {
        "FACET_SECRET_TOKEN": "old-token"
    }


def test_renewing_a_package_without_a_sign_in_step_points_to_secret_set(
    use_registry, monkeypatch, capsys
) -> None:
    root = _auth_registry(use_registry, "a", False)
    home = Home.from_env()
    make_installed(home, root, "a")
    _logged_in(home, root, {"token": "t"})
    plain_prompts(monkeypatch, [], [])
    monkeypatch.setattr("facetmedia.runner.call", lambda *a, **k: pytest.fail("the auth verb ran"))
    assert main(["auth", "login", "a"]) == 0
    out = capsys.readouterr().out
    assert "a has no sign-in step; its secrets are typed" in out
    assert "facet secret set a <secret>" in out
    assert secrets.env_for(home, load_registry(root).packages["a"]) == {"FACET_SECRET_TOKEN": "t"}


def test_start_over_hint_for_a_stored_package_names_the_renewal(
    use_registry, monkeypatch, capsys
) -> None:
    root = _produced_registry(use_registry)
    home = Home.from_env()
    make_installed(home, root, "a")
    _logged_in(home, root, {"token": "old-token"})
    stub_runner(monkeypatch, {"token": "new-token"})
    stub_doctor(monkeypatch, 1, secrets_ok=False)
    plain_prompts(monkeypatch, [], [])
    assert main(["auth", "login", "a"]) == 0
    out = capsys.readouterr().out
    assert "to renew: facet auth login a" in out
    assert "to start over" not in out


def test_all_signed_in_message_names_logout_and_renewal() -> None:
    assert "sign out with facet auth logout <package>" in auth_module.ALL_SIGNED_IN
    assert "renew one with facet auth login <package>" in auth_module.ALL_SIGNED_IN


def test_package_state_ignores_unset_optional_secret(use_registry) -> None:
    root = use_registry(["a"])
    _append_secret(root, "a", "token", "the test token")
    _append_secret(root, "a", "refresh", "the refresh token", required=False)
    home = Home.from_env()
    pkg = load_registry(root).packages["a"]
    assert auth_module._package_state(home, pkg) == "not set"
    secrets.set_value(home, pkg, "refresh", "r")
    assert auth_module._package_state(home, pkg) == "not set"
    secrets.remove(home, pkg, "refresh")
    _logged_in(home, root, {"token": "t"})
    assert auth_module._package_state(home, pkg) == "set"


def test_package_state_partly_set_and_all_optional(use_registry) -> None:
    root = use_registry(["a", "b"])
    _append_secret(root, "a", "token", "the test token")
    _append_secret(root, "a", "handle", "the account handle")
    _append_secret(root, "a", "refresh", "the refresh token", required=False)
    home = Home.from_env()
    pkg = load_registry(root).packages["a"]
    secrets.set_value(home, pkg, "token", "t")
    assert auth_module._package_state(home, pkg) == "partly set"
    secrets.set_value(home, pkg, "refresh", "r")
    assert auth_module._package_state(home, pkg) == "partly set"
    secrets.set_value(home, pkg, "handle", "h")
    secrets.remove(home, pkg, "refresh")
    assert auth_module._package_state(home, pkg) == "set"
    _append_secret(root, "b", "optional", "optional only", required=False)
    pkg_b = load_registry(root).packages["b"]
    assert auth_module._package_state(home, pkg_b) == "set"


def test_optional_secret_unset_excluded_from_picker_and_named_login(
    use_registry, monkeypatch, capsys
) -> None:
    root = _auth_registry(use_registry, "a", True)
    _append_secret(root, "a", "refresh", "the refresh token", required=False)
    home = Home.from_env()
    make_installed(home, root, "a")
    _logged_in(home, root, {"token": "t"})
    monkeypatch.setattr("facetmedia.env.is_installed", lambda package, home: True)
    monkeypatch.setattr(sys, "stdin", _TtyIn(""))
    monkeypatch.setattr(sys, "stdout", _TtyProxy(sys.stdout))
    monkeypatch.setenv("NO_COLOR", "1")

    def fail(_prompt: object = "") -> object:
        raise AssertionError("prompted when the package should be treated as signed in")

    monkeypatch.setattr("builtins.input", fail)
    monkeypatch.setattr(getpass, "getpass", fail)
    monkeypatch.setattr("facetmedia.masked_input.read_masked", fail)
    monkeypatch.setattr("facetmedia.runner.call", lambda *a, **k: pytest.fail("runner called"))
    assert main(["auth"]) == 0
    assert auth_module.ALL_SIGNED_IN in capsys.readouterr().out
    # Renewal runs the sign-in again; the unset optional secret is offered and skipped.
    plain_prompts(monkeypatch, [], [""])
    stub_runner(monkeypatch, {"token": "t2"})
    stub_doctor(monkeypatch, 0)
    assert main(["auth", "login", "a"]) == 0
    out = capsys.readouterr().out
    assert "already signed in" not in out
    assert "a: signed in" in out
    assert secrets.env_for(home, load_registry(root).packages["a"]) == {"FACET_SECRET_TOKEN": "t2"}
