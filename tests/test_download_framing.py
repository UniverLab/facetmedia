"""A cut body is retried; a whole body with a wrong hash is not.

A local TCP server speaks raw HTTP/1.0 so the tests control the exact
bytes: the declared length, the chunk framing, and where the body stops.
"""

from __future__ import annotations

import hashlib
import http.client
import socket
import socketserver
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path

import pytest

from facetmedia.contract import FacetError
from facetmedia.env import download as env_download
from facetmedia.env.download import (
    Access,
    _download_with_retries,
    _stream_to_part,
    model_url,
)
from facetmedia.home import Home
from facetmedia.registry_types import Model


class _RawSite:
    """A loopback TCP server that answers with caller-built raw responses."""

    def __init__(self) -> None:
        self.routes: dict[str, bytes] = {}
        self.hits = 0
        self._lock = threading.Lock()
        site = self

        class Handler(socketserver.BaseRequestHandler):
            def handle(self) -> None:
                request = b""
                self.request.settimeout(5)
                try:
                    while b"\r\n\r\n" not in request:
                        data = self.request.recv(4096)
                        if not data:
                            break
                        request += data
                except TimeoutError:
                    pass
                try:
                    target = request.split(b" ", 2)[1].decode("latin-1")
                except IndexError:
                    target = "/"
                with site._lock:
                    site.hits += 1
                payload = site.routes.get(
                    target, b"HTTP/1.0 404 Not Found\r\nConnection: close\r\n\r\n"
                )
                self.request.sendall(payload)
                with suppress(OSError):
                    self.request.shutdown(socket.SHUT_WR)

        self._server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self.port: int = self._server.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()


@pytest.fixture
def raw() -> Iterator[_RawSite]:
    site = _RawSite()
    yield site
    site.close()


@pytest.fixture
def no_sleep(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    sleeps: list[float] = []
    monkeypatch.setattr(time, "sleep", sleeps.append)
    return sleeps


def test_length_cut_is_retried(raw: _RawSite, tmp_path: Path, no_sleep: list[float]) -> None:
    raw.routes["/cut"] = (
        b"HTTP/1.0 200 OK\r\nContent-Length: 10000\r\nConnection: close\r\n\r\n" + b"x" * 3000
    )
    part = tmp_path / "model.part"
    with pytest.raises(FacetError) as excinfo:
        _download_with_retries(part, lambda: _stream_to_part(raw.base + "/cut", part))
    assert excinfo.value.message == (
        "download failed after 3 attempts: connection closed after 3000 of 10000 bytes"
    )
    assert raw.hits == env_download.ATTEMPTS
    assert no_sleep == [2.0, 8.0]
    assert not part.exists()


def test_chunked_cut_ignores_content_length(
    raw: _RawSite, tmp_path: Path, no_sleep: list[float]
) -> None:
    raw.routes["/chunked"] = (
        b"HTTP/1.1 200 OK\r\n"
        b"Transfer-Encoding: chunked\r\n"
        b"Content-Length: 99999\r\n"
        b"Connection: close\r\n\r\n" + b"64\r\n" + b"y" * 100 + b"\r\n100\r\n" + b"z" * 40
    )
    part = tmp_path / "model.part"
    totals: list[int] = []
    with pytest.raises(FacetError) as excinfo:
        _download_with_retries(
            part, lambda: _stream_to_part(raw.base + "/chunked", part, on_total=totals.append)
        )
    assert excinfo.value.message == (
        "download failed after 3 attempts: connection closed after 100 bytes of a chunked body"
    )
    assert totals == []
    assert raw.hits == env_download.ATTEMPTS
    assert no_sleep == [2.0, 8.0]
    assert not part.exists()


def test_close_delimited_body_is_accepted(raw: _RawSite, tmp_path: Path) -> None:
    body = b"q" * 3000
    raw.routes["/close"] = b"HTTP/1.0 200 OK\r\nConnection: close\r\n\r\n" + body
    digest, size = _stream_to_part(raw.base + "/close", tmp_path / "model.part")
    assert (digest, size) == (hashlib.sha256(body).hexdigest(), 3000)
    assert raw.hits == 1


def test_file_source_is_unchanged(tmp_path: Path) -> None:
    body = b"f" * 3000
    source = tmp_path / "src.bin"
    source.write_bytes(body)
    digest, size = _stream_to_part(source.as_uri(), tmp_path / "model.part")
    assert (digest, size) == (hashlib.sha256(body).hexdigest(), 3000)


class _FakeSource:
    """A scripted response body: bytes values are returned, exceptions raised."""

    def __init__(self, headers: dict[str, str], script: list[bytes | Exception]) -> None:
        self.headers = headers
        self._script = script

    def read(self, _size: int = 0, /) -> bytes:
        action = self._script.pop(0)
        if isinstance(action, Exception):
            raise action
        return action


@contextmanager
def _fake_opened(headers: dict[str, str], script: list[bytes | Exception]) -> Iterator[_FakeSource]:
    yield _FakeSource(headers, script)


def _run_fake(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    headers: dict[str, str],
    script: list[bytes | Exception],
) -> tuple[str, int]:
    opened = _fake_opened(headers, script)
    monkeypatch.setattr(env_download, "_opened", lambda _url, _token=None: opened)
    return _stream_to_part("http://example.test/x", tmp_path / "p.part")


def test_incomplete_read_on_length_counts_partial(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    with pytest.raises(OSError, match=r"connection closed after 5 of 10 bytes"):
        _run_fake(
            monkeypatch,
            tmp_path,
            {"Content-Length": "10"},
            [b"a" * 3, http.client.IncompleteRead(b"ab", 5)],
        )


def test_value_error_on_chunked_counts_received(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    with pytest.raises(OSError, match=r"connection closed after 0 bytes of a chunked body"):
        _run_fake(
            monkeypatch, tmp_path, {"Transfer-Encoding": "chunked"}, [ValueError("bad chunk")]
        )


def test_incomplete_read_on_close_delimited_propagates(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    with pytest.raises(http.client.IncompleteRead):
        _run_fake(monkeypatch, tmp_path, {}, [http.client.IncompleteRead(b"ab", 5)])


def test_complete_body_with_wrong_hash_is_not_retried(raw: _RawSite, tmp_path: Path) -> None:
    body = b"w" * 3000
    raw.routes["/full"] = (
        b"HTTP/1.0 200 OK\r\nContent-Length: 3000\r\nConnection: close\r\n\r\n" + body
    )
    home = Home(tmp_path / "facet-home")
    home.tmp_dir.mkdir(parents=True, exist_ok=True)
    model = Model(
        id="m",
        spdx="MIT",
        commercial_use=True,
        requires_acceptance=False,
        bytes=len(body),
        url=raw.base + "/full",
        sha256="0" * 64,
        path="m.bin",
    )
    with pytest.raises(FacetError, match="sha256 mismatch"):
        model_url(model, home, Access("pkg", None))
    assert raw.hits == 1
