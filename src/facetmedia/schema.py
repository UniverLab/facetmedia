"""Validate a piece against a capability's input schema.

The schema language lives in the registry manifest (``feat(registry)``); this
module turns it into validation and into JSON Schema draft 2020-12 for
``describe``.  It never imports ``jsonschema``.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from decimal import ROUND_FLOOR, Decimal
from pathlib import Path
from typing import Any, Final

from facetmedia.contract import FacetError
from facetmedia.registry import Capability, Field
from facetmedia.registry_types import is_multiple

_INVALID: Final[object] = object()
_JSON_SCHEMA: Final[str] = "https://json-schema.org/draft/2020-12/schema"


def validate(cap: Capability, piece: Mapping[str, Any], piece_dir: Path) -> dict[str, Any]:
    """Return the piece's inputs with defaults filled and paths resolved.

    Every problem is collected; if there is at least one, raise
    ``FacetError("invalid_input")`` with ``details["errors"]``.
    """

    errors: list[dict[str, str]] = []
    values = _validate_object(cap.inputs, piece, "", Path(piece_dir), errors)
    if errors:
        hint = "\n".join(f"{e['field']}: {e.get('rule', e['problem'])}" for e in errors)
        raise FacetError(
            "invalid_input",
            f"invalid inputs for {cap.id}",
            hint=hint,
            details={"errors": errors},
        )
    return values


def _validate_object(
    fields: tuple[Field, ...],
    values: Mapping[str, Any],
    prefix: str,
    piece_dir: Path,
    errors: list[dict[str, str]],
) -> dict[str, Any]:
    by_name = {field.name: field for field in fields}
    for name in values:
        if name not in by_name:
            errors.append({"field": f"{prefix}{name}", "problem": "unknown"})
    result: dict[str, Any] = {}
    for field in fields:
        path = f"{prefix}{field.name}"
        if field.name not in values:
            if field.has_default:
                default = _default_value(field, path, piece_dir, errors)
                if default is not _INVALID:
                    result[field.name] = default
            elif field.required:
                errors.append({"field": path, "problem": "required"})
            continue
        checked = _check_field(field, values[field.name], path, piece_dir, errors)
        if checked is not _INVALID:
            result[field.name] = checked
    return result


def _check_field(
    field: Field,
    value: Any,
    path: str,
    piece_dir: Path,
    errors: list[dict[str, str]],
) -> Any:
    if field.type == "array":
        return _check_array(field, value, path, piece_dir, errors)
    if field.type == "object":
        return _check_object(field, value, path, piece_dir, errors)
    checked = _check_scalar(field, value, path, piece_dir, errors)
    if checked is _INVALID:
        return _INVALID
    if field.type in {"integer", "number"}:
        return _check_number_constraints(field, checked, path, errors)
    return checked


def _check_number_constraints(
    field: Field,
    checked: int | float,
    path: str,
    errors: list[dict[str, str]],
) -> Any:
    if field.min is not None and checked < field.min:
        errors.append({"field": path, "problem": "min"})
        return _INVALID
    if field.max is not None and checked > field.max:
        errors.append({"field": path, "problem": "max"})
        return _INVALID
    if field.multiple_of is not None and not is_multiple(checked, field.multiple_of):
        candidates = _multiple_candidates(field, checked)
        divisor = _format_number(field.multiple_of)
        if candidates:
            joined = ", ".join(_format_number(candidate) for candidate in candidates)
            rule = f"not a multiple of {divisor}; nearest valid: {joined}"
        else:
            low = _format_bound(field.min, "-inf")
            high = _format_bound(field.max, "inf")
            rule = f"not a multiple of {divisor}; no valid value within {low}..{high}"
        errors.append({"field": path, "problem": "multiple_of", "rule": rule})
        return _INVALID
    return checked


def _multiple_candidates(field: Field, value: int | float) -> list[int | float]:
    """The multiples just below and above value that also satisfy min/max."""

    exact = Decimal(str(value))
    step = Decimal(str(field.multiple_of))
    if not exact.is_finite():
        return []
    low = _floor_multiple(exact, step)
    candidates: list[int | float] = []
    for raw in (low, low + step):
        if field.min is not None and raw < Decimal(str(field.min)):
            continue
        if field.max is not None and raw > Decimal(str(field.max)):
            continue
        candidates.append(_to_number(raw))
    return candidates


def _floor_multiple(value: Decimal, step: Decimal) -> Decimal:
    """The greatest multiple of step at or below value.

    ``Decimal //`` truncates toward zero, which would skip a multiple below
    a negative value, so round the quotient down explicitly.
    """

    return (value / step).to_integral_value(rounding=ROUND_FLOOR) * step


def _to_number(raw: Decimal) -> int | float:
    """A decimal as an int when integral, else a float."""

    return int(raw) if raw == raw.to_integral_value() else float(raw)


def _format_number(value: int | float) -> str:
    """A number without a trailing ``.0``."""

    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _format_bound(value: float | None, missing: str) -> str:
    """A min/max bound for the no-valid-value message."""

    return _format_number(value) if value is not None else missing


def _default_value(field: Field, path: str, piece_dir: Path, errors: list[dict[str, str]]) -> Any:
    if field.type == "path" and isinstance(field.default, str):
        return _check_path(field.default, path, piece_dir, errors)
    if (
        field.type == "array"
        and field.item is not None
        and field.item.type == "path"
        and isinstance(field.default, list)
    ):
        return _check_array(field, field.default, path, piece_dir, errors)
    if field.type == "object" and isinstance(field.default, dict):
        return _validate_object(field.fields, field.default, f"{path}.", piece_dir, errors)
    return field.default


def _check_path(value: Any, path: str, piece_dir: Path, errors: list[dict[str, str]]) -> Any:
    if not isinstance(value, str):
        errors.append({"field": path, "problem": "type"})
        return _INVALID
    resolved = (piece_dir / value).resolve()
    if not resolved.exists():
        errors.append({"field": path, "problem": "not_found"})
        return _INVALID
    return str(resolved)


def _check_scalar(
    field: Field, value: Any, path: str, piece_dir: Path, errors: list[dict[str, str]]
) -> Any:
    if field.type == "path":
        return _check_path(value, path, piece_dir, errors)
    if not _type_matches(field.type, value):
        errors.append({"field": path, "problem": "type"})
        return _INVALID
    if field.type == "enum" and value not in field.values:
        rule = f"must be one of: {', '.join(field.values)}"
        errors.append({"field": path, "problem": "enum", "rule": rule})
        return _INVALID
    if (
        field.pattern is not None
        and isinstance(value, str)
        and re.fullmatch(field.pattern, value) is None
    ):
        rule = f"must match {field.pattern}"
        errors.append({"field": path, "problem": "pattern", "rule": rule})
        return _INVALID
    return value


def _type_matches(field_type: str, value: Any) -> bool:
    if field_type in {"string", "enum", "path"}:
        return isinstance(value, str)
    if field_type == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if field_type == "number":
        return isinstance(value, int | float) and not isinstance(value, bool)
    if field_type == "boolean":
        return isinstance(value, bool)
    return False


def _check_object(
    field: Field,
    value: Any,
    path: str,
    piece_dir: Path,
    errors: list[dict[str, str]],
) -> Any:
    if not isinstance(value, dict):
        errors.append({"field": path, "problem": "type"})
        return _INVALID
    return _validate_object(field.fields, value, f"{path}.", piece_dir, errors)


def _check_array(
    field: Field,
    value: Any,
    path: str,
    piece_dir: Path,
    errors: list[dict[str, str]],
) -> Any:
    if not isinstance(value, list):
        errors.append({"field": path, "problem": "type"})
        return _INVALID
    if field.min_items is not None and len(value) < field.min_items:
        errors.append({"field": path, "problem": "min_items"})
        return _INVALID
    if field.max_items is not None and len(value) > field.max_items:
        errors.append({"field": path, "problem": "max_items"})
        return _INVALID
    if field.item is not None:
        scalar_items: list[Any] = []
        for position, element in enumerate(value):
            checked = _check_field(field.item, element, f"{path}[{position}]", piece_dir, errors)
            if checked is not _INVALID:
                scalar_items.append(checked)
        return scalar_items
    items: list[dict[str, Any]] = []
    for position, item in enumerate(value):
        item_path = f"{path}[{position}]"
        if not isinstance(item, dict):
            errors.append({"field": item_path, "problem": "type"})
            continue
        items.append(_validate_object(field.items, item, f"{item_path}.", piece_dir, errors))
    return items


def to_json_schema(cap: Capability) -> dict[str, Any]:
    """The capability's inputs as JSON Schema draft 2020-12."""

    return {
        "$schema": _JSON_SCHEMA,
        "title": cap.id,
        "description": cap.summary,
        "type": "object",
        "properties": {field.name: _field_schema(field) for field in cap.inputs},
        "required": [field.name for field in cap.inputs if field.required],
        "additionalProperties": False,
    }


