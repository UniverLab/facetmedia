"""Download the package registry at one pinned commit.

The registry is code that arrives from the network, so ``facet update`` pins
it: the reference is resolved to a commit, the archive for exactly that commit
is downloaded, and it is kept as an immutable snapshot under
``<home>/registry/<commit>/``.  Everything facet does afterwards reads that
snapshot, offline, and asset records can name the commit they came from.

``FACET_GITHUB_GIT`` and ``FACET_GITHUB_CODELOAD`` replace the two GitHub base
URLs.  They exist for the tests and for nothing else.
"""

from __future__ import annotations

import base64
import contextlib
import http.client
import os
import shutil
import tarfile
import tempfile
import urllib.error
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from email.message import Message
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Final

from packaging.version import Version

from facetmedia import __version__
from facetmedia.contract import FacetError
from facetmedia.home import (
    Home,
    atomic_write_json,
    extract_tar,
    filter_tar_members,
    open_checked_url,
    read_json,
)
from facetmedia.registry import Package, load_registry
from facetmedia.registry_types import Registry

__all__ = [
    "COMPLETE",
    "DEFAULT_REF",
    "SOURCE",
    "default_ref",
    "download_archive",
    "extract_snapshot",
    "install_snapshot",
    "resolve_ref",
    "update_registry",
]

REPO: Final[str] = "UniverLab/facetmedia-registry"
SOURCE: Final[str] = f"https://github.com/{REPO}"
DEFAULT_REF: Final[str] = "main"
GIT_BASE: Final[str] = "https://github.com"
GIT_SERVICE: Final[str] = "git-upload-pack"
GIT_ACCEPT: Final[str] = "application/x-git-upload-pack-advertisement"
CODELOAD_BASE: Final[str] = "https://codeload.github.com"
COMPLETE: Final[str] = ".complete"
COMMIT_HEX_LEN: Final[int] = 40
PKT_LEN_BYTES: Final[int] = 4
TIMEOUT_S: Final[float] = 60.0
ARCHIVE_SUFFIX: Final[str] = ".tar.gz"
HINT: Final[str] = (
    "run facet update when online, or use the pinned snapshot or FACET_REGISTRY=/path/to/checkout"
)
#: GitHub's status for a quota that is already spent (429 has no Remaining header).
RATE_LIMITED_STATUS: Final[int] = 429
#: Where the ref `facet update` resolved came from, as the caller observed it.
REF_ORIGINS: Final[dict[str, str]] = {
    "explicit": "explicit --ref",
    "default:env": "default from $FACET_REGISTRY_REF",
    "default:builtin": "builtin main default",
}
UNKNOWN_ORIGIN: Final[str] = "origin unknown"
UPGRADE_COMMAND: Final[str] = "uv tool upgrade facetmedia"


class _CatalogBlockedError(Exception):
    """The fetched catalog needs a newer facet than the one running."""

    def __init__(self, min_facet: str) -> None:
        super().__init__(min_facet)
        self.min_facet = min_facet


def default_ref() -> str:
    """The reference ``facet update`` resolves when ``--ref`` is not given."""
    return os.environ.get("FACET_REGISTRY_REF") or DEFAULT_REF


def resolve_ref(ref: str, timeout: float = TIMEOUT_S) -> str:
    """Resolve a branch, tag, or 40-hex commit to the commit it names.

    ``timeout`` bounds the request; the update check passes the time it has
    left, everything else keeps the default.
    """
    if is_commit(ref):
        return ref.lower()
    url = f"{_base('FACET_GITHUB_GIT', GIT_BASE)}/{REPO}.git/info/refs?service={GIT_SERVICE}"
    body = _get(url, accept=GIT_ACCEPT, timeout=timeout, git_auth=True)
    refs = _parse_git_refs(_parse_pkt_lines(body, ref))
    if not refs:
        raise _bad_git_answer(ref, body.decode("utf-8", "replace"))
    return _lookup_ref(refs, ref)


