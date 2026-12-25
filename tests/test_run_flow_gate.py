"""The run gate with a per-flow model mapping: free flows pass, locked refuse.

A capability whose flows use different models gates only the models of
the flow the piece chose (or of the input's default when the piece omits
it). Without the mapping the gate would refuse the free flow for a capped
model it never uses; with it the free flow passes and the locked flow
still refuses with `license_not_accepted` (exit 4).
"""

from __future__ import annotations

import json
from argparse import Namespace
from dataclasses import replace
from pathlib import Path

import pytest

from facetmedia import licenses, locked
from facetmedia import run as run_module
from facetmedia.contract import EXIT_CODES, FacetError
from facetmedia.home import Home
from facetmedia.registry_types import (
    Capability,
    Field,
    Model,
    Package,
    Requirements,
)
from facetmedia.run import _required_models

CAP = "USD 1M revenue"
EXIT_LICENSE_NOT_ACCEPTED = 4
FREE_ID = "z-image-turbo-vae"
MODEL_ID = "flux3-klein-vae"
TERMS_URL = "https://example.invalid/flux"
COMMAND = f"facet license accept {MODEL_ID}"


def _gated() -> Model:
    return Model(
        id=MODEL_ID,
        spdx="CC-BY-NC-4.0",
        commercial_use=False,
        requires_acceptance=True,
        bytes=10,
        terms_url=TERMS_URL,
        commercial_cap=CAP,
    )


def _free() -> Model:
    return Model(
        id=FREE_ID,
        spdx="Apache-2.0",
        commercial_use=True,
        requires_acceptance=False,
        bytes=5,
        commercial_cap=CAP,
    )


def _capability() -> Capability:
    field = Field(
        name="workflow",
        type="enum",
        values=("z-image-turbo", "flux-pro"),
        default="z-image-turbo",
        description="The flow.",
    )
    return Capability(
        id="comfy.make",
        package="comfy",
        summary="Makes an image.",
        kind="image",
        inputs=(field,),
        flow_input="workflow",
        flow_models={"z-image-turbo": (FREE_ID,), "flux-pro": (MODEL_ID,)},
    )


def _package(models: tuple[Model, ...], capability: Capability) -> Package:
    return Package(
        name="comfy",
        version="0.1.0",
        requires_facet=">=0.1.0b1,<0.2",
        protocol=1,
        provider="test",
        tool_name="Test",
        description="a test package",
        facet="image",
        engine_type="python-env",
        python="3.12",
        transport_type="cli",
        entry="runner.py",
        invocation_template="run",
        requirements=Requirements(),
        directory=Path("."),
        models=models,
        capabilities=(capability,),
    )


def test_free_flow_passes_the_gate_beside_an_unaccepted_capped_model() -> None:
    """The default flow uses only a free model: the capped one is never gated."""
    gated, free, capability = _gated(), _free(), _capability()
    package = _package((gated, free), capability)
    for inputs in ({}, {"workflow": "z-image-turbo"}):
        required = _required_models(package, capability, inputs)
        assert [model.id for model in required] == [FREE_ID]
        licenses.require(required)  # must not raise
    # Without the mapping the same piece would refuse on the capped model.
    unmapped_capability = replace(capability, flow_models={})
    unmapped = _package((gated, free), unmapped_capability)
    with pytest.raises(FacetError) as refused:
        licenses.require(_required_models(unmapped, unmapped_capability, {}))
    assert refused.value.code == "license_not_accepted"


def test_locked_flow_refuses_with_model_terms_and_command() -> None:
    """The capped flow refuses until its licence is accepted (exit 4)."""
    gated, free, capability = _gated(), _free(), _capability()
    package = _package((gated, free), capability)
    required = _required_models(package, capability, {"workflow": "flux-pro"})
    assert required == [gated]
    with pytest.raises(FacetError) as refused:
        licenses.require(required)
    assert refused.value.code == "license_not_accepted"
    assert EXIT_CODES["license_not_accepted"] == EXIT_LICENSE_NOT_ACCEPTED
    (entry,) = refused.value.details["models"]
    assert entry["id"] == MODEL_ID
    assert entry["terms_url"] == TERMS_URL
    assert entry["command"] == COMMAND
    assert entry["commercial_cap"] == CAP


