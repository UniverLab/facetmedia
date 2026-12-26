"""The install lock: first-time installs do not wait behind renders.

Installs are faked with real locks: ``env.pull`` and ``env.ensure_models``
create the environment folder and block on a ``threading.Event``, so no
network or model is touched. Every thread opens its own file descriptor,
which is what makes two ``flock`` holders conflict inside one process.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from argparse import Namespace
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from facetmedia import env as env_module
from facetmedia.cli import main
from facetmedia.contract import FacetError
from facetmedia.home import Home
from facetmedia.lock import hold, hold_install, hold_run
from facetmedia.lock_install import drop_ephemeral, ensure_installed
from facetmedia.registry import Package, load_active_registry

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "registry"
#: How long a thread may take to finish; a deadlock fails the test at this bound.
JOIN_S = 20.0
#: How long a waiter is given to reach its lock before the test checks it.
SETTLE_S = 0.7
#: ``lock_busy`` leaves the shell with this exit code.
EXIT_LOCK_BUSY = 6


class FakeInstall:
    """Replaces ``env.pull``: counts calls, and holds the install until released."""

    def __init__(self, env_dir_of: Any) -> None:
        self._env_dir_of = env_dir_of
        self.calls = 0
        self.started = threading.Event()
        self.gate = threading.Event()

    def pull(self, package: Package, home: Home, **_: Any) -> dict[str, object]:
        self.calls += 1
        self.started.set()
        self.gate.wait(JOIN_S)
        self._env_dir_of(package).mkdir(parents=True, exist_ok=True)
        return {"downloaded_bytes": 0}


@pytest.fixture
def setup(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Any]:
    """A scratch home with the fixture registry; installs are real folders, faked."""
    monkeypatch.setenv("FACET_HOME", str(tmp_path / "facet-home-with-a-long-path"))
    monkeypatch.setenv("FACET_REGISTRY", str(FIXTURES))
    home = Home.from_env()
    package = load_active_registry().package("echo")
    assert package is not None
    stale = {"value": False}

    def env_dir_of(pkg: Package) -> Path:
        return home.env_dir(pkg.name, pkg.version)

    def installed(pkg: Package, _home: Home) -> bool:
        return env_dir_of(pkg).exists()

    monkeypatch.setattr(env_module, "is_installed", installed)
    monkeypatch.setattr(env_module, "package_stale", lambda *_: stale["value"])
    fake = FakeInstall(env_dir_of)
    monkeypatch.setattr(env_module, "pull", fake.pull)
    return {"home": home, "package": package, "fake": fake, "stale": stale}


def _args(**overrides: Any) -> Namespace:
    values: dict[str, Any] = {
        "pull": True,
        "wait": True,
        "wait_timeout": JOIN_S,
        "dry_run": False,
        "progress": None,
    }
    values.update(overrides)
    return Namespace(**values)


def _in_thread(target: Any, *args: Any) -> tuple[threading.Thread, dict[str, Any]]:
    """Run ``target`` in a thread; its result or error lands in the returned dict."""
    outcome: dict[str, Any] = {}

    def run() -> None:
        try:
            outcome["result"] = target(*args)
        except FacetError as exc:
            outcome["error"] = exc

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, outcome


@pytest.mark.parametrize("dry_run", [False, True])
def test_a_missing_package_installs_while_a_render_holds_state_shared(
    setup: dict[str, Any], dry_run: bool
) -> None:
    """A render holds ``state/lock`` shared and ``run.lock`` exclusive; the install still runs."""
    package, home, fake = setup["package"], setup["home"], setup["fake"]
    fake.gate.set()
    with hold_run("facet run comfy.edit", True, wait=False):
        thread, outcome = _in_thread(
            ensure_installed, _args(dry_run=dry_run, wait=False), package, "run-a", True
        )
        thread.join(JOIN_S)
    assert not thread.is_alive(), "the install waited behind the render"
    assert "error" not in outcome, outcome.get("error")
    assert outcome["result"] == (True, 0)
    assert home.env_dir(package.name, package.version).exists()
    assert fake.calls == 1


def test_two_first_time_installs_serialize_and_the_second_rechecks(
    setup: dict[str, Any], caplog: pytest.LogCaptureFixture
) -> None:
    """The second installer waits on ``install.lock``, names the holder, and does not pull again."""
    package, fake = setup["package"], setup["fake"]
    caplog.set_level(logging.INFO, logger="facetmedia")
    first, first_out = _in_thread(ensure_installed, _args(), package, "run-1", True)
    assert fake.started.wait(JOIN_S)
    second, second_out = _in_thread(ensure_installed, _args(), package, "run-2", True)
    time.sleep(SETTLE_S)
    assert second.is_alive(), "the second install did not wait on install.lock"
    assert any("held by pid" in r.getMessage() for r in caplog.records)
    assert any("facet run pull" in r.getMessage() for r in caplog.records)
    fake.gate.set()
    first.join(JOIN_S)
    second.join(JOIN_S)
    assert "error" not in first_out
    assert "error" not in second_out
    assert first_out["result"] == (True, 0)
    assert second_out["result"] == (False, 0), "the second installer skips the install"
    assert fake.calls == 1


def test_a_stale_rebuild_still_waits_behind_a_shared_holder(setup: dict[str, Any]) -> None:
    """An installed, stale environment is rebuilt in place under the exclusive state lock."""
    package, home, fake, stale = setup["package"], setup["home"], setup["fake"], setup["stale"]
    home.env_dir(package.name, package.version).mkdir(parents=True)
    stale["value"] = True
    with (
        hold("shared", "facet run comfy.edit", wait=False),
        pytest.raises(FacetError) as info,
    ):
        ensure_installed(_args(wait=False), package, "run-c", False)
    assert info.value.code == "lock_busy"
    assert fake.calls == 0, "the rebuild never started behind the shared holder"


def test_a_queued_rebuild_skips_when_the_environment_became_current(setup: dict[str, Any]) -> None:
    """A rebuild that waited for the exclusive lock re-checks and skips a finished rebuild."""
    package, home, fake, stale = setup["package"], setup["home"], setup["fake"], setup["stale"]
    home.env_dir(package.name, package.version).mkdir(parents=True)
    stale["value"] = True
    with hold("shared", "facet run comfy.edit", wait=False):
        thread, outcome = _in_thread(ensure_installed, _args(), package, "run-e", False)
        time.sleep(SETTLE_S)
        assert thread.is_alive(), "the rebuild did not wait behind the shared holder"
        stale["value"] = False
    thread.join(JOIN_S)
    assert "error" not in outcome, outcome.get("error")
    assert outcome["result"] == (False, 0), "the queued rebuild skips the finished one"
    assert fake.calls == 0


def test_an_ephemeral_run_ending_under_a_shared_holder_is_deferred(setup: dict[str, Any]) -> None:
    """A deferred removal is recorded, then the next exclusive command removes it."""
    package, home = setup["package"], setup["home"]
    env_dir = home.env_dir(package.name, package.version)
    env_dir.mkdir(parents=True)
    with hold("shared", "facet run comfy.edit", wait=False):
        thread, outcome = _in_thread(drop_ephemeral, home, package, True)
        thread.join(JOIN_S)
    assert not thread.is_alive(), "the ephemeral run waited for the removal"
    assert "error" not in outcome
    assert env_dir.exists(), "the environment stays while a run holds the lock"
    listed = json.loads(home.state_file("leftovers.json").read_text(encoding="utf-8"))
    assert str(env_dir.resolve()) in listed

    assert main(["remove", "echo", "--json"]) == 0
    assert not env_dir.exists(), "the next exclusive command removes the leftover"
    assert json.loads(home.state_file("leftovers.json").read_text(encoding="utf-8")) == []


def test_an_ephemeral_run_with_no_holder_removes_at_once(setup: dict[str, Any]) -> None:
    """With the lock free the environment is removed and nothing is recorded."""
    package, home = setup["package"], setup["home"]
    env_dir = home.env_dir(package.name, package.version)
    env_dir.mkdir(parents=True)
    drop_ephemeral(home, package, True)
    assert not env_dir.exists()
    assert not home.state_file("leftovers.json").exists()


def test_remove_and_clean_still_wait_behind_a_shared_holder(setup: dict[str, Any]) -> None:
    """``facet remove`` and ``facet clean`` keep taking ``state/lock`` exclusively."""
    with hold("shared", "facet run comfy.edit", wait=False):
        assert main(["remove", "echo", "--no-wait", "--json"]) == EXIT_LOCK_BUSY
        assert main(["clean", "--no-wait", "--json"]) == EXIT_LOCK_BUSY


def test_hold_install_names_its_holder_in_the_info_file(setup: dict[str, Any]) -> None:
    """The waiter's message reads ``install.lock.json``: the first installer's purpose."""
    home = setup["home"]
    with hold_install("facet run pull", wait=False):
        info = json.loads(home.install_lock_json.read_text(encoding="utf-8"))
        assert info["purpose"] == "facet run pull"
        with pytest.raises(FacetError) as busy, hold_install("second", wait=False):
            pass
    assert busy.value.code == "lock_busy"
    assert not home.install_lock_json.exists()
