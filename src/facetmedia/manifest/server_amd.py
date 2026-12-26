"""Read and validate a package's ``[engine.server.amd]`` table.

The AMD build is a second, hashed requirements file that ``facet`` installs
instead of the checkout's own requirements when the machine's GPU is AMD.
``facetmedia.manifest.server`` keeps the server grammar; this module holds
the AMD rules so both files stay inside the lab's per-file size cap.  The
loader collects every problem through ``add``, so each bad key is reported
with its package file.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final
from urllib.parse import urlsplit

from facetmedia.registry_types import AmdBuild, Requirements

if TYPE_CHECKING:
    from facetmedia.manifest import RegistryLoader

AMD_KEYS: Final[frozenset[str]] = frozenset({"lock", "index_url"})
AMD_VENDOR: Final[str] = "amd"
AMD_TABLE: Final[str] = "engine.server.amd"
AMD_REQUIRES: Final[str] = "requires gpu = true and amd in gpu_vendors"
HASH_MARK: Final[str] = "--hash=sha256:"
_PIN_RE: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9._-]+(\[[^\]]+\])?==\S+")


def read_amd(loader: RegistryLoader, server: Mapping[str, Any], file: str) -> AmdBuild | None:
    """The optional ``amd`` table of ``[engine.server]``, or ``None`` when absent."""
    before = len(loader.problems)
    table = loader.table(server, "amd", file, "engine.server.", required=False)
    if table is None:
        return None
    loader.unknown(table, AMD_KEYS, file, f"{AMD_TABLE}.")
    lock = loader.string(table, "lock", file, f"{AMD_TABLE}.", required=True) or ""
    index_url = loader.string(table, "index_url", file, f"{AMD_TABLE}.", required=True) or ""
    if index_url and not _https_url(index_url):
        loader.add(file, f"{AMD_TABLE}.index_url", "value")
    if lock and not _lock_ok(loader, file, lock):
        loader.add(file, f"{AMD_TABLE}.lock", "value")
    if len(loader.problems) != before:
        return None
    return AmdBuild(lock=lock, index_url=index_url)


def check_requirements(
    loader: RegistryLoader, data: Mapping[str, Any], file: str, requirements: Requirements
) -> None:
    """A declared ``[engine.server.amd]`` needs a GPU that the package lists as AMD."""
    engine = data.get("engine")
    server = engine.get("server") if isinstance(engine, Mapping) else None
    if not isinstance(server, Mapping) or "amd" not in server:
        return
    if requirements.gpu and AMD_VENDOR in requirements.gpu_vendors:
        return
    loader.add(file, AMD_TABLE, AMD_REQUIRES)


def _https_url(value: str) -> bool:
    """True for an https URL with a host: the only scheme facet fetches wheels over."""
    parts = urlsplit(value)
    return parts.scheme == "https" and bool(parts.netloc)


def _lock_ok(loader: RegistryLoader, file: str, lock: str) -> bool:
    """True when the lock is a relative file in the package folder, fully pinned and hashed."""
    path = Path(lock)
    if path.is_absolute() or ".." in path.parts:
        return False
    target = loader.root / Path(file).parent / path
    try:
        text = target.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    return _pinned_and_hashed(text)


def _pinned_and_hashed(text: str) -> bool:
    """Every requirement pins with ``==`` and carries a sha256 hash; an empty lock fails.

    Option lines (``--index-url``, ``--extra-index-url``...) are not requirements;
    any other ``-`` line (``-r``, ``-e``, ``-c``) pulls in unpinned input and fails.
    """
    entries = [line for line in _logical_lines(text) if not line.startswith("--")]
    return bool(entries) and all(
        _PIN_RE.match(line) is not None and HASH_MARK in line for line in entries
    )


def _logical_lines(text: str) -> list[str]:
    """The requirement lines with ``\\`` continuations joined; blank and comment lines dropped."""
    lines: list[str] = []
    pending = ""
    for raw in text.splitlines():
        stripped = raw.strip()
        if stripped.endswith("\\"):
            pending += stripped[:-1] + " "
            continue
        joined = (pending + stripped).strip()
        pending = ""
        if joined and not joined.startswith("#"):
            lines.append(joined)
    if pending.strip():
        lines.append(pending.strip())
    return lines
