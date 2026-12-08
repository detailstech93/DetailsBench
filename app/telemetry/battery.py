"""How fast the battery drains, in watts, while a laptop runs on it (plan 3.1, owner 2026-12-08).

- Windows: the battery driver's own status (IOCTL_BATTERY_QUERY_STATUS: Rate in mW, negative while discharging),
  through SetupAPI and DeviceIoControl, no administrator rights, the same on Intel, AMD and ARM.
- Linux: /sys/class/power_supply/BAT*: power_now (µW), else current_now (µA) x voltage_now (µV), while its status
  is Discharging.
Nothing while the charger is in: the battery then charges and its rate is not what the PC uses.
"""
import ctypes
import glob
import os
import sys
from typing import Callable, Optional, Tuple

PSU_ROOT = "/sys/class/power_supply"


def _linux_watts(root: str = PSU_ROOT, read: Callable[[str], str] = None) -> Optional[float]:
    def default(path):
        with open(path, encoding="ascii") as f:
            return f.read().strip()
    read = read or default
    total, found = 0.0, False
    for bat in sorted(glob.glob(os.path.join(root, "BAT*"))):
        try:
            if read(os.path.join(bat, "status")) != "Discharging":
                continue
            try:
                watts = int(read(os.path.join(bat, "power_now"))) / 1e6
            except (OSError, ValueError):
                watts = int(read(os.path.join(bat, "current_now"))) * int(read(os.path.join(bat, "voltage_now"))) / 1e12
        except (OSError, ValueError):
            continue
        total, found = total + abs(watts), True
    return total if found else None


# Windows battery class (devguid.h / batclass.h)
_GUID_BATTERY = (0x72631E54, 0x78A4, 0x11D0, (0xBC, 0xF7, 0x00, 0xAA, 0x00, 0xB7, 0xB3, 0x2A))
_IOCTL_BATTERY_QUERY_TAG = 0x294040
_IOCTL_BATTERY_QUERY_STATUS = 0x29404C
_BATTERY_DISCHARGING = 0x2
_UNKNOWN_RATE = -0x80000000


def _windows_watts() -> Optional[float]:
    from ctypes import wintypes as w

    class GUID(ctypes.Structure):
        _fields_ = [("a", w.DWORD), ("b", w.WORD), ("c", w.WORD), ("d", ctypes.c_ubyte * 8)]

    class IFACE(ctypes.Structure):
        _fields_ = [("cbSize", w.DWORD), ("guid", GUID), ("flags", w.DWORD), ("reserved", ctypes.c_size_t)]

    class WAIT(ctypes.Structure):
        _fields_ = [("tag", w.ULONG), ("timeout", w.ULONG), ("power_state", w.ULONG),
                    ("low", w.ULONG), ("high", w.ULONG)]

    class STATUS(ctypes.Structure):
        _fields_ = [("power_state", w.ULONG), ("capacity", w.ULONG), ("voltage", w.ULONG), ("rate", ctypes.c_long)]

    setup = ctypes.WinDLL("setupapi", use_last_error=True)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    setup.SetupDiGetClassDevsW.restype = ctypes.c_void_p
    setup.SetupDiGetClassDevsW.argtypes = [ctypes.POINTER(GUID), w.LPCWSTR, w.HWND, w.DWORD]
    setup.SetupDiEnumDeviceInterfaces.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(GUID), w.DWORD,
                                                  ctypes.POINTER(IFACE)]
    setup.SetupDiGetDeviceInterfaceDetailW.argtypes = [ctypes.c_void_p, ctypes.POINTER(IFACE), ctypes.c_void_p,
                                                       w.DWORD, ctypes.POINTER(w.DWORD), ctypes.c_void_p]
    setup.SetupDiDestroyDeviceInfoList.argtypes = [ctypes.c_void_p]
    k32.CreateFileW.restype = w.HANDLE
    k32.CreateFileW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, ctypes.c_void_p, w.DWORD, w.DWORD, w.HANDLE]
    k32.DeviceIoControl.argtypes = [w.HANDLE, w.DWORD, ctypes.c_void_p, w.DWORD, ctypes.c_void_p, w.DWORD,
                                    ctypes.POINTER(w.DWORD), ctypes.c_void_p]
    k32.CloseHandle.argtypes = [w.HANDLE]

    guid = GUID(_GUID_BATTERY[0], _GUID_BATTERY[1], _GUID_BATTERY[2], (ctypes.c_ubyte * 8)(*_GUID_BATTERY[3]))
    devs = setup.SetupDiGetClassDevsW(ctypes.byref(guid), None, None, 0x2 | 0x10)   # DIGCF_PRESENT | INTERFACE
    if not devs or devs == ctypes.c_void_p(-1).value:
        return None
    total, found = 0.0, False
    try:
        for index in range(8):
            iface = IFACE(cbSize=ctypes.sizeof(IFACE))
            if not setup.SetupDiEnumDeviceInterfaces(devs, None, ctypes.byref(guid), index, ctypes.byref(iface)):
                break
            need = w.DWORD(0)
            setup.SetupDiGetDeviceInterfaceDetailW(devs, ctypes.byref(iface), None, 0, ctypes.byref(need), None)
            buf = ctypes.create_string_buffer(need.value or 512)
            ctypes.c_uint32.from_buffer(buf).value = 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6   # cbSize
            if not setup.SetupDiGetDeviceInterfaceDetailW(devs, ctypes.byref(iface), buf, len(buf), None, None):
                continue
            path = ctypes.wstring_at(ctypes.addressof(buf) + 4)
            handle = k32.CreateFileW(path, 0xC0000000, 0x3, None, 3, 0x80, None)   # read/write, share, existing
            if not handle or handle == w.HANDLE(-1).value:
                continue
            try:
                timeout, tag, got = w.ULONG(0), w.ULONG(0), w.DWORD(0)
                if not k32.DeviceIoControl(handle, _IOCTL_BATTERY_QUERY_TAG, ctypes.byref(timeout), 4,
                                           ctypes.byref(tag), 4, ctypes.byref(got), None) or not tag.value:
                    continue
                wait, status = WAIT(tag=tag.value), STATUS()
                if not k32.DeviceIoControl(handle, _IOCTL_BATTERY_QUERY_STATUS, ctypes.byref(wait),
                                           ctypes.sizeof(wait), ctypes.byref(status), ctypes.sizeof(status),
                                           ctypes.byref(got), None):
                    continue
                if status.power_state & _BATTERY_DISCHARGING and status.rate not in (0, _UNKNOWN_RATE):
                    total, found = total + abs(status.rate) / 1000.0, True
            finally:
                k32.CloseHandle(handle)
    finally:
        setup.SetupDiDestroyDeviceInfoList(devs)
    return total if found else None


class BatterySource:
    """battery_power: the watts the battery gives while the PC runs on it; nothing on the charger or without one."""
    name = "battery"

    def __init__(self, platform_name: str = sys.platform, reader: Optional[Callable[[], Optional[float]]] = None):
        self.reader = reader or (_windows_watts if platform_name == "win32" else _linux_watts)

    def available(self) -> Tuple[bool, str]:
        return True, "battery drain while on battery"

    def read(self) -> dict:
        try:
            watts = self.reader()
        except Exception:
            return {}
        return {"battery_power": (round(watts, 2), "W")} if watts else {}
