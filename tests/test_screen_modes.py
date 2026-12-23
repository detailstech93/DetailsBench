"""A forced game resolution the screen does not offer is refused before the launch (owner, 2026-10-23: Cyberpunk
2077 asked 2560x1440 on a 1920x1080 screen ran the whole benchmark at 1024x768 and was stored as invalid)."""

import json

from app.games import screen_modes
from app.games.settings_file import ForcedSettings
from app.simulation.script import settings_problem
from tests.test_game_settings_file import APP, env, option  # noqa: F401  (env is a fixture)

SCREEN = {(1280, 720), (1920, 1080), (1600, 1024)}


def test_refusal_names_the_screen_s_largest_mode():
    assert screen_modes.parse("2560x1440") == (2560, 1440) and screen_modes.parse(" 1920 × 1080 ") == (1920, 1080)
    assert screen_modes.parse("Native") is None
    why = screen_modes.refusal("2560x1440", SCREEN)
    assert "does not offer 2560x1440" in why and "largest mode is 1920x1080" in why
    assert screen_modes.refusal("1920x1080", SCREEN) is None
    assert screen_modes.refusal("2560x1440", None) is None          # unknown: the check after the run is left
    assert screen_modes.refusal("Native", SCREEN) is None


def test_the_game_does_not_start_with_a_resolution_the_screen_lacks(env, monkeypatch):
    e, path, data_dir, run_dir = env
    before = path.read_bytes()
    monkeypatch.setattr(screen_modes, "resolutions", lambda: SCREEN)
    rec = ForcedSettings(APP, {"resolution": "2560x1440", "dlss_frame_gen": False}, run_dir, data_dir, env=e).apply()
    assert "does not offer 2560x1440" in rec.refused["resolution"] and rec.changed == ["dlss_frame_gen"]
    assert settings_problem(rec).startswith("settings not set: resolution: the screen does not offer")
    assert option(path, "Resolution")["value"] == "2560x1440" and path.read_bytes() != before   # only frame gen written


def test_an_offered_resolution_goes_on(env, monkeypatch):
    e, path, data_dir, run_dir = env
    monkeypatch.setattr(screen_modes, "resolutions", lambda: SCREEN | {(2560, 1440)})
    rec = ForcedSettings(APP, {"resolution": "2560x1440"}, run_dir, data_dir, env=e).apply()
    assert rec.refused == {} and settings_problem(rec) is None
    assert json.loads(path.read_text(encoding="utf-8"))


def test_this_pc_s_modes_are_read_only_on_windows(monkeypatch):
    monkeypatch.setattr(screen_modes.sys, "platform", "linux")
    assert screen_modes.resolutions() is None and screen_modes.refresh_rates() is None


# the GEEKOM's `xrandr` on Fedora 45 KDE (XWayland, 2026-11-19), a few lines left out
XRANDR = """Screen 0: minimum 16 x 16, current 1920 x 1080, maximum 32767 x 32767
HDMI-A-1 connected primary 1920x1080+0+0 (normal left inverted right x axis y axis) 531mm x 299mm
   1920x1080     59.96*+
   1440x1080     59.99
   1400x1050     59.98
   1280x1024     59.89
   1280x960      59.94
   1152x864      59.96
   1024x768      59.92
   800x600       59.86
   640x480       59.38
   1680x1050     59.95
   1440x900      59.89
   1280x800      59.81
   1152x720      59.97
   960x600       59.63
   1600x900      59.95
   1368x768      59.88
   1280x720      59.86
   1024x576      59.90
"""


def test_a_proton_game_s_modes_match_the_position_cyberpunk_saved():
    from app.games.cyberpunk2077 import screen_positions
    modes = screen_modes.proton_modes(XRANDR)
    sizes = {(w, h) for w, h, _ in modes}
    assert (1920, 800) in sizes and (1440, 960) in sizes and (2560, 1440) not in sizes   # Proton's own, if they fit
    assert (1024, 576) not in sizes and (640, 480) in sizes and (1920, 1080, 60) in modes
    data = {"data": [{"group_name": "/video/display", "options": [
        {"name": "Resolution", "type": "string_list", "value": "1920x1080", "index": 15}]}]}
    positions = screen_positions(data, sizes)
    assert positions["1920x1080"] == 15 and positions["1280x720"] == 3
    assert screen_modes.proton_modes("Screen 0: no modes") is None


