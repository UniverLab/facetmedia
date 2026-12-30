"""Core skill topics: the sections that left the default ``facet skill`` text.

Each topic is one ``src/facetmedia/skill/topics/<name>.md`` file, shipped in
the wheel as package data.  ``facet skill <topic>`` prints one file in full;
the default ``facet skill`` names them all in one line instead.
"""

from __future__ import annotations

from importlib import resources
from typing import Final

__all__ = ["TOPICS", "topic_names", "topic_text"]

#: The sections ``facet skill`` prints on request, in ``## Topics`` order.
TOPICS: Final[tuple[str, ...]] = (
    "discover",
    "run",
    "publish",
    "fix",
    "corrections",
    "share",
    "how-to",
    "judgment",
)


def topic_names() -> list[str]:
    """The topic names ``facet skill <topic>`` accepts."""
    return list(TOPICS)


def topic_text(name: str) -> str:
    """One topic file's raw text, or ``""`` when ``name`` is not a topic."""
    if name not in TOPICS:
        return ""
    ref = resources.files("facetmedia") / "skill" / "topics" / f"{name}.md"
    return ref.read_text(encoding="utf-8")
