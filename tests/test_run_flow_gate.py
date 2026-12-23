"""The run gate with a per-flow model mapping: free flows pass, locked refuse.

A capability whose flows use different models gates only the models of
the flow the piece chose (or of the input's default when the piece omits
it). Without the mapping the gate would refuse the free flow for a capped
model it never uses; with it the free flow passes and the locked flow
still refuses with `license_not_accepted` (exit 4).
"""

from __future__ import annotations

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
