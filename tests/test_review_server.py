"""The review marks over HTTP: ``GET /review.json`` and ``POST /review/add``.

The single-asset server and the gallery server both serve a token that the
viewer already holds, and both refuse any other write.
"""

from __future__ import annotations

import http.client
import json
import socket
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import quote

import pytest

from facetmedia import record as record_module
from facetmedia import review as review_module
from facetmedia.preview_folder import collect
from facetmedia.preview_server import (
    GalleryServer,
    GallerySite,
    PreviewServer,
    Site,
    make_gallery_server,
    make_server,
)
from facetmedia.record import RecordSpec

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "registry"
HTTP_OK = 200
HTTP_BAD_REQUEST = 400
HTTP_FORBIDDEN = 403
HTTP_NOT_FOUND = 404
HTTP_TOO_LARGE = 413


def _spec(properties: dict[str, object]) -> RecordSpec:
    return RecordSpec(
        name="asset",
        kind="audio",
        mime="audio/wav",
        facet="0.1.0b1",
        capability="echo.text",
        package={"name": "echo", "version": "0.1.0", "lock_sha256": "abc"},
        tool={"name": "echo", "version": "0.1.0"},
        params={},
        properties=properties,
    )


def _recorded(directory: Path, name: str = "voice.wav") -> Path:
    """An audio asset with a record carrying a 30-second duration."""
    directory.mkdir(parents=True, exist_ok=True)
    asset = directory / name
    asset.write_bytes(b"voice-bytes")
    record_module.write_record(
        asset, record_module.build_record(asset, _spec({"duration_s": 30.0}))
    )
    return asset


def _single_site(directory: Path) -> Site:
    directory.mkdir(parents=True, exist_ok=True)
    viewers = FIXTURES / "viewers"
    asset = _recorded(directory)
    (directory / "plain.txt").write_text("unrecorded", encoding="utf-8")
    preview = {"kind": "audio", "preview": 1, "summary": "a voice"}
    (directory / (asset.name + ".preview.json")).write_text(json.dumps(preview), encoding="utf-8")
    return Site(
        viewer_root=viewers / "generic",
        kit_root=viewers / "_kit",
        asset_dir=directory,
        asset_names=frozenset(
            {asset.name, asset.name + ".facet.json", asset.name + ".preview.json"}
        ),
    )


def _gallery_site(folder: Path) -> GallerySite:
    viewers = FIXTURES / "viewers"
    _recorded(folder, "one.wav")
    _recorded(folder, "two.wav")
    return GallerySite(
        gallery_root=viewers / "gallery",
        kit_root=viewers / "_kit",
        folder_name=folder.name,
        assets=collect(folder),
        folder=folder,
        kinds=None,
    )


@contextmanager
def _running(server: PreviewServer | GalleryServer) -> Iterator[int]:
    """Serve on a free port; yields the port. The server object stays usable."""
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


def _get(port: int, path: str) -> tuple[int, bytes]:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    connection.request("GET", path)
    response = connection.getresponse()
    return response.status, response.read()


def _post(
    port: int, path: str, body: bytes, headers: dict[str, str] | None = None
) -> tuple[int, bytes]:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    connection.request("POST", path, body=body, headers=headers or {})
    response = connection.getresponse()
    return response.status, response.read()


def _post_raw(port: int, path: str, host: str, body: bytes, token: str) -> int:
    """One raw POST carrying a forged ``Host`` header."""
    head = (
        f"POST {path} HTTP/1.1\r\n"
        f"Host: {host}\r\n"
        f"X-Facet-Token: {token}\r\n"
        "Content-Type: application/json\r\n"
        f"Content-Length: {len(body)}\r\n"
        "Connection: close\r\n\r\n"
    )
    with socket.create_connection(("127.0.0.1", port), timeout=10) as sock:
        sock.sendall(head.encode("utf-8") + body)
        raw = b""
        while True:
            chunk = sock.recv(4096)
            if not chunk:
                break
            raw += chunk
    return int(raw.split(b" ", 2)[1])


def _review_path(asset: Path) -> Path:
    return asset.parent / (asset.name + ".review.json")


