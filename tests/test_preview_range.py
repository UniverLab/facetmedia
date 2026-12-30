"""Byte ranges on the preview servers, so audio and video seek on a phone."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from http.client import HTTPMessage
from pathlib import Path

import pytest

from facetmedia.preview_folder import collect
from facetmedia.preview_range import _parse_range
from facetmedia.preview_server import (
    _CHUNK_BYTES,
    GallerySite,
    Site,
    make_gallery_server,
    make_server,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "registry"
VIEWERS = FIXTURES / "viewers"

SMALL = bytes(range(256)) * 4
BIG = bytes(range(256)) * 800

HTTP_OK = 200
HTTP_PARTIAL = 206
HTTP_UNSATISFIABLE = 416


def _request(
    port: int, path: str, method: str = "GET", headers: dict[str, str] | None = None
) -> tuple[int, HTTPMessage, bytes]:
    """One request against the test server: status, headers and body."""
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}", method=method, headers=headers or {}
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:  # noqa: S310
            return response.status, response.headers, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers, exc.read()


@contextmanager
def _single_server(directory: Path) -> Iterator[int]:
    """Serve ``directory`` as one asset's files on a free port."""
    names = frozenset(path.name for path in directory.iterdir() if path.is_file())
    site = Site(
        viewer_root=VIEWERS / "generic",
        kit_root=VIEWERS / "_kit",
        asset_dir=directory,
        asset_names=names,
    )
    server = make_server(0, site)
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
    )
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        thread.join(timeout=10)
        server.server_close()


@contextmanager
def _gallery_server(folder: Path) -> Iterator[int]:
    """Serve ``folder`` as a gallery with ``clip.bin`` as the current asset."""
    site = GallerySite(
        gallery_root=VIEWERS / "gallery",
        kit_root=VIEWERS / "_kit",
        folder_name=folder.name,
        assets=collect(folder),
        folder=folder,
        kinds=None,
    )
    server = make_gallery_server(0, site)
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
    )
    thread.start()
    try:
        entry = next(item for item in server.site.assets if item.asset == "clip.bin")
        server.current = (entry, VIEWERS / "generic")
        yield server.server_address[1]
    finally:
        server.shutdown()
        thread.join(timeout=10)
        server.server_close()


@pytest.fixture
def assets(tmp_path: Path) -> Path:
    """A small asset and a 200 KiB one, both with deterministic bytes.

    Kept real (not sparse): every range test asserts exact response bodies
    byte for byte, so zeros would fail them. Both are far below the large-file
    threshold (see tests/test_tmp_hygiene.py) — this is content, not filler.
    """
    (tmp_path / "clip.bin").write_bytes(SMALL)
    (tmp_path / "big.bin").write_bytes(BIG)
    assert len(SMALL) < _CHUNK_BYTES
    assert len(BIG) > _CHUNK_BYTES
    return tmp_path


@pytest.fixture
def gallery_folder(tmp_path: Path) -> Path:
    """One recorded gallery asset with deterministic bytes."""
    folder = tmp_path / "pieces"
    folder.mkdir()
    asset = folder / "clip.bin"
    asset.write_bytes(SMALL)
    record = {
        "record": 1,
        "name": "clip",
        "path": "clip.bin",
        "kind": "audio",
        "mime": "application/octet-stream",
        "bytes": len(SMALL),
        "created": "2026-11-12T10:00:00Z",
        "properties": {},
        "provenance": {
            "capability": "echo.text",
            "package": {"name": "echo", "version": "0.1.0"},
        },
        "verification": {"status": "passed"},
    }
    (folder / "clip.bin.facet.json").write_text(json.dumps(record), encoding="utf-8")
    return folder


def test_full_response_carries_accept_ranges(assets: Path) -> None:
    """A request without ``Range`` is unchanged, plus ``Accept-Ranges``."""
    with _single_server(assets) as port:
        status, headers, body = _request(port, "/asset/clip.bin")
    assert status == HTTP_OK
    assert headers.get("Accept-Ranges") == "bytes"
    assert headers.get("Content-Length") == str(len(SMALL))
    assert body == SMALL


