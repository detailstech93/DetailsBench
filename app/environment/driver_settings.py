"""Graphics driver settings the user changed from the driver's defaults (owner's plan, phase 2.2, 2026-12-03): a forced
frame cap, VSync, low latency, an upscaler override, a present method... change scores without the test knowing.
Read only, through each maker's own library that ships with its driver (nothing downloaded, no admin), never changed:

- NVIDIA: NVAPI driver settings (DRS), nvapi64.dll. A session is created and loaded, the global profile's settings are
  listed and those not at their predefined value are kept; SaveSettings is never called. Tried on the owner's laptop
  (RTX 5090 Laptop, 2026-12-03): one changed setting, "Vulkan/OpenGL present method".

- Intel: the Intel Graphics Control Library (ControlLib.dll, IGCL). Each 3D feature the driver lists is read for the
  whole adapter (no game name) and kept when it is not the feature's default; "data not found" = never set = default.
  bSet is always False. Owner's laptop (Intel Graphics, 2026-12-03): 9 features, all at their defaults.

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


# IGCL (igcl_api.h, MIT): ctl_3d_feature_t names, value types, and the result for a feature never set
INTEL_FEATURES = {0: "Frame pacing", 1: "Endurance Gaming", 2: "Frame limit", 3: "Anisotropic filtering", 4: "CMAA",
                  5: "Texture filtering quality", 6: "Adaptive tessellation", 7: "Sharpening", 8: "MSAA",
                  9: "Flip mode (VSync)", 10: "Adaptive Sync Plus", 13: "Emulated 64-bit atomics",
                  14: "VRR in a window", 15: "Global or per game", 16: "Low latency", 17: "Frame generation",
                  18: "Prebuilt shader download", 20: "Frame generation control"}
BOOL, FLOAT, INT32, UINT32, ENUM, CUSTOM = range(6)
CTL_DATA_NOT_FOUND = 0x40000014


def _intel_types():
    c = ctypes

    def st(*fields):
        return type("S", (c.Structure,), {"_fields_": list(fields)})

    def un(*fields):
        return type("U", (c.Union,), {"_fields_": list(fields)})
    rng = {t: st(("min", t), ("max", t), ("step", t), ("default", t)) for t in (c.c_float, c.c_int32, c.c_uint32)}
    info = un(("B", st(("default", c.c_bool))), ("F", st(("enable", c.c_bool), ("range", rng[c.c_float]))),
              ("I", st(("enable", c.c_bool), ("range", rng[c.c_int32]))),
              ("E", st(("supported", c.c_uint64), ("default", c.c_uint32))),
              ("U", st(("enable", c.c_bool), ("range", rng[c.c_uint32]))))
    prop = un(("B", st(("enable", c.c_bool))), ("F", st(("enable", c.c_bool), ("value", c.c_float))),
              ("I", st(("enable", c.c_bool), ("value", c.c_int32))), ("E", st(("value", c.c_uint32))),
              ("U", st(("enable", c.c_bool), ("value", c.c_uint32))))
    details = st(("feature", c.c_int32), ("type", c.c_int32), ("info", info), ("custom_size", c.c_int32),
                 ("custom", c.c_void_p), ("per_app", c.c_bool), ("conflicts", c.c_int64), ("misc", c.c_int16),
                 ("r0", c.c_int16), ("r1", c.c_int16), ("r2", c.c_int16))
    caps = st(("Size", c.c_uint32), ("Version", c.c_uint8), ("count", c.c_uint32), ("details", c.POINTER(details)))
    getset = st(("Size", c.c_uint32), ("Version", c.c_uint8), ("feature", c.c_int32), ("app", c.c_char_p),
                ("app_length", c.c_int8), ("set", c.c_bool), ("type", c.c_int32), ("value", prop),
                ("custom_size", c.c_int32), ("custom", c.c_void_p))
    uid = st(("d1", c.c_uint32), ("d2", c.c_uint16), ("d3", c.c_uint16), ("d4", c.c_uint8 * 8))
    init = st(("Size", c.c_uint32), ("Version", c.c_uint8), ("app_version", c.c_uint32), ("flags", c.c_uint32),
              ("supported", c.c_uint32), ("uid", uid))
    return details, caps, getset, init


def _intel_value(kind: int, value, info):
    """(now, default) as short texts for one feature's value and its details' default."""
    if kind == BOOL:
        return ("on" if value.B.enable else "off"), ("on" if info.B.default else "off")
    if kind == ENUM:
        return str(value.E.value), str(info.E.default)
    part = {FLOAT: "F", INT32: "I", UINT32: "U"}[kind]
    v, i = getattr(value, part), getattr(info, part)
    now = f"{v.value:g}" if v.enable else "off"
    return now, (f"{i.range.default:g}" if i.enable else "off")


def intel_changed(dll: Optional[Callable[[], object]] = None) -> Optional[List[dict]]:
    """[{"name", "id", "value", "default"}] of the Intel driver's 3D features not at their default, for the whole
    adapter; [] when none; None when IGCL is not there or answers with an error."""
    try:
        lib = dll() if dll else ctypes.CDLL("ControlLib.dll")
    except (OSError, AttributeError):
        return None
    try:
        details_t, caps_t, getset_t, init_t = _intel_types()
        args, api = init_t(), ctypes.c_void_p()
        args.Size, args.app_version = ctypes.sizeof(init_t), (1 << 16) | 1       # CTL_IMPL_VERSION 1.1
        if lib.ctlInit(ctypes.byref(args), ctypes.byref(api)) & 0xFFFFFFFF:
            return None
        try:
            count = ctypes.c_uint32(0)
            lib.ctlEnumerateDevices(api, ctypes.byref(count), None)
            devices = (ctypes.c_void_p * count.value)()
            if not count.value or lib.ctlEnumerateDevices(api, ctypes.byref(count), devices) & 0xFFFFFFFF:
                return None
            out = []
            for device in devices:
                caps = caps_t()
                caps.Size = ctypes.sizeof(caps_t)
                handle = ctypes.c_void_p(device)
                if lib.ctlGetSupported3DCapabilities(handle, ctypes.byref(caps)) & 0xFFFFFFFF or not caps.count:
                    continue
                listed = (details_t * caps.count)()
                caps.details = listed
                if lib.ctlGetSupported3DCapabilities(handle, ctypes.byref(caps)) & 0xFFFFFFFF:
                    continue
                for d in listed:
                    if d.type == CUSTOM or d.type not in (BOOL, FLOAT, INT32, UINT32, ENUM):
                        continue                    # game profiles, live state: structures of their own
                    ask = getset_t()
                    ask.Size, ask.feature, ask.app, ask.app_length = ctypes.sizeof(getset_t), d.feature, b"", 0
                    ask.set, ask.type = False, d.type
                    rc = lib.ctlGetSet3DFeature(handle, ctypes.byref(ask)) & 0xFFFFFFFF
                    if rc == CTL_DATA_NOT_FOUND or rc:
                        continue                    # never set: the driver's default
                    now, default = _intel_value(d.type, ask.value, d.info)
                    if now != default:
                        out.append({"name": INTEL_FEATURES.get(d.feature, f"feature {d.feature}"),
                                    "id": str(d.feature), "value": now, "default": default})
            return out
        finally:
            lib.ctlClose(api)
    except (OSError, ValueError, AttributeError):
        return None


def changed(platform: str = sys.platform, nvidia=nvidia_changed, intel=intel_changed) -> Optional[dict]:
    """{maker: [changed settings]} for the makers whose library answered; None when none did."""
    if platform != "win32":
        return None
    out = {}
    for maker, reader in (("NVIDIA", nvidia), ("Intel", intel)):
        found = reader()
        if found is not None:
            out[maker] = found
    return out or None


def item(found: dict) -> dict:
    """The "Driver settings changed" row: what the user changed from the defaults, maker by maker (information: a
    result with them is told apart when compared, phase 2.3)."""
    parts = [f"{maker}: " + (", ".join(f"{s['name']} = {s['value']}" for s in settings) or "none")
             for maker, settings in found.items()]
    return {"name": "Driver settings changed", "value": "; ".join(parts), "ok": True,
            "advice": "Settings forced in the graphics driver change scores; results are compared with the same ones."}
