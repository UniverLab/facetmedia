"""Tests for detailed verification-failure messages, logs and text output."""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from facetmedia import run as run_module
from facetmedia.cli import main
from tests.conftest import link_python

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "registry"
EXIT_VERIFICATION_FAILED = 3

MULTI_FAIL_RUNNER = """from facet_runner_sdk import Request, Runner
r = Runner()
@r.verb("run")
def run(req: Request) -> dict:
    assets = []
    for name in ("take-1.txt", "take-2.txt", "take-3.txt"):
        (req.out_dir / name).write_text(name, encoding="utf-8")
        assets.append({"file": name, "name": name[:-4], "kind": "text", "mime": "text/plain",
                       "properties": {}, "params": {}, "seed": None, "inputs": []})
    return {"tool": {"name": "echo", "version": "0.1.0"}, "assets": assets}
@r.verb("verify")
def verify(req: Request) -> dict:
    rates = {"take-1.txt": 0.118, "take-2.txt": 0.087, "take-3.txt": 0.02}
    return {"assets": [{"file": p.name, "passed": rates[p.name] <= 0.05,
                        "metrics": {"word_error_rate": rates[p.name]},
                        "thresholds": {"word_error_rate": 0.05}, "verifier": "wer-check"}
                       for p in req.assets]}
@r.verb("doctor")
def doctor(req: Request) -> dict:
    return {"checks": [{"name": "runner", "ok": True, "detail": "ready", "fix": ""}]}
r.main()
"""

NO_THRESHOLD_RUNNER = """from facet_runner_sdk import Request, Runner
r = Runner()
@r.verb("run")
def run(req: Request) -> dict:
    (req.out_dir / "echo.txt").write_text("hi", encoding="utf-8")
    return {"tool": {"name": "echo", "version": "0.1.0"},
            "assets": [{"file": "echo.txt", "name": "echo", "kind": "text", "mime": "text/plain",
                        "properties": {}, "params": {}, "seed": None, "inputs": []}]}
@r.verb("verify")
def verify(req: Request) -> dict:
    return {"assets": [{"file": p.name, "passed": False, "metrics": {"match": 0},
                        "thresholds": {}, "verifier": "echo-contrary"} for p in req.assets]}
@r.verb("doctor")
def doctor(req: Request) -> dict:
    return {"checks": [{"name": "runner", "ok": True, "detail": "ready", "fix": ""}]}
r.main()
"""


@pytest.fixture(scope="module")
def seed_home(
    tmp_path_factory: pytest.TempPathFactory,
    shared_python: Path,
    request: pytest.FixtureRequest,
) -> Iterator[Path]:
    root = tmp_path_factory.mktemp("facet-verify-fail")
    link_python(root, shared_python)
    previous = {name: os.environ.get(name) for name in ("FACET_HOME", "FACET_REGISTRY")}
    os.environ["FACET_HOME"] = str(root)
    os.environ["FACET_REGISTRY"] = str(FIXTURES)
    try:
        assert main(["pull", "echo", "--json"]) == 0
    finally:
        for name, value in previous.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
    yield root
    if request.session.testsfailed == 0:
        shutil.rmtree(root, ignore_errors=True)


@pytest.fixture
def swap_echo_runner(
    seed_home: Path, monkeypatch: pytest.MonkeyPatch, _facet_home_tmp: None
) -> Iterator[Callable[[str], None]]:
    monkeypatch.setenv("FACET_HOME", str(seed_home))
    monkeypatch.setenv("FACET_REGISTRY", str(FIXTURES))
    target = seed_home / "envs" / "echo" / "0.1.0" / "package" / "runner.py"
    original = target.read_text(encoding="utf-8")

    def swap(source: str) -> None:
        target.write_text(source, encoding="utf-8")

    yield swap
    target.write_text(original, encoding="utf-8")


def _piece(directory: Path) -> Path:
    piece = directory / "piece.toml"
    piece.write_text('[inputs]\ntext = "hello"\nrepeat = 2\n', encoding="utf-8")
    return piece


def test_run_verify_failure_reports_and_logs_per_asset_reasons(
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
    seed_home: Path,
    tmp_path: Path,
    swap_echo_runner: Callable[[str], None],
) -> None:
    swap_echo_runner(MULTI_FAIL_RUNNER)
    out = tmp_path / "out"
    logs_dir = seed_home / "logs"
    before_logs = set(logs_dir.rglob("*.log")) if logs_dir.exists() else set()
    caplog.set_level("WARNING", logger="facetmedia")
    code = main(["run", "echo.text", str(_piece(tmp_path)), "--out", str(out), "--json"])
    envelope = json.loads(capsys.readouterr().out)
    assert code == EXIT_VERIFICATION_FAILED
    assert envelope["ok"] is False
    error = envelope["error"]
    r1 = f"{out}/take-1.txt (wer-check: word_error_rate 0.118 (threshold 0.05))"
    r2 = f"{out}/take-2.txt (wer-check: word_error_rate 0.087 (threshold 0.05))"
    assert error["message"] == f"2 of 3 assets failed verification: {r1}; {r2}. Delivered to {out}."
    assert error["details"] == {"assets": [str(out / "take-1.txt"), str(out / "take-2.txt")]}
    assert error["hint"] == f"facet check {out}/take-1.txt"
    assert r1 in caplog.text
    assert r2 in caplog.text
    new_logs = set(logs_dir.rglob("*.log")) - before_logs
    assert len(new_logs) == 1
    log_text = next(iter(new_logs)).read_text(encoding="utf-8")
    assert f"verification failed: {r1}" in log_text
    assert f"verification failed: {r2}" in log_text
    assert "take-3.txt" not in log_text
    for name in ("take-1.txt", "take-2.txt", "take-3.txt"):
        assert (out / name).is_file()
        assert (out / f"{name}.facet.json").is_file()


def test_run_verify_failure_text_output_includes_reason(
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    swap_echo_runner: Callable[[str], None],
) -> None:
    swap_echo_runner(NO_THRESHOLD_RUNNER)
    out = tmp_path / "out"
    code = main(["run", "echo.text", str(_piece(tmp_path)), "--out", str(out)])
    assert code == EXIT_VERIFICATION_FAILED
    captured = capsys.readouterr()
    assert "echo.txt echo failed (echo-contrary: match=0)" in captured.out
    assert f"out {out}" in captured.out
    assert (
        f"1 of 1 assets failed verification: {out}/echo.txt (echo-contrary: match=0). "
        f"Delivered to {out}."
    ) in captured.err


def test_verification_error_reason_fallbacks() -> None:
    data: dict[str, object] = {
        "out_dir": "/tmp/out",
        "assets": [
            {"path": "a.txt", "verification": {"status": "failed", "metrics": {}, "verifier": "v"}},
            {"path": "b.txt", "verification": {"status": "failed"}},
        ],
    }
    err = run_module.verification_error(data)
    assert err is not None
    assert err.message == (
        "2 of 2 assets failed verification: "
        "/tmp/out/a.txt (verification failed); /tmp/out/b.txt (verification failed). "
        "Delivered to /tmp/out."
    )
    bare = run_module.verification_error(
        {
            "assets": [
                {
                    "path": "c.txt",
                    "verification": {
                        "status": "failed",
                        "metrics": {"a": 1, "s": 2},
                        "thresholds": {"a": 0, "s": None},
                    },
                }
            ]
        }
    )
    assert bare is not None
    assert (
        bare.message
        == "1 of 1 assets failed verification: c.txt (a 1 (threshold 0), s=2). Delivered."
    )
