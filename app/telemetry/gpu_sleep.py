"""Is a graphics card asleep? Asked of the system, never of the card.

A laptop's second graphics card is switched off while nothing uses it. Reading it wakes it, once a second: on a TUF
A15 (2026-12-29) that alone took 2.96 % of the whole CPU with nvidia-smi (2.43 % with NVML) against 0.23 % at rest,
counted as "System", so the rest check failed because of the app itself.

Windows: each display device's DEVPKEY_Device_PowerData (CM_POWER_DATA, its most recent power state). Linux: the
kernel's power/runtime_status. Neither wakes the card (seen on that laptop: it stayed in D3).
"""

import glob
import os
import sys
from typing import Callable, Dict, List, Optional, Tuple

NVIDIA, AMD = 0x10DE, 0x1002
PCI_DEVICES = "/sys/bus/pci/devices"
NOTE = "asleep, not in use"
_D3 = 4                             # DEVICE_POWER_STATE: PowerDeviceD0 = 1 ... PowerDeviceD3 = 4


def reading(n: int = 0) -> Dict[str, Tuple[Optional[float], str]]:
    """A sleeping card's reading: it does nothing (load 0). The rest is not known: None, so that the processor's own
    graphics, read before it under the same keys, are not shown as this card's."""
    return {f"gpu{n}_load": (0.0, "%"), **{f"gpu{n}_{key}": (None, NOTE) for key in (
        "temperature", "sm_clock", "power", "limit_power", "limit_heat", "vram_used")}}


def _windows_states(vendor: int) -> List[bool]:
    import ctypes

    class Key(ctypes.Structure):
        _fields_ = [("a", ctypes.c_ulong), ("b", ctypes.c_ushort), ("c", ctypes.c_ushort), ("d", ctypes.c_ubyte * 8),
                    ("pid", ctypes.c_ulong)]
    power = Key(0xa45c254e, 0xdf1c, 0x4efd, (ctypes.c_ubyte * 8)(0x80, 0x20, 0x67, 0xd1, 0x46, 0xa8, 0x50, 0xe0), 32)
    cm = ctypes.WinDLL("cfgmgr32")
    display, present = "{4d36e968-e325-11ce-bfc1-08002be10318}", 0x200 | 0x100      # this class, devices present
    size = ctypes.c_ulong()
    if cm.CM_Get_Device_ID_List_SizeW(ctypes.byref(size), display, present):
        return []
    names = ctypes.create_unicode_buffer(size.value)
    if cm.CM_Get_Device_ID_ListW(display, names, size, present):
        return []
    out = []
    for name in names[:size.value].split("\0"):
        if not name.upper().startswith(f"PCI\\VEN_{vendor:04X}&"):
            continue
        node, kind = ctypes.c_ulong(), ctypes.c_ulong()
        data, length = (ctypes.c_ulong * 32)(), ctypes.c_ulong(128)
        known = not cm.CM_Locate_DevNodeW(ctypes.byref(node), name, 0) and not cm.CM_Get_DevNode_PropertyW(
            node, ctypes.byref(power), ctypes.byref(kind), data, ctypes.byref(length), 0)
        out.append(bool(known and data[1] == _D3))
    return out


def _linux_states(vendor: int, root: str = PCI_DEVICES) -> List[bool]:
    out = []
    for device in sorted(glob.glob(f"{glob.escape(root)}/*")):
        try:
            with open(os.path.join(device, "vendor"), encoding="utf-8") as f:
                if int(f.read(), 16) != vendor:
                    continue
            with open(os.path.join(device, "class"), encoding="utf-8") as f:
                if int(f.read(), 16) >> 16 != 0x03:         # display controllers only, not the card's sound part
                    continue
        except (OSError, ValueError):
            continue
        out.append(device_asleep(device))
    return out


def device_asleep(device: str, read_text: Optional[Callable[[str], str]] = None) -> bool:
    """Linux: whether the device behind this /sys folder is switched off by the kernel. Not known: no."""
    try:
        if read_text is not None:
            return read_text(f"{device}/power/runtime_status").strip() == "suspended"
        with open(f"{device}/power/runtime_status", encoding="utf-8") as f:
            return f.read().strip() == "suspended"
    except OSError:
        return False


def sleeping(vendor: int = NVIDIA) -> int:
    """How many graphics cards of this maker there are when ALL of them sleep, else 0. Not known: 0 (read them)."""
    try:
        states = _windows_states(vendor) if sys.platform == "win32" else _linux_states(vendor)
    except Exception:
        return 0
    return len(states) if states and all(states) else 0
