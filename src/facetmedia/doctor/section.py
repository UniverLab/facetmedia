"""One package's doctor section: readiness, doctor checks and gate failures."""

from __future__ import annotations

from dataclasses import dataclass

from facetmedia.contract import FacetError


@dataclass(frozen=True)
class PackageSection:
    """One package's readiness, its doctor checks, and their gate failures."""

    installed: bool
    readiness: dict[str, dict[str, object]]
    doctor: list[dict[str, object]]
    failures: list[FacetError]
    doctor_failure: FacetError | None
    needs_pull: bool
    warnings: list[str]
    experimental: bool = False

    def as_data(self) -> dict[str, object]:
        data: dict[str, object] = {
            "installed": self.installed,
            "readiness": self.readiness,
            "doctor": self.doctor,
        }
        if self.warnings:
            data["warnings"] = list(self.warnings)
        if self.experimental:
            data["experimental"] = True
        return data
