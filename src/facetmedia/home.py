"""Facet home directory layout and crash-safe state files.

Everything facet installs or remembers lives under one directory,
``~/.facet`` (``FACET_HOME`` overrides it), and nothing goes to the system.
"""

from __future__ import annotations

import contextlib
import http.client
import json
import os
import re
import secrets
import sys
import tarfile
import tempfile
import urllib.parse
import urllib.request
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, NoReturn, TypeVar, cast

from facetmedia.contract import FacetError

_MNT_RE = re.compile(r"^/mnt/[a-z]/")
_LOOPBACK_HOSTS: Final[frozenset[str]] = frozenset({"127.0.0.1", "localhost", "::1"})

_T = TypeVar("_T")


_PLATFORM_NAMES: Final[dict[str, str]] = {"win32": "native Windows", "darwin": "macOS"}
_PLATFORM_HINTS: Final[dict[str, str]] = {
    "win32": "install WSL2 (wsl --install), then install facet inside it",
}


def require_linux() -> None:
    """Refuse every platform but Linux; WSL2 counts as Linux.

    Every registry package declares ``platforms = ["linux"]``, so another
    platform could install the core and nothing else.
    """
    if sys.platform == "linux":
        return
    name = _PLATFORM_NAMES.get(sys.platform, sys.platform)
    raise FacetError(
        "machine_cannot",
        f"{name} is not supported in v0.1; facet runs on Linux and on WSL2 (Windows 10/11)",
        hint=_PLATFORM_HINTS.get(sys.platform, "run facet on a Linux machine"),
        details={"platform": sys.platform, "supported": ["linux"]},
    )


class Home:
    """Paths under a facet home directory, created on first use."""

    def __init__(self, root: Path | str) -> None:
        self._root = Path(root)

    @property
    def root(self) -> Path:
        return self._root

    @classmethod
    def peek_env(cls) -> Home:
        """The home named by the environment, without creating anything."""
        raw = os.environ.get("FACET_HOME") or str(Path.home() / ".facet")
        return cls(Path(os.path.abspath(raw)))

    @classmethod
    def from_env(cls) -> Home:
        home = cls.peek_env()
        home.ensure()
        return home

    def ensure(self) -> Home:
        root_abs = os.path.abspath(str(self._root))
        if _MNT_RE.match(root_abs + "/"):
            raise FacetError(
                "machine_cannot",
                f"{root_abs}: Windows drives are not supported",
                hint="keep FACET_HOME on the Linux filesystem",
            )
        self._root = Path(root_abs)
        created = not self._root.exists()
        self._root.mkdir(parents=True, exist_ok=True)
        if created:
            os.chmod(self._root, 0o700)
        for directory in (
            self._root / "registry",
            self._root / "state",
            self._root / "data",
            self._root / "envs",
            self._root / "models" / "direct",
            self._root / "models" / "hf",
            self._root / "browsers",
            self._root / "ffmpeg",
            self._root / "servers",
            self._root / "python",
            self._root / "runtimes" / "node",
            self._root / "node_pkgs",
            self._root / "bin",
            self._root / "cache" / "uv",
            self._root / "logs",
            self._root / "tmp",
            self._root / "secrets",
        ):
            directory.mkdir(parents=True, exist_ok=True)
        os.chmod(self._root / "secrets", 0o700)
        same_filesystem_check(self)
        return self

    def registry_dir(self, commit: str) -> Path:
        return self._root / "registry" / commit

    def state_file(self, name: str) -> Path:
        return self._root / "state" / name

    def env_dir(self, package: str, version: str) -> Path:
        return self._root / "envs" / package / version

    def data_dir(self, package: str) -> Path:
        """``<home>/data/<package>``: the package's own data, never deleted."""
        return self._root / "data" / package

    def model_dir(self, model_id: str) -> Path:
        return self._root / "models" / "direct" / model_id

    @property
    def envs_dir(self) -> Path:
        return self._root / "envs"

    @property
    def models_dir(self) -> Path:
        return self._root / "models"

    @property
    def hf_dir(self) -> Path:
        return self._root / "models" / "hf"

    @property
    def browsers_dir(self) -> Path:
        return self._root / "browsers"

    @property
    def ffmpeg_dir(self) -> Path:
        return self._root / "ffmpeg"

    @property
    def servers_dir(self) -> Path:
        return self._root / "servers"

    @property
    def python_dir(self) -> Path:
        return self._root / "python"

    @property
    def runtimes_dir(self) -> Path:
        return self._root / "runtimes"

    @property
    def node_pkgs_dir(self) -> Path:
        return self._root / "node_pkgs"

    @property
    def bin_dir(self) -> Path:
        """``<home>/bin``: the managed binaries' extractions."""
        return self._root / "bin"

    def node_runtime_dir(self, version: str) -> Path:
        """``<home>/runtimes/node/<version>``: one verified Node extraction."""
        return self.runtimes_dir / "node" / version

    def node_pkg_dir(self, name: str, version: str) -> Path:
        """``<home>/node_pkgs/<name>/<version>``: one verified npm tarball."""
        return self.node_pkgs_dir / name / version

    @property
    def uv_cache_dir(self) -> Path:
        return self._root / "cache" / "uv"

    @property
    def licenses_file(self) -> Path:
        return self._root / "state" / "licenses.json"

    @property
    def lock_file(self) -> Path:
        return self._root / "state" / "lock"

    @property
    def lock_json(self) -> Path:
        return self._root / "state" / "lock.json"

    @property
    def run_lock_file(self) -> Path:
        return self._root / "state" / "run.lock"

    @property
    def run_lock_json(self) -> Path:
        return self._root / "state" / "run.lock.json"

    @property
    def install_lock_file(self) -> Path:
        return self._root / "state" / "install.lock"

    @property
    def install_lock_json(self) -> Path:
        return self._root / "state" / "install.lock.json"

    @property
    def logs_dir(self) -> Path:
        return self._root / "logs"

    @property
    def tmp_dir(self) -> Path:
        return self._root / "tmp"


