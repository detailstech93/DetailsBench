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



def _linux_batteries(root: str = PSU_ROOT, read: Callable[[str], str] = None) -> list:
    """Each battery from sysfs, in the Windows reader's shape (µWh / µAh x µV turned to mWh)."""
    def default(path):
        with open(path, encoding="ascii") as f:
            return f.read().strip()
    read = read or default

    def num(bat, name):
        try:
            return int(read(os.path.join(bat, name)))
        except (OSError, ValueError):
            return None
    out = []
    for bat in sorted(glob.glob(os.path.join(root, "BAT*"))):
        try:
            state = read(os.path.join(bat, "status"))
        except OSError:
            continue
        volts = num(bat, "voltage_min_design") or num(bat, "voltage_now")

        def energy(e, c):
            v = num(bat, e)
            if v is None and num(bat, c) is not None and volts:
                v = num(bat, c) * volts / 1e6
            return v / 1000.0 if v is not None else None
        micro = num(bat, "power_now")
        if micro is None and num(bat, "current_now") is not None and num(bat, "voltage_now") is not None:
            micro = num(bat, "current_now") * num(bat, "voltage_now") / 1e6
        watts = abs(micro) / 1e6 if micro and state == "Discharging" else None
        capacity = energy("energy_now", "charge_now")
        percent = num(bat, "capacity")
        out.append({"discharging": state == "Discharging", "charging": state == "Charging", "capacity_mwh": capacity,
                    "rate_mw": watts * 1000.0 if watts else None, "full_mwh": energy("energy_full", "charge_full"),
                    "design_mwh": energy("energy_full_design", "charge_full_design"),
                    "relative": capacity is None, "percent": percent,
                    "volts": num(bat, "voltage_now") / 1e6 if num(bat, "voltage_now") else None})
    return out


def state(platform_name: str = sys.platform, batteries: Optional[Callable[[], list]] = None) -> Optional[dict]:
    """The batteries together (plan 3.3): percent, mwh, full_mwh, design_mwh, rate_mw (drain, positive),
    discharging; None without a battery."""
    try:
        found = (batteries or (_windows_batteries if platform_name == "win32" else _linux_batteries))()
    except Exception:
        return None
    if not found:
        return None

    def total(key):
        values = [b.get(key) for b in found if not b.get("relative")]
        return sum(values) if values and all(v is not None for v in values) else None
    mwh, full = total("capacity_mwh"), total("full_mwh")
    if mwh is not None and full:
        percent = 100.0 * mwh / full
    else:
        shown = [b.get("percent") if b.get("percent") is not None else b.get("capacity_mwh") for b in found]
        percent = sum(shown) / len(shown) if all(isinstance(v, (int, float)) for v in shown) else None
    rates = [abs(b["rate_mw"]) for b in found if b.get("discharging") and b.get("rate_mw")]
    volts = [b["volts"] for b in found if b.get("volts")]
    return {"volts": round(sum(volts) / len(volts), 3) if volts else None, "percent": round(percent, 2) if percent is not None else None, "mwh": mwh, "full_mwh": full,
            "design_mwh": total("design_mwh"), "rate_mw": sum(rates) if rates else None,
            "discharging": any(b.get("discharging") for b in found)}


def flow(platform_name: str = sys.platform, batteries: Optional[Callable[[], list]] = None) -> Optional[str]:
    """"charging", "discharging", or None when no battery takes or gives power (full, or none): beside a charger the
    first two make a smart plug's watts differ from what the PC uses."""
    try:
        found = (batteries or (_windows_batteries if platform_name == "win32" else _linux_batteries))()
    except Exception:
        return None
    return next((word for word in ("charging", "discharging") if any(b.get(word) for b in found)), None)


# Windows battery class (devguid.h / batclass.h)
_GUID_BATTERY = (0x72631E54, 0x78A4, 0x11D0, (0xBC, 0xF7, 0x00, 0xAA, 0x00, 0xB7, 0xB3, 0x2A))
_IOCTL_BATTERY_QUERY_TAG = 0x294040
_IOCTL_BATTERY_QUERY_STATUS = 0x29404C
_BATTERY_DISCHARGING = 0x2
_BATTERY_CHARGING = 0x4
_UNKNOWN_RATE = -0x80000000


def _windows_watts() -> Optional[float]:
    rates = [abs(b["rate_mw"]) / 1000.0 for b in _windows_batteries()
             if b["discharging"] and b["rate_mw"] not in (None, 0)]
    return sum(rates) if rates else None


_IOCTL_BATTERY_QUERY_INFORMATION = 0x294044
_BATTERY_CAPACITY_RELATIVE = 0x40000000


def _windows_batteries() -> list:
    """Each battery: discharging, capacity_mwh, rate_mw, full_mwh, design_mwh, relative (capacity in % not mWh)."""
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

    class QUERY(ctypes.Structure):
        _fields_ = [("tag", w.ULONG), ("level", ctypes.c_int), ("at_rate", ctypes.c_long)]

    class INFO(ctypes.Structure):
        _fields_ = [("capabilities", w.ULONG), ("technology", ctypes.c_ubyte), ("reserved", ctypes.c_ubyte * 3),
                    ("chemistry", ctypes.c_ubyte * 4), ("designed", w.ULONG), ("full", w.ULONG),
                    ("alert1", w.ULONG), ("alert2", w.ULONG), ("critical_bias", w.ULONG), ("cycles", w.ULONG)]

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
        return []
    out = []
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
                info = INFO()
                query = QUERY(tag=tag.value, level=0)          # BatteryInformation
                has_info = k32.DeviceIoControl(handle, _IOCTL_BATTERY_QUERY_INFORMATION, ctypes.byref(query),
                                               ctypes.sizeof(query), ctypes.byref(info), ctypes.sizeof(info),
                                               ctypes.byref(got), None)
                out.append({"discharging": bool(status.power_state & _BATTERY_DISCHARGING),
                            "charging": bool(status.power_state & _BATTERY_CHARGING),
                            "capacity_mwh": status.capacity if status.capacity != 0xFFFFFFFF else None,
                            "rate_mw": None if status.rate == _UNKNOWN_RATE else status.rate,
                            "full_mwh": info.full if has_info and info.full else None,
                            "design_mwh": info.designed if has_info and info.designed else None,
                            "relative": bool(has_info and info.capabilities & _BATTERY_CAPACITY_RELATIVE),
                            "volts": status.voltage / 1000.0 if status.voltage not in (0, 0xFFFFFFFF) else None})
            finally:
                k32.CloseHandle(handle)
    finally:
        setup.SetupDiDestroyDeviceInfoList(devs)
    return out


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
