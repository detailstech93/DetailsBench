"""Where a line of tests is (owner 2026-12-26: only the running one was known, not what is over nor what is left)."""

import sys
from types import SimpleNamespace as NS
from unittest.mock import patch

import pytest
from PySide6.QtWidgets import QApplication

from app.ui import line_progress as lp
from app.ui.line_progress import Run
from app.ui.tests_page import RunState


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication(sys.argv)


def window(log, waiting=()):
    entry = lambda i: NS(id=i, name=i.upper())
    return NS(line_log=list(log), run_line=[NS(entry=entry(i), prepared=NS(settings_name=s)) for i, s in waiting])


def test_a_run_alone_is_not_a_line():
    assert lp.info(window([Run("a", "A")])) is None and lp.info(NS()) is None
    assert lp.marks(window([Run("a", "A")])) == {}


def test_what_is_over_what_runs_and_what_waits(monkeypatch):
    monkeypatch.setattr(lp.time, "monotonic", lambda: 1500.0)
    log = [Run("a", "A", "Ultra", "ok", "80.38 FPS", 0.0, 550.0), Run("a", "A", "Low", "again", "99 FPS · Run again", 600.0, 1190.0),
           Run("a", "A", "High", started=1200.0)]
    line = lp.info(window(log, [("a", "RT"), ("b", "Ultra")]))
    seen = lp.view(line, RunState(True, 1, 4, "A: run 2 of 3 (0:45 left)", 0.0, counts=""))
    assert [(r["id"], r["settings"], r["state"], r["text"]) for r in seen["rows"]] == [
        ("a", "Ultra", "ok", "80.38 FPS"), ("a", "Low", "again", "99 FPS · Run again"), ("a", "High", "running", "run 2 of 3"),
        ("a", "RT", "queued", ""), ("b", "Ultra", "queued", "")]
    assert seen["head"] == "A · High · run 2 of 3"
    assert seen["under"] == "Test 3 of 5 in the line · this run: 0:45 left"
    assert seen["percent"] == 45                        # 2 tests and a quarter of 5, not a quarter of the third
    # 600 s each so far: 300 s of this one and two more are left
    assert line["left"] == pytest.approx(1500) and seen["time"] == "25 min gone · about 25 min left"
    assert lp.marks(window(log, [("a", "RT"), ("b", "Ultra")])) == {"a": "running", "b": "queued"}


@pytest.mark.parametrize("text, head, under, percent", [
    ("High: A, run 2 of 3: benchmark 20 of 60 s", "A · High · run 2 of 3", "benchmark 20 of 60 s", 67),
    ("A², run 1 of 3: going through its menus (30 s)", "A · High · run 1 of 3", "going through its menus (30 s)", 50),
    ("A, the warm-up run (not counted): launching it through Steam...", "A · High · warm-up", "launching it through Steam...", 50),
    ("Starting PresentMon (accept the UAC prompt)...", "A · High", "Starting PresentMon (accept the UAC prompt)...", 50)])
def test_a_steam_games_own_text_stays(text, head, under, percent):
    line = lp.info(window([Run("b", "B", "", "failed", "Failed", 0.0, 1.0), Run("a", "A", "High", started=1.0)]))
    seen = lp.view(line, RunState(True, 1, 2, text, counts="game"))
    assert (seen["head"], seen["under"], seen["percent"]) == (head, f"Test 2 of 2 in the line · {under}", percent)


def test_no_time_left_before_the_first_is_over_and_a_skip_teaches_nothing():
    assert lp.time_left([Run("a", "A", started=0.0)], ["b"], 100.0) is None
    log = [Run("a", "A", "", "skipped", "Skipped", 0.0, 5.0), Run("b", "B", started=5.0)]
    assert lp.time_left(log, ["c"], 100.0) is None
    log = [Run("a", "A", "", "ok", "", 0.0, 100.0), Run("b", "B", "", "ok", "", 100.0, 400.0), Run("a", "A", started=400.0)]
    assert lp.time_left(log, ["b", "c"], 700.0) == 0 + 300 + 200      # late: never less than nothing


def test_the_time_is_in_whole_minutes():
    assert [lp.about(s) for s in (10, 1200, 3600, 3900, 4970)] == ["less than a minute", "20 min", "1 h", "1 h 5 min", "1 h 25 min"]


def test_a_plan_of_several_tests_keeps_its_own_text():
    line = lp.info(window([Run("", "3 tests", started=0.0)], [("g", "Ultra")]))
    seen = lp.view(line, RunState(True, 1, 6, "7-Zip: run 2 of 2", counts=""))
    assert seen["head"] == "7-Zip: run 2 of 2" and seen["under"] == "Test 1 of 2 in the line" and lp.marks(
        window([Run("", "3 tests")], [("g", "Ultra")])) == {"g": "queued"}


