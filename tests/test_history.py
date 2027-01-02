"""Earlier runs of the same tests on the same PC in the report (REAL temporary database)."""

import time

import pytest

from app.database import Database
from app.export import build_session_export
from app.history import earlier_comparisons, pc_key
from app.report import _earlier_section

ENV = {"cpu": {"value": "Test CPU 9000"}, "gpu": {"value": ["GPU B", "GPU A"]}, "ram_gb": {"value": 63.8},
       "os_family": {"value": "windows"}, "native_arch": {"value": "x64"}}


def manifest(env=ENV, version_runtime=None):
    return {"environment": env, "comparability": {"runtimes": [], "any_emulated": False}, "app": {}}


def session(db, scores, env=ENV, name="tool_a", version="1.0", is_test=False):
    sid = db.create_session(f"s{len(db.search_sessions(include_test=True))}", is_test=is_test)
    for i, score in enumerate(scores, 1):
        db.create_result(sid, name, "cpu", score, "pts", benchmark_version=version, run_index=i, is_test=is_test)
    db.save_session_manifest(sid, manifest(env))
    time.sleep(1.05)                    # created_at has one-second steps: keep the order clear
    return sid


def test_pc_key():
    assert pc_key(manifest()) == ("Test CPU 9000", ("GPU A", "GPU B"), 64, "windows")
    assert pc_key({"environment": {"cpu": {"value": None}}}) is None and pc_key(None) is None


def test_same_pc_earlier_sessions_are_compared_and_others_left_out(tmp_path):
    db = Database(str(tmp_path / "h.db"))
    first = session(db, [100.0, 102.0])
    session(db, [50.0], env=dict(ENV, cpu={"value": "Other CPU"}))          # another PC: never used
    session(db, [999.0], is_test=True)                                    # test data: not for a real session
    second = session(db, [104.0, 106.0])
    now = session(db, [110.0, 110.0])
    export = build_session_export(db, now)
    rows = export["earlier"]
    assert [r["benchmark"] for r in rows] == ["tool_a"] and rows[0]["unit"] == "points"   # saved as "pts", read with the one spelling
    assert [e["session_id"] for e in rows[0]["earlier"]] == [second, first]
    assert round(rows[0]["compare"]["delta_percent"], 2) == 4.76 and rows[0]["compare"]["status"] == "ok"
    html = _earlier_section(export)
    assert "<h2>Compared with earlier runs on this PC</h2>" in html and "+4.8%" in html
    assert "105.00 points" in html and "101.00" in html and "50.00" not in html
    first_export = build_session_export(db, first)
    assert first_export["earlier"] == [] and _earlier_section(first_export) == ""


def test_a_session_marked_run_again_is_left_out(tmp_path):
    """Owner 2026-12-23: 7-Zip's session with other programs busy (s223, 164,629) became the low end of "normal"."""
    from app.report import _earlier_section
    from app.run_report import against_this_pc
    from app.test_report import _before, _Test
    db = Database(str(tmp_path / "a.db"))

    def busy(sid):
        for run, share in zip(db.get_runs(sid), (3.0, 12.0)):
            db.save_result_metrics(run["id"], {"tel_cpu_other_avg": (share, "%")})
        return sid
    only_busy = busy(session(db, [90.0, 92.0]))
    now = build_session_export(db, session(db, [100.0, 102.0]))
    row, = now["earlier"]
    assert row["earlier"] == [] and [e["session_id"] for e in row["left_out"]] == [only_busy]
    t = _Test(now)
    assert "1 earlier session left out: marked Run again." in _before(t) and "first time" not in _before(t)
    assert against_this_pc(t) == ("no good earlier result", "") and _earlier_section(now) == ""
    good = now["session"]["id"]
    busy(session(db, [80.0, 82.0]))
    last = build_session_export(db, session(db, [104.0, 106.0]))
    row, = last["earlier"]
    assert [e["session_id"] for e in row["earlier"]] == [good] and len(row["left_out"]) == 2
    assert round(row["compare"]["delta_percent"], 1) == 4.0             # against the good one, not the newest
    page = _before(_Test(last))
    assert "2 earlier sessions left out: marked Run again." in page and "81" not in page and "91" not in page


