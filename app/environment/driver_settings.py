"""Graphics driver settings the user changed from the driver's defaults (owner's plan, phase 2.2, 2026-12-03): a forced
frame cap, VSync, low latency, an upscaler override, a present method... change scores without the test knowing.
Read only, through each maker's own library that ships with its driver (nothing downloaded, no admin), never changed:

- NVIDIA: NVAPI driver settings (DRS), nvapi64.dll. A session is created and loaded, the global profile's settings are
  listed and those not at their predefined value are kept; SaveSettings is never called. Tried on the owner's laptop
  (RTX 5090 Laptop, 2026-12-03): one changed setting, "Vulkan/OpenGL present method".

Every setting the user changed is kept, not a fixed list: a new driver's new setting is seen too.
shortcut: the global profile only; a game's own profile (NvAPI_DRS_FindApplicationByName) when games need it.
"""

import ctypes
import sys
from typing import Callable, List, Optional

NVAPI_OK = 0
SETTING_NOT_FOUND = -160
# NvAPI_QueryInterface ids from NVIDIA's public NVAPI headers (nvapi_interface.h)
INITIALIZE, CREATE_SESSION, LOAD_SETTINGS = 0x0150E828, 0x0694D52E, 0x375DBD6B
GLOBAL_PROFILE, ENUM_SETTINGS, NAME_FROM_ID, DESTROY_SESSION = 0x617BFF9F, 0xAE3039DA, 0xD61CBE6E, 0xDAD9CFF8
DWORD_TYPE, BINARY_TYPE, STRING_TYPE, WSTRING_TYPE = 0, 1, 2, 3
PAGE = 64


class _Setting(ctypes.Structure):              # NVDRS_SETTING_V1 (0x3020 bytes)
    _fields_ = [("version", ctypes.c_uint32), ("name", ctypes.c_wchar * 2048), ("id", ctypes.c_uint32),
                ("type", ctypes.c_uint32), ("location", ctypes.c_uint32), ("isCurrentPredefined", ctypes.c_uint32),
                ("isPredefinedValid", ctypes.c_uint32), ("predefined", ctypes.c_byte * 4100),
                ("current", ctypes.c_byte * 4100)]


def _value(s: _Setting) -> str:
    raw = bytes(s.current)
    if s.type == DWORD_TYPE:
        return str(int.from_bytes(raw[:4], "little"))
    if s.type == WSTRING_TYPE:
        return raw[4:].decode("utf-16-le", "replace").split("\0")[0]
    if s.type == STRING_TYPE:
        return raw[4:].split(b"\0")[0].decode("ascii", "replace")
    return "(binary)"


def nvidia_changed(dll: Optional[Callable[[], object]] = None) -> Optional[List[dict]]:
    """[{"name", "id", "value"}] of the global profile's settings not at their predefined value; [] when none; None when
    NVAPI is not there (no NVIDIA driver) or answers with an error."""
    try:
        nv = dll() if dll else ctypes.WinDLL("nvapi64.dll")
    except (OSError, AttributeError):
        return None
    query = nv.nvapi_QueryInterface
    query.restype, query.argtypes = ctypes.c_void_p, [ctypes.c_uint32]

    def fn(ident, *args):
        address = query(ident)
        if not address:
            raise OSError(f"NVAPI has no function {ident:#x}")
        return ctypes.CFUNCTYPE(ctypes.c_int, *args)(address)
    try:
        if fn(INITIALIZE)() != NVAPI_OK:
            return None
        session, profile = ctypes.c_void_p(), ctypes.c_void_p()
        if fn(CREATE_SESSION, ctypes.POINTER(ctypes.c_void_p))(ctypes.byref(session)) != NVAPI_OK:
            return None
        try:
            if fn(LOAD_SETTINGS, ctypes.c_void_p)(session) != NVAPI_OK or fn(
                    GLOBAL_PROFILE, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(
                    session, ctypes.byref(profile)) != NVAPI_OK:
                return None
            enum = fn(ENUM_SETTINGS, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32,
                      ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(_Setting))
            name_of = fn(NAME_FROM_ID, ctypes.c_uint32, ctypes.c_wchar * 2048)
            out, start = [], 0
            while True:
                page = (_Setting * PAGE)()
                for s in page:
                    s.version = ctypes.sizeof(_Setting) | (1 << 16)
                count = ctypes.c_uint32(PAGE)
                rc = enum(session, profile, start, ctypes.byref(count), page)
                if rc != NVAPI_OK:
                    break                       # past the end, or an empty profile
                for s in page[:count.value]:
                    if s.isCurrentPredefined:
                        continue
                    name = (ctypes.c_wchar * 2048)()
                    label = name.value if name_of(s.id, name) == NVAPI_OK and name.value else f"setting {s.id:#010x}"
                    out.append({"name": label, "id": f"{s.id:#010x}", "value": _value(s)})
                if count.value < PAGE:
                    break
                start += count.value
            return out
        finally:
            fn(DESTROY_SESSION, ctypes.c_void_p)(session)
    except OSError:
        return None


def changed(platform: str = sys.platform, nvidia=nvidia_changed) -> Optional[dict]:
    """{maker: [changed settings]} for the makers whose library answered; None when none did."""
    if platform != "win32":
        return None
    out = {}
    found = nvidia()
    if found is not None:
        out["NVIDIA"] = found
    return out or None


def item(found: dict) -> dict:
    """The "Driver settings changed" row: what the user changed from the defaults, maker by maker (information: a
    result with them is told apart when compared, phase 2.3)."""
    parts = [f"{maker}: " + (", ".join(f"{s['name']} = {s['value']}" for s in settings) or "none")
             for maker, settings in found.items()]
    return {"name": "Driver settings changed", "value": "; ".join(parts), "ok": True,
            "advice": "Settings forced in the graphics driver change scores; results are compared with the same ones."}
