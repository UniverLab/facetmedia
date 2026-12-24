"""Reflow skill text: one line per paragraph and one line per list item.

A skill's source may wrap its prose at any width.  ``facet skill`` prints
each paragraph and each list item on one line so a narrow window or a phone
wraps it once, cleanly.  Front matter, headings, tables, block quotes, thematic
breaks and fenced code are copied exactly as written.  Only the spacing
between blocks changes: at most one blank line in a row, none at the start.
"""

from __future__ import annotations

import re
from typing import Final

__all__ = ["reflow"]

_FENCE_RE: Final[re.Pattern[str]] = re.compile(r"^\s*(```|~~~)")
_LIST_RE: Final[re.Pattern[str]] = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s")
_RULE_RE: Final[re.Pattern[str]] = re.compile(r"^\s*(?:-{3,}|\*{3,}|_{3,})\s*$")
_VERBATIM_START: Final[tuple[str, ...]] = ("#", "|", ">")


class _Reflower:
    """Feeds source lines one by one and collects the reflowed lines."""

    def __init__(self) -> None:
        self.out: list[str] = []
        self.pending: str | None = None
        self.fence: str | None = None

    def close(self) -> None:
        """Ends the open paragraph or list item, if any."""
        if self.pending is not None:
            self.out.append(self.pending.rstrip())
            self.pending = None

    def blank(self) -> None:
        """A blank line: ends the open block, never repeats, never leads."""
        self.close()
        if self.out and self.out[-1] != "":
            self.out.append("")

    def verbatim(self, line: str) -> None:
        """A line copied exactly as written."""
        self.close()
        self.out.append(line)

    def text(self, line: str) -> None:
        """A text line: starts a paragraph, or joins the open block."""
        if self.pending is None:
            self.pending = line.rstrip()
        else:
            self.pending = f"{self.pending} {line.strip()}"

    def list_item(self, line: str) -> None:
        """A list item always starts a new block."""
        self.close()
        self.pending = line.rstrip()

    def feed(self, line: str) -> None:
        """Consumes one source line outside front matter."""
        if self.fence is not None:
            self.out.append(line)
            if line.strip().startswith(self.fence):
                self.fence = None
            return
        opener = _FENCE_RE.match(line)
        if opener is not None:
            self.close()
            self.out.append(line)
            self.fence = opener.group(1)
        elif not line.strip():
            self.blank()
        elif line.lstrip().startswith(_VERBATIM_START) or _RULE_RE.match(line):
            self.verbatim(line)
        elif _LIST_RE.match(line):
            self.list_item(line)
        else:
            self.text(line)

    def result(self) -> str:
        """The reflowed text with one trailing newline, or ``""`` when empty."""
        self.close()
        while self.out and self.out[-1] == "":
            self.out.pop()
        return "\n".join(self.out) + "\n" if self.out else ""


def _front_matter_end(lines: list[str]) -> int:
    """The index just past the closing ``---`` of front matter, or 0 if none."""
    if not lines or lines[0].strip() != "---":
        return 0
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            return index + 1
    return len(lines)


def reflow(text: str) -> str:
    """``text`` with each paragraph and list item on one line.

    Idempotent, and it keeps every word, link and inline code span in order;
    only line breaks and blank-line runs change.
    """
    lines = text.split("\n")
    end = _front_matter_end(lines)
    reflower = _Reflower()
    reflower.out.extend(lines[:end])
    for line in lines[end:]:
        reflower.feed(line)
    return reflower.result()
