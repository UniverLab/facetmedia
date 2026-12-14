"""The gallery's package tools: matching, listing, starting and stopping."""

from __future__ import annotations

import http.client
import http.server
import json
import os
import socket
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

import facetmedia.preview_server as server_module
import facetmedia.preview_tool as tool_module
from facetmedia.preview_folder import collect
from facetmedia.preview_server import GalleryServer, GallerySite, make_gallery_server
from facetmedia.preview_tool import (
    RunningTool,
    ToolStartError,
    card_tools,
    launch,
    matches,
    tools_for,
)
from facetmedia.registry import load_registry
from facetmedia.registry_types import Capability

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "registry"
HTTP_OK = 200
HTTP_FORBIDDEN = 403
HTTP_NOT_FOUND = 404
HTTP_SERVER_ERROR = 502


@pytest.fixture
def echo_package() -> Any:
    """The fixture registry's echo package, which declares the Echo tool."""
    package = load_registry(FIXTURES).package("echo")
    assert package is not None
    return package


@pytest.fixture
def tool_packages(monkeypatch: pytest.MonkeyPatch, echo_package: Any) -> dict[str, Any]:
    """The installed tool packages, as the gallery and the listing see them."""
    packages = {"echo": echo_package}
    monkeypatch.setattr(tool_module, "installed_tool_packages", lambda: packages)
    monkeypatch.setattr(server_module, "installed_tool_packages", lambda: packages)
    return packages


def test_matches_kind_suffix_and_miss(echo_package: Any) -> None:
    """The echo tool opens text kinds and .txt names, nothing else."""
    (capability,) = echo_package.capabilities
    assert matches(capability, "text", "notes.txt") is True
    assert matches(capability, "image", "shot.txt") is True
    assert matches(capability, "text", "notes.md") is True
    assert matches(capability, "image", "shot.png") is False
    assert matches(capability, "document", "doc.pdf") is False


def test_matches_without_a_tool_is_false() -> None:
    """A capability that declares no tool matches nothing."""
    capability = Capability(id="pkg.cap", package="pkg", summary="s", kind="text")
    assert capability.preview_tool is None
    assert matches(capability, "text", "notes.txt") is False


def test_tools_for_lists_one_entry_per_package(tool_packages: dict[str, Any]) -> None:
    """One sorted entry per matching package; none when nothing matches."""
    assert tools_for("text", "notes.txt") == [{"label": "Echo", "package": "echo"}]
    assert tools_for("image", "shot.txt") == [{"label": "Echo", "package": "echo"}]
    assert tools_for("image", "shot.png") == []
    assert tools_for("document", "doc.pdf") == []
    assert tool_packages["echo"].name == "echo"