def download_archive(home: Home, commit: str) -> Path:
    """Download the archive of exactly ``commit`` into ``<home>/tmp``.

    The tarball is read from disk rather than memory, and the caller removes it
    once the snapshot is installed or refused.
    """
    url = f"{_base('FACET_GITHUB_CODELOAD', CODELOAD_BASE)}/{REPO}/tar.gz/{commit}"
    target = home.tmp_dir / f"registry-{commit}{ARCHIVE_SUFFIX}"
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with _opened(url, None) as response, target.open("wb") as handle:
            shutil.copyfileobj(response, handle)
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    return target


def extract_snapshot(archive: Path, dest: Path) -> Path:
    """Extract ``archive`` into ``dest`` and return its stripped root.

    Every member is refused unless it is a plain file or directory inside the
    archive's single top directory: no absolute names, no ``..``, no links, no
    devices.  ``filter="data"`` applies the same rule a second time while
    extracting, so a crafted archive can never write outside ``dest``.
    """
    dest.mkdir(parents=True, exist_ok=True)
    try:
        with tarfile.open(name=str(archive), mode="r:gz") as tar:
            return _extract_members(tar, dest)
    except tarfile.TarError as exc:
        raise FacetError(
            "download_failed", f"registry archive is not a tar.gz: {exc}", hint=HINT
        ) from exc


def install_snapshot(
    home: Home,
    commit: str,
    archive: Path,
    *,
    ref: str | None = None,
    ref_source: str | None = None,
    gate: bool = True,
) -> Path:
    """Install ``archive`` as ``<home>/registry/<commit>/``, validated.

    The archive is unpacked in ``<home>/tmp``; its top directory is renamed to
    ``<commit>.partial``, validated, marked ``.complete``, and only then
    renamed to ``<commit>/``.  A snapshot that does not validate leaves
    nothing behind.  With ``gate`` set, a snapshot whose ``min_facet`` is above
    the running facet is discarded the same way and ``_CatalogBlockedError`` is raised.
    """
    home.ensure()
    scratch = Path(tempfile.mkdtemp(dir=str(home.tmp_dir), prefix=f"registry-{commit[:7]}-"))
    partial = home.registry_dir(f"{commit}.partial")
    try:
        top = extract_snapshot(archive, scratch)
        _discard(partial)
        os.replace(top, partial)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    _validate(partial, commit, ref, ref_source, gate=gate)
    (partial / COMPLETE).write_text(f"{commit}\n", encoding="utf-8")
    final = home.registry_dir(commit)
    _discard(final)
    os.replace(partial, final)
    return final


def update_registry(
    home: Home, ref: str | None = None, *, ref_source: str | None = None
) -> dict[str, object]:
    """Pin ``ref``, install its snapshot when needed, and record it in state.

    ``ref_source`` is where the caller got ``ref`` from (``explicit``,
    ``default:env``, ``default:builtin``), so a validation failure can name it
    instead of guessing.  Callers that do not track it pass nothing.

    The state file is written last, so a download or validation failure leaves
    the previous snapshot in use.
    """
    home.ensure()
    pinned = ref or default_ref()
    state_file = home.state_file("registry.json")
    previous = _previous_commit(state_file)
    commit = resolve_ref(pinned)
    snapshot = home.registry_dir(commit)
    try:
        _ensure_snapshot(home, commit, pinned, ref_source, gated=previous is not None)
    except _CatalogBlockedError as blocked:
        if previous is None:  # only a gated install raises, and it needs a previous catalog
            raise
        return _blocked_result(home, pinned, previous, blocked)
    packages = _package_records(home, snapshot, previous)
    atomic_write_json(
        state_file,
        {
            "commit": commit,
            "ref": pinned,
            "fetched_at": _now(),
            "source": SOURCE,
        },
        home.tmp_dir,
    )
    return {
        "commit": commit,
        "ref": pinned,
        "previous_commit": previous,
        "packages": packages,
    }


