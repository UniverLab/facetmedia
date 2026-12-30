"""A failed ``facet run`` removes its temp folder only when it produced no file.

A runner that exits non-zero before writing any asset leaves nothing a person
could use: its temp folder is removed and never listed in ``leftovers.json``.
A runner that wrote a file, at any depth, keeps its folder and records it.
"""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from facetmedia.cli import main
from facetmedia.home import Home
from tests.conftest import link_python

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "registry"

EXIT_RUNNER_FAILED = 9

#: A runner that exits 1 before writing any file.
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

#: A runner that writes one file at the top of its temp dir, then exits 1.
TOP_LEVEL_ASSET_RUNNER = '''"""Echo run that writes half a file, then dies."""

from __future__ import annotations

from typing import Any

from facet_runner_sdk import Request, Runner

runner = Runner()


@runner.verb("run")
def run(req: Request) -> dict[str, Any]:
    (req.out_dir / "half.txt").write_bytes(b"half")
    raise SystemExit(1)


@runner.verb("doctor")
def doctor(req: Request) -> dict[str, Any]:
    return {"checks": [{"name": "runner", "ok": True, "detail": "ready", "fix": ""}]}


runner.main()
'''

#: A runner that writes one file in a subfolder of its temp dir, then exits 1.
NESTED_ASSET_RUNNER = '''"""Echo run that writes half a file in a subfolder, then dies."""

from __future__ import annotations

from typing import Any

from facet_runner_sdk import Request, Runner

runner = Runner()


@runner.verb("run")
def run(req: Request) -> dict[str, Any]:
    (req.out_dir / "sub").mkdir()
    (req.out_dir / "sub" / "half.txt").write_bytes(b"half")
    raise SystemExit(1)


@runner.verb("doctor")
def doctor(req: Request) -> dict[str, Any]:
    return {"checks": [{"name": "runner", "ok": True, "detail": "ready", "fix": ""}]}


runner.main()
'''


# --- fixtures and helpers.


@pytest.fixture(scope="module")
def seed_home(
    tmp_path_factory: pytest.TempPathFactory,
    shared_python: Path,
    request: pytest.FixtureRequest,
) -> Iterator[Path]:
    """One home with echo installed; shared by every test in this module."""
    root = tmp_path_factory.mktemp("facet-home-seed")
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
def facet_home(seed_home: Path, monkeypatch: pytest.MonkeyPatch, _facet_home_tmp: None) -> Path:
    """The shared home, after the per-test temp home has been set and replaced."""
    monkeypatch.setenv("FACET_HOME", str(seed_home))
    monkeypatch.setenv("FACET_REGISTRY", str(FIXTURES))
    return seed_home


@pytest.fixture
def swap_echo_runner(facet_home: Path) -> Iterator[Callable[[str], None]]:
    """Replace the installed echo runner for one test, then restore it."""
    target = facet_home / "envs" / "echo" / "0.1.0" / "package" / "runner.py"
    original = target.read_text(encoding="utf-8")

    def swap(source: str) -> None:
        target.write_text(source, encoding="utf-8")

    yield swap
    target.write_text(original, encoding="utf-8")


def _piece(directory: Path) -> Path:
    piece = directory / "piece.toml"
    piece.write_text('[inputs]\ntext = "hello"\nrepeat = 2\n', encoding="utf-8")
    return piece


def _envelope(capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    """The single JSON document facet printed on stdout."""
    parsed: Any = json.loads(capsys.readouterr().out)
    assert isinstance(parsed, dict)
    return parsed


def _error(envelope: dict[str, Any]) -> dict[str, Any]:
    assert envelope["ok"] is False
    error: dict[str, Any] = envelope["error"]
    return error


def _failed_run(
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    swap_echo_runner: Callable[[str], None],
    source: str,
) -> tuple[int, dict[str, Any], Path]:
    """Swap in ``source``, run once, and return the exit code, error and out dir."""
    swap_echo_runner(source)
    out = tmp_path / "out"
    code = main(["run", "echo.text", str(_piece(tmp_path)), "--out", str(out), "--json"])
    return code, _error(_envelope(capsys)), out


def _leftover_state(facet_home: Path) -> list[str]:
    state = Home(facet_home).state_file("leftovers.json")
    if not state.exists():
        return []
    recorded: list[str] = json.loads(state.read_text(encoding="utf-8"))
    return recorded


# --- the three outcomes.


def test_a_runner_that_writes_no_file_leaves_no_temp_folder(
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    facet_home: Path,
    swap_echo_runner: Callable[[str], None],
) -> None:
    code, error, out = _failed_run(capsys, tmp_path, swap_echo_runner, CRASHING_RUNNER)

    assert code == EXIT_RUNNER_FAILED
    assert error["code"] == "runner_failed"
    assert "exit code 1" in error["message"]
    assert "boom happened" in error["details"]["output"]
    assert list(out.glob(".facet-tmp-*")) == []
    # The home is shared across this module, so only this run's entries count.
    assert not any(entry.startswith(str(out.resolve())) for entry in _leftover_state(facet_home))


def test_a_runner_that_writes_a_file_keeps_and_records_its_temp_folder(
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    facet_home: Path,
    swap_echo_runner: Callable[[str], None],
) -> None:
    code, error, out = _failed_run(capsys, tmp_path, swap_echo_runner, TOP_LEVEL_ASSET_RUNNER)

    assert code == EXIT_RUNNER_FAILED
    assert error["code"] == "runner_failed"
    kept = list(out.glob(".facet-tmp-*"))
    assert len(kept) == 1
    assert (kept[0] / "half.txt").is_file()
    assert str(kept[0].resolve()) in _leftover_state(facet_home)


def test_a_file_in_a_subfolder_keeps_and_records_its_temp_folder(
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    facet_home: Path,
    swap_echo_runner: Callable[[str], None],
) -> None:
    code, error, out = _failed_run(capsys, tmp_path, swap_echo_runner, NESTED_ASSET_RUNNER)

    assert code == EXIT_RUNNER_FAILED
    assert error["code"] == "runner_failed"
    kept = list(out.glob(".facet-tmp-*"))
    assert len(kept) == 1
    assert (kept[0] / "sub" / "half.txt").is_file()
    assert str(kept[0].resolve()) in _leftover_state(facet_home)