def test_a_little_outside_the_earlier_range_is_still_normal(tmp_path):
    """s224's 7-Zip: 0.7 % under the earlier ones with runs 2.1 % apart. The summary said normal, its own report not."""
    from app.run_report import against_this_pc
    from app.test_report import _compare_facts, _Test
    db = Database(str(tmp_path / "n.db"))
    for scores in ([100.0] * 3, [101.0] * 3, [100.5] * 3):
        session(db, scores)
    for scores, short, long in (([97.5, 100.0, 100.5], "normal", "Normal for this PC"),
                                ([94.0] * 3, "5.4% slower than ever", "Slower than ever on this PC")):
        t = _Test(build_session_export(db, session(db, scores)))
        assert against_this_pc(t)[0] == short and long in _compare_facts(t)[0]


def test_one_earlier_session_says_if_the_gap_is_real(tmp_path):
    from app.run_report import against_this_pc
    from app.test_report import _compare_facts, _Test
    for n, (scores, short, word) in enumerate((([105.0, 105.5, 104.5], "5.0% faster than last", "real"),
                                ([105.0, 100.0, 104.0], "3.0% faster than last · too close to call", "too close to call"),
                                ([105.0], "5.0% faster than last · not known (1 run)", "not known (1 run)"))):
        db = Database(str(tmp_path / f"{n}.db"))
        session(db, [100.0, 100.5, 99.5])
        now = session(db, scores)
        export = build_session_export(db, now)
        t = _Test(export)
        assert against_this_pc(t) == (short, "") and f"· {word}</span>" in _compare_facts(t)[0]
        assert word in _earlier_section(export)


def test_a_new_major_version_is_not_comparable(tmp_path):
    db = Database(str(tmp_path / "v.db"))
    session(db, [100.0, 100.0], version="5.1")
    now = session(db, [200.0, 200.0], version="6.0")
    rows = earlier_comparisons(db, next(s for s in db.search_sessions() if s["id"] == now),
                               db.get_session_manifest(now), db.get_runs(now))
    assert rows[0]["compare"]["status"] == "not_comparable"
    assert "not comparable" in _earlier_section({"earlier": rows}) and "Major benchmark versions differ" in \
        _earlier_section({"earlier": rows})


def test_a_game_that_names_its_version_in_its_result_and_no_percent_against_other_settings(tmp_path):
    """Owner's Cyberpunk s233, 2026-12-23: "Benchmark version unknown" beside its own 2.51, and "242.4% faster"
    against sessions with frame generation."""
    from app.test_report import _before, _Test
    db = Database(str(tmp_path / "g.db"))

    def game(score, upscaler, version="2.51"):
        sid = db.create_session(f"s{len(db.search_sessions())}")
        for i in (1, 2):
            db.create_result(sid, "cyberpunk2077_builtin_benchmark", "game", score, "FPS", run_index=i,
                             note=f"Settings used: Upscaler: {upscaler}, Game version: {version}; Readings: the scene only")
        db.save_session_manifest(sid, manifest())
        time.sleep(1.05)
        return build_session_export(db, sid)
    game(270.0, "DLSS")
    game(264.0, "DLSS")
    other = game(79.0, "Off")
    codes = [i["code"] for i in other["earlier"][0]["compare"]["issues"]]
    assert "game_settings" in codes and "version_unknown" not in codes
    page = _before(_Test(other))
    assert page.count("not compared") == 2 and "% faster" not in page and "differ up to" not in page
    same = game(80.0, "Off")
    assert same["earlier"][0]["compare"]["status"] == "ok" and "% slower" in _before(_Test(same))
    patched = game(80.0, "Off", "2.6")
    assert "version" in [i["code"] for i in patched["earlier"][0]["compare"]["issues"]]


def test_a_game_session_without_recorded_settings_is_not_compared(tmp_path):
    """Owner 2026-12-27: Far Cry 6 of 23 October (117.5 FPS, no settings kept) stood as "24.9% slower" beside Medium
    without ray tracing, and beside Ultra with it."""
    db = Database(str(tmp_path / "u.db"))

    def game(score, note=None):
        sid = db.create_session(f"s{len(db.search_sessions())}")
        for i in (1, 2, 3):
            db.create_result(sid, "farcry6_builtin_benchmark", "game", score, "FPS", run_index=i, note=note)
        db.save_session_manifest(sid, manifest())
        time.sleep(1.05)
        return sid, build_session_export(db, sid)["earlier"]
    medium = "Settings used: Quality preset: Medium, Ray traced shadows: Off"
    game(117.5)
    assert game(156.5, medium)[1] == []                     # nothing to compare with, and nothing said
    known = game(156.0, medium)
    assert [e["mean"] for e in known[1][0]["earlier"]] == [156.5]
    assert game(150.0)[1] == []                             # the new one's own settings not recorded: the same


