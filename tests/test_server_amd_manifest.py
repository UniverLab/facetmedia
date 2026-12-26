"""``[engine.server.amd]`` manifest rules: every error of the table, and its gpu gate."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from facetmedia.registry import load_registry, validate_registry
from facetmedia.registry_types import AmdBuild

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


def _found(root: Path) -> set[tuple[str, str, str]]:
    return {(p["file"], p["key"], p["problem"]) for p in validate_registry(root)}


def _manifest(
    tmp_path: Path,
    *,
    amd: str = AMD_BLOCK,
    gpu: str = "true",
    vendors: str | None = '["nvidia", "amd"]',
    lock: str | None = PINNED,
    lock_name: str = "amd.lock",
) -> tuple[Path, set[tuple[str, str, str]]]:
    """The fixture registry with echo on a server, its ``amd`` table and lock file."""
    root = tmp_path / "registry"
    shutil.copytree(FIXTURES, root)
    manifest = root / MANIFEST
    body = manifest.read_text(encoding="utf-8")
    extra = "" if vendors is None else f"\ngpu_vendors = {vendors}"
    body = body.replace("gpu = false", f"gpu = {gpu}{extra}")
    manifest.write_text(body + SERVER_BLOCK + amd, encoding="utf-8")
    if lock is not None:
        (root / "packages" / "echo" / lock_name).write_text(lock, encoding="utf-8")
    return root, _found(root)


def test_valid_amd_table_loads_into_the_server(tmp_path: Path) -> None:
    root, found = _manifest(tmp_path)

    assert found == set()
    package = load_registry(root).packages["echo"]
    assert package.server is not None
    assert package.server.amd == AmdBuild(lock="amd.lock", index_url=ROCM_URL)


def test_server_without_amd_table_has_no_amd_build(tmp_path: Path) -> None:
    root, found = _manifest(tmp_path, amd="", lock=None)

    assert found == set()
    package = load_registry(root).packages["echo"]
    assert package.server is not None
    assert package.server.amd is None


@pytest.mark.parametrize(
    ("amd", "key", "problem"),
    [
        (AMD_BLOCK.replace('lock = "amd.lock"\n', ""), "engine.server.amd.lock", "required"),
        (
            AMD_BLOCK.replace(f'index_url = "{ROCM_URL}"\n', ""),
            "engine.server.amd.index_url",
            "required",
        ),
        (AMD_BLOCK + "extra = 1\n", "engine.server.amd.extra", "unknown"),
        (
            AMD_BLOCK.replace(ROCM_URL, "http://download.example/whl"),
            "engine.server.amd.index_url",
            "value",
        ),
        (AMD_BLOCK.replace(ROCM_URL, "not a url"), "engine.server.amd.index_url", "value"),
        (AMD_BLOCK.replace('"amd.lock"', '"/etc/amd.lock"'), "engine.server.amd.lock", "value"),
        (AMD_BLOCK.replace('"amd.lock"', '"../amd.lock"'), "engine.server.amd.lock", "value"),
        (AMD_BLOCK.replace('"amd.lock"', '"missing.lock"'), "engine.server.amd.lock", "value"),
    ],
)
def test_amd_table_rejects_a_bad_key(tmp_path: Path, amd: str, key: str, problem: str) -> None:
    _root, found = _manifest(tmp_path, amd=amd)

    assert (MANIFEST, key, problem) in found


@pytest.mark.parametrize(
    "lock",
    [
        f"requests>=2 \\\n    {HASH_A}\n",
        "torch==2.5.1+rocm6.2\n",
        "# only a comment\n",
        "",
        f"-r base.txt\n{PINNED}",
        f"-e .\n{PINNED}",
    ],
)
def test_lock_must_pin_every_line_and_hash_it(tmp_path: Path, lock: str) -> None:
    _root, found = _manifest(tmp_path, lock=lock)

    assert found == {(MANIFEST, "engine.server.amd.lock", "value")}


def test_lock_with_comments_and_continuations_is_accepted(tmp_path: Path) -> None:
    lock = f"# generated\nnumpy==1.26.4 \\\n    {HASH_A}\n# via torch\n{PINNED}"
    _root, found = _manifest(tmp_path, lock=lock)

    assert found == set()


@pytest.mark.parametrize(
    ("gpu", "vendors"),
    [("false", None), ("true", '["nvidia"]')],
)
def test_amd_table_needs_a_gpu_that_lists_amd(
    tmp_path: Path, gpu: str, vendors: str | None
) -> None:
    _root, found = _manifest(tmp_path, gpu=gpu, vendors=vendors)

    assert (MANIFEST, "engine.server.amd", "requires gpu = true and amd in gpu_vendors") in found