def same_filesystem_check(home: Home) -> None:
    """Verify the home's working directories share one filesystem."""
    anchor = os.stat(home.envs_dir).st_dev
    for directory in (
        home.models_dir,
        home.browsers_dir,
        home.ffmpeg_dir,
        home.servers_dir,
        home.runtimes_dir,
        home.node_pkgs_dir,
        home.bin_dir,
        home.uv_cache_dir,
        home.tmp_dir,
    ):
        if os.stat(directory).st_dev != anchor:
            raise FacetError(
                "machine_cannot",
                f"{home.root}: FACET_HOME must be on a single filesystem",
            )


def uv_env(home: Home) -> dict[str, str]:
    """The environment every uv call gets."""
    env = dict(os.environ)
    env["UV_CACHE_DIR"] = str(home.uv_cache_dir)
    env["UV_PYTHON_INSTALL_DIR"] = str(home.python_dir)
    env["UV_PYTHON_PREFERENCE"] = "only-managed"
    env["UV_NO_CONFIG"] = "1"
    env["HF_HOME"] = str(home.hf_dir)
    env["HF_HUB_DISABLE_TELEMETRY"] = "1"
    return env


def atomic_write_json(path: Path | str, obj: Any, tmp_dir: Path | str | None = None) -> None:
    """Write JSON so a crash mid-write leaves the previous version intact."""
    target = Path(path)
    scratch = Path(tmp_dir) if tmp_dir is not None else Home.from_env().tmp_dir
    scratch.mkdir(parents=True, exist_ok=True)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(obj, indent=2, sort_keys=True) + "\n"
    fd, tmp_name = tempfile.mkstemp(dir=str(scratch))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, target)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise


def atomic_write_text(path: Path | str, text: str, tmp_dir: Path | str | None = None) -> None:
    """Write text so a crash mid-write leaves the previous version intact."""
    target = Path(path)
    scratch = Path(tmp_dir) if tmp_dir is not None else Home.from_env().tmp_dir
    scratch.mkdir(parents=True, exist_ok=True)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(scratch))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, target)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise


