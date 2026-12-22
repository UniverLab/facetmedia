"""Capabilities a pull leaves locked: flows gated on unaccepted models.

A model with ``requires_acceptance = true`` is fetched only after its
licence is accepted, so ``facet pull`` installs the environment and every
model that needs no acceptance, and reports the flows that stay locked:
each capability whose manifest models hold an unaccepted model that
requires acceptance. Pull cannot know which model a piece will select, so
any unaccepted model locks the whole capability; ``facet run`` keeps its
exact per-piece gate and refuses a locked flow until it is accepted.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from facetmedia import licenses
from facetmedia.registry_types import Model, Package, capability_models

__all__ = [
    "accepted_map",
    "human_lines",
    "locked_flows",
    "missing_entries",
    "unaccepted_ids",
]


def accepted_map(models: Iterable[Model]) -> dict[str, bool]:
    """Whether an acceptance is recorded for each model, by id.

    The spdx-match rule lives in :func:`facetmedia.licenses.accepted_models`:
    a record matches only when its ``spdx`` equals the manifest's current one.
    """
    return licenses.accepted_models(models)


def missing_entries(models: Iterable[Model], accepted: Mapping[str, bool]) -> list[dict[str, str]]:
    """One entry per model that requires acceptance and has none recorded."""
    return [
        {
            "id": model.id,
            "spdx": model.spdx,
            "terms_url": model.terms_url,
            "command": f"facet license accept {model.id}",
        }
        for model in models
        if model.requires_acceptance and not accepted.get(model.id, False)
    ]


def unaccepted_ids(models: Iterable[Model]) -> set[str]:
    """The ids of the models that require acceptance and have none recorded."""
    wanted = list(models)
    return {entry["id"] for entry in missing_entries(wanted, accepted_map(wanted))}


def locked_flows(
    package: Package, accepted: Mapping[str, bool] | None = None
) -> list[dict[str, Any]]:
    """One row per capability that stays locked, with the models locking it.

    A capability with a ``model`` input gates the model the piece selects,
    so its manifest models are the package-wide listing: any unaccepted one
    locks it, because pull cannot know the piece's choice.
    """
    own = accepted_map(package.models) if accepted is None else accepted
    flows: list[dict[str, Any]] = []
    for capability in package.capabilities:
        missing = missing_entries(capability_models(package, capability), own)
        if missing:
            flows.append({"capability": capability.id, "models": missing})
    return flows


def human_lines(flows: Iterable[Mapping[str, Any]]) -> list[str]:
    """One line per locked model: its flow, licence, terms and unlock command."""
    lines: list[str] = []
    for flow in flows:
        models = flow.get("models")
        if not isinstance(models, list):
            continue
        for model in models:
            if not isinstance(model, Mapping):
                continue
            lines.append(
                f"locked flow {flow.get('capability')}: model {model.get('id')} "
                f"({model.get('spdx')}) {model.get('terms_url')} "
                f"unlock with `{model.get('command')}`"
            )
    return lines
