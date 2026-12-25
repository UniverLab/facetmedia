"""Read a capability's optional ``own_flow_input`` key and check it.

``own_flow_input = "<name>"`` names a ``path`` input whose value is a flow
file the piece supplies itself. The run gate then reads that file to find
the models it really loads, instead of the default flow's models. The key
is only meaningful beside ``flow_models`` and ``flow_input``, and the
named input must exist and be a ``path``. Any problem returns ``None`` and
records exactly one problem.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from facetmedia.registry_types import Field


def read_own_flow_input(
    loader: Any,
    item: Mapping[str, Any],
    inputs: tuple[Field, ...],
    file: str,
    prefix: str,
) -> str | None:
    """The capability's own-flow input name, or ``None`` when absent or broken."""
    if "own_flow_input" not in item:
        return None
    key = f"{prefix}own_flow_input"
    name = item["own_flow_input"]
    if not isinstance(name, str) or not name:
        loader.add(file, key, "value")
        return None
    if "flow_models" not in item or "flow_input" not in item:
        loader.add(file, key, "requires flow_models and flow_input")
        return None
    field = next((entry for entry in inputs if entry.name == name), None)
    if field is None:
        loader.add(file, key, f"unknown input {name}")
        return None
    if field.type != "path":
        loader.add(file, key, "value")
        return None
    return name
