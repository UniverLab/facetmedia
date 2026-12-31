"""The shared machine probes: RAM, disk trees, the GPU and host libraries.

``facetmedia.doctor`` re-exports these names so its callers and tests keep
working; the implementations live here because ``doctor.py`` sits at the
file-size cap.  ``facetmedia.env`` imports them through ``doctor`` — never copy them.
"""

from __future__ import annotations

import contextlib
import ctypes
import os
import re
import shutil
import subprocess
import threading
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from facetmedia import probes_wsl
from facetmedia.contract import FacetError
from facetmedia.registry_types import GPU_VENDORS, Package

NO_HOST_LIBS_HINT: Final[str] = "facet never installs host libraries"
NVIDIA_SMI_TIMEOUT_S: Final[float] = 10.0
#: After an ``nvidia-smi`` timeout, later probes wait this long before spawning it again.
NVIDIA_COOLDOWN_S: Final[float] = 60.0
NVIDIA_SMI: Final[str] = "nvidia-smi"
WSL_LIB_PATH: Final[Path] = Path("/usr/lib/wsl/lib")
WSL_SMI_NAME: Final[str] = NVIDIA_SMI
WSL_DXG_DEVICE: Final[Path] = Path("/dev/dxg")
WSL_VERSION_MARKER: Final[str] = "microsoft"
WSL_VERSION_SOURCE: Final[Path] = Path("/proc/version")
#: Index of the total-memory column in ``gpu_info()`` CSV lines.
TOTAL_COLUMN: Final[int] = 1
NVIDIA: Final[str] = "nvidia"
AMD: Final[str] = "amd"
#: The kernel's DRM class; each ``card<N>`` holds a ``device`` link to the PCI device.
SYSFS_ROOT: Final[Path] = Path("/sys/class/drm")
PCI_IDS_PATHS: Final[tuple[Path, ...]] = (
    Path("/usr/share/hwdata/pci.ids"),
    Path("/usr/share/misc/pci.ids"),
)
CARD_RE: Final[re.Pattern[str]] = re.compile(r"^card[0-9]+$")
AMD_VENDOR_ID: Final[str] = "0x1002"
AMD_PCI_VENDOR: Final[str] = "1002"
#: Below this an AMD part is integrated graphics and is never a GPU for facet.
AMD_MIN_BYTES: Final[int] = 4 * 2**30
MIB_BYTES: Final[int] = 1024 * 1024
#: A card satisfies ``vram_gb`` at this share of the nominal size (see ``vram_fits``).
VRAM_TOLERANCE: Final[float] = 0.97


@dataclass(frozen=True)
class Gpu:
    """One GPU the probes found: its vendor, name and memory in MiB."""

    vendor: str
    name: str
    total_mib: int
    used_mib: int
    #: True when the card came from the WSL2 display-adapter route, not sysfs.
    wsl: bool = False

    @property
    def free_mib(self) -> int:
        """Memory not in use, never negative."""
        return max(self.total_mib - self.used_mib, 0)

    def line(self) -> str:
        """The ``name, total MiB, used MiB`` shape ``gpu_info()`` reports."""
        name = self.name.replace(",", ";")
        if self.wsl:
            name = f"{name} (WSL2)"
        return f"{name}, {self.total_mib} MiB, {self.used_mib} MiB"


def mem_total_gb() -> float | None:
    """Total RAM from ``/proc/meminfo`` in GB, or ``None`` when unreadable."""
    return _meminfo_gb("MemTotal")


def mem_available_gb() -> float | None:
    """Available RAM from ``/proc/meminfo`` in GB, or ``None`` when unknown."""
    return _meminfo_gb("MemAvailable")


def _meminfo_gb(key: str) -> float | None:
    try:
        text = Path("/proc/meminfo").read_text(encoding="utf-8")
    except OSError:
        return None
    for line in text.splitlines():
        name, _, rest = line.partition(":")
        if name != key:
            continue
        try:
            return int(rest.split()[0]) / (1024 * 1024)
        except (IndexError, ValueError):
            return None
    return None


def tree_bytes(path: Path) -> int:
    """Bytes used by the files under ``path``; 0 when it does not exist."""
    if not path.exists():
        return 0
    total = 0
    for entry in path.rglob("*"):
        try:
            if entry.is_file():
                total += entry.stat().st_size
        except OSError:
            continue
    return total


def _wsl_detected() -> bool:
    """True when running under WSL: ``/dev/dxg`` exists or version mentions it."""
    try:
        if WSL_DXG_DEVICE.exists():
            return True
        text = WSL_VERSION_SOURCE.read_text(encoding="utf-8")
    except OSError:
        return False
    return WSL_VERSION_MARKER in text.lower()


