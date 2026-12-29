"""Far Cry 6 settings, the test conditions a game run keeps, and the richer game report (owner, 2026-10-23)."""

from types import SimpleNamespace

from app.automation.workload import WorkloadResult
from app.games import far_cry6 as fc6
from app.games.presets import GamePreset, plan_preset
from app.games.settings_file import game_conditions
from app.report import render_session_report

PROFILE = ('<GamerProfile>\n<RenderProfile GPU="0" VideoModeProfile="1" Quality="high" ResolutionScale="1" '
           'DxrReflections="0" DxrShadows="0" VSyncPreset="off">\n'
           '<VideoModeProfileFullscreen adapterIndex="0" windowMode="0" width="1920" height="1080" />\n'
           '<VideoModeProfileWindow windowMode="3" width="1920" height="1080" />\n</RenderProfile>\n'
           # its High preset as the game wrote it (2026-11-01)
           '<CustomQuality>\n<quality EnvironmentQuality="high" PostFxQuality="high" TextureQuality="high" '
           'VolumetricFogQuality="high" VolumetricCloudsQuality="high" WaterQuality="high" VegetationQuality="high" '
           'TerrainQuality="high" GeometryQuality="high" AmbientQuality="high" ShadowQuality="high" '
           'ShadowCinematicQuality="cinematic_pc" ResolutionQuality="" id="custom" />\n</CustomQuality>\n'
           '<ResolutionConfig FidelityFxSuperResolutionEnabled="0" FidelityFxSuperResolutionMode="0" />\n'
           '</GamerProfile>\n')


def test_far_cry_6_reads_and_changes_only_its_values():
    assert fc6.read_settings(PROFILE) == {
        "resolution": "1920x1080", "window_mode": "1", "preset": "High", "dxr_reflections": False,
        "dxr_shadows": False, "upscaler": "Off", "upscaler_mode": "Ultra Quality", "resolution_scale": "1",
        "vsync": "off"}
    wanted = GamePreset(ray_tracing="on", quality="ultra", upscaler="fsr", frame_gen="x2")
    # the game's Ultra is "ultrahigh" (seen 2026-10-23; a guessed "ultra" made it fall back to Low)
    requested, skipped = plan_preset(2369390, wanted, fc6.choices(PROFILE, {}))
    assert requested == {"dxr_reflections": True, "dxr_shadows": True, "preset": "Ultra", "upscaler": "FSR 1.0",
                         "resolution_scale": "1", "vsync": "off"}    # caps always off
    assert skipped == {"frame_gen": "the game has none"}
    for level in ("medium", "high", "ultra"):        # its ray tracing is on / off: a level is on (2026-11-17)
        assert plan_preset(2369390, GamePreset(ray_tracing=level), fc6.choices(PROFILE, {})) == (
            {"dxr_reflections": True, "dxr_shadows": True, "resolution_scale": "1", "vsync": "off"}, {})
    dlss = plan_preset(2369390, GamePreset(upscaler="dlss"), fc6.choices(PROFILE, {}))[1]
    assert dlss == {"upscaler": "the game has no such value; it offers: FSR 1.0, Off"}
    known = {}
    changes, refused = fc6.plan(PROFILE, requested, known)
    new = fc6.apply(PROFILE, changes)
    assert refused == {} and fc6.verify(new, requested) == {}
    ultra = ('Quality="high"', 'Quality="ultrahigh"')
    assert new == (PROFILE.replace(*ultra).replace('Reflections="0"', 'Reflections="1"')
                   .replace('DxrShadows="0"', 'DxrShadows="1"').replace('SuperResolutionEnabled="0"',
                                                                         'SuperResolutionEnabled="1"')
                   .replace('PostFxQuality="ultrahigh"', 'PostFxQuality="high"')
                   .replace('AmbientQuality="ultrahigh"', 'AmbientQuality="high"')
                   .replace('cinematic_pc', 'cinematic_ultra_pc'))


def test_far_cry_6_quality_writes_its_whole_preset():
    """Owner, 2026-11-01: each preset chosen in the game's menu, the game quit, its file read: the name and 12
    lines change together (Medium keeps Vegetation at high)."""
    assert fc6.choices(PROFILE, {})["preset"] == ["Low", "Medium", "High", "Ultra"]
    new = fc6.apply(PROFILE, fc6.plan(PROFILE, {"preset": "Medium"}, {})[0])
    assert 'Quality="medium" ' in new and 'VegetationQuality="high"' in new and 'WaterQuality="medium"' in new
    assert 'ResolutionQuality=""' in new and fc6.verify(new, {"preset": "Medium"}) == {}
    assert fc6.read_settings(new.replace('WaterQuality="medium"', 'WaterQuality="low"'))["preset"] == "Custom"


