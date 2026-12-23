"""``facet review`` verbs: list, record and resolve correction marks.

A light verb: no lock, ``--json`` prints the envelope, otherwise one line
per mark for a person.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Final

from facetmedia import contract, review
from facetmedia.contract import FacetError

__all__ = ["add_review_status_flags", "handle_review", "review_argv"]


#: The ``review`` sub-verbs; anything else after ``review`` names the asset.
_REVIEW_SUBVERBS: Final = frozenset({"list", "add", "resolve", "status"})

#: Boolean top-level flags that may precede the verb; skipping them keeps the
#: bare-asset spelling working for ``facet --json review <asset>`` as well.
#: These take no value (see the ``facet [-h] [--version] [--json] VERB`` usage),
#: so skipping them can never swallow the asset.
_LEADING_FLAGS: Final = frozenset({"--json"})


def _spell_review_list(words: list[str]) -> list[str]:
    """Spell ``review <asset>`` as ``review list <asset>``.

    ``review`` lists by default, so a bare asset means the list sub-verb.
    Flags pass through untouched; only the first non-flag token decides.
    """
    skipped = 0
    while skipped < len(words) and words[skipped] in _LEADING_FLAGS:
        skipped += 1
    if words[skipped : skipped + 1] != ["review"]:
        return words
    rest = words[skipped + 1 :]
    if "-h" in rest or "--help" in rest:
        return words
    first: str | None = None
    for token in rest:
        if token.startswith("-") and token not in ("-", "--"):
            continue
        first = token
        break
    if first is not None and first in _REVIEW_SUBVERBS:
        return words
    return [*words[:skipped], "review", "list", *rest]


def review_argv(args: Any) -> Any:
    """Apply :func:`_spell_review_list`, keeping the caller's argv shape."""
    if args is None:
        return _spell_review_list(list(sys.argv[1:]))
    if isinstance(args, str):
        spelled = _spell_review_list([args])
        return spelled if spelled != [args] else args
    try:
        words = list(args)
    except TypeError:
        return args
    spelled = _spell_review_list(words)
    if spelled == words:
        return args
    return type(args)(spelled) if isinstance(args, tuple) else spelled


