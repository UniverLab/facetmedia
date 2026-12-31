"""The outward side of a ``post`` capability: preview, receipt and read-back.

A ``post`` capability sends something out instead of writing a file: the
request cannot be undone, may cost money, and may leave the post in a state
other than public.  facet keeps those obligations in one place:

- the **dry run** is the runner's ``dry-run`` verb, which sends nothing and
  answers what would be sent;
- the **receipt** is the asset of a real run: a JSON file next to the piece's
  other outputs that says what left, which account, the post ids and public
  URLs, the state the network answered, the source assets with their record
  hashes, the cost, and when it was sent and verified;
- the **receipt-exists rule** refuses a second real run over the same output
  before anything is confirmed or sent;
- the **read-back** re-reads the post from the network and judges it against
  the receipt, so facet never reports more than the network holds.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final

from facetmedia import home as home_module
from facetmedia import record, runner
from facetmedia.contract import FacetError

__all__ = [
    "AI_GENERATED_KEY",
    "AI_LABEL_WITHHELD_LINE",
    "DRY_RUN_VERB",
    "PROCESSING_TIMEOUT",
    "READ_BACK_STATES",
    "RECEIPT_KIND",
    "RECEIPT_MIME",
    "RECEIPT_SUFFIX",
    "SETTLED_STATES",
    "STATES",
    "announce",
    "announce_ai_label",
    "build_receipt",
    "exists",
    "failed_verdict",
    "judge",
    "may_exist",
    "now",
    "parse_dry_run",
    "parse_post",
    "parse_read_back",
    "piece_ai_generated",
    "post_refs",
    "post_section",
    "processing_receipt",
    "published_summary",
    "receipt_caption_hash",
    "receipt_name",
    "receipt_path",
    "receipt_target",
    "refuse_existing",
    "resolve_sources",
    "run_asset",
    "salvage",
    "seal",
    "settle_receipt",
    "sources",
    "state_mismatch",
    "utc_now",
    "verdict",
    "within_processing_window",
    "write_receipt",
]

#: ``talk.toml`` -> ``talk.post.json``, beside the piece's other outputs.
RECEIPT_SUFFIX: Final[str] = ".post.json"
#: The runner verb a dry run calls: it sends nothing and writes nothing.
DRY_RUN_VERB: Final[str] = "dry-run"
RECEIPT_KIND: Final[str] = "post"
RECEIPT_MIME: Final[str] = "application/json"
RECEIPT_VERSION: Final[int] = 1
#: Terminal states that settle a post once the network finishes handling it.
SETTLED_STATES: Final[tuple[str, ...]] = (
    "published",
    "draft",
    "private",
    "scheduled",
)
#: What the network may hold a post as; ``unknown`` is facet's, after a failure.
STATES: Final[tuple[str, ...]] = (*SETTLED_STATES, "processing", "unknown")
#: What a read-back may answer: ``unknown`` is valid when the network forbids read-back.
READ_BACK_STATES: Final[tuple[str, ...]] = STATES
STAMP_FORMAT: Final[str] = "%Y-%m-%dT%H:%M:%SZ"
PROCESSING_TIMEOUT: Final[timedelta] = timedelta(hours=24)
COST_FIELDS: Final[tuple[str, ...]] = ("amount", "currency")
#: A caption's SHA-256 as the package computes it: 64 lowercase hex characters.
CAPTION_HASH: Final[re.Pattern[str]] = re.compile(r"[0-9a-f]{64}")


def receipt_name(piece_path: Path | None, capability_id: str) -> str:
    """The receipt's file name, derived from the piece — never from the run id.

    A piece file ``talk.toml`` gives ``talk.post.json``; a piece read from
    stdin has no stem, so the capability's short name is used instead.  Both
    are stable, which is what makes the receipt-exists rule work at all.
    """
    stem = piece_path.stem if piece_path is not None else capability_id.split(".", 1)[-1]
    return f"{stem}{RECEIPT_SUFFIX}"


def receipt_path(out_dir: Path, name: str) -> Path:
    """Where a real run would write its receipt."""
    return out_dir / name


def exists(out_dir: Path, name: str) -> bool:
    """Whether this output already holds the receipt a real run would write."""
    return record.safe_is_file(receipt_path(out_dir, name))


def refuse_existing(out_dir: Path, name: str) -> None:
    """The receipt-exists rule: refuse a second real run before anything else.

    The hint says both ways to send it again on purpose, because a person who
    deleted a receipt or renamed the output has a lunch to eat.
    """
    target = receipt_path(out_dir, name)
    if not exists(out_dir, name):
        return
    raise FacetError(
        "invalid_input",
        f"{target}: this piece was already sent",
        hint=(
            "remove that receipt to send it again, or write it to another output folder with --out"
        ),
        details={"receipt": str(target)},
    )


#: The piece file's optional top-level key declaring the AI label for every source.
AI_GENERATED_KEY: Final[str] = "ai_generated"
#: The one line facet prints when the piece withholds the AI label by declaration.
AI_LABEL_WITHHELD_LINE: Final[str] = (
    "AI label was not sent because the piece declares ai_generated = false"
)


def piece_ai_generated(piece: Mapping[str, object]) -> bool | None:
    """The piece's ``ai_generated`` declaration, or ``None`` when it says nothing."""
    if AI_GENERATED_KEY not in piece:
        return None
    value = piece[AI_GENERATED_KEY]
    if isinstance(value, bool):
        return value
    raise FacetError(
        "invalid_input",
        f"the piece's {AI_GENERATED_KEY} must be true or false",
        details={"key": AI_GENERATED_KEY},
    )


