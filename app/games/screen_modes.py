"""The resolutions this PC's screens offer now (Windows), to check a forced game resolution before the launch.

A game asked for a resolution its screen does not offer falls back to its own (2026-10-23: Cyberpunk 2077 asked
2560x1440 on a 1920x1080 screen ran at 1024x768; the whole benchmark ran, then was stored as invalid). Now that
value is refused before the game starts (app/games/settings_file.py), with the screen's own largest mode.
Read only (EnumDisplayDevices / EnumDisplaySettings); None when unknown (not Windows, or the read failed): then
nothing is refused and the check after the run still catches a fallback.
"""

import re
import sys
from typing import Dict, Optional, Set, Tuple

SIZE = re.compile(r"^\s*(\d{3,5})\s*[x×]\s*(\d{3,5})\s*$", re.IGNORECASE)


def parse(value) -> Optional[Tuple[int, int]]:
    m = SIZE.match(str(value or ""))
    return (int(m.group(1)), int(m.group(2))) if m else None


def _win32():
    """(user32, DEVMODEW, DISPLAY_DEVICEW) for reading display modes."""
    import ctypes
    from ctypes import wintypes

    class DEVMODEW(ctypes.Structure):
        _fields_ = [("dmDeviceName", wintypes.WCHAR * 32), ("dmSpecVersion", wintypes.WORD),
                    ("dmDriverVersion", wintypes.WORD), ("dmSize", wintypes.WORD),
                    ("dmDriverExtra", wintypes.WORD), ("dmFields", wintypes.DWORD),
                    ("dmPositionX", ctypes.c_long), ("dmPositionY", ctypes.c_long),
                    ("dmDisplayOrientation", wintypes.DWORD), ("dmDisplayFixedOutput", wintypes.DWORD),
                    ("dmColor", ctypes.c_short), ("dmDuplex", ctypes.c_short),
                    ("dmYResolution", ctypes.c_short), ("dmTTOption", ctypes.c_short),
                    ("dmCollate", ctypes.c_short), ("dmFormName", wintypes.WCHAR * 32),
                    ("dmLogPixels", wintypes.WORD), ("dmBitsPerPel", wintypes.DWORD),
                    ("dmPelsWidth", wintypes.DWORD), ("dmPelsHeight", wintypes.DWORD),
                    ("dmDisplayFlags", wintypes.DWORD), ("dmDisplayFrequency", wintypes.DWORD)]

    class DISPLAY_DEVICEW(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("DeviceName", wintypes.WCHAR * 32),
                    ("DeviceString", wintypes.WCHAR * 128), ("StateFlags", wintypes.DWORD),
                    ("DeviceID", wintypes.WCHAR * 128), ("DeviceKey", wintypes.WCHAR * 128)]

    return ctypes.windll.user32, DEVMODEW, DISPLAY_DEVICEW


def resolutions() -> Optional[Set[Tuple[int, int]]]:
    """Every width x height an attached screen offers, or None when it cannot be read."""
    modes = _modes()
    return {(w, h) for w, h, _ in modes} if modes else None


def refresh_rates() -> Optional[Dict[Tuple[int, int], int]]:
    """The highest refresh rate (Hz) the screens offer at each width x height, or None when unknown."""
    modes = _modes()
    if not modes:
        return None
    out: Dict[Tuple[int, int], int] = {}
    for w, h, hz in modes:
        out[(w, h)] = max(out.get((w, h), 0), hz)
    return out


# Proton's own sizes (ValveSoftware/wine proton_11.0, dlls/win32u/sysparams.c default_sizes): with its emulated
# mode setting (on by default) a game is shown these that fit the screen, the screen's own modes from 800x600 up,
# the screen's size, and 640x480 + 960x540. Checked on the GEEKOM (Fedora 45, XWayland, 2026-11-19): this list puts
# 1920x1080 at 15 in Cyberpunk's list, the position the game itself saved (the X server's modes alone gave 13).
PROTON_SIZES = [(800, 600), (1024, 768), (1600, 1200), (1280, 720), (1600, 900), (1920, 1080), (2560, 1440),
                (2880, 1620), (3200, 1800), (1440, 900), (1680, 1050), (1920, 1200), (2560, 1600), (1440, 960),
                (1920, 1280), (2560, 1080), (1920, 800), (3840, 1600), (1280, 1024)]
XRANDR_MODE = re.compile(r"^\s+(\d+)x(\d+)i?\s+(.*)$")