def test_game_scores_are_compared_only_with_the_same_settings():
    from app.history import effective_game_settings, game_settings_issue

    def game(before, requested=None, seconds=60, refused=None):
        return {"run_settings": {"steam_app_id": "1091500", "capture_seconds": seconds, "game_settings": {
            "before": before, "requested": requested or {}, "refused": refused or {}}}}
    base = {"preset": "High", "dlss_mode": "Quality", "ray_tracing": False}
    forced = game(base, {"preset": "Ultra"})
    assert effective_game_settings(forced) == {"preset": "Ultra", "dlss_mode": "Quality", "ray_tracing": False}
    assert effective_game_settings(game(base, {"preset": "Ultra"}, refused={"preset": "no"}))["preset"] == "High"
    assert game_settings_issue("game_x", forced, game(base, {"preset": "Ultra"})) is None
    # DLSS and ray tracing changed by the owner (the app forced only the preset): still caught and named
    other = game(dict(base, dlss_mode="Off", ray_tracing=True), {"preset": "Ultra"})
    issue = game_settings_issue("game_x", forced, other)
    assert issue["level"] == "block"
    assert issue["message"] == "Different game settings: dlss_mode Quality -> Off, ray_tracing False -> True."
    assert "measured time 60 s -> 90 s" in game_settings_issue("game_x", forced, game(base, {"preset": "Ultra"},
                                                                                       90))["message"]
    partly = game_settings_issue("game_x", forced, game({"preset": "High", "dlss_mode": "Quality"},
                                                        {"preset": "Ultra"}))
    assert partly["level"] == "warn" and partly["message"] == "Known for one run only: ray_tracing."
    # owner 2026-12-29: Psycho said "0.6% faster" of a session whose level was not kept (it was Ultra)
    unknown = game({"preset": "High", "dlss_mode": "Quality"})
    for level, how in (("Psycho", "block"), ("Overdrive", "block"), ("Ultra", "warn")):
        now = game(dict(base, ray_tracing=level))
        assert [game_settings_issue("game_x", *pair)["level"] for pair in ((unknown, now), (now, unknown))] == [how, how]
    declared = {"run_settings": {"steam_app_id": "1", "game_settings": {"declared": {"preset": "High"}}}}
    assert effective_game_settings(declared) == {"preset": "High"}
    assert game_settings_issue("cyberpunk2077_builtin_benchmark", {}, forced)["code"] == "game_settings_unknown"
    assert game_settings_issue("tool_a", {}, {}) is None                              # not a game


def test_what_a_forced_preset_writes_itself_is_not_taken_from_before_it():
    """ASUS TUF A15, 2026-12-30: two Tomb Raider sessions at Highest were told apart by the shadows the file had
    before the app wrote Highest over them."""
    from app.history import game_settings_issue

    def game(app_id, before, requested):
        return {"run_settings": {"steam_app_id": app_id, "game_settings": {"before": before, "requested": requested}}}
    old = {"preset": "High", "texture_quality": 2, "shadow_quality": 2, "level_of_detail": 2, "anti_aliasing": 2}
    new = {"preset": "Custom", "texture_quality": 3, "shadow_quality": 4, "level_of_detail": 4, "anti_aliasing": 2}
    a, b = (game("750920", before, {"preset": "Highest"}) for before in (old, new))
    assert game_settings_issue("frames_sottr", a, b) is None
    # the owner's own Highest, not forced: the same settings, its parts are not "known for one run only"
    own = game("750920", dict(old, preset="Highest", texture_quality=3, shadow_quality=3, level_of_detail=3), {})
    assert game_settings_issue("frames_sottr", own, b) is None and game_settings_issue("frames_sottr", b, own) is None
    # what the preset does not write is still compared, and so are two Custom ones
    other = game("750920", dict(new, anti_aliasing=0), {"preset": "Highest"})
    assert game_settings_issue("frames_sottr", a, other)["message"] == "Different game settings: anti_aliasing 2 -> 0."
    custom = game("750920", dict(new, shadow_quality=1), {})
    assert "shadow_quality 4 -> 1" in game_settings_issue("frames_sottr", game("750920", new, {}), custom)["message"]