def test_far_cry_6_fsr_modes_are_its_own_four():
    """Owner, 2026-11-01: FSR had only on/off. Each mode chosen in the game's menu: Ultra Quality 0, Quality 1,
    Balanced 2, Performance 3; it has no Ultra Performance."""
    from app.games.presets import UPSCALER_MODES, game_values
    assert game_values(2369390, None, "upscaler_mode", UPSCALER_MODES)[1:] == [
        "ultra_quality", "quality", "balanced", "performance"]
    assert "ultra_quality" not in game_values(1174180, None, "upscaler_mode", UPSCALER_MODES)    # RDR2 has none
    requested, skipped = plan_preset(2369390, GamePreset(upscaler="fsr", upscaler_mode="balanced"),
                                     fc6.choices(PROFILE, {}))
    assert requested == {"upscaler": "FSR 1.0", "upscaler_mode": "Balanced", "resolution_scale": "1",
                         "vsync": "off"} and skipped == {}
    new = fc6.apply(PROFILE, fc6.plan(PROFILE, requested, {})[0])
    assert 'FidelityFxSuperResolutionEnabled="1" FidelityFxSuperResolutionMode="2"' in new


def test_far_cry_6_resolution_only_in_full_screen():
    windowed = PROFILE.replace('VideoModeProfile="1"', 'VideoModeProfile="0"')
    known = {"resolution": {"2560x1440": 0}}
    assert fc6.plan(PROFILE, {"resolution": "2560x1440"}, known)[1] == {}
    changes, refused = fc6.plan(windowed, {"resolution": "2560x1440"}, known)
    assert changes == [] and "not in full screen" in refused["resolution"]


def test_far_cry_6_takes_a_resolution_the_screen_offers_though_never_saved(monkeypatch):
    """Owner, 2026-11-18: 1920x1080 chosen for the GEEKOM's whole queue; Far Cry 6 had only saved 1280x720 and ran
    at 720."""
    from app.games import screen_modes
    monkeypatch.setattr(screen_modes, "resolutions", lambda: {(1280, 720), (1920, 1080)})
    at720 = PROFILE.replace('width="1920" height="1080" />\n<VideoModeProfileWindow',
                            'width="1280" height="720" />\n<VideoModeProfileWindow')
    assert fc6.read_settings(at720)["resolution"] == "1280x720"
    assert "1920x1080" in fc6.choices(at720, {})["resolution"]
    changes, refused = fc6.plan(at720, {"resolution": "1920x1080"}, {})
    assert refused == {} and [c.new for c in changes] == ["1920x1080"]
    assert fc6.read_settings(fc6.apply(at720, changes))["resolution"] == "1920x1080"
    assert "resolution" in fc6.plan(at720, {"resolution": "3840x2160"}, {})[1]      # not on the screen: refused


def test_the_conditions_come_from_the_games_file_and_the_screen(tmp_path):
    folder = tmp_path / "My Games" / "Far Cry 6"
    folder.mkdir(parents=True)
    (folder / "gamerprofile.xml").write_text(PROFILE.replace('DxrShadows="0"', 'DxrShadows="1"'), encoding="utf-8")
    items = game_conditions(2369390, "1920x1080 at 60 Hz", env={"PCBM_DOCUMENTS": str(tmp_path)},
                            screen=lambda: {"native": (1920, 1080), "name": None, "sizes": None})
    assert items[:4] == ["Screen mode during the benchmark: 1920x1080 at 60 Hz", "Resolution: 1920x1080",
                         "Window mode: Full screen", "Quality preset: High"]
    assert "Ray traced shadows: On" in items and "Upscaler: Off" in items
    assert "Frame generation: the game has none" in items
    unknown = game_conditions(286690, None, env={})            # Metro 2033 Redux: its benchmark has its own window
    assert unknown[0].startswith("Resolution: not read") and len(unknown) == 4


