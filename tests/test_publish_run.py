"""``facet run`` on an outward capability: dry run, yes, receipt, read-back.

The bluesky fixture never touches a network; it reports what a real package
would, so every guarantee in the spec is observable here: a dry run writes
nothing, ``--yes`` is the only thing that sends, a receipt refuses a second
send, and the verdict is what the network holds, not what was intended.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from facetmedia import record
from facetmedia import run as run_module
from facetmedia.cli import main
from facetmedia.contract import FacetError
from facetmedia.post import (
    STATES,
    build_receipt,
    judge,
    parse_dry_run,
    parse_post,
    parse_read_back,
    post_section,
    salvage,
    sources,
    verdict,
)
from tests.conftest import link_python

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "outward-registry"
EXIT_OK = 0
EXIT_INVALID_INPUT = 2
EXIT_RUNNER_FAILED = 9
EXIT_VERIFICATION_FAILED = 3
EXIT_CONFIRMATION_REQUIRED = 11
SECRET = "fixture-app-password"
DIGEST = f"sha256:{hashlib.sha256(b'pixels').hexdigest()}"
CAPTION_HASH = hashlib.sha256(b"We shipped it.").hexdigest()


@pytest.fixture(scope="module")
def seed_home(
    tmp_path_factory: pytest.TempPathFactory,
    shared_python: Path,
    request: pytest.FixtureRequest,
) -> Iterator[Path]:
    """One home with bluesky installed, shared by every test in this module."""
    root = tmp_path_factory.mktemp("facet-home-outward-seed")
    link_python(root, shared_python)
    previous = {name: os.environ.get(name) for name in ("FACET_HOME", "FACET_REGISTRY")}
    os.environ["FACET_HOME"] = str(root)
    os.environ["FACET_REGISTRY"] = str(FIXTURES)
    try:
        assert main(["pull", "bluesky", "--json"]) == 0
    finally:
        for name, value in previous.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
    yield root
    if request.session.testsfailed == 0:
        shutil.rmtree(root, ignore_errors=True)


@pytest.fixture
def facet_home(seed_home: Path, monkeypatch: pytest.MonkeyPatch, _facet_home_tmp: None) -> Path:
    """The shared home, with its registry and its stored credential."""
    monkeypatch.setenv("FACET_HOME", str(seed_home))
    monkeypatch.setenv("FACET_REGISTRY", str(FIXTURES))
    store = seed_home / "secrets" / "bluesky.json"
    store.parent.mkdir(parents=True, exist_ok=True)
    store.write_text(json.dumps({"app-password": SECRET}), encoding="utf-8")
    monkeypatch.delenv("FIXTURE_POST_STATE", raising=False)
    monkeypatch.delenv("FIXTURE_READ_BACK", raising=False)
    monkeypatch.delenv("FIXTURE_READ_BACK_TARGET", raising=False)
    monkeypatch.delenv("FIXTURE_POST_TARGET", raising=False)
    monkeypatch.delenv("FIXTURE_DROP_MEDIA", raising=False)
    monkeypatch.delenv("FIXTURE_CALL_LOG", raising=False)
    monkeypatch.delenv("FIXTURE_BAD_RUN", raising=False)
    monkeypatch.delenv("FIXTURE_POST_CAPTION_SHA256", raising=False)
    return seed_home


@pytest.fixture
def piece(tmp_path: Path) -> Path:
    """A piece and the one source asset it carries, both in ``tmp_path``."""
    (tmp_path / "card.png").write_bytes(b"pixels")
    piece = tmp_path / "talk.toml"
    piece.write_text(
        '[inputs]\ntext = "We shipped it."\nmedia = [{ image = "card.png" }]\n',
        encoding="utf-8",
    )
    return piece


def _envelope(capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    parsed: Any = json.loads(capsys.readouterr().out)
    assert isinstance(parsed, dict)
    return parsed


def _receipt(path: Path) -> dict[str, Any]:
    parsed: Any = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(parsed, dict)
    return parsed


def _send(piece: Path, out: Path, *extra: str) -> int:
    return main(["run", "bluesky.send", str(piece), "--out", str(out), *extra])


# --- the dry run sends nothing and writes nothing into the output folder.


def test_a_dry_run_previews_and_writes_nothing(
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    facet_home: Path,
    piece: Path,
) -> None:
    out = tmp_path / "out"
    out.mkdir()
    code = _send(piece, out, "--dry-run", "--json")
    envelope = _envelope(capsys)
    assert code == EXIT_OK
    assert envelope["data"]["dry_run"] is True
    assert "assets" not in envelope["data"]
    posts = envelope["data"]["preview"]["posts"]
    assert len(posts) == 1
    post = posts[0]
    assert post["text"] == "We shipped it."
    assert post["account"] == "lab.test"
    assert post["media"] == [str(tmp_path / "card.png")]
    assert post["warnings"] == []
    assert post["cost"] == {"amount": "0", "currency": "USD"}
    # Nothing landed in the output folder: no receipt and no record.
    assert list(out.iterdir()) == []


def test_a_dry_run_reports_the_networks_warnings(
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    facet_home: Path,
    piece: Path,
) -> None:
    piece.write_text(
        '[inputs]\ntext = "' + "x" * 400 + '"\nmedia = [{ image = "card.png" }]\n',
        encoding="utf-8",
    )
    assert _send(piece, tmp_path, "--dry-run", "--json") == EXIT_OK
    post = _envelope(capsys)["data"]["preview"]["posts"][0]
    assert post["warnings"] == ["the text is over the network's 300 limit"]


def test_a_dry_run_carries_a_renewal_warning(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    facet_home: Path,
    piece: Path,
) -> None:
    """A renewal warning the dry-run verb stored reaches the envelope data."""
    monkeypatch.setenv("FIXTURE_RENEW_DRY_RUN", "1")
    code = _send(piece, tmp_path, "--dry-run", "--json")
    envelope = _envelope(capsys)
    assert code == EXIT_OK
    assert envelope["data"]["warnings"] == ["bluesky renewed undeclared secret rotated (skipped)"]


def test_the_terminal_shows_the_dry_run_preview(
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    facet_home: Path,
    piece: Path,
) -> None:
    code = _send(piece, tmp_path, "--dry-run")
    out = capsys.readouterr().out
    assert code == EXIT_OK
    assert "dry run: 1 post(s), nothing sent" in out
    assert "lab.test" in out
    assert "We shipped it." in out
    assert "cost 0 USD" in out


def test_a_dry_run_calls_only_the_dry_run_verb(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    facet_home: Path,
    piece: Path,
) -> None:
    """A dry run asks what would be sent; the sending verb is never called."""
    log = tmp_path / "calls.log"
    monkeypatch.setenv("FIXTURE_CALL_LOG", str(log))
    assert _send(piece, tmp_path, "--dry-run", "--json") == EXIT_OK
    capsys.readouterr()
    assert log.read_text(encoding="utf-8").splitlines() == ["dry-run"]


# --- the flags belong to the outward capability alone.


def test_dry_run_on_a_file_capability_is_invalid_input(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    facet_home: Path,
) -> None:
    """The flag belongs to an outward capability: a text one refuses it."""
    echo = tmp_path / "echo.toml"
    echo.write_text('[inputs]\ntext = "hi"\n', encoding="utf-8")
    monkeypatch.setenv(
        "FACET_REGISTRY", str(Path(__file__).resolve().parent / "fixtures" / "registry")
    )
    code = main(["run", "echo.text", str(echo), "--dry-run", "--json"])
    error = _envelope(capsys)["error"]
    assert code == EXIT_INVALID_INPUT
    assert error["code"] == "invalid_input"
    assert "--dry-run is only for an outward or paid capability" in error["message"]


def test_no_verify_on_an_outward_capability_is_invalid_input(
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    facet_home: Path,
    piece: Path,
) -> None:
    code = _send(piece, tmp_path, "--no-verify", "--yes", "--json")
    error = _envelope(capsys)["error"]
    assert code == EXIT_INVALID_INPUT
    assert error["code"] == "invalid_input"
    assert "--no-verify is not allowed for an outward capability" in error["message"]


def test_yes_on_a_file_capability_is_invalid_input(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    facet_home: Path,
) -> None:
    """``--yes`` means "send without asking": a file capability has nothing to send."""
    echo = tmp_path / "echo.toml"
    echo.write_text('[inputs]\ntext = "hi"\n', encoding="utf-8")
    monkeypatch.setenv(
        "FACET_REGISTRY", str(Path(__file__).resolve().parent / "fixtures" / "registry")
    )
    code = main(["run", "echo.text", str(echo), "--yes", "--json"])
    error = _envelope(capsys)["error"]
    assert code == EXIT_INVALID_INPUT
    assert error["code"] == "invalid_input"
    assert "--yes is only for an outward or paid capability" in error["message"]


# --- an explicit yes, and only that.


def test_a_real_run_without_yes_and_a_terminal_is_not_sent(
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    facet_home: Path,
    piece: Path,
) -> None:
    """Off a terminal there is nobody to ask: exit 11 with the preview."""
    out = tmp_path / "out"
    out.mkdir()
    code = _send(piece, out, "--json")
    error = _envelope(capsys)["error"]
    assert code == EXIT_CONFIRMATION_REQUIRED
    assert error["code"] == "confirmation_required"
    assert error["hint"] == "add --yes once the preview is what you meant to send"
    assert error["details"]["preview"]["posts"][0]["text"] == "We shipped it."
    assert list(out.iterdir()) == []


def test_a_declined_confirmation_sends_nothing_and_exits_0(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    facet_home: Path,
    piece: Path,
) -> None:
    out = tmp_path / "out"
    out.mkdir()
    monkeypatch.setattr(run_module.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _prompt="": "n")
    assert _send(piece, out) == EXIT_OK
    captured = capsys.readouterr()
    assert "dry run: 1 post(s), nothing sent" in captured.out
    assert "nothing sent" in captured.out
    assert list(out.iterdir()) == []


def test_a_confirmed_terminal_run_sends_once(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    facet_home: Path,
    piece: Path,
) -> None:
    """Typing ``y`` at the prompt is the other way to an explicit yes."""
    out = tmp_path / "out"
    out.mkdir()
    monkeypatch.setattr(run_module.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _prompt="": "y")
    assert _send(piece, out) == EXIT_OK
    captured = capsys.readouterr()
    assert "nothing sent" not in [line.strip() for line in captured.out.splitlines()]
    receipt = _receipt(out / "talk.post.json")
    assert receipt["state"] == "published"
    assert "talk.post.json talk.post passed" in captured.out


def test_a_confirmed_run_sends_once_and_writes_the_receipt(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    facet_home: Path,
    piece: Path,
) -> None:
    log = tmp_path / "calls.log"
    monkeypatch.setenv("FIXTURE_CALL_LOG", str(log))
    out = tmp_path / "out"
    code = _send(piece, out, "--yes", "--json")
    envelope = _envelope(capsys)
    assert code == EXIT_OK
    assert envelope["data"]["sent"] is True
    # One preview, one send, one read-back: facet never retries a send.
    assert log.read_text(encoding="utf-8").splitlines() == ["dry-run", "run", "verify"]
    assets = envelope["data"]["assets"]
    assert len(assets) == 1
    assert assets[0]["kind"] == "post"
    assert assets[0]["path"] == "talk.post.json"

    receipt = _receipt(out / "talk.post.json")
    assert receipt["network"] == "bluesky"
    assert receipt["account"] == "lab.test"
    assert receipt["state"] == "published"
    assert receipt["cost"] == {"amount": "0", "currency": "USD"}
    assert receipt["posts"][0]["url"].startswith("https://bsky.app/profile/lab.test/post/")
    assert receipt["sent_at"].endswith("Z")
    assert receipt["verified_at"].endswith("Z")
    assert len(receipt["sources"]) == 1
    carried = receipt["sources"][0]
    assert carried["id"] == DIGEST
    assert carried["generated"] is False

    stored = json.loads((out / "talk.post.json.facet.json").read_text(encoding="utf-8"))
    assert stored["verification"] == {
        "status": "passed",
        "metrics": {"state": "published", "media": 1},
        "thresholds": {},
        "verifier": "post-read-back",
    }
    provenance = stored["provenance"]
    assert provenance["capability"] == "bluesky.send"
    assert provenance["inputs"][0]["id"] == DIGEST
    assert record.verify_integrity(out / "talk.post.json") is True


def test_the_receipt_is_named_after_the_piece_not_the_run(
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    facet_home: Path,
) -> None:
    (tmp_path / "card.png").write_bytes(b"pixels")
    piece = tmp_path / "announcement.toml"
    piece.write_text('[inputs]\ntext = "hi"\nmedia = [{ image = "card.png" }]\n', encoding="utf-8")
    assert _send(piece, tmp_path, "--yes", "--json") == EXIT_OK
    envelope = _envelope(capsys)
    assert (tmp_path / "announcement.post.json").is_file()
    assert envelope["data"]["assets"][0]["path"] == "announcement.post.json"


# --- the receipt-exists rule.


def test_a_second_real_run_refuses_the_existing_receipt(
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    facet_home: Path,
    piece: Path,
) -> None:
    out = tmp_path / "out"
    assert _send(piece, out, "--yes", "--json") == EXIT_OK
    capsys.readouterr()
    marker = (out / "talk.post.json").read_bytes()

    code = _send(piece, out, "--yes", "--json")
    error = _envelope(capsys)["error"]
    assert code == EXIT_INVALID_INPUT
    assert error["code"] == "invalid_input"
    assert error["message"] == f"{out / 'talk.post.json'}: this piece was already sent"
    assert error["details"] == {"receipt": str(out / "talk.post.json")}
    assert "remove that receipt" in error["hint"]
    assert "--out" in error["hint"]
    # The first receipt is untouched: the refusal happened before any send.
    assert (out / "talk.post.json").read_bytes() == marker


def test_a_dry_run_with_a_receipt_still_previews_and_warns(
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    facet_home: Path,
    piece: Path,
) -> None:
    out = tmp_path / "out"
    assert _send(piece, out, "--yes", "--json") == EXIT_OK
    capsys.readouterr()

    assert _send(piece, out, "--dry-run", "--json") == EXIT_OK
    preview = _envelope(capsys)["data"]["preview"]
    assert preview["posts"][0]["text"] == "We shipped it."
    assert any("receipt already exists" in warning for warning in preview["warnings"])


# --- the receipt is honest about what the network holds.


def test_a_draft_read_back_fails_and_seals_the_receipt_unknown(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    facet_home: Path,
    piece: Path,
) -> None:
    monkeypatch.setenv("FIXTURE_READ_BACK", "draft")
    out = tmp_path / "out"
    code = _send(piece, out, "--yes", "--json")
    error = _envelope(capsys)["error"]
    assert code == EXIT_VERIFICATION_FAILED
    assert error["code"] == "verification_failed"
    assert "the network holds it as draft" in error["message"]
    assert error["hint"].startswith("check the post at https://bsky.app/")
    assert error["details"]["state"] == "draft"

    receipt = _receipt(out / "talk.post.json")
    assert receipt["state"] == "unknown"
    assert receipt["verified_at"] is None
    stored = json.loads((out / "talk.post.json.facet.json").read_text(encoding="utf-8"))
    assert stored["verification"]["status"] == "failed"
    assert stored["verification"]["metrics"]["state"] == "draft"


def test_an_unknown_run_with_unknown_read_back_passes_and_keeps_unknown(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    facet_home: Path,
    piece: Path,
) -> None:
    monkeypatch.setenv("FIXTURE_POST_STATE", "unknown")
    monkeypatch.setenv("FIXTURE_READ_BACK", "unknown")
    out = tmp_path / "out"
    code = _send(piece, out, "--yes", "--json")
    envelope = _envelope(capsys)
    assert code == EXIT_OK
    assert envelope["ok"] is True

    receipt = _receipt(out / "talk.post.json")
    assert receipt["state"] == "unknown"
    assert receipt["verified_at"] is not None


def test_a_published_run_with_unknown_read_back_fails_and_seals_unknown(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    facet_home: Path,
    piece: Path,
) -> None:
    monkeypatch.setenv("FIXTURE_READ_BACK", "unknown")
    out = tmp_path / "out"
    code = _send(piece, out, "--yes", "--json")
    error = _envelope(capsys)["error"]
    assert code == EXIT_VERIFICATION_FAILED
    assert error["code"] == "verification_failed"

    receipt = _receipt(out / "talk.post.json")
    assert receipt["state"] == "unknown"
    assert receipt["verified_at"] is None


def test_parse_read_back_rejects_invalid_state(tmp_path: Path) -> None:
    with pytest.raises(FacetError) as exc_info:
        parse_read_back({"state": "bogus", "media": []}, tmp_path)
    assert "processing" in exc_info.value.message


def test_parse_post_accepts_processing_and_error_lists_it(tmp_path: Path) -> None:
    parsed = parse_post(
        {
            "post": {
                "network": "bluesky",
                "account": "lab.test",
                "state": "processing",
                "posts": [{"id": "1", "url": "https://bsky.app/1"}],
            }
        },
        tmp_path,
    )
    assert parsed["state"] == "processing"
    with pytest.raises(FacetError) as exc_info:
        parse_post(
            {
                "post": {
                    "network": "bluesky",
                    "account": "lab.test",
                    "state": "bogus",
                    "posts": [{"id": "1", "url": "https://bsky.app/1"}],
                }
            },
            tmp_path,
        )
    assert "processing" in exc_info.value.message


def test_a_failed_read_back_keeps_the_runs_renewal_warning(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    facet_home: Path,
    piece: Path,
) -> None:
    """The send stored a renewal; the read-back failed, so the error says so."""
    monkeypatch.setenv("FIXTURE_RENEW_RUN", "1")
    monkeypatch.setenv("FIXTURE_READ_BACK", "draft")
    out = tmp_path / "out"
    code = _send(piece, out, "--yes", "--json")
    error = _envelope(capsys)["error"]
    assert code == EXIT_VERIFICATION_FAILED
    assert error["details"]["warnings"] == ["bluesky renewed undeclared secret rotated (skipped)"]


def test_a_read_back_that_cannot_happen_says_the_post_may_exist(
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    facet_home: Path,
    piece: Path,
) -> None:
    """A verify verb that breaks the protocol keeps the receipt, sealed unknown."""
    target = facet_home / "envs" / "bluesky" / "0.1.0" / "package" / "runner.py"
    original = target.read_text(encoding="utf-8")
    broken = original.replace(
        "    return result",
        '    raise RuntimeError("the network is unreachable")',
    )
    assert broken != original
    target.write_text(broken, encoding="utf-8")
    try:
        out = tmp_path / "out"
        code = _send(piece, out, "--yes", "--json")
        error = _envelope(capsys)["error"]
    finally:
        target.write_text(original, encoding="utf-8")
    assert code == EXIT_RUNNER_FAILED
    assert error["code"] == "runner_failed"
    assert "the post may exist" in error["message"]
    assert error["details"]["receipt"] == str(out / "talk.post.json")
    assert error["details"]["urls"]
    receipt = _receipt(out / "talk.post.json")
    assert receipt["state"] == "unknown"
    assert receipt["verified_at"] is None


def test_a_send_whose_answer_breaks_the_protocol_keeps_an_unknown_receipt(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    facet_home: Path,
    piece: Path,
) -> None:
    """The verb exited 0, so a request may have left: the receipt still exists."""
    monkeypatch.setenv("FIXTURE_BAD_RUN", "1")
    out = tmp_path / "out"
    code = _send(piece, out, "--yes", "--json")
    error = _envelope(capsys)["error"]
    assert code == EXIT_RUNNER_FAILED
    assert error["code"] == "runner_failed"
    assert "the post may exist" in error["message"]
    receipt = _receipt(out / "talk.post.json")
    assert receipt["state"] == "unknown"
    assert receipt["account"] == "lab.test"
    assert receipt["posts"] == []
    # The receipt-exists rule now refuses a second send over the same output.
    assert _send(piece, out, "--yes", "--json") == EXIT_INVALID_INPUT
    assert _envelope(capsys)["error"]["message"].endswith("this piece was already sent")


def test_a_broken_send_keeps_the_runs_renewal_warning(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    facet_home: Path,
    piece: Path,
) -> None:
    """A run result facet cannot read still reports the renewal it stored."""
    monkeypatch.setenv("FIXTURE_RENEW_RUN", "1")
    monkeypatch.setenv("FIXTURE_BAD_RUN", "1")
    out = tmp_path / "out"
    code = _send(piece, out, "--yes", "--json")
    error = _envelope(capsys)["error"]
    assert code == EXIT_RUNNER_FAILED
    assert error["details"]["warnings"] == ["bluesky renewed undeclared secret rotated (skipped)"]


# --- `facet check` reads a post back, never judging it by its bytes alone.


def test_check_reads_a_post_back_and_passes_when_the_network_agrees(
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    facet_home: Path,
    piece: Path,
) -> None:
    out = tmp_path / "out"
    assert _send(piece, out, "--yes", "--json") == EXIT_OK
    capsys.readouterr()
    code = main(["check", str(out / "talk.post.json"), "--json"])
    data = _envelope(capsys)["data"]
    assert code == EXIT_OK
    assert data["passed"] is True
    assert data["settled"] is True
    assert data["warnings"] == []
    assert data["fresh"]["verifier"] == "post-read-back"
    assert data["fresh"]["metrics"] == {"state": "published", "media": 1}


def test_check_fails_a_post_the_network_now_holds_as_a_draft(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    facet_home: Path,
    piece: Path,
) -> None:
    out = tmp_path / "out"
    assert _send(piece, out, "--yes", "--json") == EXIT_OK
    capsys.readouterr()
    monkeypatch.setenv("FIXTURE_READ_BACK", "draft")
    code = main(["check", str(out / "talk.post.json"), "--json"])
    data = _envelope(capsys)["data"]
    assert code == EXIT_VERIFICATION_FAILED
    assert data["passed"] is False
    assert data["fresh"]["metrics"]["state"] == "draft"
    # The receipt is never modified by a check.
    assert _receipt(out / "talk.post.json")["state"] == "published"


def test_check_fails_a_post_whose_media_count_differs(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    facet_home: Path,
    piece: Path,
) -> None:
    """The state alone is not enough: the network must list the media sent."""
    out = tmp_path / "out"
    assert _send(piece, out, "--yes", "--json") == EXIT_OK
    capsys.readouterr()
    monkeypatch.setenv("FIXTURE_DROP_MEDIA", "1")
    code = main(["check", str(out / "talk.post.json"), "--json"])
    data = _envelope(capsys)["data"]
    assert code == EXIT_VERIFICATION_FAILED
    assert data["passed"] is False
    assert data["fresh"]["metrics"] == {"state": "published", "media": 0}


# --- the source assets and their generated flag.


def test_a_source_is_generated_only_when_its_record_names_a_model(tmp_path: Path) -> None:
    """``sources`` derives ``generated`` from the record, never from a guessing agent."""
    made = tmp_path / "made.png"
    made.write_bytes(b"made")
    plain = tmp_path / "plain.png"
    plain.write_bytes(b"plain")
    _record(made, models=[{"id": "a-model", "bytes": 1}])
    _record(plain, models=[])
    carried = sources((made, plain, tmp_path / "missing.png"), {})
    assert [(entry["generated"], entry["id"]) for entry in carried] == [
        (True, f"sha256:{hashlib.sha256(b'made').hexdigest()}"),
        (False, f"sha256:{hashlib.sha256(b'plain').hexdigest()}"),
        (False, None),
    ]


def _record(path: Path, *, models: list[dict[str, object]]) -> None:
    """A minimal record beside ``path``; only ``provenance.models`` matters here."""
    payload = {
        "record": 1,
        "id": f"sha256:{hashlib.sha256(path.read_bytes()).hexdigest()}",
        "name": path.stem,
        "path": path.name,
        "kind": "image",
        "mime": "image/png",
        "bytes": path.stat().st_size,
        "properties": {},
        "provenance": {
            "capability": "echo.text",
            "package": {"name": "echo", "version": "0.1.0"},
            "models": models,
        },
        "verification": {"status": "passed"},
    }
    path.with_name(f"{path.name}.facet.json").write_text(json.dumps(payload), encoding="utf-8")


def test_a_dry_run_carries_the_runners_group_warnings(tmp_path: Path) -> None:
    """A warning about the whole send is not lost on the way to the envelope."""
    preview = parse_dry_run({"posts": [], "warnings": ["the link raises the cost"]}, tmp_path)
    assert preview == {"posts": [], "warnings": ["the link raises the cost"]}


# --- processing uploads and settling them later with `facet check`.


def _backdate_receipt(path: Path, hours: int) -> None:
    """Rewrite ``sent_at`` on ``path`` to ``hours`` ago and refresh its record hash."""
    payload = _receipt(path)
    payload["sent_at"] = (datetime.now(UTC) - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    stored = json.loads(record.record_path(path).read_text(encoding="utf-8"))
    stored["id"] = record.asset_id(path)
    stored["bytes"] = path.stat().st_size
    record.write_record(path, stored)


@pytest.mark.parametrize(
    ("post_state", "read_back_state"),
    [("processing", "processing"), ("published", "processing"), ("processing", "published")],
)
def test_processing_send_or_read_back_writes_processing_receipt_and_exits_0(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    facet_home: Path,
    piece: Path,
    post_state: str,
    read_back_state: str,
) -> None:
    monkeypatch.setenv("FIXTURE_POST_STATE", post_state)
    monkeypatch.setenv("FIXTURE_READ_BACK", read_back_state)
    out = tmp_path / "out"
    code = _send(piece, out, "--yes")
    captured = capsys.readouterr()
    assert code == EXIT_OK
    assert "the upload is still being processed; run facet check on the receipt later" in (
        captured.out.splitlines()
    )
    receipt = _receipt(out / "talk.post.json")
    assert receipt["state"] == "processing"
    assert receipt["verified_at"] is None
    assert len(receipt["posts"]) == 1
    assert len(receipt["sources"]) == 1


def test_check_on_processing_receipt_passes_with_warning_while_processing(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    facet_home: Path,
    piece: Path,
) -> None:
    monkeypatch.setenv("FIXTURE_POST_STATE", "processing")
    monkeypatch.setenv("FIXTURE_READ_BACK", "processing")
    out = tmp_path / "out"
    assert _send(piece, out, "--yes", "--json") == EXIT_OK
    capsys.readouterr()

    receipt_path = out / "talk.post.json"
    code = main(["check", str(receipt_path), "--json"])
    data = _envelope(capsys)["data"]
    assert code == EXIT_OK
    assert data["passed"] is True
    assert data["settled"] is False
    assert data["warnings"] == ["still processing"]
    assert _receipt(receipt_path)["state"] == "processing"
    assert _receipt(receipt_path)["verified_at"] is None

    text_code = main(["check", str(receipt_path)])
    text_out = capsys.readouterr().out
    assert text_code == EXIT_OK
    assert any(
        line.startswith("warning:") and "still processing" in line for line in text_out.splitlines()
    )


@pytest.mark.parametrize("age_hours", [0, 25])
def test_check_settles_processing_receipt_to_draft_with_matching_media(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    facet_home: Path,
    piece: Path,
    age_hours: int,
) -> None:
    monkeypatch.setenv("FIXTURE_POST_STATE", "processing")
    monkeypatch.setenv("FIXTURE_READ_BACK", "processing")
    out = tmp_path / "out"
    assert _send(piece, out, "--yes", "--json") == EXIT_OK
    capsys.readouterr()

    receipt_path = out / "talk.post.json"
    before = _receipt(receipt_path)
    if age_hours:
        _backdate_receipt(receipt_path, age_hours)
        before = _receipt(receipt_path)

    monkeypatch.setenv("FIXTURE_READ_BACK", "draft")
    code = main(["check", str(receipt_path), "--json"])
    envelope = _envelope(capsys)
    assert code == EXIT_OK
    assert envelope["ok"] is True
    data = envelope["data"]
    assert data["passed"] is True
    assert data["settled"] is True
    assert data["warnings"] == []
    assert data["fresh"]["metrics"] == {"state": "draft", "media": 1}

    after = _receipt(receipt_path)
    assert after["state"] == "draft"
    assert isinstance(after["verified_at"], str)
    assert after["verified_at"].endswith("Z")
    for field in ("receipt", "network", "account", "posts", "sources", "cost", "sent_at"):
        assert after[field] == before[field]
    assert record.verify_integrity(receipt_path) is True
    stored = record.read_record(receipt_path)
    assert stored["properties"]["state"] == "draft"
    assert stored["verification"]["status"] == "passed"

    # A subsequent check against the settled receipt still passes.
    assert main(["check", str(receipt_path), "--json"]) == EXIT_OK
    follow_up = _envelope(capsys)["data"]
    assert follow_up["passed"] is True
    assert follow_up["settled"] is True


@pytest.mark.parametrize(
    ("read_back_state", "drop_media"),
    [("draft", True), ("unknown", False)],
)
def test_check_processing_receipt_fails_within_24h_when_media_differs_or_unknown(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    facet_home: Path,
    piece: Path,
    read_back_state: str,
    drop_media: bool,
) -> None:
    monkeypatch.setenv("FIXTURE_POST_STATE", "processing")
    monkeypatch.setenv("FIXTURE_READ_BACK", "processing")
    out = tmp_path / "out"
    assert _send(piece, out, "--yes", "--json") == EXIT_OK
    capsys.readouterr()

    receipt_path = out / "talk.post.json"
    monkeypatch.setenv("FIXTURE_READ_BACK", read_back_state)
    if drop_media:
        monkeypatch.setenv("FIXTURE_DROP_MEDIA", "1")
    code = main(["check", str(receipt_path), "--json"])
    envelope = _envelope(capsys)
    assert code == EXIT_VERIFICATION_FAILED
    assert envelope["ok"] is True
    data = envelope["data"]
    assert data["passed"] is False
    assert data["settled"] is False
    assert data["warnings"] == []
    assert _receipt(receipt_path)["state"] == "processing"
    assert _receipt(receipt_path)["verified_at"] is None


@pytest.mark.parametrize(
    ("read_back_state", "drop_media"),
    [("processing", False), ("unknown", False), ("draft", True)],
)
def test_check_processing_receipt_after_24h_moves_to_unknown_and_is_recheckable(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    facet_home: Path,
    piece: Path,
    read_back_state: str,
    drop_media: bool,
) -> None:
    monkeypatch.setenv("FIXTURE_POST_STATE", "processing")
    monkeypatch.setenv("FIXTURE_READ_BACK", "processing")
    out = tmp_path / "out"
    assert _send(piece, out, "--yes", "--json") == EXIT_OK
    capsys.readouterr()

    receipt_path = out / "talk.post.json"
    _backdate_receipt(receipt_path, 25)
    monkeypatch.setenv("FIXTURE_READ_BACK", read_back_state)
    if drop_media:
        monkeypatch.setenv("FIXTURE_DROP_MEDIA", "1")

    code = main(["check", str(receipt_path), "--json"])
    envelope = _envelope(capsys)
    assert code == EXIT_VERIFICATION_FAILED
    assert envelope["ok"] is False
    assert envelope["error"]["code"] == "verification_failed"
    assert (
        envelope["error"]["message"]
        == "the upload has been processing for more than 24 hours; check the network"
    )
    data = envelope["data"]
    assert data["passed"] is False
    assert data["settled"] is True
    assert data["warnings"] == []

    after = _receipt(receipt_path)
    assert after["state"] == "unknown"
    assert after["verified_at"] is None
    assert record.verify_integrity(receipt_path) is True

    # The unknown receipt can be checked again later like any other unknown receipt.
    monkeypatch.delenv("FIXTURE_DROP_MEDIA", raising=False)
    monkeypatch.setenv("FIXTURE_READ_BACK", "unknown")
    recheck_code = main(["check", str(receipt_path), "--json"])
    recheck_data = _envelope(capsys)["data"]
    assert recheck_code == EXIT_OK
    assert recheck_data["passed"] is True
    assert recheck_data["settled"] is True


# --- the optional repost target: recorded on the receipt, re-checked on check.

TARGET = "at://did:plc:other/app.bsky.feed.post/abc123"
OTHER_TARGET = "at://did:plc:other/app.bsky.feed.post/def456"


def _run_post(target: object) -> dict[str, object]:
    """A runner's run-result ``post`` object, with ``target`` only when given."""
    post: dict[str, object] = {
        "network": "bluesky",
        "account": "lab.test",
        "state": "published",
        "posts": [{"id": "at://sent", "url": "https://bsky.app/profile/lab.test/post/sent"}],
    }
    if target is not None:
        post["target"] = target
    return {"post": post}


