"""Read and validate a capability input field's options.

``facetmedia.manifest`` keeps the package grammar; the field grammar lives
here so the manifest module stays inside the lab's per-file size cap, the
same split ``facetmedia.manifest.model`` makes for ``[[models]]``.  The
loader passed in is :class:`facetmedia.manifest.RegistryLoader`, which
collects every problem instead of stopping at the first one.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Final

from facetmedia.manifest.drift import unknown_drift
from facetmedia.registry_types import FIELD_TYPES, MISSING, Field, is_multiple

if TYPE_CHECKING:
    from facetmedia.manifest import RegistryLoader

_FIELD_KEYS: Final[frozenset[str]] = frozenset(
    {
        "type",
        "required",
        "default",
        "description",
        "min",
        "max",
        "multiple_of",
        "pattern",
        "values",
        "min_items",
        "max_items",
        "items",
        "fields",
    }
)
_SCALAR_ITEM_KEYS: Final[frozenset[str]] = frozenset(
    {"type", "description", "min", "max", "multiple_of", "pattern", "values"}
)
_SCALAR_FIELD_TYPES: Final[frozenset[str]] = frozenset(
    {"string", "integer", "number", "boolean", "enum", "path"}
)
_FIELD_OPTION_TYPES: Final[Mapping[str, frozenset[str]]] = {
    "values": frozenset({"enum"}),
    "min": frozenset({"integer", "number"}),
    "max": frozenset({"integer", "number"}),
    "multiple_of": frozenset({"integer", "number"}),
    "pattern": frozenset({"string", "enum"}),
    "min_items": frozenset({"array"}),
    "max_items": frozenset({"array"}),
    "items": frozenset({"array"}),
    "fields": frozenset({"object"}),
}


def _default_type_matches(field_type: str, default: object) -> bool:
    """True when a scalar default has the type its field declares."""

    if field_type in {"string", "path"}:
        return isinstance(default, str)
    if field_type == "integer":
        return isinstance(default, int) and not isinstance(default, bool)
    if field_type == "number":
        return isinstance(default, int | float) and not isinstance(default, bool)
    if field_type == "boolean":
        return isinstance(default, bool)
    return True


def check_field_options(
    loader: RegistryLoader,
    field_type: str | None,
    spec: Mapping[str, Any],
    file: str,
    key: str,
) -> None:
    """Reject options that do not apply to the field's type.

    ``pattern`` is a regular expression: applying it to an integer would
    crash validation, so a manifest cannot attach it to a non-text field.
    """

    if field_type is None:
        return
    for option, allowed in _FIELD_OPTION_TYPES.items():
        if spec.get(option) is not None and field_type not in allowed:
            loader.add(file, f"{key}.{option}", "value")


def read_multiple_of(
    loader: RegistryLoader,
    spec: Mapping[str, Any],
    file: str,
    prefix: str,
    field_type: str | None,
) -> int | float | None:
    """The field's ``multiple_of`` divisor, or ``None`` when not declared."""

    raw = spec.get("multiple_of")
    if raw is None or field_type not in {"integer", "number"}:
        return None
    if field_type == "integer":
        well_typed = isinstance(raw, int) and not isinstance(raw, bool)
    else:
        well_typed = isinstance(raw, int | float) and not isinstance(raw, bool)
    if not well_typed:
        loader.add(file, f"{prefix}multiple_of", "type")
    elif raw <= 0:
        loader.add(file, f"{prefix}multiple_of", "value")
    else:
        divisor: int | float = raw
        return divisor
    return None


def _read_pattern(
    loader: RegistryLoader, spec: Mapping[str, Any], file: str, key: str
) -> str | None:
    """Parse and compile-check an optional regex ``pattern``."""

    pattern = loader.string(spec, "pattern", file, f"{key}.", required=False)
    if pattern:
        try:
            re.compile(pattern)
        except re.error:
            loader.add(file, f"{key}.pattern", "value")
    return pattern or None


