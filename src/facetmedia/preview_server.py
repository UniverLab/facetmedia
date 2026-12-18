"""Serve one asset's preview, or a whole folder's gallery, to a person.

Stdlib only. Every server binds 127.0.0.1 and serves read-only from exactly
three roots: the viewer's directory, the shared kit directory, and the
handful of allowed files beside the asset. Every other path is 404: there
is no directory listing, and a path that escapes its root (``..``, quoted
or not) is refused before the filesystem is touched.

The gallery server adds three routes over a folder's cards: the page under
``/gallery/``, the card document at ``/gallery.json``, and ``/thumb/<n>``.
``/open/<n>`` makes one card the server's current asset; ``/viewer/…`` and
``/asset/<name>`` then serve that asset exactly as the one-asset server
does. Opening another card replaces it, which is enough for one person on
one machine.
"""

from __future__ import annotations

import contextlib
import hmac
import json
import logging
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Final, TypeAlias, cast
from urllib.parse import parse_qs, quote, unquote, urlsplit

from facetmedia import env, record, registry, review
from facetmedia.contract import FacetError
from facetmedia.home import Home
from facetmedia.preview_build import installed_packages, rebuild
from facetmedia.preview_folder import (
    FRESH,
    FolderAsset,
    collect,
    gallery_data,
    gallery_order,
    gallery_signature,
    refreshed,
)
from facetmedia.preview_range import _CHUNK_BYTES, _parse_range, _range_headers
from facetmedia.preview_tool import (
    RunningTool,
    ToolStartError,
    card_tools,
    installed_tool_packages,
    launch,
    matches,
)
from facetmedia.registry import Package
from facetmedia.registry_types import Capability

__all__ = [
    "POLL_S",
    "GalleryServer",
    "GallerySite",
    "PreviewServer",
    "Site",
    "make_gallery_server",
    "make_server",
    "serve",
]

logger = logging.getLogger("facetmedia")

#: Seconds a serving loop waits for a request before re-checking idleness.
POLL_S: Final[float] = 0.1

_CONTENT_TYPES: Final[dict[str, str]] = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".json": "application/json",
    ".png": "image/png",
    ".svg": "image/svg+xml",
    ".pdf": "application/pdf",
    ".wav": "audio/wav",
    ".txt": "text/plain; charset=utf-8",
}
_DEFAULT_CONTENT_TYPE: Final[str] = "application/octet-stream"

_JSON_TYPE: Final[str] = "application/json"

#: The largest review-add body the server reads: anything bigger is 413.
MAX_REVIEW_BODY: Final[int] = 8 * 1024


@dataclass(frozen=True)
class Site:
    """The three roots one preview server may read.

    ``asset_names`` are the only paths served from ``asset_dir``, relative to
    it: the asset, its record, its preview file and the preview's images,
    which may sit one directory down (``preview/page-01.png``).
    """

    viewer_root: Path
    kit_root: Path
    asset_dir: Path
    asset_names: frozenset[str]


@dataclass(frozen=True)
class GallerySite:
    """The roots and the cards one gallery server may read.

    ``folder`` is the folder the cards were collected from, with the
    ``--kind`` filter in ``kinds``: ``/gallery.json`` and ``/gallery.sig``
    recollect from it on every request, so a poll sees new, changed and
    removed cards without rebuilding any viewer, thumbnail or preview.
    """

    gallery_root: Path
    kit_root: Path
    folder_name: str
    assets: tuple[FolderAsset, ...]
    folder: Path
    kinds: frozenset[str] | None = None


class PreviewServer(ThreadingHTTPServer):
    """One preview's HTTP server, bound to 127.0.0.1, read-only."""

    daemon_threads = True

    def __init__(self, address: tuple[str, int], site: Site) -> None:
        self.site = site
        self.last_activity = time.monotonic()
        self.review_token = secrets.token_hex(16)
        super().__init__(address, _PreviewHandler)

    def handle_error(self, request: object, client_address: object) -> None:
        """Log a request failure to the run log; never print to stderr."""
        logger.exception("serving %s for %s failed", request, client_address)


