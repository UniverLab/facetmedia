"""``wsl_launch_extra``: parsed, appended only under WSL2 AMD, read per start."""

from __future__ import annotations

import dataclasses
import io
import shutil
import subprocess
from pathlib import Path

from facetmedia import doctor
from facetmedia import env as env_module
from facetmedia import plan as plan_module
from facetmedia import probes as probes_module
from facetmedia import runner as runner_module
from facetmedia.env import server_amd
from facetmedia.home import Home
from facetmedia.registry import load_registry, validate_registry
from facetmedia.registry_types import Server

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "registry"
REPO_URL = "https://example.invalid/tool.git"
REV = "a" * 40
ROCM_URL = "https://download.pytorch.org/whl/rocm6.2"
MANIFEST = "packages/echo/package.toml"
HASH_A = f"--hash=sha256:{'a' * 64}"
HASH_B = f"--hash=sha256:{'b' * 64}"
PINNED = f"torch==2.5.1+rocm6.2 \\\n    {HASH_A} \\\n    {HASH_B}\n"
SERVER_BLOCK = (
    "\n[engine.server]\n"
    f'repo = "{REPO_URL}"\n'
    f'rev = "{REV}"\n'
    'requirements = "requirements.txt"\n'
    'launch = ["python", "serve.py", "--port", "{{port}}"]\n'
    'health_url = "http://127.0.0.1:{{port}}/health"\n'
)
AMD_BLOCK = f'\n[engine.server.amd]\nlock = "amd.lock"\nindex_url = "{ROCM_URL}"\n'
LAUNCH = ("python", "serve.py", "--port", "{{port}}")
EXTRA = ("--reserve-vram", "20", "--mgmt-port", "{{port}}")
PORT = 8123


def _card(monkeypatch, vendor: str | None, wsl: bool) -> None:
    """Make one card of ``vendor`` (``wsl`` says whether WSL2 reports it) the only GPU."""

    def gpu_for(vendors: tuple[str, ...]) -> probes_module.Gpu | None:
        if vendor is None or vendor not in vendors:
            return None
        return probes_module.Gpu(vendor, "card", 24576, 0, wsl=wsl)

    monkeypatch.setattr(probes_module, "gpu_for", gpu_for)


def _manifest_root(
    tmp_path: Path, *, wsl_line: str = "", vendors: str = '["nvidia", "amd"]'
) -> Path:
    """The fixture registry with echo on a server carrying ``wsl_line``."""
    root = tmp_path / "registry"
    shutil.copytree(FIXTURES, root)
    manifest = root / MANIFEST
    body = manifest.read_text(encoding="utf-8")
    body = body.replace("gpu = false", f"gpu = true\ngpu_vendors = {vendors}")
    manifest.write_text(body + SERVER_BLOCK + wsl_line + AMD_BLOCK, encoding="utf-8")
    (root / "packages" / "echo" / "amd.lock").write_text(PINNED, encoding="utf-8")
    return root


def _found(root: Path) -> set[tuple[str, str, str]]:
    return {(p["file"], p["key"], p["problem"]) for p in validate_registry(root)}


def _package(directory: Path, extra: tuple[str, ...] = EXTRA) -> object:
    """Echo on a server with ``extra`` as its WSL2 AMD launch arguments."""
    package = load_registry(FIXTURES).packages["echo"]
    server = Server(REPO_URL, REV, "requirements.txt", LAUNCH, "http://x/{{port}}")
    server = dataclasses.replace(server, wsl_launch_extra=extra)
    requirements = dataclasses.replace(
        package.requirements, gpu=True, gpu_vendors=("nvidia", "amd"), vram_gb=0.0
    )
    return dataclasses.replace(
        package, server=server, requirements=requirements, directory=directory
    )


def _launched_argv(monkeypatch, tmp_path: Path, package: object) -> list[str]:
    """The argv ``_launch_server`` would start for ``package`` on ``PORT``."""
    seen: list[list[str]] = []

    class FakeProcess:
        def __init__(self, argv: list[str], **kwargs: object) -> None:
            seen.append(list(argv))
            self.stdout: io.StringIO | None = io.StringIO("")

    monkeypatch.setattr(subprocess, "Popen", FakeProcess)
    monkeypatch.setattr(runner_module, "_await_healthy", lambda *args: True)
    monkeypatch.setattr(runner_module, "_server_env", lambda inv, port: {})
    monkeypatch.setattr(runner_module, "_secret_values", lambda inv: ())
    monkeypatch.setattr(env_module, "server_dir", lambda pkg, home: tmp_path)
    home = Home(tmp_path)
    inv = runner_module.Invocation(package, home, tmp_path, tmp_path, "run-1")  # type: ignore[arg-type]
    runner_module._launch_server(inv, PORT, f"http://127.0.0.1:{PORT}/health")
    return seen[0]