def test_card_tools_key_by_asset(
    tool_packages: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cards key their tools by asset path: a text card matches, an image misses."""
    monkeypatch.setenv("FACET_REGISTRY", str(FIXTURES))
    folder = _recorded_folder(tmp_path)
    entries = collect(folder)
    assert card_tools(entries) == {"a.txt": [{"label": "Echo", "package": "echo"}], "b.png": []}
    assert tool_packages != {}


def _recorded_folder(root: Path) -> Path:
    """Two recorded assets: ``a.txt`` (text) newer than ``b.png`` (image)."""
    folder = root / "pieces"
    folder.mkdir()
    for name, kind, stamp in (("a.txt", "text", 4.0), ("b.png", "image", 3.0)):
        path = folder / name
        path.write_bytes(b"x" * 10)
        record = {
            "record": 1,
            "name": path.stem,
            "path": path.name,
            "kind": kind,
            "mime": "application/octet-stream",
            "bytes": 10,
            "created": "2026-11-12T10:00:00Z",
            "properties": {},
            "provenance": {
                "capability": "echo.text",
                "package": {"name": "echo", "version": "0.1.0"},
            },
            "verification": {"status": "passed"},
        }
        record_path = folder / (name + ".facet.json")
        record_path.write_text(json.dumps(record), encoding="utf-8")
        _stamp(record_path, stamp)
    return folder


def _stamp(path: Path, offset: float) -> None:
    stamp = 1_700_000_000.0 + offset
    os.utime(path, (stamp, stamp))


def _site(folder: Path) -> GallerySite:
    viewers = FIXTURES / "viewers"
    return GallerySite(
        gallery_root=viewers / "gallery",
        kit_root=viewers / "_kit",
        folder_name=folder.name,
        assets=collect(folder),
        folder=folder,
        kinds=None,
    )


@contextmanager
def _running(site: GallerySite) -> Iterator[tuple[GalleryServer, int]]:
    """Serve ``site`` on a free port; the server, not just its port."""
    server = make_gallery_server(0, site)
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
    )
    thread.start()
    try:
        yield server, server.server_address[1]
    finally:
        server.shutdown()
        thread.join(timeout=10)
        server.server_close()


def _get(port: int, path: str, headers: dict[str, str] | None = None) -> tuple[int, bytes]:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    connection.request("GET", path, headers=headers or {})
    response = connection.getresponse()
    return response.status, response.read()


def _post(port: int, path: str, headers: dict[str, str] | None = None) -> tuple[int, bytes]:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    connection.request("POST", path, body=b"", headers=headers or {})
    response = connection.getresponse()
    return response.status, response.read()


def _post_with_host(port: int, path: str, host: str, token: str) -> int:
    """One raw POST carrying a forged ``Host`` header."""
    request = (
        f"POST {path} HTTP/1.1\r\n"
        f"Host: {host}\r\n"
        f"X-Facet-Token: {token}\r\n"
        "Content-Length: 0\r\n"
        "Connection: close\r\n\r\n"
    )
    with socket.create_connection(("127.0.0.1", port), timeout=10) as sock:
        sock.sendall(request.encode("utf-8"))
        raw = b""
        while True:
            chunk = sock.recv(4096)
            if not chunk:
                break
            raw += chunk
    return int(raw.split(b" ", 2)[1])


def test_gallery_json_carries_tools_and_token(
    tool_packages: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``/gallery.json`` names each card's tools and the tool token."""
    assert tool_packages != {}
    monkeypatch.setenv("FACET_REGISTRY", str(FIXTURES))
    folder = _recorded_folder(tmp_path)
    with _running(_site(folder)) as (_server, port):
        status, body = _get(port, "/gallery.json")
    assert status == HTTP_OK
    data = json.loads(body)
    assert isinstance(data["tool_token"], str)
    assert data["tool_token"]
    cards = {card["asset"]: card["tools"] for card in data["assets"]}
    assert cards == {
        "a.txt": [{"label": "Echo", "package": "echo"}],
        "b.png": [],
    }


class _StubProcess:
    """The least a started tool needs: liveness, output and a stop count."""

    def __init__(self) -> None:
        self.stops = 0

    def poll(self) -> int | None:
        return None if self.stops == 0 else 0

    def lines(self) -> str:
        return ""

    def stop(self) -> str:
        self.stops += 1
        return ""


def _tool_url(port: int, token: str) -> str:
    return f"http://127.0.0.1:{port}/?token={token}"


def test_post_starts_the_tool_and_returns_its_url(
    tool_packages: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A valid request starts ``serve`` for the card's asset and answers its URL."""
    assert tool_packages != {}
    monkeypatch.setenv("FACET_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("FACET_REGISTRY", str(FIXTURES))
    calls: list[dict[str, Any]] = []
    started: list[_HealthTool] = []

    def _fake_start(invocation: Any, verb: str, request: Any) -> _HealthTool:
        calls.append({"invocation": invocation, "verb": verb, "request": request})
        port = int(request["inputs"]["port"])
        server = http.server.HTTPServer(("127.0.0.1", port), _HealthHandler)
        thread = threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
        )
        thread.start()
        tool = _HealthTool(server)
        started.append(tool)
        return tool

    monkeypatch.setattr(tool_module, "_start_process", _fake_start)
    folder = _recorded_folder(tmp_path)
    with _running(_site(folder)) as (server, port):
        _status, body = _get(port, "/gallery.json")
        token = str(json.loads(body)["tool_token"])
        origin = f"http://127.0.0.1:{port}"
        status, payload = _post(
            port,
            "/tool/0/echo",
            {"X-Facet-Token": token, "Origin": origin},
        )
        assert status == HTTP_OK
        url = str(json.loads(payload)["url"])
        parts = urlsplit(url)
        assert parts.hostname == "127.0.0.1"
        assert parts.port is not None
        tool_port = int(parts.port)
        assert parse_qs(parts.query).keys() == {"token"}
        health_status, health_body = _get(tool_port, "/health")
        assert health_status == HTTP_OK
        assert health_body == b"ok"
        run_id = server.run_id
    assert len(calls) == 1
    assert calls[0]["verb"] == "serve"
    assert calls[0]["request"]["verb"] == "serve"
    assert calls[0]["request"]["capability"] == "echo.text"
    assert calls[0]["invocation"].run_id == run_id
    assert calls[0]["request"]["inputs"]["asset"] == str(folder / "a.txt")
    assert calls[0]["request"]["inputs"]["port"] == tool_port
    assert parse_qs(urlsplit(url).query) == {"token": [str(calls[0]["request"]["inputs"]["token"])]}
    assert len(started) == 1
    assert started[0].stops == 1


def test_post_without_a_token_is_forbidden(
    tool_packages: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A tool start without the gallery token gets 403 and starts nothing."""
    assert tool_packages != {}
    monkeypatch.setenv("FACET_REGISTRY", str(FIXTURES))
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(server_module, "launch", _recording_launch(calls))
    folder = _recorded_folder(tmp_path)
    with _running(_site(folder)) as (_server, port):
        status, _body = _post(port, "/tool/0/echo")
    assert status == HTTP_FORBIDDEN
    assert calls == []


def test_post_with_a_wrong_token_is_forbidden(
    tool_packages: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A tool start with the wrong token gets 403 and starts nothing."""
    assert tool_packages != {}
    monkeypatch.setenv("FACET_REGISTRY", str(FIXTURES))
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(server_module, "launch", _recording_launch(calls))
    folder = _recorded_folder(tmp_path)
    with _running(_site(folder)) as (_server, port):
        status, _body = _post(port, "/tool/0/echo", {"X-Facet-Token": "wrong"})
    assert status == HTTP_FORBIDDEN
    assert calls == []


def test_post_with_a_foreign_origin_is_forbidden(
    tool_packages: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A tool start from another origin gets 403 and starts nothing."""
    assert tool_packages != {}
    monkeypatch.setenv("FACET_REGISTRY", str(FIXTURES))
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(server_module, "launch", _recording_launch(calls))
    folder = _recorded_folder(tmp_path)
    with _running(_site(folder)) as (_server, port):
        _status, body = _get(port, "/gallery.json")
        token = str(json.loads(body)["tool_token"])
        status, _payload = _post(
            port, "/tool/0/echo", {"X-Facet-Token": token, "Origin": "http://evil.example"}
        )
    assert status == HTTP_FORBIDDEN
    assert calls == []


def test_post_with_a_foreign_host_is_forbidden(
    tool_packages: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A tool start naming another host gets 403 and starts nothing."""
    assert tool_packages != {}
    monkeypatch.setenv("FACET_REGISTRY", str(FIXTURES))
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(server_module, "launch", _recording_launch(calls))
    folder = _recorded_folder(tmp_path)
    with _running(_site(folder)) as (_server, port):
        _status, body = _get(port, "/gallery.json")
        token = str(json.loads(body)["tool_token"])
        status = _post_with_host(port, "/tool/0/echo", "evil.example", token)
    assert status == HTTP_FORBIDDEN
    assert calls == []


def _recording_launch(calls: list[dict[str, Any]]) -> Any:
    """A ``launch`` stub that records and never runs."""

    def _fake(run_id: str, package: Any, capability: Any, asset: Path) -> RunningTool:
        calls.append({"package": package, "asset": asset})
        raise AssertionError("the tool must not start")

    return _fake


def test_post_failure_is_502_with_the_tool_output(
    tool_packages: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A tool that never turns healthy answers 502 with what it printed."""

    def _failing(run_id: str, package: Any, capability: Any, asset: Path) -> RunningTool:
        raise ToolStartError("still starting\nlast line")

    assert tool_packages != {}
    monkeypatch.setenv("FACET_REGISTRY", str(FIXTURES))
    monkeypatch.setattr(server_module, "launch", _failing)
    folder = _recorded_folder(tmp_path)
    with _running(_site(folder)) as (_server, port):
        _status, body = _get(port, "/gallery.json")
        token = str(json.loads(body)["tool_token"])
        status, payload = _post(port, "/tool/0/echo", {"X-Facet-Token": token})
    assert status == HTTP_SERVER_ERROR
    assert payload == b"still starting\nlast line"


def test_post_repeats_the_running_url(
    tool_packages: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A second request for the same card and package reuses the live tool."""
    assert tool_packages != {}
    monkeypatch.setenv("FACET_REGISTRY", str(FIXTURES))
    calls: list[dict[str, Any]] = []
    process = _StubProcess()

    def _fake(run_id: str, package: Any, capability: Any, asset: Path) -> RunningTool:
        calls.append({"asset": asset})
        return RunningTool(_tool_url(9999, "live"), process, tmp_path)

    monkeypatch.setattr(server_module, "launch", _fake)
    folder = _recorded_folder(tmp_path)
    with _running(_site(folder)) as (_server, port):
        _status, body = _get(port, "/gallery.json")
        token = str(json.loads(body)["tool_token"])
        headers = {"X-Facet-Token": token}
        first_status, first = _post(port, "/tool/0/echo", headers)
        second_status, second = _post(port, "/tool/0/echo", headers)
    assert first_status == HTTP_OK
    assert second_status == HTTP_OK
    assert json.loads(first) == {"url": _tool_url(9999, "live")}
    assert json.loads(second) == {"url": _tool_url(9999, "live")}
    assert len(calls) == 1


def test_running_tool_identity_survives_card_reordering(
    tool_packages: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A card's tool remains attached to its asset when route indexes shift."""
    assert tool_packages != {}
    monkeypatch.setenv("FACET_REGISTRY", str(FIXTURES))
    calls: list[dict[str, Any]] = []
    process = _StubProcess()

    def _fake(run_id: str, package: Any, capability: Any, asset: Path) -> RunningTool:
        calls.append({"asset": asset})
        return RunningTool(_tool_url(9999, "stable"), process, tmp_path)

    monkeypatch.setattr(server_module, "launch", _fake)
    folder = _recorded_folder(tmp_path)
    with _running(_site(folder)) as (_server, port):
        _status, body = _get(port, "/gallery.json")
        token = str(json.loads(body)["tool_token"])
        headers = {"X-Facet-Token": token}
        first_status, first = _post(port, "/tool/0/echo", headers)
        _stamp(folder / "a.txt.facet.json", 2.0)
        second_status, second = _post(port, "/tool/1/echo", headers)
    assert first_status == second_status == HTTP_OK
    assert json.loads(first) == json.loads(second) == {"url": _tool_url(9999, "stable")}
    assert calls == [{"asset": folder / "a.txt"}]


def test_unknown_tool_is_not_found(
    tool_packages: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A tool the card does not offer answers 404."""
    assert tool_packages != {}
    monkeypatch.setenv("FACET_REGISTRY", str(FIXTURES))
    folder = _recorded_folder(tmp_path)
    with _running(_site(folder)) as (_server, port):
        _status, body = _get(port, "/gallery.json")
        token = str(json.loads(body)["tool_token"])
        status, _payload = _post(port, "/tool/1/echo", {"X-Facet-Token": token})
    assert status == HTTP_NOT_FOUND


class _HealthHandler(http.server.BaseHTTPRequestHandler):
    """Answers ``/health``; anything else is 404."""

    def do_GET(self) -> None:
        if self.path == "/health":
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")
        else:
            self.send_response(404)
            self.send_header("Content-Length", "9")
            self.end_headers()
            self.wfile.write(b"not found")

    def log_message(self, *args: object) -> None:
        pass


class _HealthTool:
    """A started stand-in whose ``stop`` shuts its fake health server down."""

    def __init__(self, server: http.server.HTTPServer) -> None:
        self.server = server
        self.stops = 0

    def poll(self) -> int | None:
        return None if self.stops == 0 else 0

    def lines(self) -> str:
        return "starting…"

    def stop(self) -> str:
        self.stops += 1
        self.server.shutdown()
        self.server.server_close()
        return self.lines()


def test_launch_starts_serve_and_waits_for_health(
    echo_package: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``launch`` passes asset, port and token, polls ``/health`` and answers the URL."""
    monkeypatch.setenv("FACET_HOME", str(tmp_path / "home"))
    calls: list[dict[str, Any]] = []

    def _fake_start(invocation: Any, verb: str, request: Any) -> _HealthTool:
        calls.append({"invocation": invocation, "verb": verb, "request": request})
        port = int(request["inputs"]["port"])
        server = http.server.HTTPServer(("127.0.0.1", port), _HealthHandler)
        thread = threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
        )
        thread.start()
        return _HealthTool(server)

    monkeypatch.setattr(tool_module, "_start_process", _fake_start)
    (capability,) = echo_package.capabilities
    asset = tmp_path / "notes.txt"
    asset.write_text("hello", encoding="utf-8")
    tool = launch("run-1", echo_package, capability, asset)
    try:
        assert len(calls) == 1
        assert calls[0]["verb"] == "serve"
        assert calls[0]["request"]["verb"] == "serve"
        assert calls[0]["request"]["capability"] == "echo.text"
        invocation = calls[0]["invocation"]
        assert invocation.start_server is False
        assert invocation.allow_open is False
        inputs = calls[0]["request"]["inputs"]
        assert inputs["asset"] == str(asset)
        assert isinstance(inputs["port"], int)
        assert isinstance(inputs["token"], str)
        assert inputs["token"]
        parts = urlsplit(tool.url)
        assert parts.hostname == "127.0.0.1"
        assert int(parts.port or 0) == inputs["port"]
        assert parse_qs(parts.query) == {"token": [inputs["token"]]}
    finally:
        tool.stop()


def test_launch_failure_reports_the_tool_output(
    echo_package: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A tool whose ``/health`` never answers raises with its last lines."""
    monkeypatch.setenv("FACET_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(tool_module, "TIMEOUT", 0.3)
    monkeypatch.setattr(tool_module, "_POLL_S", 0.05)
    tool = _StubProcess()
    monkeypatch.setattr(tool_module, "_start_process", lambda *args: tool)
    (capability,) = echo_package.capabilities
    asset = tmp_path / "notes.txt"
    asset.write_text("hello", encoding="utf-8")
    with pytest.raises(ToolStartError, match="did not become healthy"):
        launch("run-1", echo_package, capability, asset)


def test_launch_uses_a_unique_temp_dir_per_tool(
    echo_package: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two tools from one gallery/package cannot share runner request files."""
    monkeypatch.setenv("FACET_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(tool_module, "_await_healthy", lambda _port: True)
    invocations: list[Any] = []
    monkeypatch.setattr(
        tool_module,
        "_start_process",
        lambda invocation, _verb, _request: invocations.append(invocation) or _StubProcess(),
    )
    (capability,) = echo_package.capabilities
    asset = tmp_path / "notes.txt"
    asset.write_text("hello", encoding="utf-8")
    first = launch("gallery-1", echo_package, capability, asset)
    second = launch("gallery-1", echo_package, capability, asset)
    try:
        assert invocations[0].temp_dir != invocations[1].temp_dir
        assert invocations[0].temp_dir.parent == invocations[1].temp_dir.parent
    finally:
        first.stop()
        second.stop()


def test_tool_url_carries_no_path() -> None:
    """The tool URL helper used through these tests keeps the token in the query."""
    parts = urlsplit(_tool_url(9999, "fake"))
    assert parts.hostname == "127.0.0.1"
    assert parse_qs(parts.query) == {"token": ["fake"]}