class GalleryServer(ThreadingHTTPServer):
    """One folder's gallery server, bound to 127.0.0.1, read-only.

    ``current`` is the asset the last ``/open/<n>`` selected, with the
    viewer directory resolved when it was opened; ``None`` until then.
    """

    daemon_threads = True

    def __init__(self, address: tuple[str, int], site: GallerySite) -> None:
        self.site = site
        self.current: tuple[FolderAsset, Path] | None = None
        self.last_activity = time.monotonic()
        self.build_lock = threading.Lock()
        self.run_id = f"gallery-{time.monotonic_ns()}"
        self.tool_token = secrets.token_hex(16)
        self.tools: dict[tuple[str, str], RunningTool] = {}
        self.tools_lock = threading.Lock()
        super().__init__(address, _GalleryHandler)

    def handle_error(self, request: object, client_address: object) -> None:
        """Log a request failure to the run log; never print to stderr."""
        logger.exception("serving %s for %s failed", request, client_address)

    def server_close(self) -> None:
        """Close the socket and stop every tool this gallery started."""
        with self.tools_lock:
            started = list(self.tools.values())
            self.tools.clear()
        for tool in started:
            with contextlib.suppress(Exception):
                tool.stop()
        super().server_close()


def make_server(port: int | None, site: Site) -> PreviewServer:
    """Bind 127.0.0.1 on ``port``, or on a free port when ``None`` or 0."""
    return PreviewServer(("127.0.0.1", port or 0), site)


def make_gallery_server(port: int | None, site: GallerySite) -> GalleryServer:
    """Bind 127.0.0.1 on ``port``, or on a free port when ``None`` or 0."""
    return GalleryServer(("127.0.0.1", port or 0), site)


def serve(server: PreviewServer | GalleryServer, idle_timeout: float) -> None:
    """Serve until no request arrives for ``idle_timeout`` seconds.

    Polls every :data:`POLL_S` seconds so idleness is noticed promptly;
    always closes the server, so a finished loop holds no socket.
    """
    server.socket.settimeout(POLL_S)
    try:
        while time.monotonic() - server.last_activity < idle_timeout:
            server.handle_request()
    finally:
        server.server_close()


class _FileHandler(BaseHTTPRequestHandler):
    """The GET plumbing both servers share: read-only, no directory listing."""

    _responded: bool

    def _guard(self, route: str, serve: Callable[[], None]) -> None:
        """Run ``serve``; an escape answers 500 and is logged, never printed."""
        self._responded = False
        try:
            serve()
        except Exception:
            logger.exception("GET %s failed", route)
        if not self._responded:
            self._server_error(f"internal error: {route}")

    def _send(self, payload: bytes, content_type: str, head_only: bool = False) -> None:
        self._responded = True
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        if not head_only:
            self.wfile.write(payload)

    def _send_file(self, target: Path, head_only: bool = False) -> bool:
        """Send one file's bytes, answering one ``Range`` request when asked.

        Every response carries ``Accept-Ranges: bytes``: a satisfiable
        range answers ``206`` with exactly those bytes, a start at or
        beyond the file size answers ``416``, and a missing or
        unanswerable range sends the whole file with ``200``.
        """
        try:
            size = target.stat().st_size
        except OSError:
            return False
        kind, first, last = _parse_range(self.headers.get("Range"), size)
        self._responded = True
        self._send_headers(target, kind, size, first, last)
        self.end_headers()
        if head_only:
            return True
        if kind == "ok":
            self._stream(target, first, last - first + 1)
        elif kind == "ignore":
            self._stream(target, 0, size)
        return True

    def _send_headers(self, target: Path, kind: str, size: int, first: int, last: int) -> None:
        """Send the status line and headers for one file response."""
        status, content_range, length = _range_headers(kind, size, first, last)
        self.send_response(status)
        self.send_header("Content-Type", _content_type(target))
        self.send_header("Accept-Ranges", "bytes")
        if content_range is not None:
            self.send_header("Content-Range", content_range)
        self.send_header("Content-Length", length)

    def _stream(self, target: Path, offset: int, length: int) -> None:
        """Write ``length`` bytes from ``offset`` in chunks, then stop.

        A client that closes the connection mid-stream ends the write
        here: ``BrokenPipeError`` and ``ConnectionResetError`` return
        silently instead of raising, so no traceback is logged.
        """
        try:
            handle = target.open("rb")
        except OSError:
            return
        with handle:
            handle.seek(offset)
            remaining = length
            while remaining > 0:
                chunk = handle.read(min(_CHUNK_BYTES, remaining))
                if not chunk:
                    return
                try:
                    self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    return
                remaining -= len(chunk)

    def _not_found(self, head_only: bool = False) -> None:
        self._responded = True
        self.send_response(404)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", "9")
        self.end_headers()
        if not head_only:
            self.wfile.write(b"not found")

    def _server_error(self, message: str, head_only: bool = False) -> None:
        """Answer 500 with a plain-text message: a preview build failed."""
        self._responded = True
        payload = message.encode("utf-8")
        self.send_response(500)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        if not head_only:
            self.wfile.write(payload)

    def _reply(self, code: int, payload: bytes, content_type: str) -> bool:
        """Answer with any status: the review route's 403s, 400s and 413s."""
        self._responded = True
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)
        return True

    def log_message(self, format: str, *args: object) -> None:
        logger.debug("%s - %s", self.address_string(), format % args)