def proton_modes(xrandr_text: str) -> Optional[Set[Tuple[int, int, int]]]:
    """The (width, height, Hz) a Proton game is shown on this X screen (XWayland too), from `xrandr` output."""
    sizes, current = set(), []
    for line in xrandr_text.splitlines():
        m = XRANDR_MODE.match(line)
        if not m:
            continue
        w, h = int(m.group(1)), int(m.group(2))
        sizes.add((w, h))
        if "*" in m.group(3):
            rate = re.search(r"([\d.]+)\*", m.group(3))
            current.append((w, h, round(float(rate.group(1))) if rate else 60))
    if not current:
        return None
    mw, mh, hz = max(current, key=lambda c: c[0] * c[1])
    fits = lambda w, h: w <= mw and h <= mh
    shown = {(w, h) for w, h in sizes if fits(w, h) and w >= 800 and h >= 600}
    shown |= {s for s in PROTON_SIZES if fits(*s)} | {(640, 480), (960, 540)}
    return {(w, h, 60) for w, h in shown} | {(mw, mh, max(60, hz))}


def _modes() -> Optional[Set[Tuple[int, int, int]]]:
    """Every (width, height, Hz) an attached screen offers, or None when it cannot be read."""
    if sys.platform.startswith("linux"):
        import shutil
        import subprocess
        xrandr = shutil.which("xrandr")
        if not xrandr:
            return None
        try:
            done = subprocess.run([xrandr, "--query"], capture_output=True, timeout=10, shell=False)
        except (OSError, subprocess.TimeoutExpired):
            return None
        return proton_modes(done.stdout.decode("utf-8", "replace")) if done.returncode == 0 else None
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        user32, DEVMODEW, DISPLAY_DEVICEW = _win32()
        modes: Set[Tuple[int, int, int]] = set()
        for i in range(32):
            device = DISPLAY_DEVICEW()
            device.cb = ctypes.sizeof(device)
            if not user32.EnumDisplayDevicesW(None, i, ctypes.byref(device), 0):
                break
            if not device.StateFlags & 1:           # DISPLAY_DEVICE_ATTACHED_TO_DESKTOP
                continue
            for k in range(2000):
                mode = DEVMODEW()
                mode.dmSize = ctypes.sizeof(mode)
                if not user32.EnumDisplaySettingsW(device.DeviceName, k, ctypes.byref(mode)):
                    break
                modes.add((int(mode.dmPelsWidth), int(mode.dmPelsHeight), int(mode.dmDisplayFrequency)))
        return modes or None
    except Exception:
        return None


def current_mode() -> Optional[str]:
    """The main screen's mode now, "1920x1080 at 60 Hz" (a game in exclusive full screen sets it to its own
    resolution while it runs: shown in the game report as a test condition), or None when unknown."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        user32, DEVMODEW, _ = _win32()
        mode = DEVMODEW()
        mode.dmSize = ctypes.sizeof(mode)
        if not user32.EnumDisplaySettingsW(None, -1, ctypes.byref(mode)):     # ENUM_CURRENT_SETTINGS
            return None
        hz = int(mode.dmDisplayFrequency)
        return f"{int(mode.dmPelsWidth)}x{int(mode.dmPelsHeight)}" + (f" at {hz} Hz" if hz > 1 else "")
    except Exception:
        return None


def desktop_resolution() -> Optional[str]:
    """The main screen's resolution now, "1920x1080", or None when unknown."""
    return (current_mode() or "").split(" ")[0] or None


# ---- sizes bigger than the screen (owner 2026-12-02: 1440p / 4K on a smaller screen) -----------------------------
# NVIDIA DSR and AMD VSR add bigger modes to the screen's list; the game really draws that many pixels and the
# driver scales the picture down to the screen. Once they are on, resolutions() offers the sizes and the games use
# them with no other change. NVIDIA has no public API for DSR, so it is one manual step; AMD's ADLX can turn VSR on
# (not built: no AMD PC to try it on). A virtual display driver is not used: copying its frames costs FPS.
BIG_SIZES = ("2560x1440", "3840x2160")
DSR_FACTORS = (1.20, 1.50, 1.78, 2.00, 2.25, 3.00, 4.00)       # NVIDIA Control Panel's DSR - Factors


def native_from_xrandr(text: str) -> Optional[Tuple[int, int]]:
    """The screen's own size from `xrandr --query`: the preferred mode ("+") of the output showing a mode now
    ("*"), the primary one first."""
    blocks, block = [], None
    for line in text.splitlines():
        if line and not line[0].isspace():
            block = {"primary": " primary " in line, "current": False, "preferred": None}
            blocks.append(block)
            continue
        m = XRANDR_MODE.match(line)
        if block is None or not m:
            continue
        block["current"] = block["current"] or "*" in m.group(3)
        if "+" in m.group(3) and block["preferred"] is None:
            block["preferred"] = (int(m.group(1)), int(m.group(2)))
    shown = [b for b in blocks if b["current"] and b["preferred"]]
    shown.sort(key=lambda b: not b["primary"])
    return shown[0]["preferred"] if shown else None