@pytest.mark.parametrize("app_id, forced, replaced", [
    ("1091500", "preset", "texture_quality"), ("1091500", "upscaler", "dlss_mode"),
    ("1091500", "ray_tracing", "path_tracing"), ("397540", "preset", "anti_aliasing"),
    ("1174180", "preset", "shadow_quality"), ("750920", "preset", "ambient_occlusion")])
def test_each_game_knows_what_its_preset_writes(app_id, forced, replaced):
    from app.games.settings_file import written_with
    assert replaced in written_with(app_id, [forced])
    assert "resolution" not in written_with(app_id, [forced]) and written_with("1", [forced]) == set()


def test_ai_runs_with_and_without_mtp_are_never_compared(tmp_path):
    """Owner 2026-11-27: Qwen3.8 27B ran 28.5 tok/s with MTP off and about 37.7 with it on."""
    db = Database(str(tmp_path / "m.db"))

    def ai(score, note):
        sid = db.create_session(f"s{len(db.search_sessions(include_test=True))}")
        db.create_result(sid, "llama_benchy", "ai", score, "tok/s", run_index=1, note=note)
        db.save_session_manifest(sid, manifest())
        time.sleep(1.05)
        return sid
    old = ai(37.0, "Model: m")                                  # before 2026-11-27: not recorded
    off = ai(28.4, "Model: m; Speculative: MTP off")
    on = ai(38.0, "Model: m; Speculative: MTP on")

    def row(sid):
        return earlier_comparisons(db, next(s for s in db.search_sessions() if s["id"] == sid),
                                   db.get_session_manifest(sid), db.get_runs(sid))[0]
    now = row(on)                       # the newest MTP off run is passed over: only MTP on runs count
    assert now["compare"]["status"] == "not_comparable" and [e["session_id"] for e in now["earlier"]] == [off, old]
    assert any(i["message"] == "Different MTP: MTP off -> MTP on." for i in now["compare"]["issues"])
    again = ai(28.6, "Model: m; Speculative: MTP off")
    r = row(again)
    assert [e["session_id"] for e in r["earlier"]] == [off] and r["compare"]["status"] != "not_comparable"
    first = row(off)
    assert first["compare"]["status"] == "not_comparable"
    assert "not recorded for the earlier run" in _earlier_section({"earlier": [first]})
    # an older run of a known model: what LM Studio did then (Qwen3.8 27B: MTP on; Gemma: none to turn on)
    from app.history import speculative
    note = lambda n: [{"status": "completed", "note": n}]
    assert speculative(note("Model: qwen/qwen3.8-27b Q4_K_M; Context: 4096")) == "MTP on"
    assert speculative(note("Model: google/gemma-4-12b-qat Q4_0")) == "MTP off"
    assert speculative(note("Model: qwen/qwen3.8-27b; Speculative: MTP off")) == "MTP off"
    assert speculative(note("Model: my/own-model Q4_0")) is None


def test_power_label_from_runs_else_the_start_check():
    from app.history import power_label
    assert power_label([0, 0]) == "charger" and power_label([100]) == "battery" and power_label([100, 0]) == "mixed"
    assert power_label([None], "on battery (87%)") == "battery" and power_label([], "plugged in") == "charger"
    assert power_label([]) is None


def _bc250(ram_gb, vram_mb, kernel, mesa):
    # the BC-250 2026-12-16: graphics memory 512 MB -> 6 GB took the RAM from 14.8 to 9.4 GB
    env = dict(ENV, ram_gb={"value": ram_gb}, os_family={"value": "linux"},
               hardware={"unit_id": "f84e774bf02f2dbf", "cpu": {"name": "AMD BC-250"},
                         "gpus": [{"name": "Cyan Skillfish [BC-250]", "vram_mb": vram_mb, "driver": None}],
                         "os": {"name": "Bazzite", "version": "45", "kernel": kernel}, "device": {"bios": "P3.00"}})
    return env, mesa