class _PreviewHandler(_FileHandler):
    """One read-only GET route per root, plus the review marks; nothing else."""

    def do_GET(self) -> None:
        self._guard("GET " + self.path, self._serve)

    def do_HEAD(self) -> None:
        """Answer ``HEAD`` exactly like ``GET`` but write no body bytes."""
        self._guard("HEAD " + self.path, lambda: self._serve(head_only=True))

    def do_POST(self) -> None:
        self._guard("POST " + self.path, self._serve_post)

    def _serve(self, head_only: bool = False) -> None:
        server = cast("PreviewServer", self.server)
        server.last_activity = time.monotonic()
        split = urlsplit(self.path)
        if split.path == "/review.json":
            if _serve_review_get(self, _review_roots(server), head_only):
                return
            self._not_found(head_only)
            return
        target = _resolve(server.site, split.path)
        if target is None or not self._send_preview_file(server, target, head_only):
            self._not_found(head_only)

    def _serve_post(self) -> None:
        server = cast("PreviewServer", self.server)
        server.last_activity = time.monotonic()
        if unquote(urlsplit(self.path).path) != "/review/add":
            self._not_found()
            return
        if _serve_review_add(self, server, server.review_token, _review_roots(server)):
            return
        self._not_found()

    def _send_preview_file(
        self, server: PreviewServer, target: Path, head_only: bool = False
    ) -> bool:
        """Send one served file, carrying the review token inside the preview.

        The viewer already loads the preview document, so the token rides in
        its bytes at request time: never on disk, never in a URL. A preview
        that is not a JSON object is served untouched.

        The token-injected document is generated JSON, not the file on
        disk, so a ``Range`` header is deliberately ignored here: the
        whole document is always answered with ``200``.
        """
        if target.name.endswith(".preview.json"):
            try:
                payload = json.loads(target.read_bytes().decode("utf-8"))
            except (OSError, ValueError, UnicodeDecodeError):
                return self._send_file(target, head_only)
            if isinstance(payload, dict):
                body = {**payload, "review_token": server.review_token}
                raw = json.dumps(body, ensure_ascii=False, sort_keys=True).encode("utf-8")
                self._responded = True
                self.send_response(200)
                self.send_header("Content-Type", _JSON_TYPE)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                if not head_only:
                    self.wfile.write(raw)
                return True
        return self._send_file(target, head_only)


