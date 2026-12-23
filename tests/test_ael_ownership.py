"""Throwaway-module probes for the AEL ownership contract.

New modules must reuse an owned stem (``config_x`` lands in the pipeline
component through ``config*.py``); a novel stem is outside every area by
design and fails ``ael check --strict`` with ``bind/unowned-file``. Each
probe file is deleted in a ``finally`` block and asserted gone, so a passing
run leaves no files behind.
"""

import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src" / "facetmedia"
AEL_CHECK_TIMEOUT_SECONDS = 600
NPX = shutil.which("npx")


def _run_ael_check() -> subprocess.CompletedProcess[str]:
    assert NPX is not None, "npx must be on PATH to run the ael check"
    env = dict(os.environ)
    env["AEL_NO_DAEMON"] = "1"
    return subprocess.run(
        [NPX, "-y", "@0xff-ai/ael@0.2.0", "check", "--strict", "--yes"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=AEL_CHECK_TIMEOUT_SECONDS,
        check=False,
    )


def _write_probe(stem: str) -> Path:
    probe = SRC / f"{stem}_probe_{os.getpid()}.py"
    probe.write_text('"""Throwaway ael ownership probe."""\n', encoding="utf-8")
    return probe


def test_module_inside_owned_area_passes() -> None:
    probe = _write_probe("config")
    try:
        result = _run_ael_check()
    finally:
        probe.unlink(missing_ok=True)
    assert not probe.exists()
    combined = result.stdout + result.stderr
    assert result.returncode == 0, combined
    assert "0 errors" in combined


def test_module_outside_every_area_fails() -> None:
    probe = _write_probe("zz_unowned")
    try:
        result = _run_ael_check()
    finally:
        probe.unlink(missing_ok=True)
    assert not probe.exists()
    assert result.returncode != 0
    combined = result.stdout + result.stderr
    assert "unowned-file" in combined
    assert probe.name in combined