def _resolve_smi() -> str | None:
    """Path to ``nvidia-smi``: PATH first, then the WSL2 driver path."""
    found = shutil.which(NVIDIA_SMI)
    if found:
        return found
    candidate = WSL_LIB_PATH / WSL_SMI_NAME
    if _wsl_detected() and os.access(candidate, os.X_OK):
        return str(candidate)
    return None


def gpu_info() -> str | None:
    """The machine's GPU in ``name, total MiB, used MiB`` lines, or ``None``.

    NVIDIA lines come from ``nvidia-smi`` exactly as before.  The chosen GPU
    is the one with the most memory, NVIDIA first on a tie; when that is an
    AMD card its single line is returned instead.
    """
    text = _nvidia_text()
    chosen = pick(_gpus_from(text), GPU_VENDORS)
    if chosen is None or chosen.vendor == NVIDIA:
        return text
    return chosen.line()


def gpus() -> list[Gpu]:
    """Every GPU the probes can see: NVIDIA first, then AMD in card order."""
    return _gpus_from(_nvidia_text())


def gpu_for(vendors: tuple[str, ...]) -> Gpu | None:
    """The largest GPU among ``vendors``, NVIDIA first on a tie, or ``None``."""
    return pick(gpus(), vendors)


def gpu_vendor() -> str | None:
    """The vendor of the machine's chosen GPU, or ``None`` when there is none."""
    chosen = pick(gpus(), GPU_VENDORS)
    return None if chosen is None else chosen.vendor


def pick(found: Sequence[Gpu], vendors: tuple[str, ...]) -> Gpu | None:
    """The GPU with the most total memory among ``vendors``; NVIDIA wins a tie."""
    eligible = [gpu for gpu in found if gpu.vendor in vendors]
    if not eligible:
        return None
    return max(eligible, key=lambda gpu: (gpu.total_mib, gpu.vendor == NVIDIA))


def vendor_refusal(name: str, vendors: tuple[str, ...], machine_vendor: str | None) -> str | None:
    """Why ``name`` cannot run on this machine's GPU, or ``None`` when it can."""
    if machine_vendor is None or machine_vendor in vendors:
        return None
    supports = ", ".join(vendors)
    return f"{name} does not support {machine_vendor.upper()} GPUs yet (it supports: {supports})"


def _gpus_from(nvidia_text: str | None) -> list[Gpu]:
    return [*_nvidia_gpus(nvidia_text), *_amd_gpus()]


def _nvidia_gpus(text: str | None) -> list[Gpu]:
    found: list[Gpu] = []
    for line in (text or "").splitlines():
        fields = [field.strip() for field in line.split(",")]
        if len(fields) < TOTAL_COLUMN + 2:
            continue
        try:
            total = int(fields[TOTAL_COLUMN].split()[0])
            used = int(fields[TOTAL_COLUMN + 1].split()[0])
        except (IndexError, ValueError):
            continue
        found.append(Gpu(NVIDIA, fields[0], total, used))
    return found


def _amd_gpus() -> list[Gpu]:
    try:
        entries = sorted(SYSFS_ROOT.iterdir())
    except OSError:
        entries = []
    found: list[Gpu] = []
    for entry in entries:
        if CARD_RE.match(entry.name) is None:
            continue
        card = _amd_card(entry / "device")
        if card is not None:
            found.append(card)
    if not found and probes_wsl.is_wsl2():
        found.extend(_wsl_amd_gpus())
    return found


