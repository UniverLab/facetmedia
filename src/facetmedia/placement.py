"""Moving a run's assets out of its temp directory and recording each one.

Both paths a ``facet run`` may take end here: the file capability's assets and
an outward capability's receipt are placed the same way, refused by the same
rules, and recorded by the same builder.  Nothing in this module calls a
runner, so ``run`` and ``outward`` can share it without a cycle.
"""

from __future__ import annotations

import logging
import os
import shutil
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from facetmedia import __version__, prune, record
from facetmedia.contract import FacetError
from facetmedia.home import Home
from facetmedia.record import RecordSpec
from facetmedia.registry_types import Model, Package
from facetmedia.runner import REQUEST_NAME, RESULT_NAME, RunAsset, VerifyResult

if TYPE_CHECKING:
    from facetmedia.run import RunJob

__all__ = [
    "discard_or_keep_leftover",
    "keep_leftover",
    "license_section",
    "place",
    "provenance_models",
    "refuse_paid_overwrite",
]

logger = logging.getLogger("facetmedia")


def place(
    job: RunJob,
    temp_dir: Path,
    assets: Sequence[RunAsset],
    tool: Mapping[str, str],
    verdicts: Mapping[str, VerifyResult],
) -> list[dict[str, object]]:
    """Move every asset onto ``<out>/<file>`` and write its record beside it."""
    refuse_overwrite(job, assets)
    records: list[dict[str, object]] = []
    for asset in assets:
        target = job.out_dir / asset.file
        os.replace(temp_dir / asset.file, target)
        built = record.build_record(target, record_spec(job, asset, tool, verdicts))
        record.write_record(target, built)
        records.append(built)
    return records


def refuse_overwrite(job: RunJob, assets: Sequence[RunAsset]) -> None:
    """Refuse an asset that would land on the run's own input or a paid result.

    The check runs before anything is moved, so a refusal never loses the
    produced files: they stay in the temp directory the caller keeps.
    """
    for asset in assets:
        target = job.out_dir / asset.file
        for protected in _protected_paths(job):
            if _same_file(target, protected):
                raise FacetError(
                    "invalid_input",
                    f"asset {asset.file} would overwrite input {protected}",
                    hint="give the piece a name that differs from its inputs, or pass --out",
                    details={"asset": asset.file, "input": str(protected)},
                )
        if job.capability.paid and _holds_result_file(target):
            raise _existing_result(job.out_dir)


def _holds_result_file(target: Path) -> bool:
    """Whether a paid result or its record already sits at ``target``."""
    return target.exists() or record.record_path(target).exists()


def _protected_paths(job: RunJob) -> tuple[Path, ...]:
    """The files this run must never overwrite: its inputs and the piece."""
    if job.piece_path is None:
        return job.input_paths
    return (*job.input_paths, job.piece_path)


def _same_file(target: Path, protected: Path) -> bool:
    """Whether two paths name one file: same resolved path, or same file."""
    if target.resolve() == protected.resolve():
        return True
    try:
        return os.path.samefile(target, protected)
    except OSError:
        return False


def record_spec(
    job: RunJob,
    asset: RunAsset,
    tool: Mapping[str, str],
    verdicts: Mapping[str, VerifyResult],
) -> RecordSpec:
    return RecordSpec(
        name=asset.name,
        kind=asset.kind,
        mime=asset.mime,
        facet=__version__,
        capability=job.capability.id,
        package={
            "name": job.package.name,
            "version": job.package.version,
            "lock_sha256": job.package.lock_sha256,
        },
        tool=tool,
        models=provenance_models(job.used),
        params=asset.params,
        properties=asset.properties,
        seed=asset.seed,
        inputs=tuple(asset.inputs),
        verification=_verification(verdicts.get(asset.file)),
        license=license_section(job.package, job.used, job.accepted),
        input_entries=job.input_entries,
    )