def _native_windows() -> Optional[Tuple[int, int]]:
    """The main screen's preferred mode (its own size from its EDID, never a DSR / VSR size): QueryDisplayConfig
    for the path whose desktop is at 0,0, then DisplayConfigGetDeviceInfo(GET_TARGET_PREFERRED_MODE). Read only."""
    import ctypes
    from ctypes import wintypes as w

    class LUID(ctypes.Structure):
        _fields_ = [("LowPart", w.DWORD), ("HighPart", w.LONG)]

    class RATIONAL(ctypes.Structure):
        _fields_ = [("Numerator", ctypes.c_uint32), ("Denominator", ctypes.c_uint32)]

    class SOURCE(ctypes.Structure):
        _fields_ = [("adapterId", LUID), ("id", ctypes.c_uint32), ("modeInfoIdx", ctypes.c_uint32),
                    ("statusFlags", ctypes.c_uint32)]

    class TARGET(ctypes.Structure):
        _fields_ = [("adapterId", LUID), ("id", ctypes.c_uint32), ("modeInfoIdx", ctypes.c_uint32),
                    ("outputTechnology", ctypes.c_uint32), ("rotation", ctypes.c_uint32),
                    ("scaling", ctypes.c_uint32), ("refreshRate", RATIONAL), ("scanLineOrdering", ctypes.c_uint32),
                    ("targetAvailable", w.BOOL), ("statusFlags", ctypes.c_uint32)]

    class PATH(ctypes.Structure):
        _fields_ = [("sourceInfo", SOURCE), ("targetInfo", TARGET), ("flags", ctypes.c_uint32)]

    class MODE(ctypes.Structure):
        _fields_ = [("infoType", ctypes.c_uint32), ("id", ctypes.c_uint32), ("adapterId", LUID),
                    ("width", ctypes.c_uint32), ("height", ctypes.c_uint32), ("pixelFormat", ctypes.c_uint32),
                    ("x", ctypes.c_long), ("y", ctypes.c_long), ("rest", ctypes.c_ubyte * 28)]

    class HEADER(ctypes.Structure):
        _fields_ = [("type", ctypes.c_uint32), ("size", ctypes.c_uint32), ("adapterId", LUID),
                    ("id", ctypes.c_uint32)]

    class SIGNAL(ctypes.Structure):
        _fields_ = [("pixelRate", ctypes.c_uint64), ("hSyncFreq", RATIONAL), ("vSyncFreq", RATIONAL),
                    ("activeCx", ctypes.c_uint32), ("activeCy", ctypes.c_uint32), ("totalCx", ctypes.c_uint32),
                    ("totalCy", ctypes.c_uint32), ("videoStandard", ctypes.c_uint32),
                    ("scanLineOrdering", ctypes.c_uint32)]

    class PREFERRED(ctypes.Structure):
        _fields_ = [("header", HEADER), ("width", ctypes.c_uint32), ("height", ctypes.c_uint32),
                    ("targetMode", SIGNAL)]

    assert ctypes.sizeof(PATH) == 72 and ctypes.sizeof(MODE) == 64 and ctypes.sizeof(PREFERRED) == 80
    user32 = ctypes.windll.user32
    paths_n, modes_n = ctypes.c_uint32(), ctypes.c_uint32()
    if user32.GetDisplayConfigBufferSizes(2, ctypes.byref(paths_n), ctypes.byref(modes_n)):   # QDC_ONLY_ACTIVE_PATHS
        return None
    paths, modes = (PATH * paths_n.value)(), (MODE * modes_n.value)()
    if user32.QueryDisplayConfig(2, ctypes.byref(paths_n), paths, ctypes.byref(modes_n), modes, None):
        return None
    found = []
    for path in paths[:paths_n.value]:
        i = path.sourceInfo.modeInfoIdx
        main = i < modes_n.value and modes[i].infoType == 1 and modes[i].x == 0 and modes[i].y == 0
        want = PREFERRED()
        want.header.type, want.header.size = 3, ctypes.sizeof(PREFERRED)      # GET_TARGET_PREFERRED_MODE
        want.header.adapterId, want.header.id = path.targetInfo.adapterId, path.targetInfo.id
        if user32.DisplayConfigGetDeviceInfo(ctypes.byref(want.header)) == 0 and want.width and want.height:
            found.append((not main, (int(want.width), int(want.height))))
    return min(found)[1] if found else None


def native_size() -> Optional[Tuple[int, int]]:
    """The main screen's own size (not a DSR / VSR size), or None when unknown."""
    try:
        if sys.platform.startswith("linux"):
            import shutil
            import subprocess
            xrandr = shutil.which("xrandr")
            done = subprocess.run([xrandr, "--query"], capture_output=True, timeout=10, shell=False) if xrandr else None
            return native_from_xrandr(done.stdout.decode("utf-8", "replace")) if done and not done.returncode else None
        return _native_windows() if sys.platform == "win32" else None
    except Exception:
        return None


