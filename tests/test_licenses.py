"""``facet license``: explicit acceptance before models with terms are used."""

from __future__ import annotations

import dataclasses
import json
import re
import shutil
import sys
from pathlib import Path

import pytest

from facetmedia import licenses as licenses_module
from facetmedia.cli import build_parser, main
from facetmedia.contract import FacetError
from facetmedia.home import Home
from facetmedia.registry import load_registry

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "registry"
MODEL_ID = "termsy-weights"
EXIT_INVALID_INPUT = 2
EXIT_NEEDS_PERSON = 10
_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def visible(text: str) -> str:
    """The text a person reads: the terminal styling removed."""
    return _ANSI.sub("", text)


def _use_fixture_registry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FACET_REGISTRY", str(FIXTURES))


def _acceptance_records() -> list[dict[str, object]]:
    path = Home.peek_env().licenses_file
    if not path.is_file():
        return []
    state = json.loads(path.read_text(encoding="utf-8"))
    accepted = state.get("accepted")
    assert isinstance(accepted, list)
    return accepted


def _not_a_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: False)


def _terminal_with_answer(monkeypatch: pytest.MonkeyPatch, answer: str) -> list[str]:
    prompts: list[str] = []
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)

    def _fake_input(prompt: str = "") -> str:
        prompts.append(prompt)
        return answer

    monkeypatch.setattr("builtins.input", _fake_input)
    return prompts


