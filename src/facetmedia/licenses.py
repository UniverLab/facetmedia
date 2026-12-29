"""Recorded licence acceptance for models that carry terms.

A model with ``requires_acceptance = true`` (OmniVoice is CC-BY-NC, for
example) is used only after the person who governs the machine has accepted
its terms once, explicitly, with ``facet license accept <model-id>``. The
record lives in ``<home>/state/licenses.json`` and carries who accepted
(the system login name) and how (``interactive`` or ``flag``).
"""

from __future__ import annotations

import dataclasses
import getpass
import sys
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from facetmedia.contract import FacetError
from facetmedia.home import Home, atomic_write_json, read_json
from facetmedia.registry import load_active_registry
from facetmedia.registry_types import Model, Package

STATE_VERSION = 1

RESPONSIBILITY_LINE = (
    "Accepting makes the person who runs facet responsible for complying with these terms."
)
NON_COMMERCIAL_LINE = "Commercial use is not allowed."
CANCELLED_LINE = "cancelled; nothing was recorded"
NEEDS_PERSON_HINT = "run it in a terminal, or pass --yes"

ACCEPTED = "accepted"
CANCELLED = "cancelled"
MOOT = "moot"


@dataclasses.dataclass(frozen=True)
class Acceptance:
    """What one :func:`accept` call did, and the record it wrote when it did.

    ``state`` is ``accepted`` (the record is there), ``cancelled`` (the
    person pressed Enter) or ``moot`` (the model carries no terms). Nothing
    is recorded unless it is ``accepted``.
    """

    state: str
    record: dict[str, Any] | None = None


def prompt_text(model_id: str) -> str:
    """The confirmation prompt, naming the exact text that records acceptance."""
    return f'Type "{model_id}" to accept, or press Enter to cancel: '


def find_model(model_id: str) -> tuple[Package, Model] | None:
    """The ``(package, model)`` for ``model_id``, or ``None`` when unknown."""
    registry = load_active_registry()
    for package in registry.packages.values():
        for model in package.models:
            if model.id == model_id:
                return package, model
    return None


def acceptance_ids() -> list[str]:
    """Every model id in the registry that requires acceptance, sorted."""
    registry = load_active_registry()
    found = [
        model.id
        for package in registry.packages.values()
        for model in package.models
        if model.requires_acceptance
    ]
    return sorted(found)


def accepted_models(models: Iterable[Model]) -> dict[str, bool]:
    """Whether an acceptance is recorded for each model, by id.

    ``facet describe`` reports this per model; a record matches only when its
    ``spdx`` equals the manifest's current ``spdx``, as in :func:`require`.
    """
    records = _read_accepted(Home.peek_env())
    return {model.id: _matching_record(model, records) is not None for model in models}


def warn(package: Package, model: Model) -> None:
    """Print what is being accepted to stderr, always before accepting."""
    print(f"model {model.id}", file=sys.stderr)
    print(f"package {package.name}", file=sys.stderr)
    print(f"spdx {model.spdx}", file=sys.stderr)
    print(f"commercial_use {str(model.commercial_use).lower()}", file=sys.stderr)
    print(f"terms_url {model.terms_url}", file=sys.stderr)
    if not model.commercial_use:
        print(NON_COMMERCIAL_LINE, file=sys.stderr)
    print(RESPONSIBILITY_LINE, file=sys.stderr)


def _now_z() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _read_accepted(home: Home) -> list[dict[str, Any]]:
    state: object = read_json(home.licenses_file, {})
    if not isinstance(state, dict):
        return []
    records = state.get("accepted")
    if not isinstance(records, list):
        return []
    return [record for record in records if isinstance(record, dict)]


def _matching_record(model: Model, records: list[dict[str, Any]]) -> dict[str, Any] | None:
    for record in records:
        if record.get("model") == model.id and record.get("spdx") == model.spdx:
            return record
    return None


def decide(model_id: str, typed: str) -> Acceptance:
    """Whether ``typed`` confirms ``model_id``: cancelled, or accepted to record.

    An empty answer cancels and records nothing; a mismatch raises
    ``invalid_input`` and records nothing.  This is the pure comparison behind
    :func:`accept`: the direct form feeds it what ``input()`` read, the wizard
    feeds it what the questionary text prompt read, so the wizard path never
    hides a second prompt inside this module.
    """
    if typed == "":
        return Acceptance(CANCELLED)
    if typed != model_id:
        raise FacetError(
            "invalid_input",
            f'confirmation did not match; nothing was recorded (expected "{model_id}")',
            details={"model": model_id},
        )
    return Acceptance(ACCEPTED)


def _write_accepted(home: Home, records: list[dict[str, Any]]) -> None:
    atomic_write_json(
        home.licenses_file, {"version": STATE_VERSION, "accepted": records}, home.tmp_dir
    )


def record(model: Model, method: str) -> Acceptance:
    """Write the acceptance record for an already-confirmed ``model``."""
    entry: dict[str, Any] = {
        "model": model.id,
        "spdx": model.spdx,
        "terms_url": model.terms_url,
        "commercial_use": model.commercial_use,
        "by": getpass.getuser(),
        "at": _now_z(),
        "method": method,
    }
    home = Home.from_env()
    kept = [
        record_item for record_item in _read_accepted(home) if record_item.get("model") != model.id
    ]
    kept.append(entry)
    _write_accepted(home, kept)
    return Acceptance(ACCEPTED, entry)