def announce_ai_label(data: Mapping[str, object]) -> None:
    """Print the withheld-label line when the run withheld the AI label by declaration."""
    if isinstance(data.get("ai_label"), Mapping):
        print(AI_LABEL_WITHHELD_LINE)


def resolve_sources(
    paths: Sequence[Path],
    entries: Mapping[str, Mapping[str, str]],
    *,
    piece_dir: Path | None = None,
    ai_generated: bool | None = None,
) -> tuple[list[dict[str, object]], dict[str, object] | None]:
    """The sources a post carries, plus the withheld-label notice when one applies.

    A source is generated when its own record lists models under
    ``provenance.models``, or when any asset it was made from is generated.
    ``ai_generated`` is the piece's declaration: ``True`` marks every source
    generated, ``False`` marks none, and ``None`` keeps the inherited value.
    """
    carried: list[dict[str, object]] = []
    indices: dict[str, dict[str, Path]] = {}
    withheld = False
    for path in paths:
        entry = entries.get(str(Path(os.path.abspath(path)))) or _input_entry(path)
        base_dir = piece_dir if piece_dir is not None else path.parent
        inherited = _generated(path, base_dir, indices)
        if ai_generated is True:
            generated = True
        elif ai_generated is False:
            generated = False
            withheld = withheld or inherited
        else:
            generated = inherited
        carried.append(
            {
                "path": entry["path"] if entry is not None else str(path),
                "id": entry.get("id") if entry is not None else None,
                "generated": generated,
            }
        )
    notice: dict[str, object] | None = None
    if withheld:
        notice = {
            "withheld": True,
            "inherited": True,
            "reason": "piece declares ai_generated = false",
        }
    return carried, notice


def sources(
    paths: Sequence[Path],
    entries: Mapping[str, Mapping[str, str]],
    *,
    piece_dir: Path | None = None,
    ai_generated: bool | None = None,
) -> list[dict[str, object]]:
    """The source assets a post carries, each with its record hash; see ``resolve_sources``."""
    carried, _ = resolve_sources(paths, entries, piece_dir=piece_dir, ai_generated=ai_generated)
    return carried


def _input_entry(path: Path) -> dict[str, str] | None:
    """The record hash of a source, or ``None`` when facet cannot read it."""
    try:
        return record.input_entry(path, Path.cwd())
    except FacetError:
        return None


