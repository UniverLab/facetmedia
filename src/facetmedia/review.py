"""Correction marks beside an asset: ``<asset>.review.json``.

A person reviews what facet made on their own terms: they listen, watch or
look, and say "at 12.4 s, this sounds wrong". facet keeps those corrections
as marks in a file beside the asset and gives the agent verbs to read them,
record one the person gave in chat, and resolve it once a corrected version
exists. A mark never loses track of the version it was made on nor of the
version that fixed it.

The file is not part of the asset: it changes neither the asset's id nor its
record, and ``check``, ``prune``, ``clean`` and ``doctor`` ignore it.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import math
import os
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, NoReturn

from facetmedia import record as record_module
from facetmedia.contract import FacetError
from facetmedia.home import atomic_write_json

__all__ = [
    "REVIEW_MARK_STATUSES",
    "REVIEW_SUFFIX",
    "REVIEW_VERSION",
    "SUPPORTED_KINDS",
    "add_mark",
    "list_marks",
    "pending_marks",
    "read_doc",
    "resolve_mark",
    "review_path",
    "set_mark_status",
    "validate_locator",
]

#: ``echo.wav`` -> ``echo.wav.review.json``, beside the asset.
REVIEW_SUFFIX: Final[str] = ".review.json"

#: Version of the review document format.
REVIEW_VERSION: Final[int] = 1

#: The review states a mark can be reviewed into; ``pending`` waits for a person.
REVIEW_MARK_STATUSES: Final[frozenset[str]] = frozenset({"approved", "observed", "pending"})

#: The longest author name a mark keeps.
_MAX_AUTHOR: Final[int] = 200

#: The asset kinds a locator can point into, in the order the error names.
SUPPORTED_KINDS: Final[tuple[str, ...]] = ("audio", "video", "image")

#: Timestamps end in ``Z``; seconds keep string order chronological.
CREATED_FORMAT: Final[str] = "%Y-%m-%dT%H:%M:%SZ"

#: The longest correction text a mark keeps.
MAX_TEXT: Final[int] = 2000

_WIDTH_KEYS: Final[tuple[str, ...]] = ("width", "width_px", "w")
_HEIGHT_KEYS: Final[tuple[str, ...]] = ("height", "height_px", "h")


def review_path(asset: Path | str) -> Path:
    """The review file beside ``asset``, given the asset or its record."""
    raw = str(asset)
    if raw.endswith(REVIEW_SUFFIX):
        return Path(raw)
    if raw.endswith(record_module.RECORD_SUFFIX):
        raw = raw[: -len(record_module.RECORD_SUFFIX)]
    return Path(raw + REVIEW_SUFFIX)


def read_doc(asset: Path | str) -> dict[str, Any]:
    """The stored review document, or an empty one when nothing was recorded."""
    path = review_path(asset)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {"marks": [], "review": REVIEW_VERSION}
    except OSError as exc:
        raise FacetError("invalid_input", f"{path}: cannot read review file") from exc
    if not text.strip():
        return {"marks": [], "review": REVIEW_VERSION}
    return _checked_doc(path, text)


def validate_locator(kind: object, properties: object, locator: object) -> dict[str, int | float]:
    """The stored locator, or ``invalid_input`` when it points nowhere valid."""
    if kind in ("audio", "video"):
        props = properties if isinstance(properties, Mapping) else {}
        return _validate_moment(kind, props, locator)
    if kind == "image":
        props = properties if isinstance(properties, Mapping) else {}
        return _validate_region(props, locator)
    raise FacetError(
        "invalid_input",
        f"cannot mark kind {kind!r}: review supports {', '.join(SUPPORTED_KINDS)}",
        details={"kind": kind, "supported": list(SUPPORTED_KINDS)},
    )


def list_marks(asset: Path | str, open_only: bool = False) -> dict[str, object]:
    """The list payload: the asset, its current id, and each mark in id order."""
    stored = record_module.read_record(asset)
    current = stored.get("id")
    marks = sorted(read_doc(asset)["marks"], key=_mark_order)
    if open_only:
        marks = [mark for mark in marks if mark.get("status") != "resolved"]
    return {
        "asset": str(_bare(asset)),
        "asset_id": current,
        "marks": [_with_stale(mark, current) for mark in marks],
    }


def add_mark(
    asset: Path | str,
    text: str,
    locator: Mapping[str, object],
    author: str = "person",
) -> dict[str, Any]:
    """Record one correction the person gave as a pending mark; return the mark."""
    _checked_text(text)
    _checked_author(author)
    stored = record_module.read_record(asset)
    stored_locator = validate_locator(stored.get("kind"), stored.get("properties"), locator)
    saved: list[dict[str, Any]] = []

    def _add(doc: dict[str, Any]) -> dict[str, Any]:
        marks = list(doc["marks"])
        mark = {
            "asset_id": stored.get("id"),
            "at": stored_locator,
            "author": author,
            "created": _now_z(),
            "id": f"m{_next_number(marks)}",
            "status": "pending",
            "text": text,
        }
        marks.append(mark)
        saved.append(mark)
        return {"marks": marks, "review": REVIEW_VERSION}

    _locked_update(review_path(asset), _add)
    return saved[0]


def resolve_mark(
    asset: Path | str,
    mark_id: str,
    corrected: Path | str,
    note: str | None = None,
) -> dict[str, Any]:
    """Close one unresolved mark, recording the corrected asset's id; return the mark."""
    if note is not None:
        _checked_text(note)
    record_module.read_record(asset)
    fixed = record_module.read_record(corrected)
    saved: list[dict[str, Any]] = []

    def _resolve(doc: dict[str, Any]) -> dict[str, Any]:
        marks = [dict(mark) for mark in doc["marks"]]
        mark = _find_mark(marks, mark_id)
        if mark.get("status") == "resolved":
            raise FacetError(
                "invalid_input",
                f"mark {mark_id} is already resolved",
                details={"mark": mark_id},
            )
        if fixed.get("id") == mark.get("asset_id"):
            raise FacetError(
                "invalid_input",
                f"mark {mark_id} is already on this asset: resolve with a corrected one",
                details={"mark": mark_id},
            )
        resolved: dict[str, object] = {"asset_id": fixed.get("id"), "at": _now_z()}
        if note is not None:
            resolved["note"] = note
        mark["resolved"] = resolved
        mark["status"] = "resolved"
        saved.append(mark)
        return {"marks": marks, "review": REVIEW_VERSION}

    _locked_update(review_path(asset), _resolve)
    return saved[0]