class _GalleryHandler(_FileHandler):
    """The gallery's routes, then the current asset's three roots."""

    def do_GET(self) -> None:
        self._guard("GET " + self.path, self._serve_route)

    def do_HEAD(self) -> None:
        """Answer ``HEAD`` exactly like ``GET`` but write no body bytes."""
        self._guard("HEAD " + self.path, lambda: self._serve_route(head_only=True))

    def do_POST(self) -> None:
        self._guard("POST " + self.path, self._serve_tool_route)

    def _serve_route(self, head_only: bool = False) -> None:
        server = cast("GalleryServer", self.server)
        server.last_activity = time.monotonic()
        decoded = unquote(urlsplit(self.path).path)
        if decoded == "/review.json":
            if _serve_review_get(self, _review_roots(server), head_only):
                return
            self._not_found(head_only)
            return
        if ".." in decoded.split("/") or not self._route(server, decoded, head_only):
            self._not_found(head_only)

    def _route(self, server: GalleryServer, decoded: str, head_only: bool = False) -> bool:
        """Answer one path, or ``False`` so the caller sends 404."""
        if decoded == "/gallery.json":
            return self._json(self._cards(server), head_only)
        if decoded == "/gallery.sig":
            return self._sig(server, head_only)
        head, rest = _split_route(decoded)
        route = _ROUTES.get(head)
        return route is not None and route(self, server, rest, head_only)

    def _json(self, payload: dict[str, object], head_only: bool = False) -> bool:
        body = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
        self._send(body, _JSON_TYPE, head_only)
        return True

    def _file(self, root: Path, relative: str, head_only: bool = False) -> bool:
        target = _under(root, relative)
        return target is not None and self._send_file(target, head_only)

    def _gallery(self, server: GalleryServer, relative: str, head_only: bool = False) -> bool:
        return self._file(server.site.gallery_root, relative, head_only)

    def _kit(self, server: GalleryServer, relative: str, head_only: bool = False) -> bool:
        return self._file(server.site.kit_root, relative, head_only)

    def _thumb(self, server: GalleryServer, raw: str, head_only: bool = False) -> bool:
        entry = _entry_at(server.site.assets, raw)
        if entry is None or entry.thumb is None:
            return False
        return self._send_file(entry.thumb, head_only)

    def _open(self, server: GalleryServer, raw: str, head_only: bool = False) -> bool:
        """Make one card current, building its preview first when stale.

        Every kind, a ``document`` included, redirects to its viewer; the
        asset's own bytes stay on ``/asset/<name>``. A failed build answers
        500 and leaves the card as it was; an uninstallable card is 404.
        """
        entry = _entry_at(server.site.assets, raw)
        if entry is None:
            return False
        if entry.state != FRESH:
            built, failed = self._build(server, raw, head_only)
            if failed:
                return True
            if built is None:
                return False
            entry = built
        viewer_root = _viewer_root(entry.capability)
        if viewer_root is None:
            return False
        server.current = (entry, viewer_root)
        self._redirect(f"/viewer/index.html?asset={quote(entry.path.name)}")
        return True

    def _cards(self, server: GalleryServer) -> dict[str, object]:
        """The ``/gallery.json`` document, with open routes for installed cards.

        Recollected from the folder on every request, so new, changed and
        removed cards show up without reopening the gallery. Every card
        carries its installed tools, and the document carries the token a
        tool start must present back.
        """
        entries = self._refresh(server)
        openable = installed_packages(entry.package for entry in entries)
        data = gallery_data(
            entries,
            server.site.folder_name,
            openable=openable,
            tools=card_tools(entries),
        )
        data["tool_token"] = server.tool_token
        return data

    def _sig(self, server: GalleryServer, head_only: bool = False) -> bool:
        """The ``/gallery.sig`` signature as plain text.

        Recollected from the folder on every request, without touching any
        viewer, thumbnail or preview build, so a two-second poll stays cheap.
        """
        entries = self._refresh(server)
        signature = gallery_signature([entry.fingerprint for entry in entries])
        self._send(signature.encode("utf-8"), "text/plain; charset=utf-8", head_only)
        return True

    def _refresh(self, server: GalleryServer) -> tuple[FolderAsset, ...]:
        """Recollect the folder's cards, store them newest-first, return them."""
        entries = gallery_order(collect(server.site.folder, server.site.kinds))
        server.site = replace(server.site, assets=entries)
        return entries

    def _serve_tool_route(self) -> None:
        """Answer one ``POST``: a review mark, or the card tool's start."""
        server = cast("GalleryServer", self.server)
        server.last_activity = time.monotonic()
        decoded = unquote(urlsplit(self.path).path)
        if ".." in decoded.split("/"):
            self._not_found()
            return
        if decoded == "/review/add":
            if _serve_review_add(self, server, server.tool_token, _review_roots(server)):
                return
            self._not_found()
            return
        self._discard_body()
        if not self._serve_tool_start(server, decoded):
            self._not_found()

    def _serve_tool_start(self, server: GalleryServer, decoded: str) -> bool:
        """Start the card tool ``decoded`` names, or ``False`` for no route."""
        target = _tool_target(decoded)
        if target is None:
            return False
        number, package_name = target
        entries = self._refresh(server)
        entry = _entry_at(entries, number)
        if entry is None:
            return False
        if not self._tool_allowed(server):
            self._reply(403, b"forbidden", "text/plain; charset=utf-8")
            return True
        return self._start_named_tool(server, entry, package_name)

    def _start_named_tool(
        self, server: GalleryServer, entry: FolderAsset, package_name: str
    ) -> bool:
        """Launch the card's tool, reusing the running one; ``False`` for none."""
        found = _tool_capability(entry, package_name)
        if found is None:
            return False
        package, capability = found
        key = (str(entry.path.resolve()), package.name)
        url = self._live_tool_url(server, key)
        if url is None:
            try:
                tool = launch(server.run_id, package, capability, entry.path)
            except ToolStartError as exc:
                self._reply(502, exc.output.encode("utf-8"), "text/plain; charset=utf-8")
                return True
            url = self._store_tool(server, key, tool)
        self._json({"url": url})
        return True

    def _tool_allowed(self, server: GalleryServer) -> bool:
        """Whether this tool start carries the gallery's own credentials.

        The ``X-Facet-Token`` must equal the token ``/gallery.json``
        returned; an ``Origin`` header, when present, must be this server's
        origin; and ``Host`` must name this server. Anything else is 403.
        """
        port = server.server_address[1]
        try:
            token_ok = hmac.compare_digest(
                self.headers.get("X-Facet-Token") or "", server.tool_token
            )
        except TypeError:
            return False
        if not token_ok:
            return False
        origin = self.headers.get("Origin")
        if origin is not None and origin != f"http://127.0.0.1:{port}":
            return False
        return self.headers.get("Host") == f"127.0.0.1:{port}"

    def _live_tool_url(self, server: GalleryServer, key: tuple[str, str]) -> str | None:
        """The running tool's URL for ``key``, or ``None`` when none runs."""
        with server.tools_lock:
            running = server.tools.get(key)
        if running is not None and running.process.poll() is None:
            return running.url
        return None

    def _store_tool(self, server: GalleryServer, key: tuple[str, str], tool: RunningTool) -> str:
        """Remember a started tool, reusing a live one that won a race."""
        with server.tools_lock:
            running = server.tools.get(key)
            if running is not None and running.process.poll() is None:
                winner = running.url
            else:
                server.tools[key] = tool
                winner = tool.url
        if winner != tool.url:
            with contextlib.suppress(Exception):
                tool.stop()
        return winner

    def _discard_body(self) -> None:
        """Read and drop the request body, so the connection stays in sync."""
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            return
        if length > 0:
            self.rfile.read(length)

    def _build(
        self, server: GalleryServer, raw: str, head_only: bool = False
    ) -> tuple[FolderAsset | None, bool]:
        """Build one card's preview, serialised with every other build.

        Returns the fresh card and ``False``; a failed build answers 500 and
        returns ``(None, True)``; a card that cannot be built is
        ``(None, False)`` so the caller sends 404.
        """
        with server.build_lock:
            entry = _entry_at(server.site.assets, raw)
            if entry is None or entry.state == FRESH:
                return entry, False
            if _installed_package(entry) is None:
                return None, False
            try:
                return self._built(server, entry), False
            except FacetError as exc:
                self._server_error(f"{entry.asset}: {exc}", head_only)
                return None, True

    def _built(self, server: GalleryServer, entry: FolderAsset) -> FolderAsset:
        """Run one card's ``preview`` verb, then store the card it produced."""
        stored = record.read_record(entry.path)
        _preview_data, _warnings = rebuild(
            Home.from_env(), server.run_id, entry.capability, stored, entry.path
        )
        if _warnings:
            logger.info("preview warnings for %s: %s", entry.path, "; ".join(_warnings))
        return self._store(server, entry)

    def _store(self, server: GalleryServer, entry: FolderAsset) -> FolderAsset:
        """Replace ``entry`` with its freshly built card and return the card."""
        fresh = refreshed(entry)
        assets = tuple(fresh if item.n == entry.n else item for item in server.site.assets)
        server.site = replace(server.site, assets=assets)
        return fresh

    def _viewer(self, server: GalleryServer, relative: str, head_only: bool = False) -> bool:
        if server.current is None:
            return False
        return self._file(server.current[1], relative, head_only)

    def _asset(self, server: GalleryServer, name: str, head_only: bool = False) -> bool:
        if server.current is None:
            return False
        entry = server.current[0]
        if not name or name.startswith("/") or name not in entry.asset_names:
            return False
        return self._file(entry.path.parent, name, head_only)

    def _redirect(self, location: str) -> None:
        self._responded = True
        self.send_response(302)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.end_headers()


