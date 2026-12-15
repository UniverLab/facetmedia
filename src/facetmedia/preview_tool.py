"""Gallery tools: packages that serve their own editor for one asset.

A capability may declare ``[capabilities.<c>.preview_tool]`` with a
``label`` and an ``accepts`` list of asset kinds or file suffixes. The
folder gallery shows one button per matching installed package on the
card, and ``POST /tool/<n>/<package>`` starts that package's ``serve``
verb for the card's asset. Facet never proxies the tool: it only starts
the runner, waits for ``/health`` and hands the tool's URL back.
"""

from __future__ import annotations

import logging
import secrets
import shutil
import socket
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from facetmedia import env, registry, runner
from facetmedia.contract import FacetError
from facetmedia.home import Home, open_checked_url
from facetmedia.preview_folder import FolderAsset
from facetmedia.registry import Package
from facetmedia.registry_types import Capability
from facetmedia.runner_tool import ToolProcess, start

__all__ = [
    "TIMEOUT",
    "RunningTool",
    "ToolStartError",
    "card_tools",
    "installed_tool_packages",
    "launch",
    "matches",
    "tools_for",
]

logger: Final[logging.Logger] = logging.getLogger("facetmedia")

#: How long a tool's ``/health`` may take to answer before the start fails.
TIMEOUT: Final[float] = 15.0

#: Seconds between two ``/health`` polls while a tool starts.
_POLL_S: Final[float] = 0.2
#: How long one ``/health`` read may take.
_HEALTH_TIMEOUT_S: Final[float] = 1.0


class ToolStartError(Exception):
    """A tool that never turned healthy: its last output lines."""

    def __init__(self, output: str) -> None:
        super().__init__("the tool did not become healthy")
        self.output = output


@dataclass(frozen=True)
class RunningTool:
    """A started tool: its URL, its runner process and its temp directory."""

    url: str
    process: ToolProcess
    temp: Path

    def stop(self) -> None:
        """Stop the runner's process group and remove its temp directory."""
        self.process.stop()
        shutil.rmtree(self.temp, ignore_errors=True)


def installed_tool_packages() -> dict[str, Package]:
    """Installed packages with at least one capability declaring a tool."""
    try:
        home = Home.from_env()
        active = registry.load_active_registry()
    except (FacetError, OSError):
        return {}
    found: dict[str, Package] = {}
    for name in sorted(active.packages):
        package = active.packages[name]
        if not env.is_installed(package, home):
            continue
        if any(cap.preview_tool is not None for cap in package.capabilities):
            found[name] = package
    return found


def matches(capability: Capability, kind: str, filename: str) -> bool:
    """Whether the capability's tool opens an asset of ``kind``/``filename``."""
    tool = capability.preview_tool
    if tool is None:
        return False
    lowered = filename.lower()
    for entry in tool.accepts:
        if entry == kind:
            return True
        if entry.startswith(".") and lowered.endswith(entry.lower()):
            return True
    return False


def tools_for(kind: str, filename: str) -> list[dict[str, str]]:
    """Every installed tool opening ``kind``/``filename``, sorted by package.

    One entry per package at most: the first capability by id whose tool
    matches. A card with no match gets an empty list.
    """
    packages = installed_tool_packages()
    tools: list[dict[str, str]] = []
    for name in sorted(packages):
        package = packages[name]
        for capability in sorted(package.capabilities, key=lambda cap: cap.id):
            tool = capability.preview_tool
            if tool is not None and matches(capability, kind, filename):
                tools.append({"package": name, "label": tool.label})
                break
    return tools


def card_tools(entries: Sequence[FolderAsset]) -> dict[str, list[dict[str, str]]]:
    """The gallery's tools, keyed by each entry's asset path.

    Keyed by asset — not by route index — so ``gallery_data`` finds them
    after it reorders the cards newest-first.
    """
    return {entry.asset: tools_for(entry.kind, entry.path.name) for entry in entries}


def launch(run_id: str, package: Package, capability: Capability, asset: Path) -> RunningTool:
    """Start the package's ``serve`` verb for ``asset`` and wait for health.

    Returns the running tool with its URL; a tool that never turns healthy
    is stopped and raises :class:`ToolStartError` with its last lines.
    """
    home = Home.from_env()
    port = _free_port()
    token = secrets.token_urlsafe(24)
    temp = home.tmp_dir / f".facet-tool-{run_id}-{package.name}-{token}"
    temp.mkdir(parents=True, exist_ok=True)
    resolved = asset if asset.is_absolute() else Path.cwd() / asset
    request = runner.make_request(
        "serve",
        capability.id,
        {"asset": str(resolved), "port": port, "token": token},
        temp,
        resolved.parent,
        runner.model_paths(package, home),
    )
    invocation = runner.Invocation(
        package,
        home,
        home.env_dir(package.name, package.version),
        temp,
        run_id,
        None,
        False,
        False,
    )
    process = _start_process(invocation, "serve", request)
    if _await_healthy(port):
        return RunningTool(f"http://127.0.0.1:{port}/?token={token}", process, temp)
    output = process.stop()
    shutil.rmtree(temp, ignore_errors=True)
    raise ToolStartError(output)


def _start_process(
    invocation: runner.Invocation, verb: str, request: Mapping[str, object]
) -> ToolProcess:
    """The process seam: starting the verb, stubbed in tests."""
    return start(invocation, verb, request)


def _free_port() -> int:
    """A port the kernel has just called free on the loopback interface."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _await_healthy(port: int) -> bool:
    """Poll the tool's ``/health`` until it answers or the timeout runs out."""
    url = f"http://127.0.0.1:{port}/health"
    deadline = time.monotonic() + TIMEOUT
    while time.monotonic() < deadline:
        if _healthy(url):
            return True
        time.sleep(_POLL_S)
    return _healthy(url)


def _healthy(url: str) -> bool:
    """True when ``url`` answers 2xx within the short health timeout."""
    try:
        with open_checked_url(url, timeout=_HEALTH_TIMEOUT_S) as response:
            status: int = response.status
            low, high = runner.HEALTHY_STATUS
            return low <= status < high
    except (OSError, ValueError):
        return False