def set_mark_status(
    asset: Path | str,
    mark_id: str,
    status: str,
    note: str | None = None,
    author: str | None = None,
) -> dict[str, Any]:
    """Record what the review found on one mark; return the mark.

    ``observed`` needs a note saying what is wrong; the other states keep
    no note. An unknown mark id fails with ``invalid_input``.
    """
    checked = _checked_mark_status(status)
    if author is not None:
        _checked_author(author)
    if checked == "observed":
        if not isinstance(note, str) or not note:
            raise FacetError(
                "invalid_input",
                f"mark {mark_id}: observed needs a note saying what is wrong",
                details={"mark": mark_id},
            )
        _checked_text(note)
    record_module.read_record(asset)
    saved: list[dict[str, Any]] = []

    def _set(doc: dict[str, Any]) -> dict[str, Any]:
        marks = [dict(mark) for mark in doc["marks"]]
        mark = _find_mark(marks, mark_id)
        if mark.get("status") == "resolved":
            raise FacetError(
                "invalid_input",
                f"mark {mark_id} is already resolved",
                details={"mark": mark_id},
            )
        mark["status"] = checked
        mark["updated"] = _now_z()
        if checked == "observed":
            mark["note"] = note
        else:
            mark.pop("note", None)
        if author is not None:
            mark["author"] = author
        saved.append(mark)
        return {"marks": marks, "review": REVIEW_VERSION}

    _locked_update(review_path(asset), _set)
    return saved[0]


def pending_marks(asset: Path | str) -> list[dict[str, Any]]:
    """The marks still waiting for review, in id order."""
    marks = list_marks(asset)["marks"]
    if not isinstance(marks, list):
        return []
    return [mark for mark in marks if isinstance(mark, dict) and mark.get("status") == "pending"]


