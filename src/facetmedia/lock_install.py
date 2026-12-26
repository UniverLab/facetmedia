"""``facet run``'s install step: pull a package and fetch its models when needed.

A first-time install (no environment folder yet) takes ``install.lock`` and
``state/lock`` shared, so it never waits behind a render that uses another
package. A rebuild of an installed, stale environment, and a model fetch for
an environment that already exists, take ``state/lock`` exclusively: a
running job may be using that folder. Each install re-checks, under its lock,
whether a concurrent installer already did the work, and then skips it.

An ephemeral install is removed at the end of its run. The removal takes
``state/lock`` exclusively without waiting; when a shared holder is still
running, the environment is recorded as a leftover and the next exclusive
command removes it.
"""

from __future__ import annotations

import argparse
import time
from collections.abc import Sequence
from typing import Final

from facetmedia import env, prune
from facetmedia.contract import FacetError
from facetmedia.home import Home
from facetmedia.lock import hold, hold_install
from facetmedia.progress import Progress, one_line
from facetmedia.pull_summary import PullSummary
from facetmedia.registry import Package
from facetmedia.registry_types import Model

#: The lock label of a first-time install's pull, shown to a waiter.
PULL_PURPOSE: Final[str] = "facet run pull"
#: The lock label of a model fetch, shown to a waiter.
MODELS_PURPOSE: Final[str] = "facet run models"
#: The lock label of an ephemeral environment's removal.
CLEANUP_PURPOSE: Final[str] = "facet run cleanup"


def lock_params(args: argparse.Namespace) -> tuple[bool, float]:
    """``(wait, timeout_s)`` for a lock this verb takes (set by the CLI)."""
    return bool(getattr(args, "wait", True)), float(getattr(args, "wait_timeout", 3600.0))


def ensure_installed(
    args: argparse.Namespace, package: Package, run_id: str, first: bool
) -> tuple[bool, int]:
    """Pull the package when needed; ``--no-pull`` refuses an absent or stale env.

    ``first`` says the environment folder did not exist before this run. The
    install draws ``facet pull``'s lines: the package's header, its live
    phases, then the one line with its name, version, size and time.
    """
    home = Home.from_env()
    if _current(package, home):
        prune.forget_leftover(home, home.env_dir(package.name, package.version))
        return False, 0
    if not args.pull:
        raise _not_installed_error(package, home)
    wait, wait_timeout = lock_params(args)
    if first:
        with hold_install(PULL_PURPOSE, wait, wait_timeout):
            return _pull_unless_current(args, package, home, run_id)
    with hold("exclusive", PULL_PURPOSE, wait, wait_timeout):
        prune.drain_env_leftovers(home)
        return _pull_unless_current(args, package, home, run_id)


def _pull_unless_current(
    args: argparse.Namespace, package: Package, home: Home, run_id: str
) -> tuple[bool, int]:
    """Pull under the caller's lock, unless a concurrent installer already did.

    The re-check matters for both branches: a waiter may have queued behind
    the installer that made the environment current (or rebuilt it).
    """
    if _current(package, home):
        prune.forget_leftover(home, home.env_dir(package.name, package.version))
        return False, 0
    return _pull(args, package, home, run_id)


def _current(package: Package, home: Home) -> bool:
    """Whether the package is installed and its files match the registry."""
    return env.is_installed(package, home) and not env.package_stale(package, home)


def _pull(args: argparse.Namespace, package: Package, home: Home, run_id: str) -> tuple[bool, int]:
    """Pull ``package`` under the caller's lock and draw its progress lines."""
    reporter = _reporter(args)
    summary = PullSummary(reporter)
    sends = not bool(getattr(args, "dry_run", False))
    began = time.monotonic()
    summary.begin(package.name, package.version)
    try:
        report = env.pull(package, home, run_id=run_id, progress=reporter, send_token=sends)
    except FacetError as error:
        summary.failed(package.name, package.version, time.monotonic() - began, one_line(error))
        raise
    downloaded = report.get("downloaded_bytes", 0)
    size = downloaded if isinstance(downloaded, int) else 0
    summary.collapse(package.name, package.version, size, time.monotonic() - began)
    return True, size


def ensure_required_models(
    args: argparse.Namespace,
    package: Package,
    home: Home,
    required: Sequence[Model],
    dry: bool,
    first: bool,
) -> int:
    """Fetch any required model the pull left locked.

    A fetch that belongs to a first-time install (``first``) takes
    ``install.lock``; any other fetch takes ``state/lock`` exclusively.
    """
    if _models_present(required, home):
        return 0
    wait, wait_timeout = lock_params(args)
    if first:
        with hold_install(MODELS_PURPOSE, wait, wait_timeout):
            return _fetch_missing(package, home, required, dry)
    with hold("exclusive", MODELS_PURPOSE, wait, wait_timeout):
        return _fetch_missing(package, home, required, dry)


def _models_present(required: Sequence[Model], home: Home) -> bool:
    return all(env.model_present(model, home, False) for model in required)


def _fetch_missing(package: Package, home: Home, required: Sequence[Model], dry: bool) -> int:
    """Fetch the models, unless a concurrent installer already did while waiting."""
    if _models_present(required, home):
        return 0
    return env.ensure_models(package, home, required, send_token=not dry)


def drop_ephemeral(home: Home, package: Package, ephemeral: bool) -> None:
    """Remove the environment an ephemeral run installed, or record it for later.

    Called after the run has released its shared ``state/lock``. One
    non-blocking attempt at the exclusive lock: when a shared holder is still
    running, the environment is recorded in ``state/leftovers.json`` and the
    run returns at once. A no-op for every other run.
    """
    if not ephemeral:
        return
    path = home.env_dir(package.name, package.version)
    try:
        with hold("exclusive", CLEANUP_PURPOSE, wait=False):
            prune.rm_env(home, package.name, package.version)
    except FacetError:
        prune.record_leftover(home, path)


def _reporter(args: argparse.Namespace) -> Progress | None:
    """The progress line the CLI configured, or ``None`` for a direct call."""
    reporter = getattr(args, "progress", None)
    return reporter if isinstance(reporter, Progress) else None


def _not_installed_error(package: Package, home: Home) -> FacetError:
    """The ``--no-pull`` refusal: absent, or changed since it was installed."""
    if env.package_stale(package, home):
        return FacetError(
            "not_installed",
            f"{package.name} {package.version} changed in the registry since it was installed",
            hint=f"run facet pull {package.name}, or drop --no-pull",
            details={"package": package.name, "version": package.version},
        )
    return FacetError(
        "not_installed",
        f"{package.name} {package.version} is not installed",
        hint="run facet pull, or drop --no-pull",
        details={"package": package.name, "version": package.version},
    )
