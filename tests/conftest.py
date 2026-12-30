import ipaddress
import os
import shutil
import socket
import subprocess
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any, NoReturn

import pytest
import uv

from facetmedia import probes_wsl
from facetmedia.home import Home
from tests.registry_server import FakeGitHub

FIXTURE_ROOT = Path(__file__).parent / "fixtures" / "registry"
HEAVY_REASON = "needs network and real models; run with FACET_HEAVY=1"


@pytest.fixture
def ahead_registry(tmp_path: Path) -> Path:
    """A registry with a future facet, label and otherwise unknown package."""
    root = tmp_path / "ahead-registry"
    shutil.copytree(FIXTURE_ROOT, root)
    index = root / "index.toml"
    with index.open("a", encoding="utf-8") as handle:
        handle.write(
            '\n[facets.hologram]\nlabel = "Hologram"\n'
            '[facets.hologram.i18n.es]\nlabel = "Holograma"\n'
            '\n[[packages]]\nname = "ahead"\n'
        )
    package = root / "packages" / "ahead"
    package.mkdir()
    (package / "package.toml").write_text(
        'name = "ahead"\nrequires_facet = ">=9"\nfacet = "hologram"\n'
        '[capabilities.future]\nkind = "hologram"\nunknown = true\n'
        "[future.section]\nunknown = true\n",
        encoding="utf-8",
    )
    return root


_REAL_ENSURE = Home.ensure


def _ensure_with_shared_python(home: Home) -> Home:
    """Run :meth:`Home.ensure`, then share the fresh interpreter dir.

    ``ensure`` creates an empty ``<home>/python``; replacing it with a link
    to the session's one install keeps ``uv`` from downloading a copy per
    home. Only a brand-new empty dir is swapped, so refused runs (which
    raise before creating anything) and homes that already installed stay
    untouched, and ``UV_PYTHON_INSTALL_DIR`` still names ``<home>/python``.
    """
    _REAL_ENSURE(home)
    shared = _SharedPython.path
    if shared is not None:
        python_dir = home.python_dir
        try:
            if (
                python_dir.is_dir()
                and not python_dir.is_symlink()
                and not any(python_dir.iterdir())
            ):
                python_dir.rmdir()
                python_dir.symlink_to(shared)
        except OSError:
            pass
    return home


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", f"heavy: {HEAVY_REASON}")
    Home.ensure = _ensure_with_shared_python  # type: ignore[method-assign]


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    if os.environ.get("FACET_HEAVY") == "1":
        return
    skip_heavy = pytest.mark.skip(reason=HEAVY_REASON)
    for item in items:
        if "heavy" in item.keywords:
            item.add_marker(skip_heavy)


def _is_local_host(host: object, *, allow_empty: bool) -> bool:
    """Return True if ``host`` names this machine (loopback or localhost)."""
    if host is None:
        return allow_empty
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    if not isinstance(host, str):
        return False
    if host == "":
        return allow_empty
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.split("%", 1)[0]).is_loopback
    except ValueError:
        return False


def _is_local_address(addr: object) -> bool:
    """Return True if a socket ``connect`` address stays on this machine."""
    if not isinstance(addr, tuple) or not addr:
        return True
    return _is_local_host(addr[0], allow_empty=False)


def _guard_hit(target: str, blocked: list[str], main_t: threading.Thread) -> NoReturn:
    """Fail immediately on any outbound attempt; record worker-thread hits."""
    if threading.current_thread() is not main_t:
        blocked.append(target)
    raise AssertionError(f"outbound network blocked: {target}")


