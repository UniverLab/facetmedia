"""The optional ``min_facet`` a catalog's ``index.toml`` declares."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from packaging.version import InvalidVersion, Version

if TYPE_CHECKING:
    from facetmedia.manifest import RegistryLoader


def read_min_facet(loader: RegistryLoader, index: Mapping[str, Any]) -> str:
    """The PEP 440 ``min_facet``; ``""`` when absent, and a malformed value is an error."""
    raw = loader.string(index, "min_facet", "index.toml", "", required=False)
    if not raw:
        return ""
    try:
        Version(raw)
    except InvalidVersion:
        loader.add("index.toml", "min_facet", "value")
        return ""
    return raw
