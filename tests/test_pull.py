"""``facet pull`` end to end: real uv, the fixture registry, a temp home.

These tests run the real ``uv sync``, so the first environment of each test
home downloads the managed CPython interpreter (network needed).  The model
fixtures are ``file://`` paths or the loopback ``FakeHF`` server; no model is
ever fetched from the real network.
"""

from __future__ import annotations

import dataclasses
import hashlib
import io
import json
import os
import shutil
import subprocess
import tarfile
import threading
import urllib.parse
import urllib.request
import zipfile
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import IO

import pytest

from facetmedia import __version__, update
from facetmedia import doctor as doctor_module
from facetmedia import env as env_module
from facetmedia import licenses as licenses_module
from facetmedia import plan as plan_module
from facetmedia import runner as runner_module
from facetmedia import shared as shared_module
from facetmedia.cli import main
from facetmedia.contract import FacetError
from facetmedia.env import browser as env_browser
from facetmedia.env import download as env_download
from facetmedia.env import ffmpeg as env_ffmpeg
from facetmedia.home import Home
from facetmedia.registry import load_registry
from facetmedia.registry_types import Binary, HostApp, Server
from tests.conftest import link_default_home, link_tree, make_sparse
from tests.registry_server import COMMIT, OTHER_COMMIT, FakeGitHub

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "registry"
REAL_SHA = "85a73737b5d85eaba43e73ba33ceade28de49f1f4f7573377f02d58408f715c7"
TERMSY_BYTES = 21
EXIT_LICENSE_NOT_ACCEPTED = 4
EXIT_DOWNLOAD_FAILED = 8
EXIT_MACHINE_CANNOT = 5
GB = 1024**3
HF_REPO = "facet/hf-fixture"
HF_REVISION = "0123456789abcdef0123456789abcdef01234567"
HF_CONFIG = b'{"model_type": "fixture"}\n'
HF_WEIGHTS = b"hf-weights-fixture\n"
HF_WEIGHTS_SHA = hashlib.sha256(HF_WEIGHTS).hexdigest()
BROWSER_REVISION = "1248"
BROWSER_VERSION = "158.0.8127.18"


def _pull(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, dict[str, object]]:
    """Run ``facet <argv> --json`` and return (exit code, envelope)."""
    code = main([*argv, "--json"])
    envelope = json.loads(capsys.readouterr().out)
    assert isinstance(envelope, dict)
    return code, envelope


def _data(envelope: dict[str, object]) -> dict[str, object]:
    data = envelope.get("data")
    assert isinstance(data, dict)
    return data


def _registry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FACET_REGISTRY", str(FIXTURES))


def _accept_termsy(home: Home) -> None:
    """The acceptance record ``facet license accept`` will write (feat(license))."""
    record = {"model": "termsy-weights", "spdx": "CC-BY-NC-4.0"}
    home.licenses_file.write_text(
        json.dumps({"version": 1, "accepted": [record]}),
        encoding="utf-8",
    )