def _mark_body(asset: str, text: str = "too fast", at: dict[str, Any] | None = None) -> bytes:
    return json.dumps({"asset": asset, "text": text, "at": at or {"t_s": 12.5}}).encode("utf-8")


# --- The single-asset server: reading marks.


def test_get_returns_the_same_marks_as_the_cli(tmp_path: Path) -> None:
    """``GET /review.json`` answers what ``facet review <asset> --json`` holds."""
    asset = _recorded(tmp_path / "one")
    review_module.add_mark(asset, "too fast", {"t_s": 12.5})
    server = make_server(0, _single_site(tmp_path / "one"))
    with _running(server) as port:
        status, body = _get(port, "/review.json?asset=voice.wav")
    assert status == HTTP_OK
    assert json.loads(body) == review_module.list_marks(asset)


def test_get_without_a_record_is_404(tmp_path: Path) -> None:
    """An asset the server serves but with no record has no marks to read."""
    server = make_server(0, _single_site(tmp_path))
    with _running(server) as port:
        status, _body = _get(port, "/review.json?asset=plain.txt")
        assert status == HTTP_NOT_FOUND
        assert _get(port, "/review.json?asset=nothing.wav")[0] == HTTP_NOT_FOUND
        assert _get(port, "/review.json")[0] == HTTP_NOT_FOUND


def test_get_outside_the_roots_is_404(tmp_path: Path) -> None:
    """A file beside the served directory is not readable through the endpoint."""
    site_dir = tmp_path / "site"
    (tmp_path / "evil.wav").write_bytes(b"evil")
    server = make_server(0, _single_site(site_dir))
    with _running(server) as port:
        status, _body = _get(port, "/review.json?asset=" + quote("../evil.wav"))
    assert status == HTTP_NOT_FOUND


def test_preview_document_carries_the_review_token(tmp_path: Path) -> None:
    """The viewer learns its token from the preview bytes, never from disk."""
    server = make_server(0, _single_site(tmp_path))
    preview_file = tmp_path / "voice.wav.preview.json"
    with _running(server) as port:
        status, body = _get(port, "/asset/voice.wav.preview.json")
    assert status == HTTP_OK
    assert json.loads(body)["review_token"] == server.review_token
    assert "review_token" not in json.loads(preview_file.read_text(encoding="utf-8"))


# --- The single-asset server: adding marks.


def test_post_stores_a_mark_with_author_person(tmp_path: Path) -> None:
    """A stored mark says ``person`` even when the body claims ``agent``."""
    asset = tmp_path / "one" / "voice.wav"
    server = make_server(0, _single_site(tmp_path / "one"))
    body = json.dumps(
        {"asset": "voice.wav", "text": "too fast", "at": {"t_s": 12.5}, "author": "agent"}
    ).encode("utf-8")
    with _running(server) as port:
        status, payload = _post(port, "/review/add", body, {"X-Facet-Token": server.review_token})
    assert status == HTTP_OK
    assert json.loads(payload)["author"] == "person"
    assert json.loads(payload)["id"] == "m1"
    stored = json.loads(_review_path(asset).read_text(encoding="utf-8"))
    assert [mark["author"] for mark in stored["marks"]] == ["person"]


def test_add_mark_always_writes_author_person(tmp_path: Path) -> None:
    """The shared writer names the person, for the CLI and the endpoint alike."""
    asset = _recorded(tmp_path)
    assert review_module.add_mark(asset, "too fast", {"t_s": 1.0})["author"] == "person"


def test_post_without_or_with_a_wrong_token_is_403(tmp_path: Path) -> None:
    """No token, or the wrong one, writes nothing."""
    asset = tmp_path / "one" / "voice.wav"
    server = make_server(0, _single_site(tmp_path / "one"))
    with _running(server) as port:
        assert _post(port, "/review/add", _mark_body("voice.wav"))[0] == HTTP_FORBIDDEN
        status, _body = _post(
            port, "/review/add", _mark_body("voice.wav"), {"X-Facet-Token": "wrong"}
        )
        assert status == HTTP_FORBIDDEN
    assert not _review_path(asset).exists()


