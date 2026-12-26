"""The warning for a package that is experimental on the machine's GPU vendor.

A package lists the vendors it has not been run on yet in
``[requirements] experimental_vendors``. When the card facet would use is of
one of those vendors, the command warns; it never refuses.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Final

from facetmedia import probes
from facetmedia.registry_types import Package

LABELS: Final[dict[str, str]] = {probes.NVIDIA: "NVIDIA", probes.AMD: "AMD"}


def experimental_notice(package: Package) -> str | None:
    """The warning for ``package`` on this machine's card, or ``None``."""
    requirements = package.requirements
    if not requirements.experimental_vendors:
        return None
    card = probes.gpu_for(requirements.gpu_vendors)
    if card is None or card.vendor not in requirements.experimental_vendors:
        return None
    label = LABELS.get(card.vendor, card.vendor.upper())
    return f"{package.name} is experimental on {label} GPUs: it has not been run on this card yet"


def plan_notices(packages: Iterable[Package]) -> list[str]:
    """Every experimental-vendor warning among ``packages``, in order."""
    notices = (experimental_notice(package) for package in packages)
    return [notice for notice in notices if notice is not None]
