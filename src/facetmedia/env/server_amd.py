"""The AMD server build: when it applies, its refusal, its install argv and its marker suffix.

``facetmedia.env`` keeps the server lifecycle; the AMD rules live here so that
module stays near the lab's size cap.  This module never imports
``facetmedia.env``.
"""

from __future__ import annotations

import ctypes
import hashlib
import os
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

#: The ROCm runtime's library directory, where librocdxg.so installs.
ROCM_LIB: Final[Path] = Path("/opt/rocm/lib")
#: Microsoft's WSL library directory, where libdxcore.so lives.
WSL_LIB: Final[Path] = Path("/usr/lib/wsl/lib")
#: The WSL2 GPU device node the ROCm runtime opens.
DXG_DEVICE: Final[Path] = Path("/dev/dxg")
#: The caller's extra library directories, a colon-separated list.
ROCDXG_LIB_ENV: Final[str] = "FACET_ROCDXG_LIB"
LIBRDXG: Final[str] = "librocdxg.so"
LIBDXCORE: Final[str] = "libdxcore.so"
LIBATOMIC: Final[str] = "libatomic.so.1"
DXG_FIX: Final[str] = "update WSL (wsl --update in Windows) and the AMD driver"
ROCDXG_OWNER_FIX: Final[str] = (
    "wget https://github.com/ROCm/librocdxg/releases/download/v1.2.2/"
    "rocdxg-roct_1.2.2_amd64.deb && sudo dpkg -i rocdxg-roct_1.2.2_amd64.deb"
)
ROCDXG_NOROOT_FIX: Final[str] = (
    "unpack that .deb with dpkg -x into a folder and set FACET_ROCDXG_LIB to its opt/rocm/lib"
)
ATOMIC_OWNER_FIX: Final[str] = "sudo apt install libatomic1"
ATOMIC_NOROOT_FIX: Final[str] = (
    "apt-get download libatomic1, unpack it with dpkg -x into a folder and add its "
    "usr/lib/x86_64-linux-gnu to FACET_ROCDXG_LIB"
)
WSL_ENV: Final[dict[str, str]] = {
    "HSA_ENABLE_DXG_DETECTION": "1",
    "ROCPROFILER_REGISTER_ENABLED": "0",
}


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
        if probes.NVIDIA in vendors and probes.nvidia_unknown():
            raise FacetError("lock_busy", probes.nvidia_no_answer_msg())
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


def is_wsl_amd(package: Package) -> bool:
    """Whether the package's chosen GPU is an AMD card that WSL2 reports."""
    if AMD not in package.requirements.gpu_vendors:
        return False
    card = probes.gpu_for(package.requirements.gpu_vendors)
    return card is not None and card.vendor == AMD and card.wsl


def extra_launch(package: Package) -> tuple[str, ...]:
    """The WSL2 AMD extra launch arguments, or ``()`` on any other machine."""
    server = package.server
    if server is None or not is_wsl_amd(package):
        return ()
    return server.wsl_launch_extra


def launch_note(package: Package) -> str:
    """One line naming the extra launch arguments, or ``""`` when none apply."""
    extra = extra_launch(package)
    if not extra:
        return ""
    return "the server starts with extra arguments: " + " ".join(extra)


def lib_dirs() -> list[str]:
    """The existing library directories the WSL2 AMD runtime searches, in order.

    The caller's ``FACET_ROCDXG_LIB`` directories come first, then ``/opt/rocm/lib``
    and ``/usr/lib/wsl/lib``.
    """
    extra = [part for part in os.environ.get(ROCDXG_LIB_ENV, "").split(":") if part]
    candidates = [*extra, str(ROCM_LIB), str(WSL_LIB)]
    return [path for path in candidates if Path(path).is_dir()]


def apply_wsl_amd_env(env: dict[str, str]) -> dict[str, str]:
    """A copy of ``env`` with the WSL2 AMD variables and the library path appended to."""
    out = dict(env)
    out.update(WSL_ENV)
    existing = env.get("LD_LIBRARY_PATH") or os.environ.get("LD_LIBRARY_PATH", "")
    out["LD_LIBRARY_PATH"] = ":".join(part for part in [existing, *lib_dirs()] if part)
    return out


def _can_load(path: str) -> bool:
    """Whether the dynamic loader can open ``path`` (a soname or a full path)."""
    try:
        ctypes.CDLL(path)
    except OSError:
        return False
    return True


def _device_error(dxg: Path, dxcore: Path) -> FacetError | None:
    """The WSL2 device and Microsoft's dxcore library must exist and be readable."""
    readable = [os.access(path, os.R_OK) for path in (dxg, dxcore)]
    if all(readable):
        return None
    message = f"{dxg} or {dxcore} is missing or unreadable: {DXG_FIX}"
    return FacetError("machine_cannot", message)


def _rocdxg_found() -> bool:
    """Whether ``librocdxg.so`` (or a versioned ``librocdxg.so.*``) is in a directory.

    The .deb installs ``librocdxg.so.1``; an unversioned link may or may not sit
    beside it, so either name counts as the library being present.
    """
    for path in lib_dirs():
        directory = Path(path)
        try:
            entries = [entry for entry in directory.iterdir() if entry.is_file()]
        except OSError:
            continue
        if any(entry.name == LIBRDXG or entry.name.startswith(LIBRDXG + ".") for entry in entries):
            return True
    return False


def _rocdxg_error() -> FacetError | None:
    """librocdxg.so must be found in one of the library directories."""
    if _rocdxg_found():
        return None
    message = (
        f"{LIBRDXG} was not found in {', '.join(lib_dirs()) or 'any library directory'}. "
        f"Fix (the machine owner, once): {ROCDXG_OWNER_FIX}. "
        f"Or without root: {ROCDXG_NOROOT_FIX}."
    )
    return FacetError("machine_cannot", message)


def _atomic_error() -> FacetError | None:
    """libatomic.so.1 must load from the system or from a library directory."""
    if _can_load(LIBATOMIC):
        return None
    for path in lib_dirs():
        candidate = Path(path) / LIBATOMIC
        if candidate.is_file() and _can_load(str(candidate)):
            return None
    message = (
        f"{LIBATOMIC} cannot be loaded. Fix (the machine owner): {ATOMIC_OWNER_FIX}. "
        f"Or without root: {ATOMIC_NOROOT_FIX}."
    )
    return FacetError("machine_cannot", message)


def check_wsl_amd_libs(dxg: Path | None = None, dxcore: Path | None = None) -> FacetError | None:
    """The first missing WSL2 AMD requirement, or ``None``; the refusal names its fixes.

    Nothing is downloaded or installed here: the message only tells the user what to do.
    """
    dxg_path = dxg if dxg is not None else DXG_DEVICE
    dxcore_path = dxcore if dxcore is not None else WSL_LIB / LIBDXCORE
    for problem in (
        _device_error(dxg_path, dxcore_path),
        _rocdxg_error(),
        _atomic_error(),
    ):
        if problem is not None:
            return problem
    return None
