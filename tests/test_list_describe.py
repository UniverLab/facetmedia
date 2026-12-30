"""``facet list`` and ``facet describe``: the whole discovery surface."""

from __future__ import annotations

import json
import shutil
import tomllib
from pathlib import Path
from typing import Any

import pytest

from facetmedia import installed, introspect, licenses
from facetmedia import schema as schema_module
from facetmedia.cli import main
from facetmedia.home import Home
from facetmedia.registry import load_registry
from facetmedia.registry_types import Capability, Field
from tests.conftest import link_tree, make_sparse

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "registry"
GOLDEN = Path(__file__).resolve().parent / "golden" / "discover"
EXIT_INVALID_INPUT = 2
EXIT_USAGE = 2
FIXTURE_CAPABILITY_COUNT = 3
TERMSY_MODEL_BYTES = 21


def _registry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FACET_REGISTRY", str(FIXTURES))


def _available_counts() -> dict[str, int]:
    """The counts ``data.available`` must report for the fixture snapshot."""
    registry = load_registry(FIXTURES)
    return {
        "packages": len(registry.packages),
        "capabilities": sum(len(package.capabilities) for package in registry.packages.values()),
        "facets": len({package.facet for package in registry.packages.values()}),
    }


def _data(capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    """The ``data`` of the single JSON document facet printed on stdout."""
    envelope: Any = json.loads(capsys.readouterr().out)
    assert isinstance(envelope, dict)
    assert envelope["ok"] is True
    data = envelope["data"]
    assert isinstance(data, dict)
    return data


def test_list_available_matches_golden(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _registry(monkeypatch)
    assert main(["list", "--available", "--json"]) == 0
    data = _data(capsys)
    data["registry"]["path"] = "<path>"
    golden: Any = json.loads((GOLDEN / "list-available.json").read_text(encoding="utf-8"))
    assert data == golden


def test_describe_echo_text_matches_golden(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _registry(monkeypatch)
    assert main(["describe", "echo.text", "--json"]) == 0
    golden: Any = json.loads((GOLDEN / "echo-text.json").read_text(encoding="utf-8"))
    assert _data(capsys) == golden


def test_list_and_describe_report_vram_gb(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _registry(monkeypatch)
    assert main(["list", "--available", "--json"]) == 0
    for row in _data(capsys)["packages"]:
        assert row["vram_gb"] == 0.0
    assert main(["describe", "echo.text", "--json"]) == 0
    assert _data(capsys)["requirements"]["vram_gb"] == 0.0


def test_available_list_omits_ahead_package_and_announces_upgrade(
    ahead_registry: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FACET_REGISTRY", str(ahead_registry))
    assert main(["list", "--available"]) == 0
    output = capsys.readouterr().out
    assert "  ahead  " not in output
    assert output.count("skipped ahead: needs facet >=9; run uv tool upgrade facetmedia") == 1


def test_available_list_json_omits_skipped_package_without_new_envelope_key(
    ahead_registry: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FACET_REGISTRY", str(ahead_registry))
    assert main(["list", "--available", "--json"]) == 0
    envelope = json.loads(capsys.readouterr().out)
    assert {row["name"] for row in envelope["data"]["packages"]} == {
        "echo",
        "future",
        "termsy",
    }
    assert "skipped" not in envelope["data"]


def test_the_future_fixture_is_compatible(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _registry(monkeypatch)
    assert main(["list", "--available", "--json"]) == 0
    rows = _data(capsys)["packages"]
    by_name = {row["name"]: row for row in rows}
    assert by_name["future"]["compatible"] is True
    assert by_name["echo"]["compatible"] is True
    assert by_name["termsy"]["compatible"] is True


def test_default_list_is_installed_only(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _registry(monkeypatch)
    assert main(["list", "--json"]) == 0
    data = _data(capsys)
    assert data["packages"] == []
    assert data["registry"] == {"path": str(FIXTURES)}


def test_human_list_available_is_grouped_by_facet(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _registry(monkeypatch)
    assert main(["list", "--available"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "text:",
        "  echo  light  0.1.0",
        "    echo.text  text  Echo text back, repeated.",
        "  future  cpu-heavy  0.1.0",
        "    future.thing  text  A capability from the future.",
        "  termsy  cpu-heavy  0.1.0",
        "    termsy.make  text  Make one termsy asset.",
    ]


def test_fake_installed_echo_is_listed_alone(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _registry(monkeypatch)
    echo = load_registry(FIXTURES).package("echo")
    assert echo is not None
    env_dir = Home.peek_env().env_dir(echo.name, echo.version)
    env_dir.mkdir(parents=True)
    (env_dir / ".complete").write_text(echo.lock_sha256, encoding="utf-8")
    payload = env_dir / "payload.bin"
    payload.write_bytes(b"1234567")

    assert main(["list", "--json"]) == 0
    data = _data(capsys)
    rows = data["packages"]
    assert [row["name"] for row in rows] == ["echo"]
    assert rows[0]["installed"] is True
    assert rows[0]["installed_version"] == "0.1.0"
    assert rows[0]["update_available"] is False
    assert data["available"] == _available_counts()
    # env_bytes is tree_bytes(<env>): the 64-byte .complete marker plus the
    # 7-byte payload file.
    assert rows[0]["env_bytes"] == len(echo.lock_sha256) + 7

    assert main(["list"]) == 0
    assert capsys.readouterr().out == (
        "text:\n  echo  light  0.1.0  installed 0.1.0\n"
        "    echo.text  text  Echo text back, repeated.\n"
    )


def test_older_recorded_install_stays_listed(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _registry(monkeypatch)
    installed.record(Home.peek_env(), "echo", "0.0.9")

    assert main(["list", "--json"]) == 0
    rows = _data(capsys)["packages"]
    assert [row["name"] for row in rows] == ["echo"]
    assert rows[0]["installed"] is False
    assert rows[0]["installed_version"] == "0.0.9"
    assert rows[0]["update_available"] is True

    assert main(["list"]) == 0
    assert capsys.readouterr().out == (
        "text:\n  echo  light  0.1.0  installed 0.0.9  update: 0.0.9 → 0.1.0\n"
        "    echo.text  text  Echo text back, repeated.\n"
    )


def test_never_installed_stays_unlisted(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _registry(monkeypatch)
    assert main(["list", "--json"]) == 0
    assert _data(capsys)["packages"] == []


def test_forgotten_install_is_unlisted(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _registry(monkeypatch)
    installed.record(Home.peek_env(), "echo", "0.0.9")
    installed.forget(Home.peek_env(), "echo")

    assert main(["list", "--json"]) == 0
    assert _data(capsys)["packages"] == []


def test_list_text_says_nothing_is_installed(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _registry(monkeypatch)
    assert main(["list"]) == 0
    assert capsys.readouterr().out == (
        "no packages installed; `facet list --available` shows the registry's\n"
    )
    assert main(["list", "--facet", "text"]) == 0
    assert capsys.readouterr().out == (
        "no text packages installed; `facet list --available --facet text` shows the registry's\n"
    )
    assert main(["list", "--json"]) == 0
    data = _data(capsys)
    assert data["packages"] == []
    assert data["available"] == _available_counts()


@pytest.mark.parametrize(
    "argv",
    [
        ["list", "--no-wait"],
        ["describe", "echo.text", "--no-wait"],
        ["skill", "--no-wait"],
    ],
    ids=" ".join,
)
def test_lock_flags_are_rejected(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(argv)
    assert exit_info.value.code == EXIT_USAGE


def test_list_facet_filter_keeps_one_facet(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _registry(monkeypatch)
    assert main(["list", "--available", "--facet", "text", "--json"]) == 0
    rows = _data(capsys)["packages"]
    assert [row["name"] for row in rows] == ["echo", "future", "termsy"]
    assert {row["facet"] for row in rows} == {"text"}
    assert {row["weight"] for row in rows} == {"light", "cpu-heavy"}
    assert main(["list", "--available", "--facet", "voice", "--json"]) == 0
    assert _data(capsys)["packages"] == []
    assert main(["list", "--available", "--facet", "voice"]) == 0
    assert capsys.readouterr().out == ""


def test_describe_carries_facet_weight_and_skill(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _registry(monkeypatch)
    assert main(["describe", "echo.text", "--json"]) == 0
    data = _data(capsys)
    assert data["facet"] == "text"
    assert data["weight"] == "light"
    assert data["skill"] == "facet skill echo"
    assert main(["describe", "termsy.make", "--json"]) == 0
    data = _data(capsys)
    assert (data["facet"], data["weight"]) == ("text", "cpu-heavy")
    assert data["skill"] == "facet skill termsy"


def test_describe_reports_verify_uses_server(monkeypatch: pytest.MonkeyPatch) -> None:
    """The describe payload shows the capability's ``verify_uses_server`` flag."""
    _registry(monkeypatch)
    assert introspect.describe_data("echo.text")["verify_uses_server"] is False


def test_unknown_capability_is_invalid_input(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _registry(monkeypatch)
    assert main(["describe", "nope.nothing", "--json"]) == EXIT_INVALID_INPUT
    envelope: Any = json.loads(capsys.readouterr().out)
    assert envelope["ok"] is False
    assert envelope["error"]["code"] == "invalid_input"
    assert "echo.text" in envelope["error"]["details"]["known"]


def test_package_name_is_invalid_input_listing_capabilities(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _registry(monkeypatch)
    assert main(["describe", "echo", "--json"]) == EXIT_INVALID_INPUT
    envelope: Any = json.loads(capsys.readouterr().out)
    assert envelope["ok"] is False
    assert envelope["error"]["code"] == "invalid_input"
    assert "echo is a package" in envelope["error"]["message"]
    assert envelope["error"]["details"]["capabilities"] == ["echo.text"]


def test_every_piece_example_validates(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _registry(monkeypatch)
    registry = load_registry(FIXTURES)
    checked = 0
    for package in registry.packages.values():
        for capability in package.capabilities:
            example = introspect.describe_data(capability.id)["piece_example"]
            assert isinstance(example, str)
            piece: Any = tomllib.loads(example)
            schema_module.validate(capability, piece["inputs"], tmp_path)
            checked += 1
    assert checked == FIXTURE_CAPABILITY_COUNT


def test_list_reports_the_recorded_snapshot_identity(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, session_registry: Path
) -> None:
    """Without ``FACET_REGISTRY`` the snapshot's commit and ref are reported."""
    home = Home.peek_env()
    link_tree(session_registry, home.registry_dir("abc123"))
    home.state_file("registry.json").parent.mkdir(parents=True, exist_ok=True)
    home.state_file("registry.json").write_text(
        json.dumps({"commit": "abc123", "ref": "main"}), encoding="utf-8"
    )
    monkeypatch.delenv("FACET_REGISTRY", raising=False)

    assert main(["list", "--json"]) == 0
    data = _data(capsys)
    assert data["registry"] == {"commit": "abc123", "ref": "main"}
    assert data["packages"] == []


def test_describe_termsy_reports_models_licences_and_download(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The describe payload's model rows: licence state, download, tools."""
    _registry(monkeypatch)
    assert main(["describe", "termsy.make", "--json"]) == 0
    data = _data(capsys)
    assert data["installed"] is False
    assert data["download_bytes"] == TERMSY_MODEL_BYTES
    assert data["piece_example"] == "[inputs]\n"
    assert data["licenses"] == {
        "tools": [{"subject": "termsy", "spdx": "CC-BY-NC-4.0"}],
        "models": [
            {
                "id": "termsy-weights",
                "spdx": "CC-BY-NC-4.0",
                "commercial_use": False,
                "commercial_cap": "",
                "requires_acceptance": True,
                "accepted": False,
            }
        ],
    }

    assert licenses.accept("termsy-weights", assume_yes=True) is not None
    capsys.readouterr()
    assert main(["describe", "termsy.make", "--json"]) == 0
    assert _data(capsys)["licenses"]["models"][0]["accepted"] is True

    model_file = Home.peek_env().models_dir / "direct" / "termsy-weights" / "termsy.bin"
    model_file.parent.mkdir(parents=True)
    make_sparse(model_file, TERMSY_MODEL_BYTES)
    assert main(["describe", "termsy.make", "--json"]) == 0
    assert _data(capsys)["download_bytes"] == 0
    assert main(["list", "--available", "--json"]) == 0
    row = next(row for row in _data(capsys)["packages"] if row["name"] == "termsy")
    assert row["models_bytes"] == TERMSY_MODEL_BYTES
    assert row["env_bytes"] == 0


def test_piece_example_covers_every_field_kind(tmp_path: Path) -> None:
    """Each type gets a schema-valid value: enum default, min, false, [], path."""
    capability = Capability(
        id="demo.every",
        package="demo",
        summary="Every field kind.",
        kind="text",
        inputs=(
            Field(name="mode", type="enum", required=True, values=("fast", "slow")),
            Field(name="kind", type="enum", default="b", values=("a", "b")),
            Field(name="gain", type="number", required=True, min=0.5),
            Field(name="loud", type="boolean", default=True),
            Field(name="count", type="integer", required=True, min=2.0),
            Field(name="width", type="integer", required=True, min=1.0, multiple_of=64),
            Field(name="src", type="path", required=True),
            Field(name="offset", type="number", required=True, max=-1.0),
            Field(name="untouched", type="string"),
            Field(
                name="takes",
                type="array",
                required=True,
                min_items=2,
                items=(Field(name="label", type="string", required=True),),
            ),
        ),
    )
    example = introspect._piece_example(capability)
    assert example == (
        "[inputs]\n"
        'mode = "fast"\n'
        'kind = "b"\n'
        "gain = 0.5\n"
        "loud = false\n"
        "count = 2\n"
        "width = 64\n"
        'src = "."\n'
        "offset = -1.0\n"
        "[[inputs.takes]]\n"
        'label = "text"\n'
        "[[inputs.takes]]\n"
        'label = "text"\n'
    )
    piece: Any = tomllib.loads(example)
    schema_module.validate(capability, piece["inputs"], tmp_path)


def test_piece_example_string_pattern_avoids_a_refused_word(tmp_path: Path) -> None:
    """comfy.edit's bug: a prompt that refuses "text" gets a value that validates."""
    capability = Capability(
        id="comfy.edit",
        package="comfy",
        summary="Edit an image.",
        kind="image",
        inputs=(
            Field(
                name="prompt",
                type="string",
                required=True,
                pattern="^(?!text$).+$",
            ),
        ),
    )
    example = introspect._piece_example(capability)
    assert 'prompt = "example"' in example
    assert '"text"' not in example
    piece: Any = tomllib.loads(example)
    schema_module.validate(capability, piece["inputs"], tmp_path)


def test_piece_example_pattern_on_an_array_item_is_respected() -> None:
    capability = Capability(
        id="comfy.batch",
        package="comfy",
        summary="Edit several images.",
        kind="image",
        inputs=(
            Field(
                name="shots",
                type="array",
                required=True,
                min_items=1,
                items=(
                    Field(name="prompt", type="string", required=True, pattern="^(?!text$).+$"),
                ),
            ),
        ),
    )
    example = introspect._piece_example(capability)
    assert 'prompt = "example"' in example
    assert '"text"' not in example


def test_piece_example_without_a_derivable_pattern_value_sets_this() -> None:
    capability = Capability(
        id="demo.code",
        package="demo",
        summary="A code.",
        kind="text",
        inputs=(Field(name="prompt", type="string", required=True, pattern="^z+$"),),
    )
    assert introspect._piece_example(capability) == "[inputs]\n# set this: prompt\n"


def _registry_copy_with_an_example(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, session_registry: Path
) -> Path:
    """A registry copy, so a test adds an example without touching the fixtures.

    Linked: the caller only adds brand-new files, never edits existing ones.
    """
    target = link_tree(session_registry, tmp_path / "registry")
    monkeypatch.setenv("FACET_REGISTRY", str(target))
    return target


def test_describe_shows_the_bundled_example_and_its_path(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    session_registry: Path,
) -> None:
    target = _registry_copy_with_an_example(monkeypatch, tmp_path, session_registry)
    examples = target / "packages" / "echo" / "examples"
    examples.mkdir()
    (examples / "demo.toml").write_text(
        'capability = "echo.text"\n[inputs]\ntext = "hi"\nrepeat = 2\n', encoding="utf-8"
    )
    assert main(["describe", "echo.text", "--json"]) == 0
    data = _data(capsys)
    assert data["piece_example"] == '[inputs]\ntext = "hi"\nrepeat = 2\n'
    assert data["example_path"] == "examples/demo.toml"

    assert main(["describe", "termsy.make", "--json"]) == 0
    data = _data(capsys)
    assert data["piece_example"] == "[inputs]\n"
    assert data["example_path"] is None


GATED_MODEL_TOML = """
[[models]]
id = "gated-weights"
spdx = "CC-BY-NC-4.0"
commercial_use = false
requires_acceptance = true
terms_url = "https://example.invalid/gated-weights"
url = "file://tests/fixtures/models/termsy.bin"
sha256 = "85a73737b5d85eaba43e73ba33ceade28de49f1f4f7573377f02d58408f715c7"
bytes = 21
path = "gated-weights/termsy.bin"
"""

VOX_CAPABILITY_TOML = """
[capabilities.vox]
summary = "Echo with the selected model."
kind = "text"

[capabilities.vox.inputs.model]
type = "enum"
values = ["gated-weights"]
required = true
description = "The model to use."

[capabilities.vox.preview]
viewer = "generic"
"""

EMPTY_CAPABILITY_TOML = """
[capabilities.cap]
summary = "Make one termsy asset without a model."
kind = "text"
models = []

[capabilities.cap.preview]
viewer = "generic"
"""


def _copied_registry(tmp_path: Path) -> Path:
    registry = tmp_path / "registry"
    shutil.copytree(FIXTURES, registry)
    return registry


def test_describe_capability_with_empty_models_lists_no_licence(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A capability declaring ``models = []`` has no model licence to accept."""
    registry = _copied_registry(tmp_path)
    manifest = registry / "packages" / "termsy" / "package.toml"
    with manifest.open("a", encoding="utf-8") as handle:
        handle.write(EMPTY_CAPABILITY_TOML)
    monkeypatch.setenv("FACET_REGISTRY", str(registry))

    assert main(["describe", "termsy.cap", "--json"]) == 0
    assert _data(capsys)["licenses"]["models"] == []


def test_describe_capability_with_model_input_lists_package_models(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A capability with a ``model`` input lists the package's gated models."""
    registry = _copied_registry(tmp_path)
    manifest = registry / "packages" / "echo" / "package.toml"
    with manifest.open("a", encoding="utf-8") as handle:
        handle.write(GATED_MODEL_TOML + VOX_CAPABILITY_TOML)
    monkeypatch.setenv("FACET_REGISTRY", str(registry))

    assert main(["describe", "echo.vox", "--json"]) == 0
    models = _data(capsys)["licenses"]["models"]
    assert [row["id"] for row in models] == ["gated-weights"]
    assert models[0]["requires_acceptance"] is True


FACET_INDEX = """version = 1

[facets.text]
label = "Text"

[facets.text.i18n.es]
label = "Texto"

[[packages]]
name = "echo"

[[packages]]
name = "termsy"

[[packages]]
name = "future"
"""

SPANISH_SUMMARY = """
[capabilities.text.i18n.es]
summary = "Repite el texto."
"""


def test_list_available_reports_declared_facet_labels(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """``data.facets`` carries each declared label and its i18n, no more."""
    registry = _copied_registry(tmp_path)
    (registry / "index.toml").write_text(FACET_INDEX, encoding="utf-8")
    monkeypatch.setenv("FACET_REGISTRY", str(registry))

    assert main(["list", "--available", "--json"]) == 0
    assert _data(capsys)["facets"] == {
        "text": {"label": "Text", "i18n": {"es": {"label": "Texto"}}}
    }


def test_list_available_has_no_facets_key_without_declarations(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _registry(monkeypatch)
    assert main(["list", "--available", "--json"]) == 0
    assert "facets" not in _data(capsys)


def test_list_installed_does_not_report_facet_labels(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The plain list is install state; declared labels ride ``--available``."""
    registry = _copied_registry(tmp_path)
    (registry / "index.toml").write_text(FACET_INDEX, encoding="utf-8")
    monkeypatch.setenv("FACET_REGISTRY", str(registry))

    assert main(["list", "--json"]) == 0
    assert "facets" not in _data(capsys)


def test_describe_reports_capability_i18n_summaries(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    registry = _copied_registry(tmp_path)
    manifest = registry / "packages" / "echo" / "package.toml"
    with manifest.open("a", encoding="utf-8") as handle:
        handle.write(SPANISH_SUMMARY)
    monkeypatch.setenv("FACET_REGISTRY", str(registry))

    assert main(["describe", "echo.text", "--json"]) == 0
    data = _data(capsys)
    assert data["summary"] == "Echo text back, repeated."
    assert data["i18n"] == {"es": {"summary": "Repite el texto."}}


def test_describe_without_i18n_reports_empty_object(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _registry(monkeypatch)
    assert main(["describe", "echo.text", "--json"]) == 0
    assert _data(capsys)["i18n"] == {}


SIZE_MULTIPLE = 64
SIZE_INPUT = f"""
[capabilities.text.inputs.size]
type = "integer"
multiple_of = {SIZE_MULTIPLE}
"""


def test_describe_reports_multiple_of(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    registry = _copied_registry(tmp_path)
    manifest = registry / "packages" / "echo" / "package.toml"
    with manifest.open("a", encoding="utf-8") as handle:
        handle.write(SIZE_INPUT)
    monkeypatch.setenv("FACET_REGISTRY", str(registry))

    assert main(["describe", "echo.text", "--json"]) == 0
    assert _data(capsys)["inputs"]["properties"]["size"]["multiple_of"] == SIZE_MULTIPLE


def test_piece_example_scalar_arrays_nested_arrays_and_objects(tmp_path: Path) -> None:
    """Scalar-item arrays render inline, and object fields become ``[inputs.name]`` tables."""
    capability = Capability(
        id="cad.draw",
        package="cad",
        summary="Draw shapes.",
        kind="cad",
        inputs=(
            Field(
                name="origin",
                type="array",
                required=True,
                min_items=2,
                max_items=2,
                item=Field(name="", type="number"),
            ),
            Field(
                name="window",
                type="array",
                default=[0, 0, 10, 10],
                item=Field(name="", type="integer"),
            ),
            Field(
                name="geo",
                type="object",
                required=True,
                fields=(
                    Field(name="lat", type="number", required=True),
                    Field(name="lon", type="number", default=1.5),
                    Field(
                        name="layers",
                        type="array",
                        required=True,
                        item=Field(name="", type="string"),
                    ),
                ),
            ),
            Field(
                name="entities",
                type="array",
                required=True,
                min_items=1,
                items=(
                    Field(name="label", type="string", required=True),
                    Field(
                        name="layers",
                        type="array",
                        required=True,
                        item=Field(name="", type="string"),
                    ),
                ),
            ),
        ),
    )
    example = introspect._piece_example(capability)
    assert example == (
        "[inputs]\n"
        "origin = [0, 0]\n"
        "window = [0, 0, 10, 10]\n"
        "[inputs.geo]\n"
        "lat = 0\n"
        "lon = 1.5\n"
        'layers = ["text"]\n'
        "[[inputs.entities]]\n"
        'label = "text"\n'
        'layers = ["text"]\n'
    )
    piece: Any = tomllib.loads(example)
    schema_module.validate(capability, piece["inputs"], tmp_path)


def test_piece_example_unsolvable_scalar_array_pattern_comments_out() -> None:
    capability = Capability(
        id="demo.arr",
        package="demo",
        summary="Patterned array.",
        kind="text",
        inputs=(
            Field(
                name="codes",
                type="array",
                required=True,
                item=Field(name="", type="string", pattern="^z+$"),
            ),
        ),
    )
    assert introspect._piece_example(capability) == "[inputs]\n# set this: codes\n"


def _experimental_registry(tmp_path: Path, *, index_only: bool) -> Path:
    """The fixture registry with echo marked experimental in the index and manifest."""
    root = tmp_path / "exp-registry"
    shutil.copytree(FIXTURES, root)
    if not index_only:
        manifest = root / "packages" / "echo" / "package.toml"
        manifest.write_text(
            "experimental = true\n" + manifest.read_text(encoding="utf-8"), encoding="utf-8"
        )
    index = root / "index.toml"
    index.write_text(
        index.read_text(encoding="utf-8").replace(
            'name = "echo"\n', 'name = "echo"\nexperimental = true\n'
        ),
        encoding="utf-8",
    )
    return root


def test_experimental_list_row_in_json(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FACET_REGISTRY", str(_experimental_registry(tmp_path, index_only=False)))
    assert main(["list", "--available", "--json"]) == 0
    rows = {row["name"]: row for row in _data(capsys)["packages"]}
    assert rows["echo"]["experimental"] is True
    assert "experimental" not in rows["termsy"]
    assert "experimental" not in rows["future"]


def test_experimental_list_line_in_text(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FACET_REGISTRY", str(_experimental_registry(tmp_path, index_only=False)))
    assert main(["list", "--available"]) == 0
    assert "  echo  light  0.1.0  experimental\n" in capsys.readouterr().out


def test_experimental_index_entry_alone_marks_the_list_row(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FACET_REGISTRY", str(_experimental_registry(tmp_path, index_only=True)))
    assert main(["list", "--available", "--json"]) == 0
    rows = {row["name"]: row for row in _data(capsys)["packages"]}
    assert rows["echo"]["experimental"] is True


def test_experimental_describe_in_json_and_text(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FACET_REGISTRY", str(_experimental_registry(tmp_path, index_only=False)))
    assert main(["describe", "echo.text", "--json"]) == 0
    assert _data(capsys)["experimental"] is True
    assert main(["describe", "echo.text"]) == 0
    assert "experimental:" in capsys.readouterr().out
