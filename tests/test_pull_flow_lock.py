"""`facet pull` with a per-flow model mapping: one locked row per flow.

A mapped capability reports a locked row per flow whose models hold an
unaccepted model that requires acceptance — naming the flow and the
model's commercial cap — and omits the flows whose models need no
acceptance. The plan carries the cap whether the model is accepted or not.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from facetmedia.cli import main

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "registry"
REAL_SHA = "85a73737b5d85eaba43e73ba33ceade28de49f1f4f7573377f02d58408f715c7"
CAP = "USD 1M revenue"
MODEL_ID = "flux3-klein-vae"


def _registry_with_flows(tmp_path: Path) -> Path:
    """A termsy copy whose `make` offers a free flow and a capped one."""
    target = tmp_path / "registry"
    shutil.copytree(FIXTURES, target)
    manifest = target / "packages" / "termsy" / "package.toml"
    text = manifest.read_text(encoding="utf-8").replace(
        "[capabilities.make.preview]",
        """[capabilities.make.inputs.workflow]
type = "enum"
values = ["z-image-turbo", "flux-pro"]
default = "z-image-turbo"
description = "The flow."

[capabilities.make.flow_models]
z-image-turbo = []
flux-pro = ["flux3-klein-vae"]

[capabilities.make.preview]""",
    )
    text += f"""
[[models]]
id = "{MODEL_ID}"
spdx = "CC-BY-NC-4.0"
commercial_use = false
requires_acceptance = true
terms_url = "https://example.invalid/flux"
commercial_cap = "{CAP}"
url = "file://tests/fixtures/models/termsy.bin"
sha256 = "{REAL_SHA}"
bytes = 21
path = "flux3-klein-vae/termsy.bin"
"""
    manifest.write_text(text, encoding="utf-8")
    return target


def test_pull_plan_names_the_locked_flow_and_its_cap(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Only the capped flow is locked, and the plan row carries its cap."""
    monkeypatch.setenv("FACET_REGISTRY", str(_registry_with_flows(tmp_path)))
    assert main(["pull", "--package", "termsy", "--plan", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)["data"]
    (entry,) = data["plan"]
    assert entry["reason"] == "fits this machine, 1 flow locked"
    assert entry["locked_flows"] == [
        {
            "capability": "termsy.make",
            "flow": "flux-pro",
            "models": [
                {
                    "id": MODEL_ID,
                    "spdx": "CC-BY-NC-4.0",
                    "terms_url": "https://example.invalid/flux",
                    "commercial_cap": CAP,
                    "command": f"facet license accept {MODEL_ID}",
                }
            ],
        }
    ]

    assert main(["pull", "--package", "termsy", "--plan"]) == 0
    out = capsys.readouterr().out
    assert "fits this machine, 1 flow locked" in out
    assert "flow flux-pro" in out
    assert CAP in out
    assert f"facet license accept {MODEL_ID}" in out


def test_plan_names_the_cap_of_an_accepted_model(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """An accepted capped model is silent in locks but named, as accepted, in the plan."""
    monkeypatch.setenv("FACET_REGISTRY", str(_registry_with_flows(tmp_path)))
    monkeypatch.setattr("facetmedia.licenses.accepted_models", lambda models: {MODEL_ID: True})
    assert main(["pull", "--package", "termsy", "--plan", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)["data"]
    (entry,) = data["plan"]
    assert entry["locked_flows"] == []
    assert entry["commercial_caps"] == [
        {"id": MODEL_ID, "commercial_cap": CAP, "state": "accepted"}
    ]

    assert main(["pull", "--package", "termsy", "--plan"]) == 0
    assert f"commercial cap {MODEL_ID} (accepted): {CAP}" in capsys.readouterr().out