def test_unknown_flow_value_falls_back_to_the_package_gate() -> None:
    """A value the mapping does not name stays fail-closed, never open."""
    gated, free, capability = _gated(), _free(), _capability()
    package = _package((gated, free), capability)
    required = _required_models(package, capability, {"workflow": "nope"})
    assert {model.id for model in required} == {FREE_ID, MODEL_ID}


def test_dry_run_names_the_cap_of_each_gated_model(monkeypatch: pytest.MonkeyPatch) -> None:
    """The run plan's data names the cap of every gated model, locked or accepted."""
    gated, free, capability = _gated(), _free(), _capability()
    package = _package((gated, free), capability)
    monkeypatch.setattr(licenses, "accepted_models", lambda models: {MODEL_ID: False})
    monkeypatch.setattr(run_module, "_dry_preview", lambda job, temp_dir: ({}, []))
    job = run_module.RunJob(
        capability=capability,
        package=package,
        home=Home.from_env(),
        inputs={"workflow": "flux-pro"},
        piece_dir=Path("."),
        out_dir=Path("."),
        run_id="dry-run-caps",
        timeout_s=None,
        verify=False,
        piece_path=None,
        input_paths=(),
        input_entries={},
        dry_run=True,
        gated=(gated,),
    )
    _records, code, data = run_module._outward_step(Namespace(), job, Path("."))
    assert code == 0
    caps = data["commercial_caps"]
    assert caps == [{"id": MODEL_ID, "commercial_cap": CAP, "state": "locked"}]
    assert locked.cap_lines(caps) == [f"commercial cap {MODEL_ID} (locked): {CAP}"]


OWN_INPUT = "flow"
GATED_FILE = "flux3-klein-unet.safetensors"
FREE_FILE = "z-image-vae.safetensors"
SHARED_FILE = "shared-vae.safetensors"


def _gated_file(sha256: str = "1" * 64) -> Model:
    return replace(_gated(), path=GATED_FILE, sha256=sha256)


def _free_file() -> Model:
    return replace(_free(), path=FREE_FILE, sha256="2" * 64)


def _own_capability() -> Capability:
    """The default flow gates MODEL_ID; the piece may supply its own flow file."""
    capability = _capability()
    path_field = Field(name=OWN_INPUT, type="path", description="The flow file.")
    return replace(capability, inputs=(*capability.inputs, path_field), own_flow_input=OWN_INPUT)


def _flow(tmp_path: Path, text: str) -> str:
    path = tmp_path / "flow.json"
    path.write_text(text, encoding="utf-8")
    return str(path)


def _graph(*names: str) -> str:
    """A flow file whose loader names ``names`` somewhere deep in its graph."""
    document = {"graph": {"1": {"class_type": "Loader", "inputs": {"unet": [*names]}}}}
    return json.dumps(document)


def test_own_flow_loading_only_a_free_file_runs_without_acceptance(tmp_path: Path) -> None:
    """A supplied flow that loads only the free file gates nothing beyond it."""
    capability = _own_capability()
    package = _package((_gated_file(), _free_file()), capability)
    flow = _flow(tmp_path, _graph(FREE_FILE))
    required = _required_models(package, capability, {OWN_INPUT: flow})
    assert [model.id for model in required] == [FREE_ID]
    licenses.require(required)  # must not raise


