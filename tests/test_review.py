"""``facet review``: correction marks beside an asset, and the verbs around them.

A mark is the person's correction: where in the asset it points, what it
says, which version it was made on, and which version fixed it. The review
file is a sidecar: it never disturbs ``check``, ``prune``, ``clean`` or
``doctor``.
"""

from __future__ import annotations

import json
import os
import shutil
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from facetmedia import cli as cli_module
from facetmedia import doctor as doctor_module
from facetmedia import preview_folder as folder_module
from facetmedia import prune as prune_module
from facetmedia import record as record_module
from facetmedia import review as review_module
from facetmedia.cli import main
from facetmedia.contract import CONTRACT_VERSION, FacetError
from facetmedia.home import Home
from facetmedia.record import RecordSpec
from facetmedia.registry import load_active_registry
from tests.conftest import link_python

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "registry"
EXIT_INVALID_INPUT = 2
MIN_JSON_EXAMPLES = 3


def _registry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FACET_REGISTRY", str(FIXTURES))


def _envelope(capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    """The single JSON document facet printed on stdout."""
    parsed: Any = json.loads(capsys.readouterr().out)
    assert isinstance(parsed, dict)
    return parsed


def _data(envelope: dict[str, Any]) -> dict[str, Any]:
    assert envelope["ok"] is True
    assert envelope["contract"] == CONTRACT_VERSION
    assert envelope["facet"]
    data = envelope["data"]
    assert isinstance(data, dict)
    return data


def _error(envelope: dict[str, Any]) -> dict[str, Any]:
    assert envelope["ok"] is False
    error: dict[str, Any] = envelope["error"]
    return error


@pytest.fixture(scope="module")
def seed_home(
    tmp_path_factory: pytest.TempPathFactory,
    shared_python: Path,
    request: pytest.FixtureRequest,
) -> Iterator[Path]:
    """One home with echo installed; shared by the check test in this module."""
    root = tmp_path_factory.mktemp("facet-home-seed")
    link_python(root, shared_python)
    previous = {name: os.environ.get(name) for name in ("FACET_HOME", "FACET_REGISTRY")}
    os.environ["FACET_HOME"] = str(root)
    os.environ["FACET_REGISTRY"] = str(FIXTURES)
    try:
        assert main(["pull", "echo", "--json"]) == 0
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
def facet_home(seed_home: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("FACET_HOME", str(seed_home))
    monkeypatch.setenv("FACET_REGISTRY", str(FIXTURES))
    return seed_home


def _spec(
    kind: str,
    properties: dict[str, object] | None = None,
    params: dict[str, object] | None = None,
) -> RecordSpec:
    return RecordSpec(
        name="asset",
        kind=kind,
        mime="application/octet-stream",
        facet="0.1.0b1",
        capability="echo.text",
        package={"name": "echo", "version": "0.1.0", "lock_sha256": "abc"},
        tool={"name": "echo", "version": "0.1.0"},
        params=params or {},
        properties=properties or {},
    )


def _asset(
    directory: Path,
    name: str = "voice.wav",
    kind: str = "audio",
    properties: dict[str, object] | None = None,
    content: bytes = b"voice-bytes",
    params: dict[str, object] | None = None,
) -> Path:
    """An asset with a record; the properties carry duration or size facts."""
    asset = directory / name
    asset.write_bytes(content)
    record_module.write_record(
        asset, record_module.build_record(asset, _spec(kind, properties, params))
    )
    return asset


def _audio(directory: Path) -> Path:
    return _asset(directory, properties={"duration_s": 60.0})


def _image(directory: Path) -> Path:
    return _asset(
        directory, name="photo.png", kind="image", properties={"width": 800, "height": 600}
    )


# --- locators: one form per kind, and the bounds they respect.


def test_add_audio_moment_lists_it_back(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    asset = _audio(tmp_path)
    assert main(["review", "add", str(asset), "--text", "off-key", "--at", "12.4", "--json"]) == 0
    mark = _data(_envelope(capsys))
    assert mark["id"] == "m1"
    assert mark["status"] == "pending"
    assert mark["at"] == {"t_s": 12.4}
    assert mark["text"] == "off-key"
    assert mark["asset_id"] == record_module.read_record(asset)["id"]
    assert "created" in mark
    assert mark["created"].endswith("Z")
    assert "resolved" not in mark

    assert main(["review", str(asset), "--json"]) == 0
    listing = _data(_envelope(capsys))
    assert listing["asset"] == str(asset)
    assert listing["asset_id"] == record_module.read_record(asset)["id"]
    assert [entry["id"] for entry in listing["marks"]] == ["m1"]


def test_add_audio_range_and_video_moment(tmp_path: Path) -> None:
    asset = _audio(tmp_path)
    first = review_module.add_mark(asset, "hiss", {"t_s": 1.0, "end_s": 2.5})
    assert first["id"] == "m1"
    assert first["at"] == {"t_s": 1.0, "end_s": 2.5}
    clip = _asset(tmp_path, name="clip.mp4", kind="video", properties={"duration_s": 10.0})
    mark = review_module.add_mark(clip, "blur", {"t_s": 9.0})
    assert mark["id"] == "m1"
    assert mark["at"] == {"t_s": 9.0}


def test_add_image_point_and_box(tmp_path: Path) -> None:
    asset = _image(tmp_path)
    point = review_module.add_mark(asset, "smudge", {"x": 10, "y": 20})
    assert point["at"] == {"x": 10, "y": 20}
    box = review_module.add_mark(asset, "crop", {"x": 10, "y": 20, "w": 30, "h": 40})
    assert box["id"] == "m2"
    assert box["at"] == {"x": 10, "y": 20, "w": 30, "h": 40}


def test_locator_without_recorded_facts_has_no_bounds(tmp_path: Path) -> None:
    asset = _asset(tmp_path, properties={})
    mark = review_module.add_mark(asset, "late", {"t_s": 10_000.0})
    assert mark["at"] == {"t_s": 10_000.0}
    photo = _asset(tmp_path, name="big.png", kind="image")
    assert review_module.add_mark(photo, "far", {"x": 99_999, "y": 0})["at"] == {
        "x": 99_999,
        "y": 0,
    }


def test_image_size_aliases_bound_the_locator(tmp_path: Path) -> None:
    px = _asset(tmp_path, name="a.png", kind="image", properties={"width_px": 100})
    assert review_module.add_mark(px, "ok", {"x": 100, "y": 0})["id"] == "m1"
    short = _asset(tmp_path, name="b.png", kind="image", properties={"w": 50, "h": 50})
    for locator in ({"x": 51, "y": 0}, {"x": 40, "y": 40, "w": 20, "h": 5}):
        with pytest.raises(FacetError) as exc_info:
            review_module.add_mark(short, "out", locator)
        assert exc_info.value.code == "invalid_input"


# --- refusals: the locator, the text, and the resolve preconditions.


def test_bad_kind_names_the_supported_kinds(tmp_path: Path) -> None:
    asset = _asset(tmp_path, name="note.txt", kind="text")
    with pytest.raises(FacetError) as exc_info:
        review_module.add_mark(asset, "typo", {"t_s": 1.0})
    assert exc_info.value.code == "invalid_input"
    message = exc_info.value.message
    assert "audio" in message
    assert "video" in message
    assert "image" in message


@pytest.mark.parametrize(
    "locator",
    [
        {"t_s": 61.0},
        {"t_s": 59.0, "end_s": 61.0},
        {"t_s": -1.0},
        {"t_s": 5.0, "end_s": 5.0},
        {"t_s": 5.0, "end_s": 4.0},
        {"t_s": "soon"},
        {"t_s": 1.0, "end_s": 2.0, "extra": 0},
        {"t_s": float("nan")},
        {"t_s": float("inf")},
        {"x": 10, "y": 20},
        {"at": 1.0},
        "12.4",
    ],
)
def test_audio_locator_refusals(tmp_path: Path, locator: Any) -> None:
    asset = _audio(tmp_path)
    with pytest.raises(FacetError) as exc_info:
        review_module.add_mark(asset, "bad", locator)
    assert exc_info.value.code == "invalid_input"


@pytest.mark.parametrize(
    "locator",
    [
        {"x": 801, "y": 0},
        {"x": 0, "y": 601},
        {"x": 790, "y": 590, "w": 20, "h": 20},
        {"x": -1, "y": 0},
        {"x": 0, "y": 0, "w": 0, "h": 10},
        {"x": 0, "y": 0, "w": 10},
        {"x": 0},
        {"t_s": 1.0},
        "10,20",
    ],
)
def test_image_locator_refusals(tmp_path: Path, locator: Any) -> None:
    asset = _image(tmp_path)
    with pytest.raises(FacetError) as exc_info:
        review_module.add_mark(asset, "bad", locator)
    assert exc_info.value.code == "invalid_input"


@pytest.mark.parametrize("text", ["", "x" * 2001])
def test_text_length_refusals(tmp_path: Path, text: str) -> None:
    with pytest.raises(FacetError) as exc_info:
        review_module.add_mark(_audio(tmp_path), text, {"t_s": 1.0})
    assert exc_info.value.code == "invalid_input"


def test_add_needs_exactly_one_locator_form(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    asset = _audio(tmp_path)
    assert main(["review", "add", str(asset), "--text", "vague", "--json"]) == EXIT_INVALID_INPUT
    assert _error(_envelope(capsys))["code"] == "invalid_input"
    cmd = ["review", "add", str(asset), "--text", "both", "--at", "1", "--point", "1,2"]
    assert main([*cmd, "--json"]) == EXIT_INVALID_INPUT
    assert _error(_envelope(capsys))["code"] == "invalid_input"
    cmd = ["review", "add", str(asset), "--text", "orphan", "--to", "2"]
    assert main([*cmd, "--json"]) == EXIT_INVALID_INPUT
    assert _error(_envelope(capsys))["code"] == "invalid_input"
    cmd = ["review", "add", str(asset), "--text", "shape", "--point", "1,2,3"]
    assert main([*cmd, "--json"]) == EXIT_INVALID_INPUT
    assert _error(_envelope(capsys))["code"] == "invalid_input"


def test_resolve_refusals(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    asset = _audio(tmp_path)
    fixed = _asset(tmp_path, name="fixed.wav", content=b"fixed-bytes")
    cmd = ["review", "resolve", str(asset), "m9", "--in", str(fixed), "--json"]
    assert main(cmd) == EXIT_INVALID_INPUT
    assert _error(_envelope(capsys))["code"] == "invalid_input"
    assert main(["review", "add", str(asset), "--text", "off", "--at", "1", "--json"]) == 0
    _envelope(capsys)
    cmd = ["review", "resolve", str(asset), "m1", "--in", str(asset), "--json"]
    assert main(cmd) == EXIT_INVALID_INPUT
    assert _error(_envelope(capsys))["code"] == "invalid_input"
    bare = tmp_path / "bare.wav"
    bare.write_bytes(b"no record here")
    cmd = ["review", "resolve", str(asset), "m1", "--in", str(bare), "--json"]
    assert main(cmd) == EXIT_INVALID_INPUT
    assert _error(_envelope(capsys))["code"] == "invalid_input"


def test_resolving_twice_is_refused(tmp_path: Path) -> None:
    asset = _audio(tmp_path)
    fixed = _asset(tmp_path, name="fixed.wav", content=b"fixed-bytes")
    review_module.add_mark(asset, "off", {"t_s": 1.0})
    resolved = review_module.resolve_mark(asset, "m1", fixed, note="re-recorded")
    assert resolved["status"] == "resolved"
    assert resolved["resolved"]["asset_id"] == record_module.read_record(fixed)["id"]
    assert resolved["resolved"]["note"] == "re-recorded"
    assert resolved["resolved"]["at"].endswith("Z")
    with pytest.raises(FacetError) as exc_info:
        review_module.resolve_mark(asset, "m1", fixed)
    assert exc_info.value.code == "invalid_input"


def test_ids_are_never_reused(tmp_path: Path) -> None:
    asset = _audio(tmp_path)
    fixed = _asset(tmp_path, name="fixed.wav", content=b"fixed-bytes")
    review_module.add_mark(asset, "one", {"t_s": 1.0})
    review_module.add_mark(asset, "two", {"t_s": 2.0})
    review_module.resolve_mark(asset, "m1", fixed)
    third = review_module.add_mark(asset, "three", {"t_s": 3.0})
    assert third["id"] == "m3"
    assert [mark["id"] for mark in review_module.list_marks(asset)["marks"]] == [
        "m1",
        "m2",
        "m3",
    ]


def test_open_mark_goes_stale_after_the_asset_changes(tmp_path: Path) -> None:
    asset = _audio(tmp_path)
    review_module.add_mark(asset, "off", {"t_s": 1.0})
    asset.write_bytes(b"a-corrected-take")
    record_module.write_record(
        asset, record_module.build_record(asset, _spec("audio", {"duration_s": 60.0}))
    )
    (listing,) = [review_module.list_marks(asset)]
    (mark,) = listing["marks"]
    assert mark["stale"] is True
    assert listing["asset_id"] == record_module.read_record(asset)["id"]
    assert mark["asset_id"] != listing["asset_id"]


def test_resolved_mark_never_goes_stale(tmp_path: Path) -> None:
    asset = _audio(tmp_path)
    fixed = _asset(tmp_path, name="fixed.wav", content=b"fixed-bytes")
    review_module.add_mark(asset, "off", {"t_s": 1.0})
    review_module.resolve_mark(asset, "m1", fixed)
    asset.write_bytes(b"yet-another-take")
    record_module.write_record(
        asset, record_module.build_record(asset, _spec("audio", {"duration_s": 60.0}))
    )
    (mark,) = review_module.list_marks(asset)["marks"]
    assert mark["status"] == "resolved"
    assert "stale" not in mark


def test_open_filter_and_record_path_and_bare_list(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    asset = _audio(tmp_path)
    fixed = _asset(tmp_path, name="fixed.wav", content=b"fixed-bytes")
    review_module.add_mark(asset, "one", {"t_s": 1.0})
    review_module.add_mark(asset, "two", {"t_s": 2.0})
    review_module.resolve_mark(asset, "m1", fixed)
    assert main(["review", "list", str(asset), "--open", "--json"]) == 0
    assert [entry["id"] for entry in _data(_envelope(capsys))["marks"]] == ["m2"]
    record_path = str(asset) + ".facet.json"
    assert main(["review", "list", record_path, "--json"]) == 0
    assert [entry["id"] for entry in _data(_envelope(capsys))["marks"]] == ["m1", "m2"]
    assert main(["review", record_path, "--open", "--json"]) == 0
    assert [entry["id"] for entry in _data(_envelope(capsys))["marks"]] == ["m2"]


def test_bare_list_spelling_survives_a_leading_json_flag(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``facet --json review <asset>`` lists like ``facet review <asset> --json``."""
    asset = _audio(tmp_path)
    review_module.add_mark(asset, "off", {"t_s": 1.0})
    assert main(["--json", "review", str(asset)]) == 0
    assert [entry["id"] for entry in _data(_envelope(capsys))["marks"]] == ["m1"]


def test_threaded_double_add_keeps_both_marks(tmp_path: Path) -> None:
    asset = _audio(tmp_path)
    barrier = threading.Barrier(2)
    results: list[dict[str, Any]] = []

    def _add(text: str) -> None:
        barrier.wait(timeout=10)
        results.append(review_module.add_mark(asset, text, {"t_s": 1.0}))

    threads = [threading.Thread(target=_add, args=(text,)) for text in ("a", "b")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert sorted(mark["id"] for mark in results) == ["m1", "m2"]
    stored = review_module.list_marks(asset)["marks"]
    assert sorted(mark["id"] for mark in stored) == ["m1", "m2"]
    assert sorted(mark["text"] for mark in stored) == ["a", "b"]


def test_human_output_lists_and_announces(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    asset = _audio(tmp_path)
    assert main(["review", str(asset)]) == 0
    assert capsys.readouterr().out == "no marks\n"
    assert main(["review", "add", str(asset), "--text", "off-key", "--at", "12.4"]) == 0
    out = capsys.readouterr().out
    assert "m1" in out
    assert "pending" in out
    assert "off-key" in out
    assert main(["review", str(asset)]) == 0
    assert "m1" in capsys.readouterr().out


def test_review_takes_no_lock(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    asset = _audio(tmp_path)
    fixed = _asset(tmp_path, name="fixed.wav", content=b"fixed-bytes")

    def _forbidden(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError(f"review must not take the lock: {args}")

    monkeypatch.setattr(cli_module.lock, "hold", _forbidden)
    assert main(["review", str(asset), "--json"]) == 0
    _envelope(capsys)
    assert main(["review", "add", str(asset), "--text", "off", "--at", "1", "--json"]) == 0
    _envelope(capsys)
    code = main(["review", "resolve", str(asset), "m1", "--in", str(fixed), "--json"])
    assert code == 0
    _envelope(capsys)


def test_review_rejects_the_lock_flags(tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["review", str(tmp_path / "voice.wav"), "--no-wait"])
    assert exit_info.value.code == EXIT_INVALID_INPUT


def test_review_file_written_atomically_beside_the_asset(tmp_path: Path) -> None:
    asset = _audio(tmp_path)
    before = record_module.read_record(asset)["id"]
    review_module.add_mark(asset, "off", {"t_s": 1.0})
    sidecar = asset.parent / (asset.name + ".review.json")
    assert sidecar.is_file()
    stored = json.loads(sidecar.read_text(encoding="utf-8"))
    assert stored == {"marks": [review_module.list_marks(asset)["marks"][0]], "review": 1}
    assert record_module.asset_id(asset) == before


# --- the sidecar disturbs nothing: check, prune, clean and doctor ignore it.


def test_check_passes_with_marks_beside_the_asset(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, facet_home: Path
) -> None:
    """``check`` re-verifies the bytes and never trips over the sidecar."""
    assert facet_home.is_dir()
    asset = _asset(
        tmp_path,
        properties={"duration_s": 60.0},
        params={"text": "hello", "repeat": 2},
        content=b"hellohello",
    )
    before = (tmp_path / "voice.wav.facet.json").read_bytes()
    assert main(["review", "add", str(asset), "--text", "flat", "--at", "12.4", "--json"]) == 0
    _data(_envelope(capsys))
    cmd = ["review", "add", str(asset), "--text", "hiss", "--at", "1", "--to", "2", "--json"]
    assert main(cmd) == 0
    _data(_envelope(capsys))
    code = main(["check", str(asset), "--json"])
    data = _data(_envelope(capsys))
    assert code == 0
    assert data["passed"] is True
    assert (tmp_path / "voice.wav.facet.json").read_bytes() == before
    assert (tmp_path / "voice.wav.review.json").is_file()


def test_clean_and_orphans_ignore_the_review_file(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _registry(monkeypatch)
    asset = _audio(tmp_path)
    review_module.add_mark(asset, "off", {"t_s": 1.0})
    assert main(["clean", "--dry-run", "--json"]) == 0
    items = _data(_envelope(capsys))["items"]
    assert isinstance(items, list)
    paths = [str(item["path"]) for item in items if isinstance(item, dict)]
    assert all(".review.json" not in path for path in paths)
    orphans = prune_module.orphans(Home.from_env(), load_active_registry())
    assert all(".review.json" not in str(item.path) for item in orphans)
    assert (asset.parent / (asset.name + ".review.json")).is_file()


def test_doctor_orphans_check_ignores_the_review_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _registry(monkeypatch)
    asset = _audio(tmp_path)
    review_module.add_mark(asset, "off", {"t_s": 1.0})
    check = doctor_module._orphans_check(Home.from_env())
    assert ".review.json" not in check.detail
    assert (asset.parent / (asset.name + ".review.json")).is_file()


def test_preview_folder_skips_the_review_file(tmp_path: Path) -> None:
    asset = _audio(tmp_path)
    review_module.add_mark(asset, "off", {"t_s": 1.0})
    assert folder_module._recorded(tmp_path) == [asset]


def test_skill_corrections() -> None:
    root = Path(__file__).resolve().parents[1]
    topic = (root / "src" / "facetmedia" / "skill" / "topics" / "corrections.md").read_text(
        encoding="utf-8"
    )
    assert "## Corrections" in topic
    for command in (
        "facet review <asset> --open --json",
        "facet review add",
        "facet review resolve",
        "--in <new-asset>",
    ):
        assert command in topic
    lowered = topic.lower()
    for word in ("pronunciation", "quality", "guarantee"):
        assert word not in lowered
    skill = (root / "src" / "facetmedia" / "skill" / "SKILL.md").read_text(encoding="utf-8")
    assert "corrections" in skill


def test_review_docs() -> None:
    root = Path(__file__).resolve().parents[1]
    index = (root / "docs" / "index.md").read_text(encoding="utf-8")
    assert "[Review marks](review.md)" in index
    page = (root / "docs" / "review.md").read_text(encoding="utf-8")
    assert page.count("--json") >= MIN_JSON_EXAMPLES
    for flag in ("--open", "--at", "--to", "--point", "--box", "--in"):
        assert flag in page
    assert "stays on the machine" in page
    assert "mark control" in page
    assert "registry viewers" in page
    lowered = page.lower()
    assert "decision" not in lowered
    assert "design note" not in lowered


def test_mark_status_cycle(tmp_path: Path) -> None:
    asset = _audio(tmp_path)
    mark = review_module.add_mark(asset, "flat", {"t_s": 1.0}, author="sam")
    assert mark["status"] == "pending"
    assert mark["author"] == "sam"
    assert mark["created"].endswith("Z")
    assert review_module.add_mark(asset, "hiss", {"t_s": 2.0})["author"] == "person"
    assert [entry["id"] for entry in review_module.pending_marks(asset)] == ["m1", "m2"]
    observed = review_module.set_mark_status(asset, "m1", "observed", note="needs warmth")
    assert observed["status"] == "observed"
    assert observed["note"] == "needs warmth"
    assert observed["updated"].endswith("Z")
    stored = json.loads((tmp_path / "voice.wav.review.json").read_text(encoding="utf-8"))
    assert stored["marks"][0]["status"] == "observed"
    assert stored["marks"][0]["note"] == "needs warmth"
    approved = review_module.set_mark_status(asset, "m1", "approved")
    assert approved["status"] == "approved"
    assert "note" not in approved
    assert [entry["id"] for entry in review_module.pending_marks(asset)] == ["m2"]
    assert [entry["status"] for entry in review_module.list_marks(asset)["marks"]] == [
        "approved",
        "pending",
    ]


def test_mark_unknown_piece_fails(tmp_path: Path) -> None:
    bare = tmp_path / "ghost.wav"
    bare.write_bytes(b"no record here")
    with pytest.raises(FacetError) as exc_info:
        review_module.add_mark(bare, "off", {"t_s": 1.0})
    assert exc_info.value.code == "invalid_input"
    asset = _audio(tmp_path)
    review_module.add_mark(asset, "off", {"t_s": 1.0})
    with pytest.raises(FacetError) as exc_info:
        review_module.set_mark_status(bare, "m1", "approved")
    assert exc_info.value.code == "invalid_input"
    with pytest.raises(FacetError) as exc_info:
        review_module.set_mark_status(asset, "m9", "approved")
    assert exc_info.value.code == "invalid_input"


def test_mark_bad_status_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    asset = _audio(tmp_path)
    review_module.add_mark(asset, "off", {"t_s": 1.0})
    with pytest.raises(FacetError) as exc_info:
        review_module.set_mark_status(asset, "m1", "ok")
    assert exc_info.value.code == "invalid_input"
    with pytest.raises(FacetError) as exc_info:
        review_module.set_mark_status(asset, "m1", "observed")
    assert exc_info.value.code == "invalid_input"
    with pytest.raises(FacetError) as exc_info:
        review_module.set_mark_status(asset, "m1", "observed", note="")
    assert exc_info.value.code == "invalid_input"
    cmd = ["review", "status", str(asset), "m1", "ok", "--json"]
    assert main(cmd) == EXIT_INVALID_INPUT
    assert _error(_envelope(capsys))["code"] == "invalid_input"
    cmd = ["review", "status", str(asset), "m1", "observed", "--json"]
    assert main(cmd) == EXIT_INVALID_INPUT
    assert _error(_envelope(capsys))["code"] == "invalid_input"
    cmd = ["review", "status", str(asset), "m1", "observed", "--note", "thin", "--json"]
    assert main(cmd) == 0
    assert _data(_envelope(capsys))["status"] == "observed"


def test_review_states_stay_open_until_resolved(tmp_path: Path) -> None:
    asset = _audio(tmp_path)
    fixed = _asset(tmp_path, name="fixed.wav", content=b"fixed-bytes")
    review_module.add_mark(asset, "one", {"t_s": 1.0})
    review_module.add_mark(asset, "two", {"t_s": 2.0})
    review_module.set_mark_status(asset, "m1", "observed", note="hiss")
    review_module.set_mark_status(asset, "m2", "approved")
    assert [m["id"] for m in review_module.list_marks(asset, open_only=True)["marks"]] == [
        "m1",
        "m2",
    ]
    review_module.resolve_mark(asset, "m1", fixed)
    assert [m["id"] for m in review_module.list_marks(asset, open_only=True)["marks"]] == ["m2"]
    with pytest.raises(FacetError) as exc_info:
        review_module.set_mark_status(asset, "m1", "pending")
    assert exc_info.value.code == "invalid_input"
    with pytest.raises(FacetError) as exc_info:
        review_module.add_mark(asset, "bad", {"t_s": 1.0}, author="")
    assert exc_info.value.code == "invalid_input"
    with pytest.raises(FacetError) as exc_info:
        review_module.set_mark_status(asset, "m2", "approved", author="x" * 201)
    assert exc_info.value.code == "invalid_input"


def test_observed_mark_goes_stale_after_the_asset_changes(tmp_path: Path) -> None:
    asset = _audio(tmp_path)
    review_module.add_mark(asset, "off", {"t_s": 1.0})
    review_module.set_mark_status(asset, "m1", "observed", note="hiss")
    asset.write_bytes(b"a-corrected-take")
    record_module.write_record(
        asset, record_module.build_record(asset, _spec("audio", {"duration_s": 60.0}))
    )
    (mark,) = review_module.list_marks(asset)["marks"]
    assert mark["status"] == "observed"
    assert mark["stale"] is True
