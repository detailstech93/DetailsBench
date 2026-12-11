"""Graphics driver settings the user changed from the driver's defaults (owner's plan, phase 2.2, 2026-12-03): a forced
frame cap, VSync, low latency, an upscaler override, a present method... change scores without the test knowing.
Read only, through each maker's own library that ships with its driver (nothing downloaded, no admin), never changed:

- NVIDIA: NVAPI driver settings (DRS), nvapi64.dll. A session is created and loaded, the global profile's settings are
  listed and those not at their predefined value are kept; SaveSettings is never called. Tried on the owner's laptop
  (RTX 5090 Laptop, 2026-12-03): one changed setting, "Vulkan/OpenGL present method".

- Intel: the Intel Graphics Control Library (ControlLib.dll, IGCL). Each 3D feature the driver lists is read for the
  whole adapter (no game name) and kept when it is not the feature's default; "data not found" = never set = default.
  bSet is always False. Owner's laptop (Intel Graphics, 2026-12-03): 9 features, all at their defaults.

- AMD: ADLX (amdadlx64.dll), 3D settings: Anti-Lag, Chill, Boost, Enhanced Sync, frame rate target, VSync, Radeon Super
  Resolution, kept when not at the Adrenalin default. Built from AMD's public headers, UNTRIED (no AMD PC yet), so it
  runs in a child process: a mistake there cannot crash the app. Only getters are called.

Every setting the user changed is kept, not a fixed list: a new driver's new setting is seen too.
NVIDIA's per-game profiles (owner 2026-12-11, plan B2): every profile with a setting the user changed is listed with
its programs, so a game's result carries only its own profile (app/library/package.run_context, by the game's exe).
"""

import ctypes
import os
import sys
from pathlib import Path
from typing import Callable, List, Optional

NVAPI_OK = 0
SETTING_NOT_FOUND = -160
# NvAPI_QueryInterface ids from NVIDIA's public NVAPI headers (nvapi_interface.h)
INITIALIZE, CREATE_SESSION, LOAD_SETTINGS = 0x0150E828, 0x0694D52E, 0x375DBD6B
GLOBAL_PROFILE, ENUM_SETTINGS, NAME_FROM_ID, DESTROY_SESSION = 0x617BFF9F, 0xAE3039DA, 0xD61CBE6E, 0xDAD9CFF8
# per-game profiles (nvapi_interface.h; NVIDIA/nvapi on GitHub, read 2026-12-11)
NUM_PROFILES, ENUM_PROFILES, PROFILE_INFO, ENUM_APPS = 0x1DAE4FBC, 0xBC371EE0, 0x61CD6FD6, 0x7FA2173A
PROFILES = "NVIDIA game profiles"            # the key in changed(): {"name", "id", "value", "profile", "apps"}
DWORD_TYPE, BINARY_TYPE, STRING_TYPE, WSTRING_TYPE = 0, 1, 2, 3
PAGE = 64


class _Setting(ctypes.Structure):              # NVDRS_SETTING_V1 (0x3020 bytes)
    _fields_ = [("version", ctypes.c_uint32), ("name", ctypes.c_wchar * 2048), ("id", ctypes.c_uint32),
                ("type", ctypes.c_uint32), ("location", ctypes.c_uint32), ("isCurrentPredefined", ctypes.c_uint32),
                ("isPredefinedValid", ctypes.c_uint32), ("predefined", ctypes.c_byte * 4100),
                ("current", ctypes.c_byte * 4100)]


class _Profile(ctypes.Structure):              # NVDRS_PROFILE_V1 (nvapi.h)
    _fields_ = [("version", ctypes.c_uint32), ("name", ctypes.c_wchar * 2048), ("gpuSupport", ctypes.c_uint32),
                ("isPredefined", ctypes.c_uint32), ("numOfApps", ctypes.c_uint32), ("numOfSettings", ctypes.c_uint32)]


class _App(ctypes.Structure):                  # NVDRS_APPLICATION_V1 (nvapi.h): enough for the program's name
    _fields_ = [("version", ctypes.c_uint32), ("isPredefined", ctypes.c_uint32), ("appName", ctypes.c_wchar * 2048),
                ("friendly", ctypes.c_wchar * 2048), ("launcher", ctypes.c_wchar * 2048)]


