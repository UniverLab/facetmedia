"""Display-adapter probes for AMD GPUs under WSL2.

The sysfs scan in :mod:`facetmedia.probes` cannot see an AMD GPU under WSL2:
the card is reached through ``/dev/dxg`` and sysfs has no ``amdgpu`` entry.
This module lists the machine's display adapters through Microsoft's own
user-mode library instead, with no Windows program, root or WSL
interoperability involved. It never imports :mod:`facetmedia.probes`
(``probes`` imports this module, so that would be a cycle).
"""

from __future__ import annotations

import contextlib
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

#: The WSL2 GPU paravirtual device; its presence means GPU support is on.
DXG_PATH: Final[Path] = Path("/dev/dxg")
#: Kernel release: under WSL2 it mentions Microsoft (or WSL2).
VERSION_PATH: Final[Path] = Path("/proc/version")
#: Microsoft's user-mode DXCore library, present in every WSL2 with GPU support.
DXCORE_LIB: Final[str] = "/usr/lib/wsl/lib/libdxcore.so"
#: The Windows display-adapter class key the registry route reads.
CLASS_KEY: Final[str] = (
    r"HKLM\SYSTEM\ControlSet001\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
)
#: Windows' registry tool; runs only when WSL interoperability is available.
REG_EXE: Final[str] = r"/mnt/c/Windows/System32/reg.exe"
#: A driver call can hang like ``nvidia-smi`` did: never wait past this.
TIMEOUT_S: Final[float] = 2.0
#: After a route fails, later probes skip it for this long; never permanent.
COOLDOWN_S: Final[float] = 60.0
#: Only this vendor is ever reported; integrated parts are filtered by size later.
AMD_VENDOR: Final[int] = 0x1002

#: The child program route A runs: DXCore through ctypes on the library at
#: ``sys.argv[1]``, printing one ``vendor_hex<TAB>bytes<TAB>description`` line
#: per D3D12-core-compute adapter. IIDs and the attribute GUID come from
#: ``dxcore_interface.h``; the property numbers from ``DXCoreAdapterProperty``.
CHILD_SRC: Final[str] = """\
import ctypes
import sys


def _guid(data1, data2, data3, *data4):
    class _Guid(ctypes.Structure):
        _fields_ = (
            ("part1", ctypes.c_uint32),
            ("part2", ctypes.c_uint16),
            ("part3", ctypes.c_uint16),
            ("part4", ctypes.c_uint8 * 8),
        )

    return _Guid(data1, data2, data3, (ctypes.c_uint8 * 8)(*data4))


_IID_FACTORY = _guid(0x78EE5945, 0xC36E, 0x4B13, 0xA6, 0x69, 0x00, 0x5D, 0xD1, 0x1C, 0x0F, 0x06)
_IID_LIST = _guid(0x526C7776, 0x40E9, 0x459B, 0xB7, 0x11, 0xF3, 0x2A, 0xD7, 0x6D, 0xFC, 0x28)
_IID_ADAPTER = _guid(0xF0DB4C7F, 0xFE5A, 0x42A2, 0xBD, 0x62, 0xF2, 0xA6, 0xCF, 0x6F, 0xC8, 0x3E)
_ATTR_COMPUTE = _guid(0x248E2800, 0xA793, 0x4724, 0xAB, 0xAA, 0x23, 0xA6, 0xDE, 0x1B, 0xE0, 0x90)
_PROP_DESCRIPTION = 2
_PROP_HARDWARE_ID = 3
_PROP_DEDICATED_MEMORY = 7


def _methods(pointer):
    table = ctypes.cast(
        ctypes.cast(pointer, ctypes.POINTER(ctypes.c_void_p)).contents,
        ctypes.POINTER(ctypes.c_void_p * 16),
    ).contents
    return table


def _release(table, pointer):
    release = ctypes.CFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(table[2])
    release(pointer)


def _describe(adapter):
    table = _methods(adapter)
    get_property = ctypes.CFUNCTYPE(
        ctypes.c_int32, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_size_t, ctypes.c_void_p
    )(table[6])
    get_size = ctypes.CFUNCTYPE(
        ctypes.c_int32, ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_size_t)
    )(table[7])
    hardware = (ctypes.c_uint32 * 4)()
    if get_property(adapter, _PROP_HARDWARE_ID, ctypes.sizeof(hardware), hardware) < 0:
        return None
    memory = ctypes.c_uint64(0)
    mem_size = ctypes.sizeof(memory)
    if get_property(adapter, _PROP_DEDICATED_MEMORY, mem_size, ctypes.byref(memory)) < 0:
        return None
    size = ctypes.c_size_t(0)
    description = ""
    if get_size(adapter, _PROP_DESCRIPTION, ctypes.byref(size)) >= 0 and 0 < size.value < 1 << 20:
        buffer = ctypes.create_string_buffer(size.value)
        if get_property(adapter, _PROP_DESCRIPTION, size.value, buffer) >= 0:
            description = buffer.value.decode("utf-8", "replace")
    clean = description.replace("\\t", " ").replace("\\r", " ").replace("\\n", " ").strip()
    return (hardware[0], memory.value, clean)


def _dump(adapter_list):
    table = _methods(adapter_list)
    count = ctypes.CFUNCTYPE(ctypes.c_uint32, ctypes.c_void_p)(table[4])(adapter_list)
    get = ctypes.CFUNCTYPE(
        ctypes.c_int32, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_void_p
    )(table[3])
    for index in range(count):
        adapter = ctypes.c_void_p()
        if get(adapter_list, index, ctypes.byref(_IID_ADAPTER), ctypes.byref(adapter)) < 0:
            continue
        if not adapter.value:
            continue
        try:
            found = _describe(adapter.value)
        finally:
            _release(_methods(adapter.value), adapter.value)
        if found is not None:
            print(f"{found[0]:04x}\\t{found[1]}\\t{found[2]}")


def main():
    try:
        library = ctypes.CDLL(sys.argv[1])
    except (OSError, IndexError):
        return 1
    library.DXCoreCreateAdapterFactory.argtypes = (
        ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))
    library.DXCoreCreateAdapterFactory.restype = ctypes.c_int32
    factory = ctypes.c_void_p()
    if library.DXCoreCreateAdapterFactory(ctypes.byref(_IID_FACTORY), ctypes.byref(factory)) < 0:
        return 1
    if not factory.value:
        return 1
    try:
        table = _methods(factory.value)
        create = ctypes.CFUNCTYPE(
            ctypes.c_int32, ctypes.c_void_p, ctypes.c_uint32,
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
        )(table[3])
        adapter_list = ctypes.c_void_p()
        if create(factory.value, 1, ctypes.byref(_ATTR_COMPUTE),
                  ctypes.byref(_IID_LIST), ctypes.byref(adapter_list)) < 0:
            return 1
        if not adapter_list.value:
            return 1
        try:
            _dump(adapter_list.value)
        finally:
            _release(_methods(adapter_list.value), adapter_list.value)
    finally:
        _release(_methods(factory.value), factory.value)
    return 0


sys.exit(main())
"""


