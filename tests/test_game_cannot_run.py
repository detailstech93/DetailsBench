"""A game this device cannot run at its settings is kept with them and its reason; one that closed for a reason that is
not known leaves nothing (owner 2026-12-30)."""


from types import SimpleNamespace

import pytest

from app.automation.runner import NOT_RUN, AutomationRunner
from app.automation.workload import WorkloadResult
from app.database import Database
from app.frames.game_benchmark import OUT_OF_MEMORY, GameBenchmark, GameBenchmarkSpec, GameCapture, WindowOutcome, plan_for
from app.library import failures, games
from app.library import package as pk
from tests.test_library_failures import packages, session, tried

USED = "Resolution: 1920x1080, Quality preset: Ultra, Upscaler: Off, Game version: 1491.50"
FORCED = {"resolution": "1920x1080", "preset": "Ultra"}


@pytest.fixture(scope="module")
def qapp():
    import sys
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication(sys.argv)


def note_of(preset="Ultra", used=None, folder="game_1174180_1"):
    used = used or f"Resolution: 1920x1080, Quality preset: {preset}, Upscaler: Off, Game version: 1491.50"
    return (f"{OUT_OF_MEMORY} (the screen showed: Out of memory); Settings used: {used}; "
            f"Forced: resolution 1920x1080, preset {preset}; Run folder: C:/runs/{folder}")


def did_not_run(preset="Ultra", at="2026-12-31T12:00:00", sid=7, **kw):
    runs = tried("frames_rdr2", "game", ("invalid", None, note_of(preset, **kw)),
                 ("invalid", None, "not run: an earlier run did not complete"))
    return named(session(runs, at=at, sid=sid))


def ran(preset="Ultra", score=61.0, at="2026-12-31T12:00:00", sid=8, hw=None):
    note = (f"Measured: the game's whole benchmark; Settings used: Resolution: 1920x1080, Quality preset: {preset}, Upscaler: Off, "
            f"Game version: 1491.50; Forced: resolution 1920x1080, preset {preset}")
    runs = tried("frames_rdr2", "game", ("completed", score, note), ("completed", score, note))
    return named(session(runs, at=at, sid=sid, **({"hw": hw} if hw else {})))


def named(export):
    for b in export["manifest"]["benchmarks"]:
        b["display_name"] = "Game benchmark: Red Dead Redemption 2"
    for r in export["runs"]:
        if r["status"] == "completed":
            r["unit"] = "FPS"
    out = pk.build_packages(export, now=export["session"]["created_at"])[0]
    return [dict(p, deleted=None) for p in out]


def test_the_library_keeps_the_game_with_its_settings_and_reason():
    (p,) = did_not_run()
    assert failures.is_failure(p) and p["result"]["mean"] is None and p["result"]["scores"] == []
    assert p["result"]["why"] == "not enough graphics memory" and p["result"]["tried"] == 1
    g = games.of(p)
    assert (g["resolution"], g["preset"], g["build"]) == ("1920x1080", "Ultra", "1491.50")
    (good,) = ran()
    assert p["test"]["fingerprint"] == good["test"]["fingerprint"] and p["test"]["unit"] == good["test"]["unit"]


def test_the_resolution_it_was_set_to_counts_when_the_game_showed_none():
    (p,) = did_not_run(used="not read")
    assert games.of(p)["resolution"] == "1920x1080" and games.of(p)["build"] is None


@pytest.mark.parametrize("note", [
    "the game closed or crashed before its benchmark ended; Settings used: " + USED,      # why is not known
    "the game did not keep the forced settings: preset was 'High', not 'Ultra'",
    OUT_OF_MEMORY,                                                                      # its settings were not proven
])
def test_nothing_is_kept_when_the_cause_or_the_settings_are_not_known(note):
    assert named(session(tried("frames_rdr2", "game", ("invalid", None, note)), at="2026-12-31T12:00:00")) == []


