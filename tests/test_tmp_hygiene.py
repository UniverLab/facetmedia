"""Temp-disk hygiene: sparse fakes, linked trees, and passing-run cleanup.

Size policy: a test that simulates a large file (model bytes, disk size,
video size) creates it sparse (``open`` + ``truncate``) and never writes
real filler bytes of that size. "Large" here means content-unchecked bulk:
the range fixtures (``tests/test_preview_range.py``) assert exact response
bodies byte for byte, so their ~200 KiB files stay real; everything else
that only needs a size uses :func:`make_sparse`.

Sharing policy: registry and facet-home trees are built once per session
(``session_registry``, ``shared_python``) and per-test copies link through
:func:`link_tree`. Copies a test mutates in place (manifest, index, skill,
shared module) keep a private ``shutil.copytree``: an in-place write
through a hard link would corrupt the shared tree for later tests.

Cleanup policy: after a full run that passes, the pytest temp directory of
that run is empty or absent, and no test directory above 10 MB remains.
``pyproject.toml`` keeps only the last failed run (``tmp_path_retention_count
= 1``) and :func:`pytest_sessionfinish` removes the shared scratch
(``_PINNED_SEED_DIRS`` and the one Python install) when ``testsfailed == 0``.
Module seed homes link that same install (never a private copy) and remove
themselves under the same condition, so nothing they hold counts as bulk.

Size is disk usage (``st_blocks``), counted without following symlinks —
like :func:`facetmedia.prune.dir_bytes`. Sparse fakes and linked trees cost
no extra disk, so only real, unshared bytes can push a directory over the
ceiling.
"""

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.conftest import (
    _PINNED_SEED_DIRS,
    _SharedPython,
    link_tree,
    make_sparse,
    pytest_sessionfinish,
)
from tests.test_preview_range import BIG, SMALL

FAKE_BYTES = 64 * 1024 * 1024
BLOCK_BYTES = 512
LARGE_DIR_BYTES = 10 * 1024 * 1024


def _disk_bytes(path: Path) -> int:
    """Disk bytes under ``path`` without following symlinks.

    A symlink (to a file or a directory) counts as nothing: the linked
    bytes belong to their own tree, which the scan judges on its own when
    it appears in the temp directory. A sparse file reports its blocks,
    so :func:`make_sparse` fakes cost nothing here.
    """
    try:
        if path.is_symlink():
            return 0
        if not path.is_dir():
            return _file_blocks(path)
        entries = list(os.scandir(path))
    except OSError:
        return 0
    total = 0
    for entry in entries:
        try:
            if entry.is_dir(follow_symlinks=False):
                total += _disk_bytes(Path(entry.path))
            elif entry.is_file(follow_symlinks=False):
                total += _file_blocks(Path(entry.path))
        except OSError:
            continue
    return total


def _file_blocks(path: Path) -> int:
    """Disk bytes of one file; falls back to apparent size without blocks."""
    try:
        stat = path.stat()
    except OSError:
        return 0
    blocks = getattr(stat, "st_blocks", None)
    if blocks is None:
        return stat.st_size
    return blocks * BLOCK_BYTES


def test_range_fixtures_are_small_content_not_large_filler() -> None:
    """The preview-range fixtures stay real because they are small content.

    ``SMALL``/``BIG`` are deterministic byte sequences asserted byte for
    byte by the range tests, and both sit far below the 10 MB large-dir
    ceiling — so the sparse rule (content-unchecked bulk only) does not
    apply to them and no ``make_sparse`` swap is owed there.
    """
    assert 0 < len(SMALL) < LARGE_DIR_BYTES
    assert 0 < len(BIG) < LARGE_DIR_BYTES
    assert bytes(len(SMALL)) != SMALL
    assert bytes(len(BIG)) != BIG