def _ensure_snapshot(
    home: Home, commit: str, pinned: str, ref_source: str | None, *, gated: bool
) -> None:
    """Install ``commit`` unless its snapshot is already complete.

    ``gated`` is whether a previous catalog exists to fall back to: only then
    does a catalog that needs a newer facet get refused.
    """
    snapshot = home.registry_dir(commit)
    if (snapshot / COMPLETE).is_file():
        if gated:
            _check_min_facet(load_registry(snapshot))
        return
    archive = download_archive(home, commit)
    try:
        install_snapshot(home, commit, archive, ref=pinned, ref_source=ref_source, gate=gated)
    finally:
        archive.unlink(missing_ok=True)


def _blocked_result(
    home: Home, pinned: str, previous: str, blocked: _CatalogBlockedError
) -> dict[str, object]:
    """The result when the fetched catalog is refused: the previous one stays active."""
    return {
        "commit": previous,
        "ref": pinned,
        "previous_commit": previous,
        "packages": _package_records(home, home.registry_dir(previous), previous),
        "catalog_blocked": {"min_facet": blocked.min_facet, "facet": __version__},
    }


def is_commit(text: str) -> bool:
    """Whether ``text`` is a 40-character hexadecimal commit."""
    return len(text) == COMMIT_HEX_LEN and all(char in "0123456789abcdefABCDEF" for char in text)


def _base(variable: str, fallback: str) -> str:
    """A GitHub base URL, overridable by a test-only environment variable."""
    return (os.environ.get(variable) or fallback).rstrip("/")


def _bad_git_answer(ref: str, answer: str) -> FacetError:
    return FacetError(
        "download_failed",
        f"{ref}: GitHub returned no commit",
        hint=HINT,
        details={"ref": ref, "answer": answer[:80]},
    )


def _is_hex(data: bytes) -> bool:
    return all(byte in b"0123456789abcdefABCDEF" for byte in data)


def _parse_pkt_lines(body: bytes, ref: str) -> list[bytes]:
    """Decode git smart HTTP pkt-lines, skipping flush (``0000``) markers."""
    lines: list[bytes] = []
    pos = 0
    total = len(body)
    while pos < total:
        if pos + PKT_LEN_BYTES > total:
            raise _bad_git_answer(ref, body[pos:].decode("utf-8", "replace"))
        prefix = body[pos : pos + PKT_LEN_BYTES]
        if not _is_hex(prefix):
            raise _bad_git_answer(ref, body[pos:].decode("utf-8", "replace"))
        length = int(prefix, 16)
        if length == 0:
            pos += PKT_LEN_BYTES
            continue
        if length < PKT_LEN_BYTES or pos + length > total:
            raise _bad_git_answer(ref, body[pos:].decode("utf-8", "replace"))
        lines.append(body[pos + PKT_LEN_BYTES : pos + length])
        pos += length
    return lines


def _parse_git_refs(lines: list[bytes]) -> dict[str, str]:
    """Extract ``ref -> commit`` pairs from decoded git advertisement lines."""
    refs: dict[str, str] = {}
    for raw in lines:
        if raw.startswith(b"#"):
            continue
        text = raw.decode("utf-8", "replace").rstrip("\r\n")
        if "\x00" in text:
            text = text.split("\x00", 1)[0]
        sha, sep, rest = text.partition(" ")
        if not sep:
            continue
        name = rest.strip()
        if name and is_commit(sha):
            refs[name] = sha.lower()
    return refs


def _lookup_ref(refs: dict[str, str], ref: str) -> str:
    """Pick the commit for ``ref``, preferring branches and peeled tags."""
    candidates: list[str] = []
    if ref == "HEAD":
        candidates.append("HEAD")
    candidates.extend([f"refs/heads/{ref}", f"refs/tags/{ref}^{{}}", f"refs/tags/{ref}", ref])
    for name in candidates:
        commit = refs.get(name)
        if commit is not None:
            return commit
    raise FacetError(
        "download_failed",
        f"{ref}: ref not found in registry",
        hint=HINT,
        details={"ref": ref},
    )


def _token() -> str | None:
    """The GitHub token from the environment, or ``None``; never logged."""
    return os.environ.get("GITHUB_TOKEN") or None