def test_screen_own_size_from_xrandr_is_the_preferred_mode_not_a_bigger_one():
    from app.games.screen_modes import native_from_xrandr
    text = ("Screen 0: minimum 16 x 16, current 3840 x 2160, maximum 32767 x 32767\n"
            "HDMI-1 connected 1920x1080+1920+0\n   1920x1080     60.00 +  50.00\n   1280x720      60.00\n"
            "eDP-1 connected primary 3840x2160+0+0\n   3840x2160     60.00*\n   1920x1080     60.00 +\n")
    assert native_from_xrandr(text) == (1920, 1080)          # the primary's preferred mode, not its scaled one
    assert native_from_xrandr("HDMI-1 disconnected\n") is None


def test_bigger_than_the_screen_hint_names_the_dsr_factor_or_vsr():
    from app.games.screen_modes import bigger_hint, drawn_bigger, dsr_factor
    full_hd = {(1920, 1080), (1280, 720)}
    hint = bigger_hint(full_hd, (1920, 1080), "NVIDIA GeForce RTX 4070", "win32")
    assert "this screen is 1920x1080" in hint and "1.78x (2560x1440), 4.00x (3840x2160)" in hint
    assert "Virtual Super Resolution" in bigger_hint(full_hd, (1920, 1080), "AMD Radeon(TM) Graphics", "win32")
    assert "no setting" in bigger_hint(full_hd, (1920, 1080), "Intel(R) UHD Graphics", "win32")
    assert "not built for Linux" in bigger_hint(full_hd, (1920, 1080), None, "linux")
    assert bigger_hint(full_hd | {(2560, 1440), (3840, 2160)}, (1920, 1080), "NVIDIA", "win32") is None
    assert bigger_hint(None, None, "NVIDIA", "win32") is None                   # screens unknown: nothing hidden
    wide = bigger_hint({(2560, 1600)}, (2560, 1600), "NVIDIA", "win32")          # 1440p fits; 4K is another shape
    assert "3840x2160 cannot be reached with DSR" in wide and "2560x1440" not in wide and "DSR - Factors" not in wide
    assert dsr_factor((3840, 2160), (2560, 1440)) == 2.25 and dsr_factor((3840, 2160), (2560, 1600)) is None
    assert drawn_bigger("3840x2160 at 60 Hz", (1920, 1080)) == (
        " (drawn bigger than the screen's own 1920x1080 and scaled down to it: DSR / VSR)")
    assert drawn_bigger("1920x1080 at 60 Hz", (1920, 1080)) == "" and drawn_bigger("3840x2160", None) == ""


def _edid(name: str, dtd_size, vics) -> bytes:
    """A small EDID: a base block with one detailed timing and the name, and a CTA-861 block with video codes."""
    base = bytearray(128)
    base[:8] = bytes([0, 255, 255, 255, 255, 255, 255, 0])
    w, h = dtd_size
    base[54:72] = bytes([0x02, 0x3A, w & 0xFF, 0, (w >> 8) << 4, h & 0xFF, 0, (h >> 8) << 4] + [0] * 10)
    base[72:90] = bytes([0, 0, 0, 0xFC, 0]) + (name.encode() + b"\n").ljust(13, b" ")
    base[90:108] = bytes([0, 0, 0, 0x10, 0] + [0] * 13)
    base[108:126] = bytes([0, 0, 0, 0x10, 0] + [0] * 13)
    base[126] = 1
    ext = bytearray(128)
    ext[0], ext[1] = 0x02, 3
    block = bytes([(2 << 5) | len(vics)] + list(vics))
    ext[4:4 + len(block)] = block
    ext[2] = 4 + len(block)
    return bytes(base + ext)