def test_stopped_and_skipped_are_said(monkeypatch):
    monkeypatch.setattr(lp, "outcome", lambda db, sid: ("ok", "80 FPS"))
    for how, want in (({}, ("ok", "80 FPS")), ({"stopped": True}, ("stopped", "Stopped")),
                      ({"stopped": False, "skipped": True}, ("skipped", "Skipped"))):
        w = NS(line_log=[Run("a", "A")], db=None)
        lp.over(w, 5, **how)
        assert (w.line_log[0].state, w.line_log[0].text) == want
    w = NS(line_log=[Run("a", "A")], db=None)
    lp.over(w, None)
    lp.over(w, 5)                                       # already over: not judged twice
    assert w.line_log[0].state == "failed"


def test_the_phone_lists_the_line_and_skips_one_of_its_settings():
    from app.remote.page import PAGE
    from app.ui.remote_control import line_tests
    rows = line_tests([{"id": "a", "name": "A", "settings": "Low", "state": "queued", "text": ""},
                       {"id": "b", "name": "B", "settings": "", "state": "ok", "text": "9 s"}])
    assert [(r["id"], r["can_unqueue"]) for r in rows] == [("a|Low", True), ("b", False)]
    assert "function showLine(" in PAGE and 't.id.split("|")[0]' in PAGE


def test_one_of_a_games_settings_leaves_the_line(qapp):
    from PySide6.QtWidgets import QLabel
    from app.ui import run_tests
    w = window([], [("a", "Low"), ("a", "High"), ("b", "Low")])
    w.status_label, w.tests_page = QLabel(), NS(refresh_progress=lambda: None)
    w.automation_panel = NS(drop_queued=lambda i: "no run is going on")
    a = w.run_line[0].entry
    assert run_tests.unqueue(w, a, "Low") is None and len(w.run_line) == 2 and "A (Low) was taken" in w.status_label.text()
    assert run_tests.unqueue(w, a, "Low") == "it is not in line" and len(w.run_line) == 2
    assert run_tests.unqueue(w, a) is None and [x.entry.id for x in w.run_line] == ["b"]


def test_a_games_card_shows_its_runs(qapp):
    from PySide6.QtWidgets import QLabel, QPushButton, QWidget
    from app.catalog import AUTOMATIC, INSTALLED, TestEntry
    from app.ui.tests_page import GameCard
    e = TestEntry(id="a", name="A", group="game", mode=AUTOMATIC, state=INSTALLED, state_reason="", compatible=True,
                  compatibility_reason="", verified=True, official_url=None, source="workload", ref=None)
    card, out = GameCard(e, None, lambda: None, lambda x: None), []
    own = QWidget()
    card.set_settings(own)
    rows = [{"id": "a", "name": "A", "settings": s, "state": st, "text": t} for s, st, t in (
        ("Ultra", "again", "142.8 FPS · Run again"), ("High", "running", "run 2 of 3"), ("Low", "queued", ""))]
    card.set_state("running")
    card.show_runs(rows, out.append)
    assert card.state.text() == "Running now · 1 of 3 done" and own.isHidden()
    texts = [x.text() for x in card.runs.findChildren(QLabel) if x.text() != "●"]
    assert texts[:5] == ["Ultra", "142.8 FPS · Run again", "High", "run 2 of 3", "Low"]
    skips = card.runs.findChildren(QPushButton)
    assert len(skips) == 1
    skips[0].click()
    assert out == ["Low"]
    first = card.runs_rows.itemAt(0).widget()
    card.show_runs([dict(r) for r in rows], out.append)
    assert card.runs_rows.itemAt(0).widget() is first         # nothing changed: nothing drawn again
    card.show_runs([{**r, "state": "ok"} for r in rows], out.append)
    card.set_state("ok")
    assert not own.isHidden() and card.state.text() == "The line is over · 3 of 3 done"
    card.show_runs([], out.append)
    assert card.runs.isHidden()