def _facts(target: str | None = None) -> dict[str, object]:
    facts: dict[str, object] = {
        "network": "bluesky",
        "account": "lab.test",
        "state": "published",
        "posts": [{"id": "at://sent", "url": "https://bsky.app/profile/lab.test/post/sent"}],
        "cost": None,
    }
    if target is not None:
        facts["target"] = target
    return facts


def _carried() -> list[dict[str, object]]:
    return [{"path": "card.png", "id": DIGEST, "generated": False}]


def test_parse_post_keeps_a_repost_target(tmp_path: Path) -> None:
    assert parse_post(_run_post(TARGET), tmp_path)["target"] == TARGET


def test_parse_post_omits_a_missing_target(tmp_path: Path) -> None:
    assert "target" not in parse_post(_run_post(None), tmp_path)


@pytest.mark.parametrize("bad", ["", 42, {"id": "x"}, ["x"]])
def test_parse_post_rejects_a_junk_target(tmp_path: Path, bad: object) -> None:
    with pytest.raises(FacetError, match="target"):
        parse_post(_run_post(bad), tmp_path)


def test_build_receipt_without_target_is_byte_identical_to_today(tmp_path: Path) -> None:
    receipt = build_receipt(_facts(), _carried(), sent_at="2026-11-17T19:44:03Z")
    assert receipt == {
        "receipt": 1,
        "network": "bluesky",
        "account": "lab.test",
        "state": "published",
        "posts": [{"id": "at://sent", "url": "https://bsky.app/profile/lab.test/post/sent"}],
        "sources": [{"path": "card.png", "id": DIGEST, "generated": False}],
        "cost": None,
        "sent_at": "2026-11-17T19:44:03Z",
        "verified_at": None,
    }
    assert "target" not in receipt


