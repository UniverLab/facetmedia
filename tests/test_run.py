"""``facet run`` end to end, plus unit tests for the runner protocol.

The end-to-end tests share one pulled environment for the whole module, built
once by the ``seed_home`` fixture: the runner variants below only replace
``runner.py`` and never touch ``uv.lock``, so no test triggers a second
``uv sync``.  The kill and timeout tests run facet as a real subprocess whose
runner reports its process group before sleeping.
"""

from __future__ import annotations

import dataclasses
import hashlib
import io
import json
import os
import select
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from facetmedia import config as config_module
from facetmedia import doctor as doctor_module
from facetmedia import record, runner, runner_sdk
from facetmedia.cli import main
from facetmedia.contract import FacetError
from facetmedia.home import Home
from facetmedia.registry import load_registry
from facetmedia.registry_types import HostApp, Server

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "registry"
EXIT_INVALID_INPUT = 2
EXIT_VERIFICATION_FAILED = 3
EXIT_MACHINE_CANNOT = 5
EXIT_NOT_INSTALLED = 7
EXIT_RUNNER_FAILED = 9
SEED = 7

#: The echo runner with a verify verb that always fails.
FAIL_VERIFY_RUNNER = '''"""Echo run; verify always fails."""

from __future__ import annotations

from typing import Any

from facet_runner_sdk import Request, Runner

runner = Runner()


@runner.verb("run")
def run(req: Request) -> dict[str, Any]:
    text = str(req.inputs["text"])
    repeat = int(req.inputs.get("repeat", 1))
    (req.out_dir / "echo.txt").write_text(text * repeat, encoding="utf-8")
    return {
        "tool": {"name": "echo", "version": "0.1.0"},
        "assets": [
            {
                "file": "echo.txt",
                "name": "echo",
                "kind": "text",
                "mime": "text/plain",
                "properties": {},
                "params": dict(req.inputs),
                "seed": None,
                "inputs": [],
            }
        ],
    }


@runner.verb("verify")
def verify(req: Request) -> dict[str, Any]:
    return {
        "assets": [
            {
                "file": path.name,
                "passed": False,
                "metrics": {"match": 0},
                "thresholds": {},
                "verifier": "echo-contrary",
            }
            for path in req.assets
        ]
    }


@runner.verb("doctor")
def doctor(req: Request) -> dict[str, Any]:
    return {"checks": [{"name": "runner", "ok": True, "detail": "ready", "fix": ""}]}


runner.main()
'''

#: A runner whose verify verb exits 0 without ever writing a result file.
SILENT_VERIFY_RUNNER = '''"""Echo run; verify exits 0 but writes no result file."""

from __future__ import annotations

import sys
from typing import Any

from facet_runner_sdk import Request, Runner

runner = Runner()


@runner.verb("run")
def run(req: Request) -> dict[str, Any]:
    text = str(req.inputs["text"])
    repeat = int(req.inputs.get("repeat", 1))
    (req.out_dir / "echo.txt").write_text(text * repeat, encoding="utf-8")
    return {
        "tool": {"name": "echo", "version": "0.1.0"},
        "assets": [
            {
                "file": "echo.txt",
                "name": "echo",
                "kind": "text",
                "mime": "text/plain",
                "properties": {},
                "params": {},
                "seed": None,
                "inputs": [],
            }
        ],
    }


@runner.verb("verify")
def verify(req: Request) -> dict[str, Any]:
    sys.exit(0)


@runner.verb("doctor")
def doctor(req: Request) -> dict[str, Any]:
    return {"checks": [{"name": "runner", "ok": True, "detail": "ready", "fix": ""}]}


runner.main()
'''

#: A runner that prints to stderr and dies before writing any result.
CRASHING_RUNNER = '''"""Echo run that dies before the result file."""

from __future__ import annotations

import sys
from typing import Any

from facet_runner_sdk import Request, Runner

runner = Runner()


@runner.verb("run")
def run(req: Request) -> dict[str, Any]:
    print("boom happened", file=sys.stderr)
    raise SystemExit(1)


@runner.verb("doctor")
def doctor(req: Request) -> dict[str, Any]:
    return {"checks": [{"name": "runner", "ok": True, "detail": "ready", "fix": ""}]}


runner.main()
'''

#: A runner that reports its process group, then sleeps until killed.
SLEEPING_RUNNER = '''"""Echo run that reports its process group and then sleeps."""

from __future__ import annotations

import os
import time
from typing import Any

from facet_runner_sdk import Request, Runner

runner = Runner()


@runner.verb("run")
def run(req: Request) -> dict[str, Any]:
    (req.out_dir / "pgid.txt").write_text(str(os.getpgid(0)), encoding="utf-8")
    time.sleep(600)
    return {"tool": {"name": "echo", "version": "0.1.0"}, "assets": []}


@runner.verb("doctor")
def doctor(req: Request) -> dict[str, Any]:
    return {"checks": [{"name": "runner", "ok": True, "detail": "ready", "fix": ""}]}


runner.main()
'''

#: A runner whose one asset is named like the piece's own input image.
COLLIDING_RUNNER = '''"""Echo run; its asset lands on the piece's own input."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from facet_runner_sdk import Request, Runner

runner = Runner()


@runner.verb("run")
def run(req: Request) -> dict[str, Any]:
    image = Path(str(req.inputs["image"]))
    (req.out_dir / image.name).write_bytes(b"collided")
    return {
        "tool": {"name": "echo", "version": "0.1.0"},
        "assets": [
            {
                "file": image.name,
                "name": "lamina",
                "kind": "image",
                "mime": "image/png",
                "properties": {},
                "params": {},
                "seed": None,
                "inputs": [str(image)],
            }
        ],
    }


@runner.verb("doctor")
def doctor(req: Request) -> dict[str, Any]:
    return {"checks": [{"name": "runner", "ok": True, "detail": "ready", "fix": ""}]}


runner.main()
'''

#: A runner that writes into its input file while producing an unrelated asset.
MUTATING_RUNNER = '''"""Echo run; modifies its input in place, makes an unrelated asset."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from facet_runner_sdk import Request, Runner

runner = Runner()


@runner.verb("run")
def run(req: Request) -> dict[str, Any]:
    image = Path(str(req.inputs["image"]))
    image.write_bytes(b"mutated")
    (req.out_dir / "out.txt").write_text("made", encoding="utf-8")
    return {
        "tool": {"name": "echo", "version": "0.1.0"},
        "assets": [
            {
                "file": "out.txt",
                "name": "out",
                "kind": "text",
                "mime": "text/plain",
                "properties": {},
                "params": {},
                "seed": None,
                "inputs": [str(image)],
            }
        ],
    }


@runner.verb("doctor")
def doctor(req: Request) -> dict[str, Any]:
    return {"checks": [{"name": "runner", "ok": True, "detail": "ready", "fix": ""}]}


runner.main()
'''

#: A runner whose one asset is named like the piece file itself.
PIECE_HIT_RUNNER = '''"""Echo run; its asset lands on the piece file."""

from __future__ import annotations

from typing import Any

from facet_runner_sdk import Request, Runner

runner = Runner()


@runner.verb("run")
def run(req: Request) -> dict[str, Any]:
    (req.out_dir / "piece.toml").write_text('asset = true\\n', encoding="utf-8")
    return {
        "tool": {"name": "echo", "version": "0.1.0"},
        "assets": [
            {
                "file": "piece.toml",
                "name": "piece",
                "kind": "text",
                "mime": "text/plain",
                "properties": {},
                "params": {},
                "seed": None,
                "inputs": [],
            }
        ],
    }


@runner.verb("doctor")
def doctor(req: Request) -> dict[str, Any]:
    return {"checks": [{"name": "runner", "ok": True, "detail": "ready", "fix": ""}]}


runner.main()
'''