@dataclass(frozen=True)
class WslAdapter:
    """One display adapter WSL2 reports: its name, PCI vendor and bytes."""

    name: str
    vendor: int
    mem_bytes: int


@dataclass
class _RouteState:
    """What a route keeps between probes: when it last failed, if ever."""

    last_failure: float | None = None


#: Route A's memory: while its last failure is recent, probes skip the child.
_DXCORE_STATE = _RouteState()
#: Route B's memory: while its last failure is recent, probes skip ``reg.exe``.
_REG_STATE = _RouteState()


def _now() -> float:
    """The monotonic clock the route cool-downs read; tests replace it."""
    return time.monotonic()


def is_wsl2() -> bool:
    """True when the kernel release names Microsoft/WSL2 and ``/dev/dxg`` exists."""
    if not DXG_PATH.exists():
        return False
    try:
        text = VERSION_PATH.read_text(encoding="utf-8")
    except OSError:
        return False
    lowered = text.lower()
    return "microsoft" in lowered or "wsl2" in lowered


def child_command() -> list[str]:
    """The argv route A runs; the library path rides along for tests to swap."""
    return [sys.executable, "-I", "-c", CHILD_SRC, DXCORE_LIB]


def reg_command() -> list[str]:
    """The argv route B runs; tests swap it for a stub script."""
    return [REG_EXE, "query", CLASS_KEY, "/s"]


def adapters() -> list[WslAdapter]:
    """Every display adapter WSL2 reports, or ``[]`` outside WSL2 or on failure."""
    if not is_wsl2():
        return []
    found = _dxcore_adapters()
    if found:
        return found
    return _registry_adapters()


def _in_cooldown(last: float | None) -> bool:
    """Whether ``last`` failure is still inside its cool-down window."""
    return last is not None and _now() - last < COOLDOWN_S