def test_the_same_pc_with_less_ram_is_compared_and_the_change_is_named(tmp_path):
    db = Database(str(tmp_path / "h.db"))
    def one(scores, env, mesa):
        sid = db.create_session(f"s{len(db.search_sessions(include_test=True))}")
        for i, score in enumerate(scores, 1):
            db.create_result(sid, "tool_a", "cpu", score, "pts", benchmark_version="1.0", run_index=i)
        db.save_session_manifest(sid, dict(manifest(env), conditions={"mesa": mesa}))
        time.sleep(1.05)
        return sid
    before = one([48500.0, 48700.0], *_bc250(14.8, 512, "7.3.6", "26.3.1"))
    env, mesa = _bc250(9.4, 6144, "7.3.8", "26.3.2")
    now = one([46000.0, 46000.0], env, mesa)
    rows = build_session_export(db, now)["earlier"]
    assert [e["session_id"] for e in rows[0]["earlier"]] == [before]      # RAM size alone no longer hides it
    assert rows[0]["changes"] == ["RAM usable 14.8 GB -> 9.4 GB", "graphics memory 512 MB -> 6144 MB",
                                  "Mesa 26.3.1 -> 26.3.2", "kernel 7.3.6 -> 7.3.8"]
    assert rows[0]["compare"]["status"] == "ok" and round(rows[0]["compare"]["delta_percent"], 1) == -5.3
    html = _earlier_section(build_session_export(db, now))
    assert "-5.3%" in html and "Changed since then" in html and "RAM usable 14.8 GB -&gt; 9.4 GB" in html
    other, _ = _bc250(9.4, 6144, "7.3.8", "26.3.2")
    other["hardware"] = dict(other["hardware"], unit_id="another")       # another PC with the same parts: never
    assert not __import__("app.history", fromlist=["same_pc"]).same_pc(manifest(other), manifest(env))


def test_cyberpunk_is_compared_only_with_its_own_settings(tmp_path):
    """Owner's PC 2026-12-22: 3x frame generation (346.7 FPS) was "faster than ever" against 2x (239.5); its settings
    are in the run's note, not in the manifest."""
    db = Database(str(tmp_path / "c.db"))
    name = "cyberpunk2077_builtin_benchmark"

    def run(score, fg):
        sid = db.create_session(f"s{len(db.search_sessions(include_test=True))}")
        db.create_result(sid, name, "game", score, "FPS", run_index=1, note=(
            f"Game's own result: {score} FPS; Settings used: Preset: Custom, Upscaler: DLSS, Frame generation: DLSS {fg}, "
            f"Game version: 2.51; Forced: preset Ultra, frame_gen DLSS {fg}"))
        db.save_session_manifest(sid, manifest())
        time.sleep(1.05)
        return sid

    def row(sid):
        return earlier_comparisons(db, next(s for s in db.search_sessions() if s["id"] == sid),
                                   db.get_session_manifest(sid), db.get_runs(sid))[0]
    first, three = run(239.5, "x2"), run(346.7, "x3")
    compare = row(three)["compare"]
    assert compare["status"] == "not_comparable"
    assert any("Frame generation DLSS x2 -> DLSS x3" in i["message"] for i in compare["issues"])
    again = row(run(240.0, "x2"))                       # the 3x session is passed over
    assert [e["session_id"] for e in again["earlier"]] == [first] and again["compare"]["status"] != "not_comparable"


def test_an_earlier_session_carries_its_rooms_temperature(tmp_path):
    db = Database(tmp_path / "t.db")
    first, without, now = session(db, [100, 100]), session(db, [100]), session(db, [100])
    for run, room in zip(db.get_runs(first), (21.0, 23.0)):
        db.save_result_metrics(run["id"], {"tel_room_temperature_avg": (room, "°C")})
    rows = earlier_comparisons(db, db.get_session(now), manifest(), db.get_runs(now))
    assert {e["session_id"]: e["room"] for e in rows[0]["earlier"]} == {first: 22.0, without: None}