def test_sparse_has_size_without_blocks(tmp_path: Path) -> None:
    path = make_sparse(tmp_path / "model.bin", FAKE_BYTES)
    stat = path.stat()
    assert stat.st_size == FAKE_BYTES
    assert stat.st_blocks * BLOCK_BYTES < FAKE_BYTES


def test_link_tree_shares_inodes(tmp_path: Path) -> None:
    src = tmp_path / "src"
    (src / "sub").mkdir(parents=True)
    (src / "sub" / "a.txt").write_text("hello", encoding="utf-8")
    dst = link_tree(src, tmp_path / "dst")
    original = (src / "sub" / "a.txt").stat()
    linked = (dst / "sub" / "a.txt").stat()
    assert (linked.st_ino, linked.st_dev) == (original.st_ino, original.st_dev)
    assert (dst / "sub" / "a.txt").read_text(encoding="utf-8") == "hello"


def test_retention_keeps_only_failed_runs(request: pytest.FixtureRequest) -> None:
    """The run keeps temp only for debugging failures, and only the latest."""
    assert request.config.getini("tmp_path_retention_policy") == "failed"
    assert int(request.config.getini("tmp_path_retention_count")) == 1


def test_sessionfinish_removes_shared_scratch_on_pass(tmp_path: Path) -> None:
    """A passing run deletes the pinned seeds and the shared interpreter."""
    seed = tmp_path / "seed-home"
    seed.mkdir()
    (seed / "python").mkdir()
    install = tmp_path / "shared-python"
    install.mkdir()
    # Replace, never append: the live session may hold other seeds (pinned
    # homes, the shared interpreter), and this probe must not delete them.
    saved_seeds = list(_PINNED_SEED_DIRS)
    saved_shared = _SharedPython.path
    _PINNED_SEED_DIRS[:] = [seed]
    _SharedPython.path = install
    try:
        pytest_sessionfinish(SimpleNamespace(testsfailed=0), 0)
    finally:
        _PINNED_SEED_DIRS[:] = saved_seeds
        _SharedPython.path = saved_shared
    assert not seed.exists()
    assert not install.exists()


def test_sessionfinish_keeps_shared_scratch_on_failure(tmp_path: Path) -> None:
    """A failing run keeps everything, so the failure can be debugged."""
    seed = tmp_path / "seed-home"
    seed.mkdir()
    install = tmp_path / "shared-python"
    install.mkdir()
    saved_seeds = list(_PINNED_SEED_DIRS)
    saved_shared = _SharedPython.path
    _PINNED_SEED_DIRS.append(seed)
    _SharedPython.path = install
    try:
        pytest_sessionfinish(SimpleNamespace(testsfailed=1), 1)
    finally:
        _PINNED_SEED_DIRS[:] = saved_seeds
        _SharedPython.path = saved_shared
    assert seed.is_dir()
    assert install.is_dir()


def test_no_untracked_large_dirs_in_basetemp(
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    """Every basetemp dir above 10 MB is registered for end-of-run removal.

    This is the in-run form of "after a passing run no test directory above
    10 MB remains": while the run is live the shared interpreter and pinned
    seeds legitimately exceed the ceiling, so each one must be tracked in
    ``_SharedPython.path`` or ``_PINNED_SEED_DIRS``, which
    :func:`pytest_sessionfinish` removes when the run passes.
    """
    base = tmp_path_factory.getbasetemp()
    tracked: list[Path] = list(_PINNED_SEED_DIRS)
    if _SharedPython.path is not None:
        tracked.append(_SharedPython.path)
    offenders = []
    seen: set[Path] = set()
    for entry in base.iterdir():
        # pytest keeps a `<name>current` symlink aliasing the latest numbered
        # run; resolve it so the alias is not counted (or flagged) twice.
        child = entry.resolve()
        if child in seen:
            continue
        seen.add(child)
        if any(child == track or track in child.parents for track in tracked):
            continue
        size = _disk_bytes(child)
        if size > LARGE_DIR_BYTES:
            offenders.append(f"{child}: {size} bytes")
    assert offenders == []