def test_a_game_the_user_stopped_leaves_nothing():
    runs = tried("frames_rdr2", "game", ("invalid", None, note_of()), ("cancelled", None, "stopped by user"))
    assert named(session(runs, at="2026-12-31T12:00:00")) == []


def capture(error, count=2):
    results = [WorkloadResult(status="invalid", error=error)] + [
        WorkloadResult(status="invalid", error="not run: an earlier run did not complete") for _ in range(count - 1)]
    return GameCapture("recorded", "0 of 2", process=("rdr2.exe", None),
                       windows=[WindowOutcome(k == 0, k, r, []) for k, r in enumerate(results)])


def test_the_settings_are_stored_after_the_reason(tmp_path):
    from app.report import failure_reason
    from app.ui.frame_capture_panel import add_conditions
    cap = capture(OUT_OF_MEMORY)
    add_conditions(cap, [USED], FORCED, tmp_path / "game_1174180_x")
    db = Database(str(tmp_path / "t.db"))
    sid = db.create_session("Game")
    spec = GameBenchmarkSpec(game_name="Red Dead Redemption 2", app_id="1174180", install_path=str(tmp_path),
                             discovered_appids=["1174180"], presentmon_path="x", warmup_runs=1, repetitions=1)
    AutomationRunner(db, sid, plan_for(cap, spec), tmp_path / "out").run()
    rows = db._get_connection().execute(
        "SELECT benchmark_name, status, score, note FROM results WHERE session_id = ? ORDER BY id", (sid,)).fetchall()
    assert [tuple(r)[:3] for r in rows] == [("frames_rdr2", "invalid", None)] * 2
    assert failures.game_reason(rows[0][3]) and "game_1174180_" in rows[0][3]
    assert failure_reason(rows[0][3]) == OUT_OF_MEMORY              # a report names the reason, not the settings


def test_the_settings_are_only_kept_when_they_were_the_ones_asked(tmp_path):
    from app.ui.frame_capture_panel import add_conditions
    cap = capture(OUT_OF_MEMORY)
    add_conditions(cap, [USED], FORCED)
    assert cap.windows[0].result.ran_with is None
    cap = capture("the game closed or crashed before its benchmark ended")
    add_conditions(cap, [USED], FORCED, tmp_path)
    assert cap.windows[0].result.ran_with is None


def test_linux_keeps_it_like_windows(tmp_path, monkeypatch):
    from tests.test_mangohud_run import Fakes
    from tests.test_menu_steps import FakeSteps
    fakes = Fakes(tmp_path, frames=3000)
    fakes.log_at = 1e12
    launches = []

    def player(steps):
        launches.append(1)
        out = FakeSteps(fakes, problem="the game says it is out of memory")
        out.out_of_memory = "Out of memory"
        return out
    s = GameBenchmarkSpec(game_name="Game", app_id="123", install_path=str(fakes.install), discovered_appids=["123"],
                          presentmon_path="/usr/bin/mangohud", warmup_runs=1, repetitions=2, benchmark_seconds=60,
                          steps=[{"see": "stop", "within": 60, "mark": True}])
    cap = GameBenchmark(s, tmp_path / "run", None, lambda m: None, linux=True, mangohud_hooks=fakes, clock=fakes.clock,
                        sleep=fakes.sleep, folder_procs=fakes.folder_procs, closer=lambda started: "closed",
                        remote_session=lambda: False, desktop=SimpleNamespace(foreground_pid=lambda: 7),
                        own_result=lambda app_id, since: None, step_player=player).run()
    assert cap.status == "recorded" and len(launches) == 1, cap.message
    assert [w.result.status for w in cap.windows] == ["invalid"] * 3 and cap.process == ("game.exe", None)
    assert cap.windows[0].result.error == OUT_OF_MEMORY
    assert "an earlier run" in cap.windows[1].result.error