def test_build_receipt_with_target_round_trips_through_post_section() -> None:
    receipt = build_receipt(
        _facts(TARGET),
        _carried(),
        sent_at="2026-11-17T19:44:03Z",
        verified_at="2026-11-17T19:44:03Z",
    )
    assert receipt["target"] == TARGET
    section = post_section(receipt)
    assert section["target"] == TARGET
    assert section["posts"][0]["id"] == "at://sent"


def test_post_section_omits_a_missing_target() -> None:
    assert "target" not in post_section(_facts())


def test_parse_read_back_keeps_a_target(tmp_path: Path) -> None:
    measured = parse_read_back(
        {"state": "published", "media": ["card.png"], "target": TARGET}, tmp_path
    )
    assert measured["target"] == TARGET


def test_parse_read_back_omits_a_missing_target(tmp_path: Path) -> None:
    assert "target" not in parse_read_back({"state": "published", "media": []}, tmp_path)


@pytest.mark.parametrize("bad", ["", 42, {"id": "x"}])
def test_parse_read_back_rejects_a_junk_target(tmp_path: Path, bad: object) -> None:
    with pytest.raises(FacetError, match="target"):
        parse_read_back({"state": "published", "media": [], "target": bad}, tmp_path)


def test_judge_compares_the_target_only_when_the_receipt_has_one() -> None:
    matching = {"state": "published", "media": ["card.png"], "target": TARGET}
    assert judge({"state": "published", "sources": [{}], "target": TARGET}, matching) is True
    assert (
        judge(
            {"state": "published", "sources": [{}], "target": TARGET},
            {**matching, "target": OTHER_TARGET},
        )
        is False
    )
    assert (
        judge(
            {"state": "published", "sources": [{}], "target": TARGET},
            {"state": "published", "media": []},
        )
        is False
    )
    assert judge({"state": "published", "sources": [{}]}, matching) is True