def test_closed_range(assets: Path) -> None:
    """``bytes=0-99`` answers 206 with exactly those bytes."""
    with _single_server(assets) as port:
        status, headers, body = _request(port, "/asset/clip.bin", headers={"Range": "bytes=0-99"})
    assert status == HTTP_PARTIAL
    assert headers.get("Accept-Ranges") == "bytes"
    assert headers.get("Content-Range") == f"bytes 0-99/{len(SMALL)}"
    assert headers.get("Content-Length") == "100"
    assert body == SMALL[0:100]


def test_open_range(assets: Path) -> None:
    """``bytes=1000-`` runs to the end of the file."""
    with _single_server(assets) as port:
        status, headers, body = _request(port, "/asset/clip.bin", headers={"Range": "bytes=1000-"})
    assert status == HTTP_PARTIAL
    assert headers.get("Content-Range") == f"bytes 1000-1023/{len(SMALL)}"
    assert headers.get("Content-Length") == str(len(SMALL) - 1000)
    assert body == SMALL[1000:]


def test_suffix_range(assets: Path) -> None:
    """``bytes=-10`` answers the file's last ten bytes."""
    with _single_server(assets) as port:
        status, headers, body = _request(port, "/asset/clip.bin", headers={"Range": "bytes=-10"})
    assert status == HTTP_PARTIAL
    assert headers.get("Content-Range") == f"bytes 1014-1023/{len(SMALL)}"
    assert headers.get("Content-Length") == "10"
    assert body == SMALL[-10:]


def test_clamped_end(assets: Path) -> None:
    """An end past the file size is clamped instead of rejected."""
    with _single_server(assets) as port:
        status, headers, body = _request(
            port, "/asset/clip.bin", headers={"Range": "bytes=0-99999"}
        )
    assert status == HTTP_PARTIAL
    assert headers.get("Content-Range") == f"bytes 0-1023/{len(SMALL)}"
    assert body == SMALL


def test_head_returns_headers_without_body(assets: Path) -> None:
    """``HEAD`` carries the GET headers and no body, with or without range."""
    with _single_server(assets) as port:
        status, headers, body = _request(port, "/asset/clip.bin", method="HEAD")
        assert status == HTTP_OK
        assert headers.get("Accept-Ranges") == "bytes"
        assert headers.get("Content-Length") == str(len(SMALL))
        assert body == b""
        status, headers, body = _request(
            port, "/asset/clip.bin", method="HEAD", headers={"Range": "bytes=0-99"}
        )
    assert status == HTTP_PARTIAL
    assert headers.get("Content-Range") == f"bytes 0-99/{len(SMALL)}"
    assert headers.get("Content-Length") == "100"
    assert body == b""


def test_range_start_at_or_beyond_size_is_416(assets: Path) -> None:
    """A start at or beyond the file size answers 416 with ``bytes */size``."""
    with _single_server(assets) as port:
        for value in ("bytes=1024-", "bytes=5000-6000"):
            status, headers, body = _request(port, "/asset/clip.bin", headers={"Range": value})
            assert status == HTTP_UNSATISFIABLE, value
            assert headers.get("Content-Range") == f"bytes */{len(SMALL)}", value
            assert headers.get("Content-Length") == "0", value
            assert headers.get("Accept-Ranges") == "bytes", value
            assert body == b"", value


@pytest.mark.parametrize("value", ["bytes=0-1,2-3", "items=0-1", "bytes=abc", "bytes=-0"])
def test_ignored_range_sends_whole_file(assets: Path, value: str) -> None:
    """Several ranges, another unit, or a malformed spec sends 200 + the file."""
    with _single_server(assets) as port:
        status, headers, body = _request(port, "/asset/clip.bin", headers={"Range": value})
    assert status == HTTP_OK, value
    assert headers.get("Accept-Ranges") == "bytes", value
    assert body == SMALL, value


