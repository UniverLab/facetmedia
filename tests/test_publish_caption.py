"""The caption hash in the post protocol: parsed, refused, stored and passed back.

facet never computes or compares the hash; these tests only show that a valid
hash travels from the runner's ``post`` object into the receipt, the read-back
request and the settled receipt, and that anything else is refused or dropped.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import pytest

from facetmedia.contract import FacetError
from facetmedia.post import (
    build_receipt,
    parse_post,
    post_section,
    processing_receipt,
    receipt_caption_hash,
    salvage,
    settle_receipt,
    verdict,
)

CAPTION_HASH = hashlib.sha256(b"We shipped it.").hexdigest()
OTHER_HASH = hashlib.sha256(b"another caption").hexdigest()
CARRIED: list[dict[str, object]] = [{"path": "card.png", "id": None, "generated": False}]


def _run_post(**extra: object) -> dict[str, object]:
    """A runner's run-result ``post`` object plus the given extra fields."""
    post: dict[str, object] = {
        "network": "bluesky",
        "account": "lab.test",
        "state": "published",
        "posts": [{"id": "at://sent", "url": "https://bsky.app/profile/lab.test/post/sent"}],
    }
    post.update(extra)
    return {"post": post}


def _facts(**extra: object) -> dict[str, object]:
    facts: dict[str, object] = {
        "network": "bluesky",
        "account": "lab.test",
        "state": "published",
        "posts": [{"id": "at://sent", "url": "https://bsky.app/profile/lab.test/post/sent"}],
        "cost": None,
    }
    facts.update(extra)
    return facts


def test_parse_post_keeps_a_valid_caption_hash(tmp_path: Path) -> None:
    parsed = parse_post(_run_post(caption_sha256=CAPTION_HASH), tmp_path)
    assert parsed["caption_sha256"] == CAPTION_HASH


def test_parse_post_omits_an_absent_caption_hash(tmp_path: Path) -> None:
    assert "caption_sha256" not in parse_post(_run_post(), tmp_path)


@pytest.mark.parametrize(
    "bad",
    [
        CAPTION_HASH[:63],
        CAPTION_HASH + "0",
        CAPTION_HASH.upper(),
        CAPTION_HASH[:-1] + "g",
        CAPTION_HASH + "\n",
        42,
        None,
        "",
        ["x"],
    ],
)
def test_parse_post_refuses_a_malformed_caption_hash(tmp_path: Path, bad: object) -> None:
    with pytest.raises(FacetError, match="caption_sha256") as exc_info:
        parse_post(_run_post(caption_sha256=bad), tmp_path)
    assert exc_info.value.code == "runner_failed"


def test_receipt_caption_hash_accepts_only_a_valid_string() -> None:
    assert receipt_caption_hash({"caption_sha256": CAPTION_HASH}) == CAPTION_HASH
    assert receipt_caption_hash({}) is None
    assert receipt_caption_hash({"caption_sha256": CAPTION_HASH.upper()}) is None
    assert receipt_caption_hash({"caption_sha256": 7}) is None


def test_build_receipt_stores_the_hash_next_to_target_only_when_given() -> None:
    with_hash = build_receipt(_facts(caption_sha256=CAPTION_HASH), CARRIED, sent_at="s")
    assert with_hash["caption_sha256"] == CAPTION_HASH
    without = build_receipt(_facts(), CARRIED, sent_at="s")
    assert "caption_sha256" not in without


def test_processing_receipt_and_settle_keep_the_hash() -> None:
    pending = processing_receipt(_facts(caption_sha256=CAPTION_HASH), CARRIED, sent_at="s")
    assert pending["state"] == "processing"
    assert pending["caption_sha256"] == CAPTION_HASH
    settled = settle_receipt(pending, state="draft", verified_at="v")
    assert settled["caption_sha256"] == CAPTION_HASH


def test_salvage_keeps_a_valid_hash_and_drops_junk() -> None:
    kept = salvage(
        {"post": {"caption_sha256": CAPTION_HASH}},
        CARRIED,
        network="bluesky",
        account="lab.test",
        sent_at="s",
    )
    assert kept["caption_sha256"] == CAPTION_HASH
    dropped = salvage(
        {"post": {"caption_sha256": "not-a-hash"}},
        CARRIED,
        network="bluesky",
        account="lab.test",
        sent_at="s",
    )
    assert "caption_sha256" not in dropped


def test_post_section_copies_the_hash_only_when_the_receipt_has_it() -> None:
    with_hash = post_section(_facts(caption_sha256=CAPTION_HASH))
    assert with_hash["caption_sha256"] == CAPTION_HASH
    assert "caption_sha256" not in post_section(_facts())


def test_verdict_metrics_never_carry_the_caption_hash() -> None:
    receipt: dict[str, Any] = build_receipt(
        _facts(caption_sha256=CAPTION_HASH), CARRIED, sent_at="s"
    )
    receipt["path"] = "talk.post.json"
    measured: dict[str, Any] = {"state": "published", "media": ["card.png"]}
    result = verdict(receipt, measured, {})
    assert result.passed is True
    assert set(result.metrics) == {"state", "media"}
    assert CAPTION_HASH not in str(result.metrics)


def test_a_different_hash_in_the_read_back_does_not_change_the_verdict() -> None:
    receipt = build_receipt(_facts(caption_sha256=CAPTION_HASH), CARRIED, sent_at="s")
    measured: dict[str, Any] = {"state": "published", "media": ["card.png"], "caption": OTHER_HASH}
    assert verdict(receipt, measured, {}).passed is True