def test_verdict_metrics_carry_the_target_only_with_a_receipt_target() -> None:
    passed = verdict(
        {"state": "published", "sources": [{}], "target": TARGET},
        {"state": "published", "media": ["card.png"], "target": TARGET},
        {},
    )
    assert passed.passed is True
    assert passed.metrics["target"] == TARGET
    plain = verdict(
        {"state": "published", "sources": [{}]}, {"state": "published", "media": []}, {}
    )
    assert plain.metrics == {"state": "published", "media": 0}


def test_receipt_schema_is_closed_with_an_optional_target() -> None:
    schema_path = (
        Path(__file__).resolve().parent.parent / "schemas" / "preview" / "post.schema.json"
    )
    schema: dict[str, object] = json.loads(schema_path.read_text(encoding="utf-8"))
    assert schema["additionalProperties"] is False
    properties = schema["properties"]
    assert isinstance(properties, dict)
    assert properties["target"]["type"] == "string"
    assert properties["target"]["minLength"] == 1
    assert set(properties["state"]["enum"]) == set(STATES)
    assert properties["posts"]["items"]["additionalProperties"] is False
    assert properties["sources"]["items"]["additionalProperties"] is False
    required = schema["required"]
    assert isinstance(required, list)
    assert "target" not in required
    allowed = set(properties)
    without_target = build_receipt(_facts(), _carried(), sent_at="s")
    with_target = build_receipt(_facts(TARGET), _carried(), sent_at="s")
    assert set(required) == set(without_target.keys())
    assert set(without_target.keys()) <= allowed
    assert set(with_target.keys()) == allowed - {"caption_sha256"}
    with_both = build_receipt(
        {**_facts(TARGET), "caption_sha256": CAPTION_HASH}, _carried(), sent_at="s"
    )
    assert set(with_both.keys()) == allowed
    assert "repost_of" not in allowed