def screen_adapter() -> Optional[str]:
    """The graphics adapter driving the main screen ("NVIDIA GeForce RTX 4070", "Intel(R) UHD Graphics"), Windows."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        user32, _, DISPLAY_DEVICEW = _win32()
        for i in range(32):
            device = DISPLAY_DEVICEW()
            device.cb = ctypes.sizeof(device)
            if not user32.EnumDisplayDevicesW(None, i, ctypes.byref(device), 0):
                break
            if device.StateFlags & 4:                       # DISPLAY_DEVICE_PRIMARY_DEVICE
                return device.DeviceString or None
    except Exception:
        return None
    return None


def dsr_factor(size: Tuple[int, int], native: Tuple[int, int]) -> Optional[float]:
    """The DSR factor that gives this size on this screen: same shape, and a factor the control panel lists."""
    (w, h), (nw, nh) = size, native
    if w * nh != h * nw:
        return None
    factor = round(w * h / (nw * nh), 2)
    return factor if factor in DSR_FACTORS else None


def bigger_hint(screens: Optional[Set[Tuple[int, int]]], native: Optional[Tuple[int, int]],
                adapter: Optional[str], platform: str = sys.platform) -> Optional[str]:
    """How to test 1440p / 4K on this screen when it does not offer them now (shown under the resolution list);
    None when it offers both, or the screens cannot be read."""
    hidden = [s for s in BIG_SIZES if refusal(s, screens)
              and (not native or parse(s)[0] > native[0] or parse(s)[1] > native[1])]   # smaller: not a DSR matter
    if not hidden:
        return None
    shown = " and ".join(hidden)
    own = f"{native[0]}x{native[1]}" if native else "smaller"
    head = f"{shown} {'is' if len(hidden) == 1 else 'are'} not offered: this screen is {own}."
    if not platform == "win32":
        return head + " A size bigger than the screen is not built for Linux yet."
    name = (adapter or "").lower()
    if "nvidia" in name:
        factors = [dsr_factor(parse(s), native) if native else None for s in hidden]
        ok = [f"{f:.2f}x ({s})" for f, s in zip(factors, hidden) if f]
        missing = [s for f, s in zip(factors, hidden) if not f]
        steps = (f" To draw it bigger and scale it down to the screen, turn on DSR once: NVIDIA Control Panel > "
                 f"Manage 3D settings > Global Settings > DSR - Factors: {', '.join(ok)}, then Apply, and open this "
                 "window again." if ok else "")
        cannot = (f" {' and '.join(missing)} cannot be reached with DSR on this screen (DSR keeps the screen's own "
                  "shape)." if missing and native else "")
        if not ok and native:
            return head + cannot
        return head + (steps or " To draw it bigger, turn on DSR once in NVIDIA Control Panel > Manage 3D settings "
                       "> DSR - Factors, then open this window again.") + cannot
    if "amd" in name or "radeon" in name:
        return head + (" To draw it bigger and scale it down to the screen, turn on Virtual Super Resolution once: "
                       "AMD Software > Settings > Display > Virtual Super Resolution, then open this window again.")
    return head + (" The graphics driving this screen" + (f" ({adapter})" if adapter else "") + " have no "
                   "setting to draw bigger than the screen. On a laptop whose NVIDIA or AMD card can drive the "
                   "screen (dGPU-only / MUX mode in the maker's app), DSR or VSR can then be turned on.")


def drawn_bigger(display_mode: Optional[str], native: Optional[Tuple[int, int]]) -> str:
    """" (drawn bigger than the screen's own 1920x1080 and scaled down to it: DSR / VSR)" when the game's mode was
    bigger than the screen, else "". The report names how the size was reached."""
    size = parse(str(display_mode or "").split(" ")[0])
    if not size or not native or size[0] * size[1] <= native[0] * native[1]:
        return ""
    return f" (drawn bigger than the screen's own {native[0]}x{native[1]} and scaled down to it: DSR / VSR)"


def refusal(value, modes: Optional[Set[Tuple[int, int]]]) -> Optional[str]:
    """Why a forced resolution cannot be used on these screens, or None (offered, unknown, or not a size)."""
    size = parse(value)
    if size is None or not modes or size in modes:
        return None
    w, h = max(modes, key=lambda m: m[0] * m[1])
    return (f"the screen does not offer {size[0]}x{size[1]} now (its largest mode is {w}x{h}); the game would "
            "fall back to another resolution (seen 2026-10-23: 1024x768). Pick a resolution the screen offers in "
            "the game preset, or run it on the screen that has this one")
