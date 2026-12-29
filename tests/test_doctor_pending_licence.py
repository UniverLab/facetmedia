"""A model whose licence is not accepted yet is a doctor warning, not a failure.

The doctor's licence and models checks pass for a pending model, naming it
with its accept command; a missing model that needs no acceptance, or an
accepted one that is missing, still fails the models check with the pull fix.
The run-time refusal is unchanged: only the doctor's verdict moves.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from facetmedia import doctor as doctor_module
from facetmedia import env as env_module
from facetmedia import licenses
from facetmedia.contract import FacetError
from facetmedia.home import Home
from facetmedia.registry import load_registry
from facetmedia.registry_types import Model, Package

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "registry"
PENDING_ID = "termsy-weights"
OTHER_ID = "termsy-extra"
PENDING_COMMAND = "facet license accept termsy-weights"
PENDING_WARNING = f"model {PENDING_ID} (CC-BY-NC-4.0) pending licence acceptance: {PENDING_COMMAND}"


@pytest.fixture
def facet_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A scratch home and the fixture registry, never the person's ``~/.facet``."""
    home = tmp_path / "facet-home"
    home.mkdir()
    monkeypatch.setenv("FACET_HOME", str(home))
    monkeypatch.setenv("FACET_REGISTRY", str(FIXTURES))
    return home


def _termsy() -> Package:
    return load_registry(FIXTURES).packages["termsy"]


def _pending_model() -> Model:
    return next(model for model in _termsy().models if model.id == PENDING_ID)


def _plain_model(model_id: str) -> Model:
    """A model that needs no acceptance."""
    return Model(
        id=model_id,
        spdx="MIT",
        commercial_use=True,
        requires_acceptance=False,
        bytes=21,
        url="file://tests/fixtures/models/termsy.bin",
        sha256="85a73737b5d85eaba43e73ba33ceade28de49f1f4f7573377f02d58408f715c7",
        path=f"{model_id}/termsy.bin",
    )


def _package_with(*models: Model) -> Package:
    return dataclasses.replace(_termsy(), models=tuple(models))


def _present_except(monkeypatch: pytest.MonkeyPatch, absent: set[str]) -> None:
    """Every model is on disk except the ids in ``absent``."""

    def model_present(model: Model, _home: Home, _verify: bool = False) -> bool:
        return model.id not in absent

    monkeypatch.setattr(env_module, "model_present", model_present)


def _accept(package: Package, model_id: str) -> None:
    model = next(model for model in package.models if model.id == model_id)
    licenses.record(model, "flag")


def test_pending_model_passes_both_checks_with_its_accept_command(
    facet_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    package = _package_with(_pending_model(), _plain_model(OTHER_ID))
    _present_except(monkeypatch, {PENDING_ID})

    checks, failures = doctor_module.machine_checks(package, Home.from_env())

    licenses_entry = checks["licenses"]
    assert licenses_entry["ok"] is True
    assert licenses_entry["detail"] == (
        f"{PENDING_ID} (CC-BY-NC-4.0): not accepted; pending: "
        f"{PENDING_ID} (CC-BY-NC-4.0): {PENDING_COMMAND}"
    )
    assert licenses_entry["fix"] == ""
    models_entry = checks["models"]
    assert models_entry["ok"] is True
    assert models_entry["detail"] == (
        f"pending licence acceptance: {PENDING_ID} (CC-BY-NC-4.0): {PENDING_COMMAND}"
    )
    assert models_entry["fix"] == ""
    assert failures == []


def test_pending_model_surfaces_one_warning_with_its_accept_command(
    facet_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    package = _package_with(_pending_model(), _plain_model(OTHER_ID))
    _present_except(monkeypatch, {PENDING_ID})

    assert licenses.pending_warnings(package.models) == [PENDING_WARNING]


def test_accepted_licence_leaves_no_warning_and_reads_accepted(
    facet_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    package = _package_with(_pending_model(), _plain_model(OTHER_ID))
    _accept(package, PENDING_ID)
    _present_except(monkeypatch, {PENDING_ID})

    assert licenses.pending_warnings(package.models) == []
    checks, _ = doctor_module.machine_checks(package, Home.from_env())
    assert checks["licenses"]["detail"] == f"{PENDING_ID} (CC-BY-NC-4.0): accepted"


def test_missing_model_without_acceptance_still_fails_with_the_pull_fix(
    facet_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    package = _package_with(_pending_model(), _plain_model(OTHER_ID))
    _present_except(monkeypatch, {OTHER_ID})

    checks, _ = doctor_module.machine_checks(package, Home.from_env())

    models_entry = checks["models"]
    assert models_entry["ok"] is False
    assert models_entry["detail"] == f"missing: {OTHER_ID}"
    assert models_entry["fix"] == "facet pull termsy"


def test_pending_and_unaccepted_missing_names_only_the_missing_model(
    facet_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    package = _package_with(_pending_model(), _plain_model(OTHER_ID))
    _present_except(monkeypatch, {PENDING_ID, OTHER_ID})

    checks, _ = doctor_module.machine_checks(package, Home.from_env())

    models_entry = checks["models"]
    assert models_entry["ok"] is False
    assert models_entry["detail"] == f"missing: {OTHER_ID}"
    assert models_entry["fix"] == "facet pull termsy"


def test_accepted_model_that_is_missing_still_fails_with_the_pull_fix(
    facet_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    package = _package_with(_pending_model(), _plain_model(OTHER_ID))
    _accept(package, PENDING_ID)
    _present_except(monkeypatch, {PENDING_ID})

    checks, _ = doctor_module.machine_checks(package, Home.from_env())

    models_entry = checks["models"]
    assert models_entry["ok"] is False
    assert models_entry["detail"] == f"missing: {PENDING_ID}"
    assert models_entry["fix"] == "facet pull termsy"


def test_run_time_refusal_for_an_unaccepted_licence_is_unchanged(facet_home: Path) -> None:
    with pytest.raises(FacetError) as raised:
        licenses.require([_pending_model()])

    assert raised.value.code == "license_not_accepted"
    assert raised.value.hint == PENDING_COMMAND