def other_pc(p, unit="u2", card="gpu:other", name="Other card"):
    """The same result from another device."""
    import json
    q = json.loads(json.dumps(p))
    q["pc"].update(unit_id=unit, name=name, system_key=None)
    q["attribution"].update(part_key=card, part_name=name, linked=[])
    q["package_id"] = "other-" + p["package_id"]
    return q


def test_a_device_that_ran_it_and_one_that_cannot_stand_on_one_line():
    from app.library import compare
    (dead,), (good,) = did_not_run(), ran()
    good = other_pc(good)
    keys = [good["attribution"]["part_key"], dead["attribution"]["part_key"]]
    result = compare.compare([dead, good], keys)
    (row,) = result["rows"]
    assert row["all"] and row["cells"][1] is None and row["best"] is None and row["lead"] is None
    assert row["dead"] == [None, "Does not run: not enough graphics memory"]
    page = compare.report_html(result)
    assert "Does not run: not enough graphics memory" in page and "no result" not in page

    ranked = compare.ranking([dead, good], compare._test_key(good))
    assert [p["key"] for p in ranked["parts"]] == [good["attribution"]["part_key"]] and ranked["places"] == ["1"]
    assert [d["text"] for d in ranked["does_not_run"]] == ["Does not run: not enough graphics memory"]
    assert "Does not run" in compare.report_html(ranked)
    (elsewhere,) = ran(preset="High")                       # another preset: another ranking
    assert compare.ranking([dead, other_pc(elsewhere)], compare._test_key(elsewhere))["does_not_run"] == []


def test_a_run_that_worked_later_takes_its_place():
    from app.library import compare
    (dead,), (later,), (other,) = did_not_run(), ran(at="2027-01-02T12:00:00"), ran(preset="High", at="2027-01-02T12:00:00")
    assert failures.games_not_run([dead, other]) == [dead]
    assert failures.games_not_run([dead, later]) == []
    assert compare.ranking([dead, later], compare._test_key(later))["does_not_run"] == []


def test_it_is_shown_with_the_games_and_not_as_a_failed_test():
    from app.library import view
    (p,) = did_not_run()
    key = p["attribution"]["part_key"]
    assert failures.on_device([p], key) == []
    (row,) = view.rows([p], key)
    assert row["result"] == "Does not run: not enough graphics memory" and "1920x1080" in row["test"]
    p["attribution"]["linked"] = [{"part": "cpu", "part_key": "cpu:x", "part_name": "X"}]
    assert games.with_cpu([p]) == [p]                       # the card's memory says nothing of the processor


# ---- the game card and the warning before a run ------------------------------------------------------------------
def pc_with(tmp_path, *notes):
    """This PC's database: each (note, score) a run, oldest first."""
    db = Database(str(tmp_path / "x.db"))
    for note, score in notes:
        sid = db.create_session("Game")
        db.create_result(sid, "frames_rdr2", "game", score=score, unit="FPS", passed=score is not None,
                         status="completed" if score else "invalid", note=note)
    return db


def good_note(preset="Ultra"):
    return note_of(preset).replace(OUT_OF_MEMORY, "Measured")


def test_the_card_says_it_for_exactly_the_settings_tried(tmp_path, qapp):
    from app.ui.tests_page import does_not_run
    db = pc_with(tmp_path, (note_of(), None), (good_note("High"), 60.0))
    why, day = does_not_run(db, "1174180", FORCED)
    assert why == "not enough graphics memory" and day
    assert does_not_run(db, "1174180", dict(FORCED, preset="High")) is None
    assert does_not_run(db, "1174180", {"preset": "Ultra"}) is None             # not all of what was tried
    assert does_not_run(db, "1174180", dict(FORCED, ray_tracing="off")) is None
    assert does_not_run(db, "750920", FORCED) is None and does_not_run(db, "1174180", {}) is None
    assert does_not_run(None, "1174180", FORCED) is None