def test_salvage_preserves_valid_target_and_omits_missing_or_junk() -> None:
    base = {
        "network": "bluesky",
        "account": "lab.test",
        "state": "bogus",
        "posts": [{"id": "at://sent", "url": "https://bsky.app/profile/lab.test/post/sent"}],
    }
    kept = salvage(
        {"post": {**base, "target": TARGET}},
        _carried(),
        network="fallback",
        account="fallback",
        sent_at="2026-11-17T19:44:03Z",
    )
    assert kept["target"] == TARGET
    for bad in (None, "", 42):
        post_data = dict(base) if bad is None else {**base, "target": bad}
        dropped = salvage(
            {"post": post_data},
            _carried(),
            network="fallback",
            account="fallback",
            sent_at="2026-11-17T19:44:03Z",
        )
        assert "target" not in dropped


def test_a_send_with_target_and_mismatched_read_back_reports_target_and_seals(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    facet_home: Path,
    piece: Path,
) -> None:
    monkeypatch.setenv("FIXTURE_POST_TARGET", TARGET)
    monkeypatch.setenv("FIXTURE_READ_BACK_TARGET", OTHER_TARGET)
    out = tmp_path / "out"
    code = _send(piece, out, "--yes", "--json")
    error = _envelope(capsys)["error"]
    assert code == EXIT_VERIFICATION_FAILED
    assert OTHER_TARGET in error["message"]
    assert error["details"]["target"] == OTHER_TARGET
    receipt = _receipt(out / "talk.post.json")
    assert receipt["state"] == "unknown"
    assert receipt["verified_at"] is None
    assert receipt["target"] == TARGET


