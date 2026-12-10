"""Tests for ``_field_paths`` input path discovery across nested schema types."""

from __future__ import annotations

from pathlib import Path

from facetmedia.registry_types import Field
from facetmedia.run import _field_paths


def test_field_paths_collects_scalar_arrays_and_objects() -> None:
    fields = (
        Field(name="source", type="path"),
        Field(name="refs", type="array", item=Field(name="", type="path")),
        Field(name="layers", type="array", item=Field(name="", type="string")),
        Field(
            name="meta",
            type="object",
            fields=(
                Field(name="template", type="path"),
                Field(name="attachments", type="array", item=Field(name="", type="path")),
                Field(name="label", type="string"),
            ),
        ),
        Field(
            name="items",
            type="array",
            items=(
                Field(name="asset", type="path"),
                Field(name="masks", type="array", item=Field(name="", type="path")),
            ),
        ),
    )
    values = {
        "source": "/tmp/a.dxf",
        "refs": ["/tmp/r1.png", "/tmp/r2.png"],
        "layers": ["A-MUROS"],
        "meta": {
            "template": "/tmp/tpl.toml",
            "attachments": ["/tmp/att1.txt"],
            "label": "floor",
        },
        "items": [
            {"asset": "/tmp/i1.png", "masks": ["/tmp/m1.png"]},
            {"asset": "/tmp/i2.png", "masks": []},
        ],
    }
    assert _field_paths(fields, values) == (
        Path("/tmp/a.dxf"),
        Path("/tmp/r1.png"),
        Path("/tmp/r2.png"),
        Path("/tmp/tpl.toml"),
        Path("/tmp/att1.txt"),
        Path("/tmp/i1.png"),
        Path("/tmp/m1.png"),
        Path("/tmp/i2.png"),
    )


def test_field_paths_ignores_missing_or_mismatched_values() -> None:
    fields = (
        Field(name="source", type="path"),
        Field(name="refs", type="array", item=Field(name="", type="path")),
        Field(
            name="meta",
            type="object",
            fields=(Field(name="template", type="path"),),
        ),
    )
    assert _field_paths(fields, {}) == ()