def _headers(accept: str | None) -> dict[str, str]:
    headers = {"User-Agent": f"facetmedia/{__version__}"}
    if accept is not None:
        headers["Accept"] = accept
    token = _token()
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _git_headers(accept: str | None) -> dict[str, str]:
    headers = {"User-Agent": f"facetmedia/{__version__}"}
    if accept is not None:
        headers["Accept"] = accept
    token = _token()
    if token is not None:
        encoded = base64.b64encode(f"x-access-token:{token}".encode()).decode("ascii")
        headers["Authorization"] = f"Basic {encoded}"
    return headers


def _get(
    url: str,
    accept: str | None = None,
    timeout: float = TIMEOUT_S,
    *,
    git_auth: bool = False,
) -> bytes:
    """Fetch ``url`` and return its body."""
    with _opened(url, accept, timeout, git_auth=git_auth) as response:
        return bytes(response.read())


@contextlib.contextmanager
def _opened(
    url: str,
    accept: str | None,
    timeout: float = TIMEOUT_S,
    *,
    git_auth: bool = False,
) -> Iterator[http.client.HTTPResponse]:
    """Open ``url``, turning every network failure into ``download_failed``."""
    headers = _git_headers(accept) if git_auth else _headers(accept)
    try:
        with open_checked_url(url, headers=headers, timeout=timeout) as response:
            yield response
    except urllib.error.HTTPError as exc:
        rate_limited = _rate_limit_error(url, exc)
        if rate_limited is not None:
            raise rate_limited from exc
        raise _failed(url, f"HTTP {exc.code}") from exc
    except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError) as exc:
        reason = getattr(exc, "reason", exc)
        raise _failed(url, str(reason)) from exc


def _failed(url: str, why: str) -> FacetError:
    return FacetError("download_failed", f"{url}: {why}", hint=HINT, details={"url": url})


def _format_utc(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_epoch(raw: str) -> str | None:
    try:
        return _format_utc(datetime.fromtimestamp(int(raw.strip()), tz=UTC))
    except (ValueError, OverflowError, OSError):
        return None


def _parse_retry_after(raw: str) -> str | None:
    value = raw.strip()
    if not value:
        return None
    try:
        seconds = int(value)
    except ValueError:
        try:
            moment = parsedate_to_datetime(value)
        except (TypeError, ValueError, IndexError):
            return None
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=UTC)
        return _format_utc(moment)
    if seconds < 0:
        return None
    try:
        return _format_utc(datetime.now(UTC) + timedelta(seconds=seconds))
    except (OverflowError, OSError, ValueError):
        return None


def _parse_reset(headers: Message | None) -> str | None:
    """Parse ``X-RateLimit-Reset`` or ``Retry-After`` into a UTC ISO timestamp."""
    if headers is None:
        return None
    raw_epoch = headers.get("X-RateLimit-Reset")
    if raw_epoch is not None:
        parsed = _parse_epoch(raw_epoch)
        if parsed is not None:
            return parsed
    raw_retry = headers.get("Retry-After")
    if raw_retry is not None:
        return _parse_retry_after(raw_retry)
    return None


def _rate_limit_error(url: str, exc: urllib.error.HTTPError) -> FacetError | None:
    """The GitHub rate-limit failure for ``exc``, or ``None`` for any other HTTP error."""
    if exc.code not in (403, 429):
        return None
    headers: Message | None = getattr(exc, "headers", None)
    remaining = headers.get("X-RateLimit-Remaining") if headers is not None else None
    if exc.code != RATE_LIMITED_STATUS and (remaining is None or remaining.strip() != "0"):
        return None
    reset = _parse_reset(headers)
    message = f"{url}: GitHub rate limit reached"
    if reset is not None:
        message = f"{message} (retry after {reset})"
    hint = "retry after the reset, or use the pinned snapshot or FACET_REGISTRY=/path/to/checkout"
    if _token() is None:
        hint = f"{hint}, or set GITHUB_TOKEN to raise the limit"
    return FacetError(
        "download_failed",
        message,
        hint=hint,
        details={"url": url, "rate_limited": True, "reset": reset},
    )


