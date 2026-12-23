"""Read and change Far Cry 6 graphics settings in its gamerprofile.xml.

Documents/My Games/Far Cry 6/gamerprofile.xml (shape read on this computer on 2026-10-23, game 1.7.0). A ref
"Element@attribute" is that attribute of the first <Element ...> tag; only its value's characters are changed,
every other byte is kept. Seen then: RenderProfile Quality="high" (the preset), VideoModeProfile="1" with the
game's menu showing Fullscreen, VideoModeProfileFullscreen width/height 1920x1080, DxrReflections and DxrShadows
"0" (ray tracing off), ResolutionConfig FidelityFxSuperResolutionEnabled "0" (FSR 1.0 off). The game has no DLSS
and no frame generation. Only "high" was seen for the preset; low/medium/ultra are the game's own preset names
written the same way, and the check after the run shows whether the game kept them.

2026-10-23: "ultra" was written and the game ran every quality setting at Low (its own report said so) while the
file still read "ultra": the game does not rewrite the file, so the file cannot show what it used. The preset is
now offered only with values the game itself wrote ("ultrahigh" is its Ultra), and the check after the run reads the report the
game writes at the end of its benchmark (benchmarks/benchmark <date>/result.html next to gamerprofile.xml).

2026-11-01: all four presets read from the game itself (Low, Medium, High, Ultra); each writes its name and
the 12 lines of <quality> that come with it (PRESETS).
"""

import os
import re
from pathlib import Path
from typing import Dict, List, Optional

from app.games import text_settings as ts
from app.games.text_settings import Change, Setting  # noqa: F401  (Change is used by callers)

APP_ID = 2369390
LAUNCH_ARGS: List[str] = []
ON_OFF = ((True, "1"), (False, "0"))
NOT_IN_GAME = {"frame_gen": "the game has none", "dlss": "the game has none"}     # for the game report
SHOWN = {"window_mode": {"1": "Full screen"}}       # file values named in the game report (seen in its menu)

# each preset as the game itself wrote it, chosen one by one in its menu by the owner and the game quit
# (2026-11-01). Medium has Vegetation "high"; Ultra keeps PostFx and Ambient at "high". Fire and physics
# (VeryHigh) did not change with the preset, so they are not written.
PRESET_REFS = tuple("quality@" + name for name in (
    "EnvironmentQuality", "PostFxQuality", "TextureQuality", "VolumetricFogQuality", "VolumetricCloudsQuality",
    "WaterQuality", "VegetationQuality", "TerrainQuality", "GeometryQuality", "AmbientQuality", "ShadowQuality",
    "ShadowCinematicQuality"))
PRESETS = {
    "Low": ("low",) + ("low",) * 9 + ("high", "low", "cinematic_pc"),
    "Medium": ("medium",) + ("medium",) * 6 + ("high", "medium", "medium", "high", "medium", "cinematic_pc"),
    "High": ("high",) + ("high",) * 11 + ("cinematic_pc",),
    "Ultra": ("ultrahigh",) + ("ultrahigh", "high") + ("ultrahigh",) * 7 + ("high", "ultrahigh", "cinematic_ultra_pc"),
}

