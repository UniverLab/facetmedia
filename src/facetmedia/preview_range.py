"""One ``Range`` header, parsed once for both preview servers.

The parser is pure — a header string and a file size in, a verdict out —
so the single-asset and gallery servers share semantics and it stays
testable without a socket.
"""

from __future__ import annotations

from typing import Final

#: Bytes read per file chunk while streaming an asset to one response.
_CHUNK_BYTES: Final[int] = 65536


def _parse_range(value: str | None, size: int) -> tuple[str, int, int]:
    """Parse ``value`` against a file of ``size`` bytes.

    Returns ``("ok", first, last)``, ``("unsat", 0, 0)`` when the start
    is at or beyond ``size``, or ``("ignore", 0, 0)`` when no range is
    answerable: missing, another unit, several ranges, or malformed.
    """
    if value is None:
        return ("ignore", 0, 0)
    text = value.strip()
    if not text.startswith("bytes="):
        return ("ignore", 0, 0)
    spec = text[len("bytes=") :]
    if "," in spec:
        return ("ignore", 0, 0)
    first_text, sep, last_text = spec.partition("-")
    if not sep or "-" in last_text:
        return ("ignore", 0, 0)
    if (first_text and not first_text.isdecimal()) or (last_text and not last_text.isdecimal()):
        return ("ignore", 0, 0)
    return _range_bounds(first_text, last_text, size)


def _range_bounds(first_text: str, last_text: str, size: int) -> tuple[str, int, int]:
    """The parsed ``first-last`` specifier against a file of ``size`` bytes."""
    if first_text and last_text:
        return _closed_range(int(first_text), int(last_text), size)
    if first_text:
        return _open_range(int(first_text), size)
    if last_text:
        return _suffix_range(int(last_text), size)
    return ("ignore", 0, 0)


def _closed_range(first: int, last: int, size: int) -> tuple[str, int, int]:
    """A ``bytes=<first>-<last>`` range, with the end clamped to the file."""
    if first > last:
        return ("ignore", 0, 0)
    if first >= size:
        return ("unsat", 0, 0)
    return ("ok", first, min(last, size - 1))


def _open_range(first: int, size: int) -> tuple[str, int, int]:
    """A ``bytes=<first>-`` range, running to the end of the file."""
    if first >= size:
        return ("unsat", 0, 0)
    return ("ok", first, size - 1)


def _suffix_range(count: int, size: int) -> tuple[str, int, int]:
    """A ``bytes=-<count>`` range: the file's last ``count`` bytes."""
    if count == 0:
        return ("ignore", 0, 0)
    first = max(0, size - count)
    if first >= size:
        return ("unsat", 0, 0)
    return ("ok", first, size - 1)


def _range_headers(kind: str, size: int, first: int, last: int) -> tuple[int, str | None, str]:
    """The status, ``Content-Range`` value and length for one file response."""
    if kind == "unsat":
        return 416, f"bytes */{size}", "0"
    if kind == "ok":
        return 206, f"bytes {first}-{last}/{size}", str(last - first + 1)
    return 200, None, str(size)
