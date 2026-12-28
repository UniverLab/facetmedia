"""The download primitives every facet fetch shares.

``facetmedia.env`` keeps the engine logic; the streaming, retry and
``file://`` handling live here so ``env`` stays inside the lab's per-file
size cap, and so engine siblings (``env_binary``) download the same way:
three attempts with 2 s / 8 s backoff, a ``.part`` file that a failed
attempt deletes, and the sha256 computed while streaming.

A model may be gated on Hugging Face. A package that declares the reserved
``huggingface-token`` secret has its stored read token sent as a bearer
header to ``huggingface.co`` only, never to a redirect target, and a 401 or
403 is a refusal that explains itself instead of a retry.
"""

from __future__ import annotations

import hashlib
import http.client
import os
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import IO, TYPE_CHECKING, Final, Literal, NamedTuple, Protocol, TypeGuard

from facetmedia import __version__
from facetmedia import secrets as facet_secrets
from facetmedia.contract import FacetError
from facetmedia.home import Home, open_checked_url

if TYPE_CHECKING:
    from facetmedia.registry_types import Model, Package

CHUNK_BYTES: Final[int] = 1024 * 1024
TIMEOUT_S: Final[float] = 60.0
USER_AGENT: Final[str] = f"facetmedia/{__version__}"
#: Backoff between the three download attempts.
BACKOFF_S: Final[tuple[float, ...]] = (2.0, 8.0)
ATTEMPTS: Final[int] = len(BACKOFF_S) + 1
#: The only host that receives the package's Hugging Face token.
HF_HOST: Final[str] = "huggingface.co"
#: The reserved secret name a package declares for its Hugging Face token.
HF_CREDENTIAL: Final[str] = "huggingface-token"
#: Statuses that mean the account or token may not fetch the file: no retry.
REFUSED: Final[tuple[int, ...]] = (401, 403)
MASK: Final[str] = "***"
#: The shortest run of token characters that is masked in error text.
MASK_MIN: Final[int] = 6


Framing = Literal["file", "length", "chunked", "close"]


class _Body(NamedTuple):
    framing: Framing
    declared: int | None


class Access(NamedTuple):
    """Who a download is made for: the owning package and its read token, if stored."""

    package: str
    token: str | None


def read_token(home: Home, package: Package) -> str | None:
    """The package's stored Hugging Face token, or ``None`` when it has none.

    The vault is read only when the package declares the reserved secret.
    """
    if HF_CREDENTIAL not in facet_secrets.secret_names(package):
        return None
    value = facet_secrets.env_for(home, package).get(facet_secrets.env_name(HF_CREDENTIAL), "")
    return value.strip() or None


def _is_huggingface(url: str) -> bool:
    """True only for an https URL on ``huggingface.co`` (default port)."""
    try:
        parts = urllib.parse.urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    return parts.scheme == "https" and parts.hostname == HF_HOST and port in (None, 443)


def auth_header(url: str, token: str | None) -> dict[str, str]:
    """The ``Authorization`` header for ``url``: only https to ``huggingface.co``."""
    if not token or not _is_huggingface(url):
        return {}
    return {"Authorization": f"Bearer {token}"}


class TokenSource:
    """Reads the package's stored token at most once, and only for a download that may send it.

    A model URL off ``huggingface.co`` never reads the vault, so a locked vault
    cannot stop a pull that needs no token. ``enabled=False`` (a dry run) never reads it.
    """

    def __init__(self, home: Home, package: Package, enabled: bool) -> None:
        self._home = home
        self._package = package
        self._enabled = enabled
        self._loaded = False
        self._token: str | None = None

    def access_for(self, model: Model) -> Access:
        """The access for one model's download."""
        if not self._enabled or (model.url and not _is_huggingface(model.url)):
            return Access(self._package.name, None)
        if not self._loaded:
            self._token = read_token(self._home, self._package)
            self._loaded = True
        return Access(self._package.name, self._token)


def _origin(url: str) -> tuple[str, str | None, int | None]:
    """Scheme, host and port; an invalid port never equals a valid one."""
    parts = urllib.parse.urlsplit(url)
    try:
        return parts.scheme, parts.hostname, parts.port
    except ValueError:
        return parts.scheme, parts.hostname, -1