SETTINGS = {
    "resolution": Setting("resolution", ("VideoModeProfileFullscreen@width", "VideoModeProfileFullscreen@height")),
    "window_mode": Setting("learned", ("RenderProfile@VideoModeProfile",)),
    # the whole preset: its name and the 12 lines the game writes with it (PRESET_REFS, PRESETS)
    "preset": Setting("map", ("RenderProfile@Quality",) + PRESET_REFS, tuple(PRESETS.items())),
    "dxr_reflections": Setting("map", ("RenderProfile@DxrReflections",), ON_OFF),
    "dxr_shadows": Setting("map", ("RenderProfile@DxrShadows",), ON_OFF),
    "upscaler": Setting("map", ("ResolutionConfig@FidelityFxSuperResolutionEnabled",),
                        (("Off", "0"), ("FSR 1.0", "1"))),
    # each chosen in the game's menu by the owner and the game quit (2026-11-01)
    "upscaler_mode": Setting("map", ("ResolutionConfig@FidelityFxSuperResolutionMode",),
                             (("Ultra Quality", "0"), ("Quality", "1"), ("Balanced", "2"), ("Performance", "3"))),
    "resolution_scale": Setting("learned", ("RenderProfile@ResolutionScale",)),
    "vsync": Setting("learned", ("RenderProfile@VSyncPreset",)),
    # caps on the frame rate, always written off by a preset (owner 2026-11-20: its menu showed a 60 lock). Both
    # files had the lock off (FrameRateLockValue 60 only matters when on); the desktop had DynamicResolutionEnabled
    # "1" (its FrameRateLimit "30" is the FPS it lowers the resolution to keep), Fedora "0"
    "frame_lock": Setting("map", ("RenderProfile@FrameRateLockEnabled",), ON_OFF),
    "dynamic_resolution": Setting("map", ("RenderProfile@DynamicResolutionEnabled",), ON_OFF),
}


def parse(text: str) -> str:
    return text


def dump(data: str) -> str:
    return data


def _span(text: str, ref: str) -> Optional[tuple]:
    element, attribute = ref.split("@")
    tag = re.search(r"<%s\b[^>]*>" % re.escape(element), text)
    if not tag:
        return None
    m = re.search(r'\s%s="([^"]*)"' % re.escape(attribute), tag.group(0))
    if not m:
        return None
    return tag.start() + m.start(1), tag.start() + m.end(1)


def get(text, ref: str) -> Optional[str]:
    span = _span(text, ref) if isinstance(text, str) else None
    return text[span[0]:span[1]] if span else None


def put(text: str, ref: str, value: str) -> str:
    start, end = _span(text, ref)
    return text[:start] + value + text[end:]


def read_settings(data):
    return ts.read_settings(SETTINGS, get, data)


def observed_indices(data):
    return ts.observed_indices(SETTINGS, get, data)


merge_indices = ts.merge_indices


def _screens() -> set:
    """Every "WxH" the screens offer: the game takes any of them in Fullscreen (owner, 2026-11-18: 1920x1080 chosen
    on the GEEKOM was dropped as never seen, the game had only saved 1280x720, and the run stayed at 720)."""
    from app.games import screen_modes
    return {f"{w}x{h}" for w, h in screen_modes.resolutions() or ()}


def choices(data, known):
    out = ts.choices(SETTINGS, get, data, known)
    if "resolution" in out:
        out["resolution"] = sorted(set(out["resolution"]) | _screens())
    return out


# full screen draws at the screen's own mode, so that mode during the benchmark must be the chosen resolution, or no
# run counts (app/ui/frame_capture_panel.wrong_screen). Owner 2026-12-03: Shadow of the Tomb Raider left exclusive
# full screen on its own and drew at the desktop's 1920x1080 while 2560x1440 was chosen, and it was stored as 1440p
SCREEN_SHOWS_RESOLUTION = True

FULL_SCREEN = "1"           # RenderProfile VideoModeProfile 1: the menu showed Fullscreen (2026-10-23)
NOT_FULL_SCREEN = ("the game is not in full screen (VideoModeProfile {mode}); the full-screen resolution is not "
                   "the one it draws at then. Choose Fullscreen once in the game's Monitor settings")


def plan(data, desired, known):
    want = (desired or {}).get("resolution")
    if want in _screens():      # a resolution the screen offers is written even if the game never saved it
        known = ts.merge_indices(known, {"resolution": {want: 0}})
    changes, refused = ts.plan(SETTINGS, get, data, desired, known)
    if "resolution" in (desired or {}) and "resolution" not in refused:
        mode = (desired or {}).get("window_mode", get(data, "RenderProfile@VideoModeProfile"))
        if mode is not None and str(mode) != FULL_SCREEN:
            refused["resolution"] = NOT_FULL_SCREEN.format(mode=mode)
            changes = [c for c in changes if c.key != "resolution"]
    return changes, refused


