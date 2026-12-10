"""Parse the JSON result files written by a package runner."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from facetmedia.contract import FacetError

__all__ = [
    "RESERVED_PREFIX",
    "RunAsset",
    "VerifyResult",
    "parse_run_result",
    "parse_verify_result",
    "read_result",
]

RESERVED_PREFIX: Final[str] = ".facet-"


@dataclass(frozen=True)
class RunAsset:
    """One asset the ``run`` verb says it produced in the temp directory."""

    file: str
    name: str
    kind: str
    mime: str
    properties: dict[str, Any] = field(default_factory=dict)
    params: dict[str, Any] = field(default_factory=dict)
    seed: int | None = None
    inputs: tuple[str, ...] = ()


@dataclass(frozen=True)
class VerifyResult:
    """One asset's verdict from the ``verify`` verb."""

    file: str
    passed: bool
    metrics: dict[str, Any] = field(default_factory=dict)
    thresholds: dict[str, Any] = field(default_factory=dict)
    verifier: str = ""


def read_result(result_path: Path) -> Mapping[str, object]:
    """Read and validate the runner's JSON result object; ``ValueError`` on failure."""
    try:
        text = result_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"the runner wrote no result file ({exc})") from exc
    try:
        loaded: object = json.loads(text)
    except ValueError as exc:
        raise ValueError(f"the result file is not JSON ({exc})") from exc
    if not isinstance(loaded, dict):
        raise ValueError("the result file is not a JSON object")
    return loaded


def parse_run_result(
    result: Mapping[str, object], temp_dir: Path
) -> tuple[dict[str, str], list[RunAsset]]:
    """``(tool, assets)`` from a ``run`` result; every file must be in temp."""
    tool = _tool(result.get("tool"), temp_dir)
    listed = result.get("assets")
    if not isinstance(listed, list):
        raise FacetError(
            "runner_failed", "the run result has no assets list", details={"temp": str(temp_dir)}
        )
    return tool, [_run_asset(item, temp_dir) for item in listed]


def parse_verify_result(
    result: Mapping[str, object],
    assets: Sequence[RunAsset],
    temp_dir: Path,
) -> dict[str, VerifyResult]:
    """The verdict per file; an asset without one is ``runner_failed``."""
    listed = result.get("assets")
    if not isinstance(listed, list):
        raise FacetError(
            "runner_failed",
            "the verify result has no assets list",
            details={"temp": str(temp_dir)},
        )
    verdicts: dict[str, VerifyResult] = {}
    for item in listed:
        entry = _verify_entry(item, temp_dir)
        verdicts[entry.file] = entry
    for asset in assets:
        if asset.file not in verdicts:
            raise FacetError(
                "runner_failed",
                f"the verify result misses {asset.file}",
                details={"temp": str(temp_dir), "expected": [asset.file for asset in assets]},
            )
    return verdicts


def _tool(value: object, temp_dir: Path) -> dict[str, str]:
    if not isinstance(value, Mapping) or not isinstance(value.get("name"), str):
        raise _protocol(temp_dir, "the run result has no tool.name")
    version = value.get("version")
    return {"name": value["name"], "version": version if isinstance(version, str) else ""}


def _run_asset(item: object, temp_dir: Path) -> RunAsset:
    if not isinstance(item, Mapping):
        raise _protocol(temp_dir, "a run asset is not a JSON object")
    file = _bare_name(item.get("file"), temp_dir)
    return RunAsset(
        file=file,
        name=_text(item.get("name"), temp_dir, file, "name"),
        kind=_text(item.get("kind"), temp_dir, file, "kind"),
        mime=_text(item.get("mime"), temp_dir, file, "mime"),
        properties=_object_map(item.get("properties"), temp_dir, file, "properties"),
        params=_object_map(item.get("params"), temp_dir, file, "params"),
        seed=_seed(item.get("seed"), temp_dir, file),
        inputs=_paths(item.get("inputs"), temp_dir, file),
    )


def _bare_name(value: object, temp_dir: Path) -> str:
    """A ``file`` is one bare name that exists in temp — never a path."""
    if not isinstance(value, str) or not value or Path(value).name != value:
        raise _protocol(temp_dir, f"asset file must be a bare name, got {value!r}")
    if value.startswith(RESERVED_PREFIX):
        raise _protocol(
            temp_dir, f"asset file {value!r} uses the reserved {RESERVED_PREFIX} prefix"
        )
    if not (temp_dir / value).is_file():
        raise _protocol(temp_dir, f"the runner listed {value}, which is not in {temp_dir}")
    return value


def _text(value: object, temp_dir: Path, file: str, key: str) -> str:
    if not isinstance(value, str) or not value:
        raise _protocol(temp_dir, f"asset {file} has no {key}")
    return value


def _object_map(value: object, temp_dir: Path, file: str, key: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise _protocol(temp_dir, f"asset {file} has no {key} object")
    return {str(name): item for name, item in value.items()}


def _seed(value: object, temp_dir: Path, file: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    raise _protocol(temp_dir, f"asset {file} has a seed that is not null or an integer")


def _paths(value: object, temp_dir: Path, file: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise _protocol(temp_dir, f"asset {file} has inputs that are not a list of paths")
    return tuple(value)


def _verify_entry(item: object, temp_dir: Path) -> VerifyResult:
    if not isinstance(item, Mapping):
        raise _protocol(temp_dir, "a verify asset is not a JSON object")
    file = item.get("file")
    passed = item.get("passed")
    if not isinstance(file, str) or not file:
        raise _protocol(temp_dir, "a verify asset has no file")
    if not isinstance(passed, bool):
        raise _protocol(temp_dir, f"verify asset {file} has no boolean passed")
    verifier = item.get("verifier")
    return VerifyResult(
        file=file,
        passed=passed,
        metrics=_loose_map(item.get("metrics")),
        thresholds=_loose_map(item.get("thresholds")),
        verifier=verifier if isinstance(verifier, str) else "",
    )


def _loose_map(value: object) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return {str(key): item for key, item in value.items()}
    return {}


def _protocol(temp_dir: Path, message: str) -> FacetError:
    """A runner that broke the protocol, with the temp dir to inspect."""
    return FacetError("runner_failed", message, details={"temp": str(temp_dir)})