class _DropAuthOnRedirect(urllib.request.HTTPRedirectHandler):
    """Strips ``Authorization`` from every redirect that leaves the request's origin."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: http.client.HTTPMessage,
        newurl: str,
    ) -> urllib.request.Request | None:
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and _origin(req.full_url) != _origin(newurl):
            new.headers.pop("Authorization", None)
            new.unredirected_hdrs.pop("Authorization", None)
        return new


def mask_token(text: str, token: str | None) -> str:
    """Replace the token, and every run of six or more of its characters, with ``***``.

    Longest runs go first so a long run is not left half-masked; a token under
    six characters is masked as a whole value only.
    """
    if not token:
        return text
    if len(token) < MASK_MIN:
        return text.replace(token, MASK)
    runs = {token[i:j] for i in range(len(token)) for j in range(i + MASK_MIN, len(token) + 1)}
    for run in sorted(runs, key=len, reverse=True):
        text = text.replace(run, MASK)
    return text


def _part_path(home: Home, model_id: str) -> Path:
    return home.tmp_dir / f"{model_id}.{secrets.token_hex(4)}.part"


def _download_with_retries(
    part: Path,
    action: Callable[[], tuple[str, int]],
    refusal: Callable[[urllib.error.HTTPError], FacetError] | None = None,
    token: str | None = None,
) -> tuple[str, int]:
    """Three attempts with 2 s / 8 s backoff; a failed attempt leaves no part.

    ``urllib.error.URLError`` and ``HTTPError`` are ``OSError`` subclasses, so
    the network failures to retry are exactly ``OSError``. When ``refusal``
    is given, a 401 or 403 is not retried: ``refusal`` builds the error.
    """
    last: OSError | None = None
    for attempt in range(ATTEMPTS):
        try:
            return action()
        except OSError as exc:
            part.unlink(missing_ok=True)
            if refusal is not None and _is_refusal(exc):
                raise refusal(exc) from exc
            last = exc
            if attempt < ATTEMPTS - 1:
                time.sleep(BACKOFF_S[attempt])
    message = mask_token(str(last), token)
    raise FacetError(
        "download_failed",
        f"download failed after {ATTEMPTS} attempts: {message}",
        details={"error": message},
    ) from last


def _is_refusal(exc: OSError) -> TypeGuard[urllib.error.HTTPError]:
    return isinstance(exc, urllib.error.HTTPError) and exc.code in REFUSED


def download_model(
    part: Path,
    url: str,
    model: Model,
    access: Access,
    on_bytes: Callable[[int], None] | None = None,
) -> tuple[str, int]:
    """Stream one model file into ``part``; a refusal explains itself in one attempt."""
    sent = bool(auth_header(url, access.token))
    return _download_with_retries(
        part,
        lambda: _stream_to_part(url, part, on_bytes, token=access.token),
        refusal=lambda exc: refusal_error(exc, access, model, sent),
        token=access.token,
    )


def refusal_error(
    exc: urllib.error.HTTPError, access: Access, model: Model, sent: bool
) -> FacetError:
    """The plain-words error for a 401 or 403; it never copies the response body."""
    host = urllib.parse.urlsplit(exc.url).hostname or ""
    return FacetError(
        "download_failed",
        f"{host} refused the download (HTTP {exc.code}) for {model.id}",
        hint=_refusal_hint(access, model, sent),
        details={"host": host, "status": exc.code, "model": model.id},
    )


def _refusal_hint(access: Access, model: Model, sent: bool) -> str:
    package = access.package
    if sent:
        licence = f"the licence at {model.terms_url}" if model.terms_url else "the model's licence"
        return (
            "The token was refused: check that it is a read token and that its account "
            f"accepted {licence}"
        )
    if model.terms_url:
        return (
            f"Accept the licence at {model.terms_url}, then store your Hugging Face access "
            f"token with `facet auth login {package}`"
        )
    return f"Store your Hugging Face access token with `facet auth login {package}`"


class _Readable(Protocol):
    def read(self, size: int = ..., /) -> bytes: ...


def _stream_to_part(
    url: str,
    part: Path,
    on_bytes: Callable[[int], None] | None = None,
    on_total: Callable[[int], None] | None = None,
    token: str | None = None,
) -> tuple[str, int]:
    """Stream ``url`` into ``part`` while hashing; returns (sha256, bytes).

    ``on_bytes`` receives each chunk's length, so a progress line can move; a
    response that declares its ``Content-Length`` reports it once through
    ``on_total``, which is how an artifact without a declared size still gets
    a bar.
    """
    digest = hashlib.sha256()
    size = 0
    with _opened(url, token) as source, part.open("wb") as sink:
        body = _framing(source)
        if on_total is not None and body.declared is not None:
            on_total(body.declared)
        while chunk := _read_piece(source, body, size):
            digest.update(chunk)
            size += len(chunk)
            sink.write(chunk)
            if on_bytes is not None:
                on_bytes(len(chunk))
        if body.framing == "length" and body.declared is not None and size < body.declared:
            raise _cut(body, size)
    return digest.hexdigest(), size


def _framing(source: object) -> _Body:
    """How the response body ends: chunked wins over Content-Length."""
    headers = getattr(source, "headers", None)
    if headers is None:
        return _Body("file", None)
    raw = headers.get("Transfer-Encoding")
    if raw is not None and "chunked" in raw.lower():
        return _Body("chunked", None)
    declared = _content_length(source)
    if declared is not None:
        return _Body("length", declared)
    return _Body("close", None)


def _cut(body: _Body, received: int) -> OSError:
    """The retryable error for a body cut short."""
    if body.framing == "length":
        return OSError(f"connection closed after {received} of {body.declared} bytes")
    return OSError(f"connection closed after {received} bytes of a chunked body")


def _read_piece(source: _Readable, body: _Body, received: int) -> bytes:
    """One read, converting a cut body to the retryable ``OSError``."""
    try:
        return source.read(CHUNK_BYTES)
    except http.client.IncompleteRead as exc:
        if body.framing in ("length", "chunked"):
            raise _cut(body, received + len(exc.partial)) from exc
        raise
    except (http.client.HTTPException, ValueError) as exc:
        if body.framing == "chunked":
            raise _cut(body, received) from exc
        raise


def _content_length(source: object) -> int | None:
    """The response's declared length, or ``None`` for a file or a chunked body."""
    headers = getattr(source, "headers", None)
    raw = headers.get("Content-Length") if headers is not None else None
    try:
        return int(raw) if raw is not None else None
    except (TypeError, ValueError):
        return None