@pytest.fixture(autouse=True)
def _block_network(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Block outbound sockets and DNS lookups for every test."""
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex
    real_getaddrinfo = socket.getaddrinfo
    main_t = threading.current_thread()
    blocked: list[str] = []

    def _connect(self: socket.socket, addr: Any) -> Any:
        if not _is_local_address(addr):
            _guard_hit(repr(addr), blocked, main_t)
        return real_connect(self, addr)

    def _connect_ex(self: socket.socket, addr: Any) -> int:
        if not _is_local_address(addr):
            _guard_hit(repr(addr), blocked, main_t)
        return real_connect_ex(self, addr)

    def _getaddrinfo(host: Any, port: Any, *args: Any, **kwargs: Any) -> Any:
        if not _is_local_host(host, allow_empty=True):
            _guard_hit(f"{host}:{port}", blocked, main_t)
        return real_getaddrinfo(host, port, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", _connect)
    monkeypatch.setattr(socket.socket, "connect_ex", _connect_ex)
    monkeypatch.setattr(socket, "getaddrinfo", _getaddrinfo)
    yield
    if blocked:
        raise AssertionError(f"worker blocked: {', '.join(blocked)}")


_OUTWARD_REGISTRY = Path(__file__).parent / "fixtures" / "outward-registry"

_PUBLISH_LOCAL_REGISTRY_TESTS = frozenset(
    {
        "test_a_post_asset_names_its_network_state_and_url",
        "test_the_gallery_card_carries_the_post_fields",
        "test_the_text_table_gives_a_post_its_own_line",
    }
)


@pytest.fixture(autouse=True)
def _outward_registry_for_locked_tests(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Point the outward-card tests at the local fixture registry.

    ``tests/test_publish.py`` is AEL-locked, so its AST must not change;
    the ``FACET_REGISTRY`` setup for its three network-touching tests lives
    here instead of in the file. Every other test keeps no override, so a
    missing-registry bug still surfaces through the network guard.
    """
    name = getattr(request.node, "name", "")
    nodeid = getattr(request.node, "nodeid", "")
    if name in _PUBLISH_LOCAL_REGISTRY_TESTS and "test_publish.py" in nodeid:
        monkeypatch.setenv("FACET_REGISTRY", str(_OUTWARD_REGISTRY))


@pytest.fixture(scope="session")
def shared_python(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """One Python 3.12 install for the whole run; every test home links to it.

    ``uv venv --python`` (via :func:`facetmedia.home.uv_env`) installs into
    ``<home>/python`` with ``only-managed``, so a home without that directory
    downloads its own 107 MB copy. Installing once here and symlinking every
    test home at that path keeps the suite under its temporary-disk budget.
    """
    target = tmp_path_factory.mktemp("shared-python")
    env = dict(os.environ)
    env["UV_PYTHON_INSTALL_DIR"] = str(target)
    env["UV_PYTHON_PREFERENCE"] = "only-managed"
    env["UV_NO_CONFIG"] = "1"
    env["UV_CACHE_DIR"] = str(target / "cache")
    subprocess.run(
        [uv.find_uv_bin(), "python", "install", "3.12"],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    shutil.rmtree(target / "cache", ignore_errors=True)
    _SharedPython.path = target
    return target


def link_python(home: Path, shared: Path) -> None:
    """Point ``<home>/python`` at the shared install, before any facet call."""
    home.mkdir(parents=True, exist_ok=True)
    link = home / "python"
    if not os.path.lexists(link):
        link.symlink_to(shared)


def make_sparse(path: Path, size: int) -> Path:
    """Create ``path`` as ``size`` bytes that take no disk blocks.

    Only for tests that check the size and never the content: the file is
    truncated, not filled, so a simulated model costs nothing on disk.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as handle:
        handle.truncate(size)
    return path


def link_tree(src: Path, dst: Path) -> Path:
    """Copy a directory tree by hard-linking each file instead of copying bytes.

    Only for copies no test mutates in place: ``write_text``/append truncate
    the shared inode, corrupting every other link (including the repo
    fixtures when linked directly). Tests that edit a manifest, an index, or
    any other existing file keep a private ``shutil.copytree``. Creating
    brand-new files inside the linked tree is safe: they get fresh inodes.
    """
    return Path(shutil.copytree(src, dst, copy_function=os.link))


@pytest.fixture(scope="session")
def session_registry(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """One pristine registry tree per session; per-test copies link from it.

    The fixture registry is only ~136 KiB, but ``shutil.copytree`` per test
    still duplicates it dozens of times across the run. This builds it once;
    read-only consumers then share blocks via :func:`link_tree`. Tests that
    edit an existing file in their copy (manifest, index, skill, shared
    module) must keep a private ``shutil.copytree``: an in-place write
    through a hard link would corrupt this shared tree for every later test.
    """
    target = tmp_path_factory.mktemp("session-registry")
    shutil.copytree(FIXTURE_ROOT, target, dirs_exist_ok=True)
    _PINNED_SEED_DIRS.append(target)
    return target


def link_default_home(shared: Path) -> Path:
    """Link the autouse per-test home's python dir; return the home."""
    home = Path(os.environ["FACET_HOME"])
    link_python(home, shared)
    return home


class _SharedPython:
    """Box for the one 3.12 install, published when the session runs."""

    path: Path | None = None


_PINNED_SEED_DIRS: list[Path] = []
"""Pinned-seed home roots, removed at session end when the run passes."""

# Seeds and fresh homes in AEL-bound verifier files must not be edited: the
# content hashes in .ael/ael.lock pin tests/test_run.py,
# tests/test_secret_gate.py and tests/test_secrets.py (any AST change fails
# ``ael check --strict``), so they are linked here instead. The fixture key
# gives the module and fixture name; the slot gives the home inside the
# fixture value (a Path, or the head of a tuple).
_AEL_PINNED_SEEDS = {
    ("tests.test_run", "seed_home"): 0,
    ("tests.test_secret_gate", "seed_home"): 0,
    ("tests.test_secrets", "poster_seed"): 0,
}

# Per-test fresh homes in tests/test_run.py pull or run before installing.
_AEL_PINNED_FRESH_HOME_NODEIDS = frozenset(
    {
        "tests/test_run.py::test_run_pulls_a_fresh_home_first",
        "tests/test_run.py::test_run_install_draws_progress_lines_instead_of_the_transcript",
        "tests/test_run.py::test_run_install_transcript_is_back_with_verbose",
        "tests/test_run.py::test_run_pulls_a_package_changed_since_install",
    }
)


# Home basenames the pinned seeds create via ``tmp_path_factory.mktemp``.
# Only these are pre-linked; sibling dirs (e.g. the poster registry copy)
# must stay plain directories.
_AEL_PINNED_HOME_DIRS = frozenset(
    {
        "facet-home-seed",
        "facet-secret-gate-seed",
        "facet-home-poster",
    }
)


@pytest.hookimpl(wrapper=True)
def pytest_fixture_setup(
    fixturedef: Any, request: pytest.FixtureRequest
) -> Iterator[Path | tuple[Path, ...]]:
    """Link the python dir of an AEL-pinned seed before it pulls.

    The link must exist before the fixture's ``pull`` runs, otherwise the
    seed downloads its own interpreter. Wrapping ``mktemp`` for the
    fixture's setup links each seed home at creation; the post-setup link
    below is only a safety net for paths ``mktemp`` did not create.
    """
    module = getattr(getattr(request, "module", None), "__name__", "")
    slot = _AEL_PINNED_SEEDS.get((module, fixturedef.argname))
    if slot is None:
        return (yield)
    shared = request.getfixturevalue("shared_python")
    factory = request.getfixturevalue("tmp_path_factory")
    real_mktemp = factory.mktemp
    created: list[Path] = []

    def _linking_mktemp(basename: str, *args: Any, **kwargs: Any) -> Path:
        path = real_mktemp(basename, *args, **kwargs)
        if basename in _AEL_PINNED_HOME_DIRS:
            link_python(path, shared)
            created.append(path)
        return path

    factory.mktemp = _linking_mktemp  # type: ignore[method-assign]
    try:
        value = yield
    finally:
        factory.mktemp = real_mktemp  # type: ignore[method-assign]
    home = value[slot] if isinstance(value, tuple) else value
    link_python(Path(home), shared)
    _PINNED_SEED_DIRS.extend(created)
    return value


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    """Remove the run's shared scratch after a passing run; keep it on failure.

    Covers the pinned-seed homes, the session registry copy and the one
    shared Python install (about 107 MB, linked from every test home).
    """
    if session.testsfailed == 0:
        for path in _PINNED_SEED_DIRS:
            shutil.rmtree(path, ignore_errors=True)
        if _SharedPython.path is not None:
            shutil.rmtree(_SharedPython.path, ignore_errors=True)


@pytest.fixture(autouse=True)
def _link_ael_pinned_fresh_home(
    request: pytest.FixtureRequest, tmp_path: Path, shared_python: Path
) -> None:
    """Link the fresh home of an AEL-pinned test before it installs."""
    if request.node.nodeid in _AEL_PINNED_FRESH_HOME_NODEIDS:
        link_python(tmp_path / "fresh-home", shared_python)


@pytest.fixture(autouse=True)
def _facet_home_tmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, shared_python: Path) -> None:
    # Requesting ``shared_python`` installs the one interpreter before any
    # test runs; the home itself is only created (and linked) by the
    # ``ensure`` wrapper on first use, so refused runs still create nothing.
    _ = shared_python
    monkeypatch.setenv("FACET_HOME", str(tmp_path / "facet-home"))
    # No test may reach the network by accident: the update check is off unless
    # a test deletes this variable to exercise it against a fake server.
    monkeypatch.setenv("FACET_NO_UPDATE_CHECK", "1")


@pytest.fixture(autouse=True)
def _no_wsl_adapters(monkeypatch: pytest.MonkeyPatch) -> None:
    """Neutralise the WSL2 display-adapter route for every test.

    This lab box is WSL2 with a real GPU, so without this the probes would
    spawn the DXCore child in tests that fake an empty sysfs tree. The
    route's own tests live in tests/test_probes_wsl.py and call around this.
    """
    monkeypatch.setattr(probes_wsl, "adapters", lambda: [])


@pytest.fixture
def fake_github(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeGitHub]:
    """Serve both GitHub endpoints locally and point facet at them."""
    server = FakeGitHub().start()
    monkeypatch.setenv("FACET_GITHUB_GIT", server.base)
    monkeypatch.setenv("FACET_GITHUB_CODELOAD", server.base)
    monkeypatch.delenv("FACET_REGISTRY", raising=False)
    monkeypatch.delenv("FACET_REGISTRY_REF", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    try:
        yield server
    finally:
        server.stop()