def _bare(asset: Path | str) -> Path:
    """The asset path itself, whether ``asset`` names it or its record."""
    raw = str(asset)
    if raw.endswith(record_module.RECORD_SUFFIX):
        return Path(raw[: -len(record_module.RECORD_SUFFIX)])
    return Path(asset)


def _now_z() -> str:
    return datetime.now(UTC).strftime(CREATED_FORMAT)


def _checked_doc(path: Path, text: str) -> dict[str, Any]:
    try:
        loaded: object = json.loads(text)
    except ValueError as exc:
        raise FacetError("invalid_input", f"{path}: corrupt review file") from exc
    if (
        not isinstance(loaded, dict)
        or loaded.get("review") != REVIEW_VERSION
        or not isinstance(loaded.get("marks"), list)
        or not all(isinstance(mark, Mapping) for mark in loaded["marks"])
    ):
        raise FacetError("invalid_input", f"{path}: not a review file")
    return {"marks": [dict(mark) for mark in loaded["marks"]], "review": REVIEW_VERSION}


def _locked_update(path: Path, mutate: Callable[[dict[str, Any]], dict[str, Any]]) -> None:
    """Read, mutate and replace the document while holding an exclusive lock.

    The lock serialises writers so two of them never lose each other's marks;
    the replace itself is atomic, so a crash leaves the previous version.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        doc = read_doc(path)
        atomic_write_json(path, mutate(doc), path.parent)
    finally:
        with contextlib.suppress(OSError):
            fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def _number(value: object) -> int | float | None:
    """A JSON number that is finite, or ``None``; booleans are never numbers."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    if not math.isfinite(float(value)):
        return None
    return value


def _validate_moment(
    kind: object, properties: Mapping[str, object], locator: object
) -> dict[str, int | float]:
    if not isinstance(locator, Mapping):
        raise FacetError(
            "invalid_input",
            f'locator for {kind} is {{"t_s": <seconds>}} '
            'or {"t_s": <seconds>, "end_s": <seconds>}',
        )
    keys = set(locator)
    if keys not in ({"t_s"}, {"t_s", "end_s"}):
        raise FacetError(
            "invalid_input",
            f'locator for {kind} is {{"t_s": <seconds>}} '
            'or {"t_s": <seconds>, "end_s": <seconds>}',
            details={"locator": dict(locator)},
        )
    start = _number(locator["t_s"])
    if start is None or start < 0:
        raise FacetError(
            "invalid_input",
            f"t_s must be seconds from the start, 0 or more, not {locator['t_s']!r}",
        )
    if "end_s" not in locator:
        if not _bounded(properties, start):
            _outside(kind, properties)
        return {"t_s": start}
    end = _number(locator["end_s"])
    if end is None or end <= start:
        raise FacetError(
            "invalid_input",
            f"end_s must be later than t_s, not {locator.get('end_s')!r}",
        )
    if not _bounded(properties, end):
        _outside(kind, properties)
    return {"end_s": end, "t_s": start}


def _bounded(properties: Mapping[str, object], moment: int | float) -> bool:
    """Whether ``moment`` is inside the recorded duration, which may be absent."""
    duration = _number(properties.get("duration_s"))
    return duration is None or moment <= duration


def _outside(kind: object, properties: Mapping[str, object]) -> NoReturn:
    raise FacetError(
        "invalid_input",
        f"locator is outside the recorded {kind} duration of {properties.get('duration_s')}s",
        details={"duration_s": properties.get("duration_s")},
    )


def _validate_region(properties: Mapping[str, object], locator: object) -> dict[str, int | float]:
    if not isinstance(locator, Mapping):
        raise FacetError(
            "invalid_input",
            'locator for image is {"x": <px>, "y": <px>} '
            'or {"x": <px>, "y": <px>, "w": <px>, "h": <px>}',
        )
    keys = set(locator)
    if keys not in ({"x", "y"}, {"x", "y", "w", "h"}):
        raise FacetError(
            "invalid_input",
            'locator for image is {"x": <px>, "y": <px>} '
            'or {"x": <px>, "y": <px>, "w": <px>, "h": <px>}',
            details={"locator": dict(locator)},
        )
    point = _checked_point(locator)
    if "w" not in locator:
        _bounded_size(properties, point["x"], None, "width", _WIDTH_KEYS)
        _bounded_size(properties, point["y"], None, "height", _HEIGHT_KEYS)
        return point
    box = _checked_box(locator)
    _bounded_size(properties, point["x"], box["w"], "width", _WIDTH_KEYS)
    _bounded_size(properties, point["y"], box["h"], "height", _HEIGHT_KEYS)
    return {**point, **box}


