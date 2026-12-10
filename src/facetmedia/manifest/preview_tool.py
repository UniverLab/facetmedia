"""Read a capability's optional ``[capabilities.<c>.preview_tool]`` table.

A package declares one gallery tool per capability at most: a short
``label`` for the card button and an ``accepts`` list naming the asset
kinds (``CAPABILITY_KINDS``) or file suffixes (``".png"``) the tool
opens. Any problem returns ``None`` and records exactly one problem.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, Final

from facetmedia.registry_types import CAPABILITY_KINDS, PreviewTool

_SUFFIX_RE: Final[re.Pattern[str]] = re.compile(r"\.[a-z0-9][a-z0-9._-]*\Z")
_LABEL_LIMIT: Final[int] = 24


def read_preview_tool(loader: Any, raw: object, file: str, prefix: str) -> PreviewTool | None:
    """The capability's gallery tool, or ``None`` when absent or broken."""
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        loader.add(file, f"{prefix}preview_tool", "type")
        return None
    allowed = frozenset({"label", "accepts"})
    for key in sorted(raw):
        if key not in allowed:
            loader.add(file, f"{prefix}preview_tool.{key}", "unknown")
    label = raw.get("label")
    accepts = raw.get("accepts")
    ok = True
    if not isinstance(label, str) or not 1 <= len(label) <= _LABEL_LIMIT:
        loader.add(file, f"{prefix}preview_tool.label", "value")
        ok = False
    if not _valid_accepts(accepts):
        loader.add(file, f"{prefix}preview_tool.accepts", "value")
        ok = False
    if not ok:
        return None
    assert isinstance(label, str)
    assert isinstance(accepts, list)
    return PreviewTool(label=label, accepts=tuple(accepts))


def _valid_accepts(value: object) -> bool:
    """Whether ``value`` is a non-empty list of kinds or dot suffixes."""
    if not isinstance(value, list) or not value:
        return False
    for entry in value:
        if not isinstance(entry, str) or not entry:
            return False
        if entry in CAPABILITY_KINDS:
            continue
        if _SUFFIX_RE.fullmatch(entry) is not None:
            continue
        return False
    return True