def test_a_later_run_that_worked_clears_the_card(tmp_path, qapp):
    from app.ui.tests_page import does_not_run
    assert does_not_run(pc_with(tmp_path, (note_of(), None), (good_note(), 31.0)), "1174180", FORCED) is None


def test_the_card_shows_the_reason_where_the_number_stands(qapp):
    from app.catalog import AUTOMATIC, INSTALLED, TestEntry
    from app.ui.tests_page import GameCard
    e = TestEntry(id="g", name="RDR2", group="game", mode=AUTOMATIC, state=INSTALLED, state_reason="", compatible=True,
                  compatibility_reason="", verified=True, official_url=None, source="steam", ref={"app_id": 1174180})
    card = GameCard(e, None, lambda: None, lambda x: None)
    card.set_last(None, other=True, cannot=("not enough graphics memory", "30 Dec"))
    assert "Does not run: not enough graphics memory" in card.last.text() and "30\u00a0Dec" in card.last.text()
    card.set_last(("61.0", "FPS", "31 Dec"))
    assert "61.0 FPS" in card.last.text() and "Does not run" not in card.last.text()


@pytest.fixture
def line(tmp_path, monkeypatch):
    """A window whose PC cannot run RDR2 at Ultra, and that game."""
    from app.games import presets
    from app.ui import run_tests as rt
    monkeypatch.setattr(rt, "read_offered", lambda games, d: {})
    monkeypatch.setattr(presets, "plan_preset", lambda app_id, p, offered: (
        {"resolution": p.resolution, "preset": p.quality.title()}, {}))
    game = SimpleNamespace(id="steam_1174180", name="RDR2", group="game", source="steam", expected_minutes=1,
                           ref={"app_id": 1174180, "name": "RDR2"})
    window = SimpleNamespace(db=pc_with(tmp_path, (note_of(), None)), status_label=SimpleNamespace(setText=lambda t: None),
                             frame_panel=SimpleNamespace(data_dir=tmp_path))
    preset = lambda q: presets.GamePreset(resolution="1920x1080", quality=q)

    def prepared(*qualities):
        sets = [preset(q) for q in qualities]
        choice = rt.RunChoice(1, 0, 0, sets[0], game_presets={"1174180": sets[0]},
                              game_sets={"1174180": sets} if len(sets) > 1 else None)
        return rt.Prepared([], [game], choice, [("1174180", "RDR2")], {})
    return SimpleNamespace(window=window, game=game, prepared=prepared, rt=rt)


def test_the_warning_before_a_run_leaves_out_only_the_settings_that_do_not_run(line):
    asked = []

    def answer(what):
        return lambda window, names, texts: asked.append((names, texts)) or what
    warned, p = line.rt.warned, line.prepared("ultra", "high")
    left = warned(line.window, p, answer("without"))
    assert [s.quality for s in left.choice.game_sets["1174180"]] == ["high"] and left.others == [line.game]
    ((names, texts),) = asked
    assert "RDR2" in names[0] and "Ultra" in names[0] and "not enough graphics memory" in texts[0]
    assert warned(line.window, p, answer("anyway")) is p and warned(line.window, p, answer(None)) is None
    alone = line.prepared("ultra")
    assert warned(line.window, alone, answer("without")) is None and warned(line.window, alone, answer("anyway")) is alone
    asked.clear()
    fine = line.prepared("high")
    assert warned(line.window, fine, answer(None)) is fine and warned(line.window, None, answer(None)) is None and not asked


def test_the_phone_is_warned_and_its_answer_is_followed(line, monkeypatch):
    from app.ui import remote_control as rc
    monkeypatch.setattr(rc, "remote_entries", lambda entries: entries)
    line.window.tests_page = SimpleNamespace(entries=[line.game])
    sets = [{"resolution": "1920x1080", "quality": q} for q in ("ultra", "high")]
    both = rc.cannot_run(line.window, [line.game.id], {line.game.id: sets[0]}, {line.game.id: sets})
    assert both["others"] and len(both["texts"]) == 1 and "not enough graphics memory" in both["texts"][0]
    alone = rc.cannot_run(line.window, [line.game.id], {line.game.id: sets[0]})
    assert not alone["others"] and len(alone["texts"]) == 1
    assert rc.cannot_run(line.window, [line.game.id], {line.game.id: sets[1]})["texts"] == []