def _top_dir(members: list[tarfile.TarInfo]) -> str:
    """The archive's single top directory, the one GitHub wraps it in."""
    tops = {
        member.name.split("/", 1)[0]
        for member in members
        if member.name and member.name != "pax_global_header"
    }
    if len(tops) != 1:
        raise FacetError(
            "download_failed",
            "registry archive does not have a single top directory",
            hint=HINT,
            details={"top": sorted(tops)[:5]},
        )
    return tops.pop()


def _extract_members(tar: tarfile.TarFile, dest: Path) -> Path:
    members = filter_tar_members(tar.getmembers(), dest, hint=HINT)
    top = _top_dir(members)
    extract_tar(tar, dest, hint=HINT, members=members)
    root = dest / top
    if not root.is_dir():
        raise FacetError(
            "download_failed",
            f"registry archive has no {top} directory",
            hint=HINT,
            details={"top": top},
        )
    return root


def _discard(path: Path) -> None:
    """Remove a leftover snapshot directory, if any."""
    if path.is_dir():
        shutil.rmtree(path, ignore_errors=True)


def _validate(
    partial: Path, commit: str, ref: str | None, ref_source: str | None, *, gate: bool
) -> None:
    """Reject a snapshot whose manifests do not load, or that needs a newer facet."""
    try:
        registry = load_registry(partial)
    except FacetError as exc:
        _discard(partial)
        raise FacetError(
            "download_failed",
            f"registry snapshot {commit} does not validate: {exc.message}",
            hint=_validation_hint(ref, ref_source, exc.message),
            details={"commit": commit},
        ) from exc
    if gate:
        try:
            _check_min_facet(registry)
        except _CatalogBlockedError:
            _discard(partial)
            raise


def _check_min_facet(registry: Registry) -> None:
    """Raise ``_CatalogBlockedError`` when the running facet is older than the catalog needs."""
    if registry.min_facet and Version(__version__) < Version(registry.min_facet):
        raise _CatalogBlockedError(registry.min_facet)


def _validation_hint(ref: str | None, ref_source: str | None, problem: str) -> str:
    """Name the attempted ref, where it came from, and what to try instead."""
    origin = REF_ORIGINS.get(ref_source or "", UNKNOWN_ORIGIN)
    target = f"ref {ref}" if ref else "the default ref"
    return (
        f"registry {target} ({origin}) does not validate: {problem}; "
        "try --ref or $FACET_REGISTRY_REF with a ref that validates"
    )


def _previous_commit(state_file: Path) -> str | None:
    """The commit recorded in state before this update, if any."""
    try:
        state = read_json(state_file, None)
    except FacetError:
        return None
    if not isinstance(state, dict):
        return None
    commit = state.get("commit")
    return commit if isinstance(commit, str) and commit else None


def _previous_packages(home: Home, commit: str | None) -> dict[str, Package]:
    """Manifest packages of the snapshot ``commit``, empty when unreadable."""
    if not commit:
        return {}
    try:
        previous = load_registry(home.registry_dir(commit))
    except FacetError:
        return {}
    return dict(previous.packages)


def _package_changed(before: Package | None, package: Package) -> bool:
    """Whether ``package`` is new, re-versioned, or edited in place.

    A same-version registry edit keeps the version but changes the files, so
    the fingerprints of the two snapshots are compared as well. An
    unreadable file reads as changed: the next report errs towards pulling.
    """
    if before is None or before.version != package.version:
        return True
    from facetmedia.env.package_marker import package_fingerprint  # noqa: PLC0415

    try:
        return package_fingerprint(before) != package_fingerprint(package)
    except OSError:
        return True


def _package_records(home: Home, snapshot: Path, previous: str | None) -> list[dict[str, object]]:
    """One record per package, with the change against ``previous``."""
    before = _previous_packages(home, previous)
    registry = load_registry(snapshot)
    return [
        {
            "name": package.name,
            "version": package.version,
            "compatible": package.compatible,
            "changed": _package_changed(before.get(package.name), package),
        }
        for package in sorted(registry.packages.values(), key=lambda item: item.name)
    ]


def _now() -> str:
    """A UTC timestamp for the state file's ``fetched_at``."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
