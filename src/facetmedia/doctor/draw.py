"""The transient progress line ``facet doctor`` draws on a terminal while it checks."""

from __future__ import annotations

from facetmedia import progress


def _draw_progress(
    index: int, package: str, total: int, depth: str, width: int, stream: object
) -> int:
    """Draw one transient ``checking <package> (n/total)`` line; return its width.

    The line is raw text with no theme codes so ``len`` measures what the
    terminal shows; it is padded to ``width`` so a shorter line leaves no
    residue of the previous one.  One frame of :data:`progress.SPINNER`
    advances per package, never on a timer.
    """
    frame = progress.SPINNER[index % len(progress.SPINNER)]
    text = f"{frame} checking {package} ({index + 1}/{total})"
    if depth == "full":
        text += ", full"
    line = f"\r{text}"
    write = getattr(stream, "write", None)
    flush = getattr(stream, "flush", None)
    if callable(write):
        write(line + " " * max(0, width - len(text)))
    if callable(flush):
        flush()
    return max(width, len(text))


def _erase_progress(width: int, stream: object) -> None:
    """Erase the transient progress line, if one was drawn."""
    if not width:
        return
    write = getattr(stream, "write", None)
    flush = getattr(stream, "flush", None)
    if callable(write):
        write("\r" + " " * width + "\r")
    if callable(flush):
        flush()