def test_check_processing_receipt_with_target_requires_matching_target(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    facet_home: Path,
    piece: Path,
) -> None:
    monkeypatch.setenv("FIXTURE_POST_STATE", "processing")
    monkeypatch.setenv("FIXTURE_READ_BACK", "processing")
    monkeypatch.setenv("FIXTURE_POST_TARGET", TARGET)
    out = tmp_path / "out"
    assert _send(piece, out, "--yes", "--json") == EXIT_OK
    capsys.readouterr()

    receipt_path = out / "talk.post.json"
    monkeypatch.setenv("FIXTURE_READ_BACK", "published")
    monkeypatch.setenv("FIXTURE_READ_BACK_TARGET", OTHER_TARGET)
    mismatch_code = main(["check", str(receipt_path), "--json"])
    mismatch_data = _envelope(capsys)["data"]
    assert mismatch_code == EXIT_VERIFICATION_FAILED
    assert mismatch_data["passed"] is False
    assert mismatch_data["settled"] is False
    assert mismatch_data["fresh"]["metrics"]["target"] == OTHER_TARGET
    assert _receipt(receipt_path)["state"] == "processing"

    monkeypatch.delenv("FIXTURE_READ_BACK_TARGET", raising=False)
    settled_code = main(["check", str(receipt_path), "--json"])
    settled_data = _envelope(capsys)["data"]
    assert settled_code == EXIT_OK
    assert settled_data["passed"] is True
    assert settled_data["settled"] is True
    assert settled_data["fresh"]["metrics"]["target"] == TARGET
    after = _receipt(receipt_path)
    assert after["state"] == "published"
    assert after["target"] == TARGET


