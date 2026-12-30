"""``facet find``: ranked options from the manifests, offline, in Spanish and English."""

from __future__ import annotations

import dataclasses
import json
import os
import socket
from pathlib import Path
from typing import Any, Final

import pytest

from facetmedia import env, probes
from facetmedia import introspect_find as find
from facetmedia.cli import main
from facetmedia.contract import FacetError
from facetmedia.home import Home
from facetmedia.registry import load_registry
from facetmedia.registry_types import TASKS, TIERS, Capability, Package, Registry

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "registry"
OPTION_CAP: Final[int] = 3


def _base_package() -> Package:
    return next(iter(load_registry(FIXTURES).packages.values()))


def _cap(
    name: str,
    package: str,
    *,
    summary: str = "does a thing",
    task: str | None = None,
    kind: str = "audio",
    recommended: dict[str, bool] | None = None,
    when: str = "",
) -> Capability:
    return Capability(
        id=f"{package}.{name}",
        package=package,
        summary=summary,
        kind=kind,
        task=task,
        recommended=recommended or {},
        when=when,
    )


def _registry(*packages: tuple[str, tuple[Capability, ...]]) -> Registry:
    base = load_registry(FIXTURES)
    made: dict[str, Package] = {}
    for name, caps in packages:
        made[name] = dataclasses.replace(_base_package(), name=name, capabilities=caps)
    return dataclasses.replace(base, packages=made)