def test_a_line_from_its_start_to_its_end(qapp, tmp_path, monkeypatch):
    """The whole window: one game, three settings, each run started and ended as the app does it."""
    import app.ui.run_tests as rt
    from app.catalog import AUTOMATIC, INSTALLED, TestEntry
    from app.database import Database
    from app.games.presets import GamePreset
    from app.ui.main_window import MainWindow
    with patch.object(MainWindow, "start_scan"):
        w = MainWindow(Database(str(tmp_path / "w.db")), {"cpu_brand": "quick name"})
    try:
        w.frame_panel.data_dir = tmp_path / "data"
        w.frame_panel.data_dir.mkdir()
        panel, now = w.automation_panel, {"on": False}
        monkeypatch.setattr(rt, "read_offered", lambda games, data_dir: {})
        monkeypatch.setattr(rt, "lacking_asked", lambda p: {})
        monkeypatch.setattr(rt, "write_report", lambda *a, **k: tmp_path / "r.html")
        monkeypatch.setattr(rt, "line_summary", lambda window, opener=None: None)
        monkeypatch.setattr(rt, "when_free", lambda window, start, tries=0: start(window))
        monkeypatch.setattr("app.library.sync.after_run", lambda *a: None)
        monkeypatch.setattr(rt.notify, "run_over", lambda *a, **k: None)
        monkeypatch.setattr(lp, "outcome", lambda db, sid: ("again", "142.8 FPS · Run again") if sid == 1 else ("ok", "80 FPS"))
        monkeypatch.setattr(panel, "start_plan", lambda **k: now.update(on=True) or True)
        monkeypatch.setattr(panel, "is_running", lambda: now["on"])
        monkeypatch.setattr(rt, "plan_state", lambda panel, result: RunState(
            now["on"], 1, 4, "Cyberpunk: run 1 of 3", marks={"cp": "running"} if now["on"] else {}, counts=""))
        game = TestEntry(id="cp", name="Cyberpunk", group="game", mode=AUTOMATIC, state=INSTALLED, state_reason="",
                         compatible=True, compatibility_reason="", verified=True, official_url=None, source="workload",
                         ref=NS(id="cp", script={"steam_app": 1091500}))
        w.tests_page.set_section("games")
        w.tests_page.set_entries([game])
        sets = [GamePreset(quality=q) for q in ("ultra", "high", "low")]
        choice = rt.RunChoice(3, 1, 0, sets[0], game_presets={"1091500": sets[0]}, game_sets={"1091500": sets})
        assert rt.start_tests(w, [game], ask=lambda *a: choice)
        w.tests_page.timer.stop()
        card = w.tests_page.items["cp"]

        def states():
            w.tests_page.refresh_progress()
            return [r["state"] for r in card.shown_runs]
        assert states() == ["running", "queued", "queued"] and card.state.text() == "Running now · 0 of 3 done"
        assert w.tests_page.progress_label.text() == "Cyberpunk · Ultra · run 1 of 3"
        assert w.tests_page.line_label.text() == "Test 1 of 3 in the line"
        phone = w.remote.api._state_core()
        assert phone["text"] == "Cyberpunk · Ultra · run 1 of 3" and phone["step"] == "Test 1 of 3 in the line"
        assert [t["id"] for t in phone["tests"]] == ["cp|Ultra", "cp|High", "cp|Low"]
        w.tests_page.unqueue_one.emit(game, "High")     # Skip on one row
        assert states() == ["running", "queued"]
        now["on"] = False
        panel.on_plan_finished(1, "done")
        assert states() == ["again", "running"] and card.state.text() == "Running now · 1 of 2 done"
        now["on"] = False
        panel.on_plan_finished(2, "done")
        assert states() == ["again", "ok"] and card.state.text() == "The line is over · 2 of 2 done"
        w.tests_page.watch(RunState, lambda: None)      # an install after it: the old line is not shown
        assert states() == []
    finally:
        now["on"] = False
        w.close()


def test_each_game_has_its_own_card_on_the_phone_and_only_start_stays_at_the_bottom():
    """Owner 2026-12-26: no one preset for every game, a second game's settings can be added, the bottom holds only
    Start (it covered the whole list)."""
    from app.remote.page import PAGE
    assert "One preset for every game" not in PAGE and "Preset of" not in PAGE
    bottom = PAGE.split('<div class="sticky">')[1].split("</section>")[0]
    assert 'id="start"' in bottom and "<input" not in bottom and "<select" not in bottom and "<p" not in bottom
    draw = PAGE.split("function drawGame(id) {")[1].split("\n}")[0]
    assert "+ Add these settings to the line" in draw and "gSets[id]" in draw
    assert "c.checked = true" in draw.split('add.addEventListener("click"')[1].split("});")[0]     # added = it plays
    start = PAGE.split('$("start").onclick')[1]
    assert "[id, gameNow(id).p]" in start and "gSets[id].map((s) => s.preset)" in start
    reload = PAGE.split("async function reloadInfo() {")[1].split("\n}")[0]
    assert reload.index("/api/info") < reload.index("input:checked")      # a tick made while it loads stays