def test_accept_without_yes_off_terminal_fails(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _use_fixture_registry(monkeypatch)
    _not_a_terminal(monkeypatch)
    assert main(["license", "accept", MODEL_ID, "--json"]) == EXIT_NEEDS_PERSON
    captured = capsys.readouterr()
    envelope = json.loads(captured.out)
    assert envelope["error"]["code"] == "license_needs_person"
    assert "--yes" in envelope["error"]["hint"]
    assert MODEL_ID in captured.err
    assert _acceptance_records() == []


def test_accept_yes_records_flag_and_warns(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _use_fixture_registry(monkeypatch)
    _not_a_terminal(monkeypatch)
    assert main(["license", "accept", MODEL_ID, "--yes"]) == 0
    captured = capsys.readouterr()
    for fragment in (
        MODEL_ID,
        "termsy",
        "CC-BY-NC-4.0",
        "commercial_use",
        "https://example.invalid/termsy",
        "Commercial use is not allowed.",
        "Accepting makes the person who runs facet responsible",
    ):
        assert fragment in captured.err
    records = _acceptance_records()
    assert len(records) == 1
    record = records[0]
    assert record["model"] == MODEL_ID
    assert record["spdx"] == "CC-BY-NC-4.0"
    assert record["method"] == "flag"
    assert isinstance(record["by"], str)
    assert record["by"]
    assert isinstance(record["at"], str)
    assert record["at"].endswith("Z")
    # Accepting again replaces the earlier record instead of appending.
    assert main(["license", "accept", MODEL_ID, "--yes"]) == 0
    capsys.readouterr()
    assert len(_acceptance_records()) == 1


def test_accept_tty_with_right_id_records_interactive(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _use_fixture_registry(monkeypatch)
    prompts = _terminal_with_answer(monkeypatch, MODEL_ID)
    assert main(["license", "accept", MODEL_ID]) == 0
    out = visible(capsys.readouterr().out)
    assert prompts == [licenses_module.prompt_text(MODEL_ID)]
    assert prompts[0] == (f'Type "{MODEL_ID}" to accept, or press Enter to cancel: ')
    assert f"{MODEL_ID} accepted" in out
    records = _acceptance_records()
    assert len(records) == 1
    assert records[0]["method"] == "interactive"


def test_accept_tty_with_enter_cancels_recording_nothing(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _use_fixture_registry(monkeypatch)
    prompts = _terminal_with_answer(monkeypatch, "")
    assert main(["license", "accept", MODEL_ID]) == 0
    captured = capsys.readouterr()
    assert prompts == [licenses_module.prompt_text(MODEL_ID)]
    assert licenses_module.CANCELLED_LINE in captured.out
    assert _acceptance_records() == []


def test_accept_tty_with_enter_and_json_reports_cancel_in_the_envelope(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _use_fixture_registry(monkeypatch)
    prompts = _terminal_with_answer(monkeypatch, "")
    assert main(["license", "accept", MODEL_ID, "--json"]) == 0
    captured = capsys.readouterr()
    assert prompts == [licenses_module.prompt_text(MODEL_ID)]
    assert json.loads(captured.out)["data"] == {
        "model": MODEL_ID,
        "accepted": False,
        "cancelled": True,
    }
    assert licenses_module.CANCELLED_LINE not in captured.out
    assert _acceptance_records() == []


def test_accept_tty_with_wrong_id_records_nothing(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _use_fixture_registry(monkeypatch)
    _terminal_with_answer(monkeypatch, "not-the-model")
    assert main(["license", "accept", MODEL_ID, "--json"]) == EXIT_INVALID_INPUT
    captured = capsys.readouterr()
    error = json.loads(captured.out)["error"]
    assert error["code"] == "invalid_input"
    assert MODEL_ID in error["message"]
    assert "nothing was recorded" in error["message"]
    assert _acceptance_records() == []


def test_accept_without_model_and_off_terminal_fails_invalid_input(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _use_fixture_registry(monkeypatch)
    _not_a_terminal(monkeypatch)
    assert main(["license", "accept", "--json"]) == EXIT_INVALID_INPUT
    error = json.loads(capsys.readouterr().out)["error"]
    assert error["code"] == "invalid_input"
    assert "facet license accept <model-id>" in error["message"]
    assert MODEL_ID in error["message"]


def test_accept_without_model_off_terminal_names_the_direct_form(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _use_fixture_registry(monkeypatch)
    _not_a_terminal(monkeypatch)
    assert main(["license", "accept"]) == EXIT_INVALID_INPUT
    captured = capsys.readouterr()
    message = captured.err
    assert "facet license accept <model-id>" in message
    assert MODEL_ID in message
    assert _acceptance_records() == []


@pytest.mark.parametrize(
    "argv",
    [["license", "accept", "--yes"], ["license", "accept", "--json"]],
)
def test_accept_without_model_with_yes_or_json_fails_invalid_input(
    argv: list[str],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use_fixture_registry(monkeypatch)
    _terminal_with_answer(monkeypatch, MODEL_ID)
    assert main(argv) == EXIT_INVALID_INPUT
    captured = capsys.readouterr()
    shown = captured.out + captured.err
    assert MODEL_ID in shown
    assert "facet license accept <model-id>" in shown
    assert _acceptance_records() == []


def test_accept_unknown_model_lists_ids_requiring_acceptance(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _use_fixture_registry(monkeypatch)
    assert main(["license", "accept", "nope", "--yes", "--json"]) == EXIT_INVALID_INPUT
    envelope = json.loads(capsys.readouterr().out)
    assert envelope["error"]["code"] == "invalid_input"
    assert MODEL_ID in envelope["error"]["details"]["known"]


def test_accept_model_without_terms_answers_nothing_to_accept(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    registry_copy = tmp_path / "registry"
    shutil.copytree(FIXTURES, registry_copy)
    manifest = registry_copy / "packages" / "echo" / "package.toml"
    manifest.write_text(
        manifest.read_text(encoding="utf-8")
        + """
[[models]]
id = "echo-weights"
spdx = "Apache-2.0"
commercial_use = true
requires_acceptance = false
bytes = 1
url = "file://tests/fixtures/models/termsy.bin"
sha256 = "85a73737b5d85eaba43e73ba33ceade28de49f1f4f7573377f02d58408f715c7"
path = "echo-weights/termsy.bin"
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("FACET_REGISTRY", str(registry_copy))
    assert main(["license", "accept", "echo-weights"]) == 0
    captured = capsys.readouterr()
    assert "nothing to accept" in captured.out
    assert not Home.peek_env().licenses_file.is_file()


def test_require_passes_after_acceptance_and_fails_on_spdx_change(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _use_fixture_registry(monkeypatch)
    _not_a_terminal(monkeypatch)
    package = load_registry(FIXTURES).packages["termsy"]
    with pytest.raises(FacetError) as before:
        licenses_module.require(package.models)
    assert before.value.code == "license_not_accepted"
    entry = before.value.details["models"][0]
    assert entry["id"] == MODEL_ID
    assert entry["command"] == f"facet license accept {MODEL_ID}"
    assert "--yes" not in entry["command"]
    assert main(["license", "accept", MODEL_ID, "--yes"]) == 0
    capsys.readouterr()
    matched = licenses_module.require(package.models)
    assert [record["model"] for record in matched] == [MODEL_ID]
    changed = dataclasses.replace(package.models[0], spdx="CC-BY-4.0")
    with pytest.raises(FacetError) as after:
        licenses_module.require([changed])
    assert after.value.code == "license_not_accepted"


def test_license_accept_help_shows_an_optional_model_id(
    capsys: pytest.CaptureFixture[str],
) -> None:
    args = build_parser().parse_args(["license", "accept"])
    assert args.model is None
    assert args.yes is False
    with pytest.raises(SystemExit) as exit_info:
        main(["license", "accept", "--help"])
    assert exit_info.value.code == 0
    out = capsys.readouterr().out
    # argparse wraps the help column, so check the optional positional
    # itself and a fragment that stays on one line of help.
    assert "[<model-id>]" in out
    assert "terminal to choose from the pending ones" in out


def test_license_list_json_shape(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _use_fixture_registry(monkeypatch)
    assert main(["license", "list", "--json"]) == 0
    before = json.loads(capsys.readouterr().out)["data"]["models"]
    assert len(before) == 1
    assert before[0]["id"] == MODEL_ID
    assert before[0]["accepted"] is False
    assert before[0]["by"] is None
    assert before[0]["at"] is None
    assert before[0]["method"] is None
    _not_a_terminal(monkeypatch)
    assert main(["license", "accept", MODEL_ID, "--yes", "--json"]) == 0
    capsys.readouterr()
    assert main(["license", "list", "--json"]) == 0
    after = json.loads(capsys.readouterr().out)["data"]["models"]
    assert len(after) == 1
    row = after[0]
    assert row["id"] == MODEL_ID
    assert row["package"] == "termsy"
    assert row["spdx"] == "CC-BY-NC-4.0"
    assert row["accepted"] is True
    assert isinstance(row["by"], str)
    assert row["by"]
    assert isinstance(row["at"], str)
    assert row["at"]
    assert row["method"] == "flag"


def test_decide_accepts_the_exact_id() -> None:
    assert licenses_module.decide(MODEL_ID, MODEL_ID).state == licenses_module.ACCEPTED


def test_decide_empty_answer_cancels() -> None:
    assert licenses_module.decide(MODEL_ID, "").state == licenses_module.CANCELLED


def test_decide_mismatch_raises_invalid_input() -> None:
    with pytest.raises(FacetError) as exc_info:
        licenses_module.decide(MODEL_ID, "not-the-model")
    assert exc_info.value.code == "invalid_input"
    assert MODEL_ID in exc_info.value.message
    assert "nothing was recorded" in exc_info.value.message


def test_record_backend_attaches_receipt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use_fixture_registry(monkeypatch)
    _not_a_terminal(monkeypatch)
    assert main(["license", "accept", MODEL_ID, "--yes"]) == 0
    record = licenses_module.record_backend(MODEL_ID, "backend-repo", "fp-one")
    receipt = record["backend"]["backend-repo"]
    assert receipt["fingerprint"] == "fp-one"
    assert isinstance(receipt["at"], str)
    assert receipt["at"].endswith("Z")
    (persisted,) = _acceptance_records()
    assert persisted["backend"]["backend-repo"]["fingerprint"] == "fp-one"
    package = load_registry(FIXTURES).packages["termsy"]
    assert [row["model"] for row in licenses_module.require(package.models)] == [MODEL_ID]


def test_record_backend_replace_overwrites_receipt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use_fixture_registry(monkeypatch)
    _not_a_terminal(monkeypatch)
    assert main(["license", "accept", MODEL_ID, "--yes"]) == 0
    licenses_module.record_backend(MODEL_ID, "backend-repo", "fp-one")
    record = licenses_module.record_backend(MODEL_ID, "backend-repo", "fp-two")
    assert list(record["backend"]) == ["backend-repo"]
    assert record["backend"]["backend-repo"]["fingerprint"] == "fp-two"
    (persisted,) = _acceptance_records()
    assert persisted["backend"]["backend-repo"]["fingerprint"] == "fp-two"


def test_record_backend_unknown_model_names_known_ids(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use_fixture_registry(monkeypatch)
    with pytest.raises(FacetError) as exc_info:
        licenses_module.record_backend("nope", "backend-repo", "fp")
    assert exc_info.value.code == "invalid_input"
    assert "nope" in exc_info.value.message
    assert MODEL_ID in exc_info.value.details["known"]


def test_record_backend_without_acceptance_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use_fixture_registry(monkeypatch)
    with pytest.raises(FacetError) as exc_info:
        licenses_module.record_backend(MODEL_ID, "backend-repo", "fp")
    assert exc_info.value.code == "license_not_accepted"
    assert MODEL_ID in exc_info.value.message
    assert exc_info.value.hint == f"facet license accept {MODEL_ID}"


def test_record_backend_keeps_old_record_fields(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use_fixture_registry(monkeypatch)
    _not_a_terminal(monkeypatch)
    assert main(["license", "accept", MODEL_ID, "--yes"]) == 0
    (before,) = _acceptance_records()
    record = licenses_module.record_backend(MODEL_ID, "backend-repo", "fp-one")
    for key in ("model", "spdx", "by", "at", "method"):
        assert record[key] == before[key]
    assert record["method"] == "flag"