def test_the_conditions_go_on_completed_runs_only():
    from app.ui.frame_capture_panel import add_conditions
    done = SimpleNamespace(result=WorkloadResult("completed", score=60.0, note="Proof screenshot: x.png"))
    bad = SimpleNamespace(result=WorkloadResult("invalid", error="no"))
    add_conditions(SimpleNamespace(windows=[done, bad]), ["Resolution: 1920x1080"], {"preset": "ultra"})
    assert done.result.note == "Proof screenshot: x.png; Settings used: Resolution: 1920x1080; Forced: preset ultra"
    assert bad.result.note is None


def test_the_game_report_shows_conditions_the_results_screen_and_charts(tmp_path):
    shot = tmp_path / "benchmark_result.png"
    shot.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 10)
    run = {"benchmark_name": "fc6", "benchmark_type": "game", "status": "completed", "score": 71.0, "unit": "FPS",
           "run_index": 1, "is_warmup": False, "is_test": False,
           "note": f"Proof screenshot: {shot}; Settings used: Screen mode during the benchmark: 1920x1080 at 60 Hz, "
                   "Ray tracing: not in the game's file",
           "series": {"fps": {"unit": "FPS", "points": [[1, 70], [2, 72], [3, 71]]},
                      "tel_gpu0_temperature": {"unit": "C", "points": [[0, 60], [1, 65]]},
                      "tel_cpu_load": {"unit": "%", "points": [[0, 40], [1, 45]]}}}
    export = {"session": {"id": 1, "name": "s"}, "runs": [run],
              "summaries": {"fc6": {"included": 1, "stats": {"mean": 71.0}}}, "metric_summaries": {},
              "manifest": {"benchmarks": [{"name": "fc6", "display_name": "Far Cry 6"}]}}
    page = render_session_report(export)
    game = page[page.index("Game results"):]
    assert "<h4>Test conditions</h4>" in game
    assert "<tr><th>Screen mode during the benchmark</th><td>1920x1080 at 60 Hz</td></tr>" in game
    assert "The game&#x27;s own result" in game or "The game's own result" in game
    assert "Frames per second" in game and "Temperature" in game and "Load" in game


GAME_REPORT = ('<div class = "option"> <div class = "option_name">Average FPS:</div>\n'
               '<div class = "option_value avg">129</div></div>\n'
               '<div class = "option_name">Window Mode:</div> <div class = "option_value">Fullscreen</div>\n'
               '<div class = "option_name">Display Resolution:</div> <div class = "option_value">1920 x 1080</div>\n'
               '<div class = "option_name">Graphics Quality:</div> <div class = "option_value">Low</div>\n')


def _game_folder(tmp_path, report=GAME_REPORT, profile=PROFILE):
    folder = tmp_path / "My Games" / "Far Cry 6"
    (folder / "benchmarks" / "benchmark 2026-10-23_13-16-08").mkdir(parents=True)
    (folder / "gamerprofile.xml").write_text(profile, encoding="utf-8")
    if report:
        (folder / "benchmarks" / "benchmark 2026-10-23_13-16-08" / "result.html").write_text(report, encoding="utf-8")
    return folder


def test_the_games_own_report_is_read_and_compared(tmp_path):
    folder = _game_folder(tmp_path)
    report = fc6.game_report(folder / "gamerprofile.xml")
    assert report == {"Average FPS": "129", "Window Mode": "Fullscreen", "Display Resolution": "1920 x 1080",
                      "Graphics Quality": "Low"}
    assert fc6.game_report(folder / "gamerprofile.xml", since=4102444800) is None     # older than the run
    assert fc6.report_mismatches(report, {"preset": "Ultra", "resolution": "1920x1080", "window_mode": "1",
                                          "dxr_shadows": True}) == {"preset": ("Ultra", "Low")}


def test_a_setting_the_game_ignored_fails_the_check_after_the_run(tmp_path):
    """The game ran at Low while its file still held what was written: the file alone passed (2026-10-23)."""
    _game_folder(tmp_path)
    data = tmp_path / "data"
    data.mkdir()
    from app.games.settings_file import ForcedSettings
    forced = ForcedSettings(2369390, {"preset": "Ultra"}, tmp_path / "run", data,
                            env={"PCBM_DOCUMENTS": str(tmp_path)})
    forced.apply()
    forced.started = 0                                   # the report above counts as this run's
    rec = forced.finish()
    assert rec.mismatch_after_run == {"preset": ["Ultra", "Low"]} and not rec.verified and rec.restored


