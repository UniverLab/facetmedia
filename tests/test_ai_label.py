"""The AI label: inherited from records, declared by the piece, withheld on paper.

A source is generated when its own record lists a model, or when any asset
it was made from is generated. A piece may still declare ``ai_generated``
to force every source one way or the other; ``false`` withholds the label
and records that in ``ai_label``.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from facetmedia import probes, record
from facetmedia.cli import main
from facetmedia.contract import FacetError
from facetmedia.post import (
    AI_GENERATED_KEY,
    AI_LABEL_WITHHELD_LINE,
    announce_ai_label,
    piece_ai_generated,
    resolve_sources,
    sources,
)
from tests.conftest import link_python

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "outward-registry"
EXIT_OK = 0
EXIT_INVALID_INPUT = 2
SECRET = "fixture-app-password"
NOTICE = {
    "withheld": True,
    "inherited": True,
    "reason": "piece declares ai_generated = false",
}


@pytest.fixture(autouse=True)
def _stable_gpu_probe(monkeypatch: pytest.MonkeyPatch) -> None:
    """This module performs real pulls and runs; keep their GPU probes local.

    The ``nvidia-smi`` probe keeps process-wide cool-down state after a
    timeout, which later GPU-absence tests would read as "a probe is still
    running". Run this module's flows against a throwaway state object so a
    slow probe here cannot leak into other test modules.
    """
    monkeypatch.setattr(probes, "_NVIDIA_STATE", probes._NvidiaState())


@pytest.fixture(scope="module")
def seed_home(
    tmp_path_factory: pytest.TempPathFactory,
    shared_python: Path,
    request: pytest.FixtureRequest,
) -> Iterator[Path]:
    """One home with bluesky installed, shared by every test in this module."""
    root = tmp_path_factory.mktemp("facet-home-ai-label-seed")
    link_python(root, shared_python)
    previous = {name: os.environ.get(name) for name in ("FACET_HOME", "FACET_REGISTRY")}
    os.environ["FACET_HOME"] = str(root)
    os.environ["FACET_REGISTRY"] = str(FIXTURES)
    try:
        assert main(["pull", "bluesky", "--json"]) == 0
    finally:
        # The seed pull probes for a GPU and leaves the process-wide
        # nvidia-smi cool-down set; clear it so later tests see a machine
        # with no GPU instead of a probe that has not answered yet.
        with probes._NVIDIA_LOCK:
            probes._NVIDIA_STATE.last_timeout = None
            probes._NVIDIA_STATE.in_flight = False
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
    return seed_home


def _record(
    path: Path,
    *,
    models: list[dict[str, object]] | None = None,
    inputs: list[dict[str, str]] | None = None,
) -> None:
    """A minimal record beside ``path``; only models and inputs matter here."""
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
            "models": models if models is not None else [],
            "inputs": inputs if inputs is not None else [],
        },
        "verification": {"status": "passed"},
    }
    path.with_name(f"{path.name}.facet.json").write_text(json.dumps(payload), encoding="utf-8")


def _chain(tmp_path: Path, *, models: list[dict[str, object]] | None) -> dict[str, Path]:
    """clip -> trim -> trim2 -> concat, each record listing its input."""
    made = {}
    clip = tmp_path / "clip.png"
    clip.write_bytes(b"clip")
    _record(clip, models=models)
    made["clip"] = clip
    trim = tmp_path / "trim.png"
    trim.write_bytes(b"trim")
    _record(trim, inputs=[record.input_entry(clip, tmp_path)])
    made["trim"] = trim
    trim2 = tmp_path / "trim2.png"
    trim2.write_bytes(b"trim2")
    _record(trim2, inputs=[record.input_entry(trim, tmp_path)])
    made["trim2"] = trim2
    concat = tmp_path / "concat.png"
    concat.write_bytes(b"concat")
    _record(
        concat,
        inputs=[record.input_entry(trim, tmp_path), record.input_entry(trim2, tmp_path)],
    )
    made["concat"] = concat
    return made


def _envelope(capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    parsed: Any = json.loads(capsys.readouterr().out)
    assert isinstance(parsed, dict)
    return parsed


def _receipt(path: Path) -> dict[str, Any]:
    parsed: Any = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(parsed, dict)
    return parsed


def _piece(tmp_path: Path, media: str, *, ai_generated: bool | None = None) -> Path:
    """A bluesky piece carrying ``media``, optionally declaring the label."""
    head = ""
    if ai_generated is not None:
        head = f"{AI_GENERATED_KEY} = {'true' if ai_generated else 'false'}\n"
    piece = tmp_path / "talk.toml"
    piece.write_text(
        f'{head}[inputs]\ntext = "We shipped it."\nmedia = [{{ image = "{media}" }}]\n',
        encoding="utf-8",
    )
    return piece


# --- the inherited value walks the inputs.


def test_generated_flows_through_trims_into_a_concatenation(tmp_path: Path) -> None:
    """Models at the root mark every edit and the concatenation generated."""
    made = _chain(tmp_path, models=[{"id": "a-model"}])
    carried = sources(tuple(made.values()), {}, piece_dir=tmp_path)
    assert [entry["generated"] for entry in carried] == [True, True, True, True]


def test_a_chain_without_models_anywhere_is_not_generated(tmp_path: Path) -> None:
    """The same chain with no models is not generated."""
    made = _chain(tmp_path, models=None)
    carried = sources(tuple(made.values()), {}, piece_dir=tmp_path)
    assert [entry["generated"] for entry in carried] == [False, False, False, False]


def test_a_missing_input_record_counts_as_not_generated(tmp_path: Path) -> None:
    """An input with no record is not generated, and raises nothing."""
    trim = tmp_path / "trim.png"
    trim.write_bytes(b"trim")
    _record(trim, inputs=[{"id": "sha256:dead", "path": "gone.png"}])
    assert sources((trim,), {}, piece_dir=tmp_path)[0]["generated"] is False


def test_a_corrupt_input_record_counts_as_not_generated(tmp_path: Path) -> None:
    """A record that cannot be read is not generated, and raises nothing."""
    trim = tmp_path / "trim.png"
    trim.write_bytes(b"trim")
    _record(trim, inputs=[{"id": "sha256:dead", "path": "clip.png"}])
    clip = tmp_path / "clip.png"
    clip.write_bytes(b"clip")
    (tmp_path / "clip.png.facet.json").write_text("not json", encoding="utf-8")
    assert sources((trim,), {}, piece_dir=tmp_path)[0]["generated"] is False


def test_a_cycle_ends_without_looping(tmp_path: Path) -> None:
    """Two records naming each other answer not generated instead of looping."""
    first = tmp_path / "first.png"
    first.write_bytes(b"first")
    second = tmp_path / "second.png"
    second.write_bytes(b"second")
    _record(first, inputs=[record.input_entry(second, tmp_path)])
    _record(second, inputs=[record.input_entry(first, tmp_path)])
    carried = sources((first, second), {}, piece_dir=tmp_path)
    assert [entry["generated"] for entry in carried] == [False, False]


def test_an_input_found_by_record_id_after_a_rename_is_generated(tmp_path: Path) -> None:
    """The path may be stale; the record id still finds the renamed asset."""
    clip = tmp_path / "clip.png"
    clip.write_bytes(b"clip")
    _record(clip, models=[{"id": "a-model"}])
    entry = record.input_entry(clip, tmp_path)
    clip.rename(tmp_path / "clip2.png")
    (tmp_path / "clip.png.facet.json").rename(tmp_path / "clip2.png.facet.json")
    trim = tmp_path / "trim.png"
    trim.write_bytes(b"trim")
    _record(trim, inputs=[entry])
    assert sources((trim,), {}, piece_dir=tmp_path)[0]["generated"] is True


# --- the piece declaration overrides the inherited value.


def test_true_marks_a_source_without_a_record_generated(tmp_path: Path) -> None:
    """A file facet never made is still generated when the piece says so."""
    plain = tmp_path / "plain.png"
    plain.write_bytes(b"plain")
    carried, notice = resolve_sources((plain,), {}, piece_dir=tmp_path, ai_generated=True)
    assert carried[0]["generated"] is True
    assert notice is None


def test_a_piece_declaring_true_marks_a_record_less_source_generated(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, facet_home: Path
) -> None:
    """True in the piece sends even a file facet never made as generated."""
    assert piece_ai_generated({AI_GENERATED_KEY: True}) is True
    plain = tmp_path / "plain.png"
    plain.write_bytes(b"plain")
    piece = _piece(tmp_path, "plain.png", ai_generated=True)
    out = tmp_path / "out"
    code = main(["run", "bluesky.send", str(piece), "--out", str(out), "--yes", "--json"])
    assert code == EXIT_OK
    envelope = _envelope(capsys)
    assert "ai_label" not in envelope["data"]
    receipt = _receipt(out / "talk.post.json")
    assert [entry["generated"] for entry in receipt["sources"]] == [True]
    assert "ai_label" not in receipt


def test_false_withholds_an_inherited_generated_value(tmp_path: Path) -> None:
    """The piece saying false sends not generated and records the withheld label."""
    made = _chain(tmp_path, models=[{"id": "a-model"}])
    carried, notice = resolve_sources(
        tuple(made.values()), {}, piece_dir=tmp_path, ai_generated=False
    )
    assert [entry["generated"] for entry in carried] == [False, False, False, False]
    assert notice == NOTICE


def test_false_on_a_clean_chain_records_no_label(tmp_path: Path) -> None:
    """Nothing was withheld when nothing was inherited: no notice, no line, no key."""
    made = _chain(tmp_path, models=None)
    carried, notice = resolve_sources(
        tuple(made.values()), {}, piece_dir=tmp_path, ai_generated=False
    )
    assert [entry["generated"] for entry in carried] == [False, False, False, False]
    assert notice is None
    assert announce_ai_label({}) is None


def test_absent_keeps_the_inherited_value(tmp_path: Path) -> None:
    """Without the key the walk decides, and there is no notice either way."""
    made = _chain(tmp_path, models=[{"id": "a-model"}])
    assert piece_ai_generated({}) is None
    carried, notice = resolve_sources(tuple(made.values()), {}, piece_dir=tmp_path)
    assert [entry["generated"] for entry in carried] == [True, True, True, True]
    assert notice is None


@pytest.mark.parametrize("value", ["yes", 1, 1.5, [], {}])
def test_a_non_boolean_declaration_is_refused(value: object) -> None:
    """Anything but a boolean is refused with the key's name."""
    with pytest.raises(FacetError, match=AI_GENERATED_KEY) as info:
        piece_ai_generated({AI_GENERATED_KEY: value})
    assert info.value.code == "invalid_input"


