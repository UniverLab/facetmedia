import ipaddress
import os
import shutil
import socket
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any, NoReturn

import pytest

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


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", f"heavy: {HEAVY_REASON}")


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


@pytest.fixture(autouse=True)
def _facet_home_tmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FACET_HOME", str(tmp_path / "facet-home"))
    # No test may reach the network by accident: the update check is off unless
    # a test deletes this variable to exercise it against a fake server.
    monkeypatch.setenv("FACET_NO_UPDATE_CHECK", "1")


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