def test_my_runs_does_not_compare_with_earlier_sessions(tmp_path, monkeypatch):
    """Owner 2026-12-23: Results held the app about 5 s with 50 sessions; the list shows no earlier sessions."""
    from app.ui.results_page import my_runs
    db = Database(str(tmp_path / "h.db"))
    first, second = session(db, [100.0, 102.0, 101.0]), session(db, [110.0, 111.0, 112.0])
    asked = []
    monkeypatch.setattr("app.history.earlier_comparisons", lambda *a: asked.append(a) or [])
    runs = my_runs(db)
    assert [r["id"] for r in runs] == [second, first] and asked == []
    assert runs[0]["tests"][0]["scores"] == [110.0, 111.0, 112.0]
    build_session_export(db, second)            # a report still compares
    assert len(asked) == 1


def test_other_settings_of_a_game_take_no_place_among_its_earlier_sessions(tmp_path):
    """Owner 2026-12-16: one game with several settings in a line; five newer sessions with other settings pushed
    the ones with the same settings out, and nothing was compared."""
    db = Database(str(tmp_path / "g.db"))
    sids = []
    for score, upscaler in [(79.0, "Off")] + [(270.0, "DLSS")] * 6 + [(80.0, "Off")]:
        sid = db.create_session("g")
        for i in (1, 2):
            db.create_result(sid, "cyberpunk2077_builtin_benchmark", "game", score, "FPS", run_index=i,
                             note=f"Settings used: Upscaler: {upscaler}, Game version: 2.51")
        db.save_session_manifest(sid, manifest())
        sids.append(sid)
    import sqlite3
    with sqlite3.connect(str(tmp_path / "g.db")) as c:
        for n, sid in enumerate(sids):
            c.execute("UPDATE sessions SET created_at=? WHERE id=?", (f"2026-12-25T10:{n:02d}:00", sid))
    row = build_session_export(db, sids[-1])["earlier"][0]
    assert [e["mean"] for e in row["earlier"]] == [79.0] and row["compare"]["status"] == "ok"


def test_llama_benchy_is_compared_only_with_the_same_settings(tmp_path):
    """Owner 2026-12-27: 187.0 tok/s of five requests at once stood beside 167.0 of one, "10.7% slower"."""
    db = Database(str(tmp_path / "m.db"))

    def ai(score, tokens, at):
        sid = db.create_session(f"s{len(db.search_sessions(include_test=True))}")
        rid = db.create_result(sid, "llama_benchy", "ai", score, "tok/s", run_index=1,
                               note=f"Model: m; pp/tg: {tokens}; Speculative: MTP off")
        db.save_result_metrics(rid, {f"tg_tok_s@{at}": (score, "tok/s")})
        db.save_session_manifest(sid, manifest())
        time.sleep(1.05)
        return sid

    def row(sid):
        return earlier_comparisons(db, next(s for s in db.search_sessions() if s["id"] == sid),
                                   db.get_session_manifest(sid), db.get_runs(sid))[0]
    one = ai(167.0, "512/128", "d0_c1")
    five = ai(187.0, "1024/512", "d2048_c5")
    first = row(five)                       # nothing with its settings: listed, said why, not compared
    assert first["compare"]["status"] == "not_comparable"
    assert any(i["message"] == "Different settings: prompt tokens 512 -> 1024, generated tokens 128 -> 512, "
               "context depth 0 -> 2048, requests at once 1 -> 5." for i in first["compare"]["issues"])
    again = row(ai(168.0, "512/128", "d0_c1"))      # the five at once is newer, and passed over
    assert [e["session_id"] for e in again["earlier"]] == [one] and again["compare"]["status"] != "not_comparable"


def test_a_changed_ai_engine_is_named(tmp_path):
    """Owner 2026-12-27: LM Studio's engine went from 2.86.1 to 2.90.0 between two results and the report did not say so."""
    db = Database(str(tmp_path / "m.db"))

    def ai(backend):
        sid = db.create_session(f"s{len(db.search_sessions(include_test=True))}")
        db.create_result(sid, "llama_benchy_m", "ai", 100.0, "tok/s", run_index=1,
                         note="Model: m" + (f"; Backend: {backend}" if backend else "") + "; Speculative: MTP off")
        db.save_session_manifest(sid, manifest())
        time.sleep(1.05)
        return earlier_comparisons(db, next(s for s in db.search_sessions() if s["id"] == sid),
                                   db.get_session_manifest(sid), db.get_runs(sid))
    ai("cuda12@2.86.1")
    row, = ai("cuda12@2.90.0")
    assert row["changes"] == ["AI engine 2.86.1 -> 2.90.0"] and row["compare"]["status"] != "not_comparable"
    from app.test_report import _before, _Test
    last = max(x["id"] for x in db.search_sessions())
    assert "Changed since the last session:<br>AI engine 2.86.1 -&gt; 2.90.0" in _before(_Test(build_session_export(db, last)))
    assert ai("cuda12@2.90.0")[0]["changes"] == []
    assert ai("vulkan@2.90.0")[0]["changes"] == ["AI engine cuda12@2.90.0 -> vulkan@2.90.0"]
    assert ai(None)[0]["changes"] == []                    # not recorded: nothing is said


