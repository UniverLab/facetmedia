"""The WSL Windows-install search: ``/mnt/c`` folders behind ``resolve``.

Config, env and ``PATH`` keep priority and are never probed past; outside
WSL nothing new is searched. ``WINDOWS_ROOT`` and ``_under_wsl`` are patched
here, so no test touches the real ``/mnt/c`` or ``/proc``.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from facetmedia import config as config_module
from facetmedia.home import Home
from facetmedia.registry_types import HostApp

BLENDER = HostApp(app="blender", min_version="4.0", config_key="blender.path", env="BLENDER_EXE")
FREECAD = HostApp(app="freecad", min_version="1.0", config_key="freecad.path", env="FREECAD_EXE")
FIX = "facet config set blender.path /path/to/blender"


def _stub(root: Path, relative: str, banner: str, app_version: str) -> Path:
    """An executable ``--version`` stub standing in for a Windows binary."""
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"#!{sys.executable}\n"
        "import sys\n"
        "if '--version' in sys.argv:\n"
        f"    print({banner!r} + ' ' + {app_version!r})\n",
        encoding="utf-8",
    )
    path.chmod(0o755)
    return path


def _dead(root: Path, relative: str) -> Path:
    """A non-executable file: its version probe fails, so it reads unknown."""
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("not a binary\n", encoding="utf-8")
    return path


@pytest.fixture
def wsl(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, dict[str, int]]:
    """A fake ``/mnt/c`` under WSL with an empty ``PATH`` and no config."""
    root = tmp_path / "mnt-c"
    empty = tmp_path / "empty-path"
    empty.mkdir()
    calls: dict[str, int] = {}
    real_probe = config_module.probe_version

    def counting(binary: str) -> str | None:
        calls[binary] = calls.get(binary, 0) + 1
        return real_probe(binary)

    monkeypatch.setattr(config_module, "WINDOWS_ROOT", root)
    monkeypatch.setattr(config_module, "_under_wsl", lambda: True)
    monkeypatch.setattr(config_module, "probe_version", counting)
    monkeypatch.setenv("PATH", str(empty))
    monkeypatch.delenv("BLENDER_EXE", raising=False)
    monkeypatch.delenv("FREECAD_EXE", raising=False)
    return root, empty, calls


def test_single_compatible_install_resolves(wsl: tuple[Path, Path, dict[str, int]]) -> None:
    root, _, _ = wsl
    exe = _stub(
        root, "Program Files/Blender Foundation/Blender 5.2/blender.exe", "Blender", "5.2.0"
    )

    resolved = config_module.resolve(Home.from_env(), BLENDER)

    assert resolved == config_module.HostAppPath(str(exe), "Windows install Blender 5.2", "5.2.0")
    path, problem = config_module.host_app_check(BLENDER, Home.from_env())
    assert problem is None
    assert path == resolved
    assert config_module.host_app_found_text(BLENDER, path) == (
        f"blender 5.2.0 at {exe} (Windows install Blender 5.2)"
    )


def test_several_versions_pick_the_highest_compatible(
    wsl: tuple[Path, Path, dict[str, int]],
) -> None:
    root, _, _ = wsl
    _stub(root, "Program Files/Blender Foundation/Blender 3.6/blender.exe", "Blender", "3.6.0")
    _stub(root, "Program Files/Blender Foundation/Blender 4.2/blender.exe", "Blender", "4.2.0")
    newest = _stub(
        root, "Program Files/Blender Foundation/Blender 5.2/blender.exe", "Blender", "5.2.0"
    )
    _dead(root, "Program Files/Blender Foundation/Blender 9.9/blender.exe")

    resolved = config_module.resolve(Home.from_env(), BLENDER)

    assert resolved is not None
    assert resolved.path == str(newest)
    assert resolved.location == "Windows install Blender 5.2"
    assert resolved.version == "5.2.0"


def test_only_incompatible_installs_name_each_folder(
    wsl: tuple[Path, Path, dict[str, int]],
) -> None:
    root, _, _ = wsl
    _stub(root, "Program Files/Blender Foundation/Blender 3.1/blender.exe", "Blender", "3.1.0")
    _stub(root, "Program Files/Blender Foundation/Blender 3.6/blender.exe", "Blender", "3.6.0")
    _dead(root, "Program Files/Blender Foundation/Blender 9.9/blender.exe")

    problem = config_module.host_app_problem(BLENDER, Home.from_env())

    assert problem is not None
    assert problem.message == (
        "blender 4.0+ not found (config blender.path, env BLENDER_EXE, PATH all empty; "
        "Windows installs: Blender 3.1 3.1.0, Blender 3.6 3.6.0, Blender 9.9 unknown; "
        f"need 4.0+); fix: {FIX}"
    )
    assert problem.fix == FIX


def test_config_wins_without_touching_the_windows_tree(
    wsl: tuple[Path, Path, dict[str, int]], tmp_path: Path
) -> None:
    root, _, calls = wsl
    windows_exe = _stub(
        root, "Program Files/Blender Foundation/Blender 5.2/blender.exe", "Blender", "5.2.0"
    )
    configured = _stub(tmp_path, "configured-blender", "Blender", "4.2.0")
    home = Home.from_env()
    config_module.config_file(home).parent.mkdir(parents=True, exist_ok=True)
    config_module.config_file(home).write_text(f'blender.path = "{configured}"\n', encoding="utf-8")

    resolved = config_module.resolve(home, BLENDER)

    assert resolved == config_module.HostAppPath(str(configured), "config blender.path")
    assert str(windows_exe) not in calls


def test_outside_wsl_the_windows_tree_is_ignored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "mnt-c"
    _stub(root, "Program Files/Blender Foundation/Blender 5.2/blender.exe", "Blender", "5.2.0")
    empty = tmp_path / "empty-path"
    empty.mkdir()
    monkeypatch.setattr(config_module, "WINDOWS_ROOT", root)
    monkeypatch.setattr(config_module, "_under_wsl", lambda: False)
    monkeypatch.setenv("PATH", str(empty))
    monkeypatch.delenv("BLENDER_EXE", raising=False)

    assert config_module.resolve(Home.from_env(), BLENDER) is None
    problem = config_module.host_app_problem(BLENDER, Home.from_env())

    assert problem is not None
    assert problem.message == (
        f"blender 4.0+ not found (config blender.path, env BLENDER_EXE, PATH all empty); fix: {FIX}"
    )


def test_freecad_prefers_freecadcmd_and_names_the_version_folder(
    wsl: tuple[Path, Path, dict[str, int]],
) -> None:
    root, _, _ = wsl
    preferred = _stub(root, "Program Files/FreeCAD 1.0/bin/freecadcmd.exe", "FreeCAD", "1.0.0")
    _stub(root, "Program Files/FreeCAD 1.0/bin/FreeCAD.exe", "FreeCAD", "1.0.0")
    legacy = _stub(root, "Program Files/FreeCAD 0.21/bin/FreeCAD.exe", "FreeCAD", "0.21.0")

    resolved = config_module.resolve(Home.from_env(), FREECAD)

    assert resolved is not None
    assert resolved.path == str(preferred)
    assert resolved.location == "Windows install FreeCAD 1.0"
    assert legacy.exists()
