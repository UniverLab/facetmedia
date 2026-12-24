"""``facet run`` on a paid capability: quote, confirmation, then the file run.

The paid fixture package never touches a network: its ``dry-run`` verb quotes
a price and its ``run`` verb writes one text file. ``FIXTURE_CALL_LOG`` shows
which verbs ran, so every guarantee is observable: a quote spends nothing, a
real run without a yes never calls ``run``, and a yes writes the file and keeps
the quote on record.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from facetmedia import preview_quote as quote
from facetmedia import run as run_module
from facetmedia.cli import main
from facetmedia.contract import FacetError
from facetmedia.registry import _verb_problems, load_registry, validate_registry
from facetmedia.registry_types import Capability
from tests.conftest import link_python

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "paid-registry"
EXIT_OK = 0
EXIT_INVALID_INPUT = 2
EXIT_CONFIRMATION_REQUIRED = 11
QUOTE = {"amount": 0.04, "currency": "USD", "basis": "one fixture image at the list price"}
MANIFEST = """name = "pkg"
version = "0.1.0"
requires_facet = ">=0.1.0b1,<0.2"
protocol = 1
provider = "test"
tool_name = "Test"
description = "a test package"
facet = "text"

[engine]
type = "python-env"
python = "3.12"

[transport]
type = "cli"
entry = "runner.py"

[requirements]
gpu = false
ram_gb = 1
disk_gb = 1

[capabilities.speech]
summary = "speaks"
kind = "{kind}"
{extra}
"""


#: A runner with the run verb only, and one with the dry-run verb only; both have doctor.
RUN_ONLY = (
    '@runner.verb("run")\ndef run(req):\n    pass\n'
    + '@runner.verb("doctor")\ndef doctor(req):\n    pass\n'
)
DRY_ONLY = (
    '@runner.verb("dry-run")\ndef dry(req):\n    pass\n'
    + '@runner.verb("doctor")\ndef doctor(req):\n    pass\n'
)


class _Terminal:
    """A stdin that says it is a terminal, so the question is asked."""

    def isatty(self) -> bool:
        return True


@pytest.fixture(scope="module")
def seed_home(
    tmp_path_factory: pytest.TempPathFactory,
    shared_python: Path,
    request: pytest.FixtureRequest,
) -> Iterator[Path]:
    """One home with paidecho installed, shared by every test in this module."""
    root = tmp_path_factory.mktemp("facet-home-paid-seed")
    link_python(root, shared_python)
    previous = {name: os.environ.get(name) for name in ("FACET_HOME", "FACET_REGISTRY")}
    os.environ["FACET_HOME"] = str(root)
    os.environ["FACET_REGISTRY"] = str(FIXTURES)
    try:
        assert main(["pull", "paidecho", "--json"]) == 0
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
def paid_home(seed_home: Path, monkeypatch: pytest.MonkeyPatch, _facet_home_tmp: None) -> Path:
    """The shared home, pointed at the paid registry, with a fresh call log."""
    monkeypatch.setenv("FACET_HOME", str(seed_home))
    monkeypatch.setenv("FACET_REGISTRY", str(FIXTURES))
    monkeypatch.delenv("FIXTURE_CALL_LOG", raising=False)
    return seed_home


@pytest.fixture
def piece(tmp_path: Path) -> Path:
    piece = tmp_path / "talk.toml"
    piece.write_text('[inputs]\ntext = "We shipped it."\n', encoding="utf-8")
    return piece


@pytest.fixture
def call_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The file every paid verb appends its name to."""
    log = tmp_path / "calls.log"
    monkeypatch.setenv("FIXTURE_CALL_LOG", str(log))
    return log


def _calls(log: Path) -> list[str]:
    return log.read_text(encoding="utf-8").split() if log.exists() else []


