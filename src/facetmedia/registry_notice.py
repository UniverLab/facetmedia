"""One-line registry drift notice for ``facet update`` and ``facet doctor``.

Consuming commands stay silent about drift (an overlong summary, an unknown
key): the loader collects the warnings but no longer queues them. The two
commands that own the registry surface the count instead — one line naming
``facet registry validate``, and the count under ``registry_warnings`` in
``--json``.
"""

from __future__ import annotations

from pathlib import Path

from facetmedia import contract, registry
from facetmedia.home import Home


def drift_count(path: Path) -> int:
    """How many drift warnings the registry at ``path`` holds."""
    return len(registry.validate_findings(path)[1])


def drift_line(count: int) -> str:
    """The one line naming the command that lists the drift."""
    return f"registry has {count} warning(s); list them with `facet registry validate`"


def announce(data: dict[str, object]) -> None:
    """Queue the one-line notice when the data carries a nonzero count."""
    count = data.get("registry_warnings")
    if isinstance(count, bool) or not isinstance(count, int) or count <= 0:
        return
    contract.add_warnings([drift_line(count)])


def attach_update(data: dict[str, object], home: Home) -> None:
    """Count the drift of the snapshot ``update`` just pinned, then announce it."""
    if "commit" in data:
        data["registry_warnings"] = drift_count(home.registry_dir(str(data["commit"])))
        announce(data)


def attach_doctor(data: dict[str, object], home: Home) -> None:
    """Count the drift of the snapshot the doctor read, then announce it."""
    from facetmedia import doctor  # noqa: PLC0415

    path = doctor._registry_path(home)
    data["registry_warnings"] = drift_count(path) if path is not None else 0
    announce(data)