#: One gallery route: the handler, the relative path after its prefix,
#: and whether this is a HEAD request (headers only, no body).
_Route: TypeAlias = Callable[["_GalleryHandler", "GalleryServer", str, bool], bool]

_ROUTES: Final[dict[str, _Route]] = {
    "open": _GalleryHandler._open,
    "thumb": _GalleryHandler._thumb,
    "gallery": _GalleryHandler._gallery,
    "kit": _GalleryHandler._kit,
    "viewer": _GalleryHandler._viewer,
    "asset": _GalleryHandler._asset,
}


def _split_route(decoded: str) -> tuple[str, str]:
    """``/open/0`` -> ``("open", "0")``; a path without a second slash is no route."""
    head, slash, rest = decoded.removeprefix("/").partition("/")
    return (head, rest) if slash else ("", decoded)


def _tool_target(decoded: str) -> tuple[str, str] | None:
    """The ``(number, package)`` of a ``/tool/<n>/<package>`` path, if it is one."""
    head, rest = _split_route(decoded)
    if head != "tool":
        return None
    number, slash, package_name = rest.partition("/")
    if not slash or "/" in package_name or not package_name:
        return None
    return number, package_name


def _tool_capability(entry: FolderAsset, package_name: str) -> tuple[Package, Capability] | None:
    """The installed tool ``package_name`` offers this card, if it does.

    At most one capability per package: the first by id whose tool accepts
    the card's kind or file suffix.
    """
    package = installed_tool_packages().get(package_name)
    if package is None:
        return None
    for capability in sorted(package.capabilities, key=lambda cap: cap.id):
        if capability.preview_tool is not None and matches(capability, entry.kind, entry.path.name):
            return package, capability
    return None


