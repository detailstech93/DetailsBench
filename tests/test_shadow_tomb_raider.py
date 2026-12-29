"""Shadow of the Tomb Raider settings in the registry (owner, 2026-10-23: it was missing from the game settings)."""

from app.games import shadow_tomb_raider as sotr
from app.games.presets import GamePreset, game_values, plan_preset
from app.games.settings_file import adapter_for

# values read on this PC on 2026-10-23 (a few of them)
REG = {"FullscreenWidth": 1920, "FullscreenHeight": 1080, "Fullscreen": 1, "ExclusiveFullscreen": 0,
       "EnableDX12": 1, "RayTracing": 0, "DLSS": 3, "XESS": 0, "CAS": 0, "TextureQuality": 2, "MotionBlur": 1}


def test_shadow_of_the_tomb_raider_is_read_and_changed_in_its_registry_key():
    adapter = adapter_for(750920)
    assert adapter.base == "registry" and adapter.relative_path.endswith(r"Shadow of the Tomb Raider\Graphics")
    now = sotr.read_settings(REG)
    assert now["resolution"] == "1920x1080" and now["dlss"] == "Quality" and now["xess"] == 0
    assert now["fullscreen"] is True and now["ray_tracing"] == "Off" and "preset" not in now
    known = sotr.merge_indices({}, {"resolution": {"2560x1440": 0}})
    changes, refused = sotr.plan(REG, {"resolution": "2560x1440", "dlss": "Balanced", "xess": 1}, known)
    assert refused == {"xess": sotr._rt.NOT_SEEN}
    new = sotr.apply(REG, changes)
    assert (new["FullscreenWidth"], new["FullscreenHeight"], new["DLSS"]) == (2560, 1440, 2) and REG["DLSS"] == 3
    assert sotr.verify(new, {"resolution": "2560x1440", "dlss": "Balanced"}) == {}
    assert sotr.plan(REG, {"dlss": "DLAA"}, known)[1] == {"dlss": "not one of: " + ", ".join(sotr.DLSS)}


def test_a_preset_writes_every_one_of_its_settings_and_is_read_back():
    high = dict(zip(sotr.PRESET_VALUES, sotr.PRESETS["High"]), **REG)
    assert sotr.read_settings(high)["preset"] == "High"
    assert sotr.read_settings(dict(high, Tessellation=0))["preset"] == "Custom"
    changes, refused = sotr.plan(high, {"preset": "Highest", "ray_tracing": "Ultra"}, {})
    new = sotr.apply(high, changes)
    assert not refused and new["TextureQuality"] == 3 and new["ScreenSpaceContactShadows"] == 1 and new["RayTracing"] == 3
    assert sotr.read_settings(new)["preset"] == "Highest" and sotr.verify(new, {"preset": "Highest"}) == {}


def test_the_dialog_offers_what_was_matched_with_the_owner():
    high = dict(zip(sotr.PRESET_VALUES, sotr.PRESETS["High"]), **REG)
    offered = sotr.choices(high, {})
    preset = GamePreset(resolution="1920x1080", upscaler="dlss", ray_tracing="on", quality="ultra")
    assert plan_preset(750920, preset, offered) == (
        {"resolution": "1920x1080", "dlss": "Quality", "ray_tracing": "Ultra", "preset": "Highest",
         "exclusive_fullscreen": False}, {})
    assert plan_preset(750920, GamePreset(upscaler="off", ray_tracing="off", quality="low"), offered)[0] == {
        "dlss": "Off", "ray_tracing": "Off", "preset": "Low", "exclusive_fullscreen": False}
    assert game_values(750920, offered, "upscaler", ["off", "dlss", "fsr", "xess"]) == ["off", "dlss"]
    assert game_values(750920, offered, "quality", ["low", "medium", "high", "ultra"]) == ["low", "medium", "high", "ultra"]
    assert game_values(750920, offered, "frame_gen", ["x2"]) is None
    from app.games import presets
    assert game_values(750920, offered, "quality", list(presets.QUALITIES[1:])) == [
        "lowest", "low", "medium", "high", "highest"]
    assert game_values(750920, offered, "ray_tracing", list(presets.RAY_TRACING[1:])) == ["off", "medium", "high", "ultra"]
    assert game_values(1091500, None, "ray_tracing", list(presets.RAY_TRACING[1:])) == ["off", "on"]
    assert "lowest" not in game_values(1091500, None, "quality", list(presets.QUALITIES[1:]))