def _version(struct, number: int) -> int:
    return ctypes.sizeof(struct) | (number << 16)            # MAKE_NVAPI_VERSION


def profile_entries(profile: str, apps: List[str], settings: List[dict]) -> List[dict]:
    """A game profile's changed settings as rows of the PROFILES list."""
    return [dict(s, profile=profile, apps=sorted({a.lower() for a in apps if a})) for s in settings]


def for_test(found: Optional[dict], test_id: str) -> Optional[dict]:
    """The driver settings that matter for one test: the global ones of every maker and only the game profiles whose
    program is this test's game (a game test's id is "frames_" + its exe, app/frames/presentmon.workload_id_for)."""
    if not found:
        return found
    from app.frames.presentmon import workload_id_for
    out = {k: v for k, v in found.items() if k != PROFILES}
    own = [s for s in found.get(PROFILES) or [] if any(workload_id_for(a.split("\\")[-1]) == test_id
                                                         for a in s.get("apps") or [])]
    if own:
        out[PROFILES] = own
    return out


def _value(s: _Setting) -> str:
    raw = bytes(s.current)
    if s.type == DWORD_TYPE:
        return str(int.from_bytes(raw[:4], "little"))
    if s.type == WSTRING_TYPE:
        return raw[4:].decode("utf-16-le", "replace").split("\0")[0]
    if s.type == STRING_TYPE:
        return raw[4:].split(b"\0")[0].decode("ascii", "replace")
    return "(binary)"


def _game_profiles(fn, session, changed_in) -> List[dict]:
    """Every per-program profile with a setting the user changed, with its programs (PROFILES rows)."""
    count = ctypes.c_uint32(0)
    if fn(NUM_PROFILES, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32))(session, ctypes.byref(count)) != NVAPI_OK:
        return []
    enum_profiles = fn(ENUM_PROFILES, ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p))
    info_of = fn(PROFILE_INFO, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(_Profile))
    enum_apps = fn(ENUM_APPS, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32),
                   ctypes.POINTER(_App))
    out = []
    for index in range(count.value):
        handle, info = ctypes.c_void_p(), _Profile()
        info.version = _version(_Profile, 1)
        if enum_profiles(session, index, ctypes.byref(handle)) != NVAPI_OK:
            break
        if info_of(session, handle, ctypes.byref(info)) != NVAPI_OK or not info.numOfSettings or not info.numOfApps:
            continue
        settings = changed_in(handle)
        if not settings:
            continue
        apps = (_App * min(info.numOfApps, PAGE))()
        for a in apps:
            a.version = _version(_App, 1)
        got = ctypes.c_uint32(len(apps))
        names = [a.appName for a in apps[:got.value]] if enum_apps(session, handle, 0, ctypes.byref(got), apps) == NVAPI_OK else []
        out.extend(profile_entries(info.name, names, settings))
    return out


def nvidia_changed(dll: Optional[Callable[[], object]] = None,
                   profiles: Optional[List[dict]] = None) -> Optional[List[dict]]:
    """[{"name", "id", "value"}] of the global profile's settings not at their predefined value; [] when none; None when
    NVAPI is not there (no NVIDIA driver) or answers with an error. `profiles`: a list the per-game profiles with
    changes are added to (PROFILES rows)."""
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

            def changed_in(handle) -> List[dict]:
                out, start = [], 0
                while True:
                    page = (_Setting * PAGE)()
                    for s in page:
                        s.version = _version(_Setting, 1)
                    count = ctypes.c_uint32(PAGE)
                    if enum(session, handle, start, ctypes.byref(count), page) != NVAPI_OK:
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
            found = changed_in(profile)
            if profiles is not None:
                profiles.extend(_game_profiles(fn, session, changed_in))
            return found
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