def _verification(verdict: VerifyResult | None) -> dict[str, object] | None:
    """The record's verification section; ``None`` means ``--no-verify``."""
    if verdict is None:
        return None
    return {
        "status": "passed" if verdict.passed else "failed",
        "metrics": dict(verdict.metrics),
        "thresholds": dict(verdict.thresholds),
        "verifier": verdict.verifier,
    }


def discard_or_keep_leftover(home: Home, temp_dir: Path) -> None:
    """Remove a failed run's temp directory when it produced no file.

    A runner that exits non-zero before writing any asset leaves only the
    request and result files: nothing a person could use, so the directory is
    removed and never recorded. Any other file keeps it, recorded as before.
    """
    if _holds_only_run_files(temp_dir):
        shutil.rmtree(temp_dir, ignore_errors=True)
        if not temp_dir.exists():
            return
    keep_leftover(home, temp_dir)


def _holds_only_run_files(temp_dir: Path) -> bool:
    """Whether every file under ``temp_dir`` is the run's own request or result.

    The walk is recursive: a file in a subfolder is a produced file, so it
    keeps the directory.
    """
    return all(
        path.parent == temp_dir and path.name in {REQUEST_NAME, RESULT_NAME}
        for path in temp_dir.rglob("*")
        if path.is_file()
    )


def keep_leftover(home: Home, temp_dir: Path) -> None:
    """Record the kept temp directory so ``facet clean`` can remove it later.

    Recording must never mask the run's own failure: a state file that cannot
    be written is logged and the original exception is re-raised by the caller.
    """
    try:
        prune.record_leftover(home, temp_dir)
    except Exception:
        logger.exception("cannot record the kept temporary directory %s", temp_dir)


def provenance_models(models: Sequence[Model]) -> tuple[dict[str, object], ...]:
    return tuple(_provenance_entry(model) for model in models)


def _provenance_entry(model: Model) -> dict[str, object]:
    """A local model's bytes and hash, or a hosted model's id and provider.

    facet never holds a hosted model's bytes, so a hosted entry records no
    size and no hash: it names only what the provider serves.
    """
    if model.backend:
        return {"id": model.id, "provider": model.provider} if model.provider else {"id": model.id}
    entry: dict[str, object] = {"id": model.id, "bytes": model.bytes}
    if model.sha256:
        entry["sha256"] = model.sha256
    if model.hf_repo:
        entry["hf_repo"] = model.hf_repo
        entry["revision"] = model.revision
    return entry


def refuse_paid_overwrite(job: RunJob) -> None:
    """Refuse a paid run into a folder already holding this capability's result.

    Runs before the quote, so the provider is never reached and no cost is
    shown as accepted. A dry run writes nothing and is not refused here.
    """
    if not job.out_dir.is_dir():
        return
    for path in sorted(job.out_dir.glob(f"*{record.RECORD_SUFFIX}")):
        if _records_capability(path, job.capability.id):
            raise _existing_result(job.out_dir)


def _records_capability(path: Path, capability_id: str) -> bool:
    """Whether the record at ``path`` names ``capability_id`` as its capability."""
    try:
        stored = record.read_record(path)
    except FacetError:
        return False
    provenance = stored.get("provenance")
    return isinstance(provenance, Mapping) and provenance.get("capability") == capability_id


def _existing_result(out_dir: Path) -> FacetError:
    return FacetError(
        "invalid_input",
        f"{out_dir}: this capability already wrote a result here",
        hint="pass --out <an empty folder>",
        details={"out_dir": str(out_dir)},
    )


def license_section(
    package: Package, used: Sequence[Model], accepted: Sequence[Mapping[str, object]]
) -> dict[str, object]:
    return {
        "tools": [{"subject": lic.subject, "spdx": lic.spdx} for lic in package.licenses],
        "models": [_model_license(model) for model in used],
        "accepted": [dict(entry) for entry in accepted],
    }


def _model_license(model: Model) -> dict[str, object]:
    return {
        "id": model.id,
        "spdx": model.spdx,
        "commercial_use": model.commercial_use,
        "commercial_cap": model.commercial_cap,
        "requires_acceptance": model.requires_acceptance,
        "terms_url": model.terms_url,
    }