def test_edid_gives_the_screens_own_name_and_sizes_with_4k_from_its_video_codes():
    from app.games.screen_modes import edid_info
    comet = edid_info(_edid("GL-RM1", (1920, 1080), [16, 95, 4]))           # 4K30 only as a video code
    assert comet == {"name": "GL-RM1", "sizes": {(1920, 1080), (3840, 2160), (1280, 720)}}
    assert edid_info(b"not an edid") is None


def test_report_names_the_screen_and_says_dsr_only_for_a_size_the_screen_lacks():
    from app.games.screen_modes import screen_text
    comet = {"native": (1920, 1080), "name": "GL-RM1", "sizes": {(1920, 1080), (3840, 2160)}}
    assert screen_text("3840x2160 at 30 Hz", comet) == "3840x2160 at 30 Hz on GL-RM1"     # the KVM's own 4K
    leaf = {"native": (1920, 1080), "name": "LeafKVM", "sizes": {(1920, 1080), (1280, 720)}}
    assert screen_text("2560x1440 at 60 Hz", leaf) == ("2560x1440 at 60 Hz on LeafKVM (drawn bigger than the "
                                                       "screen's own 1920x1080 and scaled down to it: DSR / VSR)")
    assert screen_text("1920x1080 at 60 Hz", None) == "1920x1080 at 60 Hz"


def test_a_size_the_screen_announces_beyond_its_own_is_not_offered_but_a_dsr_size_is():
    """Owner 2026-12-21: the LeafKVM announces 1440p and 4K on a 1080p screen and goes black at 1440p."""
    kvm = {"native": (1920, 1080), "name": "LeafKVM", "sizes": {(1920, 1080), (1280, 720), (2560, 1440), (3840, 2160)}}
    assert screen_modes.beyond_screen("2560x1440", kvm) and screen_modes.beyond_screen("3840x2160", kvm)
    assert not screen_modes.beyond_screen("1920x1080", kvm) and not screen_modes.beyond_screen("1280x720", kvm)
    plain = dict(kvm, sizes={(1920, 1080), (1280, 720)})        # 1440p only from DSR: drawn by the card, kept
    assert not screen_modes.beyond_screen("2560x1440", plain)
    assert not screen_modes.beyond_screen("2560x1440", None)     # unknown screen: nothing hidden
    assert not screen_modes.beyond_screen("2560x1440", dict(kvm, sizes=None))


def test_fsr_frame_generation_takes_the_desktops_resolution_not_the_files(env, monkeypatch):
    """Olares One 2026-12-23: the desktop had the chosen 1440p, the game's file its own 1080p: "settings not written
    as asked: resolution", 7 runs. On another desktop the reason names the one to choose."""
    e, path, data_dir, run_dir = env
    dyn = {"type": "string_list", "is_dynamic": True}
    path.write_text(json.dumps({"version": 140, "data": [
        {"group_name": "/graphics/presets", "options": [
            dict(dyn, name="FrameGeneration", value="Off", index=0),
            {"name": "DLSSFrameGen", "type": "bool", "value": False},
            {"name": "FSR3_FrameGeneration", "type": "bool", "value": False}]},
        {"group_name": "/video/display", "options": [
            dict(dyn, name="WindowMode", value="BorderlessWindowed", index=1),
            dict(dyn, name="Resolution", value="1920x1080", index=13)]}]}), encoding="utf-8")
    asked = {"resolution": "2560x1440", "frame_gen": "FSR x2"}
    monkeypatch.setattr(screen_modes, "resolutions", lambda: SCREEN | {(2560, 1440)})
    monkeypatch.setattr(screen_modes, "desktop_resolution", lambda: "2560x1440")
    forced = ForcedSettings(APP, asked, run_dir, data_dir, env=e)
    assert settings_problem(forced.apply()) is None
    assert option(path, "FrameGeneration")["value"] == "FSR3" and option(path, "Resolution")["value"] == "1920x1080"
    assert forced.check() is None and not forced.finish().mismatch_after_run
    monkeypatch.setattr(screen_modes, "desktop_resolution", lambda: "1920x1080")
    why = settings_problem(ForcedSettings(APP, asked, run_dir, data_dir, env=e).apply())
    assert why.startswith("settings not set: resolution: FSR frame generation") and "Choose 1920x1080" in why