def test_range_past_chunk_boundary(assets: Path) -> None:
    """A range crossing the 64 KiB chunk boundary returns exactly its bytes."""
    with _single_server(assets) as port:
        status, headers, body = _request(
            port, "/asset/big.bin", headers={"Range": "bytes=60000-70000"}
        )
        assert status == HTTP_PARTIAL
        assert headers.get("Content-Range") == f"bytes 60000-70000/{len(BIG)}"
        assert headers.get("Content-Length") == "10001"
        assert body == BIG[60000:70001]
        status, headers, body = _request(port, "/asset/big.bin")
    assert status == HTTP_OK
    assert headers.get("Accept-Ranges") == "bytes"
    assert body == BIG


def test_gallery_asset_range(gallery_folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The gallery's ``/asset/<name>`` answers ranges like the single server."""
    monkeypatch.setenv("FACET_REGISTRY", str(FIXTURES))
    with _gallery_server(gallery_folder) as port:
        status, headers, body = _request(port, "/asset/clip.bin", headers={"Range": "bytes=0-9"})
        assert status == HTTP_PARTIAL
        assert headers.get("Accept-Ranges") == "bytes"
        assert headers.get("Content-Range") == f"bytes 0-9/{len(SMALL)}"
        assert body == SMALL[0:10]
        status, headers, body = _request(port, "/asset/clip.bin")
        assert status == HTTP_OK
        assert headers.get("Accept-Ranges") == "bytes"
        assert body == SMALL
        status, headers, body = _request(
            port, "/asset/clip.bin", method="HEAD", headers={"Range": "bytes=0-9"}
        )
        assert status == HTTP_PARTIAL
        assert headers.get("Content-Range") == f"bytes 0-9/{len(SMALL)}"
        assert headers.get("Content-Length") == "10"
        assert body == b""
        status, headers, body = _request(port, "/asset/clip.bin", headers={"Range": "bytes=1024-"})
        assert status == HTTP_UNSATISFIABLE
        assert headers.get("Content-Range") == f"bytes */{len(SMALL)}"
        assert body == b""


def test_parse_range_very_long_digit_runs() -> None:
    """Long digit runs return the same verdict without regex backtracking."""
    size = 1024
    assert _parse_range("bytes=" + "0" * 4000 + "-9", size) == ("ok", 0, 9)
    assert _parse_range("bytes=" + "9" * 4000 + "-", size) == ("unsat", 0, 0)
    assert _parse_range("bytes=" + "0" * 4000 + "-" + "9" * 4000, size) == ("ok", 0, 1023)
    assert _parse_range("bytes=-" + "9" * 4000, size) == ("ok", 0, 1023)
    assert _parse_range("bytes=" + "9" * 20000, size) == ("ignore", 0, 0)
    assert _parse_range("bytes=" + "9" * 20000 + "-x", size) == ("ignore", 0, 0)
    assert _parse_range("bytes=" + "9" * 20000 + "x-0", size) == ("ignore", 0, 0)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("bytes=0", ("ignore", 0, 0)),
        ("bytes=1-2-3", ("ignore", 0, 0)),
        ("bytes=--1", ("ignore", 0, 0)),
        ("bytes=1--", ("ignore", 0, 0)),
        ("bytes=-", ("ignore", 0, 0)),
        ("bytes=abc-0", ("ignore", 0, 0)),
        ("bytes=0-abc", ("ignore", 0, 0)),
        ("bytes=\u00b2-3", ("ignore", 0, 0)),
        ("bytes=10-5", ("ignore", 0, 0)),
        ("bytes=0 -1", ("ignore", 0, 0)),
        ("bytes=0- 1", ("ignore", 0, 0)),
        ("bytes=+0-1", ("ignore", 0, 0)),
        ("bytes=1_0-2_0", ("ignore", 0, 0)),
        ("bytes=\u0660-\u0661", ("ok", 0, 1)),
    ],
)
def test_parse_range_specifier_edge_cases(value: str, expected: tuple[str, int, int]) -> None:
    """Accepted and rejected specifiers match the former regex semantics."""
    assert _parse_range(value, 1024) == expected
