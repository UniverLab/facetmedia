"""The AMD server build: when it applies, its refusal, its install argv and its marker suffix.

``facetmedia.env`` keeps the server lifecycle; the AMD rules live here so that
module stays near the lab's size cap.  This module never imports
``facetmedia.env``.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from pathlib import Path
from typing import Final

import uv

from facetmedia import probes
from facetmedia.contract import FacetError
from facetmedia.home import Home, uv_env
from facetmedia.registry_types import AmdBuild, Package, Server

AMD: Final[str] = probes.AMD
MARKER_VENDOR: Final[str] = "amd"


def amd_build(package: Package) -> AmdBuild | None:
    """The package's AMD build when its chosen GPU is AMD and it declares one, else ``None``."""
    server = package.server
    if server is None or server.amd is None:
        return None
    card = probes.gpu_for(package.requirements.gpu_vendors)
    if card is None or card.vendor != AMD:
        return None
    return server.amd


def missing_build(package: Package, card_vendor: str | None) -> str | None:
    """Why ``package`` cannot be built on a card of ``card_vendor``, or ``None`` when it can.

    An AMD card needs the package's ``[engine.server.amd]``; the plan check and
    the build both ask this, so the message is the same wherever it is raised.
    """
    server = package.server
    if server is None or server.amd is not None or card_vendor != AMD:
        return None
    return f"{package.name} has no [engine.server.amd] for AMD GPUs yet"


def refuse(package: Package) -> None:
    """Raise ``machine_cannot`` when this machine's GPU has no build of the package.

    The plan check refuses such a package before any build; this is the same
    refusal for a build that is reached anyway.
    """
    server = package.server
    if server is None or server.amd is not None:
        return
    vendors = package.requirements.gpu_vendors
    card = probes.gpu_for(vendors)
    if card is None:
        message = probes.vendor_refusal(package.name, vendors, probes.gpu_vendor())
    else:
        message = missing_build(package, card.vendor)
    if message is not None:
        raise FacetError("machine_cannot", message)


def install_argv(uv_bin: str, venv_python: str, lock: str, index_url: str) -> list[str]:
    """``uv pip install`` of the lock with hash checking, plus the AMD extra index."""
    return [
        uv_bin,
        "pip",
        "install",
        "--python",
        venv_python,
        "--require-hashes",
        "--no-deps",
        "--index-strategy",
        "unsafe-best-match",
        "--extra-index-url",
        index_url,
        "-r",
        lock,
    ]


def marker(package: Package, server: Server, target: Path) -> str:
    """The completion marker: rev and requirements digest, plus the AMD build's suffix if any."""
    digest = hashlib.sha256((target / server.requirements).read_bytes()).hexdigest()
    value = f"{server.rev}\n{digest}"
    build = amd_build(package)
    if build is None:
        return value
    lock = hashlib.sha256((package.directory / build.lock).read_bytes()).hexdigest()
    return f"{value}\n{MARKER_VENDOR}\n{lock}\n{build.index_url}"


def install(
    home: Home,
    target: Path,
    package: Package,
    build: AmdBuild,
    run: Callable[[list[str], dict[str, str]], None],
) -> None:
    """Create the server venv and install the hashed AMD lock; ``run`` executes each uv argv."""
    uv_bin = uv.find_uv_bin()
    venv = target / "venv"
    run([uv_bin, "venv", "--python", package.python, str(venv)], uv_env(home))
    lock = str(package.directory / build.lock)
    run(install_argv(uv_bin, str(venv / "bin" / "python"), lock, build.index_url), uv_env(home))