def test_post_with_a_foreign_origin_is_403(tmp_path: Path) -> None:
    """A mark posted from another origin is refused and writes nothing."""
    asset = tmp_path / "one" / "voice.wav"
    server = make_server(0, _single_site(tmp_path / "one"))
    with _running(server) as port:
        status, _body = _post(
            port,
            "/review/add",
            _mark_body("voice.wav"),
            {"X-Facet-Token": server.review_token, "Origin": "http://evil.example"},
        )
        assert status == HTTP_FORBIDDEN
    assert not _review_path(asset).exists()


def test_post_with_a_foreign_host_is_403(tmp_path: Path) -> None:
    """A mark posted naming another host is refused and writes nothing."""
    asset = tmp_path / "one" / "voice.wav"
    server = make_server(0, _single_site(tmp_path / "one"))
    with _running(server) as port:
        status = _post_raw(
            port,
            "/review/add",
            "evil.example",
            _mark_body("voice.wav"),
            server.review_token,
        )
        assert status == HTTP_FORBIDDEN
    assert not _review_path(asset).exists()


def test_post_past_the_size_cap_is_413(tmp_path: Path) -> None:
    """A body past 8 KiB is refused before the review module ever sees it."""
    asset = tmp_path / "one" / "voice.wav"
    server = make_server(0, _single_site(tmp_path / "one"))
    with _running(server) as port:
        status, _body = _post(
            port,
            "/review/add",
            _mark_body("voice.wav", text="x" * 9000),
            {"X-Facet-Token": server.review_token},
        )
        assert status == HTTP_TOO_LARGE
    assert not _review_path(asset).exists()


def test_post_with_a_bad_locator_is_400_with_the_review_message(
    tmp_path: Path,
) -> None:
    """A locator the review module refuses comes back with its message."""
    asset = tmp_path / "one" / "voice.wav"
    server = make_server(0, _single_site(tmp_path / "one"))
    with _running(server) as port:
        status, body = _post(
            port,
            "/review/add",
            _mark_body("voice.wav", at={"t_s": 999.0}),
            {"X-Facet-Token": server.review_token},
        )
        assert status == HTTP_BAD_REQUEST
        assert b"outside the recorded" in body
    assert not _review_path(asset).exists()


def test_post_outside_the_roots_or_without_a_record_is_404(
    tmp_path: Path,
) -> None:
    """Nothing outside the served directory, and no unrecorded file, is marked."""
    site_dir = tmp_path / "site"
    (tmp_path / "evil.wav").write_bytes(b"evil")
    server = make_server(0, _single_site(site_dir))
    headers = {"X-Facet-Token": server.review_token}
    with _running(server) as port:
        assert _post(port, "/review/add", _mark_body("../evil.wav"), headers)[0] == HTTP_NOT_FOUND
        assert _post(port, "/review/add", _mark_body("plain.txt"), headers)[0] == HTTP_NOT_FOUND
        assert _post(port, "/review/add", _mark_body("nothing.wav"), headers)[0] == HTTP_NOT_FOUND


def test_other_posts_and_review_gets_stay_refused(tmp_path: Path) -> None:
    """Only ``POST /review/add`` writes; every other write-shaped route is 404."""
    server = make_server(0, _single_site(tmp_path))
    headers = {"X-Facet-Token": server.review_token}
    with _running(server) as port:
        assert _post(port, "/review/delete", b"{}", headers)[0] == HTTP_NOT_FOUND
        assert _post(port, "/tool/0/echo", b"", headers)[0] == HTTP_NOT_FOUND
        assert _post(port, "/nope", b"", headers)[0] == HTTP_NOT_FOUND
        assert _get(port, "/review/add")[0] == HTTP_NOT_FOUND


# --- The gallery server: the same two routes over the folder.


def _gallery_token(port: int) -> str:
    """The token ``/gallery.json`` hands the gallery's own viewer."""
    status, body = _get(port, "/gallery.json")
    assert status == HTTP_OK
    token = json.loads(body)["tool_token"]
    assert isinstance(token, str)
    assert token
    return token