@pytest.fixture
def machine(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Installed packages and per-package refusals the probes would report."""
    state: dict[str, Any] = {"installed": set(), "refused": {}}

    def _installed(package: Package, home: Home) -> bool:
        return package.name in state["installed"]

    def _errors(package: Package, home: Home, run_id: str) -> tuple[list[FacetError], list[str]]:
        message = state["refused"].get(package.name)
        if message is None:
            return [], []
        return [FacetError("machine_cannot", message)], []

    monkeypatch.setattr(env, "is_installed", _installed)
    monkeypatch.setattr(find, "requirement_errors", _errors)
    return state


def _ids(data: dict[str, Any]) -> list[str]:
    return [row["capability"] for row in data["options"]]


def _find(registry: Registry, need: str, input_path: str | None = None) -> dict[str, Any]:
    return find.find_data(registry, need, input_path, "gpu-8", Home.peek_env(), "")


def test_rank_order_runnable_then_recommended_then_installed_then_strength_then_id(
    machine: dict[str, Any],
) -> None:
    registry = _registry(
        ("refused", (_cap("a", "refused", task="transcribe", recommended={"gpu-8": True}),)),
        ("plain", (_cap("b", "plain", task="transcribe"),)),
        ("installed", (_cap("c", "installed", task="transcribe"),)),
        ("best", (_cap("d", "best", task="transcribe", recommended={"gpu-8": True}),)),
    )
    machine["refused"]["refused"] = "needs 24 GB of VRAM"
    machine["installed"].add("installed")
    # Recommended beats installed, installed beats plain; the refused one ranks last.
    data = _find(registry, "transcribe")
    assert _ids(data) == ["best.d", "installed.c", "plain.b"]
    assert "refused.a" not in _ids(data)
    best, owned = data["options"][0], data["options"][1]
    assert best["why"] == "matched task transcribe; recommended for gpu-8"
    assert best["next"] == "facet pull best"
    assert owned["why"] == "matched task transcribe; installed"
    assert owned["next"] == "facet run installed.c <piece.toml>"
    assert owned["size_bytes"] == 0
    assert owned["license"] == "Apache-2.0"
    assert owned["cost"] == "free"


def test_at_most_three_options_even_with_more_matches(machine: dict[str, Any]) -> None:
    caps = tuple(_cap(f"c{index}", "pkg", task="transcribe") for index in range(5))
    data = _find(_registry(("pkg", caps)), "transcribe")
    assert len(data["options"]) == OPTION_CAP == find.MAX_OPTIONS
    assert _ids(data) == ["pkg.c0", "pkg.c1", "pkg.c2"]


def test_not_runnable_option_carries_the_refusal_and_the_pull_command(
    machine: dict[str, Any],
) -> None:
    registry = _registry(("big", (_cap("speak", "big", task="narrate"),)))
    machine["refused"]["big"] = "big needs 24 GB of VRAM, this GPU has 8.0 GB"
    row = _find(registry, "narrar")["options"][0]
    assert row["runnable"] is False
    assert row["reason"] == "big needs 24 GB of VRAM, this GPU has 8.0 GB"
    assert row["next"] == "facet pull big"
    assert row["installed"] is False


def test_an_unaccepted_licence_alone_still_runs_here(
    machine: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Licence acceptance never refuses a pull, so it must not fail a find row either."""
    registry = _registry(("locked", (_cap("speak", "locked", task="narrate"),)))

    def _licence_only(
        package: Package, home: Home, run_id: str
    ) -> tuple[list[FacetError], list[str]]:
        return [FacetError("license_not_accepted", "needs a person's acceptance")], []

    monkeypatch.setattr(find, "requirement_errors", _licence_only)
    row = _find(registry, "narrar")["options"][0]
    assert row["runnable"] is True
    assert row["reason"] == ""


def test_no_match_returns_an_empty_list_and_the_list_hint(
    machine: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    registry = _registry(("pkg", (_cap("c", "pkg", task="narrate"),)))
    monkeypatch.setattr(find, "load_active_registry", lambda: registry)
    monkeypatch.setattr(find, "tier_now", lambda: "gpu-8")
    assert main(["--json", "find", "hornear gelatina"]) == 0
    envelope = json.loads(capsys.readouterr().out)
    assert envelope["ok"] is True
    assert envelope["data"]["options"] == []
    assert main(["find", "hornear gelatina"]) == 0
    assert "facet list --available" in capsys.readouterr().out


def test_input_file_kind_is_evidence_that_breaks_a_tie(machine: dict[str, Any]) -> None:
    registry = _registry(
        ("aaa", (_cap("text", "aaa", task="subtitles", kind="text"),)),
        ("zzz", (_cap("sound", "zzz", task="subtitles", kind="audio"),)),
    )
    assert _ids(_find(registry, "subtitulos")) == ["aaa.text", "zzz.sound"]
    assert _find(registry, "subtitulos", "talk.MP3")["input_kind"] == "audio"
    assert _ids(_find(registry, "subtitulos", "talk.MP3")) == ["zzz.sound", "aaa.text"]
    assert find.kind_of_input("notes.md") == "text"
    assert find.kind_of_input("mystery.xyz") is None


def test_spanish_and_english_of_the_same_need_give_the_same_first_option(
    machine: dict[str, Any],
) -> None:
    registry = _registry(
        ("stt", (_cap("listen", "stt", task="transcribe", summary="Turns audio into text"),)),
        ("tts", (_cap("speak", "tts", task="narrate", summary="Reads text aloud"),)),
    )
    english = _find(registry, "transcribe this audio")
    spanish = _find(registry, "transcribir este audio")
    assert _ids(english)[0] == _ids(spanish)[0] == "stt.listen"
    assert _ids(_find(registry, "narrar el texto"))[0] == "tts.speak"


def test_capability_without_a_task_is_matched_through_its_summary_and_ids(
    machine: dict[str, Any],
) -> None:
    registry = _registry(
        ("chart", (_cap("draw", "chart", summary="Draws a diagram from a list of steps"),)),
    )
    assert _ids(_find(registry, "diagram steps")) == ["chart.draw"]
    assert _ids(_find(registry, "fotografia")) == []


def test_command_runs_offline_and_reports_this_machine_tier(
    machine: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    registry = _registry(("pkg", (_cap("c", "pkg", task="music", recommended={"no-gpu": True}),)))
    monkeypatch.setattr(find, "load_active_registry", lambda: registry)
    monkeypatch.setattr(probes, "gpus", lambda: [])
    assert main(["--json", "find", "music for a video"]) == 0
    data = json.loads(capsys.readouterr().out)["data"]
    assert data["tier"] == "no-gpu"
    assert data["options"][0]["why"] == "matched task music; recommended for no-gpu"


@pytest.mark.parametrize(
    ("vram_mib", "tier"),
    [(8 * 1024, "gpu-8"), (16 * 1024 - 1, "gpu-8"), (16 * 1024, "gpu-24")],
)
def test_tier_comes_from_the_gpu_probe(
    monkeypatch: pytest.MonkeyPatch, vram_mib: int, tier: str
) -> None:
    gpu = probes.Gpu(vendor="nvidia", name="card", total_mib=vram_mib, used_mib=0)
    monkeypatch.setattr(probes, "gpus", lambda: [gpu])
    assert find.tier_now() == tier
    assert tier in TIERS


def test_find_makes_no_network_calls(
    machine: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    registry = _registry(("pkg", (_cap("c", "pkg", task="music"),)))
    monkeypatch.setattr(find, "load_active_registry", lambda: registry)
    monkeypatch.setattr(probes, "gpus", lambda: [])

    def _blocked(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("network used")

    monkeypatch.setattr(socket, "create_connection", _blocked)
    monkeypatch.setattr(socket, "getaddrinfo", _blocked)
    assert os.environ["FACET_HOME"]
    assert main(["--json", "find", "music"]) == 0
    assert len(json.loads(capsys.readouterr().out)["data"]["options"]) == 1


def test_every_matched_task_is_a_known_task() -> None:
    assert set(find.TASK_WORDS) == TASKS
    for words in find.TASK_WORDS.values():
        for word in words:
            assert word == find._fold(word)
            assert len(find._tokens(word)) == 1
