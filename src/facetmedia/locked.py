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
from facetmedia.registry_types import Model, Package, capability_models, flow_models_for

__all__ = [
    "accepted_map",
    "cap_lines",
    "commercial_caps",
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
    """One entry per model that requires acceptance and has none recorded.

    Every entry carries the model's commercial cap, so a pull plan and a
    run plan name the cap whether the model is accepted or not.
    """
    return [
        {
            "id": model.id,
            "spdx": model.spdx,
            "terms_url": model.terms_url,
            "commercial_cap": model.commercial_cap,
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
    """One row per locked flow, with the models locking it.

    A capability with a ``flow_models`` mapping reports one row per flow
    whose models hold an unaccepted model that requires acceptance, each
    naming its flow; a flow whose models need no acceptance is not listed
    as locked.  A capability without a mapping keeps today's single row.
    A capability with a ``model`` input gates the model the piece selects,
    so its manifest models are the package-wide listing: any unaccepted one
    locks it, because pull cannot know the piece's choice.  A capability
    that declares both keeps that package-wide row, mirroring the run gate,
    which checks the ``model`` input first.
    """
    own = accepted_map(package.models) if accepted is None else accepted
    flows: list[dict[str, Any]] = []
    for capability in package.capabilities:
        if (
            capability.input("model") is None
            and capability.flow_models
            and capability.flow_input is not None
        ):
            for flow in sorted(capability.flow_models):
                missing = missing_entries(flow_models_for(package, capability, flow), own)
                if missing:
                    flows.append({"capability": capability.id, "flow": flow, "models": missing})
            continue
        missing = missing_entries(capability_models(package, capability), own)
        if missing:
            flows.append({"capability": capability.id, "models": missing})
    return flows


def commercial_caps(models: Iterable[Model], accepted: Mapping[str, bool]) -> list[dict[str, str]]:
    """Every model that carries a commercial cap, accepted or not.

    ``state`` is ``locked`` while acceptance is required and missing,
    ``accepted`` when recorded, and ``free`` when no acceptance is needed.
    A model without a cap is not listed: it has no cap to name.
    """
    return [
        {
            "id": model.id,
            "commercial_cap": model.commercial_cap,
            "state": _cap_state(model, accepted),
        }
        for model in models
        if model.commercial_cap
    ]


def _cap_state(model: Model, accepted: Mapping[str, bool]) -> str:
    if not model.requires_acceptance:
        return "free"
    return "accepted" if accepted.get(model.id, False) else "locked"


def cap_lines(caps: Iterable[Mapping[str, Any]]) -> list[str]:
    """One line per capped model: its id, state and commercial cap."""
    return [
        f"commercial cap {cap.get('id')} ({cap.get('state')}): {cap.get('commercial_cap')}"
        for cap in caps
    ]


def human_lines(flows: Iterable[Mapping[str, Any]]) -> list[str]:
    """One line per locked model: its flow, cap, licence, terms and command.

    A per-flow row names its flow; every line names the model's commercial
    cap alongside the licence, so a cap is never silent.
    """
    lines: list[str] = []
    for flow in flows:
        models = flow.get("models")
        if not isinstance(models, list):
            continue
        label = str(flow.get("capability"))
        if isinstance(flow.get("flow"), str):
            label = f"{label} flow {flow.get('flow')}"
        for model in models:
            if not isinstance(model, Mapping):
                continue
            cap = model.get("commercial_cap")
            cap_text = f" cap {cap}" if isinstance(cap, str) and cap else ""
            lines.append(
                f"locked flow {label}: model {model.get('id')} "
                f"({model.get('spdx')}){cap_text} {model.get('terms_url')} "
                f"unlock with `{model.get('command')}`"
            )
    return lines