def _checked_point(locator: Mapping[str, object]) -> dict[str, int | float]:
    point = {}
    for key in ("x", "y"):
        value = _number(locator[key])
        if value is None or value < 0:
            raise FacetError(
                "invalid_input",
                f"{key} must be pixels from the top left, 0 or more, not {locator[key]!r}",
            )
        point[key] = value
    return point


def _checked_box(locator: Mapping[str, object]) -> dict[str, int | float]:
    box = {}
    for key in ("w", "h"):
        value = _number(locator[key])
        if value is None or value <= 0:
            raise FacetError(
                "invalid_input",
                f"{key} must be a positive size in pixels, not {locator[key]!r}",
            )
        box[key] = value
    return box


def _bounded_size(
    properties: Mapping[str, object],
    start: int | float,
    extent: int | float | None,
    name: str,
    keys: tuple[str, ...],
) -> None:
    """Refuse a point or box outside the recorded image size, when recorded."""
    size: int | float | None = None
    for key in keys:
        found = _number(properties.get(key))
        if found is not None:
            size = found
            break
    if size is None:
        return
    far = start if extent is None else start + extent
    if far > size:
        raise FacetError(
            "invalid_input",
            f"locator is outside the recorded image {name} of {size}px",
            details={keys[0]: size},
        )


def _checked_text(text: str) -> None:
    if not isinstance(text, str) or not text or len(text) > MAX_TEXT:
        shown = len(text) if isinstance(text, str) else 0
        raise FacetError(
            "invalid_input",
            f"text must be 1 to {MAX_TEXT} characters, not {shown}",
        )


def _next_number(marks: list[dict[str, Any]]) -> int:
    """One past the highest mark number, so ids are never reused."""
    highest = 0
    for mark in marks:
        raw = mark.get("id")
        if isinstance(raw, str) and raw.startswith("m") and raw[1:].isdigit():
            highest = max(highest, int(raw[1:]))
    return highest + 1


def _find_mark(marks: list[dict[str, Any]], mark_id: str) -> dict[str, Any]:
    """The named mark in any state, or ``invalid_input`` when it is unknown."""
    for mark in marks:
        if mark.get("id") == mark_id:
            return mark
    raise FacetError("invalid_input", f"unknown mark: {mark_id}", details={"mark": mark_id})


def _checked_mark_status(status: object) -> str:
    """One of ``REVIEW_MARK_STATUSES``, or ``invalid_input``."""
    if isinstance(status, str) and status in REVIEW_MARK_STATUSES:
        return status
    raise FacetError(
        "invalid_input",
        f"status must be approved, observed or pending, not {status!r}",
        details={"status": status if isinstance(status, str) else repr(status)},
    )


def _checked_author(author: object) -> str:
    """An author name of 1 to 200 characters, or ``invalid_input``."""
    if isinstance(author, str) and 1 <= len(author) <= _MAX_AUTHOR:
        return author
    shown = len(author) if isinstance(author, str) else 0
    raise FacetError(
        "invalid_input",
        f"author must be 1 to {_MAX_AUTHOR} characters, not {shown}",
    )


def _mark_order(mark: dict[str, Any]) -> int:
    raw = mark.get("id")
    if isinstance(raw, str) and raw.startswith("m") and raw[1:].isdigit():
        return int(raw[1:])
    return 0


def _with_stale(mark: dict[str, Any], current: object) -> dict[str, Any]:
    """The mark as stored, plus ``stale: true`` when it is unresolved on an old id."""
    if mark.get("status") != "resolved" and mark.get("asset_id") != current:
        return {**mark, "stale": True}
    return dict(mark)
