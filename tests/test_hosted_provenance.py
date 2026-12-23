"""Hosted-model provenance, the generated flag in a post, and the paid overwrite refusal.

A bring-your-own-key model is served by its provider, so facet never holds its
bytes: its record names the model and the provider only. A post reads that
record and counts the image as generated. A paid run never replaces the result
a folder already holds: it refuses before the provider is reached. Nothing here
touches a network; the paid fixture package is the one ``test_paid_run`` uses.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest

from facetmedia import placement, post, record
from facetmedia import runner as runner_module
from facetmedia.cli import main
from facetmedia.registry import validate_registry
from facetmedia.registry_types import Model
from tests import test_paid_run as paid

# The paid fixtures and helpers live in that module; binding them here makes
# pytest find the fixtures in this one too.
EXIT_INVALID_INPUT = paid.EXIT_INVALID_INPUT
EXIT_OK = paid.EXIT_OK
FIXTURES = paid.FIXTURES
_calls = paid._calls
_envelope = paid._envelope
_render = paid._render
call_log = paid.call_log
paid_home = paid.paid_home
piece = paid.piece
seed_home = paid.seed_home

SHA = "a" * 64
HOSTED_TOML = """
[[models]]
id = "acme-image"
spdx = "LicenseRef-Acme"
commercial_use = true
requires_acceptance = false
backend = true
provider = "acme"
"""


def _model(**fields: Any) -> Model:
    base: dict[str, Any] = {
        "id": "local-model",
        "spdx": "MIT",
        "commercial_use": True,
        "requires_acceptance": False,
        "bytes": 21,
    }
    base.update(fields)
    return Model(**base)


# --- the record of a hosted model names the provider and nothing it never held.


def test_a_hosted_model_records_its_id_and_provider_only() -> None:
    hosted = _model(id="acme-image", bytes=0, backend=True, provider="acme")
    assert placement.provenance_models([hosted]) == ({"id": "acme-image", "provider": "acme"},)


def test_a_hosted_model_without_a_provider_records_its_id_only() -> None:
    hosted = _model(id="acme-image", bytes=0, backend=True)
    assert placement.provenance_models([hosted]) == ({"id": "acme-image"},)


def test_a_local_model_keeps_its_bytes_and_hash() -> None:
    local = _model(id="local-model", bytes=21, sha256=SHA)
    assert placement.provenance_models([local]) == (
        {"id": "local-model", "bytes": 21, "sha256": SHA},
    )


# --- the manifest: the provider is validated, and a package without it still loads.


def _registry_with(tmp_path: Path, extra: str) -> Path:
    registry = tmp_path / "registry"
    shutil.copytree(FIXTURES, registry)
    manifest = registry / "packages" / "paidecho" / "package.toml"
    with manifest.open("a", encoding="utf-8") as handle:
        handle.write(extra)
    return registry


def _model_problems(registry: Path) -> set[tuple[str, str]]:
    return {
        (problem["key"], problem["problem"])
        for problem in validate_registry(registry)
        if problem["key"].startswith("models")
    }


def test_a_hosted_model_with_a_provider_passes_validation(tmp_path: Path) -> None:
    assert _model_problems(_registry_with(tmp_path, HOSTED_TOML)) == set()


def test_a_hosted_model_without_a_provider_still_passes_validation(tmp_path: Path) -> None:
    bare = HOSTED_TOML.replace('provider = "acme"\n', "")
    assert _model_problems(_registry_with(tmp_path, bare)) == set()


def test_a_local_model_naming_a_provider_is_a_value_problem(tmp_path: Path) -> None:
    local = (
        '\n[[models]]\nid = "local-model"\nspdx = "MIT"\nbytes = 5\n'
        'url = "https://example.com/local.bin"\n'
        f'sha256 = "{SHA}"\npath = "local.bin"\nprovider = "acme"\n'
    )
    assert _model_problems(_registry_with(tmp_path, local)) == {("models[0].provider", "value")}


# --- a post reads the hosted record: the image is generated.


def _write_asset(directory: Path, models: tuple[dict[str, object], ...]) -> Path:
    asset = directory / "image.png"
    asset.write_bytes(b"\x89PNG fixture")
    spec = record.RecordSpec(
        name="image",
        kind="image",
        mime="image/png",
        facet="0.1.0",
        capability="paidecho.render",
        package={"name": "paidecho", "version": "0.1.0", "lock_sha256": SHA},
        tool={"name": "Acme", "version": "1"},
        models=models,
    )
    record.write_record(asset, record.build_record(asset, spec))
    return asset


def test_a_post_counts_an_image_from_a_hosted_model_as_generated(tmp_path: Path) -> None:
    # A literal hosted record, not built by provenance_models: the post must
    # count the provider shape even if the recorder ever regresses.
    hosted = ({"id": "acme-image", "provider": "acme"},)
    asset = _write_asset(tmp_path, hosted)
    (source,) = post.sources([asset], {})
    assert source["generated"] is True


def test_a_post_does_not_count_an_image_with_no_model_as_generated(tmp_path: Path) -> None:
    asset = _write_asset(tmp_path, ())
    (source,) = post.sources([asset], {})
    assert source["generated"] is False


# --- a paid run never replaces the result a folder already holds.


def test_a_paid_run_into_a_folder_holding_its_result_refuses_before_the_provider(
    paid_home: Path,
    piece: Path,
    tmp_path: Path,
    call_log: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    out = tmp_path / "out"
    out.mkdir()
    assert main(_render(piece, out, "--yes", "--json")) == EXIT_OK
    capsys.readouterr()
    first = (out / "paid.txt").read_text(encoding="utf-8")

    reached: list[str] = []
    real_call = runner_module.call

    def guarded_call(inv: Any, verb: str, *args: Any, **kwargs: Any) -> Any:
        # The package's doctor may run; a provider verb must never be reached.
        if verb in {"dry-run", "run"}:
            reached.append(verb)
            raise AssertionError(f"the provider was reached ({verb}) for a folder with a result")
        return real_call(inv, verb, *args, **kwargs)

    monkeypatch.setattr(runner_module, "call", guarded_call)
    assert main(_render(piece, out, "--yes", "--json")) == EXIT_INVALID_INPUT
    error = _envelope(capsys)["error"]
    assert error["code"] == "invalid_input"
    assert str(out) in error["message"]
    assert error["details"]["out_dir"] == str(out)
    assert reached == []
    assert (out / "paid.txt").read_text(encoding="utf-8") == first


def test_a_paid_run_into_a_folder_holding_only_its_asset_refuses_without_overwriting(
    paid_home: Path,
    piece: Path,
    tmp_path: Path,
    call_log: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # No record names this run, so the pre-quote scan cannot see it: the
    # placement net still refuses instead of replacing the paid file.
    out = tmp_path / "out"
    out.mkdir()
    assert main(_render(piece, out, "--yes", "--json")) == EXIT_OK
    capsys.readouterr()
    first = (out / "paid.txt").read_text(encoding="utf-8")
    (out / "paid.txt.facet.json").unlink()
    assert main(_render(piece, out, "--yes", "--json")) == EXIT_INVALID_INPUT
    error = _envelope(capsys)["error"]
    assert error["code"] == "invalid_input"
    assert str(out) in error["message"]
    assert error["details"]["out_dir"] == str(out)
    assert (out / "paid.txt").read_text(encoding="utf-8") == first


def test_a_dry_run_into_a_folder_holding_its_result_is_still_allowed(
    paid_home: Path,
    piece: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    out = tmp_path / "out"
    out.mkdir()
    assert main(_render(piece, out, "--yes", "--json")) == EXIT_OK
    capsys.readouterr()
    assert main(_render(piece, out, "--dry-run", "--json")) == EXIT_OK
    assert _envelope(capsys)["data"]["dry_run"] is True