def record_backend(model_id: str, repo_id: str, fingerprint: str) -> dict[str, Any]:
    """Attach a backend catalogue receipt to an existing acceptance record."""
    found = find_model(model_id)
    if found is None:
        raise FacetError(
            "invalid_input",
            f"unknown model: {model_id}",
            details={"known": acceptance_ids()},
        )
    _, model = found
    home = Home.from_env()
    records = _read_accepted(home)
    match = _matching_record(model, records)
    if match is None:
        raise FacetError(
            "license_not_accepted",
            f"license not accepted: {model_id} ({model.spdx})",
            hint=f"facet license accept {model_id}",
            details={"models": [{"id": model_id}]},
        )
    backend = match.setdefault("backend", {})
    backend[repo_id] = {"fingerprint": fingerprint, "at": _now_z()}
    _write_accepted(home, records)
    return match


def accept(model_id: str, assume_yes: bool) -> Acceptance:
    """Accept ``model_id``; returns what happened, with the record when accepted.

    Raises ``invalid_input`` for an unknown id or a mistyped confirmation,
    and ``license_needs_person`` when no ``--yes`` flag is given off-terminal.
    """
    found = find_model(model_id)
    if found is None:
        raise FacetError(
            "invalid_input",
            f"unknown model: {model_id}",
            details={"known": acceptance_ids()},
        )
    package, model = found
    if not model.requires_acceptance:
        return Acceptance(MOOT)
    warn(package, model)
    if assume_yes:
        return record(model, "flag")
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise FacetError(
            "license_needs_person",
            "license accept needs a person at a terminal",
            hint=NEEDS_PERSON_HINT,
        )
    verdict = decide(model_id, input(prompt_text(model_id)))
    if verdict.state == CANCELLED:
        return verdict
    return record(model, "interactive")


def list_status() -> list[dict[str, Any]]:
    """Every registry model that requires acceptance, with its record."""
    registry = load_active_registry()
    home = Home.peek_env()
    records = _read_accepted(home)
    rows: list[dict[str, Any]] = []
    for package in registry.packages.values():
        for model in package.models:
            if not model.requires_acceptance:
                continue
            match = _matching_record(model, records)
            rows.append(
                {
                    "id": model.id,
                    "package": package.name,
                    "spdx": model.spdx,
                    "terms_url": model.terms_url,
                    "commercial_use": model.commercial_use,
                    "accepted": match is not None,
                    "by": match.get("by") if match is not None else None,
                    "at": match.get("at") if match is not None else None,
                    "method": match.get("method") if match is not None else None,
                }
            )
    rows.sort(key=lambda row: str(row["id"]))
    return rows


def _missing_from_records(
    wanted: list[Model], records: list[dict[str, Any]]
) -> list[dict[str, str]]:
    return [
        {
            "id": model.id,
            "spdx": model.spdx,
            "terms_url": model.terms_url,
            "commercial_cap": model.commercial_cap,
            "command": f"facet license accept {model.id}",
        }
        for model in wanted
        if _matching_record(model, records) is None
    ]


def unaccepted(models: Iterable[Model]) -> list[dict[str, str]]:
    """The models that require acceptance and have none recorded, without raising.

    A record matches only when its ``spdx`` equals the manifest's current
    ``spdx``: a licence change asks again. Pull uses this to skip what stays
    locked instead of refusing the whole package.
    """
    wanted = [model for model in models if model.requires_acceptance]
    if not wanted:
        return []
    records = _read_accepted(Home.peek_env())
    return _missing_from_records(wanted, records)


def pending_text(pending: list[dict[str, str]]) -> str:
    """``id (spdx): facet license accept id`` for each pending entry."""
    return "; ".join(f"{entry['id']} ({entry['spdx']}): {entry['command']}" for entry in pending)


def pending_warnings(models: Iterable[Model]) -> list[str]:
    """One warning per model whose licence is not accepted yet, with its command."""
    return [
        f"model {entry['id']} ({entry['spdx']}) pending licence acceptance: {entry['command']}"
        for entry in unaccepted(models)
    ]


def split_pending(
    models: Iterable[Model], missing: list[str]
) -> tuple[list[str], list[dict[str, str]]]:
    """The missing ids that are not pending a licence, and the pending entries."""
    pending = unaccepted(models)
    pending_ids = {entry["id"] for entry in pending}
    other = [model_id for model_id in missing if model_id not in pending_ids]
    return other, [entry for entry in pending if entry["id"] in missing]


def require(models: Iterable[Model]) -> list[dict[str, Any]]:
    """The acceptance records for ``models``; raises when one is missing.

    A record matches only when its ``spdx`` equals the manifest's current
    ``spdx``: a licence change asks again.
    """
    wanted = [model for model in models if model.requires_acceptance]
    if not wanted:
        return []
    records = _read_accepted(Home.peek_env())
    missing = _missing_from_records(wanted, records)
    if missing:
        raise FacetError(
            "license_not_accepted",
            "license not accepted: "
            + ", ".join(f"{entry['id']} ({entry['spdx']})" for entry in missing),
            hint="; ".join(str(entry["command"]) for entry in missing),
            details={"models": missing},
        )
    return [match for model in wanted if (match := _matching_record(model, records)) is not None]