def _envelope(capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    parsed: Any = json.loads(capsys.readouterr().out)
    assert isinstance(parsed, dict)
    return parsed


def _render(piece: Path, out: Path, *extra: str) -> list[str]:
    return ["run", "paidecho.render", str(piece), "--out", str(out), *extra]


def _paid_capability() -> Capability:
    (capability,) = load_registry(FIXTURES).package("paidecho").capabilities
    return capability


def _manifest_problems(manifest: str, root: Path) -> set[tuple[str, str, str]]:
    (root / "index.toml").write_text('version = 1\n[[packages]]\nname = "pkg"\n', encoding="utf-8")
    pkg_dir = root / "packages" / "pkg"
    pkg_dir.mkdir(parents=True)
    (pkg_dir / "package.toml").write_text(manifest, encoding="utf-8")
    for name in ("pyproject.toml", "uv.lock", "runner.py"):
        (pkg_dir / name).write_text("", encoding="utf-8")
    return {
        (problem["file"], problem["key"], problem["problem"]) for problem in validate_registry(root)
    }


# --- the manifest and the static checks: no package runs.


def test_a_paid_capability_is_a_file_capability_that_declares_paid(tmp_path: Path) -> None:
    capability = _paid_capability()
    assert capability.paid is True
    assert capability.outward is False
    manifest = MANIFEST.replace("{kind}", "text").replace("{extra}", "paid = true")
    problems = _manifest_problems(manifest, tmp_path)
    assert not any(problem == "a paid capability cannot be outward" for _, _, problem in problems)


def test_a_paid_capability_cannot_be_outward(tmp_path: Path) -> None:
    manifest = MANIFEST.replace("{kind}", "post").replace("{extra}", "outward = true\npaid = true")
    problems = _manifest_problems(manifest, tmp_path)
    assert any(problem == "a paid capability cannot be outward" for _, _, problem in problems)


def test_paid_package_without_a_dry_run_verb_is_refused(tmp_path: Path) -> None:
    capability = _paid_capability()
    entry = tmp_path / "runner.py"
    entry.write_text(
        RUN_ONLY,
        encoding="utf-8",
    )
    problems = _verb_problems("packages/paidecho/runner.py", entry, [capability])
    assert [problem.problem for problem in problems] == ["missing dry-run verb"]


def test_paid_package_with_a_dry_run_verb_passes(tmp_path: Path) -> None:
    capability = _paid_capability()
    entry = tmp_path / "runner.py"
    entry.write_text(
        DRY_ONLY,
        encoding="utf-8",
    )
    problems = _verb_problems("packages/paidecho/runner.py", entry, [capability])
    assert all(problem.problem != "missing dry-run verb" for problem in problems)


def test_unpaid_package_needs_no_dry_run_verb(tmp_path: Path) -> None:
    capability = _paid_capability()
    unpaid = replace(capability, paid=False)
    entry = tmp_path / "runner.py"
    entry.write_text(
        RUN_ONLY,
        encoding="utf-8",
    )
    problems = _verb_problems("packages/paidecho/runner.py", entry, [unpaid])
    assert all(problem.problem != "missing dry-run verb" for problem in problems)


# --- the money flags: a plain file capability refuses them; a paid one takes them.


def _args(**flags: object) -> argparse.Namespace:
    base: dict[str, object] = {"dry_run": False, "yes": False, "verify": True}
    base.update(flags)
    return argparse.Namespace(**base)


def test_yes_and_dry_run_are_refused_on_a_plain_file_capability() -> None:
    capability = _paid_capability()
    plain = replace(capability, paid=False)
    for flags in ({"yes": True}, {"dry_run": True}):
        with pytest.raises(FacetError) as refused:
            run_module._require_outward_flags(plain, _args(**flags))
        assert refused.value.code == "invalid_input"
        assert "only for an outward or paid capability" in refused.value.message


def test_yes_and_dry_run_are_accepted_on_a_paid_capability() -> None:
    run_module._require_outward_flags(_paid_capability(), _args(yes=True, dry_run=True))


def test_no_verify_is_accepted_on_a_paid_capability() -> None:
    run_module._require_outward_flags(_paid_capability(), _args(verify=False))


# --- the quote: its shape is checked before anyone reads it.


@pytest.mark.parametrize(
    "quoted",
    [
        {"amount": "0.04", "currency": "USD", "basis": "x"},
        {"amount": True, "currency": "USD", "basis": "x"},
        {"amount": 0.04, "currency": "", "basis": "x"},
        {"amount": 0.04, "currency": "USD", "basis": "   "},
        {"amount": 0.04, "currency": "USD"},
    ],
)
def test_a_malformed_quote_is_a_runner_failure(quoted: dict[str, object], tmp_path: Path) -> None:
    with pytest.raises(FacetError) as refused:
        quote.parse_quote({"quote": quoted}, tmp_path)
    assert refused.value.code == "runner_failed"


def test_a_quote_keeps_its_amount_currency_and_basis(tmp_path: Path) -> None:
    assert quote.parse_quote({"quote": dict(QUOTE)}, tmp_path) == QUOTE


def test_refusing_names_the_quote_and_nothing_else() -> None:
    error = quote.refuse(QUOTE)
    assert error.code == "confirmation_required"
    assert error.details == {"quote": QUOTE}


# --- end to end: the paid package runs, quotes and spends only after a yes.


def test_a_dry_run_quotes_and_writes_no_asset(
    paid_home: Path, piece: Path, tmp_path: Path, call_log: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "out"
    out.mkdir()
    assert main(_render(piece, out, "--dry-run", "--json")) == EXIT_OK
    data = _envelope(capsys)["data"]
    assert data["dry_run"] is True
    assert data["quote"] == QUOTE
    assert "assets" not in data
    assert not (out / "paid.txt").exists()
    assert _calls(call_log) == ["dry-run"]


def test_a_real_run_without_a_yes_off_a_terminal_spends_nothing(
    paid_home: Path, piece: Path, tmp_path: Path, call_log: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "out"
    out.mkdir()
    assert main(_render(piece, out, "--json")) == EXIT_CONFIRMATION_REQUIRED
    error = _envelope(capsys)["error"]
    assert error["code"] == "confirmation_required"
    assert error["details"]["quote"] == QUOTE
    assert "run" not in _calls(call_log)
    assert not (out / "paid.txt").exists()


def test_a_yes_writes_the_file_and_keeps_the_quote(
    paid_home: Path, piece: Path, tmp_path: Path, call_log: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "out"
    out.mkdir()
    assert main(_render(piece, out, "--yes", "--json")) == EXIT_OK
    data = _envelope(capsys)["data"]
    assert data["quote"] == QUOTE
    assert len(data["assets"]) == 1
    assert (out / "paid.txt").read_text(encoding="utf-8") == "We shipped it."
    assert "run" in _calls(call_log)


def test_a_declined_question_at_a_terminal_spends_nothing(
    paid_home: Path,
    piece: Path,
    tmp_path: Path,
    call_log: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    out = tmp_path / "out"
    out.mkdir()
    monkeypatch.setattr(quote.theme, "styled", lambda *_args, **_kwargs: False)
    monkeypatch.setattr(sys, "stdin", _Terminal())
    prompts: list[str] = []
    monkeypatch.setattr("builtins.input", lambda prompt="": prompts.append(str(prompt)) or "n")
    assert main(_render(piece, out)) == EXIT_OK
    shown = capsys.readouterr().out
    assert "quote: 0.04 USD" in shown
    assert "nothing spent" in shown
    assert "nothing sent" not in shown.splitlines()
    assert any("spend this?" in prompt for prompt in prompts)
    assert "run" not in _calls(call_log)
    assert not (out / "paid.txt").exists()


def test_an_invalid_input_is_still_refused_before_any_quote(
    paid_home: Path, tmp_path: Path, call_log: Path
) -> None:
    missing = tmp_path / "missing.toml"
    missing.write_text("[inputs]\n", encoding="utf-8")
    assert main(_render(missing, tmp_path, "--dry-run")) == EXIT_INVALID_INPUT
    assert "dry-run" not in _calls(call_log)