def test_own_flow_loading_the_gated_file_requires_exactly_that_model(tmp_path: Path) -> None:
    """A supplied flow that loads the gated file is refused, not the default flow's models."""
    capability = _own_capability()
    package = _package((_gated_file(), _free_file()), capability)
    flow = _flow(tmp_path, _graph(GATED_FILE))
    required = _required_models(package, capability, {"workflow": "z-image-turbo", OWN_INPUT: flow})
    assert [model.id for model in required] == [MODEL_ID]
    with pytest.raises(FacetError) as refused:
        licenses.require(required)
    assert refused.value.code == "license_not_accepted"


def test_own_flow_naming_the_gated_file_under_a_sub_folder_requires_it(tmp_path: Path) -> None:
    """A flow that writes ``sub/<file>`` names the gated file by its last segment."""
    capability = _own_capability()
    package = _package((_gated_file(), _free_file()), capability)
    flow = _flow(tmp_path, _graph(f"sub/{GATED_FILE}"))
    required = _required_models(package, capability, {OWN_INPUT: flow})
    assert [model.id for model in required] == [MODEL_ID]


def test_own_flow_naming_the_gated_file_with_a_backslash_requires_it(tmp_path: Path) -> None:
    """A flow saved on Windows writes ``sub\\<file>``; it still names the gated file."""
    capability = _own_capability()
    package = _package((_gated_file(), _free_file()), capability)
    flow = _flow(tmp_path, _graph("sub\\" + GATED_FILE))
    required = _required_models(package, capability, {OWN_INPUT: flow})
    assert [model.id for model in required] == [MODEL_ID]


def test_own_flow_naming_the_gated_file_with_trailing_separators_requires_it(
    tmp_path: Path,
) -> None:
    """Empty segments from trailing separators are skipped; the last real segment decides."""
    capability = _own_capability()
    package = _package((_gated_file(), _free_file()), capability)
    flow = _flow(tmp_path, _graph(f"sub/{GATED_FILE}/"))
    required = _required_models(package, capability, {OWN_INPUT: flow})
    assert [model.id for model in required] == [MODEL_ID]


def test_own_flow_naming_only_separators_matches_no_model(tmp_path: Path) -> None:
    """A string made of separators has no segment, so it names no model."""
    capability = _own_capability()
    package = _package((_gated_file(), _free_file()), capability)
    flow = _flow(tmp_path, _graph("/", "\\"))
    required = _required_models(package, capability, {OWN_INPUT: flow})
    assert required == []


def test_own_flow_matches_a_manifest_path_written_under_a_sub_folder(tmp_path: Path) -> None:
    """A manifest ``path`` with a sub-folder is compared by its last segment too."""
    capability = _own_capability()
    gated = replace(_gated_file(), path="sub\\" + GATED_FILE)
    package = _package((gated, _free_file()), capability)
    flow = _flow(tmp_path, _graph(GATED_FILE))
    required = _required_models(package, capability, {OWN_INPUT: flow})
    assert [model.id for model in required] == [MODEL_ID]


def test_shared_file_under_one_sha256_is_taken_once_as_its_free_declaration(
    tmp_path: Path,
) -> None:
    """Two declarations of the same bytes: the free one stands for the file."""
    shared_gated = replace(_gated(), path=SHARED_FILE, sha256="3" * 64)
    shared_free = replace(_free(), path=SHARED_FILE, sha256="3" * 64)
    capability = _own_capability()
    package = _package((shared_gated, shared_free), capability)
    flow = _flow(tmp_path, _graph(SHARED_FILE))
    required = _required_models(package, capability, {OWN_INPUT: flow})
    assert [model.id for model in required] == [FREE_ID]
    licenses.require(required)  # must not raise


def test_shared_path_with_different_bytes_takes_every_declaration(tmp_path: Path) -> None:
    """Declarations of one path with differing sha256 are not one file: all are gated."""
    shared_gated = replace(_gated(), path=SHARED_FILE, sha256="3" * 64)
    shared_free = replace(_free(), path=SHARED_FILE, sha256="4" * 64)
    capability = _own_capability()
    package = _package((shared_gated, shared_free), capability)
    flow = _flow(tmp_path, _graph(SHARED_FILE))
    required = _required_models(package, capability, {OWN_INPUT: flow})
    assert [model.id for model in required] == [MODEL_ID, FREE_ID]
    with pytest.raises(FacetError) as refused:
        licenses.require(required)
    assert refused.value.code == "license_not_accepted"