def add_review_status_flags(
    nested: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    """Register the ``status`` sub-verb: what the review found on one mark."""
    status = nested.add_parser(
        "status",
        help="record what the review found on one mark",
        description=(
            "record what the review found on one mark\n"
            "\n"
            "examples:\n"
            "  facet review status out/voice.wav m1 approved\n"
            "  facet review status out/voice.wav m1 observed --note hiss --json"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    # SUPPRESS keeps a --json given before the sub-verb from being overwritten.
    status.add_argument(
        "--json",
        action="store_true",
        default=argparse.SUPPRESS,
        help="print the result as JSON",
    )
    status.add_argument(
        "asset", metavar="<asset>", help="an asset or its record, as `facet run` wrote them"
    )
    status.add_argument(
        "mark_id", metavar="<id>", help="a mark id such as m1 from `facet review list`"
    )
    status.add_argument(
        "state",
        metavar="<status>",
        help="what the review found: approved, observed or pending",
    )
    status.add_argument(
        "--note",
        default=None,
        metavar="TEXT",
        help="a note saying what is wrong; required when the mark is observed",
    )
    status.add_argument(
        "--author", default=None, metavar="NAME", help="who reviewed it, 1 to 200 characters"
    )


def handle_review(args: argparse.Namespace) -> int:
    """A light verb: read, record and resolve correction marks; no lock."""
    command = getattr(args, "review_command", "list") or "list"
    if command == "add":
        return _handle_review_add(args)
    if command == "resolve":
        return _handle_review_resolve(args)
    if command == "status":
        return _handle_review_status(args)
    return _handle_review_list(args)


def _handle_review_list(args: argparse.Namespace) -> int:
    """List the marks beside an asset, open or still-pending ones with a flag."""
    data = review.list_marks(args.asset, open_only=bool(getattr(args, "open", False)))
    if getattr(args, "pending", False):
        marks = data.get("marks")
        data = {
            **data,
            "marks": [
                mark for mark in marks if isinstance(mark, dict) and mark.get("status") == "pending"
            ]
            if isinstance(marks, list)
            else [],
        }
    contract.emit(contract.ok(data), args.json)
    if not args.json:
        marks = data["marks"]
        if not isinstance(marks, list) or not marks:
            print("no marks")
            return 0
        for mark in marks:
            if isinstance(mark, dict):
                print(_review_line(mark))
    return 0


def _handle_review_add(args: argparse.Namespace) -> int:
    """Record one correction the person gave as a pending mark."""
    mark = review.add_mark(args.asset, args.text, _review_locator(args), author=args.author)
    contract.emit(contract.ok(mark), args.json)
    if not args.json:
        print(_review_line(mark))
    return 0


def _handle_review_resolve(args: argparse.Namespace) -> int:
    """Close one open mark once a corrected version of the asset exists."""
    mark = review.resolve_mark(args.asset, args.mark_id, args.corrected, args.note)
    contract.emit(contract.ok(mark), args.json)
    if not args.json:
        print(_review_line(mark))
    return 0


def _handle_review_status(args: argparse.Namespace) -> int:
    """Record what the review found on one mark."""
    mark = review.set_mark_status(
        args.asset, args.mark_id, args.state, args.note, author=args.author
    )
    contract.emit(contract.ok(mark), args.json)
    if not args.json:
        print(_review_line(mark))
    return 0


def _review_line(mark: dict[str, object]) -> str:
    """One mark as a person reads it: id, status, locator, text and closure."""
    line = f"{mark.get('id')} {mark.get('status')}"
    if mark.get("stale") is True:
        line += " stale"
    line += f" {json.dumps(mark.get('at'), sort_keys=True)}: {mark.get('text')}"
    if mark.get("status") == "observed" and isinstance(mark.get("note"), str):
        line += f" ({mark.get('note')})"
    resolved = mark.get("resolved")
    if isinstance(resolved, dict):
        line += f" -> {resolved.get('asset_id')}"
        if isinstance(resolved.get("note"), str):
            line += f" ({resolved.get('note')})"
    return line


def _review_locator(args: argparse.Namespace) -> dict[str, int | float]:
    """Exactly one locator form: ``--at [--to]``, ``--point`` or ``--box``."""
    forms = 0
    locator: dict[str, int | float] = {}
    if args.at is not None or args.to is not None:
        forms += 1
        if args.at is None:
            raise FacetError("invalid_input", "--to needs --at")
        locator = {"t_s": args.at}
        if args.to is not None:
            locator["end_s"] = args.to
    if args.point is not None:
        forms += 1
        locator = dict(zip(("x", "y"), _review_numbers(args.point, 2, "--point X,Y"), strict=True))
    if args.box is not None:
        forms += 1
        locator = dict(
            zip(("x", "y", "w", "h"), _review_numbers(args.box, 4, "--box X,Y,W,H"), strict=True)
        )
    if forms != 1:
        raise FacetError("invalid_input", "give exactly one locator: --at [--to], --point or --box")
    return locator


def _review_numbers(raw: str, count: int, shape: str) -> list[int | float]:
    """Parse ``X,Y`` or ``X,Y,W,H``; anything else names the shape it wanted."""
    parts = [part.strip() for part in str(raw).split(",")]
    if len(parts) != count or not all(parts):
        raise FacetError("invalid_input", f"expected {shape}, not {raw!r}", details={"value": raw})
    numbers: list[int | float] = []
    for part in parts:
        try:
            numbers.append(int(part))
            continue
        except ValueError:
            pass
        try:
            numbers.append(float(part))
        except ValueError:
            raise FacetError(
                "invalid_input", f"expected {shape}, not {raw!r}", details={"value": raw}
            ) from None
    return numbers