def _wsl_amd_gpus() -> list[Gpu]:
    """The discrete AMD display adapters WSL2 reports, or ``[]``.

    Neither route reports used memory, so ``used_mib`` is 0; the card is
    still reported either way.
    """
    found: list[Gpu] = []
    for adapter in probes_wsl.adapters():
        if adapter.vendor != int(AMD_VENDOR_ID, 16):
            continue
        if adapter.mem_bytes < AMD_MIN_BYTES:
            continue
        found.append(Gpu(AMD, adapter.name, adapter.mem_bytes // MIB_BYTES, 0, wsl=True))
    return found


def _amd_card(device: Path) -> Gpu | None:
    """The amdgpu card at ``device``, or ``None`` when it is not a discrete AMD GPU."""
    if _read_text(device / "vendor") != AMD_VENDOR_ID:
        return None
    total = _read_int(device / "mem_info_vram_total")
    if total is None or total < AMD_MIN_BYTES:
        return None
    used = _read_int(device / "mem_info_vram_used") or 0
    return Gpu(AMD, _amd_name(device), total // MIB_BYTES, used // MIB_BYTES)


def _amd_name(device: Path) -> str:
    product = _read_text(device / "product_name")
    if product:
        return product
    device_id = (_read_text(device / "device") or "").lower().removeprefix("0x")
    marketing = _pci_name(device_id) if device_id else None
    return marketing or f"AMD GPU 0x{device_id}"


def _pci_name(device_id: str) -> str | None:
    """The marketing name of an AMD device id from the first installed pci.ids."""
    for path in PCI_IDS_PATHS:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        return _pci_lookup(text, device_id)
    return None


def _pci_lookup(text: str, device_id: str) -> str | None:
    in_amd = False
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        if not line.startswith("\t"):
            in_amd = line.startswith(f"{AMD_PCI_VENDOR}  ")
            continue
        if in_amd and not line.startswith("\t\t"):
            ident, _, name = line.strip().partition("  ")
            if ident == device_id:
                return name.strip() or None
    return None


def _read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return None


def _read_int(path: Path) -> int | None:
    text = _read_text(path)
    if text is None:
        return None
    try:
        return int(text)
    except ValueError:
        return None


def _now() -> float:
    """The monotonic clock the ``nvidia-smi`` cool-down reads; tests replace it."""
    return time.monotonic()


@dataclass
class _NvidiaState:
    """What the probe keeps between calls: timeout, in-flight flag and last good reading."""

    last_timeout: float | None = None
    in_flight: bool = False
    last_good: str | None = None
    last_failed: bool = False


_NVIDIA_STATE = _NvidiaState()
#: Held only to read or set ``_NVIDIA_STATE``, never while a child is spawned or awaited.
_NVIDIA_LOCK = threading.Lock()


def nvidia_unanswered() -> bool:
    """True while an ``nvidia-smi`` probe is running or its last timeout is still cooling down."""
    with _NVIDIA_LOCK:
        return _NVIDIA_STATE.in_flight or _cooling_down()


def nvidia_unknown() -> bool:
    """True when ``nvidia-smi`` did not answer and no earlier good reading is cached."""
    with _NVIDIA_LOCK:
        return (_NVIDIA_STATE.in_flight or _cooling_down() or _NVIDIA_STATE.last_failed) and (
            _NVIDIA_STATE.last_good is None
        )


def nvidia_no_answer_msg() -> str:
    """The message for a GPU that ``nvidia-smi`` has not answered for yet, not a missing GPU."""
    return (
        "could not read the GPU now, try again: "
        "nvidia-smi gave no usable answer yet (a probe is running or it did not answer "
        f"within {NVIDIA_SMI_TIMEOUT_S:g} seconds; facet asks again after "
        f"{NVIDIA_COOLDOWN_S:g} seconds)"
    )


def gpu_label(info: str | None) -> str:
    """Display text for a GPU reading: the line, the unknown message, or ``none``."""
    if info is not None:
        return info
    return nvidia_no_answer_msg() if nvidia_unknown() else "none"


def no_gpu_failure(name: str) -> tuple[FacetError, str]:
    """The ``(error, fix)`` pair for a package that needs a GPU when none was read."""
    if nvidia_unknown():
        # ``lock_busy``: the existing retryable code, never a missing GPU.
        error = FacetError("lock_busy", nvidia_no_answer_msg(), details={"gpu": "unknown"})
        return error, "try again once nvidia-smi responds"
    error = FacetError(
        "machine_cannot",
        f"{name} needs a GPU but nvidia-smi reports none",
        details={"gpu": "none"},
    )
    return error, f"{name} needs an NVIDIA GPU with drivers"


def _cooling_down() -> bool:
    """Whether the last timeout is under ``NVIDIA_COOLDOWN_S`` old; the caller holds the lock."""
    last = _NVIDIA_STATE.last_timeout
    return last is not None and _now() - last < NVIDIA_COOLDOWN_S


def _nvidia_text() -> str | None:
    """The raw ``nvidia-smi`` CSV, or ``None`` when there is none.

    Falls back to the WSL2 driver path (``/usr/lib/wsl/lib/nvidia-smi``)
    when ``nvidia-smi`` is not on PATH.  During the cool-down after a timeout,
    and while another thread's probe is running, returns the last good reading
    without spawning.
    """
    resolved = _resolve_smi()
    if resolved is None:
        return None
    ok, cached = _claim_attempt()
    if not ok:
        return cached
    try:
        return _run_smi(resolved)
    finally:
        _release_attempt()


def _claim_attempt() -> tuple[bool, str | None]:
    """Mark a probe as running when none is and the cool-down is over."""
    with _NVIDIA_LOCK:
        if _NVIDIA_STATE.in_flight or _cooling_down():
            return False, _NVIDIA_STATE.last_good
        _NVIDIA_STATE.in_flight = True
        return True, None


def _release_attempt() -> None:
    with _NVIDIA_LOCK:
        _NVIDIA_STATE.in_flight = False


def _record_timeout() -> str | None:
    with _NVIDIA_LOCK:
        _NVIDIA_STATE.last_timeout = _now()
        _NVIDIA_STATE.last_failed = False
        return _NVIDIA_STATE.last_good


def _record_answer(text: str | None) -> None:
    with _NVIDIA_LOCK:
        _NVIDIA_STATE.last_timeout = None
        _NVIDIA_STATE.last_good = text
        _NVIDIA_STATE.last_failed = False


def _record_failed_exit() -> None:
    """Remember an unsuccessful invocation as unreadable, not as an absent GPU."""
    with _NVIDIA_LOCK:
        _NVIDIA_STATE.last_failed = True


def _run_smi(resolved: str) -> str | None:
    """Run ``nvidia-smi`` at ``resolved``, never waiting past its timeout."""
    try:
        process = subprocess.Popen(
            [resolved, "--query-gpu=name,memory.total,memory.used", "--format=csv,noheader"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
    except OSError:
        return None
    try:
        stdout, _ = process.communicate(timeout=NVIDIA_SMI_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        _abandon(process)
        return _record_timeout()
    if process.returncode != 0:
        _record_failed_exit()
        return None
    text = (stdout or "").strip() or None
    _record_answer(text)
    return text


def _abandon(process: subprocess.Popen[str]) -> None:
    """Kill a hung probe; never wait for the child.

    A child in uninterruptible sleep never exits, so ``wait()`` would block
    forever: the parent kills it, closes its own pipe and walks away.
    """
    with contextlib.suppress(OSError):
        process.kill()
    if process.stdout is not None:
        with contextlib.suppress(OSError):
            process.stdout.close()


def total_mib(info: str | None) -> int | None:
    """Largest GPU total memory in MiB from a ``gpu_info()`` string.

    Parses the second CSV field of each line (``name, total MiB, used MiB``)
    and returns the largest total; ``None`` when ``info`` is missing or no
    line parses.
    """
    if not info:
        return None
    totals: list[int] = []
    for line in info.splitlines():
        fields = line.split(",")
        if len(fields) <= TOTAL_COLUMN:
            continue
        try:
            totals.append(int(fields[TOTAL_COLUMN].split()[0]))
        except (IndexError, ValueError):
            continue
    return max(totals) if totals else None


def free_mib(info: str | None) -> int | None:
    """Free GPU memory in MiB from a ``gpu_info()`` string.

    Parses the ``name, total MiB, used MiB`` lines and returns the free
    memory (``total - used``, never negative) of the card with the largest
    total, pairing with :func:`total_mib`; ``None`` when ``info`` is missing
    or no line parses.
    """
    if not info:
        return None
    best: tuple[int, int] | None = None
    for line in info.splitlines():
        fields = line.split(",")
        if len(fields) <= TOTAL_COLUMN + 1:
            continue
        try:
            total = int(fields[TOTAL_COLUMN].split()[0])
            used = int(fields[TOTAL_COLUMN + 1].split()[0])
        except (IndexError, ValueError):
            continue
        free = max(total - used, 0)
        if best is None or total > best[0] or (total == best[0] and free > best[1]):
            best = (total, free)
    return best[1] if best is not None else None


def gpu_total_mib() -> int | None:
    """Largest GPU total memory in MiB, or ``None`` when there is no GPU."""
    return total_mib(gpu_info())


def vram_fits(reported_mib: int | None, needs_gb: float) -> bool:
    """Whether a card's reported total satisfies a package's ``vram_gb``.

    ``vram_gb`` is the card's commercial size, not a GiB count: a 24 GB card
    reports about 24560 MiB, so the card passes at ``VRAM_TOLERANCE`` of the
    nominal size. ``needs_gb <= 0`` always passes.
    """
    if needs_gb <= 0:
        return True
    if reported_mib is None or reported_mib <= 0:
        return False
    return reported_mib >= needs_gb * 1024 * VRAM_TOLERANCE


def host_lib_error(package: Package) -> FacetError | None:
    """The first soname that does not load, or ``None`` when all load."""
    for soname in package.requirements.host_libs:
        try:
            ctypes.CDLL(soname)
        except OSError as exc:
            return FacetError(
                "machine_cannot",
                f"cannot load {soname}: {exc}; {NO_HOST_LIBS_HINT}",
                hint=package.requirements.host_hint or None,
                details={"soname": soname},
            )
    return None