def _installed_package(entry: FolderAsset) -> Package | None:
    """The card's package when it resolves and is installed, else ``None``."""
    if entry.package is None:
        return None
    try:
        home = Home.from_env()
        package = registry.load_active_registry().package(entry.package)
    except FacetError:
        return None
    if package is None or not env.is_installed(package, home):
        return None
    return package


def _entry_at(assets: tuple[FolderAsset, ...], raw: str) -> FolderAsset | None:
    """The card number ``raw`` names, or ``None`` when it is out of range."""
    if not (raw.isascii() and raw.isdigit()):
        return None
    index = int(raw)
    return assets[index] if index < len(assets) else None


def _viewer_root(capability_id: str) -> Path | None:
    """The viewer directory for one capability, with the ``generic`` fallback."""
    viewers = registry.registry_dir() / "viewers"
    try:
        capability = registry.load_active_registry().capability(capability_id)
    except FacetError:
        return None
    root = viewers / (capability.viewer or "generic")
    if not (root / "index.html").is_file():
        root = viewers / "generic"
    return root if (root / "index.html").is_file() else None


def _resolve(site: Site, raw_path: str) -> Path | None:
    """The file ``raw_path`` names, or ``None`` when it is not served."""
    decoded = unquote(raw_path)
    if ".." in decoded.split("/"):
        return None
    if decoded.startswith("/viewer/"):
        return _under(site.viewer_root, decoded[len("/viewer/") :])
    if decoded.startswith("/kit/"):
        return _under(site.kit_root, decoded[len("/kit/") :])
    if decoded.startswith("/asset/"):
        name = decoded[len("/asset/") :]
        if not name or name.startswith("/") or name not in site.asset_names:
            return None
        return _under(site.asset_dir, name)
    return None


def _under(root: Path, relative: str) -> Path | None:
    """``root/relative`` when it stays inside ``root`` and is a file."""
    if not relative or relative.startswith("/"):
        return None
    candidate = root / relative
    try:
        resolved = candidate.resolve()
        resolved.relative_to(root.resolve())
    except (OSError, ValueError):
        return None
    if not resolved.is_file():
        return None
    return resolved


def _content_type(path: Path) -> str:
    """The served content type by file suffix; anything else is bytes."""
    return _CONTENT_TYPES.get(path.suffix.lower(), _DEFAULT_CONTENT_TYPE)


def _review_guards(
    handler: _FileHandler, server: PreviewServer | GalleryServer, token: str
) -> bool:
    """Whether this review write carries the server's own credentials.

    The ``X-Facet-Token`` must equal the token the viewer already holds,
    compared in constant time; an ``Origin`` header, when present, must be
    this server's own origin; and ``Host`` must name this server. The
    ``Host`` rule stays the 127.0.0.1 rule the tool start already uses, so
    a request forwarded from another origin is refused.
    """
    port = server.server_address[1]
    try:
        token_ok = hmac.compare_digest(handler.headers.get("X-Facet-Token") or "", token)
    except TypeError:
        return False
    if not token_ok:
        return False
    origin = handler.headers.get("Origin")
    if origin is not None and origin != f"http://127.0.0.1:{port}":
        return False
    return handler.headers.get("Host") == f"127.0.0.1:{port}"