@contextmanager
def _opened(url: str, token: str | None = None) -> Iterator[_Readable]:
    """Open ``url`` for reading: ``file://`` is a path relative to the cwd.

    The token goes only to ``huggingface.co`` (see ``auth_header``), and the
    opener drops it again on any redirect to another origin.
    """
    if url.startswith("file://"):
        path = Path(urllib.parse.unquote(url.removeprefix("file://")))
        if not path.is_absolute():
            path = Path.cwd() / path
        with path.open("rb") as handle:
            yield handle
        return
    headers = {"User-Agent": USER_AGENT, **auth_header(url, token)}
    # Only a request that carries the token needs the redirect-stripping opener;
    # every other download keeps the plain ``urlopen`` path.
    opener = (
        urllib.request.build_opener(_DropAuthOnRedirect) if "Authorization" in headers else None
    )
    try:
        with open_checked_url(url, headers=headers, timeout=TIMEOUT_S, opener=opener) as response:
            yield response
    except ValueError as exc:
        raise FacetError("download_failed", f"{url}: {exc}", details={"url": url}) from exc


def model_url(
    model: Model,
    home: Home,
    access: Access,
    on_bytes: Callable[[int], None] | None = None,
) -> int:
    """Stream one ``url`` model into place; returns the bytes downloaded."""
    target = home.models_dir / "direct" / model.path
    part = _part_path(home, model.id)
    digest, size = download_model(part, model.url, model, access, on_bytes)
    if digest != model.sha256:
        part.unlink(missing_ok=True)
        raise FacetError(
            "download_failed",
            f"{model.id}: sha256 mismatch: expected {model.sha256}, got {digest}",
            details={"model": model.id, "expected": model.sha256, "actual": digest},
        )
    target.parent.mkdir(parents=True, exist_ok=True)
    os.replace(part, target)
    return size
