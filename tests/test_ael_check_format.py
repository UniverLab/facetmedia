"""Tests for scripts/ael_check.sh format-only verifier lock refresh."""

import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "ael_check.sh"
AEL_CHECK_TIMEOUT_SECONDS = 600
BASH = shutil.which("bash")
GIT = shutil.which("git")
NPX = shutil.which("npx")

SYSTEM_K = """\
import ael
import ael.impl
import ael.ref

ael.Component("c") {
    title = "c"
    statement = "Test component."
    preserves = [ref.invariant("inv")]
}

ael.Invariant("inv") {
    category = "consistency"
    title = "inv"
    statement = "Test invariant."
    scope = [ref.component("c")]
}

impl.Bind(ref.component("c")) {
    owns = [impl.glob("src/*.py")]
    code = [impl.symbol("f", file = "src/a.py")]
}

impl.Bind(ref.invariant("inv")) {
    verified_by = [impl.file("tests/test_probe.py")]
}
"""


def _env() -> dict[str, str]:
    env = dict(os.environ)
    env["AEL_NO_DAEMON"] = "1"
    return env


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    assert GIT is not None, "git must be on PATH"
    return subprocess.run(
        [GIT, *args],
        cwd=repo,
        env=_env(),
        capture_output=True,
        text=True,
        timeout=AEL_CHECK_TIMEOUT_SECONDS,
        check=True,
    )


def _commit_all(repo: Path, message: str) -> None:
    _git(repo, "add", "-A")
    _git(
        repo,
        "-c",
        "commit.gpgsign=false",
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.com",
        "commit",
        "-m",
        message,
    )


def _setup_repo(tmp_path: Path) -> tuple[Path, bytes]:
    assert NPX is not None, "npx must be on PATH"
    shutil.copytree(ROOT / ".ael", tmp_path / ".ael")
    lock_path = tmp_path / ".ael" / "ael.lock"
    lock_path.unlink(missing_ok=True)
    (tmp_path / ".ael" / "system.k").write_text(SYSTEM_K, encoding="utf-8")

    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("def f(x:int)->int: return x\n", encoding="utf-8")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_probe.py").write_text(
        "def test_ok():\n assert 1==1\n",
        encoding="utf-8",
    )

    _git(tmp_path, "init")
    subprocess.run(
        [NPX, "-y", "@0xff-ai/ael@0.2.0", "lock", "--no-daemon"],
        cwd=tmp_path,
        env=_env(),
        capture_output=True,
        text=True,
        timeout=AEL_CHECK_TIMEOUT_SECONDS,
        check=True,
    )
    _commit_all(tmp_path, "init")
    return lock_path, lock_path.read_bytes()


def _run_check(repo: Path) -> subprocess.CompletedProcess[str]:
    assert BASH is not None, "bash must be on PATH"
    return subprocess.run(
        [BASH, str(SCRIPT)],
        cwd=repo,
        env=_env(),
        capture_output=True,
        text=True,
        timeout=AEL_CHECK_TIMEOUT_SECONDS,
        check=False,
    )


def _dirty_paths(repo: Path) -> set[str]:
    output = _git(repo, "status", "--porcelain").stdout
    return {line[3:] for line in output.splitlines() if line}


def test_reformatted_passes(tmp_path: Path) -> None:
    lock_path, old_lock = _setup_repo(tmp_path)
    (tmp_path / "tests" / "test_probe.py").write_text(
        "def test_ok():\n assert  1  ==  1\n",
        encoding="utf-8",
    )

    result = _run_check(tmp_path)
    combined = result.stdout + result.stderr

    assert result.returncode == 0, combined
    assert "ael-check: format-only:" in combined
    assert "tests/test_probe.py" in combined
    assert lock_path.read_bytes() != old_lock
    assert _dirty_paths(tmp_path) == {"tests/test_probe.py", ".ael/ael.lock"}


def test_committed_reformat_passes(tmp_path: Path) -> None:
    lock_path, old_lock = _setup_repo(tmp_path)
    (tmp_path / "tests" / "test_probe.py").write_text(
        "def test_ok():\n assert  1  ==  1\n",
        encoding="utf-8",
    )
    _commit_all(tmp_path, "reformat probe")

    result = _run_check(tmp_path)
    combined = result.stdout + result.stderr

    assert result.returncode == 0, combined
    assert "ael-check: format-only:" in combined
    assert "tests/test_probe.py" in combined
    assert lock_path.read_bytes() != old_lock
    assert _dirty_paths(tmp_path) == {".ael/ael.lock"}


def test_edited_fails(tmp_path: Path) -> None:
    lock_path, old_lock = _setup_repo(tmp_path)
    (tmp_path / "tests" / "test_probe.py").write_text(
        "def test_ok():\n assert 1==2\n",
        encoding="utf-8",
    )

    result = _run_check(tmp_path)
    combined = result.stdout + result.stderr

    assert result.returncode != 0
    assert "drift/verifier-modified" in combined
    assert "ael lock" in combined
    assert lock_path.read_bytes() == old_lock


def test_reformat_sig_drift_fails(tmp_path: Path) -> None:
    lock_path, old_lock = _setup_repo(tmp_path)
    (tmp_path / "tests" / "test_probe.py").write_text(
        "def test_ok():\n assert  1  ==  1\n",
        encoding="utf-8",
    )
    (tmp_path / "src" / "a.py").write_text("def f(x:str)->str: return x\n", encoding="utf-8")

    result = _run_check(tmp_path)
    combined = result.stdout + result.stderr

    assert result.returncode != 0
    assert "drift/signature-changed" in combined
    assert lock_path.read_bytes() == old_lock