def read_scalar_item(
    loader: RegistryLoader,
    spec: Mapping[str, Any],
    file: str,
    key: str,
) -> Field | None:
    """Parse a scalar-item array's ``items`` table into a ``Field``."""

    before = len(loader.problems)
    item_key = f"{key}.items"
    unknown_drift(loader, spec, _SCALAR_ITEM_KEYS, file, f"{item_key}.")
    item_type = loader.string(spec, "type", file, f"{item_key}.", required=True)
    if item_type is not None and item_type not in _SCALAR_FIELD_TYPES:
        loader.add(file, f"{item_key}.type", "value")
    check_field_options(loader, item_type, spec, file, item_key)
    multiple_of = read_multiple_of(loader, spec, file, f"{item_key}.", item_type)
    description = loader.string(spec, "description", file, f"{item_key}.", required=False) or ""
    values = loader.string_list(spec, "values", file, f"{item_key}.")
    if item_type == "enum" and not values:
        loader.add(file, f"{item_key}.values", "required")
    minimum = loader.number(spec, "min", file, f"{item_key}.")
    maximum = loader.number(spec, "max", file, f"{item_key}.")
    pattern = _read_pattern(loader, spec, file, item_key)
    if len(loader.problems) != before or item_type is None:
        return None
    return Field(
        name="",
        type=item_type,
        description=description,
        min=minimum,
        max=maximum,
        multiple_of=multiple_of,
        pattern=pattern,
        values=values,
    )


def read_array_parts(
    loader: RegistryLoader,
    spec: Mapping[str, Any],
    file: str,
    key: str,
    *,
    allow_complex: bool,
) -> tuple[int | None, int | None, Field | None, tuple[Field, ...]]:
    """Parse ``min_items``, ``max_items`` and ``items`` for an ``array`` field."""

    min_items = loader.integer(spec, "min_items", file, f"{key}.", required=False)
    max_items = loader.integer(spec, "max_items", file, f"{key}.", required=False)
    if min_items is not None and min_items < 0:
        loader.add(file, f"{key}.min_items", "value")
    if max_items is not None and max_items < 0:
        loader.add(file, f"{key}.max_items", "value")
    if min_items is not None and max_items is not None and max_items < min_items:
        loader.add(file, f"{key}.max_items", "value")
    raw_items = spec.get("items")
    if isinstance(raw_items, dict) and isinstance(raw_items.get("type"), str):
        return min_items, max_items, read_scalar_item(loader, raw_items, file, key), ()
    if not allow_complex and raw_items is not None:
        loader.add(file, f"{key}.type", "value")
    if raw_items is None or (isinstance(raw_items, dict) and not raw_items):
        loader.add(file, f"{key}.items", "required")
        return min_items, max_items, None, ()
    if not isinstance(raw_items, dict):
        loader.add(file, f"{key}.items", "type")
        return min_items, max_items, None, ()
    items = loader.fields(raw_items, file, f"{key}.items.", allow_complex=False)
    return min_items, max_items, None, items


def _read_object_fields(
    loader: RegistryLoader,
    spec: Mapping[str, Any],
    file: str,
    key: str,
    *,
    allow_complex: bool,
) -> tuple[Field, ...]:
    """Parse ``fields`` for an ``object`` field, rejecting nested objects."""

    if not allow_complex:
        loader.add(file, f"{key}.type", "value")
    raw_fields = spec.get("fields")
    if raw_fields is None or (isinstance(raw_fields, dict) and not raw_fields):
        loader.add(file, f"{key}.fields", "required")
        return ()
    if not isinstance(raw_fields, dict):
        loader.add(file, f"{key}.fields", "type")
        return ()
    return loader.fields(raw_fields, file, f"{key}.fields.", allow_complex=False)