# ADLX (AMD's public headers, MIT: ADLXDefines.h, ISystem.h, I3DSettings.h). Each object is a pointer to its vtable;
# method numbers are the vtable slots. The defaults are those of the Adrenalin "Default" profile: every feature off,
# VSync "off, unless the application specifies" (WFVR_OFF_UNLESS_APP_SPECIFIES = 1).
ADLX_VERSION = (1 << 48)                    # ADLX 1.0: the oldest, so older drivers answer too
SYS_GPUS, SYS_3D = 1, 7
LIST_SIZE, LIST_GPU = 3, 11
RELEASE, IS_SUPPORTED, IS_ENABLED = 1, 3, 4
VSYNC = {0: "always off", 1: "off, unless the application specifies", 2: "on, unless the application specifies",
         3: "always on"}
# name, IADLX3DSettingsServices slot, (getter slot, what it is) or None
AMD_FEATURES = (("Radeon Anti-Lag", 3, None), ("Radeon Chill", 4, (7, "max fps")), ("Radeon Boost", 5, (6, "% resolution")),
                ("Enhanced Sync", 7, None), ("Frame Rate Target Control", 9, (6, "fps")), ("VSync", 8, None),
                ("Radeon Super Resolution", 14, None))


FN = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)    # stdcall = cdecl on 64-bit; Linux has only CFUNCTYPE