@pytest.mark.parametrize("text", ["not json {", "[1, 2]", '"just a string"'])
def test_unreadable_own_flow_is_refused_not_guessed(tmp_path: Path, text: str) -> None:
    """A flow that is not a JSON object is refused; the default flow is never used."""
    capability = _own_capability()
    package = _package((_gated_file(), _free_file()), capability)
    flow = _flow(tmp_path, text)
    with pytest.raises(FacetError) as refused:
        _required_models(package, capability, {"workflow": "flux-pro", OWN_INPUT: flow})
    assert refused.value.code == "invalid_input"
    assert "is not a readable flow file" in refused.value.message
    assert refused.value.details == {"capability": capability.id}


def test_missing_own_flow_is_refused(tmp_path: Path) -> None:
    """A path that names no file is refused like a file that is not JSON."""
    capability = _own_capability()
    package = _package((_gated_file(), _free_file()), capability)
    with pytest.raises(FacetError) as refused:
        _required_models(package, capability, {OWN_INPUT: str(tmp_path / "gone.json")})
    assert refused.value.code == "invalid_input"


def test_piece_without_an_own_flow_keeps_the_default_flow_gate() -> None:
    """Without the own-flow input the gate is exactly today's flow_models lookup."""
    capability = _own_capability()
    package = _package((_gated_file(), _free_file()), capability)
    required = _required_models(package, capability, {"workflow": "flux-pro"})
    assert [model.id for model in required] == [MODEL_ID]


def test_dry_run_lists_the_models_the_run_gates(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A dry run of a supplied flow lists the same licences the run asks for."""
    capability = _own_capability()
    package = _package((_gated_file(), _free_file()), capability)
    flow = _flow(tmp_path, _graph(GATED_FILE))
    inputs = {OWN_INPUT: flow}
    required = _required_models(package, capability, inputs)
    monkeypatch.setattr(licenses, "accepted_models", lambda models: {MODEL_ID: False})
    monkeypatch.setattr(run_module, "_dry_preview", lambda job, temp_dir: ({}, []))
    job = run_module.RunJob(
        capability=capability,
        package=package,
        home=Home.from_env(),
        inputs=inputs,
        piece_dir=Path("."),
        out_dir=Path("."),
        run_id="dry-run-own-flow",
        timeout_s=None,
        verify=False,
        piece_path=None,
        input_paths=(),
        input_entries={},
        dry_run=True,
        gated=tuple(required),
    )
    _records, code, data = run_module._outward_step(Namespace(), job, Path("."))
    assert code == 0
    assert data["commercial_caps"] == [{"id": MODEL_ID, "commercial_cap": CAP, "state": "locked"}]


def test_defaulted_own_flow_left_out_keeps_the_default_flow_gate(tmp_path: Path) -> None:
    """Validation fills a defaulted own-flow input; a piece that omits it is not supplying one."""
    capability = _own_capability()
    default_flow = _flow(tmp_path, _graph(GATED_FILE))
    path_field = Field(name=OWN_INPUT, type="path", default=default_flow, description="The flow.")
    capability = replace(
        capability, inputs=(*capability.inputs[:-1], path_field), own_flow_input=OWN_INPUT
    )
    package = _package((_gated_file(), _free_file()), capability)
    inputs = {"workflow": "z-image-turbo", OWN_INPUT: default_flow}
    omitted = _required_models(package, capability, inputs, {"workflow"})
    assert [model.id for model in omitted] == [FREE_ID]
    written = _required_models(package, capability, inputs, {"workflow", OWN_INPUT})
    assert [model.id for model in written] == [MODEL_ID]