def _dxcore_adapters() -> list[WslAdapter]:
    """Route A: the DXCore child; any failure means no card by this route."""
    raw = _route_output(child_command, _DXCORE_STATE)
    if raw is None:
        return []
    found = _parse_dxcore(raw)
    if not found:
        _DXCORE_STATE.last_failure = _now()
        return []
    _DXCORE_STATE.last_failure = None
    return found


def _registry_adapters() -> list[WslAdapter]:
    """Route B: the Windows display-adapter class key; only runs when A is empty."""
    raw = _route_output(reg_command, _REG_STATE)
    if raw is None:
        return []
    found = _parse_registry(_decode_reg(raw))
    if not found:
        _REG_STATE.last_failure = _now()
        return []
    _REG_STATE.last_failure = None
    return found


def _route_output(make_command: Callable[[], list[str]], state: _RouteState) -> bytes | None:
    """One route child's stdout, or ``None`` when the route failed.

    A timeout kills the child without ever waiting on it; every failure
    (spawn error, hang, broken pipe, non-zero exit) records the cool-down
    and means "no card by this route", never an exception. The command is
    only built when the route is not cooling down.
    """
    if _in_cooldown(state.last_failure):
        return None
    try:
        process = subprocess.Popen(
            make_command(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
        )
    except OSError:
        state.last_failure = _now()
        return None
    try:
        stdout, _ = process.communicate(timeout=TIMEOUT_S)
    except (subprocess.TimeoutExpired, OSError):
        _abandon(process)
        state.last_failure = _now()
        return None
    if process.returncode != 0:
        state.last_failure = _now()
        return None
    return stdout or b""


def _abandon(process: subprocess.Popen[bytes]) -> None:
    """Kill a hung probe; never wait for the child.

    A child in uninterruptible sleep never exits, so ``wait()`` would block
    forever: the parent kills it, closes its own pipe and walks away.
    """
    with contextlib.suppress(OSError):
        process.kill()
    if process.stdout is not None:
        with contextlib.suppress(OSError):
            process.stdout.close()


def _parse_dxcore(raw: bytes) -> list[WslAdapter]:
    """The child output lines that carry a vendor, bytes and a name."""
    found: list[WslAdapter] = []
    for line in raw.decode("utf-8", errors="replace").splitlines():
        adapter = _parse_dxcore_line(line)
        if adapter is not None:
            found.append(adapter)
    return found


def _parse_dxcore_line(line: str) -> WslAdapter | None:
    """One ``vendor_hex<TAB>bytes<TAB>description`` line, or ``None``."""
    vendor_text, first, rest = line.partition("\t")
    memory_text, second, name = rest.partition("\t")
    if not first or not second:
        return None
    try:
        vendor = int(vendor_text, 16)
        memory = int(memory_text)
    except ValueError:
        return None
    if not name.strip() or memory <= 0:
        return None
    return WslAdapter(name.strip(), vendor, memory)


def _decode_reg(raw: bytes) -> str:
    """``reg.exe`` output: UTF-16 when it carries NUL bytes, UTF-8 otherwise."""
    if b"\x00" in raw:
        return raw.decode("utf-16-le", errors="replace")
    return raw.decode("utf-8", errors="replace")


def _parse_registry(text: str) -> list[WslAdapter]:
    """The AMD display adapters in a ``reg.exe query ... /s`` listing."""
    blocks: list[list[str]] = []
    for line in text.splitlines():
        if line.startswith("HKEY_"):
            blocks.append([])
        if blocks:
            blocks[-1].append(line)
    found: list[WslAdapter] = []
    for block in blocks:
        adapter = _parse_registry_block(block)
        if adapter is not None:
            found.append(adapter)
    return found


def _parse_registry_block(lines: list[str]) -> WslAdapter | None:
    """One ``NNNN`` subkey: AMD provider plus description and memory, or ``None``."""
    provider: str | None = None
    description: str | None = None
    memory: int | None = None
    for line in lines:
        try:
            key, kind, value = line.split(None, 2)
        except ValueError:
            continue
        if key == "ProviderName" and kind == "REG_SZ":
            provider = value
        elif key == "DriverDesc" and kind == "REG_SZ":
            description = value
        elif key == "HardwareInformation.qwMemorySize" and kind == "REG_QWORD":
            try:
                memory = int(value, 16)
            except ValueError:
                memory = None
    if provider is None or "advanced micro devices" not in provider.lower():
        return None
    if not description or memory is None or memory <= 0:
        return None
    return WslAdapter(description.strip(), AMD_VENDOR, memory)