def test_what_runs_now_is_green_on_the_pc_and_on_the_phone():
    from app.remote.page import PAGE
    from app.ui.tests_page import MARK_COLOR, ROW_COLOR
    assert ROW_COLOR["running"] == MARK_COLOR["running"]
    assert ".lrow .dot.running" not in PAGE and ".dot.running { background:var(--accent)" in PAGE


def test_the_phone_says_how_old_its_picture_is_and_asks_again_when_it_wakes():
    """Owner 2026-12-26: the phone slept 8 minutes, then showed the old line under "The PC does not answer"."""
    from app.remote.page import PAGE
    asked = PAGE.split("async function refresh() {")[1].split("\n}")[0]
    assert 'missed < 3 ? "Connecting to the PC..."' in asked and "as it was at" in asked and "missed = 0" in asked
    assert "if (!document.hidden && timer) refresh();" in PAGE


@pytest.mark.parametrize("resting", [True, False])
def test_the_phone_shows_the_next_game_from_the_start(qapp, tmp_path, resting):
    """Cyberpunk (a plan test) runs, a Steam game waits: on the phone already in the 30 s rest check."""
    from app.database import Database
    from app.ui.main_window import MainWindow
    with patch.object(MainWindow, "start_scan"):
        w = MainWindow(Database(str(tmp_path / "w.db")), {"cpu_brand": "quick name"})
    try:
        lp.started(w, [NS(id="cp", name="Cyberpunk")], "Ultra")
        w.run_line = [NS(entry=NS(id="steam_1", name="Far Cry 6"), prepared=NS(settings_name="High"))]
        w.tests_page.rest_locked = resting
        assert [(t["name"], t["state"]) for t in w.remote.api._state_core()["tests"]] == [
            ("Cyberpunk", "running"), ("Far Cry 6", "queued")]
    finally:
        w.run_line = []
        w.close()


def test_the_phone_does_not_wait_for_ever_for_an_answer():
    """2026-12-27: a phone just awake asked into a network not back yet: no answer and no error, so the old picture
    stood there with no word. Only the state has the limit: a start or a list of models may take longer."""
    from app.remote.page import PAGE
    call = PAGE.split("async function call(")[1].split("\n}")[0]
    assert "stop.abort(), ms" in call and "opt.signal = stop.signal" in call
    assert 'call("/api/state", undefined, 4000)' in PAGE and PAGE.count("undefined, 4000)") == 1


def test_the_games_line_says_how_long_games_really_took(qapp, tmp_path, monkeypatch):
    """Owner 2026-12-31: "about 2 min" for five games: one game's measured part, the other four counted as nothing."""
    from app.catalog import AUTOMATIC, INSTALLED, TestEntry
    from app.ui.tests_page import TestsPage
    monkeypatch.setattr(lp, "outcome", lambda db, sid: ("ok", "80 FPS"))
    clock = {"now": 1000.0}
    monkeypatch.setattr(lp.time, "monotonic", lambda: clock["now"])
    w = NS(db=None, frame_panel=NS(data_dir=tmp_path))

    def go(test_id, seconds, group="game", **how):
        lp.started(w, [NS(id=test_id, name=test_id, group=group)])
        clock["now"] += seconds
        lp.over(w, 1, **how)
    assert lp.game_seconds(w) == {}
    for seconds in (400, 420, 2000):            # one of them waited long for a quiet PC
        go("steam_1", seconds)
    go("steam_1", 30, stopped=True)
    go("7zip", 60, group="cpu")
    assert lp.game_seconds(w) == {"steam_1": 420}
    games = [TestEntry(id=f"steam_{i}", name=f"Game {i}", group="game", mode=AUTOMATIC, state=INSTALLED,
                       state_reason="", compatible=True, compatibility_reason="", verified=True, official_url=None,
                       source="steam", ref={"app_id": str(i), "name": f"Game {i}"}, expected_minutes=1.5)
             for i in (1, 2, 3)]
    page = TestsPage()
    page.set_section("games")
    page.set_entries(games)
    assert "min" not in page.games_info.text()          # nothing timed yet: no time said
    page.game_seconds = lambda: lp.game_seconds(w)
    page.update_run_button()
    assert "about 7 min + 2 games not timed yet" in page.games_info.text()
    go("steam_2", 600)
    go("steam_3", 600)
    page.update_run_button()
    assert "<b>about 27 min</b>" in page.games_info.text()
