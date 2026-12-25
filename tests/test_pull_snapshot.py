"""``facet pull`` names the registry snapshot its plan read, and how old it is."""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from facetmedia import plan
from facetmedia.cli import main
from facetmedia.home import Home
from facetmedia.registry import recorded_snapshot, snapshot_line
from tests.test_pull_plan import fake_pull, write_registry

COMMIT = "abcdef1" + "0" * 33
PREFIX = "registry snapshot abcdef1, fetched "
HINT = "; run `facet update` to read newer packages."


@pytest.fixture
def snapshot(monkeypatch: pytest.MonkeyPatch) -> Callable[[int], date]:
    """A recorded snapshot of ``comfy``; the callable dates it ``days`` ago at noon UTC."""
    monkeypatch.delenv("FACET_REGISTRY", raising=False)
    home = Home.peek_env()
    write_registry(home.registry_dir(COMMIT), ["comfy"])
    state = home.state_file("registry.json")
    state.parent.mkdir(parents=True, exist_ok=True)
    state.write_text(json.dumps({"commit": COMMIT, "ref": "main"}), encoding="utf-8")

    def age(days: int) -> date:
        day = datetime.now(UTC).date() - timedelta(days=days)
        stamp = datetime.combine(day, time(12), tzinfo=UTC).timestamp()
        os.utime(state, (stamp, stamp))
        return day

    return age


def first_line(capsys: pytest.CaptureFixture[str]) -> tuple[str, list[str]]:
    lines = capsys.readouterr().out.splitlines()
    return lines[0], lines


def test_eight_day_old_snapshot_prints_its_date_and_the_hint(
    snapshot, capsys: pytest.CaptureFixture[str]
) -> None:
    day = snapshot(8)
    assert main(["pull", "--plan", "comfy"]) == 0
    line, lines = first_line(capsys)
    assert line == f"{PREFIX}{day.isoformat()}{HINT}"
    assert lines[1].startswith("comfy ")


def test_snapshot_fetched_today_prints_no_hint(
    snapshot, capsys: pytest.CaptureFixture[str]
) -> None:
    day = snapshot(0)
    assert main(["pull", "--plan", "comfy"]) == 0
    line, _ = first_line(capsys)
    assert line == f"{PREFIX}{day.isoformat()}."


def test_exactly_seven_days_prints_the_hint(snapshot, capsys: pytest.CaptureFixture[str]) -> None:
    day = snapshot(7)
    assert main(["pull", "--plan", "comfy"]) == 0
    line, _ = first_line(capsys)
    assert line == f"{PREFIX}{day.isoformat()}{HINT}"


def test_json_plan_carries_the_registry_and_prints_no_line(
    snapshot, capsys: pytest.CaptureFixture[str]
) -> None:
    day = snapshot(2)
    assert main(["pull", "--plan", "comfy", "--json"]) == 0
    envelope = json.loads(capsys.readouterr().out)
    assert envelope["data"]["registry"] == {"commit": COMMIT, "fetched": day.isoformat()}
    assert isinstance(envelope["data"]["plan"], list)


def test_install_prints_the_line_once(
    snapshot, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    snapshot(0)
    calls: list[str] = []
    fake_pull(monkeypatch, calls)
    assert main(["pull", "--yes", "comfy"]) == 0
    assert calls == ["comfy"]
    lines = capsys.readouterr().out.splitlines()
    assert [line for line in lines if line.startswith("registry snapshot")] == [
        lines[0],
    ]


def test_override_prints_no_line_and_no_key(
    snapshot,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    snapshot(0)
    override = write_registry(tmp_path / "dev", ["comfy"])
    monkeypatch.setenv("FACET_REGISTRY", str(override))
    assert recorded_snapshot() is None
    assert main(["pull", "--plan", "comfy", "--json"]) == 0
    assert "registry" not in json.loads(capsys.readouterr().out)["data"]


def test_recorded_snapshot_is_none_without_a_commit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("FACET_REGISTRY", raising=False)
    state = Home.peek_env().state_file("registry.json")
    state.parent.mkdir(parents=True, exist_ok=True)
    state.write_text(json.dumps({"ref": "main"}), encoding="utf-8")
    assert recorded_snapshot() is None


def test_plan_prints_no_line_when_no_commit_is_recorded(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("FACET_REGISTRY", raising=False)
    args = SimpleNamespace(json=False)
    assert plan._snapshot_for(args) is None
    assert capsys.readouterr().out == ""


def test_recorded_snapshot_reports_the_commit_and_the_utc_date(snapshot) -> None:
    day = snapshot(3)
    assert recorded_snapshot() == {"commit": COMMIT, "fetched": day.isoformat()}


@pytest.mark.parametrize(
    ("fetched", "hinted"),
    [("2026-12-17", True), ("2026-12-18", False), ("2026-12-24", False)],
)
def test_snapshot_line_hints_from_seven_days(fetched: str, hinted: bool) -> None:
    line = snapshot_line({"commit": COMMIT, "fetched": fetched}, date(2026, 12, 24))
    assert line == f"{PREFIX}{fetched}{HINT if hinted else '.'}"