#: A runner that renews a secret and then answers with an absent asset.
RENEW_THEN_BREAK_RUNNER = '''"""Echo run; renews a secret, then answers with an absent asset."""

from __future__ import annotations

from typing import Any

from facet_runner_sdk import Request, Runner, renew_secret

runner = Runner()


@runner.verb("run")
def run(req: Request) -> dict[str, Any]:
    renew_secret("rotated", "fresh-value")
    return {
        "tool": {"name": "echo", "version": "0.1.0"},
        "assets": [
            {
                "file": "missing.txt",
                "name": "echo",
                "kind": "text",
                "mime": "text/plain",
                "properties": {},
                "params": {},
                "seed": None,
                "inputs": [],
            }
        ],
    }


@runner.verb("doctor")
def doctor(req: Request) -> dict[str, Any]:
    return {"checks": [{"name": "runner", "ok": True, "detail": "ready", "fix": ""}]}


runner.main()
'''


# --- fixtures and helpers.


@pytest.fixture(scope="module")
def seed_home(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """One home with echo installed; shared by every test in this module."""
    root = tmp_path_factory.mktemp("facet-home-seed")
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
    return root


@pytest.fixture
def facet_home(seed_home: Path, monkeypatch: pytest.MonkeyPatch, _facet_home_tmp: None) -> Path:
    """The shared home, after the per-test temp home has been set and replaced."""
    monkeypatch.setenv("FACET_HOME", str(seed_home))
    monkeypatch.setenv("FACET_REGISTRY", str(FIXTURES))
    return seed_home


@pytest.fixture
def swap_echo_runner(facet_home: Path) -> Iterator[Callable[[str], None]]:
    """Replace the installed echo runner for one test, then restore it.

    The runner a run executes is the copy inside the installed environment
    (``<env>/package/runner.py``), not the registry's file: swapping it there
    keeps the environment complete, so no test triggers a second sync.
    """
    target = facet_home / "envs" / "echo" / "0.1.0" / "package" / "runner.py"
    original = target.read_text(encoding="utf-8")

    def swap(source: str) -> None:
        target.write_text(source, encoding="utf-8")

    yield swap
    target.write_text(original, encoding="utf-8")


def _registry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FACET_REGISTRY", str(FIXTURES))


#: A capability with a ``path`` input, for the input-overwrite tests.
PICK_CAPABILITY = """
[capabilities.pick]
summary = "Take an image as input."
kind = "image"

[capabilities.pick.preview]
viewer = "generic"

[capabilities.pick.inputs.image]
type = "path"
required = true
description = "The image to take."
"""


def _registry_with_pick(
    monkeypatch: pytest.MonkeyPatch, directory: Path, runner: str | None = None
) -> None:
    """A registry copy with ``echo.pick`` (a ``path`` input) on the echo package.

    The manifest edit changes the package fingerprint, so a shared install
    from the base fixtures reads as stale and the run rebuilds it: when
    ``runner`` is given it also replaces the copy's ``runner.py``, because
    only a runner staged from the copy executes after that rebuild.
    """
    target = directory / "registry"
    shutil.copytree(FIXTURES, target)
    manifest = target / "packages" / "echo" / "package.toml"
    manifest.write_text(manifest.read_text(encoding="utf-8") + PICK_CAPABILITY, encoding="utf-8")
    if runner is not None:
        (target / "packages" / "echo" / "runner.py").write_text(runner, encoding="utf-8")
    monkeypatch.setenv("FACET_REGISTRY", str(target))


def _pick_piece(directory: Path) -> Path:
    piece = directory / "piece.toml"
    piece.write_text('[inputs]\nimage = "lamina.png"\n', encoding="utf-8")
    return piece


def _piece(directory: Path, *, text: str = "hello", repeat: int = 2, extra: str = "") -> Path:
    piece = directory / "piece.toml"
    piece.write_text(f'[inputs]\ntext = "{text}"\nrepeat = {repeat}\n{extra}', encoding="utf-8")
    return piece


def _envelope(capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    """The single JSON document facet printed on stdout."""
    captured = capsys.readouterr()
    parsed: Any = json.loads(captured.out)
    assert isinstance(parsed, dict)
    return parsed


def _error(envelope: dict[str, Any]) -> dict[str, Any]:
    assert envelope["ok"] is False
    error: dict[str, Any] = envelope["error"]
    return error


def _asset_payload(file_name: str = "echo.txt") -> dict[str, Any]:
    return {
        "file": file_name,
        "name": "echo",
        "kind": "text",
        "mime": "text/plain",
        "properties": {},
        "params": {},
        "seed": None,
        "inputs": [],
    }


# --- the end-to-end paths (FR7).


def test_run_echo_writes_the_asset_and_a_passed_record(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    facet_home: Path,
) -> None:
    _registry(monkeypatch)
    piece = _piece(tmp_path)
    out = tmp_path / "out"

    code = main(["run", "echo.text", str(piece), "--out", str(out), "--json"])
    envelope = _envelope(capsys)
    assert code == 0
    assert envelope["ok"] is True
    data = envelope["data"]
    assert data["capability"] == "echo.text"
    assert data["out_dir"] == str(out)
    assert data["pulled"] is False
    assert data["downloaded_bytes"] == 0
    assert "warnings" not in data
    assert (out / "echo.txt").read_text(encoding="utf-8") == "hellohello"
    assert list(out.glob(".facet-tmp-*")) == []

    stored = json.loads((out / "echo.txt.facet.json").read_text(encoding="utf-8"))
    assert data["assets"] == [stored]
    assert record.verify_integrity(out / "echo.txt") is True
    assert stored["name"] == "echo"
    assert stored["kind"] == "text"
    assert stored["mime"] == "text/plain"
    assert stored["path"] == "echo.txt"
    assert stored["verification"] == {
        "status": "passed",
        "metrics": {"match": 1},
        "thresholds": {},
        "verifier": "echo-content",
    }
    provenance = stored["provenance"]
    package = load_registry(FIXTURES).packages["echo"]
    assert provenance["capability"] == "echo.text"
    assert provenance["package"] == {
        "name": "echo",
        "version": "0.1.0",
        "lock_sha256": package.lock_sha256,
    }
    assert provenance["tool"] == {"name": "echo", "version": "0.1.0"}
    assert provenance["params"] == {"text": "hello", "repeat": 2}
    assert provenance["seed"] is None
    license_section = stored["license"]
    assert license_section["tools"] == [{"subject": "echo", "spdx": "Apache-2.0"}]
    assert license_section["models"] == []
    assert license_section["accepted"] == []
    assert license_section["commercial_use"] is True


def test_a_run_renewal_warning_survives_a_later_step_failure(
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    facet_home: Path,
    swap_echo_runner: Callable[[str], None],
) -> None:
    """The verb stored a renewal; the result it answered breaks, so say both."""
    swap_echo_runner(RENEW_THEN_BREAK_RUNNER)
    piece = _piece(tmp_path)
    out = tmp_path / "out"

    code = main(["run", "echo.text", str(piece), "--out", str(out), "--json"])
    error = _envelope(capsys)["error"]
    assert code == EXIT_RUNNER_FAILED
    assert error["code"] == "runner_failed"
    assert error["details"]["warnings"] == ["echo renewed undeclared secret rotated (skipped)"]
    assert list((facet_home / "tmp").glob(".facet-renewals-*")) == []


def test_run_verify_failure_exits_3_and_keeps_asset_and_record(
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    facet_home: Path,
    swap_echo_runner: Callable[[str], None],
) -> None:
    swap_echo_runner(FAIL_VERIFY_RUNNER)
    piece = _piece(tmp_path)
    out = tmp_path / "out"

    code = main(["run", "echo.text", str(piece), "--out", str(out), "--json"])
    envelope = _envelope(capsys)
    assert code == EXIT_VERIFICATION_FAILED
    # The envelope reports the failure and still carries every record.
    assert envelope["ok"] is False
    error = envelope["error"]
    assert error["code"] == "verification_failed"
    assert error["message"] == (
        f"1 of 1 assets failed verification: {out}/echo.txt (echo-contrary: match=0). "
        f"Delivered to {out}."
    )
    assert error["details"] == {"assets": [str(out / "echo.txt")]}
    assert error["hint"] == f"facet check {out}/echo.txt"
    stored = json.loads((out / "echo.txt.facet.json").read_text(encoding="utf-8"))
    assert envelope["data"]["assets"] == [stored]
    assert (out / "echo.txt").read_text(encoding="utf-8") == "hellohello"
    assert stored["verification"]["status"] == "failed"
    assert stored["verification"]["metrics"] == {"match": 0}
    assert stored["verification"]["verifier"] == "echo-contrary"
    assert record.verify_integrity(out / "echo.txt") is True
    assert list(out.glob(".facet-tmp-*")) == []


def test_run_no_verify_records_skipped_and_default_out_is_the_piece_dir(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    facet_home: Path,
) -> None:
    _registry(monkeypatch)
    piece_dir = tmp_path / "pieces"
    piece_dir.mkdir()
    piece = _piece(piece_dir)

    code = main(["run", "echo.text", str(piece), "--no-verify", "--json"])
    envelope = _envelope(capsys)
    assert code == 0
    assert envelope["data"]["out_dir"] == str(piece_dir)
    stored = json.loads((piece_dir / "echo.txt.facet.json").read_text(encoding="utf-8"))
    assert stored["verification"]["status"] == "skipped"


def test_run_pulls_a_fresh_home_first(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    facet_home: Path,
) -> None:
    monkeypatch.setenv("FACET_HOME", str(tmp_path / "fresh-home"))
    _registry(monkeypatch)
    piece = _piece(tmp_path)
    out = tmp_path / "out"

    code = main(["run", "echo.text", str(piece), "--out", str(out), "--json"])
    captured = capsys.readouterr()
    envelope = json.loads(captured.out)
    assert code == 0
    assert envelope["data"]["pulled"] is True
    assert envelope["data"]["downloaded_bytes"] == 0
    # With --json nothing extra reaches stdout, and stderr draws no line either.
    assert "total to download 0 bytes" not in captured.err
    assert (out / "echo.txt").is_file()


def test_run_install_draws_progress_lines_instead_of_the_transcript(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("FACET_HOME", str(tmp_path / "fresh-home"))
    _registry(monkeypatch)
    piece = _piece(tmp_path)
    out = tmp_path / "out"

    code = main(["run", "echo.text", str(piece), "--out", str(out)])
    err = capsys.readouterr().err
    assert code == 0
    # The same phase lines `facet pull` draws for a pipe, and no transcript.
    assert "start environment" in err
    assert "end ✓ environment" in err
    assert "total to download" not in err
    # And the line that says which package those checks belonged to.
    lines = err.splitlines()
    assert "→ echo 0.1.0" in lines
    assert any(line.startswith("✓ echo 0.1.0   already present") for line in lines)


def test_run_install_transcript_is_back_with_verbose(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("FACET_HOME", str(tmp_path / "fresh-home"))
    _registry(monkeypatch)
    piece = _piece(tmp_path)
    out = tmp_path / "out"

    code = main(["run", "echo.text", str(piece), "--out", str(out), "--verbose"])
    err = capsys.readouterr().err
    assert code == 0
    assert "total to download" in err
    assert "start " not in err


def test_run_no_pull_on_a_fresh_home_is_not_installed(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("FACET_HOME", str(tmp_path / "fresh-home"))
    _registry(monkeypatch)
    piece = _piece(tmp_path)

    code = main(["run", "echo.text", str(piece), "--no-pull", "--json"])
    error = _error(_envelope(capsys))
    assert code == EXIT_NOT_INSTALLED
    assert error["code"] == "not_installed"
    assert list((tmp_path / "fresh-home" / "envs").glob("*/*")) == []


def test_run_no_pull_refuses_a_package_changed_since_install(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, facet_home: Path
) -> None:
    assert facet_home.is_dir()
    home = Home.from_env()
    marker = home.env_dir("echo", "0.1.0") / ".package"
    original = marker.read_bytes()
    marker.unlink()
    try:
        code = main(["run", "echo.text", str(_piece(tmp_path)), "--no-pull", "--json"])
        error = _error(_envelope(capsys))
    finally:
        marker.write_bytes(original)
    assert code == EXIT_NOT_INSTALLED
    assert error["code"] == "not_installed"
    assert error["message"] == "echo 0.1.0 changed in the registry since it was installed"
    assert error["hint"] == "run facet pull echo, or drop --no-pull"


def test_run_pulls_a_package_changed_since_install(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("FACET_HOME", str(tmp_path / "fresh-home"))
    registry_copy = tmp_path / "registry"
    shutil.copytree(FIXTURES, registry_copy)
    monkeypatch.setenv("FACET_REGISTRY", str(registry_copy))
    home = Home.from_env()
    piece = _piece(tmp_path)
    out = tmp_path / "out"
    assert main(["run", "echo.text", str(piece), "--out", str(out), "--json"]) == 0
    assert _envelope(capsys)["data"]["pulled"] is True

    skill = registry_copy / "packages" / "echo" / "skill" / "SKILL.md"
    edited = skill.read_text(encoding="utf-8") + "\nEdited in the registry.\n"
    skill.write_text(edited, encoding="utf-8")

    out_next = tmp_path / "out-next"
    code = main(["run", "echo.text", str(piece), "--out", str(out_next), "--json"])
    assert code == 0
    assert _envelope(capsys)["data"]["pulled"] is True
    staged = home.env_dir("echo", "0.1.0") / "package" / "skill" / "SKILL.md"
    assert staged.read_text(encoding="utf-8") == edited


def test_run_refuses_a_machine_that_cannot_before_pulling(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("FACET_HOME", str(tmp_path / "fresh-home"))
    _registry(monkeypatch)
    monkeypatch.setattr(doctor_module, "mem_total_gb", lambda: 0.05)
    piece = _piece(tmp_path)

    code = main(["run", "echo.text", str(piece), "--no-pull", "--json"])
    error = _error(_envelope(capsys))
    assert code == EXIT_MACHINE_CANNOT
    assert error["code"] == "machine_cannot"
    # The gate ran before the pull/not-installed decision; nothing was installed.
    assert list((tmp_path / "fresh-home" / "envs").glob("*/*")) == []


def test_run_with_a_bogus_piece_key_is_invalid_input(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    facet_home: Path,
) -> None:
    _registry(monkeypatch)
    piece = _piece(tmp_path, extra='bogus = "nope"\n')

    code = main(["run", "echo.text", str(piece), "--json"])
    error = _error(_envelope(capsys))
    assert code == EXIT_INVALID_INPUT
    assert error["code"] == "invalid_input"
    assert {"field": "bogus", "problem": "unknown"} in error["details"]["errors"]


def test_run_with_an_unknown_capability_lists_the_known_ids(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    facet_home: Path,
) -> None:
    _registry(monkeypatch)
    piece = _piece(tmp_path)

    code = main(["run", "nope.thing", str(piece), "--json"])
    error = _error(_envelope(capsys))
    assert code == EXIT_INVALID_INPUT
    assert "echo.text" in error["details"]["known"]


def test_run_reads_a_json_piece_from_stdin(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    facet_home: Path,
) -> None:
    _registry(monkeypatch)
    out = tmp_path / "out"
    payload = json.dumps({"inputs": {"text": "yo", "repeat": 3}})
    monkeypatch.setattr(sys, "stdin", io.StringIO(payload))

    code = main(["run", "echo.text", "-", "--out", str(out), "--json"])
    envelope = _envelope(capsys)
    assert code == 0
    assert envelope["data"]["out_dir"] == str(out)
    assert (out / "echo.txt").read_text(encoding="utf-8") == "yoyoyo"


def test_run_runner_exit_1_is_runner_failed_with_its_output(
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    facet_home: Path,
    swap_echo_runner: Callable[[str], None],
) -> None:
    swap_echo_runner(CRASHING_RUNNER)
    piece = _piece(tmp_path)
    out = tmp_path / "out"

    code = main(["run", "echo.text", str(piece), "--out", str(out), "--json"])
    error = _error(_envelope(capsys))
    assert code == EXIT_RUNNER_FAILED
    assert error["code"] == "runner_failed"
    assert "exit code 1" in error["message"]
    assert "boom happened" in error["details"]["output"]
    assert Path(error["details"]["log"]).is_file()
    # No file was produced, so the temp dir is removed, not kept.
    assert list(out.glob(".facet-tmp-*")) == []


def _unit_inv(tmp_path: Path) -> runner.Invocation:
    package = load_registry(FIXTURES).packages["echo"]
    temp_dir = tmp_path / "tmp"
    temp_dir.mkdir(parents=True, exist_ok=True)
    return runner.Invocation(package, Home(tmp_path), tmp_path, temp_dir, "run-1")


def test_call_exit_2_is_invalid_input(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    inv = _unit_inv(tmp_path)

    def fake_run_client(
        _inv: runner.Invocation, _verb: str, _argv: Any, tail: Any, _server_url: Any
    ) -> int:
        tail.append("noise\n")
        tail.append("error: bad crs\n")
        return 2

    monkeypatch.setattr(runner, "_run_client", fake_run_client)
    request = runner.make_request("run", "echo.text", {}, tmp_path, tmp_path, {})
    with pytest.raises(FacetError) as excinfo:
        runner.call(inv, "run", request)
    err = excinfo.value
    assert err.code == "invalid_input"
    assert "bad crs" in err.message
    assert "bad crs" in str(err.details.get("output", ""))
    assert Path(str(err.details.get("log", ""))).name != ""
    assert Path(str(err.details.get("temp", ""))).name != ""


def test_call_exit_2_without_error_line_uses_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    inv = _unit_inv(tmp_path)

    def fake_run_client(
        _inv: runner.Invocation, _verb: str, _argv: Any, tail: Any, _server_url: Any
    ) -> int:
        tail.append("some warning\n")
        return 2

    monkeypatch.setattr(runner, "_run_client", fake_run_client)
    request = runner.make_request("run", "echo.text", {}, tmp_path, tmp_path, {})
    with pytest.raises(FacetError) as excinfo:
        runner.call(inv, "run", request)
    assert excinfo.value.code == "invalid_input"
    assert excinfo.value.message == "runner run rejected the input"


def test_call_exit_1_is_runner_failed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    inv = _unit_inv(tmp_path)

    def fake_run_client(
        _inv: runner.Invocation, _verb: str, _argv: Any, tail: Any, _server_url: Any
    ) -> int:
        tail.append("error: boom\n")
        return 1

    monkeypatch.setattr(runner, "_run_client", fake_run_client)
    request = runner.make_request("run", "echo.text", {}, tmp_path, tmp_path, {})
    with pytest.raises(FacetError) as excinfo:
        runner.call(inv, "run", request)
    err = excinfo.value
    assert err.code == "runner_failed"
    assert "exit code 1" in err.message


def test_run_verify_exit_0_without_a_result_is_runner_failed(
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    facet_home: Path,
    swap_echo_runner: Callable[[str], None],
) -> None:
    """The run verb's result is never misread as the verify verb's answer."""
    swap_echo_runner(SILENT_VERIFY_RUNNER)
    piece = _piece(tmp_path)
    out = tmp_path / "out"

    code = main(["run", "echo.text", str(piece), "--out", str(out), "--json"])
    error = _error(_envelope(capsys))
    assert code == EXIT_RUNNER_FAILED
    assert error["code"] == "runner_failed"
    assert "wrote no result file" in error["message"]


# --- inputs are protected and hashed before the run (FR1, FR2).


def test_run_refuses_an_asset_that_would_overwrite_an_input(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    facet_home: Path,
    swap_echo_runner: Callable[[str], None],
) -> None:
    _registry_with_pick(monkeypatch, tmp_path, COLLIDING_RUNNER)
    swap_echo_runner(COLLIDING_RUNNER)
    image = tmp_path / "lamina.png"
    image.write_bytes(b"original")
    piece = _pick_piece(tmp_path)

    code = main(["run", "echo.pick", str(piece), "--no-verify", "--json"])
    error = _error(_envelope(capsys))
    assert code == EXIT_INVALID_INPUT
    assert error["code"] == "invalid_input"
    assert "would overwrite input" in error["message"]
    assert error["details"]["asset"] == "lamina.png"
    assert Path(error["details"]["input"]) == image
    # Nothing was moved: the input's bytes are untouched, no record was
    # written, and the temp dir is kept with the produced file in it.
    assert image.read_bytes() == b"original"
    assert not (tmp_path / "lamina.png.facet.json").exists()
    kept = list(tmp_path.glob(".facet-tmp-*"))
    assert len(kept) == 1
    assert (kept[0] / "lamina.png").read_bytes() == b"collided"


def test_run_hashes_inputs_before_the_runner(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    facet_home: Path,
    swap_echo_runner: Callable[[str], None],
) -> None:
    _registry_with_pick(monkeypatch, tmp_path, MUTATING_RUNNER)
    swap_echo_runner(MUTATING_RUNNER)
    image = tmp_path / "lamina.png"
    image.write_bytes(b"before")
    piece = _pick_piece(tmp_path)
    out = tmp_path / "out"

    code = main(["run", "echo.pick", str(piece), "--out", str(out), "--no-verify", "--json"])
    envelope = _envelope(capsys)
    assert code == 0
    # The runner changed the input in place, but the record describes the
    # input as it was when the run started.
    assert image.read_bytes() == b"mutated"
    stored = json.loads((out / "out.txt.facet.json").read_text(encoding="utf-8"))
    assert envelope["data"]["assets"] == [stored]
    inputs = stored["provenance"]["inputs"]
    assert inputs[0]["id"] == f"sha256:{hashlib.sha256(b'before').hexdigest()}"
    assert (out / inputs[0]["path"]).resolve() == image


def test_run_refuses_overwriting_the_piece(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    facet_home: Path,
    swap_echo_runner: Callable[[str], None],
) -> None:
    _registry(monkeypatch)
    # An earlier test may have restaged the shared install from another
    # registry copy; pull first so the install matches this registry, then
    # swap the runner into the install the run will actually use.
    assert main(["pull", "echo", "--json"]) == 0
    capsys.readouterr()
    swap_echo_runner(PIECE_HIT_RUNNER)
    piece = _piece(tmp_path)
    original = piece.read_bytes()

    code = main(["run", "echo.text", str(piece), "--no-verify", "--json"])
    error = _error(_envelope(capsys))
    assert code == EXIT_INVALID_INPUT
    assert error["code"] == "invalid_input"
    assert "would overwrite input" in error["message"]
    assert Path(error["details"]["input"]) == piece
    assert piece.read_bytes() == original
    assert not (tmp_path / "piece.toml.facet.json").exists()
    assert list(tmp_path.glob(".facet-tmp-*")) != []


# --- facet killed mid-run and the runner timeout (FR3, FR7).


def _facet_process(piece: Path, out: Path, extra: list[str], home: Path) -> subprocess.Popen[str]:
    argv = [
        sys.executable,
        "-m",
        "facetmedia",
        "run",
        "echo.text",
        str(piece),
        "--out",
        str(out),
        "--json",
        *extra,
    ]
    return subprocess.Popen(
        argv,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=dict(os.environ, FACET_HOME=str(home)),
        cwd=str(home),
    )


def _wait_for_pgid(process: subprocess.Popen[str], out: Path) -> int:
    """The runner's process group, once it has reported it; else fail."""
    deadline = time.monotonic() + 120.0
    while time.monotonic() < deadline:
        matches = list(out.glob(".facet-tmp-*/pgid.txt"))
        if matches:
            return int(matches[0].read_text(encoding="utf-8").strip())
        if process.poll() is not None:
            stdout, stderr = process.communicate()
            pytest.fail(f"facet exited {process.returncode} early:\n{stdout}\n{stderr}")
        time.sleep(0.2)
    process.kill()
    pytest.fail("the runner never reported its process group")


def _assert_group_gone(pgid: int) -> None:
    """The whole group must be dead within 12 s of the signal (FR7)."""
    deadline = time.monotonic() + 12.0
    while time.monotonic() < deadline:
        try:
            os.killpg(pgid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.2)
    pytest.fail(f"the runner's process group {pgid} is still alive")


def test_killing_facet_mid_run_leaves_no_runner_process(
    tmp_path: Path,
    facet_home: Path,
    swap_echo_runner: Callable[[str], None],
) -> None:
    swap_echo_runner(SLEEPING_RUNNER)
    piece = _piece(tmp_path)
    out = tmp_path / "out"

    process = _facet_process(piece, out, [], facet_home)
    pgid = _wait_for_pgid(process, out)
    process.send_signal(signal.SIGTERM)
    stdout, _ = process.communicate(timeout=60)
    assert process.returncode == EXIT_RUNNER_FAILED
    envelope = json.loads(stdout)
    assert envelope["error"]["code"] == "runner_failed"
    _assert_group_gone(pgid)


def test_runner_timeout_kills_the_group_and_exits_9(
    tmp_path: Path,
    facet_home: Path,
    swap_echo_runner: Callable[[str], None],
) -> None:
    swap_echo_runner(SLEEPING_RUNNER)
    piece = _piece(tmp_path)
    out = tmp_path / "out"

    process = _facet_process(piece, out, ["--timeout", "2"], facet_home)
    pgid = _wait_for_pgid(process, out)
    stdout, _ = process.communicate(timeout=120)
    assert process.returncode == EXIT_RUNNER_FAILED
    envelope = json.loads(stdout)
    assert "did not finish within 2" in envelope["error"]["message"]
    _assert_group_gone(pgid)


def test_second_sigint_inside_kill_group_returns_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A second Ctrl-C inside ``_kill_group`` never escapes as an error."""
    package = load_registry(FIXTURES).packages["echo"]
    inv = runner.Invocation(package, Home(tmp_path), tmp_path, tmp_path, "run-1")

    class _FakeProcess:
        pid = 424242

        def __init__(self) -> None:
            self.waits = 0

        def wait(self, timeout: float | None = None) -> int:
            self.waits += 1
            if self.waits == 1:
                raise runner.RunnerInterruptedError(signal.SIGINT)
            return 0

    sent: list[int] = []
    monkeypatch.setattr(runner, "_signal_group", lambda pgid, sig: sent.append(sig))
    alive = iter([True, False])
    monkeypatch.setattr(runner, "_group_alive", lambda pgid: next(alive))

    def fake_sleep(seconds: float) -> None:
        # The trap turns a signal into a raise; an ignored signal stays silent.
        if signal.getsignal(signal.SIGINT) is not signal.SIG_IGN:
            raise runner.RunnerInterruptedError(signal.SIGINT)

    monkeypatch.setattr(runner.time, "sleep", fake_sleep)
    with pytest.raises(FacetError) as excinfo:
        runner._wait(inv, _FakeProcess(), "auth", deque())  # type: ignore[arg-type]
    assert excinfo.value.code == "runner_failed"
    assert excinfo.value.message == "the auth run was interrupted; the runner was terminated"
    assert sent == [signal.SIGTERM, signal.SIGKILL]


# --- the runner protocol's unit tests (no subprocess, no network).


def test_build_argv_substitutes_the_default_template(tmp_path: Path) -> None:
    package = load_registry(FIXTURES).packages["echo"]
    argv = runner.build_argv(
        package, Home(tmp_path), Path("/env"), "run", Path("/tmp/in"), Path("/tmp/out")
    )
    assert argv == [
        "/env/venv/bin/python",
        "-I",
        "-u",
        "/env/package/runner.py",
        "run",
        "--input",
        "/tmp/in",
        "--result",
        "/tmp/out",
    ]


def test_default_template_starts_python_unbuffered(tmp_path: Path) -> None:
    """`-u` sits right after `-I`: isolated mode ignores `PYTHONUNBUFFERED`."""
    package = load_registry(FIXTURES).packages["echo"]
    argv = runner.build_argv(
        package, Home(tmp_path), Path("/env"), "run", Path("/tmp/in"), Path("/tmp/out")
    )
    assert argv[argv.index("-I") + 1] == "-u"


def test_default_template_streams_a_line_before_the_runner_exits(tmp_path: Path) -> None:
    """A print without flush is visible while the runner still sleeps."""
    package = load_registry(FIXTURES).packages["echo"]
    staged = tmp_path / "env" / "package"
    staged.mkdir(parents=True)
    staged.joinpath(package.entry).write_text(
        "import time\nprint('hello')\ntime.sleep(30)\n", encoding="utf-8"
    )
    argv = runner.build_argv(
        package,
        Home(tmp_path),
        tmp_path / "env",
        "run",
        tmp_path / "in",
        tmp_path / "out",
    )
    argv[0] = sys.executable
    process = subprocess.Popen(argv, stdout=subprocess.PIPE, text=True, encoding="utf-8")
    try:
        assert process.stdout is not None
        ready, _, _ = select.select([process.stdout], [], [], 10)
        assert ready, "no runner line within 10s"
        assert process.stdout.readline().strip() == "hello"
        assert process.poll() is None
    finally:
        process.kill()
        process.wait(timeout=10)


def test_model_paths_map_ids_onto_models_direct(tmp_path: Path) -> None:
    package = load_registry(FIXTURES).packages["echo"]
    assert runner.model_paths(package, Home(tmp_path)) == {}


def test_make_request_lists_assets_only_for_verify(tmp_path: Path) -> None:
    models = {"m": tmp_path / "m.bin"}
    run_request = runner.make_request("run", "echo.text", {}, tmp_path, tmp_path, models)
    assert run_request["protocol"] == 1
    assert run_request["verb"] == "run"
    assert run_request["assets"] == []
    assert run_request["renewals_file"] == ""
    verify_request = runner.make_request(
        "verify", "echo.text", {}, tmp_path, tmp_path, models, [tmp_path / "x.txt"]
    )
    assert verify_request["assets"] == [str(tmp_path / "x.txt")]
    assert verify_request["renewals_file"] == ""


def test_parse_run_result_rejects_a_listed_but_absent_file(tmp_path: Path) -> None:
    result = {"tool": {"name": "echo", "version": "0.1.0"}, "assets": [_asset_payload()]}
    with pytest.raises(FacetError) as excinfo:
        runner.parse_run_result(result, tmp_path)
    assert excinfo.value.code == "runner_failed"
    assert "not in" in excinfo.value.message


@pytest.mark.parametrize(
    "file_name", ["sub/echo.txt", "../echo.txt", "", ".facet-request"], ids=repr
)
def test_parse_run_result_requires_a_plain_bare_name(tmp_path: Path, file_name: str) -> None:
    (tmp_path / "echo.txt").write_text("hello", encoding="utf-8")
    result = {
        "tool": {"name": "echo", "version": "0.1.0"},
        "assets": [_asset_payload(file_name)],
    }
    with pytest.raises(FacetError) as excinfo:
        runner.parse_run_result(result, tmp_path)
    assert excinfo.value.code == "runner_failed"


def test_parse_run_result_parses_a_valid_asset(tmp_path: Path) -> None:
    (tmp_path / "echo.txt").write_text("hello", encoding="utf-8")
    payload = _asset_payload()
    payload["properties"] = {"chars": 5}
    payload["seed"] = SEED
    payload["inputs"] = ["/piece/ref.txt"]
    result = {"tool": {"name": "echo", "version": "0.1.0"}, "assets": [payload]}
    tool, assets = runner.parse_run_result(result, tmp_path)
    assert tool == {"name": "echo", "version": "0.1.0"}
    assert len(assets) == 1
    asset = assets[0]
    assert (asset.file, asset.name, asset.kind, asset.mime) == (
        "echo.txt",
        "echo",
        "text",
        "text/plain",
    )
    assert asset.properties == {"chars": 5}
    assert asset.seed == SEED
    assert asset.inputs == ("/piece/ref.txt",)


@pytest.mark.parametrize(
    "result",
    [
        {"assets": []},
        {"tool": {"name": "echo", "version": "0.1.0"}, "assets": "nope"},
        {"tool": {}, "assets": []},
    ],
    ids=["no-tool", "assets-not-list", "tool-without-name"],
)
def test_parse_run_result_rejects_a_broken_result(tmp_path: Path, result: dict[str, Any]) -> None:
    with pytest.raises(FacetError) as excinfo:
        runner.parse_run_result(result, tmp_path)
    assert excinfo.value.code == "runner_failed"


def test_parse_verify_result_requires_every_asset(tmp_path: Path) -> None:
    asset = runner.RunAsset(file="echo.txt", name="echo", kind="text", mime="text/plain")
    entry = {
        "file": "other.txt",
        "passed": True,
        "metrics": {},
        "thresholds": {},
        "verifier": "v",
    }
    with pytest.raises(FacetError) as excinfo:
        runner.parse_verify_result({"assets": [entry]}, [asset], tmp_path)
    assert excinfo.value.code == "runner_failed"
    assert "misses echo.txt" in excinfo.value.message

    entry["file"] = "echo.txt"
    verdicts = runner.parse_verify_result({"assets": [entry]}, [asset], tmp_path)
    assert verdicts["echo.txt"].passed is True
    assert verdicts["echo.txt"].verifier == "v"


def test_runner_env_hides_the_gpu_when_the_manifest_says_so(tmp_path: Path) -> None:
    package = load_registry(FIXTURES).packages["echo"]
    env_vars = runner.runner_env(Home(tmp_path), package)
    assert env_vars["CUDA_VISIBLE_DEVICES"] == ""
    assert env_vars["FACET_MODELS"].endswith("/models/direct")


def test_runner_env_runs_the_runner_unbuffered(tmp_path: Path) -> None:
    package = load_registry(FIXTURES).packages["echo"]
    assert runner.runner_env(Home(tmp_path), package)["PYTHONUNBUFFERED"] == "1"


def _server_invocation(tmp_path: Path, env: tuple[tuple[str, str], ...] = ()) -> runner.Invocation:
    package = load_registry(FIXTURES).packages["echo"]
    hosted = dataclasses.replace(
        package,
        server=Server(
            repo="https://example.com/server.git",
            rev="v1",
            requirements="requirements.txt",
            launch=("serve",),
            health_url="http://127.0.0.1:{PORT}/health",
            env=env,
        ),
    )
    return runner.Invocation(hosted, Home(tmp_path), tmp_path, tmp_path, "run-1")


def test_server_env_keeps_the_runner_unbuffered(tmp_path: Path) -> None:
    assert runner._server_env(_server_invocation(tmp_path), 8123)["PYTHONUNBUFFERED"] == "1"


def test_server_env_wins_over_a_manifest_pythonunbuffered(tmp_path: Path) -> None:
    inv = _server_invocation(tmp_path, env=(("PYTHONUNBUFFERED", "0"),))
    assert runner._server_env(inv, 8123)["PYTHONUNBUFFERED"] == "1"


def test_runner_env_overrides_an_inherited_pythonunbuffered_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PYTHONUNBUFFERED", "0")
    package = load_registry(FIXTURES).packages["echo"]
    assert runner.runner_env(Home(tmp_path), package)["PYTHONUNBUFFERED"] == "1"
    assert runner._server_env(_server_invocation(tmp_path), 8123)["PYTHONUNBUFFERED"] == "1"


def test_stream_shows_each_line_before_the_runner_exits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A runner line is on facet's stderr while the runner still runs."""
    secret = "live-stream-secret-value"
    read_fd, write_fd = os.pipe()
    write_file = os.fdopen(write_fd, "w", buffering=8192)
    monkeypatch.setattr(sys, "stderr", write_file)
    process = subprocess.Popen(
        [
            sys.executable,
            "-c",
            f"print('signed in {secret}', flush=True); import time; time.sleep(30)",
        ],
        stdout=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    assert process.stdout is not None
    tail: deque[str] = deque(maxlen=10)
    worker = threading.Thread(target=runner._stream, args=(process.stdout, tail, (secret,)))
    worker.start()
    try:
        seen = ""
        deadline = time.monotonic() + 10
        while "***" not in seen and time.monotonic() < deadline:
            ready, _, _ = select.select([read_fd], [], [], 0.5)
            if ready:
                seen += os.read(read_fd, 65536).decode("utf-8")
        assert "***" in seen
        assert secret not in seen
        assert process.poll() is None
    finally:
        process.kill()
        process.wait(timeout=10)
        worker.join(timeout=10)
        write_file.close()
        os.close(read_fd)


class _TtyStderr:
    """Capture facet's stderr with a controllable terminal flag."""

    def __init__(self, tty: bool) -> None:
        self.writes: list[str] = []
        self._tty = tty

    def write(self, text: str) -> int:
        self.writes.append(text)
        return len(text)

    def flush(self) -> None:
        pass

    def isatty(self) -> bool:
        return self._tty


def _announce_line(url: str) -> str:
    return f"{runner_sdk.ANNOUNCE_MARKER}{url}\n"


def test_stream_shows_announced_address_unmasked_but_logs_it_masked(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The marker line reaches stderr whole; the tail and log stay masked."""
    secret = "sign-in-client-id-value"
    url = f"https://accounts.example.invalid/sign-in?client_id={secret}"
    stderr = _TtyStderr(tty=False)
    monkeypatch.setattr(sys, "stderr", stderr)
    caplog.set_level("INFO", logger="facetmedia")
    tail: deque[str] = deque(maxlen=10)
    runner._stream(io.StringIO(_announce_line(url)), tail, (secret,), False)
    shown = "".join(stderr.writes)
    assert "open this address and sign in:\n" in shown
    assert f"{url}\n" in shown
    assert "opened in your browser" not in shown
    tailed = "".join(tail)
    assert secret not in tailed
    assert runner_sdk.ANNOUNCE_MARKER not in tailed
    assert "***" in tailed
    assert secret not in caplog.text
    assert runner_sdk.ANNOUNCE_MARKER not in caplog.text


def test_stream_masks_a_plain_line_exactly_as_before(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A line without the marker is masked, kept and shown masked."""
    secret = "plain-line-secret-value"
    stderr = _TtyStderr(tty=False)
    monkeypatch.setattr(sys, "stderr", stderr)
    tail: deque[str] = deque(maxlen=10)
    runner._stream(io.StringIO(f"printed {secret}\n"), tail, (secret,), True)
    assert "".join(stderr.writes) == "printed ***\n"
    assert "".join(tail) == "printed ***\n"


def test_announce_url_refuses_a_plain_http_address(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(ValueError, match="https://"):
        runner_sdk.announce_url("http://accounts.example.invalid/sign-in")
    assert capsys.readouterr().out == ""


def test_announce_url_prints_the_marker_and_the_address(
    capsys: pytest.CaptureFixture[str],
) -> None:
    url = "https://accounts.example.invalid/sign-in?client_id=abc"
    runner_sdk.announce_url(url)
    assert capsys.readouterr().out == f"{runner_sdk.ANNOUNCE_MARKER}{url}\n"


def test_stream_opens_the_announced_address_on_success(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A successful open prints the confirmation line on stderr."""
    opened: list[str] = []

    def fake_open(address: str) -> bool:
        opened.append(address)
        return True

    monkeypatch.setattr("webbrowser.open", fake_open)
    secret = "browser-client-id-value"
    url = f"https://accounts.example.invalid/sign-in?client_id={secret}"
    stderr = _TtyStderr(tty=True)
    monkeypatch.setattr(sys, "stderr", stderr)
    tail: deque[str] = deque(maxlen=10)
    runner._stream(io.StringIO(_announce_line(url)), tail, (secret,), True)
    assert opened == [url]
    shown = "".join(stderr.writes)
    assert url in shown
    assert "opened in your browser\n" in shown
    assert secret not in "".join(tail)


def test_stream_stays_silent_when_no_browser_takes_the_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A refused open prints nothing extra beyond the address itself."""
    monkeypatch.setattr("webbrowser.open", lambda _address: False)
    monkeypatch.setattr("shutil.which", lambda _name: None)
    secret = "refused-client-id-value"
    url = f"https://accounts.example.invalid/sign-in?client_id={secret}"
    stderr = _TtyStderr(tty=True)
    monkeypatch.setattr(sys, "stderr", stderr)
    tail: deque[str] = deque(maxlen=10)
    runner._stream(io.StringIO(_announce_line(url)), tail, (secret,), True)
    shown = "".join(stderr.writes)
    assert url in shown
    assert "opened in your browser" not in shown


def test_stream_never_opens_off_a_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    """Off a terminal the address is shown but no open is attempted."""
    opened: list[str] = []

    def fail_open(address: str) -> bool:
        opened.append(address)
        raise AssertionError("must not open off a terminal")

    monkeypatch.setattr("webbrowser.open", fail_open)
    secret = "off-terminal-client-id"
    url = f"https://accounts.example.invalid/sign-in?client_id={secret}"
    stderr = _TtyStderr(tty=False)
    monkeypatch.setattr(sys, "stderr", stderr)
    tail: deque[str] = deque(maxlen=10)
    runner._stream(io.StringIO(_announce_line(url)), tail, (secret,), True)
    assert url in "".join(stderr.writes)
    assert opened == []


def test_stream_never_opens_when_the_run_disallows_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """allow_open=False (the --json path) shows the address but never opens."""
    opened: list[str] = []

    def fail_open(address: str) -> bool:
        opened.append(address)
        raise AssertionError("must not open when disallowed")

    monkeypatch.setattr("webbrowser.open", fail_open)
    secret = "disallowed-client-id"
    url = f"https://accounts.example.invalid/sign-in?client_id={secret}"
    stderr = _TtyStderr(tty=True)
    monkeypatch.setattr(sys, "stderr", stderr)
    tail: deque[str] = deque(maxlen=10)
    runner._stream(io.StringIO(_announce_line(url)), tail, (secret,), False)
    assert url in "".join(stderr.writes)
    assert opened == []


# --- the SDK's unit tests.


def _sdk_request(tmp_path: Path) -> Path:
    request_file = tmp_path / "request.json"
    request_file.write_text(
        json.dumps(
            {
                "protocol": 1,
                "verb": "run",
                "capability": "echo.text",
                "inputs": {"text": "hi", "repeat": 2},
                "out_dir": str(tmp_path / "out"),
                "piece_dir": str(tmp_path),
                "models": {"m": str(tmp_path / "models" / "m.bin")},
                "assets": [str(tmp_path / "echo.txt")],
            }
        ),
        encoding="utf-8",
    )
    return request_file


def test_sdk_parses_the_request_and_writes_the_result(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    request_file = _sdk_request(tmp_path)
    result_file = tmp_path / "result.json"
    sdk = runner_sdk.Runner()

    @sdk.verb("run")
    def handle(req: runner_sdk.Request) -> dict[str, Any]:
        assert req.verb == "run"
        assert req.capability == "echo.text"
        assert req.protocol == 1
        assert req.inputs == {"text": "hi", "repeat": 2}
        assert req.out_dir == tmp_path / "out"
        assert req.piece_dir == tmp_path
        assert req.model_path("m") == tmp_path / "models" / "m.bin"
        assert req.assets == [tmp_path / "echo.txt"]
        return {"ok": True}

    code = sdk.run(["run", "--input", str(request_file), "--result", str(result_file)])
    assert code == 0
    assert capsys.readouterr().out == ""
    assert json.loads(result_file.read_text(encoding="utf-8")) == {"ok": True}


def test_sdk_model_path_names_what_the_piece_has() -> None:
    request = runner_sdk.Request({"models": {}})
    with pytest.raises(KeyError, match="unknown model"):
        request.model_path("missing")


@pytest.mark.parametrize(
    ("argv", "fragment"),
    [
        ([], "usage"),
        (["run", "--result", "r"], "missing --input"),
        (["run", "--input", "i"], "missing --result"),
        (["run", "--bogus", "x"], "usage"),
    ],
    ids=["empty", "no-input", "no-result", "bogus-flag"],
)
def test_sdk_usage_errors_exit_1(
    capsys: pytest.CaptureFixture[str], argv: list[str], fragment: str
) -> None:
    assert runner_sdk.Runner().run(argv) == 1
    assert fragment in capsys.readouterr().err


def test_sdk_unknown_verb_names_the_known_ones(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    sdk = runner_sdk.Runner()
    request_file = _sdk_request(tmp_path)
    code = sdk.run(["probe", "--input", str(request_file), "--result", str(tmp_path / "r")])
    assert code == 1
    assert "unknown verb: probe" in capsys.readouterr().err


def test_sdk_handler_exception_is_a_traceback_exit_1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    request_file = _sdk_request(tmp_path)
    result_file = tmp_path / "result.json"
    sdk = runner_sdk.Runner()

    @sdk.verb("run")
    def boom(_req: runner_sdk.Request) -> dict[str, Any]:
        raise RuntimeError("kablam")

    code = sdk.run(["run", "--input", str(request_file), "--result", str(result_file)])
    assert code == 1
    captured = capsys.readouterr()
    assert "Traceback" in captured.err
    assert "kablam" in captured.err
    assert not result_file.exists()


def test_sdk_request_file_must_be_an_object(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    request_file = tmp_path / "request.json"
    request_file.write_text("[]", encoding="utf-8")
    result_file = tmp_path / "result.json"
    sdk = runner_sdk.Runner()

    @sdk.verb("run")
    def handle(_req: runner_sdk.Request) -> dict[str, Any]:
        return {}

    code = sdk.run(["run", "--input", str(request_file), "--result", str(result_file)])
    assert code == 1
    assert "not a JSON object" in capsys.readouterr().err
    assert not result_file.exists()


# --- Windows host applications from WSL: absolute paths and WSLENV.


EXE_BINARY = "C:\\Program Files\\Blender Foundation\\Blender 5.2\\blender.exe"


def _hosted_invocation(tmp_path: Path) -> runner.Invocation:
    """An invocation for a host-app package driving a stub application."""
    package = load_registry(FIXTURES).packages["echo"]
    hosted = dataclasses.replace(
        package,
        host_app=HostApp(
            app="blender",
            min_version="4.0",
            config_key="blender.path",
            env="BLENDER_EXE",
        ),
    )
    home = Home(tmp_path)
    return runner.Invocation(hosted, home, tmp_path, tmp_path, "run-1")


def _resolve_as(path: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        config_module,
        "resolve",
        lambda _home, _app: config_module.HostAppPath(path, "config blender.path"),
    )


@pytest.mark.parametrize("verb", ["run", "verify", "preview", "doctor"])
def test_make_request_writes_absolute_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, verb: str
) -> None:
    monkeypatch.chdir(tmp_path)
    request = runner.make_request(
        verb, "echo.text", {}, Path("build_foto"), Path("build_foto") / ".facet-tmp-x", {}
    )
    assert request["out_dir"] == os.path.abspath("build_foto")
    assert request["piece_dir"] == os.path.abspath(str(Path("build_foto") / ".facet-tmp-x"))
    assert Path(str(request["out_dir"])).is_absolute()
    assert Path(str(request["piece_dir"])).is_absolute()
    assert request["renewals_file"] == ""


def test_host_arg_converts_the_absolute_path_for_an_exe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    seen: list[str] = []
    monkeypatch.setattr(runner, "_wslpath", lambda value: seen.append(value) or f"W:{value}")
    converted = runner._host_arg("./out/result.json", EXE_BINARY)
    assert seen == [os.path.abspath("./out/result.json")]
    assert converted == f"W:{os.path.abspath('./out/result.json')}"


def test_host_arg_leaves_linux_binaries_and_bare_flags_alone() -> None:
    assert runner._host_arg("./out/result.json", "/usr/bin/blender") == "./out/result.json"
    assert runner._host_arg("--input", EXE_BINARY) == "--input"


def test_exe_launch_forwards_facet_variables_through_wslenv(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _resolve_as(EXE_BINARY, monkeypatch)
    env_vars = {
        "FACET_MODELS": "/models",
        "HF_HOME": "/hf",
        "FACET_SERVER_URL": "http://127.0.0.1:9",
        "CUDA_VISIBLE_DEVICES": "",
        "WSLENV": "MYVAR:FACET_MODELS/p",
    }
    runner._maybe_add_wslenv(_hosted_invocation(tmp_path), env_vars)
    assert env_vars["WSLENV"] == (
        "MYVAR:FACET_MODELS/p:HF_HOME/p:FACET_SERVER_URL:CUDA_VISIBLE_DEVICES"
    )


def test_linux_launch_leaves_the_environment_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _resolve_as("/usr/bin/blender", monkeypatch)
    env_vars = {"FACET_MODELS": "/models", "WSLENV": "MYVAR"}
    runner._maybe_add_wslenv(_hosted_invocation(tmp_path), env_vars)
    assert env_vars == {"FACET_MODELS": "/models", "WSLENV": "MYVAR"}
    package = load_registry(FIXTURES).packages["echo"]
    home = Home(tmp_path)
    invocation = runner.Invocation(package, home, tmp_path, tmp_path, "run-1")
    runner._maybe_add_wslenv(invocation, env_vars)
    assert env_vars == {"FACET_MODELS": "/models", "WSLENV": "MYVAR"}


#: A runner that echoes the request's directories back in an asset file.
PATHS_RUNNER = '''"""Echo run; write the request's directories into an asset."""

from __future__ import annotations

from typing import Any

from facet_runner_sdk import Request, Runner

runner = Runner()


@runner.verb("run")
def run(req: Request) -> dict[str, Any]:
    (req.out_dir / "paths.txt").write_text(
        f"{req.out_dir}\\n{req.piece_dir}\\n", encoding="utf-8"
    )
    return {
        "tool": {"name": "echo", "version": "0.1.0"},
        "assets": [
            {
                "file": "paths.txt",
                "name": "echo",
                "kind": "text",
                "mime": "text/plain",
                "properties": {},
                "params": {},
                "seed": None,
                "inputs": [],
            }
        ],
    }


@runner.verb("verify")
def verify(req: Request) -> dict[str, Any]:
    return {
        "assets": [
            {
                "file": path.name,
                "passed": True,
                "metrics": {},
                "thresholds": {},
                "verifier": "echo-agreeing",
            }
            for path in req.assets
        ]
    }


@runner.verb("doctor")
def doctor(req: Request) -> dict[str, Any]:
    return {"checks": [{"name": "runner", "ok": True, "detail": "ready", "fix": ""}]}


runner.main()
'''


def test_relative_out_sends_absolute_request_paths(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    facet_home: Path,
    swap_echo_runner: Callable[[str], None],
) -> None:
    _registry(monkeypatch)
    monkeypatch.chdir(tmp_path)
    swap_echo_runner(PATHS_RUNNER)
    piece = _piece(tmp_path)

    code = main(["run", "echo.text", str(piece), "--out", "./build_foto", "--json"])
    envelope = _envelope(capsys)
    assert code == 0
    assert envelope["ok"] is True
    # The envelope's own out_dir stays the relative path the caller passed.
    assert envelope["data"]["out_dir"] == "build_foto"
    lines = (tmp_path / "build_foto" / "paths.txt").read_text(encoding="utf-8").splitlines()
    assert lines[0].startswith(str(tmp_path / "build_foto" / ".facet-tmp-"))
    assert Path(lines[0]).is_absolute()
    assert Path(lines[1]).is_absolute()
    assert lines[1] == str(tmp_path)


def test_trapped_from_a_worker_thread_is_a_noop() -> None:
    """A worker thread may not touch signal handlers; ``_trapped`` just yields."""
    before = (signal.getsignal(signal.SIGINT), signal.getsignal(signal.SIGTERM))
    errors: list[BaseException] = []

    def _run() -> None:
        try:
            with runner._trapped():
                pass
        except (ValueError, RuntimeError) as exc:
            errors.append(exc)

    thread = threading.Thread(target=_run)
    thread.start()
    thread.join(timeout=10)
    assert not thread.is_alive()
    assert errors == []
    assert (signal.getsignal(signal.SIGINT), signal.getsignal(signal.SIGTERM)) == before


def test_trapped_main_thread_installs_and_restores() -> None:
    """On the main thread ``_trapped`` replaces the handlers, then restores them."""
    before = (signal.getsignal(signal.SIGINT), signal.getsignal(signal.SIGTERM))
    with runner._trapped():
        during = (signal.getsignal(signal.SIGINT), signal.getsignal(signal.SIGTERM))
        assert during != before
    assert (signal.getsignal(signal.SIGINT), signal.getsignal(signal.SIGTERM)) == before