def apply(data, changes):
    return ts.apply(SETTINGS, put, data, changes)


def verify(data, desired):
    return ts.verify(SETTINGS, get, data, desired)


REPORT_DIR = "benchmarks"           # next to gamerprofile.xml; the game writes "benchmark <date>/result.html"
REPORT_NAME = "result.html"
REPORT_KEYS = {"preset": "Graphics Quality", "resolution": "Display Resolution", "window_mode": "Window Mode"}
REPORT_SHOWN = ("Window Mode", "Display Resolution", "Refresh Rate", "Graphics Quality", "Anti-Aliasing",
                "V-SYNC", "Framerate Lock", "Resolution Scale")
_OPTION = re.compile(r'option_name">\s*([^<]*?):?\s*</div>\s*<div class\s*=\s*"option_value[^"]*">\s*([^<]*?)\s*<')


_SECONDS = re.compile(r"const data = \[([\d., ]+)\]")        # its graph: the FPS of each second


def game_report(settings_path, since: Optional[float] = None, env=None) -> Optional[Dict[str, str]]:
    """{"Graphics Quality": "Low", "Average FPS": "129", ...} from the newest report the game wrote at or after
    since (seconds, time.time()); None when there is none. Read only. env: unused (the report sits next to this
    game's own settings file; only Cyberpunk 2077 needs it, to find a report filed elsewhere)."""
    folder = Path(settings_path).parent / REPORT_DIR
    try:
        found = [f for f in folder.glob("*/" + REPORT_NAME)
                 if since is None or os.path.getmtime(f) >= since - 1]
        if not found:
            return None
        text = max(found, key=os.path.getmtime).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    report: Dict[str, str] = {}
    for name, value in _OPTION.findall(text):
        report.setdefault(name.strip(), value.strip())
    seconds = _SECONDS.search(text)
    if report and seconds:
        report["seconds"] = seconds.group(1)
    return report or None


def _same(a, b) -> bool:
    return str(a).lower().replace(" ", "") == str(b).lower().replace(" ", "")


def report_mismatches(report: Dict[str, str], desired) -> Dict[str, tuple]:
    """{key: (wanted, what the game's report says)} for the settings the report shows."""
    out = {}
    for key, wanted in (desired or {}).items():
        label = REPORT_KEYS.get(key)
        if label is None or label not in report:
            continue
        shown = SHOWN.get(key, {}).get(str(wanted), wanted)
        if not _same(shown, report[label]):
            out[key] = (wanted, report[label])
    return out


OWN_NUMBERS = {"avg": "Average FPS", "min": "Minimum FPS", "max": "Maximum FPS", "frames": "Frames Rendered"}
REPORT_VERIFIES_SETTINGS = True     # this game ignores its forced settings file, so only its report shows what ran


def own_numbers(report: Dict[str, str]) -> Dict[str, float]:
    """The game's own result: average FPS over its benchmark; its minimum and maximum are per second (checked
    against PresentMon on 2026-10-23: per-second counts 109-175 for its 109 and 175)."""
    out = {}
    for key, label in OWN_NUMBERS.items():
        try:
            out[key] = float(report[label])
        except (KeyError, ValueError):
            continue
    if "avg" in out:
        out["cut"] = OWN_CUT
        try:
            out["seconds"] = [float(x) for x in report["seconds"].split(",")]
        except (KeyError, ValueError):
            pass
    return out


# NucBox K10, session 21 (2026-11-14): its per-second FPS is each second's frames over that second rounded down
# (that rule on PresentMon's frames gives its 60 numbers within 2 frames in all), and its average is whole: 28
# where the same seconds give 28.43 and PresentMon 29.04. So it reads up to 2 FPS under the app's
OWN_CUT = 2.0


def report_conditions(report: Dict[str, str]) -> List[str]:
    return [f"{name} (the game's report): {report[name]}" for name in REPORT_SHOWN if name in report]