def _generated(path: Path, base_dir: Path, indices: dict[str, dict[str, Path]]) -> bool:
    """Whether the asset's record, or any record it was made from, names a model."""
    try:
        limit = len(list(base_dir.glob("*.facet.json")))
    except OSError:
        limit = 0
    pending = [Path(os.path.abspath(path))]
    visited: set[str] = set()
    depth = 0
    while pending and depth <= limit:
        target = pending.pop()
        key = str(target)
        if key in visited:
            continue
        visited.add(key)
        stored = _read_stored(target)
        depth += 1
        if stored is None:
            continue
        if _has_models(stored):
            return True
        pending.extend(
            candidate
            for candidate in _input_targets(stored, base_dir, indices)
            if str(candidate) not in visited
        )
    return False


def _read_stored(path: Path) -> dict[str, object] | None:
    """The record for ``path``, or ``None`` when it is missing or unreadable."""
    try:
        return record.read_record(path)
    except FacetError:
        return None


def _has_models(stored: Mapping[str, object]) -> bool:
    """Whether the record lists models under ``provenance.models``."""
    provenance = stored.get("provenance")
    if not isinstance(provenance, Mapping):
        return False
    models = provenance.get("models")
    return isinstance(models, list) and bool(models)


def _input_targets(
    stored: Mapping[str, object], base_dir: Path, indices: dict[str, dict[str, Path]]
) -> list[Path]:
    """The assets ``stored`` was made from: paths under ``base_dir``, else record ids."""
    provenance = stored.get("provenance")
    if not isinstance(provenance, Mapping):
        return []
    inputs = provenance.get("inputs")
    if not isinstance(inputs, list):
        return []
    targets: list[Path] = []
    for item in inputs:
        target = _input_target(item, base_dir, indices)
        if target is not None:
            targets.append(target)
    return targets


def _input_target(item: object, base_dir: Path, indices: dict[str, dict[str, Path]]) -> Path | None:
    """One input entry's asset, or ``None`` when it names nothing facet can read."""
    if not isinstance(item, Mapping):
        return None
    rel = item.get("path")
    if isinstance(rel, str) and rel:
        candidate = Path(os.path.abspath(base_dir / rel))
        if record.safe_is_file(candidate):
            return candidate
    ref = item.get("id")
    if isinstance(ref, str) and ref:
        return _index_for(base_dir, indices).get(ref)
    return None


def _index_for(base_dir: Path, indices: dict[str, dict[str, Path]]) -> dict[str, Path]:
    """The record ids to assets for ``base_dir``, built once and then reused."""
    key = str(Path(os.path.abspath(base_dir)))
    index = indices.get(key)
    if index is None:
        index = _build_id_index(Path(key))
        indices[key] = index
    return index