def test_a_reports_own_table_names_what_changed_and_remote_desktop_is_no_change(tmp_path):
    """Owner 2026-12-27: the driver, BIOS and RAM changes were only in the session's full report; and Remote Desktop's
    adapter was named as a changed graphics card 14 times on the owner's PC."""
    from app.test_report import _before, _Test
    db = Database(str(tmp_path / "c.db"))
    igpu, remote = {"name": "Intel(R) Graphics", "driver": "32.1"}, {"name": "Microsoft Remote Display Adapter", "driver": "10.0"}

    def one(kind, bios, *gpus):
        sid = db.create_session(f"s{len(db.search_sessions(include_test=True))}")
        db.create_result(sid, f"tool_{kind}", kind, 100.0, "pts", benchmark_version="1.0", run_index=1)
        db.save_session_manifest(sid, manifest(dict(ENV, hardware={"unit_id": "u", "gpus": list(gpus),
                                                                   "device": {"bios": bios}})))
        time.sleep(1.05)
        export = build_session_export(db, sid)
        return (export["earlier"] or [{}])[0].get("changes"), _before(_Test(export))
    rtx = {"name": "RTX 5090", "driver": "621.40"}
    one("gpu", "1", igpu, rtx)
    changes, page = one("gpu", "1", igpu, remote, rtx)
    assert changes == [] and "Changed since" not in page
    changes, page = one("gpu", "2", igpu, dict(rtx, driver="621.47"))
    assert changes == ["RTX 5090 driver 621.40 -> 621.47", "BIOS 1 -> 2"]
    assert "Changed since the last session:<br>RTX 5090 driver 621.40 -&gt; 621.47<br>BIOS 1 -&gt; 2<" in page
    one("cpu", "2", rtx)                                    # a CPU test: the graphics driver is no reason, the BIOS is
    page = one("cpu", "3", dict(rtx, driver="621.47"))[1]
    assert "Changed since the last session:<br>BIOS 2 -&gt; 3<" in page


def test_idle_power_is_compared_only_at_the_same_screen_brightness(tmp_path):
    """StarLite, owner 2026-12-27: 4.46 W at 30% bright stood against 5.08 W at 44% as a "real" difference."""
    from app.test_report import render_test_report
    db = Database(str(tmp_path / "m.db"))

    def idle(watts, bright):
        sid = db.create_session(f"s{len(db.search_sessions(include_test=True))}")
        for i in (1, 2, 3):
            said = f"; Built-in screen: on, {bright} bright, its watts are in the result" if bright else ""
            db.create_result(sid, "idle_power", "idle", watts + i / 100, "W", run_index=i,
                             note="Measured from: the battery" + said)
        db.save_session_manifest(sid, manifest())
        time.sleep(1.05)
        return sid, earlier_comparisons(db, next(s for s in db.search_sessions() if s["id"] == sid),
                                        db.get_session_manifest(sid), db.get_runs(sid))
    first, _ = idle(4.46, "30%")
    other, (row,) = idle(5.08, "44%")
    said = "screen brightness 30% then, 44% now, and its watts are in the result"
    assert row["compare"]["status"] == "not_comparable" and said in [i["message"] for i in row["compare"]["issues"]]
    page = render_test_report(build_session_export(db, other))
    assert said in page and "not compared" in page and "% less power" not in page.split("On this PC before")[1][:900]
    from app.compare import compare_sessions                # the Compare screen
    row, = compare_sessions(db.get_runs(first), db.get_runs(other), manifest(), manifest())
    assert row["status"] == "not_comparable" and said in [i["message"] for i in row["issues"]]
    _, (row,) = idle(4.47, "30%")           # the one at 44% is newer, and passed over
    assert [e["session_id"] for e in row["earlier"]] == [first] and row["compare"]["status"] != "not_comparable"
    assert idle(4.5, None)[1][0]["compare"]["status"] == "not_comparable"       # not recorded: not guessed
    assert idle(4.5, "30% to 44%")[1][0]["compare"]["status"] == "not_comparable"
    assert idle(4.5, "30% to 44%")[1][0]["compare"]["status"] == "not_comparable"   # changed in both: not the same