def test_a_non_boolean_declaration_fails_a_run(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, facet_home: Path
) -> None:
    """The refusal reaches the CLI as exit 2 naming the key."""
    (tmp_path / "card.png").write_bytes(b"pixels")
    piece = tmp_path / "talk.toml"
    piece.write_text(
        f'{AI_GENERATED_KEY} = "yes"\n[inputs]\ntext = "hi"\nmedia = [{{ image = "card.png" }}]\n',
        encoding="utf-8",
    )
    code = main(["run", "bluesky.send", str(piece), "--out", str(tmp_path), "--dry-run", "--json"])
    assert code == EXIT_INVALID_INPUT
    assert AI_GENERATED_KEY in _envelope(capsys)["error"]["message"]


# --- the dry run, the run and the receipt carry the withheld label.


def test_a_dry_run_records_the_withheld_label(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, facet_home: Path
) -> None:
    """The dry-run data carries ``ai_label`` when the piece withholds the label."""
    made = _chain(tmp_path, models=[{"id": "a-model"}])
    piece = _piece(tmp_path, "trim.png", ai_generated=False)
    out = tmp_path / "out"
    out.mkdir()
    code = main(["run", "bluesky.send", str(piece), "--out", str(out), "--dry-run", "--json"])
    assert code == EXIT_OK
    assert _envelope(capsys)["data"]["ai_label"] == NOTICE
    assert list(out.iterdir()) == []
    assert made["clip"].is_file()


