"""Verification failure error formatting shared by ``run`` and ``cli``."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from facetmedia.contract import FacetError

__all__ = ["failed_ref", "failure_reason", "verification_error"]


def verification_error(data: Mapping[str, object]) -> FacetError | None:
    """The error a run's data implies when an asset failed verification.

    The caller keeps the data and reports this error, so the envelope and the
    exit code agree. A record stores the bare file name relative to the run's
    ``out_dir``; it is joined back so ``facet check`` resolves it.
    """
    assets = data.get("assets")
    entries = (
        [entry for entry in assets if isinstance(entry, dict)] if isinstance(assets, list) else []
    )
    failed: list[str] = []
    described: list[str] = []
    for entry in entries:
        ref = failed_ref(entry, data)
        if ref is not None:
            failed.append(ref)
            described.append(f"{ref} ({failure_reason(entry)})")
    if not failed:
        return None
    out_dir = data.get("out_dir")
    delivered = (
        f" Delivered to {out_dir}." if isinstance(out_dir, str) and out_dir else " Delivered."
    )
    return FacetError(
        "verification_failed",
        f"{len(failed)} of {len(entries)} assets failed verification: "
        f"{'; '.join(described)}.{delivered}",
        hint=f"facet check {failed[0]}",
        details={"assets": failed},
    )


def failure_reason(entry: Mapping[str, object]) -> str:
    """The failed check, measured value and threshold from a verification record."""
    verification = entry.get("verification")
    if not isinstance(verification, Mapping):
        return "verification failed"
    metrics = verification.get("metrics")
    thresholds = verification.get("thresholds")
    limits = thresholds if isinstance(thresholds, Mapping) else {}
    parts: list[str] = []
    if isinstance(metrics, Mapping):
        for key in sorted(metrics, key=str):
            measured = metrics[key]
            if key in limits and limits[key] is not None:
                parts.append(f"{key} {measured} (threshold {limits[key]})")
            else:
                parts.append(f"{key}={measured}")
    if not parts:
        return "verification failed"
    verifier = verification.get("verifier")
    detail = ", ".join(parts)
    if isinstance(verifier, str) and verifier:
        return f"{verifier}: {detail}"
    return detail


def failed_ref(entry: Mapping[str, object], data: Mapping[str, object]) -> str | None:
    """The failed asset's path, as ``facet check`` resolves it, or ``None``."""
    verification = entry.get("verification")
    if not isinstance(verification, Mapping) or verification.get("status") != "failed":
        return None
    path = entry.get("path")
    if not isinstance(path, str):
        return None
    if Path(path).is_absolute():
        return path
    out_dir = data.get("out_dir")
    if isinstance(out_dir, str) and out_dir:
        return str(Path(out_dir) / path)
    return path