def test_the_page_asks_before_it_starts_and_sends_the_answer():
    import json
    from app.remote import server as rs
    from app.remote.page import PAGE
    from tests.test_remote_start import FakeApi, call
    assert "d.ask.texts" in PAGE and 'body.cannot = "without"' in PAGE and 'body.cannot = "anyway"' in PAGE
    api = FakeApi()
    api.cannot_run = lambda ids, one, several: {"texts": ["RDR2: does not run"], "others": False, "nvidia": ""}
    server = rs.RemoteServer(api, local_only=True, port=0, code="ABCD2345")
    server.start()
    try:
        base = f"http://127.0.0.1:{server.port}"
        body = {"ids": ["sevenzip_benchmark"], "repetitions": 1, "warmup_runs": 0, "cooldown_seconds": 0,
                "game_presets": {"sevenzip_benchmark": {"mode": "raw", "quality": "ultra", "resolution": "1920x1080",
                                                        "ray_tracing": "off"}}}
        status, _, answer = call(base + "/api/start", "ABCD2345", body)
        assert status == 409 and json.loads(answer)["ask"]["texts"] and not api.started
        assert call(base + "/api/start", "ABCD2345", dict(body, cannot="maybe"))[0] == 400 and not api.started
        assert call(base + "/api/start", "ABCD2345", dict(body, cannot="anyway"))[0] == 200
        assert api.started[0]["cannot"] == "anyway"
    finally:
        server.stop()


def shown(warm=True):
    """The game's own report after its warm-up ran out of memory and the counted runs were not started."""
    from app.test_report import render_test_report
    wid = "frames_rdr2"
    first = [dict(tried(wid, "game", ("invalid", None, note_of()), warm=warm)[0], run_index=0)] if warm else []
    rest = tried(wid, "game", *([] if warm else [("invalid", None, note_of())]), *[("invalid", None, NOT_RUN)] * 3)
    return render_test_report(session(first + rest))


@pytest.mark.parametrize("warm", [True, False])
def test_the_top_of_the_report_says_it_was_the_memory(warm):
    # owner's laptop, 2026-12-30: "No result, No run finished", with the reason only in the details at the end
    page = shown(warm)
    top = page[:page.index("The runs")]
    assert "Not enough graphics memory" in top and "No run finished" not in page
    assert "ran out of graphics memory and closed. Try a lower preset" in top and "1920x1080" in top and "Ultra" in top


def test_any_test_whose_warm_up_failed_says_so_though_its_runs_are_listed():
    from app.trust import verdict
    runs = [dict(tried("t", "cpu", ("failed", None, "exit code 5"), warm=True)[0], run_index=0),
            *tried("t", "cpu", ("invalid", None, NOT_RUN))]
    assert verdict(session(runs), "t")["reasons"] == ["the warm-up failed: exit code 5"]


def test_the_phone_note_says_why_and_not_that_the_later_runs_were_not_run():
    from types import SimpleNamespace as N

    from app import notify
    def records(error):
        return [N(is_warmup=i == 0, run_index=i, result=WorkloadResult(status="invalid", error=e))
                for i, e in enumerate((error, NOT_RUN, NOT_RUN))]
    assert notify.outcome("RDR2", records(OUT_OF_MEMORY))["text"] == "failed: not enough graphics memory"
    assert notify.outcome("RDR2", records("the game closed"))["text"] == "failed: the game closed"
    assert notify.outcome("RDR2", records(NOT_RUN))["text"] == f"failed: {NOT_RUN}"
