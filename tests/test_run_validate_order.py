"""Validation runs before any install: out-of-range pieces never pull."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

import facetmedia.run as run_module
from facetmedia.cli import main

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "registry"
EXIT_INVALID_INPUT = 2


def _piece(directory: Path, *, extra: str = "") -> Path:
    piece = directory / "piece.toml"
    piece.write_text(f'[inputs]\ntext = "hello"\nrepeat = 2\n{extra}', encoding="utf-8")
    return piece


def _error(out: str) -> dict[str, Any]:
    envelope: dict[str, Any] = json.loads(out)
    assert envelope["ok"] is False
    error: dict[str, Any] = envelope["error"]
    return error


@pytest.mark.parametrize("extra_flags", [[], ["--no-pull"]])
def test_invalid_piece_never_installs(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    extra_flags: list[str],
) -> None:
    """An unknown field is refused before any pull, build or server start."""
    monkeypatch.setenv("FACET_HOME", str(tmp_path / "fresh-home"))
    monkeypatch.setenv("FACET_REGISTRY", str(FIXTURES))

    def _boom(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("ensure_installed must not run for an invalid piece")

    monkeypatch.setattr(run_module, "ensure_installed", _boom)
    piece = _piece(tmp_path, extra='bogus = "nope"\n')

    code = main(["run", "echo.text", str(piece), "--json", *extra_flags])
    error = _error(capsys.readouterr().out)
    assert code == EXIT_INVALID_INPUT
    assert error["code"] == "invalid_input"
    assert {"field": "bogus", "problem": "unknown"} in error["details"]["errors"]
    assert list((tmp_path / "fresh-home" / "envs").glob("*/*")) == []


def test_non_table_inputs_never_install(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A piece whose inputs are not a table fails before any install."""
    monkeypatch.setenv("FACET_HOME", str(tmp_path / "fresh-home"))
    monkeypatch.setenv("FACET_REGISTRY", str(FIXTURES))
    calls: list[str] = []
    real_install = run_module.ensure_installed

    def _spy(*args: Any, **kwargs: Any) -> Any:
        calls.append("install")
        return real_install(*args, **kwargs)

    monkeypatch.setattr(run_module, "ensure_installed", _spy)
    piece = tmp_path / "piece.toml"
    piece.write_text('inputs = "x"\n', encoding="utf-8")

    code = main(["run", "echo.text", str(piece), "--json"])
    error = _error(capsys.readouterr().out)
    assert code == EXIT_INVALID_INPUT
    assert error["code"] == "invalid_input"
    assert error["message"] == "the piece's inputs must be a table"
    assert calls == []


def test_valid_piece_validates_then_installs(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A valid piece still validates first, then installs and runs."""
    monkeypatch.setenv("FACET_HOME", str(tmp_path / "fresh-home"))
    monkeypatch.setenv("FACET_REGISTRY", str(FIXTURES))
    order: list[str] = []
    real_validate = run_module._piece_inputs
    real_install = run_module.ensure_installed

    def _validate_spy(*args: Any, **kwargs: Any) -> Any:
        order.append("validate")
        return real_validate(*args, **kwargs)

    def _install_spy(*args: Any, **kwargs: Any) -> Any:
        order.append("install")
        return real_install(*args, **kwargs)

    monkeypatch.setattr(run_module, "_piece_inputs", _validate_spy)
    monkeypatch.setattr(run_module, "ensure_installed", _install_spy)
    piece = _piece(tmp_path)
    out = tmp_path / "out"

    code = main(["run", "echo.text", str(piece), "--out", str(out), "--json"])
    capsys.readouterr()
    assert code == 0
    assert order == ["validate", "install"]
    assert (out / "echo.txt").is_file()