def test_a_dry_run_prints_the_withheld_line_once(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, facet_home: Path
) -> None:
    """The terminal dry run prints the one line saying the label was not sent."""
    _chain(tmp_path, models=[{"id": "a-model"}])
    piece = _piece(tmp_path, "trim.png", ai_generated=False)
    code = main(["run", "bluesky.send", str(piece), "--out", str(tmp_path), "--dry-run"])
    assert code == EXIT_OK
    assert capsys.readouterr().out.count(AI_LABEL_WITHHELD_LINE) == 1


def test_a_send_marks_sources_not_generated_and_keeps_the_label(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, facet_home: Path
) -> None:
    """The run sends not generated, the receipt keeps the sources and the label."""
    _chain(tmp_path, models=[{"id": "a-model"}])
    piece = _piece(tmp_path, "trim.png", ai_generated=False)
    out = tmp_path / "out"
    code = main(["run", "bluesky.send", str(piece), "--out", str(out), "--yes", "--json"])
    assert code == EXIT_OK
    envelope = _envelope(capsys)
    assert envelope["data"]["sent"] is True
    assert envelope["data"]["ai_label"] == NOTICE
    receipt = _receipt(out / "talk.post.json")
    assert [entry["generated"] for entry in receipt["sources"]] == [False]
    assert receipt["ai_label"] == NOTICE


def test_a_send_prints_the_withheld_line_once(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, facet_home: Path
) -> None:
    """The terminal send prints the one line saying the label was not sent."""
    _chain(tmp_path, models=[{"id": "a-model"}])
    piece = _piece(tmp_path, "trim.png", ai_generated=False)
    out = tmp_path / "out"
    code = main(["run", "bluesky.send", str(piece), "--out", str(out), "--yes"])
    assert code == EXIT_OK
    assert capsys.readouterr().out.count(AI_LABEL_WITHHELD_LINE) == 1


def test_a_clean_piece_declaring_false_prints_nothing_and_records_nothing(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, facet_home: Path
) -> None:
    """False over a clean chain is silent: no line, no key in data or receipt."""
    _chain(tmp_path, models=None)
    piece = _piece(tmp_path, "trim.png", ai_generated=False)
    out = tmp_path / "out"
    code = main(["run", "bluesky.send", str(piece), "--out", str(out), "--yes", "--json"])
    assert code == EXIT_OK
    envelope = _envelope(capsys)
    assert "ai_label" not in envelope["data"]
    assert "ai_label" not in _receipt(out / "talk.post.json")
    capsys.readouterr()
    code = main(["run", "bluesky.send", str(piece), "--out", str(tmp_path), "--dry-run"])
    assert code == EXIT_OK
    assert AI_LABEL_WITHHELD_LINE not in capsys.readouterr().out