def test_a_pc_without_a_built_in_screen_is_compared_as_before(tmp_path):
    from app.history import brightness_issue
    run = {"status": "completed", "note": "Measured from: the smart plug"}
    assert brightness_issue("idle_power", {"runs": [run]}, {"runs": [run]}) is None
    lit = {"status": "completed", "note": "Built-in screen: on, 44% bright, its watts are in the result"}
    assert brightness_issue("glmark2", {"runs": [run]}, {"runs": [lit]}) is None


def test_a_test_that_ran_on_the_other_graphics_card_is_not_compared(tmp_path):
    """ASUS TUF A15, 2026-12-29: Geekbench's Vulkan test ran on the built-in graphics, then on the RTX."""
    from app.compare import compare_sessions
    built_in, rtx = "AMD Radeon(TM) Graphics", "NVIDIA GeForce RTX 3050 Ti Laptop GPU"
    env = dict(ENV, hardware={"unit_id": "aa11", "gpus": [{"name": built_in}, {"name": rtx}]})
    db = Database(str(tmp_path / "m.db"))

    def run(score, device):
        sid = db.create_session(f"s{len(db.search_sessions(include_test=True))}")
        for i in (1, 2, 3):
            db.create_result(sid, "gpu_test", "gpu", score + i, "points", run_index=i, benchmark_version="7.1",
                             note=f"Geekbench 7; Device: {device}; Result: x")
        db.save_session_manifest(sid, manifest(env))
        time.sleep(1.05)
        return sid, earlier_comparisons(db, next(s for s in db.search_sessions() if s["id"] == sid),
                                        db.get_session_manifest(sid), db.get_runs(sid))
    first, _ = run(10000, built_in)
    second, (row,) = run(50000, rtx)
    said = "Different graphics card: AMD Radeon Graphics -> NVIDIA GeForce RTX 3050 Ti Laptop GPU."
    assert row["compare"]["status"] == "not_comparable" and said in [i["message"] for i in row["compare"]["issues"]]
    row, = compare_sessions(db.get_runs(first), db.get_runs(second), manifest(env), manifest(env))
    assert row["status"] == "not_comparable" and said in [i["message"] for i in row["issues"]]
    _, (row,) = run(10010, built_in)            # the RTX's is newer, and passed over
    assert [e["session_id"] for e in row["earlier"]] == [first] and row["compare"]["status"] != "not_comparable"
    _, (row,) = run(50010, "gfx1035")           # a name that is no card of this PC: nothing claimed
    assert row["compare"]["status"] != "not_comparable"


def test_a_web_test_is_compared_only_with_the_same_browser(tmp_path):
    """GEEKOM on CachyOS, 2027-01-02: "Last session ... slower, real" was Chromium beside Google Chrome."""
    db = Database(str(tmp_path / "b.db"))

    def one(program, score):
        sid = db.create_session("s")
        db.save_session_manifest(sid, manifest())
        for i in (1, 2, 3):
            db.create_result(sid, "speedometer", "web", score + i / 100, "score", benchmark_version="3.1", run_index=i,
                             note=f"Browser: Chrome/159.0 ({program}); Page: x")
        time.sleep(1.05)                    # created_at has one-second steps
        return [e["session_id"] for row in earlier_comparisons(
            db, next(s for s in db.search_sessions() if s["id"] == sid), manifest(), db.get_runs(sid))
            for e in row["earlier"]]
    assert one("chromium", 10) == []
    assert one("google-chrome", 14) == []               # not beside Chromium
    assert one("google-chrome-stable", 14) == [2]
    assert one("chromium", 10) == [1]