def test_the_conditions_come_from_the_games_own_report(tmp_path):
    _game_folder(tmp_path)
    items = game_conditions(2369390, None, env={"PCBM_DOCUMENTS": str(tmp_path)}, since=0)
    assert "Graphics Quality (the game's report): Low" in items
    assert "Display Resolution (the game's report): 1920 x 1080" in items
    assert not any(i.startswith("Quality preset:") for i in items)       # the file's value is not what it used


def test_the_games_own_numbers_are_read_from_its_report(tmp_path):
    from app.games.settings_file import game_own_result
    _game_folder(tmp_path, report=GAME_REPORT.replace("Average FPS:</div>", "Average FPS:</div>") + (
        '<div class = "option_name">Minimum FPS:</div> <div class = "option_value min">109</div>\n'
        '<div class = "option_name">Maximum FPS:</div> <div class = "option_value">175</div>\n'))
    assert game_own_result(2369390, 0, env={"PCBM_DOCUMENTS": str(tmp_path)}) == {
        "avg": 129.0, "min": 109.0, "max": 175.0, "cut": 2.0}
    report = GAME_REPORT + "<script> const data = [184,171,109]; const time = 3;</script>"      # its graph
    assert fc6.own_numbers(fc6.game_report(_game_folder(tmp_path / "b", report=report) / "gamerprofile.xml"))[
        "seconds"] == [184.0, 171.0, 109.0]
    assert game_own_result(2369390, 4102444800, env={"PCBM_DOCUMENTS": str(tmp_path)}) is None
    assert game_own_result(750920, 0, env={}) is None               # a game whose report the app cannot read


def test_the_written_report_shows_the_scene_of_a_game_without_a_benchmark(tmp_path):
    from app.test_report import render_test_report
    shot = tmp_path / "scene.png"
    shot.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 10)
    unread = "not read (the app reads this game's settings file only for the games it can set)"
    run = {"benchmark_name": "frames_gow", "benchmark_type": "game", "status": "completed", "score": 160.0, "unit": "FPS",
           "run_index": 1, "is_warmup": False, "is_test": False, "metrics": {},
           "note": f"Scene: a still scene, keyboard and mouse not touched, 60 s per run after the first 120 s; "
                   f"Scene shot: {shot}; Settings used: Resolution: {unread}, Upscaler: {unread}, Ray tracing: {unread}"}
    export = {"session": {"id": 1, "name": "s"}, "runs": [run], "summaries": {}, "metric_summaries": {},
              "manifest": {"benchmarks": [{"name": "frames_gow", "display_name": "God of War"}]}}
    page = render_test_report(export)
    for missing in ("not in the game's file", "the game has none"):       # DOOM, s221
        run2 = dict(run, note=run["note"].replace(unread, missing))
        assert 'class="sub game"' not in render_test_report(dict(export, runs=[run2]))
    assert "one scene, not the whole game" in page and "Measured in a still scene" in page
    assert "background-image:url(data:image/png;base64," in page
    assert 'class="sub game"' not in page and "<td>not read (" in page      # in the table, not under the title


def test_the_title_says_the_ray_tracing_level():
    """Cyberpunk with path tracing says "Ray tracing: Off" itself: the title said nothing of it (2026-12-29)."""
    from app.test_report import render_test_report
    for level, own in (("Overdrive", "Ray tracing: Off, Path tracing: On"), ("Psycho", "Ray tracing: On, Path tracing: Off"),
                       ("Off", "Ray tracing: Off, Path tracing: Off")):
        run = {"benchmark_name": "cyberpunk2077_benchmark", "benchmark_type": "game", "status": "completed", "score": 50.0,
               "unit": "FPS", "run_index": 1, "is_warmup": False, "is_test": False, "metrics": {},
               "note": f"Settings used: Resolution: 1920x1080, Preset: Custom, Upscaler: Off, Frame generation: Off, {own}, "
                       f"Game version: 2.51; Forced: resolution 1920x1080, upscaler Off, ray_tracing {level}, preset Ultra"}
        page = render_test_report({
            "session": {"id": 1, "name": "s"}, "runs": [run], "summaries": {}, "metric_summaries": {}, "manifest": {
                "benchmarks": [{"name": run["benchmark_name"], "display_name": "Cyberpunk 2077 built-in benchmark"}]}})
        title = page.split('class="sub game">')[1].split("</p>")[0]
        assert (f"Ray tracing {level}" in title) if level != "Off" else ("Ray tracing" not in title)