def _build_id_index(base_dir: Path) -> dict[str, Path]:
    """Map each record id in ``base_dir`` to its asset; unreadable records are skipped."""
    index: dict[str, Path] = {}
    try:
        members = sorted(base_dir.glob("*.facet.json"))
    except OSError:
        return index
    for member in members:
        try:
            loaded: object = json.loads(member.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(loaded, dict):
            continue
        asset_id = loaded.get("id")
        if isinstance(asset_id, str) and asset_id and asset_id not in index:
            index[asset_id] = _asset_for_record(member)
    return index


def _asset_for_record(member: Path) -> Path:
    """The asset a record file describes: ``clip.mp4.facet.json`` -> ``clip.mp4``."""
    name = member.name
    if name.endswith(record.RECORD_SUFFIX):
        name = name[: -len(record.RECORD_SUFFIX)]
    return member.parent / name


def receipt_target(receipt: Mapping[str, object]) -> str | None:
    """The receipt's ``target`` when present and non-empty, else ``None``."""
    target = receipt.get("target")
    return target if isinstance(target, str) and target else None


def published_summary(data: Mapping[str, object]) -> str | None:
    """The sent post's summary line: ``published``, or with the warnings it carries.

    ``None`` when the run sent no post the network holds as published, so the
    caller prints nothing for it (a processing upload has its own line).
    """
    out_dir = data.get("out_dir")
    assets = data.get("assets")
    for entry in assets if isinstance(assets, list) else []:
        if not isinstance(entry, Mapping) or entry.get("kind") != RECEIPT_KIND:
            continue
        path = Path(str(out_dir), str(entry.get("path")))
        receipt: Any = json.loads(path.read_text(encoding="utf-8"))
        if receipt.get("state") != "published":
            return None
        count = len(receipt["warnings"]) if isinstance(receipt.get("warnings"), list) else 0
        return "published" if count == 0 else f"published with {count} warning(s)"
    return None


def receipt_caption_hash(facts: Mapping[str, object]) -> str | None:
    """The caption hash when ``facts`` carries a valid one, else ``None``."""
    value = facts.get("caption_sha256")
    if isinstance(value, str) and CAPTION_HASH.fullmatch(value):
        return value
    return None


def build_receipt(
    facts: Mapping[str, object],
    carried: Sequence[Mapping[str, object]],
    *,
    sent_at: str,
    verified_at: str | None = None,
    ai_label: Mapping[str, object] | None = None,
) -> dict[str, object]:
    """The receipt's JSON object: what left, where, its state and its sources."""
    receipt: dict[str, object] = {
        "receipt": RECEIPT_VERSION,
        "network": facts["network"],
        "account": facts["account"],
        "state": facts["state"],
        "posts": [dict(item) for item in _list(facts.get("posts"))],
        "sources": [dict(item) for item in carried],
        "cost": facts.get("cost"),
        "sent_at": sent_at,
        "verified_at": verified_at,
    }
    target = receipt_target(facts)
    if target is not None:
        receipt["target"] = target
    caption = receipt_caption_hash(facts)
    if caption is not None:
        receipt["caption_sha256"] = caption
    warnings = _strings(facts.get("warnings"))
    if warnings:
        receipt["warnings"] = warnings
    if ai_label is not None:
        receipt["ai_label"] = dict(ai_label)
    return receipt


def processing_receipt(
    facts: Mapping[str, object],
    carried: Sequence[Mapping[str, object]],
    *,
    sent_at: str,
    ai_label: Mapping[str, object] | None = None,
) -> dict[str, object]:
    """The receipt for an accepted upload the network is still processing."""
    pending_facts = dict(facts)
    pending_facts["state"] = "processing"
    return build_receipt(
        pending_facts, carried, sent_at=sent_at, verified_at=None, ai_label=ai_label
    )


def settle_receipt(
    receipt: Mapping[str, object],
    *,
    state: str,
    verified_at: str | None,
) -> dict[str, object]:
    """Copy ``receipt`` with a new ``state`` and ``verified_at``."""
    updated = dict(receipt)
    updated["state"] = state
    updated["verified_at"] = verified_at
    return updated


def seal(receipt: Mapping[str, object]) -> dict[str, object]:
    """The receipt after a read-back that failed: the post may exist, unknown."""
    return settle_receipt(receipt, state="unknown", verified_at=None)


def salvage(
    result: Mapping[str, object],
    carried: Sequence[Mapping[str, object]],
    *,
    network: str,
    account: str,
    sent_at: str,
    ai_label: Mapping[str, object] | None = None,
) -> dict[str, object]:
    """The receipt for a send whose result facet could not read: ``unknown``.

    The runner reported that it ran, so a request may have left; the receipt
    exists to stop a second accidental send.  It claims nothing the runner did
    not say: the network and account fall back to what the piece was meant
    for, and the state is facet's ``unknown``.
    """
    raw = result.get("post")
    facts = raw if isinstance(raw, Mapping) else {}
    salvaged: dict[str, object] = {
        "network": _text_or(facts.get("network"), network),
        "account": _text_or(facts.get("account"), account),
        "state": "unknown",
        "posts": _salvage_posts(facts.get("posts")),
        "cost": facts.get("cost") if isinstance(facts.get("cost"), Mapping) else None,
    }
    target = receipt_target(facts)
    if target is not None:
        salvaged["target"] = target
    caption = receipt_caption_hash(facts)
    if caption is not None:
        salvaged["caption_sha256"] = caption
    return build_receipt(salvaged, carried, sent_at=sent_at, ai_label=ai_label)


def _text_or(value: object, fallback: str) -> str:
    return value if isinstance(value, str) and value else fallback


def _salvage_posts(value: object) -> list[dict[str, str]]:
    """The post ids and URLs the result did state, if any."""
    return [
        {"id": str(item["id"]), "url": str(item["url"])}
        for item in _list(value)
        if isinstance(item.get("id"), str) and isinstance(item.get("url"), str)
    ]


def judge(receipt: Mapping[str, object], measured: Mapping[str, object]) -> bool:
    """Whether the read-back holds exactly what the receipt claims."""
    if not (
        measured.get("state") == receipt.get("state")
        and _media_count(measured) == len(_list(receipt.get("sources")))
    ):
        return False
    target = receipt_target(receipt)
    if target is not None:
        return measured.get("target") == target
    return True


def verdict(
    receipt: Mapping[str, object],
    measured: Mapping[str, object],
    thresholds: Mapping[str, float],
) -> runner.VerifyResult:
    """The read-back as a verdict; a mismatch fails and never reports more."""
    metrics: dict[str, object] = {
        "state": measured.get("state"),
        "media": _media_count(measured),
    }
    if receipt_target(receipt) is not None:
        metrics["target"] = measured.get("target")
    return runner.VerifyResult(
        file=str(receipt.get("path", "")),
        passed=judge(receipt, measured),
        metrics=metrics,
        thresholds=dict(thresholds),
        verifier="post-read-back",
    )


def post_section(facts: Mapping[str, object]) -> dict[str, object]:
    """The post facts a read-back needs, without the receipt's own bookkeeping."""
    section: dict[str, object] = {
        "network": facts.get("network"),
        "account": facts.get("account"),
        "posts": [dict(item) for item in _list(facts.get("posts"))],
        "state": facts.get("state"),
    }
    target = receipt_target(facts)
    if target is not None:
        section["target"] = target
    caption = receipt_caption_hash(facts)
    if caption is not None:
        section["caption_sha256"] = caption
    return section


def run_asset(
    name: str, receipt: Mapping[str, object], carried_paths: tuple[Path, ...]
) -> runner.RunAsset:
    """The receipt as the run's one asset: ``post``, its network, state and URL."""
    return runner.RunAsset(
        file=name,
        name=Path(name).stem,
        kind=RECEIPT_KIND,
        mime=RECEIPT_MIME,
        properties={
            "network": receipt.get("network"),
            "state": receipt.get("state"),
            "url": _first_url(receipt),
        },
        inputs=tuple(str(path) for path in carried_paths),
    )


def write_receipt(path: Path, receipt: Mapping[str, object]) -> None:
    """Write the receipt atomically; safe both in temp_dir and when settling in place."""
    payload = json.dumps(receipt, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    home_module.atomic_write_text(path, payload, path.parent)


def parse_dry_run(result: Mapping[str, object], temp_dir: Path) -> dict[str, object]:
    """The dry-run result: one entry per post, what would be sent.

    The group's own ``warnings`` ride along: the runner may have something to
    say about the whole send rather than about one post.
    """
    posts = result.get("posts")
    if not isinstance(posts, list):
        raise _protocol(temp_dir, "the dry-run result has no posts list")
    warnings = _warnings(result.get("warnings", []), temp_dir)
    return {"posts": [_dry_post(item, temp_dir) for item in posts], "warnings": warnings}


def _warnings(value: object, temp_dir: Path, what: str = "the dry-run warnings") -> list[str]:
    if not isinstance(value, list) or not all(isinstance(entry, str) for entry in value):
        raise _protocol(temp_dir, f"{what} are not a list of strings")
    return list(value)


def _dry_post(item: object, temp_dir: Path) -> dict[str, object]:
    if not isinstance(item, Mapping):
        raise _protocol(temp_dir, "a dry-run post is not a JSON object")
    media = item.get("media")
    if not isinstance(media, list) or not all(isinstance(entry, str) for entry in media):
        raise _protocol(temp_dir, "a dry-run post has media that is not a list of paths")
    return {
        "text": _text(item.get("text"), temp_dir, "a dry-run post has no text"),
        "account": _text(item.get("account"), temp_dir, "a dry-run post has no account"),
        "media": media,
        "warnings": _warnings(item.get("warnings", []), temp_dir),
        "cost": _cost(item.get("cost"), temp_dir),
    }


def parse_post(result: Mapping[str, object], temp_dir: Path) -> dict[str, object]:
    """The run result of an outward capability: what the network answered."""
    post = result.get("post")
    if not isinstance(post, Mapping):
        raise _protocol(temp_dir, "the run result has no post object")
    state = post.get("state")
    if not isinstance(state, str) or state not in STATES:
        raise _protocol(
            temp_dir,
            f"the run result's post state must be one of {', '.join(STATES)}",
        )
    posts = post.get("posts")
    if not isinstance(posts, list) or not posts:
        raise _protocol(temp_dir, "the run result's post has no posts list")
    facts: dict[str, object] = {
        "network": _text(post.get("network"), temp_dir, "the post names no network"),
        "account": _text(post.get("account"), temp_dir, "the post names no account"),
        "state": state,
        "posts": [_post_ref(item, temp_dir) for item in posts],
        "cost": _cost(post.get("cost"), temp_dir),
    }
    target = post.get("target")
    if target is not None:
        if not isinstance(target, str) or not target:
            raise _protocol(temp_dir, "the run result's post target must be a non-empty string")
        facts["target"] = target
    if "caption_sha256" in post:
        facts["caption_sha256"] = _caption_hash(post["caption_sha256"], temp_dir)
    facts["warnings"] = _warnings(
        post.get("warnings", []), temp_dir, "the run result's post warnings"
    )
    return facts


def _caption_hash(value: object, temp_dir: Path) -> str:
    """The package's caption hash, refused unless it is 64 lowercase hex characters."""
    if not isinstance(value, str) or not CAPTION_HASH.fullmatch(value):
        raise _protocol(
            temp_dir,
            "the run result's post caption_sha256 must be 64 lowercase hexadecimal characters",
        )
    return value


def _post_ref(item: object, temp_dir: Path) -> dict[str, str]:
    if not isinstance(item, Mapping):
        raise _protocol(temp_dir, "a post id is not a JSON object")
    return {
        "id": _text(item.get("id"), temp_dir, "a post has no id"),
        "url": _text(item.get("url"), temp_dir, "a post has no url"),
    }


def parse_read_back(result: Mapping[str, object], temp_dir: Path) -> dict[str, object]:
    """What the network holds now: the state and the media it lists."""
    state = result.get("state")
    if not isinstance(state, str) or state not in READ_BACK_STATES:
        raise _protocol(
            temp_dir,
            f"the read-back state must be one of {', '.join(READ_BACK_STATES)}",
        )
    media = result.get("media")
    if not isinstance(media, list):
        raise _protocol(temp_dir, "the read-back has no media list")
    measured: dict[str, object] = {"state": state, "media": media}
    target = result.get("target")
    if target is None:
        return measured
    if not isinstance(target, str) or not target:
        raise _protocol(temp_dir, "the read-back target must be a non-empty string")
    measured["target"] = target
    return measured


def announce(preview: Mapping[str, object]) -> None:
    """The dry-run preview as plain lines: what would be sent, one block a post."""
    posts = _list(preview.get("posts"))
    print(f"dry run: {len(posts)} post(s), nothing sent")
    for index, item in enumerate(posts, 1):
        media = _strings(item.get("media"))
        print(
            f"{index}  {item.get('account')}  media {len(media)}  "
            f"cost {_cost_text(item.get('cost'))}  {item.get('text')}"
        )
        for warning in _strings(item.get("warnings")):
            print(f"   ! {warning}")
    for warning in _strings(preview.get("warnings")):
        print(f"! {warning}")


def _cost_text(cost: object) -> str:
    if not isinstance(cost, Mapping):
        return "-"
    return f"{cost.get('amount')} {cost.get('currency')}"


def _first_url(receipt: Mapping[str, object]) -> str | None:
    posts = _list(receipt.get("posts"))
    if not posts:
        return None
    url = posts[0].get("url")
    return url if isinstance(url, str) else None


def _media_count(measured: Mapping[str, object]) -> int:
    media = measured.get("media")
    return len(media) if isinstance(media, list) else 0


def _cost(value: object, temp_dir: Path) -> Mapping[str, object] | None:
    """The runner's cost estimate, passed through as it reported it."""
    if value is None:
        return None
    if not isinstance(value, Mapping) or any(field not in value for field in COST_FIELDS):
        raise _protocol(temp_dir, "a cost must be an object with an amount and a currency")
    return dict(value)


def _text(value: object, temp_dir: Path, message: str) -> str:
    if not isinstance(value, str) or not value:
        raise _protocol(temp_dir, message)
    return value


def _list(value: object) -> list[Mapping[str, object]]:
    if not isinstance(value, list):
        return []
    return [item if isinstance(item, Mapping) else {} for item in value]


def _strings(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, str)]


def _protocol(temp_dir: Path, message: str) -> FacetError:
    """A runner that broke the post protocol, with the temp dir to inspect."""
    return FacetError("runner_failed", message, details={"temp": str(temp_dir)})


def failed_verdict(
    file: str,
    facts: Mapping[str, object],
    thresholds: Mapping[str, float],
) -> runner.VerifyResult:
    """A failed read-back verdict carrying only what the send claimed."""
    return runner.VerifyResult(
        file=file,
        passed=False,
        metrics={"state": facts.get("state")},
        thresholds=dict(thresholds),
        verifier="post-read-back",
    )


def post_refs(facts: Mapping[str, object]) -> list[Mapping[str, object]]:
    """The post entries from ``facts`` that carry a public URL."""
    entries = facts.get("posts")
    if not isinstance(entries, list):
        return []
    return [entry for entry in entries if isinstance(entry, Mapping) and entry.get("url")]


def may_exist(facts: Mapping[str, object], receipt: Path, failure: FacetError) -> FacetError:
    """The post may exist: keep the receipt, name it and where to check."""
    urls = [entry["url"] for entry in post_refs(facts)]
    hint = f"check the post at {urls[0]}" if urls else "check the account before sending again"
    return FacetError(
        failure.code,
        f"{failure.message}; the post may exist",
        hint=hint,
        details={
            **failure.details,
            "receipt": str(receipt),
            "network": facts.get("network"),
            "account": facts.get("account"),
            "urls": urls,
        },
    )


def state_mismatch(
    facts: Mapping[str, object], receipt: Path, verdict: runner.VerifyResult
) -> FacetError:
    """The read-back contradicts what was sent: the receipt says ``unknown``."""
    urls = [entry["url"] for entry in post_refs(facts)]
    hint = f"check the post at {urls[0]}" if urls else f"facet check {receipt}"
    message = (
        "the post went out, but the read-back does not match what was sent: "
        f"the network holds it as {verdict.metrics.get('state')} with "
        f"{verdict.metrics.get('media')} media"
    )
    details: dict[str, object] = {
        "receipt": str(receipt),
        "state": verdict.metrics.get("state"),
        "media": verdict.metrics.get("media"),
        "urls": urls,
    }
    if "target" in verdict.metrics:
        actual = verdict.metrics["target"]
        label = actual if isinstance(actual, str) and actual else "no target"
        message += f" pointing at {label}"
        details["target"] = actual
    return FacetError(
        "verification_failed",
        message,
        hint=hint,
        details=details,
    )


def utc_now() -> datetime:
    """Current UTC timestamp."""
    return datetime.now(UTC)


def within_processing_window(sent_at: object, current: datetime | None = None) -> bool:
    """Whether ``sent_at`` (ISO 8601 UTC) is at most 24 hours before ``current``."""
    if not isinstance(sent_at, str) or not sent_at:
        raise FacetError("invalid_input", "the receipt has no sent_at timestamp")
    try:
        sent = datetime.fromisoformat(sent_at)
    except ValueError as exc:
        raise FacetError(
            "invalid_input", f"the receipt sent_at is not ISO 8601 UTC: {sent_at}"
        ) from exc
    if sent.tzinfo is None:
        raise FacetError("invalid_input", f"the receipt sent_at is not UTC: {sent_at}")
    reference = utc_now() if current is None else current
    return (reference - sent.astimezone(UTC)) <= PROCESSING_TIMEOUT


def now() -> str:
    """ISO 8601 in UTC, the stamp a receipt's ``sent_at`` and ``verified_at`` use."""
    return utc_now().strftime(STAMP_FORMAT)
