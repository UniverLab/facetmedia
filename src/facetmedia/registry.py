"""Load and validate a facet registry checkout.

A registry is a directory with an ``index.toml`` and one directory per package
under ``packages/``.  Each package directory holds its ``package.toml``
manifest, the environment's ``pyproject.toml`` and ``uv.lock``, and its
runner.  Person-facing viewers live under ``viewers/``.

Nothing here touches the network: fetching the registry is ``feat(update)``.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
from collections.abc import Sequence
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Final

from facetmedia.contract import FacetError, add_warnings
from facetmedia.home import Home
from facetmedia.manifest import RegistryLoader
from facetmedia.progress import verbose
from facetmedia.registry_types import (
    PROTOCOL_VERSION,
    Capability,
    Field,
    License,
    Model,
    Package,
    Problem,
    Registry,
    Requirements,
)
from facetmedia.skill import validate_skill

__all__ = [
    "PROTOCOL_VERSION",
    "Capability",
    "Field",
    "License",
    "Model",
    "Package",
    "Problem",
    "Registry",
    "Requirements",
    "load_active_registry",
    "load_registry",
    "override_dir",
    "recorded_snapshot",
    "registry_dir",
    "snapshot_commit",
    "snapshot_identity",
    "snapshot_line",
    "validate_registry",
]

#: Days after which a snapshot is old enough to hint at ``facet update``.
STALE_DAYS: Final[int] = 7

logger: Final[logging.Logger] = logging.getLogger("facetmedia")

#: The runner verb registrations the validator looks for in an entry file.
DOCTOR_VERB_RE: re.Pattern[str] = re.compile(r"""@runner\.verb\(\s*['"]doctor['"]\s*\)""")
PROBE_VERB_RE: re.Pattern[str] = re.compile(r"""@runner\.verb\(\s*['"]probe['"]\s*\)""")
DRY_RUN_VERB_RE: re.Pattern[str] = re.compile(r"""@runner\.verb\(\s*['"]dry-run['"]\s*\)""")
SERVE_VERB_RE: re.Pattern[str] = re.compile(r"""@runner\.verb\(\s*['"]serve['"]\s*\)""")
RUNNER_VERB_KEY: str = "runner.verb"


def _load(
    root: Path, *, strict: bool = False
) -> tuple[Registry | None, list[Problem], list[Problem]]:
    loader = RegistryLoader(root, strict=strict)
    registry = loader.load()
    return registry, sorted(loader.problems), sorted(loader.warnings)


def load_registry(path: Path) -> Registry:
    """Load a registry checkout, raising on the first problem found.

    The message names the file and the dotted key so a registry author can go
    straight to the broken line.
    """

    registry, problems, warnings = _load(Path(path))
    if problems:
        first = problems[0]
        raise FacetError(
            "internal",
            f"{first.file}: {first.key}: {first.problem}",
            details={
                "file": first.file,
                "key": first.key,
                "problem": first.problem,
            },
        )
    if registry is None:
        raise FacetError("internal", f"{path}: no index.toml")
    add_warnings(warning_lines(warnings))
    return registry


def warning_lines(warnings: Sequence[Problem]) -> list[str]:
    """One line per drifted file: ``file: k1, k2: problem``.

    Keys sharing a file and a problem fold into one line so one command
    prints one warning per package, as the spec asks.
    """
    grouped: dict[tuple[str, str], list[str]] = {}
    for warning in sorted(warnings):
        grouped.setdefault((warning.file, warning.problem), []).append(warning.key)
    return [f"{file}: {', '.join(keys)}: {problem}" for (file, problem), keys in grouped.items()]


def validate_findings(path: Path, *, strict: bool = False) -> tuple[list[Problem], list[Problem]]:
    """A registry's errors and drift warnings, each sorted.

    Without flags the drift cases (an overlong summary, an unknown key)
    are warnings; with ``strict`` they are errors, as they always were.
    """
    root = Path(path)
    registry, problems, warnings = _load(root, strict=True)
    if strict:
        problems = sorted([*problems, *warnings])
        warnings = []
    found = [
        *problems,
        *_package_file_problems(root, registry),
        *recommended_problems(registry),
    ]
    drift = list(warnings) if registry is not None else []
    return sorted(found), sorted(drift)


def validate_registry(path: Path) -> list[dict[str, str]]:
    """Return every problem in the registry at ``path``, sorted, never raising."""

    errors, warnings = validate_findings(path)
    return [problem.as_dict() for problem in [*errors, *warnings]]


def recommended_problems(registry: Registry | None) -> list[Problem]:
    """Every tier recommended for a task twice, once per second holder.

    At most one capability per task may be recommended for a given tier
    across the whole registry.  Capabilities sort by id so the first holder
    keeps the tier and each later one is reported; this runs in
    ``validate_registry`` only, never as a load error.
    """
    if registry is None:
        return []
    seen: dict[tuple[str, str], str] = {}
    found: list[Problem] = []
    capabilities = sorted(
        (
            capability
            for package in registry.packages.values()
            for capability in package.capabilities
        ),
        key=lambda item: item.id,
    )
    for capability in capabilities:
        if capability.task is None:
            continue
        name = capability.id.removeprefix(f"{capability.package}.")
        for tier in sorted(capability.recommended):
            key = (capability.task, tier)
            if key in seen:
                found.append(
                    Problem(
                        f"packages/{capability.package}/package.toml",
                        f"capabilities.{name}.recommended.{tier}",
                        f"already recommended for {tier}: {seen[key]}",
                    )
                )
                continue
            seen[key] = capability.id
    return found


def _package_dirs(root: Path) -> list[Path]:
    packages = root / "packages"
    if not packages.is_dir():
        return []
    return sorted(path for path in packages.iterdir() if path.is_dir())


def _package_file_problems(root: Path, registry: Registry | None) -> list[Problem]:
    # Every package directory needs its environment files, even when its manifest
    # is broken: their names do not depend on the manifest. The entry and the
    # viewers are only known from a valid manifest, so those are checked for
    # loaded packages alone.
    skipped = {package.name for package in registry.skipped} if registry is not None else set()
    problems = [
        Problem(f"packages/{directory.name}/{name}", "", "missing")
        for directory in _package_dirs(root)
        if directory.name not in skipped
        for name in ("pyproject.toml", "uv.lock")
        if not (directory / name).is_file()
    ]
    if registry is None:
        return problems
    envless = {
        package.name
        for package in registry.packages.values()
        if package.engine_type in {"node", "host-app", "binary"}
    } | skipped
    if envless:
        # A node package has no python environment, a host-app package has no
        # environment at all, and a binary package's files come from its
        # release archive, so none needs the package directory's
        # pyproject.toml/uv.lock.
        problems = [problem for problem in problems if problem.file.split("/")[1] not in envless]
    viewers: set[str] = set()
    for package in registry.packages.values():
        base = f"packages/{package.name}"
        entry_file = package.directory / package.entry
        if package.engine_type != "binary":
            if not entry_file.is_file():
                problems.append(Problem(f"{base}/{package.entry}", "", "missing"))
            elif package.engine_type not in {"host-app", "node"}:
                # A host-app script runs inside Blender or FreeCAD, not
                # against the runner SDK, so the verb decorators never apply;
                # a node entry is JavaScript, not a Python static parse.
                problems.extend(
                    _verb_problems(f"{base}/{package.entry}", entry_file, package.capabilities)
                )
        problems.extend(
            validate_skill(
                package.directory,
                package.name,
                tuple(cap.id for cap in package.capabilities),
            )
        )
        if entry_file.is_file() and any(
            capability.preview_tool is not None for capability in package.capabilities
        ):
            problems.extend(_serve_problems(f"{base}/{package.entry}", entry_file))
        for capability in package.capabilities:
            if capability.viewer in viewers:
                continue
            viewers.add(capability.viewer)
            viewer_file = root / "viewers" / capability.viewer / "index.html"
            if not viewer_file.is_file():
                problems.append(Problem(f"viewers/{capability.viewer}/index.html", "", "missing"))
    return problems


def _verb_problems(
    file: str, entry_file: Path, capabilities: Sequence[Capability]
) -> list[Problem]:
    """The runner verb problems of one entry file, found by a static parse.

    No environment is needed: the entry is text, and the validator looks for
    the decorator registrations the protocol names. A paid capability needs
    the ``dry-run`` verb its quote comes from.
    """
    try:
        text = entry_file.read_text(encoding="utf-8")
    except OSError:
        return []
    found: list[Problem] = []
    if not DOCTOR_VERB_RE.search(text):
        found.append(Problem(file, RUNNER_VERB_KEY, "missing doctor verb"))
    if PROBE_VERB_RE.search(text):
        found.append(Problem(file, RUNNER_VERB_KEY, "rename probe to doctor"))
    if any(cap.paid for cap in capabilities) and not DRY_RUN_VERB_RE.search(text):
        found.append(Problem(file, RUNNER_VERB_KEY, "missing dry-run verb"))
    return found


def _serve_problems(file: str, entry_file: Path) -> list[Problem]:
    """The missing ``serve`` registration of a package declaring a tool.

    Every engine answers the same way: a capability with ``preview_tool``
    needs its runner to register ``serve``, checked like ``has_auth_verb``.
    """
    try:
        text = entry_file.read_text(encoding="utf-8")
    except OSError:
        return []
    if SERVE_VERB_RE.search(text) is not None:
        return []
    return [Problem(file, RUNNER_VERB_KEY, "missing serve verb")]


def override_dir() -> Path | None:
    """The ``FACET_REGISTRY`` development directory, or ``None`` when unset.

    The override is validated here and nowhere else, so the directory a run
    reads and the directory an asset record names are always the same one.
    """
    override = os.environ.get("FACET_REGISTRY")
    if not override:
        return None
    path = Path(override)
    if not path.is_absolute():
        raise FacetError(
            "invalid_input",
            "FACET_REGISTRY must be an absolute path",
            details={"FACET_REGISTRY": override},
        )
    return path


def registry_dir() -> Path:
    """The registry directory in use: ``FACET_REGISTRY``, else the snapshot.

    An empty facet home fetches the registry once, before the first use, so a
    fresh install works with one command.
    """

    override = override_dir()
    if override is not None:
        return override
    home = Home.peek_env()
    commit = _recorded_commit(home)
    if commit is None:
        commit = _first_use(home)
    return home.registry_dir(commit)


def snapshot_commit() -> str | None:
    """The commit of the snapshot ``facet update`` recorded, or ``None``.

    Asset records name this commit, so the registry a run read is never
    guessed.
    """
    return _recorded_commit(Home.peek_env())


def snapshot_identity() -> dict[str, str]:
    """Which snapshot is in use: the ``FACET_REGISTRY`` path, else commit+ref.

    ``facet list`` reports this so a client knows what it discovered against;
    with the override set the path says it, otherwise ``state/registry.json``
    names the commit ``facet update`` pinned and the ref it pinned from.
    """
    override = override_dir()
    if override is not None:
        return {"path": str(override)}
    state = _recorded_state(Home.peek_env())
    commit = state.get("commit")
    ref = state.get("ref")
    return {
        "commit": commit if isinstance(commit, str) else "",
        "ref": ref if isinstance(ref, str) else "",
    }


def recorded_snapshot() -> dict[str, str] | None:
    """The recorded snapshot's commit and UTC fetch date, or ``None``.

    The date is the UTC date ``state/registry.json`` was last written: that
    file is rewritten each time ``facet update`` fetches. With the
    ``FACET_REGISTRY`` override set, or with no commit recorded, there is no
    snapshot to name.
    """
    if override_dir() is not None:
        return None
    home = Home.peek_env()
    commit = _recorded_commit(home)
    if commit is None:
        return None
    mtime = home.state_file("registry.json").stat().st_mtime
    fetched = datetime.fromtimestamp(mtime, UTC).date().isoformat()
    return {"commit": commit, "fetched": fetched}


def snapshot_line(snapshot: dict[str, str], today: date) -> str:
    """The one-line statement of which snapshot a plan read, with a stale hint."""
    text = f"registry snapshot {snapshot['commit'][:7]}, fetched {snapshot['fetched']}"
    age = (today - date.fromisoformat(snapshot["fetched"])).days
    if age >= STALE_DAYS:
        return f"{text}; run `facet update` to read newer packages."
    return f"{text}."


def _recorded_commit(home: Home) -> str | None:
    """The commit ``state/registry.json`` records, or ``None`` when absent."""
    commit = _recorded_state(home).get("commit")
    if not isinstance(commit, str) or not commit:
        return None
    return commit


def _recorded_state(home: Home) -> dict[str, object]:
    """The parsed ``state/registry.json``; ``{}`` when absent or not a table."""
    state_file = home.state_file("registry.json")
    try:
        state = json.loads(state_file.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        raise FacetError("internal", f"{state_file}: corrupt registry state") from exc
    return state if isinstance(state, dict) else {}


def _first_use(home: Home) -> str:
    """Fetch the registry once, then return the commit it recorded.

    No lock is taken: a caller such as ``facet update`` already holds the
    exclusive lock, and a second descriptor on the same file would deadlock.
    """
    message = "fetching the registry (first use)"
    logger.info("%s", message)
    if verbose():
        print(message, file=sys.stderr)
    # Imported here because facetmedia.update imports this module: a top-level
    # import would be a cycle.
    from facetmedia import update  # noqa: PLC0415

    update.update_registry(home.ensure(), update.default_ref())
    commit = _recorded_commit(home)
    if commit is None:
        raise FacetError(
            "download_failed",
            "no registry snapshot is available",
            hint=update.HINT,
        )
    return commit


def load_active_registry() -> Registry:
    """Load the registry ``registry_dir`` selects."""

    return load_registry(registry_dir())