def test_a_send_with_target_writes_it_to_the_receipt(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    facet_home: Path,
    piece: Path,
) -> None:
    monkeypatch.setenv("FIXTURE_POST_TARGET", TARGET)
    out = tmp_path / "out"
    assert _send(piece, out, "--yes", "--json") == EXIT_OK
    capsys.readouterr()
    receipt = _receipt(out / "talk.post.json")
    assert receipt["target"] == TARGET
    assert receipt["posts"][0]["id"] != TARGET


def test_check_passes_when_the_read_back_points_at_the_same_target(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    facet_home: Path,
    piece: Path,
) -> None:
    monkeypatch.setenv("FIXTURE_POST_TARGET", TARGET)
    out = tmp_path / "out"
    assert _send(piece, out, "--yes", "--json") == EXIT_OK
    capsys.readouterr()
    assert main(["check", str(out / "talk.post.json"), "--json"]) == EXIT_OK
    data = _envelope(capsys)["data"]
    assert data["passed"] is True
    assert data["fresh"]["metrics"]["target"] == TARGET


def test_check_fails_when_the_read_back_points_elsewhere(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    facet_home: Path,
    piece: Path,
) -> None:
    monkeypatch.setenv("FIXTURE_POST_TARGET", TARGET)
    out = tmp_path / "out"
    assert _send(piece, out, "--yes", "--json") == EXIT_OK
    capsys.readouterr()
    monkeypatch.setenv("FIXTURE_READ_BACK_TARGET", OTHER_TARGET)
    assert main(["check", str(out / "talk.post.json"), "--json"]) == EXIT_VERIFICATION_FAILED
    data = _envelope(capsys)["data"]
    assert data["passed"] is False
    assert data["fresh"]["metrics"]["target"] == OTHER_TARGET
    assert _receipt(out / "talk.post.json")["target"] == TARGET


def test_check_ignores_a_read_back_target_when_the_receipt_has_none(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    facet_home: Path,
    piece: Path,
) -> None:
    out = tmp_path / "out"
    assert _send(piece, out, "--yes", "--json") == EXIT_OK
    capsys.readouterr()
    monkeypatch.setenv("FIXTURE_READ_BACK_TARGET", TARGET)
    assert main(["check", str(out / "talk.post.json"), "--json"]) == EXIT_OK
    data = _envelope(capsys)["data"]
    assert data["passed"] is True
    assert data["fresh"]["metrics"] == {"state": "published", "media": 1}


# --- the caption hash: the package owns it; facet stores it and passes it back.