def _field_schema(field: Field) -> dict[str, Any]:
    schema = _type_schema(field)
    if field.has_default:
        schema["default"] = field.default
    if field.description:
        schema["description"] = field.description
    if field.min is not None:
        schema["minimum"] = field.min
    if field.max is not None:
        schema["maximum"] = field.max
    if field.multiple_of is not None:
        schema["multiple_of"] = field.multiple_of
    if field.pattern is not None:
        schema["pattern"] = field.pattern
    return schema


def _object_schema(fields: tuple[Field, ...]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {sub.name: _field_schema(sub) for sub in fields},
        "required": [sub.name for sub in fields if sub.required],
        "additionalProperties": False,
    }


def _type_schema(field: Field) -> dict[str, Any]:
    if field.type == "enum":
        return {"type": "string", "enum": list(field.values)}
    if field.type == "path":
        return {"type": "string", "format": "path"}
    if field.type == "object":
        return _object_schema(field.fields)
    if field.type == "array":
        items = _field_schema(field.item) if field.item is not None else _object_schema(field.items)
        schema: dict[str, Any] = {"type": "array", "items": items}
        if field.min_items is not None:
            schema["minItems"] = field.min_items
        if field.max_items is not None:
            schema["maxItems"] = field.max_items
        return schema
    return {"type": field.type}
