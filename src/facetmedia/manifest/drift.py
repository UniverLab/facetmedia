"""Drift between this core and a registry built for the next facet.

A registry a little ahead (an unknown key such as
``capabilities.bed.i18n.es.timing``) or a little behind (a summary over 120
characters) still loads: those two cases are warnings, errors only in
strict validation. Everything else stays an error, as before.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from facetmedia.registry_types import Problem

if TYPE_CHECKING:
    from facetmedia.manifest import RegistryLoader


def warn(loader: RegistryLoader, file: str, key: str, problem: str) -> None:
    """Record one drift warning on the loader, once per file, key and problem."""

    found = Problem(file, key, problem)
    if found not in loader.warnings:
        loader.warnings.append(found)


def unknown_drift(
    loader: RegistryLoader,
    table: Mapping[str, Any],
    allowed: frozenset[str],
    file: str,
    prefix: str,
) -> None:
    """Warn ``unknown`` once per key the loader does not recognise."""

    for key in sorted(table):
        if key not in allowed:
            warn(loader, file, f"{prefix}{key}", "unknown")