def test_each_game_lists_its_own_ray_tracing_levels():
    """Owner 2026-12-17: Far Cry 6 listed "Medium" for its on/off ray tracing, and Cyberpunk lacked its Low."""
    from app.games import cyberpunk2077 as cp, presets
    levels = list(presets.RAY_TRACING[1:])
    assert game_values(1091500, {"ray_tracing": list(cp.RT_LEVELS)}, "ray_tracing", levels) == [
        "off", "low", "medium", "ultra", "psycho", "overdrive"]
    # "On" stays Ultra, and a game with only on / off is on for both (its earlier results stay comparable)
    def asked(app_id, level, offered):
        return plan_preset(app_id, GamePreset(ray_tracing=level), offered)[0]
    assert [asked(1091500, x, {"ray_tracing": list(cp.RT_LEVELS)})["ray_tracing"] for x in ("on", "psycho", "overdrive")
            ] == ["Ultra", "Psycho", "Overdrive"]
    assert asked(2369390, "overdrive", {"dxr_reflections": [True, False], "dxr_shadows": [True, False]}) == {
        "dxr_reflections": True, "dxr_shadows": True}
    assert game_values(2369390, None, "ray_tracing", levels) == ["off", "on"]
    assert [v for v, _ in presets.page_game_lists(2369390, None)["ray_tracing"]] == ["off", "on"]
    # one level for several games still turns Far Cry 6's ray tracing on (owner 2026-11-17)
    for level in ("low", "ultra"):
        assert presets.missing(2369390, None, GamePreset(ray_tracing=level)) == []
        assert plan_preset(2369390, GamePreset(ray_tracing=level), {"dxr_reflections": [True, False],
                                                                     "dxr_shadows": [True, False]})[0][
            "dxr_reflections"] is True
    # Shadow of the Tomb Raider has no Low: it is not listed
    assert "low" not in game_values(750920, None, "ray_tracing", levels)


def test_a_resolution_the_screen_offers_is_written_in_exclusive_full_screen(monkeypatch):
    from app.games import screen_modes
    monkeypatch.setattr(sotr._rt, "_desktop", lambda: "1920x1080")
    monkeypatch.setattr(screen_modes, "resolutions", lambda: {(1920, 1080), (2560, 1440)})
    assert "2560x1440" in sotr.choices(REG, {})["resolution"]
    changes, refused = sotr.plan(REG, {"resolution": "2560x1440"}, {})
    new = sotr.apply(REG, changes)
    assert not refused and (new["FullscreenWidth"], new["ExclusiveFullscreen"]) == (2560, 1)
    assert sotr.plan(REG, {"resolution": "3840x2160"}, {})[1] == {"resolution": sotr._rt.NOT_SEEN}
    assert [c.key for c in sotr.plan(REG, {"dlss": "Off"}, {})[0]] == ["dlss"]
    windowed_full = dict(REG, FullscreenWidth=1280, FullscreenHeight=720)       # the screen already has 1080p:
    changes, _ = sotr.plan(windowed_full, {"resolution": "1920x1080"}, {"resolution": {"1920x1080": 0}})
    assert [c.key for c in changes] == ["resolution"]                          # full screen kept as it is


def test_what_was_written_is_kept_in_the_run_folder(tmp_path):
    import json
    from app.games.settings_file import RECORD_NAME, ForcedSettings

    class Store:
        where, backup_suffix, writable = "registry", ".json", True
        data = dict(REG)
        def exists(self): return True
        def read(self): return dict(self.data)
        def write(self, d): self.data = dict(d)
        def save_backup(self, path): path.write_text(json.dumps(self.data))
        def restore(self, path): self.data = json.loads(path.read_text())

    forced = ForcedSettings(750920, {"dlss": "Off"}, tmp_path / "run", tmp_path / "data")
    forced.store = Store()
    forced.apply()
    kept = json.loads((tmp_path / "run" / RECORD_NAME).read_text(encoding="utf-8"))
    assert kept["changed"] == ["dlss"] and kept["requested"] == {"dlss": "Off"}


def test_the_dlss_mode_is_chosen_only_with_dlss_on():
    from app.games import presets
    offered = sotr.choices(REG, {})
    assert game_values(750920, offered, "upscaler_mode", list(presets.UPSCALER_MODES[1:])) == [
        "quality", "balanced", "performance", "ultra_performance"]
    assert game_values(397540, None, "upscaler_mode", list(presets.UPSCALER_MODES[1:])) is None      # BL3: none
    on = presets.game_preset("upscaling", "dlss", "off", presets.KEEP, presets.KEEP, presets.KEEP, "performance")
    assert plan_preset(750920, on, offered)[0] == {"dlss": "Performance", "exclusive_fullscreen": False}
    off = presets.game_preset("raw", "dlss", "off", presets.KEEP, presets.KEEP, presets.KEEP, "performance")
    assert off.upscaler_mode == presets.KEEP and plan_preset(750920, off, offered)[0] == {"dlss": "Off", "ray_tracing": "Off",
                                                                                   "exclusive_fullscreen": False}
    assert presets.GamePreset.from_dict(on.to_dict()) == on