def _review_roots(server: PreviewServer | GalleryServer) -> tuple[Path, ...]:
    """The directories a review asset may resolve inside.

    One asset's own directory for the single-asset server; the gallery
    folder with every card's parent for the gallery server.
    """
    if isinstance(server, GalleryServer):
        candidates = [server.site.folder]
        candidates.extend(entry.path.parent for entry in server.site.assets)
    else:
        candidates = [server.site.asset_dir]
    roots: list[Path] = []
    for candidate in candidates:
        if candidate not in roots:
            roots.append(candidate)
    return tuple(roots)


def _review_asset(roots: tuple[Path, ...], name: str) -> Path | None:
    """The served file ``name`` under the first root holding it, if any."""
    for root in roots:
        target = _under(root, name)
        if target is not None:
            return target
    return None


def _read_review_body(handler: _FileHandler) -> bytes:
    """The whole request body; the size cap is checked after the read."""
    try:
        length = int(handler.headers.get("Content-Length") or "0")
    except ValueError:
        return b""
    if length <= 0:
        return b""
    return handler.rfile.read(length)


def _serve_review_get(
    handler: _FileHandler, roots: tuple[Path, ...], head_only: bool = False
) -> bool:
    """Answer ``GET /review.json?asset=<name>`` with the asset's marks.

    Reads stay open like every other GET: the same payload ``facet review
    <asset> --json`` carries. An asset outside the roots, or one without a
    record, is no route, so the caller answers 404.
    """
    names = parse_qs(urlsplit(handler.path).query).get("asset", [])
    target = _review_asset(roots, names[0]) if names and names[0] else None
    if target is None:
        return False
    try:
        record.read_record(target)
    except FacetError:
        return False
    payload = review.list_marks(target)
    handler._send(
        json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8"),
        _JSON_TYPE,
        head_only,
    )
    return True


def _review_request(raw: bytes) -> tuple[str, str, dict[str, Any]] | None:
    """The ``(asset, text, at)`` triple the body carries, or ``None``."""
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    asset = data.get("asset")
    text = data.get("text")
    at = data.get("at")
    if not isinstance(asset, str) or not asset:
        return None
    if not isinstance(text, str) or not isinstance(at, dict):
        return None
    return asset, text, at


def _review_target(roots: tuple[Path, ...], asset: str) -> Path | None:
    """The asset file a review write may touch: inside the roots, recorded."""
    target = _review_asset(roots, asset)
    if target is None:
        return None
    try:
        record.read_record(target)
    except FacetError:
        return None
    return target


def _serve_review_add(
    handler: _FileHandler,
    server: PreviewServer | GalleryServer,
    token: str,
    roots: tuple[Path, ...],
) -> bool:
    """Answer ``POST /review/add`` by storing one correction mark.

    Guards first: a missing or wrong token, a foreign origin or a foreign
    host is 403 and writes nothing. A body past 8 KiB is 413; a malformed
    body, or a locator or text the review module refuses, is 400 with its
    message. The stored mark always carries ``author`` ``person``: a body
    author is dropped, never read. An asset outside the roots, or one
    without a record, is no route, so the caller answers 404. Only
    ``<asset>.review.json`` is ever written: there is no resolve, delete or
    edit route.
    """
    if not _review_guards(handler, server, token):
        return handler._reply(403, b"forbidden", "text/plain; charset=utf-8")
    raw = _read_review_body(handler)
    if len(raw) > MAX_REVIEW_BODY:
        return handler._reply(413, b"body too large", "text/plain; charset=utf-8")
    request = _review_request(raw)
    if request is None:
        return handler._reply(400, b'expected {"asset", "text", "at"}', "text/plain; charset=utf-8")
    asset, text, at = request
    target = _review_target(roots, asset)
    if target is None:
        return False
    try:
        mark = review.add_mark(target, text, at)
    except FacetError as exc:
        return handler._reply(400, str(exc).encode("utf-8"), "text/plain; charset=utf-8")
    handler._send(
        json.dumps(mark, ensure_ascii=False, sort_keys=True).encode("utf-8"),
        _JSON_TYPE,
    )
    return True