@pytest.fixture
def verify_requests(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Every ``verify`` request facet sends, captured while the real call still runs."""
    seen: list[dict[str, Any]] = []
    real_call = run_module.runner.call

    def spy(inv: Any, verb: str, request: Any) -> Any:
        if verb == "verify":
            seen.append(dict(request))
        return real_call(inv, verb, request)

    monkeypatch.setattr(run_module.runner, "call", spy)
    return seen


def test_a_caption_hash_reaches_the_receipt_and_the_read_back_request(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    facet_home: Path,
    piece: Path,
    verify_requests: list[dict[str, Any]],
) -> None:
    monkeypatch.setenv("FIXTURE_POST_CAPTION_SHA256", CAPTION_HASH)
    out = tmp_path / "out"
    assert _send(piece, out, "--yes", "--json") == EXIT_OK
    assert _receipt(out / "talk.post.json")["caption_sha256"] == CAPTION_HASH

    verify_requests.clear()
    capsys.readouterr()
    assert main(["check", str(out / "talk.post.json"), "--json"]) == EXIT_OK
    assert _envelope(capsys)["data"]["passed"] is True
    assert len(verify_requests) == 1
    assert verify_requests[0]["post"]["caption_sha256"] == CAPTION_HASH


def test_a_run_without_a_caption_hash_leaves_the_receipt_and_request_without_it(
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    facet_home: Path,
    piece: Path,
    verify_requests: list[dict[str, Any]],
) -> None:
    out = tmp_path / "out"
    assert _send(piece, out, "--yes", "--json") == EXIT_OK
    assert "caption_sha256" not in _receipt(out / "talk.post.json")

    verify_requests.clear()
    capsys.readouterr()
    assert main(["check", str(out / "talk.post.json"), "--json"]) == EXIT_OK
    envelope = _envelope(capsys)
    assert envelope["ok"] is True
    assert envelope["data"]["passed"] is True
    assert envelope["data"]["warnings"] == []
    assert len(verify_requests) == 1
    assert "caption_sha256" not in verify_requests[0]["post"]


def test_check_settles_processing_receipt_and_keeps_the_caption_hash(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    facet_home: Path,
    piece: Path,
    verify_requests: list[dict[str, Any]],
) -> None:
    monkeypatch.setenv("FIXTURE_POST_STATE", "processing")
    monkeypatch.setenv("FIXTURE_READ_BACK", "processing")
    monkeypatch.setenv("FIXTURE_POST_CAPTION_SHA256", CAPTION_HASH)
    out = tmp_path / "out"
    assert _send(piece, out, "--yes", "--json") == EXIT_OK
    capsys.readouterr()

    receipt_path = out / "talk.post.json"
    assert _receipt(receipt_path)["caption_sha256"] == CAPTION_HASH
    monkeypatch.setenv("FIXTURE_READ_BACK", "draft")
    assert main(["check", str(receipt_path), "--json"]) == EXIT_OK
    assert _envelope(capsys)["data"]["settled"] is True

    after = _receipt(receipt_path)
    assert after["state"] == "draft"
    assert after["caption_sha256"] == CAPTION_HASH
    assert verify_requests[-1]["post"]["caption_sha256"] == CAPTION_HASH


# --- warnings a sent post carries: kept, printed, logged and masked.


THUMBNAIL = "thumbnail upload failed"


@pytest.fixture
def warned(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    """A send whose post reports one failed part, as the runner would."""
    monkeypatch.setenv("FIXTURE_POST_WARNINGS", json.dumps([THUMBNAIL]))
    return monkeypatch


def _outcome(capsys: pytest.CaptureFixture[str]) -> tuple[dict[str, Any], str]:
    """The ``--json`` envelope and the stderr of the same call."""
    captured = capsys.readouterr()
    envelope: Any = json.loads(captured.out)
    assert isinstance(envelope, dict)
    return envelope, captured.err


def test_post_warnings_reach_the_receipt_stderr_envelope_and_log(
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
    warned: pytest.MonkeyPatch,
    tmp_path: Path,
    facet_home: Path,
    piece: Path,
) -> None:
    caplog.set_level(logging.INFO, logger="facetmedia")
    out = tmp_path / "out"
    assert _send(piece, out, "--yes", "--json") == EXIT_OK
    envelope, err = _outcome(capsys)
    assert envelope["data"]["warnings"] == [THUMBNAIL]
    assert f"! {THUMBNAIL}" in err
    assert _receipt(out / "talk.post.json")["warnings"] == [THUMBNAIL]
    assert any(record.getMessage() == THUMBNAIL for record in caplog.records)


def test_a_human_send_says_published_with_the_warning_count(
    capsys: pytest.CaptureFixture[str],
    warned: pytest.MonkeyPatch,
    tmp_path: Path,
    facet_home: Path,
    piece: Path,
) -> None:
    assert _send(piece, tmp_path / "out", "--yes") == EXIT_OK
    captured = capsys.readouterr()
    assert f"! {THUMBNAIL}" in captured.err
    assert "published with 1 warning(s)" in captured.out.splitlines()


def test_a_send_without_warnings_is_unchanged(
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    facet_home: Path,
    piece: Path,
) -> None:
    out = tmp_path / "out"
    assert _send(piece, out, "--yes") == EXIT_OK
    captured = capsys.readouterr()
    assert "published" in captured.out.splitlines()
    assert "warning" not in captured.err
    assert "warnings" not in _receipt(out / "talk.post.json")


def test_a_send_without_warnings_has_no_warnings_in_the_envelope(
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    facet_home: Path,
    piece: Path,
) -> None:
    assert _send(piece, tmp_path / "out", "--yes", "--json") == EXIT_OK
    envelope, _err = _outcome(capsys)
    assert "warnings" not in envelope["data"]


def test_a_secret_value_in_a_post_warning_is_masked_everywhere(
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    facet_home: Path,
    piece: Path,
) -> None:
    caplog.set_level(logging.INFO, logger="facetmedia")
    monkeypatch.setenv("FIXTURE_POST_WARNINGS", json.dumps([f"login with {SECRET} failed"]))
    out = tmp_path / "out"
    assert _send(piece, out, "--yes", "--json") == EXIT_OK
    envelope, err = _outcome(capsys)
    masked = "login with *** failed"
    assert envelope["data"]["warnings"] == [masked]
    assert f"! {masked}" in err
    assert _receipt(out / "talk.post.json")["warnings"] == [masked]
    assert SECRET not in err
    assert SECRET not in (out / "talk.post.json").read_text(encoding="utf-8")
    assert all(SECRET not in record.getMessage() for record in caplog.records)
    assert any(record.getMessage() == masked for record in caplog.records)


def test_check_keeps_the_receipts_warnings(
    capsys: pytest.CaptureFixture[str],
    warned: pytest.MonkeyPatch,
    tmp_path: Path,
    facet_home: Path,
    piece: Path,
) -> None:
    out = tmp_path / "out"
    assert _send(piece, out, "--yes", "--json") == EXIT_OK
    capsys.readouterr()
    assert main(["check", str(out / "talk.post.json"), "--json"]) == EXIT_OK
    envelope, _err = _outcome(capsys)
    assert envelope["data"]["warnings"] == [THUMBNAIL]
    assert _receipt(out / "talk.post.json")["warnings"] == [THUMBNAIL]


@pytest.mark.parametrize("bad", ["thumbnail failed", {"part": "thumbnail"}, [1], [None]])
def test_a_malformed_post_warnings_value_is_refused(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    facet_home: Path,
    piece: Path,
    bad: object,
) -> None:
    monkeypatch.setenv("FIXTURE_POST_WARNINGS", json.dumps(bad))
    code = _send(piece, tmp_path / "out", "--yes", "--json")
    envelope, _err = _outcome(capsys)
    assert code == EXIT_RUNNER_FAILED
    assert (
        "the run result's post warnings are not a list of strings" in envelope["error"]["message"]
    )


def test_parse_post_keeps_a_list_of_warnings(tmp_path: Path) -> None:
    result: dict[str, object] = {
        "post": {
            "network": "bluesky",
            "account": "lab.test",
            "state": "published",
            "posts": [{"id": "at://x", "url": "https://example.test/x"}],
            "warnings": [THUMBNAIL],
        }
    }
    assert parse_post(result, tmp_path)["warnings"] == [THUMBNAIL]
