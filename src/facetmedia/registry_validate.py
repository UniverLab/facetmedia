"""The ``facet registry validate`` verb: errors fail, drift only warns."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from facetmedia import registry
from facetmedia.contract import FacetError, add_warnings, emit, failure, ok


def handle(args: argparse.Namespace) -> int:
    """Validate a registry checkout: exit 2 on errors, 0 otherwise.

    Without ``--strict`` the drift cases (an overlong summary, an unknown
    key) are warnings on stderr and under ``warnings`` with ``--json``;
    with ``--strict`` they are errors, as they always were.
    """

    path = Path(args.dir)
    errors, drift = registry.validate_findings(path, strict=bool(args.strict))
    add_warnings(registry.warning_lines(drift))
    problems = [problem.as_dict() for problem in errors]
    if problems:
        for problem in problems:
            sys.stderr.write(f"{problem['file']}: {problem['key']}: {problem['problem']}\n")
        if args.json:
            emit(
                failure(
                    FacetError(
                        "invalid_input",
                        "registry validation failed",
                        details={"errors": problems},
                    )
                ),
                True,
            )
        return 2
    if args.json:
        package_names = sorted(registry.load_registry(path).packages.keys())
        emit(
            ok({"path": str(path), "valid": True, "packages": package_names}),
            True,
        )
    return 0
