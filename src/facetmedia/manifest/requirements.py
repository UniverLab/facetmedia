"""Read ``[requirements]``, the GPU, memory, disk and platform needs of a package.

``facetmedia.manifest`` keeps the loader; this table lives here so that module
stays inside the lab's per-file size cap, the same split
``facetmedia.manifest.ffmpeg`` makes for ``[ffmpeg]``.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Final

from facetmedia.manifest import gpu_vendors
from facetmedia.registry_types import Requirements

if TYPE_CHECKING:
    from facetmedia.manifest import RegistryLoader

REQUIREMENT_KEYS: Final[frozenset[str]] = frozenset(
    {
        "gpu",
        "gpu_vendors",
        "experimental_vendors",
        "ram_gb",
        "vram_gb",
        "disk_gb",
        "exclusive",
        "platforms",
        "host_libs",
        "host_hint",
    }
)


def read_requirements(loader: RegistryLoader, data: Mapping[str, Any], file: str) -> Requirements:
    """The ``[requirements]`` table: GPU, memory, disk, platforms and host libraries."""
    table = loader.table(data, "requirements", file, "", required=True)
    if table is None:
        return Requirements()
    loader.unknown(table, REQUIREMENT_KEYS, file, "requirements.")
    gpu = loader.boolean(table, "gpu", file, "requirements.", default=False)
    vram_gb = loader.number(table, "vram_gb", file, "requirements.") or 0.0
    if vram_gb > 0 and not gpu:
        loader.add(file, "requirements.vram_gb", "value")
    vendors = gpu_vendors.parse(table, file, gpu, loader.add)
    return Requirements(
        gpu=gpu,
        gpu_vendors=vendors,
        experimental_vendors=gpu_vendors.parse_experimental(table, file, gpu, vendors, loader.add),
        ram_gb=loader.number(table, "ram_gb", file, "requirements.") or 0.0,
        vram_gb=vram_gb,
        disk_gb=loader.number(table, "disk_gb", file, "requirements.") or 0.0,
        exclusive=loader.boolean(table, "exclusive", file, "requirements.", default=True),
        platforms=loader.string_list(table, "platforms", file, "requirements.") or ("linux",),
        host_libs=loader.string_list(table, "host_libs", file, "requirements."),
        host_hint=loader.string(table, "host_hint", file, "requirements.", required=False) or "",
    )