def read_json(path: Path | str, default: _T) -> _T | Any:
    """Read a JSON state file, returning ``default`` when it is missing."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        return default
    except OSError as exc:
        raise FacetError("internal", f"{path}: cannot read state file") from exc
    try:
        return json.loads(text)
    except ValueError as exc:
        raise FacetError("internal", f"{path}: corrupt state file") from exc


def new_run_id() -> str:
    """A UTC timestamp plus 6 random hex characters."""
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return f"{stamp}-{secrets.token_hex(3)}"


def log_file(run_id: str) -> Path:
    """The log path for ``run_id``; creates neither the home nor the log."""
    try:
        day = f"{run_id[0:4]}-{run_id[4:6]}-{run_id[6:8]}"
        datetime.strptime(day, "%Y-%m-%d")
    except (ValueError, IndexError):
        day = datetime.now(UTC).strftime("%Y-%m-%d")
    return Home.peek_env().logs_dir / day / f"{run_id}.log"


def validate_url(url: str) -> str:
    """Allow only ``https`` or loopback ``http`` URLs, raising ``ValueError`` otherwise."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme == "https" and parts.hostname:
        return url
    if parts.scheme == "http" and parts.hostname in _LOOPBACK_HOSTS:
        return url
    raise ValueError(f"unsupported URL scheme or host: {url}")


def open_checked_url(
    url: str,
    headers: Mapping[str, str] | None = None,
    timeout: float = 60.0,
    opener: urllib.request.OpenerDirector | None = None,
) -> http.client.HTTPResponse:
    """Validate ``url`` and open it with ``opener``, or ``urlopen`` when none is given."""
    checked = validate_url(url)
    request = urllib.request.Request(  # noqa: S310 - validated by validate_url
        checked, headers=dict(headers or {})
    )
    if opener is not None:
        return cast(http.client.HTTPResponse, opener.open(request, timeout=timeout))
    return cast(
        http.client.HTTPResponse,
        urllib.request.urlopen(request, timeout=timeout),  # noqa: S310 - validated by validate_url
    )


def _refuse_member(name: str, detail: str, hint: str | None) -> NoReturn:
    raise FacetError(
        "download_failed",
        f"refused archive member: {detail}",
        hint=hint,
        details={"member": name},
    )


def _check_tar_link(
    member: tarfile.TarInfo,
    resolved_member: Path,
    dest_abs: Path,
    hint: str | None,
) -> None:
    linkname = member.linkname
    if not linkname or linkname.startswith("/"):
        _refuse_member(member.name, f"{member.name} is an escaping link", hint)
    if member.issym():
        link_dest = Path(os.path.abspath(resolved_member.parent / linkname))
    else:
        if ".." in Path(linkname).parts:
            _refuse_member(member.name, f"{member.name} is an escaping link", hint)
        link_dest = Path(os.path.abspath(dest_abs / linkname))
    if not link_dest.is_relative_to(dest_abs):
        _refuse_member(member.name, f"{member.name} link escapes destination", hint)


def _check_tar_member(
    member: tarfile.TarInfo,
    dest_abs: Path,
    *,
    allow_links: bool,
    hint: str | None,
) -> None:
    name = member.name
    if not name or name.startswith("/") or ".." in Path(name).parts:
        _refuse_member(name, name, hint)
    resolved = Path(os.path.abspath(dest_abs / name))
    if not resolved.is_relative_to(dest_abs):
        _refuse_member(name, name, hint)
    if member.isdev():
        _refuse_member(name, f"{name} is a device", hint)
    if member.issym() or member.islnk():
        if not allow_links:
            _refuse_member(name, f"{name} is a link", hint)
        _check_tar_link(member, resolved, dest_abs, hint)


def filter_tar_members(
    members: Iterable[tarfile.TarInfo],
    dest: Path,
    allow_links: bool = False,
    hint: str | None = None,
) -> list[tarfile.TarInfo]:
    """Validate tar members against ``dest``, refusing paths or links that escape."""
    dest_abs = Path(os.path.abspath(dest))
    checked: list[tarfile.TarInfo] = []
    for member in members:
        _check_tar_member(member, dest_abs, allow_links=allow_links, hint=hint)
        checked.append(member)
    return checked


def extract_tar(
    tar: tarfile.TarFile,
    dest: Path,
    allow_links: bool = False,
    hint: str | None = None,
    members: Sequence[tarfile.TarInfo] | None = None,
) -> list[tarfile.TarInfo]:
    """Validate and extract ``tar`` into ``dest``, returning the extracted members."""
    filtered = filter_tar_members(
        tar.getmembers() if members is None else members,
        dest,
        allow_links=allow_links,
        hint=hint,
    )
    if sys.version_info >= (3, 12):
        tar.extractall(path=dest, members=filtered, filter="data")
    else:  # pragma: no cover - 3.11 has no extraction filter; members are checked above
        for member in filtered:
            tar.extract(member, path=dest)
    return filtered