def read_field(
    loader: RegistryLoader,
    name: str,
    spec: Mapping[str, Any],
    file: str,
    prefix: str,
    *,
    allow_complex: bool,
) -> Field | None:
    """Parse and validate one field definition from a manifest."""

    before = len(loader.problems)
    key = f"{prefix}{name}"
    unknown_drift(loader, spec, _FIELD_KEYS, file, f"{key}.")
    field_type = loader.string(spec, "type", file, f"{key}.", required=True)
    if field_type is not None and field_type not in FIELD_TYPES:
        loader.add(file, f"{key}.type", "value")
    check_field_options(loader, field_type, spec, file, key)
    multiple_of = read_multiple_of(loader, spec, file, f"{key}.", field_type)
    required = loader.boolean(spec, "required", file, f"{key}.", default=False)
    description = loader.string(spec, "description", file, f"{key}.", required=False) or ""
    values = loader.string_list(spec, "values", file, f"{key}.")
    if field_type == "enum" and not values:
        loader.add(file, f"{key}.values", "required")
    minimum = loader.number(spec, "min", file, f"{key}.")
    maximum = loader.number(spec, "max", file, f"{key}.")
    pattern = _read_pattern(loader, spec, file, key)
    min_items, max_items, item, items = (
        read_array_parts(loader, spec, file, key, allow_complex=allow_complex)
        if field_type == "array"
        else (None, None, None, ())
    )
    fields = (
        _read_object_fields(loader, spec, file, key, allow_complex=allow_complex)
        if field_type == "object"
        else ()
    )
    default = spec.get("default", MISSING)
    candidate = Field(
        name=name,
        type=field_type or "",
        required=required,
        default=default,
        description=description,
        min=minimum,
        max=maximum,
        multiple_of=multiple_of,
        pattern=pattern,
        values=values,
        min_items=min_items,
        max_items=max_items,
        item=item,
        items=items,
        fields=fields,
    )
    if default is not MISSING:
        check_default(loader, candidate, file, f"{key}.default")
    if len(loader.problems) != before or field_type is None:
        return None
    return candidate


def check_default(loader: RegistryLoader, field: Field, file: str, key: str) -> None:
    """Validate a field's declared ``default`` value."""

    default = field.default
    if field.type == "array":
        if not isinstance(default, list):
            loader.add(file, key, "type")
            return
        if field.min_items is not None and len(default) < field.min_items:
            loader.add(file, key, "value")
        if field.max_items is not None and len(default) > field.max_items:
            loader.add(file, key, "value")
        if field.item is not None:
            for element in default:
                _check_scalar_item_default(loader, field.item, element, file, key)
        return
    if field.type == "object":
        if not isinstance(default, dict):
            loader.add(file, key, "type")
        return
    if not _default_type_matches(field.type, default):
        loader.add(file, key, "type")
    elif _default_has_wrong_value(field.type, default, field.values, field.multiple_of):
        loader.add(file, key, "value")


def _check_scalar_item_default(
    loader: RegistryLoader,
    item: Field,
    element: object,
    file: str,
    key: str,
) -> None:
    """Validate one element of a scalar-item array's ``default`` list."""

    if item.type == "enum":
        if not isinstance(element, str):
            loader.add(file, key, "type")
        elif element not in item.values or _pattern_fails(item.pattern, element):
            loader.add(file, key, "value")
        return
    if not _default_type_matches(item.type, element):
        loader.add(file, key, "type")
        return
    if _scalar_item_value_invalid(item, element):
        loader.add(file, key, "value")


def _scalar_item_value_invalid(item: Field, element: object) -> bool:
    if (
        item.type in {"integer", "number"}
        and isinstance(element, int | float)
        and not isinstance(element, bool)
    ):
        if item.min is not None and element < item.min:
            return True
        if item.max is not None and element > item.max:
            return True
        if item.multiple_of is not None and not is_multiple(element, item.multiple_of):
            return True
    return _pattern_fails(item.pattern, element)


def _pattern_fails(pattern: str | None, element: object) -> bool:
    if pattern is None or not isinstance(element, str):
        return False
    try:
        return re.fullmatch(pattern, element) is None
    except re.error:
        return False


def _default_has_wrong_value(
    field_type: str,
    default: object,
    values: tuple[str, ...],
    multiple_of: int | float | None,
) -> bool:
    """True when an enum default is unlisted or a numeric default is no multiple."""

    if field_type == "enum" and default not in values:
        return True
    return (
        multiple_of is not None
        and field_type in {"integer", "number"}
        and isinstance(default, int | float)
        and not isinstance(default, bool)
        and not is_multiple(default, multiple_of)
    )