def test_the_dialog_offers_only_resolutions_the_screen_has(monkeypatch):
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from app.games import presets, screen_modes
    from app.ui.run_tests import PresetBox
    monkeypatch.setattr(screen_modes, "resolutions", lambda: {(1280, 720), (1920, 1080)})
    box = PresetBox([("750920", "SOTTR")], {"750920": (sotr.choices(REG, {}), None)}, presets.GamePreset())
    combo = box.combos["resolution"]
    assert [combo.itemData(i) for i in range(combo.count())] == ["1280x720", "1920x1080", presets.KEEP]


def test_the_remote_page_gets_each_games_own_lists():
    from app.games import presets
    lists = presets.page_game_lists(750920, sotr.choices(REG, {}), {(1280, 720), (1920, 1080)})
    assert [v for v, _ in lists["qualities"]] == ["lowest", "low", "medium", "high", "highest"]
    assert [v for v, _ in lists["ray_tracing"]] == ["off", "medium", "high", "ultra"]
    assert [v for v, _ in lists["upscaler_modes"]][:2] == ["quality", "balanced"]
    assert [v for v, _ in lists["resolutions"]] == ["1280x720", "1920x1080"]
    assert lists["upscalers"] == ["off", "dlss"] and lists["frame_gens"] is None
    rdr2 = presets.page_game_lists(1174180, None, None)
    assert rdr2["ray_tracing"] == [] and rdr2["upscalers"] == ["off", "dlss", "fsr"]
    page = {"mode": "upscaling", "upscaler": "dlss", "upscaler_mode": "balanced", "quality": "highest",
            "ray_tracing": "medium", "resolution": "1920x1080"}
    assert presets.from_page(page).upscaler_mode == "balanced"
    assert presets.from_page(dict(page, mode="raw")).upscaler_mode == presets.KEEP


def test_settings_changed_outside_the_app_are_written_again_before_each_run(tmp_path):
    # owner's laptop, 2026-11-14: NVIDIA App set SOTTR to RT Ultra and DLSS Quality 5 s after the app wrote it
    import json
    from app.games.settings_file import ForcedSettings

    class Store:
        where, backup_suffix, writable = "registry", ".json", True
        data = dict(REG)
        def exists(self): return True
        def read(self): return dict(self.data)
        def write(self, d): self.data = dict(d)
        def save_backup(self, path): path.write_text(json.dumps(self.data))
        def restore(self, path): self.data = json.loads(path.read_text())

    forced = ForcedSettings(750920, {"dlss": "Off", "ray_tracing": "Off"}, tmp_path / "run", tmp_path / "data")
    forced.store = store = Store()
    forced.apply()
    assert forced.rewrite() == ("", None) and forced.check() is None
    store.data.update(RayTracing=3, DLSS=3)                     # another program, between two runs
    note, problem = forced.rewrite()
    assert problem is None and "set back to 'Off'" in note and "ray_tracing was 'Ultra'" in note
    assert store.data["RayTracing"] == 0 and store.data["DLSS"] == 0 and forced.check() is None
    store.data.update(RayTracing=3)                             # during a run
    assert "ray_tracing was 'Ultra', not 'Off'" in forced.check()
    forced.finish()
    assert store.data["RayTracing"] == 0 and store.data["DLSS"] == 3     # the user's own put back


def test_exclusive_fullscreen_and_anti_aliasing_are_held_the_same_every_run():
    """Laptop s160, 2026-11-27: exclusive fullscreen on and AA 0 against 50 runs with off and 2 (195 vs 174 FPS)."""
    now = dict(REG, ExclusiveFullscreen=1, AA=0)
    offered = sotr.choices(now, {"anti_aliasing": {"2": "seen"}})
    requested = plan_preset(750920, GamePreset(upscaler="off", ray_tracing="off"), offered)[0]
    assert requested["exclusive_fullscreen"] is False and requested["anti_aliasing"] == 2
    new = sotr.apply(now, sotr.plan(now, requested, {"anti_aliasing": {"2": "seen"}})[0])
    assert new["ExclusiveFullscreen"] == 0 and new["AA"] == 2
    # AA 2 never seen in this game's file: its number is not written blind
    assert "anti_aliasing" not in plan_preset(750920, GamePreset(upscaler="off"), sotr.choices(now, {}))[0]