def test_pull_echo_installs_then_reports_already_installed(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _registry(monkeypatch)
    home = Home.from_env()
    package = load_registry(FIXTURES).packages["echo"]
    env_dir = home.env_dir("echo", "0.1.0")

    code, envelope = _pull(capsys, "pull", "echo")
    assert code == 0
    data = _data(envelope)
    assert data["already_installed"] is False
    assert data["env"] == str(env_dir)
    assert data["python"] == "3.12"
    assert data["downloaded_bytes"] == 0
    assert data["models"] == []
    assert (env_dir / ".complete").read_text(encoding="utf-8") == package.lock_sha256
    entry = json.loads(home.state_file("installed.json").read_text(encoding="utf-8"))
    assert entry["echo"]["version"] == "0.1.0"
    assert entry["echo"]["registry_commit"] == ""
    run = subprocess.run(
        [str(env_dir / "venv" / "bin" / "python"), "-c", "import sys; print(sys.version_info[:2])"],
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
    )
    assert run.returncode == 0
    assert run.stdout.strip() == "(3, 12)"
    # feat(run) ships the runner SDK: exactly one copy lands in the venv.
    copied = list((env_dir / "venv").rglob("facet_runner_sdk.py"))
    assert len(copied) == 1

    code, envelope = _pull(capsys, "pull", "echo")
    assert code == 0
    second = _data(envelope)
    assert second["already_installed"] is True
    assert second["downloaded_bytes"] == 0
    assert second["env"] == str(env_dir)


def test_pull_echo_rebuilds_when_the_complete_marker_is_gone(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _registry(monkeypatch)
    home = Home.from_env()
    env_dir = home.env_dir("echo", "0.1.0")
    _pull(capsys, "pull", "echo")
    (env_dir / "stale-marker").write_text("left by an interrupted pull", encoding="utf-8")
    (env_dir / ".complete").unlink()
    sdk = tmp_path / "runner_sdk.py"
    sdk.write_text("# runner SDK\n", encoding="utf-8")
    monkeypatch.setattr(env_module, "RUNNER_SDK", sdk)

    code, envelope = _pull(capsys, "pull", "echo")
    assert code == 0
    data = _data(envelope)
    assert data["already_installed"] is False
    assert not (env_dir / "stale-marker").exists()
    copied = [
        path.read_text(encoding="utf-8") for path in (env_dir / "venv").rglob("facet_runner_sdk.py")
    ]
    assert copied == ["# runner SDK\n"]


def test_pull_writes_the_package_fingerprint_marker(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _registry(monkeypatch)
    home = Home.from_env()
    package = load_registry(FIXTURES).packages["echo"]
    env_dir = home.env_dir("echo", "0.1.0")

    code, _envelope = _pull(capsys, "pull", "echo")

    assert code == 0
    marker = env_dir / ".package"
    assert marker.read_text(encoding="utf-8").strip() == env_module.package_fingerprint(package)
    assert env_module.package_stale(package, home) is False

    code, envelope = _pull(capsys, "pull", "echo")
    assert code == 0
    assert _data(envelope)["already_installed"] is True


def test_pull_rebuilds_when_a_non_entry_file_changes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    registry_copy = tmp_path / "registry"
    shutil.copytree(FIXTURES, registry_copy)
    monkeypatch.setenv("FACET_REGISTRY", str(registry_copy))
    home = Home.from_env()

    assert _pull(capsys, "pull", "echo")[0] == 0
    env_dir = home.env_dir("echo", "0.1.0")
    complete = (env_dir / ".complete").read_text(encoding="utf-8")
    package = load_registry(registry_copy).packages["echo"]
    assert env_module.package_stale(package, home) is False

    skill = registry_copy / "packages" / "echo" / "skill" / "SKILL.md"
    skill.write_text(
        skill.read_text(encoding="utf-8") + "\nEdited in the registry.\n", encoding="utf-8"
    )
    edited = load_registry(registry_copy).packages["echo"]
    assert env_module.package_stale(edited, home) is True

    code, envelope = _pull(capsys, "pull", "echo")

    assert code == 0
    assert _data(envelope)["already_installed"] is False
    # The lock is untouched, so the `.complete` marker is rewritten as-is.
    assert (env_dir / ".complete").read_text(encoding="utf-8") == complete
    staged = env_dir / "package" / "skill" / "SKILL.md"
    assert staged.read_text(encoding="utf-8") == skill.read_text(encoding="utf-8")
    assert env_module.package_stale(edited, home) is False


def test_pull_treats_a_missing_package_marker_as_stale_once(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _registry(monkeypatch)
    home = Home.from_env()
    assert _pull(capsys, "pull", "echo")[0] == 0
    package = load_registry(FIXTURES).packages["echo"]
    env_dir = home.env_dir("echo", "0.1.0")
    (env_dir / ".package").unlink()

    assert env_module.package_stale(package, home) is True

    code, envelope = _pull(capsys, "pull", "echo")
    assert code == 0
    assert _data(envelope)["already_installed"] is False
    assert env_module.package_stale(package, home) is False


def test_package_stale_is_false_where_no_package_copy_is_staged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Host-app and binary packages stage no copy, and absence is never stale."""
    _registry(monkeypatch)
    home = Home.from_env()
    echo = load_registry(FIXTURES).packages["echo"]
    assert env_module.package_stale(echo, home) is False
    hosted = dataclasses.replace(
        echo,
        host_app=HostApp(app="blender", min_version="4.0", config_key="blender.path", env="X"),
    )
    assert env_module.package_stale(hosted, home) is False
    nailed = dataclasses.replace(
        echo,
        binary=Binary(
            name="tool",
            version="1.0",
            url="https://example.invalid/tool.zip",
            sha256="0" * 64,
            bin="tool",
        ),
    )
    assert env_module.package_stale(nailed, home) is False


def test_pull_does_not_gate_a_backend_owned_model_it_never_downloads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The run gates a backend-owned model per piece; pull never fetches it."""
    _registry(monkeypatch)
    home = Home.from_env()
    termsy = load_registry(FIXTURES).packages["termsy"]
    backend_only = dataclasses.replace(
        termsy,
        models=tuple(dataclasses.replace(model, backend=True) for model in termsy.models),
    )

    env_module._preflight(backend_only, home, "")
    # Acceptance no longer blocks a pull either: the environment installs
    # while the restricted model stays locked for the run to gate per piece.
    env_module._preflight(termsy, home, "")

    with pytest.raises(FacetError) as refused:
        licenses_module.require(termsy.models)
    assert refused.value.code == "license_not_accepted"


def test_termsy_without_acceptance_downloads_nothing(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _registry(monkeypatch)
    home = Home.from_env()

    code, envelope = _pull(capsys, "pull", "termsy")
    assert code == 0
    data = _data(envelope)
    assert data["already_installed"] is False
    assert data["downloaded_bytes"] == 0
    assert data["models"] == [
        {
            "id": "termsy-weights",
            "path": "termsy-weights/termsy.bin",
            "bytes": TERMSY_BYTES,
            "status": "locked",
            "command": "facet license accept termsy-weights",
        }
    ]
    assert data["locked_flows"] == [
        {
            "capability": "termsy.make",
            "models": [
                {
                    "id": "termsy-weights",
                    "spdx": "CC-BY-NC-4.0",
                    "terms_url": "https://example.invalid/termsy",
                    "commercial_cap": "",
                    "command": "facet license accept termsy-weights",
                }
            ],
        }
    ]
    assert home.env_dir("termsy", "0.1.0").is_dir()
    assert not (home.models_dir / "direct" / "termsy-weights" / "termsy.bin").exists()
    assert list(home.tmp_dir.iterdir()) == []

    code, envelope = _pull(capsys, "pull", "termsy")
    assert code == 0
    assert _data(envelope)["already_installed"] is True
    assert _data(envelope)["downloaded_bytes"] == 0


def _termsy_with_free_model(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, shared_python: Path
) -> Home:
    """A registry copy whose termsy gains an acceptance-free model and flow."""
    registry_copy = tmp_path / "registry"
    shutil.copytree(FIXTURES, registry_copy)
    manifest = registry_copy / "packages" / "termsy" / "package.toml"
    manifest.write_text(
        manifest.read_text(encoding="utf-8").replace(
            '[capabilities.make]\nsummary = "Make one termsy asset."\nkind = "text"\n',
            '[capabilities.make]\nsummary = "Make one termsy asset."\nkind = "text"\n'
            'models = ["termsy-weights"]\n'
            '\n[capabilities.free]\nsummary = "Make a free termsy asset."\nkind = "text"\n'
            'models = ["termsy-free"]\n'
            '\n[capabilities.free.preview]\nviewer = "generic"\n',
        )
        + f"""
[[models]]
id = "termsy-free"
spdx = "Apache-2.0"
commercial_use = true
requires_acceptance = false
url = "file://tests/fixtures/models/termsy.bin"
sha256 = "{REAL_SHA}"
bytes = {TERMSY_BYTES}
path = "termsy-free/termsy.bin"
""",
        encoding="utf-8",
    )
    skill = registry_copy / "packages" / "termsy" / "skill" / "SKILL.md"
    skill.write_text(
        skill.read_text(encoding="utf-8") + "\nThe free flow is termsy.free.\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("FACET_REGISTRY", str(registry_copy))
    link_default_home(shared_python)
    return Home.from_env()


def _locked_termsy_entry() -> dict[str, object]:
    return {
        "capability": "termsy.make",
        "models": [
            {
                "id": "termsy-weights",
                "spdx": "CC-BY-NC-4.0",
                "terms_url": "https://example.invalid/termsy",
                "commercial_cap": "",
                "command": "facet license accept termsy-weights",
            }
        ],
    }


def test_pull_partial_acceptance_installs_free_and_locks_restricted(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    shared_python: Path,
) -> None:
    home = _termsy_with_free_model(monkeypatch, tmp_path, shared_python)

    code, plan_envelope = _pull(capsys, "pull", "--package", "termsy", "--plan")
    assert code == 0
    plan_data = _data(plan_envelope)
    assert isinstance(plan_data, dict)
    entries = plan_data["plan"]
    assert isinstance(entries, list)
    assert entries[0]["locked_flows"] == [_locked_termsy_entry()]
    assert entries[0]["reason"] == "fits this machine, 1 flow locked"
    assert entries[0]["model_download_bytes"] == TERMSY_BYTES

    assert main(["pull", "--package", "termsy", "--plan"]) == 0
    out = capsys.readouterr().out
    assert "fits this machine, 1 flow locked" in out
    assert "facet license accept termsy-weights" in out

    code, envelope = _pull(capsys, "pull", "termsy")
    assert code == 0
    data = _data(envelope)
    assert data["already_installed"] is False
    assert data["downloaded_bytes"] == TERMSY_BYTES
    assert data["models"] == [
        {
            "id": "termsy-weights",
            "path": "termsy-weights/termsy.bin",
            "bytes": TERMSY_BYTES,
            "status": "locked",
            "command": "facet license accept termsy-weights",
        },
        {
            "id": "termsy-free",
            "path": "termsy-free/termsy.bin",
            "bytes": TERMSY_BYTES,
            "status": "downloaded",
        },
    ]
    assert data["locked_flows"] == [_locked_termsy_entry()]
    free_target = home.models_dir / "direct" / "termsy-free" / "termsy.bin"
    assert free_target.stat().st_size == TERMSY_BYTES
    assert not (home.models_dir / "direct" / "termsy-weights" / "termsy.bin").exists()


def _empty_piece(tmp_path: Path, name: str) -> Path:
    piece = tmp_path / name
    piece.write_text("[inputs]\n", encoding="utf-8")
    return piece


def test_pull_partial_acceptance_free_flow_runs(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    shared_python: Path,
) -> None:
    _termsy_with_free_model(monkeypatch, tmp_path, shared_python)
    assert _pull(capsys, "pull", "termsy")[0] == 0
    out = tmp_path / "out-free"

    code = main(
        [
            "run",
            "termsy.free",
            str(_empty_piece(tmp_path, "free.toml")),
            "--out",
            str(out),
            "--json",
            "--no-verify",
        ]
    )
    envelope = json.loads(capsys.readouterr().out)
    assert isinstance(envelope, dict)
    assert code == 0
    assert envelope["ok"] is True
    assert (out / "termsy.txt").read_text(encoding="utf-8") == "termsy\n"


def test_pull_partial_acceptance_restricted_flow_needs_acceptance(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    shared_python: Path,
) -> None:
    home = _termsy_with_free_model(monkeypatch, tmp_path, shared_python)
    assert _pull(capsys, "pull", "termsy")[0] == 0
    out = tmp_path / "out-gated"

    code = main(
        [
            "run",
            "termsy.make",
            str(_empty_piece(tmp_path, "gated.toml")),
            "--out",
            str(out),
            "--json",
            "--no-verify",
        ]
    )
    envelope = json.loads(capsys.readouterr().out)
    assert isinstance(envelope, dict)
    assert code == EXIT_LICENSE_NOT_ACCEPTED
    error = envelope["error"]
    assert isinstance(error, dict)
    assert error["code"] == "license_not_accepted"
    assert error["hint"] == "facet license accept termsy-weights"
    assert error["details"]["models"] == [
        {
            "id": "termsy-weights",
            "spdx": "CC-BY-NC-4.0",
            "terms_url": "https://example.invalid/termsy",
            "commercial_cap": "",
            "command": "facet license accept termsy-weights",
        }
    ]
    assert not (home.models_dir / "direct" / "termsy-weights" / "termsy.bin").exists()

    assert main(["license", "accept", "termsy-weights", "--yes"]) == 0
    capsys.readouterr()
    code = main(
        [
            "run",
            "termsy.make",
            str(_empty_piece(tmp_path, "gated.toml")),
            "--out",
            str(out),
            "--json",
            "--no-verify",
        ]
    )
    envelope = json.loads(capsys.readouterr().out)
    assert isinstance(envelope, dict)
    assert code == 0
    assert envelope["ok"] is True
    assert envelope["data"]["downloaded_bytes"] == TERMSY_BYTES
    assert (out / "termsy.txt").read_text(encoding="utf-8") == "termsy\n"
    target = home.models_dir / "direct" / "termsy-weights" / "termsy.bin"
    assert target.stat().st_size == TERMSY_BYTES


def test_pull_text_reports_locked_flows_even_with_yes_and_when_installed(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    shared_python: Path,
) -> None:
    home = _termsy_with_free_model(monkeypatch, tmp_path, shared_python)

    assert main(["pull", "--package", "termsy", "--yes"]) == 0
    out = capsys.readouterr().out
    assert "locked flow termsy.make: model termsy-weights" in out
    assert "CC-BY-NC-4.0" in out
    assert "https://example.invalid/termsy" in out
    assert "facet license accept termsy-weights" in out
    assert "termsy.free" not in out
    assert not home.licenses_file.exists()

    # Already installed in human text still reports what stays locked.
    assert main(["pull", "--package", "termsy", "--yes"]) == 0
    out = capsys.readouterr().out
    assert "locked flow termsy.make: model termsy-weights" in out
    assert "facet license accept termsy-weights" in out


def test_licenses_require_accepts_generator_input(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _registry(monkeypatch)
    home = Home.from_env()
    _accept_termsy(home)
    termsy = load_registry(FIXTURES).packages["termsy"]

    records = licenses_module.require(model for model in termsy.models)
    assert [record["model"] for record in records] == ["termsy-weights"]


def test_on_demand_fetch_verifies_sha256_and_leaves_nothing(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    registry_copy = tmp_path / "registry"
    shutil.copytree(FIXTURES, registry_copy)
    manifest = registry_copy / "packages" / "termsy" / "package.toml"
    manifest.write_text(
        manifest.read_text(encoding="utf-8").replace(REAL_SHA, "0" * 64),
        encoding="utf-8",
    )
    monkeypatch.setenv("FACET_REGISTRY", str(registry_copy))
    home = Home.from_env()
    assert _pull(capsys, "pull", "termsy")[0] == 0
    assert main(["license", "accept", "termsy-weights", "--yes"]) == 0
    capsys.readouterr()

    code = main(
        [
            "run",
            "termsy.make",
            str(_empty_piece(tmp_path, "bad.toml")),
            "--out",
            str(tmp_path / "out-bad"),
            "--json",
            "--no-verify",
        ]
    )
    envelope = json.loads(capsys.readouterr().out)
    assert code == EXIT_DOWNLOAD_FAILED
    assert envelope["error"]["code"] == "download_failed"
    assert not (home.models_dir / "direct" / "termsy-weights" / "termsy.bin").exists()
    assert list(home.tmp_dir.iterdir()) == []


def test_print_locked_skips_entries_that_are_not_installed(
    capsys: pytest.CaptureFixture[str],
) -> None:
    termsy = load_registry(FIXTURES).packages["termsy"]
    skipped = plan_module.PlanEntry(
        package=termsy,
        install=False,
        reason="needs an NVIDIA GPU",
        locked_flows=(_locked_termsy_entry(),),
    )
    plan_module._print_locked([skipped])
    assert capsys.readouterr().out == ""


def test_termsy_with_acceptance_downloads_the_file_model(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _registry(monkeypatch)
    home = Home.from_env()
    _accept_termsy(home)

    code, envelope = _pull(capsys, "pull", "termsy")
    assert code == 0
    data = _data(envelope)
    assert data["already_installed"] is False
    assert data["downloaded_bytes"] == TERMSY_BYTES
    assert data["models"][0]["status"] == "downloaded"
    target = home.models_dir / "direct" / "termsy-weights" / "termsy.bin"
    assert target.stat().st_size == TERMSY_BYTES

    code, envelope = _pull(capsys, "pull", "termsy")
    assert code == 0
    data = _data(envelope)
    assert data["already_installed"] is True
    assert data["downloaded_bytes"] == 0
    assert data["models"][0]["status"] == "present"

    code, envelope = _pull(capsys, "pull", "termsy", "--verify-models")
    assert code == 0
    assert _data(envelope)["models"][0]["status"] == "present"


def test_verify_models_detects_corruption_and_refetches(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _registry(monkeypatch)
    home = Home.from_env()
    _accept_termsy(home)
    _pull(capsys, "pull", "termsy")
    target = home.models_dir / "direct" / "termsy-weights" / "termsy.bin"
    make_sparse(target, TERMSY_BYTES)  # right size, wrong bytes; no filler

    code, envelope = _pull(capsys, "pull", "termsy", "--verify-models")
    assert code == 0
    assert _data(envelope)["models"][0]["status"] == "downloaded"
    assert target.read_bytes() == (FIXTURES.parent / "models" / "termsy.bin").read_bytes()


def test_wrong_sha256_fails_and_leaves_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    registry_copy = tmp_path / "registry"
    shutil.copytree(FIXTURES, registry_copy)
    manifest = registry_copy / "packages" / "termsy" / "package.toml"
    manifest.write_text(
        manifest.read_text(encoding="utf-8").replace(REAL_SHA, "0" * 64),
        encoding="utf-8",
    )
    monkeypatch.setenv("FACET_REGISTRY", str(registry_copy))
    home = Home.from_env()
    _accept_termsy(home)

    code, envelope = _pull(capsys, "pull", "termsy")
    assert code == EXIT_DOWNLOAD_FAILED
    error = envelope["error"]
    assert isinstance(error, dict)
    assert error["code"] == "download_failed"
    assert error["details"]["expected"] == "0" * 64
    assert error["details"]["actual"] == REAL_SHA
    assert list((home.models_dir / "direct").rglob("*")) == []
    assert list(home.tmp_dir.iterdir()) == []


def test_insufficient_disk_fails_before_writing(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _registry(monkeypatch)
    home = Home.from_env()
    usage = SimpleNamespace(total=10 * GB, used=9 * GB, free=0)
    monkeypatch.setattr(env_module.shutil, "disk_usage", lambda _path: usage)

    code, envelope = _pull(capsys, "pull", "echo")
    assert code == EXIT_MACHINE_CANNOT
    error = envelope["error"]
    assert isinstance(error, dict)
    assert error["code"] == "machine_cannot"
    assert "GB free" in error["message"]
    assert error["details"]["free_bytes"] == 0
    assert error["details"]["need_bytes"] > 0
    assert not home.env_dir("echo", "0.1.0").exists()


# --- the hf_repo source of FR4, served from a loopback stand-in for HF.


class FakeHF:
    """The two Hugging Face endpoints ``facet pull`` calls, on loopback."""

    def __init__(self, weights: bytes = HF_WEIGHTS, sha: str = HF_WEIGHTS_SHA) -> None:
        self.weights = weights
        self.sha = sha
        self.requests: list[tuple[str, dict[str, str]]] = []
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def base(self) -> str:
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}"

    def start(self) -> FakeHF:
        self._thread.start()
        return self

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        server = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                server.serve(self)

            def log_message(self, format: str, *args: object) -> None:
                return

        return Handler

    def listing(self) -> bytes:
        return json.dumps(
            {
                "siblings": [
                    {"rfilename": ".gitattributes", "size": 2},
                    {"rfilename": "README.md", "size": 4},
                    {"rfilename": "config.json", "size": len(HF_CONFIG)},
                    {
                        "rfilename": "sub/weights.bin",
                        "size": len(self.weights),
                        "lfs": {"sha256": self.sha, "size": len(self.weights)},
                    },
                ]
            }
        ).encode("utf-8")

    def serve(self, handler: BaseHTTPRequestHandler) -> None:
        """Answer one GET, recording it so tests can assert what was asked."""
        path = handler.path
        headers = {name.lower(): value for name, value in handler.headers.items()}
        self.requests.append((path, headers))
        if path.startswith(f"/api/models/{HF_REPO}/revision/{HF_REVISION}"):
            self._reply(handler, self.listing())
            return
        resolve = f"/{HF_REPO}/resolve/{HF_REVISION}/"
        if path.startswith(resolve):
            body = HF_CONFIG if path.endswith("config.json") else self.weights
            self._reply(handler, body)
            return
        self._reply(handler, b"not found", status=404)

    def _reply(self, handler: BaseHTTPRequestHandler, body: bytes, status: int = 200) -> None:
        handler.send_response(status)
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)


@pytest.fixture
def fake_hf(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeHF]:
    """Serve both Hugging Face endpoints locally and point facet at them."""
    server = FakeHF().start()
    monkeypatch.setattr(env_module, "HF_API", server.base)
    try:
        yield server
    finally:
        server.stop()


def _echo_with_hf_model(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Home:
    """A registry whose echo package gains one hf_repo model."""
    registry_copy = tmp_path / "registry"
    shutil.copytree(FIXTURES, registry_copy)
    manifest = registry_copy / "packages" / "echo" / "package.toml"
    manifest.write_text(
        manifest.read_text(encoding="utf-8")
        + f"""
[[models]]
id = "hf-weights"
spdx = "Apache-2.0"
commercial_use = true
requires_acceptance = false
bytes = {len(HF_CONFIG) + len(HF_WEIGHTS)}
hf_repo = "{HF_REPO}"
revision = "{HF_REVISION}"
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("FACET_REGISTRY", str(registry_copy))
    return Home.from_env()


def test_pull_hf_model_downloads_the_pinned_revision(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    fake_hf: FakeHF,
) -> None:
    home = _echo_with_hf_model(monkeypatch, tmp_path)

    code, envelope = _pull(capsys, "pull", "echo")
    assert code == 0
    data = _data(envelope)
    assert data["downloaded_bytes"] == len(HF_CONFIG) + len(HF_WEIGHTS)
    assert data["models"][0] == {
        "id": "hf-weights",
        "path": "hf-weights",
        "bytes": len(HF_CONFIG) + len(HF_WEIGHTS),
        "status": "downloaded",
    }
    root = home.models_dir / "direct" / "hf-weights"
    assert (root / "config.json").read_bytes() == HF_CONFIG
    assert (root / "sub" / "weights.bin").read_bytes() == HF_WEIGHTS
    asked = "".join(path for path, _ in fake_hf.requests)
    assert ".gitattributes" not in asked
    assert "README.md" not in asked
    assert "blobs=true" in asked
    assert all(head["user-agent"] == f"facetmedia/{__version__}" for _, head in fake_hf.requests)

    code, envelope = _pull(capsys, "pull", "echo")
    assert code == 0
    assert _data(envelope)["models"][0]["status"] == "present"
    # --verify-models recomputes every file against the revision listing.
    code, envelope = _pull(capsys, "pull", "echo", "--verify-models")
    assert code == 0
    assert _data(envelope)["models"][0]["status"] == "present"


def test_pull_hf_wrong_lfs_sha_fails_and_leaves_nothing(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    tampered = b"tampered-weights\n"
    server = FakeHF(weights=tampered).start()
    monkeypatch.setattr(env_module, "HF_API", server.base)
    try:
        home = _echo_with_hf_model(monkeypatch, tmp_path)

        code, envelope = _pull(capsys, "pull", "echo")
    finally:
        server.stop()
    assert code == EXIT_DOWNLOAD_FAILED
    error = envelope["error"]
    assert isinstance(error, dict)
    assert error["code"] == "download_failed"
    assert error["details"]["expected"] == HF_WEIGHTS_SHA
    assert error["details"]["actual"] == hashlib.sha256(tampered).hexdigest()
    # The verified config.json may stay for the next pull to reuse; the
    # tampered file must not be in place and no part may linger.
    root = home.models_dir / "direct" / "hf-weights"
    assert not (root / "sub" / "weights.bin").exists()
    assert list(home.tmp_dir.iterdir()) == []


# --- the failure paths of FR3/FR4: uv and the retries.


@pytest.mark.parametrize("uv_bin", ["/bin/false", "/nonexistent-facet-uv"])
def test_uv_failure_is_download_failed(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, uv_bin: str
) -> None:
    _registry(monkeypatch)
    home = Home.from_env()
    monkeypatch.setattr(env_module.uv, "find_uv_bin", lambda: uv_bin)

    code, envelope = _pull(capsys, "pull", "echo")
    assert code == EXIT_DOWNLOAD_FAILED
    error = envelope["error"]
    assert isinstance(error, dict)
    assert error["code"] == "download_failed"
    # Interrupt safety: without a synced environment the marker is not written.
    assert not (home.env_dir("echo", "0.1.0") / ".complete").exists()


def test_download_retries_with_backoff_then_gives_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr(env_download.time, "sleep", sleeps.append)
    part = tmp_path / "fixture.part"
    attempts = {"n": 0}

    def flaky() -> tuple[str, int]:
        attempts["n"] += 1
        if attempts["n"] < env_download.ATTEMPTS:
            part.write_text("partial", encoding="utf-8")
            raise OSError("connection reset")
        part.write_text("done", encoding="utf-8")
        return "ok", 4

    assert env_download._download_with_retries(part, flaky) == ("ok", 4)
    assert sleeps == [2.0, 8.0]

    def always_fails() -> tuple[str, int]:
        raise OSError("connection refused")

    sleeps.clear()
    with pytest.raises(FacetError) as excinfo:
        env_download._download_with_retries(part, always_fails)
    assert excinfo.value.code == "download_failed"
    assert sleeps == [2.0, 8.0]
    assert not part.exists()


def test_platform_not_supported_fails(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _registry(monkeypatch)
    monkeypatch.setattr(env_module.sys, "platform", "darwin")

    code, envelope = _pull(capsys, "pull", "echo")
    assert code == EXIT_MACHINE_CANNOT
    assert envelope["error"]["code"] == "machine_cannot"


@pytest.mark.parametrize(("mem_gb", "fragment"), [(None, "MemTotal"), (0.0, "needs 0.1 GB of RAM")])
def test_ram_requirement_fails(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    mem_gb: float | None,
    fragment: str,
) -> None:
    _registry(monkeypatch)
    monkeypatch.setattr(doctor_module, "mem_total_gb", lambda: mem_gb)

    code, envelope = _pull(capsys, "pull", "echo")
    assert code == EXIT_MACHINE_CANNOT
    assert fragment in envelope["error"]["message"]


def test_missing_host_lib_fails_with_the_manifest_hint() -> None:
    package = load_registry(FIXTURES).packages["echo"]
    requirements = dataclasses.replace(
        package.requirements,
        host_libs=("libfacet_fixture_missing.so",),
        host_hint="install libfacet_fixture_missing",
    )
    home = Home.from_env()

    with pytest.raises(FacetError) as excinfo:
        env_module.pull(dataclasses.replace(package, requirements=requirements), home)
    error = excinfo.value
    assert error.code == "machine_cannot"
    assert error.hint == "install libfacet_fixture_missing"
    assert "libfacet_fixture_missing.so" in error.message
    assert list(home.envs_dir.iterdir()) == []


# --- shared modules: the ``uses`` surface copied into the environment.


def _registry_copy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    copy = tmp_path / "registry"
    shutil.copytree(FIXTURES, copy)
    monkeypatch.setenv("FACET_REGISTRY", str(copy))
    return copy


def test_pull_copies_the_declared_shared_modules_and_only_those(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    registry_copy = _registry_copy(tmp_path, monkeypatch)
    home = Home.from_env()
    env_dir = home.env_dir("echo", "0.1.0")
    package = load_registry(registry_copy).packages["echo"]

    code, envelope = _pull(capsys, "pull", "echo")
    assert code == 0
    assert _data(envelope)["already_installed"] is False
    lib = env_module._purelib(env_dir) / "facet_lib"
    assert (lib / "textnorm.py").read_bytes() == (
        registry_copy / "lib" / "textnorm.py"
    ).read_bytes()
    assert (lib / "__init__.py").read_text(encoding="utf-8") == ""
    assert not (lib / "other.py").exists()
    assert (env_dir / ".registry").read_text(encoding="utf-8").strip() == (
        shared_module.fingerprint(package)
    )
    # .complete keeps holding only the lock hash.
    assert (env_dir / ".complete").read_text(encoding="utf-8") == package.lock_sha256

    run = subprocess.run(
        [
            str(env_dir / "venv" / "bin" / "python"),
            "-c",
            "from facet_lib import textnorm; print(textnorm.normalize('ok'))",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert run.returncode == 0
    assert run.stdout.strip() == "ok"


def test_pull_refreshes_shared_modules_when_the_override_content_changes(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    registry_copy = _registry_copy(tmp_path, monkeypatch)
    home = Home.from_env()
    env_dir = home.env_dir("echo", "0.1.0")
    # A recorded snapshot must not leak into FACET_REGISTRY's content hash.
    home.state_file("registry.json").parent.mkdir(parents=True, exist_ok=True)
    home.state_file("registry.json").write_text(
        json.dumps({"commit": COMMIT, "ref": "main"}), encoding="utf-8"
    )
    _pull(capsys, "pull", "echo")
    assert (env_dir / ".registry").read_text(encoding="utf-8").startswith("override:")
    module = registry_copy / "lib" / "textnorm.py"
    module.write_text(
        module.read_text(encoding="utf-8").replace("return text\n", "return text.upper()\n"),
        encoding="utf-8",
    )

    code, envelope = _pull(capsys, "pull", "echo")
    assert code == 0
    assert _data(envelope)["already_installed"] is False
    copied = env_module._purelib(env_dir) / "facet_lib" / "textnorm.py"
    assert "return text.upper()" in copied.read_text(encoding="utf-8")


def test_pull_pinned_rebuilds_when_the_snapshot_changes(
    capsys: pytest.CaptureFixture[str],
    fake_github: FakeGitHub,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    home = Home.from_env()
    update.update_registry(home, "main")
    assert fake_github.archive_hits == 1
    env_dir = home.env_dir("echo", "0.1.0")

    code, envelope = _pull(capsys, "pull", "echo")
    assert code == 0
    assert (env_dir / ".registry").read_text(encoding="utf-8").strip() == COMMIT

    other = home.registry_dir(OTHER_COMMIT)
    link_tree(home.registry_dir(COMMIT), other)
    home.state_file("registry.json").write_text(
        json.dumps({"commit": OTHER_COMMIT, "ref": "main"}), encoding="utf-8"
    )

    code, envelope = _pull(capsys, "pull", "echo")
    assert code == 0
    assert _data(envelope)["already_installed"] is False
    assert (env_dir / ".registry").read_text(encoding="utf-8").strip() == OTHER_COMMIT


def test_pull_of_a_package_without_uses_writes_no_registry_marker(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _registry(monkeypatch)
    home = Home.from_env()
    _accept_termsy(home)
    package = load_registry(FIXTURES).packages["termsy"]

    code, _envelope = _pull(capsys, "pull", "termsy")
    assert code == 0
    env_dir = home.env_dir("termsy", "0.1.0")
    assert not (env_dir / ".registry").exists()
    assert env_module._is_current(package, env_dir) is True
    # A stray marker is ignored: without ``uses`` it is never read.
    (env_dir / ".registry").write_text("bogus", encoding="utf-8")
    assert env_module._is_current(package, env_dir) is True


# --- the shared browser of ``[browser]``: a tiny local stand-in for the CDN.


def _browser_zip() -> bytes:
    """A tiny archive in Chrome for Testing's layout: ``chrome-linux64/chrome``."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as bundle:
        info = zipfile.ZipInfo("chrome-linux64/chrome", date_time=(2024, 1, 1, 0, 0, 0))
        info.create_system = 3
        info.external_attr = 0o100755 << 16
        bundle.writestr(info, b"#!/bin/sh\nexec true\n")
    return buffer.getvalue()


class FakeBrowser:
    """The Chrome for Testing CDN's ``chrome-linux64.zip`` endpoint, on loopback."""

    def __init__(
        self,
        revision: str = BROWSER_REVISION,
        version: str = BROWSER_VERSION,
    ) -> None:
        self.revision = revision
        self.version = version
        self.archive = _browser_zip()
        self.sha256 = hashlib.sha256(self.archive).hexdigest()
        self.requests: list[str] = []
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def base(self) -> str:
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}"

    def start(self) -> FakeBrowser:
        self._thread.start()
        return self

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        server = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                server.serve(self)

            def log_message(self, format: str, *args: object) -> None:
                return

        return Handler

    def serve(self, handler: BaseHTTPRequestHandler) -> None:
        """Answer one GET, recording it so tests can assert what was asked."""
        self.requests.append(handler.path)
        if handler.path == f"/builds/cft/{self.version}/linux64/chrome-linux64.zip":
            handler.send_response(200)
            handler.send_header("Content-Length", str(len(self.archive)))
            handler.end_headers()
            handler.wfile.write(self.archive)
            return
        handler.send_response(404)
        handler.send_header("Content-Length", "9")
        handler.end_headers()
        handler.wfile.write(b"not found")


@pytest.fixture
def fake_browser(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeBrowser]:
    """Serve the chromium archive locally and point facet at it."""
    server = FakeBrowser().start()
    monkeypatch.setattr(env_browser, "PLAYWRIGHT_CDN", server.base)
    try:
        yield server
    finally:
        server.stop()


def _echo_with_browser(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, sha256: str) -> Home:
    """A registry whose echo package declares ``[browser]``."""
    registry_copy = tmp_path / "registry"
    shutil.copytree(FIXTURES, registry_copy)
    manifest = registry_copy / "packages" / "echo" / "package.toml"
    manifest.write_text(
        manifest.read_text(encoding="utf-8")
        + f"""
[browser]
channel = "chromium"
revision = "{BROWSER_REVISION}"
version = "{BROWSER_VERSION}"
sha256 = "{sha256}"
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("FACET_REGISTRY", str(registry_copy))
    return Home.from_env()


def test_pull_fetches_the_browser_once_into_the_playwright_layout(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    fake_browser: FakeBrowser,
) -> None:
    home = _echo_with_browser(monkeypatch, tmp_path, fake_browser.sha256)
    target = home.browsers_dir / f"chromium-{BROWSER_REVISION}"
    archive = f"/builds/cft/{BROWSER_VERSION}/linux64/chrome-linux64.zip"

    code, envelope = _pull(capsys, "pull", "echo")
    assert code == 0
    assert _data(envelope)["already_installed"] is False
    # The archive's bytes count in the pull result.
    downloaded = _data(envelope)["downloaded_bytes"]
    assert isinstance(downloaded, int)
    assert downloaded >= len(fake_browser.archive)
    # Playwright's own <name>-<revision> layout, never <channel>/<revision>.
    assert (target / "chrome-linux64" / "chrome").is_file()
    # The archive's Unix mode survives extraction: the browser is executable.
    assert os.access(target / "chrome-linux64" / "chrome", os.X_OK)
    marker = target / env_browser.BROWSER_MARKER
    assert marker.read_text(encoding="utf-8").strip() == fake_browser.sha256
    assert fake_browser.requests == [archive]
    assert not (home.browsers_dir / "chromium" / BROWSER_REVISION).exists()

    # A verified extraction skips the download entirely.
    code, _envelope = _pull(capsys, "pull", "echo")
    assert code == 0
    assert fake_browser.requests == [archive]

    # Removing the extraction makes the next pull fetch it again.
    shutil.rmtree(target)
    code, _envelope = _pull(capsys, "pull", "echo")
    assert code == 0
    assert fake_browser.requests == [archive, archive]
    assert (target / "chrome-linux64" / "chrome").is_file()
    assert (target / env_browser.BROWSER_MARKER).is_file()

    # A marker that does not hold the declared sha256 counts as absent too.
    marker.write_text("0" * 64, encoding="utf-8")
    code, _envelope = _pull(capsys, "pull", "echo")
    assert code == 0
    assert fake_browser.requests == [archive, archive, archive]
    assert marker.read_text(encoding="utf-8").strip() == fake_browser.sha256


def test_runner_env_points_playwright_at_the_shared_browsers_dir(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    home = _echo_with_browser(monkeypatch, tmp_path, "0" * 64)
    package = load_registry(tmp_path / "registry").packages["echo"]
    env_vars = runner_module.runner_env(home, package)
    assert env_vars["PLAYWRIGHT_BROWSERS_PATH"] == str(home.browsers_dir)
    assert env_vars["FACET_BROWSER"] == str(
        home.browsers_dir / f"chromium-{BROWSER_REVISION}" / "chrome-linux64" / "chrome"
    )

    _registry(monkeypatch)
    plain = load_registry(FIXTURES).packages["echo"]
    assert "PLAYWRIGHT_BROWSERS_PATH" not in runner_module.runner_env(home, plain)
    assert "FACET_BROWSER" not in runner_module.runner_env(home, plain)


def test_pull_of_a_browser_package_refuses_a_non_x86_64_host(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    home = _echo_with_browser(monkeypatch, tmp_path, "0" * 64)
    monkeypatch.setattr(env_browser.platform, "machine", lambda: "aarch64")

    code, envelope = _pull(capsys, "pull", "echo")
    assert code == EXIT_MACHINE_CANNOT
    error = envelope["error"]
    assert isinstance(error, dict)
    assert error["code"] == "machine_cannot"
    assert "linux/aarch64" in error["message"]
    assert not (home.browsers_dir / f"chromium-{BROWSER_REVISION}").exists()


# --- the shared FFmpeg of ``[ffmpeg]``: a tiny ``.tar.xz`` on loopback.

FFMPEG_VERSION = "n8.1.3-27-g8dca1586f4"
FFMPEG_TOP = f"ffmpeg-{FFMPEG_VERSION}-linux64-gpl-8.1"
FFMPEG_PATH = f"/builds/{FFMPEG_TOP}.tar.xz"
FFMPEG_HOST = "ffmpeg.example.com"
FFMPEG_URL = f"https://{FFMPEG_HOST}{FFMPEG_PATH}"


def _ffmpeg_bytes(
    tops: tuple[str, ...] = (FFMPEG_TOP,),
    names: tuple[str, ...] = ("bin/ffmpeg", "bin/ffprobe"),
) -> bytes:
    """A tiny ``.tar.xz`` with the named binaries under each top directory."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:xz") as bundle:
        for top in tops:
            for name in names:
                payload = b"#!/bin/sh\nexec true\n"
                info = tarfile.TarInfo(f"{top}/{name}")
                info.size = len(payload)
                info.mode = 0o755
                bundle.addfile(info, io.BytesIO(payload))
    return buffer.getvalue()


class FakeFfmpeg:
    """The upstream FFmpeg archive endpoint, on loopback."""

    def __init__(self, archive: bytes) -> None:
        self.archive = archive
        self.sha256 = hashlib.sha256(archive).hexdigest()
        self.requests: list[str] = []
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def base(self) -> str:
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}"

    def start(self) -> FakeFfmpeg:
        self._thread.start()
        return self

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        server = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                server.serve(self)

            def log_message(self, format: str, *args: object) -> None:
                return

        return Handler

    def serve(self, handler: BaseHTTPRequestHandler) -> None:
        """Answer one GET, recording it so tests can assert what was asked."""
        self.requests.append(handler.path)
        if handler.path == FFMPEG_PATH:
            handler.send_response(200)
            handler.send_header("Content-Length", str(len(self.archive)))
            handler.end_headers()
            handler.wfile.write(self.archive)
            return
        handler.send_response(404)
        handler.send_header("Content-Length", "9")
        handler.end_headers()
        handler.wfile.write(b"not found")


def _redirect_ffmpeg(monkeypatch: pytest.MonkeyPatch, server: FakeFfmpeg) -> None:
    """Point the declared ``https`` host at the loopback server, in process only."""
    real_urlopen = urllib.request.urlopen

    def redirected(request: object, *args: object, **kwargs: object) -> IO[bytes]:
        url = request.full_url if isinstance(request, urllib.request.Request) else str(request)
        parts = urllib.parse.urlsplit(url)
        if parts.hostname == FFMPEG_HOST:
            headers = (
                dict(request.header_items()) if isinstance(request, urllib.request.Request) else {}
            )
            request = urllib.request.Request(  # noqa: S310 - loopback
                server.base + parts.path, headers=headers
            )
        return real_urlopen(request, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(urllib.request, "urlopen", redirected)


@pytest.fixture
def fake_ffmpeg(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeFfmpeg]:
    """Serve the FFmpeg archive locally and point the declared URL at it."""
    server = FakeFfmpeg(_ffmpeg_bytes()).start()
    _redirect_ffmpeg(monkeypatch, server)
    try:
        yield server
    finally:
        server.stop()


def _echo_with_ffmpeg(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, sha256: str) -> Home:
    """A registry whose echo package declares ``[ffmpeg]``."""
    registry_copy = tmp_path / "registry"
    shutil.copytree(FIXTURES, registry_copy)
    manifest = registry_copy / "packages" / "echo" / "package.toml"
    manifest.write_text(
        manifest.read_text(encoding="utf-8")
        + f"""
[ffmpeg]
version = "{FFMPEG_VERSION}"
url = "{FFMPEG_URL}"
sha256 = "{sha256}"
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("FACET_REGISTRY", str(registry_copy))
    return Home.from_env()


def test_pull_fetches_the_ffmpeg_once_and_skips_a_verified_one(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    fake_ffmpeg: FakeFfmpeg,
) -> None:
    home = _echo_with_ffmpeg(monkeypatch, tmp_path, fake_ffmpeg.sha256)
    target = home.ffmpeg_dir / FFMPEG_VERSION

    code, envelope = _pull(capsys, "pull", "echo")
    assert code == 0
    assert _data(envelope)["already_installed"] is False
    # The archive's bytes count in the pull result.
    downloaded = _data(envelope)["downloaded_bytes"]
    assert isinstance(downloaded, int)
    assert downloaded > 0
    # The single top directory is stripped: the binaries land in ``bin/``.
    assert (target / "bin" / "ffmpeg").is_file()
    assert (target / "bin" / "ffprobe").is_file()
    assert not (target / FFMPEG_TOP).exists()
    marker = target / env_ffmpeg.FFMPEG_MARKER
    assert marker.read_text(encoding="utf-8").strip() == fake_ffmpeg.sha256
    assert fake_ffmpeg.requests == [FFMPEG_PATH]

    # A verified extraction skips the download entirely.
    code, _envelope = _pull(capsys, "pull", "echo")
    assert code == 0
    assert fake_ffmpeg.requests == [FFMPEG_PATH]

    # Removing the extraction makes the next pull fetch it again.
    shutil.rmtree(target)
    code, _envelope = _pull(capsys, "pull", "echo")
    assert code == 0
    assert fake_ffmpeg.requests == [FFMPEG_PATH, FFMPEG_PATH]
    assert (target / "bin" / "ffmpeg").is_file()
    assert (target / env_ffmpeg.FFMPEG_MARKER).is_file()

    # A marker that does not hold the declared sha256 counts as absent too.
    marker.write_text("0" * 64, encoding="utf-8")
    code, _envelope = _pull(capsys, "pull", "echo")
    assert code == 0
    assert fake_ffmpeg.requests == [FFMPEG_PATH, FFMPEG_PATH, FFMPEG_PATH]
    assert marker.read_text(encoding="utf-8").strip() == fake_ffmpeg.sha256

    # A missing binary counts as absent too.
    (target / "bin" / "ffprobe").unlink()
    code, _envelope = _pull(capsys, "pull", "echo")
    assert code == 0
    assert fake_ffmpeg.requests == [FFMPEG_PATH] * 4
    assert (target / "bin" / "ffprobe").is_file()


def test_pull_of_an_ffmpeg_package_with_a_bad_sha256_fails(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    fake_ffmpeg: FakeFfmpeg,
) -> None:
    home = _echo_with_ffmpeg(monkeypatch, tmp_path, "0" * 64)

    code, envelope = _pull(capsys, "pull", "echo")
    assert code == EXIT_DOWNLOAD_FAILED
    error = envelope["error"]
    assert isinstance(error, dict)
    assert error["code"] == "download_failed"
    assert not (home.ffmpeg_dir / FFMPEG_VERSION).exists()


def _pull_with_archive(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    archive: bytes,
) -> tuple[int, dict[str, object], Home, FakeFfmpeg]:
    """Pull echo against a loopback server serving ``archive``, stopping it after."""
    server = FakeFfmpeg(archive).start()
    try:
        _redirect_ffmpeg(monkeypatch, server)
        home = _echo_with_ffmpeg(monkeypatch, tmp_path, server.sha256)
        code, envelope = _pull(capsys, "pull", "echo")
    finally:
        server.stop()
    return code, envelope, home, server


def test_pull_of_an_ffmpeg_package_with_two_top_directories_fails(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    archive = _ffmpeg_bytes(tops=("ffmpeg-a", "ffmpeg-b"))
    code, envelope, home, _server = _pull_with_archive(capsys, monkeypatch, tmp_path, archive)
    assert code == EXIT_DOWNLOAD_FAILED
    error = envelope["error"]
    assert isinstance(error, dict)
    assert error["code"] == "download_failed"
    assert not (home.ffmpeg_dir / FFMPEG_VERSION).exists()


def test_pull_of_an_ffmpeg_package_without_ffprobe_fails(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    archive = _ffmpeg_bytes(names=("bin/ffmpeg",))
    code, envelope, home, _server = _pull_with_archive(capsys, monkeypatch, tmp_path, archive)
    assert code == EXIT_DOWNLOAD_FAILED
    error = envelope["error"]
    assert isinstance(error, dict)
    assert error["code"] == "download_failed"
    assert not (home.ffmpeg_dir / FFMPEG_VERSION).exists()


def test_runner_env_points_ffmpeg_at_the_shared_bin_dir(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    home = _echo_with_ffmpeg(monkeypatch, tmp_path, "0" * 64)
    package = load_registry(tmp_path / "registry").packages["echo"]
    env_vars = runner_module.runner_env(home, package)
    bin_dir = home.ffmpeg_dir / FFMPEG_VERSION / "bin"
    assert env_vars["FACET_FFMPEG"] == str(bin_dir / "ffmpeg")
    assert env_vars["FACET_FFPROBE"] == str(bin_dir / "ffprobe")
    assert env_vars["PATH"].split(os.pathsep)[0] == str(bin_dir)

    _registry(monkeypatch)
    plain = load_registry(FIXTURES).packages["echo"]
    bare = runner_module.runner_env(home, plain)
    assert "FACET_FFMPEG" not in bare
    assert "FACET_FFPROBE" not in bare


def test_pull_of_an_ffmpeg_package_refuses_a_non_x86_64_host(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    home = _echo_with_ffmpeg(monkeypatch, tmp_path, "0" * 64)
    monkeypatch.setattr(env_ffmpeg.platform, "machine", lambda: "aarch64")

    code, envelope = _pull(capsys, "pull", "echo")
    assert code == EXIT_MACHINE_CANNOT
    error = envelope["error"]
    assert isinstance(error, dict)
    assert error["code"] == "machine_cannot"
    assert "linux/aarch64" in error["message"]
    assert not (home.ffmpeg_dir / FFMPEG_VERSION).exists()


# --- a uv.lock server: one frozen sync, and the marker holds the lock's sha256.


def test_pull_of_a_uv_lock_server_writes_the_lock_marker(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[tuple[list[str], dict[str, str]]] = []
    monkeypatch.setattr(env_module, "_stream_output", lambda argv, env: calls.append((argv, env)))
    lock = b"the upstream uv.lock\n"

    def _fake_checkout(target: Path, repo: str, rev: str, env_vars: dict[str, str]) -> None:
        target.mkdir(parents=True, exist_ok=True)
        (target / "uv.lock").write_bytes(lock)

    monkeypatch.setattr(env_module, "git_checkout", _fake_checkout)
    rev = "a" * 40
    package = dataclasses.replace(
        load_registry(FIXTURES).packages["echo"],
        server=Server(
            repo="https://example.invalid/tool.git",
            rev=rev,
            requirements="uv.lock",
            launch=("python", "serve.py", "--port", "{{port}}"),
            health_url="http://127.0.0.1:{{port}}/health",
        ),
    )
    home = Home.from_env()

    env_module._fetch_server(package, home)

    assert len(calls) == 1
    argv, env = calls[0]
    target = env_module.server_dir(package, home)
    assert argv == [
        env_module.uv.find_uv_bin(),
        "sync",
        "--frozen",
        "--no-dev",
        "--project",
        str(target),
        "--python",
        package.python,
    ]
    assert env["UV_PROJECT_ENVIRONMENT"] == str(target / "venv")
    assert "pip" not in argv
    marker = (target / ".complete").read_text(encoding="utf-8")
    assert marker == f"{rev}\n{hashlib.sha256(lock).hexdigest()}"
