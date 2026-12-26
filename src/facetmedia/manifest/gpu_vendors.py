"""Read and validate ``[requirements] gpu_vendors``.

``facetmedia.manifest`` keeps the requirements grammar; this key lives here so
the manifest module stays inside the lab's per-file size cap, the same split
``facetmedia.manifest.ffmpeg`` makes for ``[ffmpeg]``.  ``add`` is the loader's
problem collector, so every bad value is reported with its package file and key.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, Final

from facetmedia.registry_types import GPU_VENDORS

KEY: Final[str] = "gpu_vendors"
DEFAULT_VENDORS: Final[tuple[str, ...]] = ("nvidia",)


def parse(
    table: Mapping[str, Any],
    file: str,
    gpu: bool,
    add: Callable[[str, str, str], None],
) -> tuple[str, ...]:
    """The supported GPU vendors; ``("nvidia",)`` when the key is absent."""
    raw = table.get(KEY)
    if raw is None:
        return DEFAULT_VENDORS
    key = f"requirements.{KEY}"
    if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
        add(file, key, "type")
        return DEFAULT_VENDORS
    if not gpu or not raw or any(item not in GPU_VENDORS for item in raw):
        add(file, key, "value")
    return tuple(raw) or DEFAULT_VENDORS


EXPERIMENTAL_KEY: Final[str] = "experimental_vendors"


def parse_experimental(
    table: Mapping[str, Any],
    file: str,
    gpu: bool,
    vendors: tuple[str, ...],
    add: Callable[[str, str, str], None],
) -> tuple[str, ...]:
    """The vendors a package is experimental on; ``()`` when the key is absent.

    Each value must be one of ``vendors`` (the package's ``gpu_vendors``), and
    the package must ask for a GPU at all.
    """
    raw = table.get(EXPERIMENTAL_KEY)
    if raw is None:
        return ()
    key = f"requirements.{EXPERIMENTAL_KEY}"
    if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
        add(file, key, "type")
        return ()
    if not gpu or any(item not in vendors for item in raw):
        add(file, key, "value")
    return tuple(raw)