def test_valid_extra_parses_as_a_tuple(tmp_path: Path) -> None:
    root = _manifest_root(tmp_path, wsl_line='wsl_launch_extra = ["--reserve-vram", "20"]\n')

    assert _found(root) == set()
    package = load_registry(root).packages["echo"]
    assert package.server is not None
    assert package.server.wsl_launch_extra == ("--reserve-vram", "20")


def test_absent_extra_is_an_empty_tuple(tmp_path: Path) -> None:
    root = _manifest_root(tmp_path)

    assert _found(root) == set()
    package = load_registry(root).packages["echo"]
    assert package.server is not None
    assert package.server.wsl_launch_extra == ()


def test_string_extra_is_rejected(tmp_path: Path) -> None:
    root = _manifest_root(tmp_path, wsl_line='wsl_launch_extra = "--reserve-vram"\n')

    assert (MANIFEST, "engine.server.wsl_launch_extra", "value") in _found(root)


def test_non_string_entry_is_rejected(tmp_path: Path) -> None:
    root = _manifest_root(tmp_path, wsl_line='wsl_launch_extra = ["--reserve-vram", 1]\n')

    assert (MANIFEST, "engine.server.wsl_launch_extra", "type") in _found(root)


def test_extra_appended_with_substitution_under_wsl2_amd(monkeypatch, tmp_path: Path) -> None:
    _card(monkeypatch, "amd", wsl=True)
    package = _package(tmp_path)

    assert _launched_argv(monkeypatch, tmp_path, package) == [
        "python",
        "serve.py",
        "--port",
        str(PORT),
        "--reserve-vram",
        "20",
        "--mgmt-port",
        str(PORT),
    ]


def test_nvidia_launch_is_byte_identical(monkeypatch, tmp_path: Path) -> None:
    _card(monkeypatch, "nvidia", wsl=False)
    package = _package(tmp_path)

    assert _launched_argv(monkeypatch, tmp_path, package) == [
        "python",
        "serve.py",
        "--port",
        str(PORT),
    ]


def test_native_amd_launch_is_byte_identical(monkeypatch, tmp_path: Path) -> None:
    _card(monkeypatch, "amd", wsl=False)
    package = _package(tmp_path)

    assert _launched_argv(monkeypatch, tmp_path, package) == [
        "python",
        "serve.py",
        "--port",
        str(PORT),
    ]


def test_changed_list_applies_at_the_next_start_with_no_rebuild(
    monkeypatch, tmp_path: Path
) -> None:
    _card(monkeypatch, "amd", wsl=True)
    root = _manifest_root(tmp_path, wsl_line='wsl_launch_extra = ["--reserve-vram", "20"]\n')
    before = load_registry(root).packages["echo"]
    assert before.server is not None
    target = tmp_path / "checkout"
    target.mkdir()
    (target / "requirements.txt").write_text("torch\n", encoding="utf-8")
    marker_before = server_amd.marker(before, before.server, target)

    manifest = root / MANIFEST
    manifest.write_text(
        manifest.read_text(encoding="utf-8").replace(
            '"--reserve-vram", "20"', '"--reserve-vram", "8"'
        ),
        encoding="utf-8",
    )
    after = load_registry(root).packages["echo"]
    assert after.server is not None

    assert server_amd.extra_launch(after) == ("--reserve-vram", "8")
    assert server_amd.marker(after, after.server, target) == marker_before


def test_launch_note_is_empty_off_wsl(monkeypatch, tmp_path: Path) -> None:
    _card(monkeypatch, "amd", wsl=False)

    assert server_amd.launch_note(_package(tmp_path)) == ""  # type: ignore[arg-type]


def test_launch_note_names_the_extra_on_wsl(monkeypatch, tmp_path: Path) -> None:
    _card(monkeypatch, "amd", wsl=True)

    note = server_amd.launch_note(_package(tmp_path))  # type: ignore[arg-type]

    assert "--reserve-vram" in note
    assert "20" in note


def test_print_plan_shows_the_extra_line(monkeypatch, tmp_path: Path, capsys) -> None:
    _card(monkeypatch, "amd", wsl=True)
    package = _package(tmp_path)
    entry = plan_module.PlanEntry(
        package=package,  # type: ignore[arg-type]
        install=True,
        reason="fits this machine",
        launch=server_amd.launch_note(package),  # type: ignore[arg-type]
    )

    plan_module._print_plan([entry])

    assert "--reserve-vram" in capsys.readouterr().out


def test_doctor_ok_message_names_the_extra(monkeypatch, tmp_path: Path) -> None:
    _card(monkeypatch, "amd", wsl=True)
    monkeypatch.setattr(server_amd, "check_wsl_amd_libs", lambda *args, **kwargs: None)

    check = doctor._wsl_amd_libs(_package(tmp_path))  # type: ignore[arg-type]

    assert check.ok
    assert "--reserve-vram" in check.detail