def _vcall(obj, slot, *argtypes, restype=ctypes.c_int):
    table = ctypes.cast(ctypes.cast(obj, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
    return FN(restype, ctypes.c_void_p, *argtypes)(table[slot])


def _amd_read(lib=None) -> Optional[List[dict]]:
    """Run in a child process (amd_changed): the vtable slots come from AMD's headers, untried on an AMD PC, and a wrong
    slot would crash the app itself."""
    lib = lib or ctypes.CDLL("amdadlx64.dll")
    out_p = ctypes.POINTER(ctypes.c_void_p)
    system = ctypes.c_void_p()
    if lib.ADLXInitialize(ctypes.c_uint64(ADLX_VERSION), ctypes.byref(system)) or not system:
        return None
    held = []

    def got(obj):
        if obj.value:
            held.append(obj)
        return obj.value
    try:
        services, gpus = ctypes.c_void_p(), ctypes.c_void_p()
        if _vcall(system, SYS_3D, out_p)(system, ctypes.byref(services)) or not got(services) or \
                _vcall(system, SYS_GPUS, out_p)(system, ctypes.byref(gpus)) or not got(gpus):
            return None
        out = []
        for i in range(_vcall(gpus, LIST_SIZE, restype=ctypes.c_uint)(gpus)):
            gpu = ctypes.c_void_p()
            if _vcall(gpus, LIST_GPU, ctypes.c_uint, out_p)(gpus, i, ctypes.byref(gpu)) or not got(gpu):
                continue
            for name, slot, extra in AMD_FEATURES:
                feature = ctypes.c_void_p()
                rsr = slot == 14                                    # Super Resolution: for the whole PC, no GPU
                ask = _vcall(services, slot, out_p) if rsr else _vcall(services, slot, ctypes.c_void_p, out_p)
                if (ask(services, ctypes.byref(feature)) if rsr else ask(services, gpu, ctypes.byref(feature))) or \
                        not got(feature):
                    continue
                flag = ctypes.c_uint8()
                if _vcall(feature, IS_SUPPORTED, ctypes.POINTER(ctypes.c_uint8))(feature, ctypes.byref(flag)) or \
                        not flag.value:
                    continue
                if name == "VSync":
                    mode = ctypes.c_int()
                    if not _vcall(feature, 5, ctypes.POINTER(ctypes.c_int))(feature, ctypes.byref(mode)) and \
                            mode.value != 1:
                        row = {"name": name, "id": str(slot), "value": VSYNC.get(mode.value, str(mode.value)),
                               "default": VSYNC[1]}
                        out += [row] if row not in out else []
                    continue
                if _vcall(feature, IS_ENABLED, ctypes.POINTER(ctypes.c_uint8))(feature, ctypes.byref(flag)) or \
                        not flag.value:
                    continue
                value = "on"
                if extra:
                    number = ctypes.c_int()
                    if not _vcall(feature, extra[0], ctypes.POINTER(ctypes.c_int))(feature, ctypes.byref(number)):
                        value = f"on ({number.value} {extra[1]})"
                row = {"name": name, "id": str(slot), "value": value, "default": "off"}
                out += [row] if row not in out else []              # an AMD iGPU + dGPU: said once
        return out
    finally:
        for obj in reversed(held):
            _vcall(obj, RELEASE, restype=ctypes.c_long)(obj)
        lib.ADLXTerminate()


def _amd_child() -> Optional[List[dict]]:
    import json
    import subprocess
    from pathlib import Path
    try:
        done = subprocess.run([sys.executable, "-m", "app.environment.driver_settings"], capture_output=True,
                              text=True, timeout=20, cwd=str(Path(__file__).resolve().parents[2]),
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return json.loads(done.stdout) if done.returncode == 0 else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def amd_changed(dll: Optional[Callable[[], object]] = None, child=_amd_child) -> Optional[List[dict]]:
    """[{"name", "id", "value", "default"}] of the AMD driver's 3D features not at their default; [] when none; None when
    ADLX is not there, answers with an error or its child process fails. UNTRIED: built from AMD's headers, no AMD PC."""
    try:
        dll() if dll else ctypes.WinDLL("amdadlx64.dll")
    except (OSError, AttributeError):
        return None
    return child()


# Linux (owner 2026-12-11, plan B1): no driver panel; vsync and frame caps are forced through environment variables
# (Mesa, NVIDIA, DXVK, vkd3d-proton, MangoHud) that games started from this session inherit
LINUX_VARS = ("vblank_mode", "__GL_SYNC_TO_VBLANK", "MESA_VK_WSI_PRESENT_MODE", "DXVK_FRAME_RATE", "VKD3D_FRAME_RATE",
              "DXVK_CONFIG", "MANGOHUD_CONFIG")
MANGOHUD_KEYS = ("fps_limit", "vsync", "gl_vsync")
LINUX = "Linux"


def linux_changed(env=None, home: Optional[Path] = None) -> List[dict]:
    """The variables above that are set, and MangoHud's frame limit / vsync from its config file.
    shortcut: Steam's own per-game launch options are not read; read them when a Linux game run needs it."""
    env = os.environ if env is None else env
    out = [{"name": k, "id": "env", "value": env[k]} for k in LINUX_VARS if env.get(k)]
    conf = (home or Path.home()) / ".config" / "MangoHud" / "MangoHud.conf"
    try:
        text = conf.read_text(encoding="utf-8", errors="replace")
    except OSError:
        text = ""
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        if sep and key.strip() in MANGOHUD_KEYS:        # a commented line starts with '#', never a key
            out.append({"name": f"MangoHud {key.strip()}", "id": "MangoHud.conf", "value": value.strip()})
    return out


def changed(platform: str = sys.platform, nvidia=nvidia_changed, intel=intel_changed, amd=amd_changed,
            linux=linux_changed) -> Optional[dict]:
    """{maker: [changed settings]} for the makers whose library answered; None when none did. On Linux:
    {"Linux": [forced variables]}."""
    if platform.startswith("linux"):
        return {LINUX: linux()}
    if platform != "win32":
        return None
    out, games = {}, []
    for maker, reader in (("NVIDIA", nvidia), ("Intel", intel), ("AMD", amd)):
        found = reader(profiles=games) if reader is nvidia_changed else reader()
        if found is not None:
            out[maker] = found
    if games:
        out[PROFILES] = games
    return out or None


def item(found: dict) -> dict:
    """The "Driver settings changed" row: what the user changed from the defaults, maker by maker (information: a
    result with them is told apart when compared, phase 2.3)."""
    parts = [f"{maker}: " + (", ".join(f"{s['name']} = {s['value']}" for s in settings) or "none")
             for maker, settings in found.items() if maker != PROFILES]
    games = sorted({s["profile"] for s in found.get(PROFILES) or []})
    if games:               # short: each game's own profile is kept with its result (for_test)
        parts.append(f"NVIDIA: {len(games)} game profile{'s' if len(games) > 1 else ''} changed")
    return {"name": "Driver settings changed", "value": "; ".join(parts), "ok": True,
            "advice": "Settings forced in the graphics driver change scores; results are compared with the same ones."}


if __name__ == "__main__":                  # the AMD child process (amd_changed)
    import json
    print(json.dumps(_amd_read()))
