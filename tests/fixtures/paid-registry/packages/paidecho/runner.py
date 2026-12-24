"""The paid fixture package's runner: one paid file capability, no network.

``dry-run`` answers a quote and sends nothing; ``run`` writes ``paid.txt``
and stands in for the provider call. ``FIXTURE_CALL_LOG`` names a file every
verb appends its name to, so a test can show that ``run`` was never called
for a refused or unconfirmed run.
"""

from __future__ import annotations

import os
from typing import Any

from facet_runner_sdk import Request, Runner

runner = Runner()

QUOTE = {"amount": 0.04, "currency": "USD", "basis": "one fixture image at the list price"}


def _logged(verb: str) -> None:
    """Append ``verb`` to ``FIXTURE_CALL_LOG`` when a test asked for a log."""
    path = os.environ.get("FIXTURE_CALL_LOG")
    if path:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(f"{verb}\n")


@runner.verb("dry-run")
def dry_run(req: Request) -> dict[str, Any]:
    _logged("dry-run")
    return {"quote": dict(QUOTE)}


@runner.verb("run")
def run(req: Request) -> dict[str, Any]:
    _logged("run")
    text = str(req.inputs["text"])
    (req.out_dir / "paid.txt").write_text(text, encoding="utf-8")
    return {
        "tool": {"name": "paidecho", "version": "0.1.0"},
        "assets": [
            {
                "file": "paid.txt",
                "name": "paid",
                "kind": "text",
                "mime": "text/plain",
                "properties": {"chars": len(text)},
                "params": dict(req.inputs),
                "seed": None,
                "inputs": [],
            }
        ],
    }


@runner.verb("verify")
def verify(req: Request) -> dict[str, Any]:
    _logged("verify")
    expected = str(req.inputs["text"])
    entries = []
    for path in req.assets:
        matched = path.read_text(encoding="utf-8") == expected
        entries.append(
            {
                "file": path.name,
                "passed": matched,
                "metrics": {"match": 1 if matched else 0},
                "thresholds": {},
                "verifier": "paid-content",
            }
        )
    return {"assets": entries}


@runner.verb("doctor")
def doctor(req: Request) -> dict[str, Any]:
    return {
        "checks": [
            {
                "name": "imports",
                "ok": True,
                "detail": f"{req.capability} paid runner imports ({req.depth})",
                "fix": "",
            }
        ]
    }


runner.main()
