"""Optional capability discovery keys: task, recommended tiers, when, timing.

Core only; the registry fills the data in a following spec.  ``task`` is one
id from the closed list in ``facetmedia.registry_types`` so finding by task
stays useful.  ``recommended`` names the machine tiers this capability is
the pick for.  ``when`` is one sentence on choosing it over its task
siblings.  ``timing`` is free-text measured durations, with the same
per-language variant summaries already have.  Each reader records loader
problems instead of raising, matching the manifest module's style.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Final

from facetmedia.manifest.drift import warn
from facetmedia.manifest.i18n import read_i18n
from facetmedia.registry_types import TASKS, TIERS

if TYPE_CHECKING:
    from facetmedia.manifest import RegistryLoader

SUMMARY_LIMIT: Final[int] = 120
WHEN_LIMIT: Final[int] = 160
TIMING_LIMIT: Final[int] = 240


def read_summary(
    loader: RegistryLoader, item: Mapping[str, Any], file: str, prefix: str
) -> str | None:
    """The English summary: required, 1 to 120 characters."""

    value = item.get("summary")
    if value is None:
        loader.add(file, f"{prefix}summary", "required")
        return None
    if not isinstance(value, str):
        loader.add(file, f"{prefix}summary", "type")
        return None
    if not value:
        loader.add(file, f"{prefix}summary", f"value: 1 to {SUMMARY_LIMIT} characters")
        return None
    if len(value) > SUMMARY_LIMIT:
        warn(loader, file, f"{prefix}summary", f"value: 1 to {SUMMARY_LIMIT} characters")
    return value


def read_task(
    loader: RegistryLoader, item: Mapping[str, Any], file: str, prefix: str
) -> str | None:
    """The capability's task id, or ``None`` when undeclared."""

    value = item.get("task")
    if value is None:
        return None
    if not isinstance(value, str):
        loader.add(file, f"{prefix}task", "type")
        return None
    if value not in TASKS:
        loader.add(file, f"{prefix}task", f"value: one of {', '.join(sorted(TASKS))}")
        return None
    return value


def read_recommended(
    loader: RegistryLoader, item: Mapping[str, Any], file: str, prefix: str
) -> dict[str, bool]:
    """The recommended tiers table: every key a tier, every value true."""

    raw = item.get("recommended")
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        loader.add(file, f"{prefix}recommended", "type")
        return {}
    found: dict[str, bool] = {}
    for tier in sorted(raw):
        key = f"{prefix}recommended.{tier}"
        if tier not in TIERS:
            loader.add(file, key, f"value: one of {', '.join(sorted(TIERS))}")
            continue
        if raw[tier] is not True:
            loader.add(file, key, "value: must be true")
            continue
        found[tier] = True
    return found


def read_when(loader: RegistryLoader, item: Mapping[str, Any], file: str, prefix: str) -> str:
    """The one-sentence chooser's note, or ``""`` when undeclared."""

    value = item.get("when")
    if value is None:
        return ""
    if not isinstance(value, str):
        loader.add(file, f"{prefix}when", "type")
        return ""
    if not 1 <= len(value) <= WHEN_LIMIT:
        loader.add(file, f"{prefix}when", f"value: 1 to {WHEN_LIMIT} characters")
        return ""
    return value


def read_timing(
    loader: RegistryLoader, item: Mapping[str, Any], file: str, prefix: str
) -> tuple[str, Mapping[str, str]]:
    """The measured-durations text and its per-language variants."""

    value = item.get("timing")
    if value is None:
        timing = ""
    elif not isinstance(value, str):
        loader.add(file, f"{prefix}timing", "type")
        timing = ""
    elif not 1 <= len(value) <= TIMING_LIMIT:
        loader.add(file, f"{prefix}timing", f"value: 1 to {TIMING_LIMIT} characters")
        timing = ""
    else:
        timing = value
    timing_i18n = read_i18n(
        loader,
        item.get("i18n"),
        file,
        f"{prefix}i18n.",
        key="timing",
        limit=TIMING_LIMIT,
        required=False,
    )
    return timing, timing_i18n