def test_gallery_get_returns_the_same_marks_as_the_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The gallery reads a card's marks exactly as the CLI lists them."""
    monkeypatch.setenv("FACET_REGISTRY", str(FIXTURES))
    folder = tmp_path / "pieces"
    folder.mkdir()
    asset = _recorded(folder, "one.wav")
    _recorded(folder, "two.wav")
    review_module.add_mark(asset, "too fast", {"t_s": 3.0})
    server = make_gallery_server(0, _gallery_site(folder))
    with _running(server) as port:
        status, body = _get(port, "/review.json?asset=one.wav")
    assert status == HTTP_OK
    assert json.loads(body) == review_module.list_marks(asset)


def test_gallery_post_uses_the_gallery_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A gallery mark is stored with ``author`` ``person``, never the body author."""
    monkeypatch.setenv("FACET_REGISTRY", str(FIXTURES))
    folder = tmp_path / "pieces"
    folder.mkdir()
    _recorded(folder, "one.wav")
    server = make_gallery_server(0, _gallery_site(folder))
    body = json.dumps(
        {"asset": "one.wav", "text": "too fast", "at": {"t_s": 3.0}, "author": "agent"}
    ).encode("utf-8")
    with _running(server) as port:
        status, payload = _post(port, "/review/add", body, {"X-Facet-Token": _gallery_token(port)})
    assert status == HTTP_OK
    assert json.loads(payload)["author"] == "person"


def test_gallery_post_without_the_token_is_403(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The gallery refuses a tokenless mark and writes nothing."""
    monkeypatch.setenv("FACET_REGISTRY", str(FIXTURES))
    folder = tmp_path / "pieces"
    folder.mkdir()
    _recorded(folder, "one.wav")
    server = make_gallery_server(0, _gallery_site(folder))
    with _running(server) as port:
        assert (
            _post(port, "/review/add", _mark_body("one.wav"), {"X-Facet-Token": "x"})[0]
            == HTTP_FORBIDDEN
        )
        assert _post(port, "/review/add", _mark_body("one.wav"))[0] == HTTP_FORBIDDEN
    assert not _review_path(folder / "one.wav").exists()


def test_gallery_post_with_a_foreign_origin_is_403(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The gallery refuses a mark posted from another origin."""
    monkeypatch.setenv("FACET_REGISTRY", str(FIXTURES))
    folder = tmp_path / "pieces"
    folder.mkdir()
    _recorded(folder, "one.wav")
    server = make_gallery_server(0, _gallery_site(folder))
    with _running(server) as port:
        status, _body = _post(
            port,
            "/review/add",
            _mark_body("one.wav"),
            {"X-Facet-Token": _gallery_token(port), "Origin": "http://evil.example"},
        )
        assert status == HTTP_FORBIDDEN
    assert not _review_path(folder / "one.wav").exists()


def test_gallery_marks_outside_the_folder_are_404(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The gallery never marks a file outside the folder it serves."""
    monkeypatch.setenv("FACET_REGISTRY", str(FIXTURES))
    folder = tmp_path / "pieces"
    folder.mkdir()
    _recorded(folder, "one.wav")
    (tmp_path / "evil.wav").write_bytes(b"evil")
    server = make_gallery_server(0, _gallery_site(folder))
    with _running(server) as port:
        headers = {"X-Facet-Token": _gallery_token(port)}
        status, _body = _post(port, "/review/add", _mark_body("../evil.wav"), headers)
        assert status == HTTP_NOT_FOUND


def test_gallery_other_posts_stay_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The gallery still answers 404 to any POST that is not a known route."""
    monkeypatch.setenv("FACET_REGISTRY", str(FIXTURES))
    folder = tmp_path / "pieces"
    folder.mkdir()
    _recorded(folder, "one.wav")
    server = make_gallery_server(0, _gallery_site(folder))
    with _running(server) as port:
        headers = {"X-Facet-Token": _gallery_token(port)}
        assert _post(port, "/review/delete", b"{}", headers)[0] == HTTP_NOT_FOUND
        assert _post(port, "/nope", b"", headers)[0] == HTTP_NOT_FOUND
