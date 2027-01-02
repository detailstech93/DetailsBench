"""This PC and Tests screens, and running tests from them (REAL child process, REAL temporary database)."""

import time
import sys
from unittest.mock import patch

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QApplication, QLabel, QWidget

from app.catalog import ASSISTED, AUTOMATIC, INSTALLED, MISSING, TestEntry
from app.database import Database
from app.ui.main_window import MainWindow
from app.ui.run_tests import RunChoice, plan_profile, split_entries, start_tests
from app.ui.tests_page import TestsPage
from app.ui.this_pc_page import ThisPcPage, spec_cards, specs_text
from tests.test_automation_ui import workload

PROFILE = {"cpu": {"value": "Test CPU 9000", "status": "detected", "source": "wmi"},
           "ram_gb": {"value": 64, "status": "detected"},
           "gpu": {"value": ["GPU A", "GPU B"], "status": "unverified"},
           "os_name": {"value": "Windows 11", "status": "detected"},
           "native_arch": {"value": "arm64", "status": "detected"},
           "process_arch": {"value": "x64", "status": "detected"},
           "is_virtual_machine": {"value": False, "status": "detected"},
           "vulkan": {"value": None, "status": "unavailable"}}


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication(sys.argv)


def entry(id, state=INSTALLED, mode=AUTOMATIC, group="cpu", compatible=True, url=None, source="workload", ref=None):
    return TestEntry(id=id, name=id, group=group, mode=mode, state=state, state_reason="", compatible=compatible,
                     compatibility_reason="" if compatible else "runs on linux only", verified=True,
                     official_url=url, source=source, ref=ref)


def rows(cards):
    return {(card, name): (text, status) for card, items in cards for name, text, status in items}


def test_spec_cards_from_the_profile_and_before_it_is_ready():
    r = rows(spec_cards({"core_count": 8, "thread_count": 16, "cpu_brand": "quick name"}, PROFILE))
    assert r[("Processor", "CPU")] == ("Test CPU 9000", "detected")
    assert r[("Processor", "Cores / threads")] == ("8 / 16", "detected")
    assert r[("Graphics", "GPU")] == ("GPU A, GPU B", "unverified")
    assert r[("Graphics", "Vulkan")] == (None, "unavailable")
    assert r[("Operating system", "Virtual machine")] == ("no", "detected")
    assert r[("Platform", "This app runs as")] == ("x64 (emulated)", "detected")
    early = rows(spec_cards({"cpu_brand": "quick name", "ram_size_gb": 32}, None))
    assert early[("Processor", "CPU")] == ("quick name", "detected")
    assert early[("Memory", "Installed")] == ("32 GB", "detected")
    text = specs_text(spec_cards({}, PROFILE))
    assert "GPU: GPU A, GPU B (not certain)" in text and "Vulkan: not available" in text


def test_this_pc_page_shows_cards_and_copies(qapp):
    page = ThisPcPage({"cpu_brand": "quick name"})
    assert page.value_labels[("Processor", "CPU")].text() == "quick name"
    page.set_profile(PROFILE)
    assert page.value_labels[("Processor", "CPU")].text() == "Test CPU 9000"
    assert "not certain" in page.value_labels[("Graphics", "GPU")].text()
    assert "Test CPU 9000" in page.copy_specs() and QApplication.clipboard().text().startswith("Processor")
    page.deleteLater()                        # freed now, not at Python's exit (a crash there otherwise)
    QApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def test_tests_page_marks_selection_links_and_run(qapp):
    opened, runs = [], []
    page = TestsPage(open_url=opened.append)
    page.run_requested.connect(runs.append)
    page.set_entries([entry("a"), entry("b", group="storage"),
                      entry("gone", state=MISSING, url="https://example.org/dl"),
                      entry("linux_only", compatible=False)])
    assert "3 tests can run on this PC; 2 of them are installed. 1 more" in page.summary.text()
    assert set(page.items) == {"a", "b", "gone"}              # the other system's test is hidden
    page.show_all.setChecked(True)
    assert "linux_only" in page.items and not page.items["linux_only"].flags() & Qt.ItemIsUserCheckable
    assert not page.items["gone"].flags() & Qt.ItemIsUserCheckable
    page.tree.itemWidget(page.items["gone"], 5).click()
    assert opened == ["https://example.org/dl"]
    assert page.run_btn.text() == "Run all 2 tests..."      # nothing ticked: the one button runs them all
    page.select_all_installed()
    assert sorted(page.selected_ids()) == ["a", "b"] and page.run_btn.text() == "Run selected (2)..."
    page.set_entries(page.entries)                             # a rescan keeps the ticks
    assert sorted(page.selected_ids()) == ["a", "b"]
    page.run_btn.click()
    assert [e.id for e in runs[0]] == ["a", "b"]
    page.tree.itemWidget(page.items["b"], 5).click()
    assert [e.id for e in runs[1]] == ["b"]


def test_split_and_profile():
    a, s, m = entry("a"), entry("s", mode=ASSISTED, source="steam"), entry("m", state=MISSING)
    assert split_entries([a, s, m]) == ([a], [s])
    from app.profiles import RunProfile
    p = plan_profile(RunProfile("Standard", 3, 1, 600, 0, builtin=True), RunChoice(5, 0, 10))
    assert (p.repetitions, p.warmup_runs, p.cooldown_seconds, p.builtin) == (5, 0, 10, False)
    assert p.name == "Standard (Tests screen: 5x)"


def test_window_starts_on_this_pc_and_runs_tests_with_chosen_count_then_opens_report(qapp, tmp_path):
    with patch.object(MainWindow, "start_scan"):
        w = MainWindow(Database(str(tmp_path / "w.db")), {"cpu_brand": "quick name"})
    try:
        assert w.pages.currentWidget() is w.this_pc_page and w.nav_buttons["this_pc"].isChecked()
        w.nav_buttons["about"].click()
        assert w.pages.currentWidget() is w.about_page and not w.nav_buttons["this_pc"].isChecked()
        w.show_page("this_pc")
        w.this_pc_page.tests_btn.click()
        assert w.pages.currentWidget() is w.tests_page
        panel = w.automation_panel
        panel.output_root = tmp_path / "automation_runs"
        panel.telemetry_box.setChecked(False)
        panel.confirm = lambda text: (panel.__dict__.setdefault("asked", []).append(text), True)[1]
        wl = workload("py_score", "print('SCORE=42')")
        opened = []
        started = start_tests(w, [entry("py_score", ref=wl)], ask=lambda *a: RunChoice(2, 0, 0),
                              opener=opened.append)
        page = w.tests_page
        assert started and w.pages.currentWidget() is page          # stays on Tests
        assert "2" in panel.asked[0]
        assert page.progress_box.isVisibleTo(w) and page.busy and not page.run_btn.isEnabled()
        seen = []
        page.run_requested.connect(seen.append)
        page.request_run([entry("py_score", ref=wl)])                # a second test must wait
        assert seen == []
        while panel.worker.isRunning():
            qapp.processEvents()
            time.sleep(0.01)   # a busy loop of processEvents wore out None's count on Linux (PySide6, Python 3.10)
        qapp.processEvents()
        page.refresh_progress()
        assert not page.busy and page.progress_bar.value() == 100
        assert "done" in page.progress_label.text() and "Report opened" not in page.progress_label.text()
        runs = w.db.get_runs(panel.last_session_id, include_test=True)
        assert [r["status"] for r in runs] == ["completed", "completed"] and runs[0]["score"] == 42
        assert len(opened) == 1 and opened[0].parent == tmp_path / "reports"
        assert "py_score" in opened[0].read_text(encoding="utf-8")
        assert not page.report_btn.isHidden()
        page.report_btn.click()                                # opens the same report again
        assert len(opened) == 2 and opened[1] == opened[0]
        assert panel.on_plan_finished is None                  # one plan, one report
        # cancelled at the repetitions question: nothing runs
        before = len(w.db.get_sessions(include_test=True))
        assert not start_tests(w, [entry("py_score", ref=wl)], ask=lambda *a: None, opener=opened.append)
        assert len(w.db.get_sessions(include_test=True)) == before and len(opened) == 2
    finally:
        with patch.object(w.automation_panel, "shutdown"):
            w.close()


def test_progress_helpers_and_stop(qapp):
    from app.ui.tests_page import RunState, elapsed_text, progress_percent
    assert progress_percent(RunState(True, 1, 4)) == 25 and progress_percent(RunState(True, 0, None)) is None
    assert elapsed_text(65) == "1:05" and elapsed_text(3725) == "1:02:05"
    page = TestsPage()
    page.set_entries([entry("a")])
    state, stops = RunState(True, 1, 4, "7-Zip: run 1"), []
    page.watch(lambda: state, lambda: stops.append(1))
    assert page.progress_bar.value() == 25 and page.progress_label.text() == "7-Zip: run 1 · run 2 of 4"   # the mock-up's line
    assert not page.tree.itemWidget(page.items["a"], 5).isEnabled()
    page.stop_btn.click()
    assert stops == [1] and page.stop_btn.text() == "Stopping..."
    state = RunState(True, 0, None, "game capture")
    page.refresh_progress()
    assert page.progress_bar.maximum() == 0                      # moving bar without a run count
    state = RunState(False, 2, 4, "Session #3 done: 1 cancelled.")
    page.refresh_progress()
    assert not page.busy and page.progress_label.text() == "Session #3 done: 1 cancelled."
    assert page.tree.itemWidget(page.items["a"], 5).isEnabled() and not page.timer.isActive()
    assert page.skip_btn.isHidden() and not page.skip()             # one test: no Skip button


def test_skip_button_only_for_a_plan_of_several_tests(qapp):
    from app.ui.tests_page import RunState
    page = TestsPage()
    page.set_entries([entry("a"), entry("b")])
    skips, stops = [], []
    page.watch(lambda: RunState(True, 1, 4, "a: run 2"), lambda: stops.append(1), skip=lambda: skips.append(1))
    assert not page.skip_btn.isHidden() and page.can_skip()
    page.skip_btn.click()
    assert skips == [1] and stops == [] and page.busy           # only the test going on ends; the plan goes on
    page.stop_btn.click()
    assert stops == [1] and not page.skip()                     # stopping: nothing left to skip


def test_manual_test_waits_for_the_score(qapp):
    page, recorded = TestsPage(), []
    page.offer_record("Cinebench was started.", lambda: recorded.append(1))
    assert page.busy and page.record_btn.isVisibleTo(page) and page.progress_bar.maximum() == 0
    page.record_btn.click()
    assert recorded == [1] and not page.busy and not page.record_btn.isVisibleTo(page)


def test_cancel_in_the_score_window_keeps_the_button_and_there_is_no_skip(qapp):
    """Owner 2026-12-25: after Cancel the scores of a finished test could never be typed."""
    page, answers, after = TestsPage(), [False, "report"], []
    page.offer_record("Finished.", lambda: answers.pop(0), after.append)
    page.record_btn.click()
    assert page.busy and page.record_btn.isVisibleTo(page) and after == []
    page.record_btn.click()
    assert not page.busy and after == [False]
    page.offer_record("Finished.", lambda: False, after.append)
    page._record()
    assert not page.skip_btn.isVisibleTo(page) and not page.skip()      # nothing waits after it: only Stop
    page._stop()
    page.refresh_progress()
    assert after == [False, True] and not page.busy and not page.record_btn.isVisibleTo(page)


def test_plan_state_waits_for_the_finished_signal():
    from types import SimpleNamespace
    from app.ui.run_tests import plan_state
    running = [True]
    panel = SimpleNamespace(is_running=lambda: running[0], step=(1, 4, "7-Zip: run 1"),
                            lhm=SimpleNamespace(busy=lambda: False, active=lambda: False), on_plan_finished=object())
    result = {}
    assert plan_state(panel, result).running and result["started"]
    running[0] = False                                 # thread ended, signal not delivered yet
    s = plan_state(panel, result)
    assert s.running and s.text == "Writing the report..."
    result["final"] = (4, 4, "Session #1 done.")
    assert plan_state(panel, result) == plan_state(panel, result) and not plan_state(panel, result).running
    never = SimpleNamespace(is_running=lambda: False, step=(0, 0, ""), lhm=SimpleNamespace(busy=lambda: False, active=lambda: False),
                            on_plan_finished=object())
    assert plan_state(never, {}).text == "Not started." and never.on_plan_finished is None
    asked = SimpleNamespace(is_running=lambda: False, step=(0, 0, ""), lhm=SimpleNamespace(busy=lambda: False, active=lambda: False),
                            on_plan_finished=object(), asking=True)      # start question open after the sensors
    assert plan_state(asked, {}).running and asked.on_plan_finished is not None
    # the sensors were started first (22 Dec 2026): their step is "active" until the run starts, the countdown shows
    asked.lhm.active, asked.rest_left = (lambda: True), 12
    assert plan_state(asked, {}).text == "Measuring the PC at rest before the run: 12 s left..."
    assert plan_state(asked, {}).share == 0.6          # the bar fills over the check
    asked.asking = False                               # still being started: the sensors' own line
    assert plan_state(asked, {}).text.startswith("Preparing the temperature sensors")



def test_progress_bar_moves_during_a_long_run():
    from types import SimpleNamespace
    from app.ui.run_tests import plan_state
    from app.ui.tests_page import progress_percent
    panel = SimpleNamespace(is_running=lambda: True, step=(0, 1, "Stress test: CPU: run 1 started"),
                            lhm=SimpleNamespace(busy=lambda: False, active=lambda: False), run_progress=lambda: (0.25, 450.0))
    s = plan_state(panel, {})
    assert progress_percent(s) == 25 and s.text.endswith("(7:30 left)")
    # GMKtec, 2026-12-25: a slow graphics chip went past the usual time and "0:00 left" stood for minutes
    panel.run_progress = lambda: (0.97, 0.0)
    assert plan_state(panel, {}).text.endswith("(taking longer than usual)")
    panel.run_progress = lambda: (1.0, 0.0)             # a stress test's set time is over
    assert plan_state(panel, {}).text.endswith("(0:00 left)")


OFFERED = {"1091500": ({"resolution": ["2560x1440"], "preset": ["Custom", "Ultra"], "upscaler": ["Off", "DLSS Quality"],
                        "ray_tracing": ["Off", "Low", "Medium", "Ultra"]}, None),
           "750920": (None, "the app cannot set this game's settings")}


def test_preset_box_shows_what_each_game_gets(qapp):
    from app.games.presets import GamePreset
    from app.ui.run_tests import PresetBox
    box = PresetBox([("1091500", "Cyberpunk 2077"), ("750920", "Shadow of the Tomb Raider")], OFFERED,
                    GamePreset(ray_tracing="ultra"))
    # the game's ray tracing levels; nothing chosen yet is Raw (owner, 2026-11-20: upscaling only when chosen)
    assert box.preset() == GamePreset(ray_tracing="ultra", upscaler="off", frame_gen="off")
    assert box.combos["mode"].currentData() == "raw"
    box.combos["quality"].setCurrentIndex(box.combos["quality"].findData("high"))
    box.combos["mode"].setCurrentIndex(box.combos["mode"].findData("upscaling"))
    box.combos["upscaler"].setCurrentIndex(box.combos["upscaler"].findData("dlss"))
    assert box.preset() == GamePreset(upscaler="dlss", frame_gen="off", ray_tracing="ultra", quality="high")
    text = box.summary.text()
    assert "Cyberpunk 2077: Upscaler DLSS" in text and "Ray tracing Ultra" in text
    assert "not set: Quality High (the game was never seen" in text
    assert "Shadow of the Tomb Raider: settings cannot be set (the app cannot set this game's settings)" in text
    res = box.combos["resolution"]
    assert [res.itemData(i) for i in range(res.count())][:3] == ["1280x720", "1920x1080", "2560x1440"]


def test_a_game_without_an_upscaler_keeps_raw_for_the_next_run(qapp):
    """Fedora 2026-11-19: BL3 alone (no upscaler, no ray tracing) saved "keep" over Raw; Cyberpunk then ran with
    FSR 2 at the next run."""
    from app.games.presets import GamePreset
    from app.ui.run_tests import PresetBox
    raw = GamePreset(resolution="1280x720", quality="medium", upscaler="off", ray_tracing="off", frame_gen="off")
    bl3 = {"397540": ({"resolution": ["1280x720"], "preset": ["Low", "Medium"]}, None)}
    box = PresetBox([("397540", "Borderlands 3")], bl3, raw)
    assert box.combos["mode"].isHidden()
    got = box.preset()
    assert (got.upscaler, got.frame_gen, got.ray_tracing) == ("off", "off", "off")


def test_preset_box_offers_what_the_card_runs_and_a_preset_per_game(qapp):
    """Owner, 2026-10-20: the owner chooses; the best is marked recommended; what the card cannot run is hidden."""
    from app.games.presets import GamePreset
    from app.ui.run_tests import PresetBox

    def items(box, key):
        c = box.combos[key]
        return [(c.itemData(i), c.itemText(i)) for i in range(c.count())]
    amd = PresetBox([("1091500", "Cyberpunk 2077")], OFFERED, GamePreset(), "AMD Radeon RX 7900 XTX")
    amd.combos["mode"].setCurrentIndex(amd.combos["mode"].findData("upscaling"))
    assert items(amd, "upscaler") == [("fsr", "FSR (recommended)"), ("xess", "XeSS")]       # no DLSS on AMD
    assert amd.combos["frame_gen"].isHidden()
    amd.combos["mode"].setCurrentIndex(amd.combos["mode"].findData("upscaling_fg"))
    assert items(amd, "upscaler") == [("fsr", "FSR (recommended)")]                   # XeSS frame gen: Arc only
    assert items(amd, "frame_gen") == [("x2", "On, 2x (recommended)")]
    assert amd.preset() == GamePreset(upscaler="fsr", frame_gen="x2")
    games = [("1091500", "Cyberpunk 2077"), ("1174180", "Red Dead Redemption 2")]
    box = PresetBox(games, OFFERED, GamePreset(quality="high"), "NVIDIA GeForce RTX 5080")
    box.combos["mode"].setCurrentIndex(box.combos["mode"].findData("upscaling_fg"))
    assert items(box, "frame_gen")[0] == ("x2", "On, 2x (recommended)") and len(items(box, "frame_gen")) == 3
    assert box.combos["upscaler"].currentData() == "dlss"
    box.same.setChecked(False)
    box.which.setCurrentIndex(1)
    assert not box.combos["mode"].isHidden()               # Red Dead Redemption 2: DLSS / FSR (2026-10-29)
    box.combos["resolution"].setCurrentIndex(box.combos["resolution"].findData("1920x1080"))
    got = box.presets()
    assert got["1091500"] == GamePreset(upscaler="dlss", frame_gen="x2", quality="high")
    assert got["1174180"] == GamePreset(resolution="1920x1080", quality="high")
    box.which.setCurrentIndex(0)
    assert box.combos["mode"].currentData() == "upscaling_fg"        # each game shows its own preset



def test_preset_box_offers_only_what_the_game_has(qapp):
    """Owner, 2026-10-23: Far Cry 6 has no DLSS and no frame generation, so they are not offered at all; its
    quality is High or Ultra, its upscaler FSR 1.0."""
    from app.games.presets import GamePreset
    from app.ui.run_tests import PresetBox

    def data(box, key):
        c = box.combos[key]
        return [c.itemData(i) for i in range(c.count())]
    fc6 = {"2369390": ({"upscaler": ["Off", "FSR 1.0"], "preset": ["High", "Ultra"],
                        "dxr_reflections": [True, False], "dxr_shadows": [True, False]}, None)}
    box = PresetBox([("2369390", "Far Cry 6")], fc6, GamePreset(quality="low", frame_gen="x2", upscaler="dlss"),
                    "NVIDIA GeForce RTX 5080")
    assert data(box, "mode") == ["keep", "raw", "upscaling"]           # no frame generation in the game
    assert data(box, "quality") == ["high", "ultra", "keep"]
    assert box.preset().quality == "keep"                               # Low: the game's preset has none
    box.combos["mode"].setCurrentIndex(box.combos["mode"].findData("upscaling"))
    assert data(box, "upscaler") == ["fsr"] and box.combos["frame_gen"].isHidden()
    assert box.preset() == GamePreset(upscaler="fsr")
    assert "not set" not in box.summary.text()
    cs2 = PresetBox([("730", "Counter-Strike 2")], {"730": ({"resolution": ["1920x1080"]}, None)}, GamePreset())
    assert [k for k in cs2.KEYS if not cs2.combos[k].isHidden()] == ["resolution"]
    both = PresetBox([("2369390", "Far Cry 6"), ("1091500", "Cyberpunk 2077")], dict(fc6, **OFFERED), GamePreset(),
                     "NVIDIA GeForce RTX 5080")
    assert "low" in data(both, "quality")                               # one preset: what any of them has
    both.same.setChecked(False)
    assert data(both, "quality") == ["high", "ultra", "keep"]           # Far Cry 6's own


def test_one_game_from_the_tests_screen_asks_counts_and_preset_then_starts_without_the_settings_window(
        qapp, tmp_path, monkeypatch):
    import app.ui.run_tests as rt
    from app.games.presets import GamePreset
    from app.games.settings_file import SAVED_KEY
    from app.paths import load_settings
    with patch.object(MainWindow, "start_scan"):
        w = MainWindow(Database(str(tmp_path / "w.db")), {"cpu_brand": "quick name"})
    try:
        frame = w.frame_panel
        frame.data_dir = tmp_path / "data"                       # never the settings of this PC
        monkeypatch.setattr(rt, "read_offered", lambda games, data_dir: dict(OFFERED))
        calls = []
        monkeypatch.setattr(frame, "refresh_games", lambda: None)
        monkeypatch.setattr(frame, "select_game", lambda app_id: calls.append(("select", app_id)) or True)
        monkeypatch.setattr(frame, "benchmark_game", lambda **kw: calls.append(("bench", kw)) or True)
        asked = []

        def ask(window, entries, profile, others, games, offered, initial):
            asked.append((games, initial))
            return RunChoice(5, 2, 0, GamePreset("keep", "dlss", "off", "ultra"))
        game = entry("cp", mode=ASSISTED, group="games", source="steam",
                     ref={"app_id": "1091500", "name": "Cyberpunk 2077", "store": "steam"})
        monkeypatch.setattr(frame, "is_running", lambda: bool(calls))      # running once the game started
        assert start_tests(w, [game], ask=ask)
        assert w.tests_page.get_state().marks == {"cp": "running"}       # its blinking dot, alone too
        w.tests_page.timer.stop()
        monkeypatch.setattr(frame, "is_running", lambda: False)
        assert asked == [([("1091500", "Cyberpunk 2077")], GamePreset())]
        assert calls == [("select", "1091500"), ("bench", {"ask_settings": False, "counts": (2, 5), "confirmed": False})]
        saved, _ = load_settings(tmp_path / "data")
        assert saved[SAVED_KEY] == {"1091500": {"upscaler": "DLSS Quality", "ray_tracing": "Off", "preset": "Ultra"}}
        assert rt.last_preset(tmp_path / "data") == GamePreset("keep", "dlss", "off", "ultra")   # offered next time
        assert "Cyberpunk 2077: Upscaler DLSS, Ray tracing Off, Quality Ultra." in w.status_label.text()
    finally:
        w.close()



def test_several_games_run_one_after_another_with_one_dialog(qapp, tmp_path, monkeypatch):
    """Owner, 2026-11-04: Run on several games asks once (counts and settings for all or per game), then each
    game runs alone after the one before; only the first asks to start, and stopping one stops the rest."""
    import app.ui.run_tests as rt
    from app.games.presets import GamePreset
    with patch.object(MainWindow, "start_scan"):
        w = MainWindow(Database(str(tmp_path / "w.db")), {"cpu_brand": "quick name"})
    try:
        frame = w.frame_panel
        frame.data_dir = tmp_path / "data"
        monkeypatch.setattr(rt, "read_offered", lambda games, data_dir: dict(OFFERED))
        calls, now = [], {"running": False}
        monkeypatch.setattr(frame, "refresh_games", lambda: None)
        monkeypatch.setattr(frame, "select_game", lambda app_id: calls.append(("select", app_id)) or True)

        def bench(**kw):
            calls.append(("bench", kw))
            now["running"] = True
            return True
        monkeypatch.setattr(frame, "benchmark_game", bench)
        monkeypatch.setattr(frame, "is_running", lambda: now["running"])
        asked = []

        def ask(window, entries, profile, others, games, offered, initial):
            asked.append(games)
            return RunChoice(3, 1, 0, GamePreset(), game_presets={"1": GamePreset(quality="low")})
        games = [entry(i, mode=ASSISTED, group="game", source="steam",
                       ref={"app_id": i, "name": f"Game {i}", "store": "steam"}) for i in ("1", "2", "3")]
        assert start_tests(w, games, ask=ask)
        w.tests_page.timer.stop()
        assert asked == [[("1", "Game 1"), ("2", "Game 2"), ("3", "Game 3")]]     # one dialog for all
        assert calls == [("select", "1"), ("bench", {"ask_settings": False, "counts": (1, 3), "confirmed": False})]
        assert [x.entry.id for x in w.run_line] == ["2", "3"]
        assert "1 first; then, each alone: 2, 3. Stopping one stops the rest." in w.status_label.text()
        now["running"] = False
        monkeypatch.setattr(w.tests_page, "busy", True, raising=False)
        assert rt.start_waiting(w) is True                     # what game 1's end does (line_next)
        assert calls[-1] == ("bench", {"ask_settings": False, "counts": (1, 3), "confirmed": True})
        assert calls[-2] == ("select", "2") and [x.entry.id for x in w.run_line] == ["3"]
        rt.line_next(w, stopped=True)                          # game 2 stopped: game 3 never starts
        assert w.run_line == []
    finally:
        now["running"] = False
        w.close()


def test_stop_in_the_rest_check_leaves_no_row_of_the_line_on_the_cards(qapp, tmp_path, monkeypatch):
    """Owner's laptop, 2026-12-30: Stop before the first game opened; the cards still said it ran and "In line"."""
    import app.ui.run_tests as rt
    from app.games.presets import GamePreset
    from app.ui import line_progress as lp
    from app.ui.tests_page import rest_done, rested, resting
    with patch.object(MainWindow, "start_scan"):
        w = MainWindow(Database(str(tmp_path / "w.db")), {"cpu_brand": "quick name"})
    page, frame, now = w.tests_page, w.frame_panel, {"running": False, "stop": True}
    try:
        frame.data_dir = tmp_path / "data"
        frame.data_dir.mkdir()
        monkeypatch.setattr(rt, "read_offered", lambda games, data_dir: dict(OFFERED))
        monkeypatch.setattr(frame, "refresh_games", lambda: None)
        monkeypatch.setattr(frame, "select_game", lambda app_id: True)
        monkeypatch.setattr(frame, "is_running", lambda: now["running"])

        def bench(**kw):
            frame.user_stopped = False
            resting(w, frame.rest_ids, frame)(5)
            seen.append(rows())
            rest_done(w)
            frame.rest_left = None
            if now["stop"]:
                rested(w, False)
                frame.user_stopped = True
                return False
            now["running"] = True
            return True
        monkeypatch.setattr(frame, "benchmark_game", bench)
        games = [entry(i, mode=ASSISTED, group="game", source="steam",
                       ref={"app_id": i, "name": f"Game {i}", "store": "steam"}) for i in ("1", "2")]
        page.set_entries(games)
        page.set_section("games")
        rows = lambda: {i: [r["state"] for r in page.items[i].shown_runs] for i in ("1", "2")}
        seen = []
        choice = RunChoice(3, 1, 0, GamePreset())
        start_tests(w, games, ask=lambda *a: choice)            # Stop before the first game opened
        assert seen == [{"1": ["running"], "2": ["queued"]}]
        assert w.run_line == [] and rows() == {"1": [], "2": []}
        now["stop"] = False
        assert start_tests(w, games, ask=lambda *a: choice)     # Stop before the second one
        now.update(running=False, stop=True)
        lp.over(w, None)
        rt.start_waiting(w)
        assert w.run_line == [] and rows() == {"1": ["failed"], "2": ["stopped"]}
        now["stop"] = False
        assert start_tests(w, games, ask=lambda *a: choice)     # Stop while a game runs
        lp.over(w, None, stopped=True)
        rt.line_next(w, stopped=True)
        assert rows() == {"1": [], "2": []}
    finally:
        now["running"] = False
        page.timer.stop()
        w.close()


def test_a_line_of_games_cancelled_at_the_first_leaves_nothing_in_line(qapp, tmp_path, monkeypatch):
    import app.ui.run_tests as rt
    from app.games.presets import GamePreset
    with patch.object(MainWindow, "start_scan"):
        w = MainWindow(Database(str(tmp_path / "w.db")), {"cpu_brand": "quick name"})
    try:
        frame = w.frame_panel
        frame.data_dir = tmp_path / "data"
        monkeypatch.setattr(rt, "read_offered", lambda games, data_dir: dict(OFFERED))
        monkeypatch.setattr(frame, "refresh_games", lambda: None)
        monkeypatch.setattr(frame, "select_game", lambda app_id: True)
        monkeypatch.setattr(frame, "benchmark_game", lambda **kw: False)     # "Cancelled; nothing was started."
        games = [entry(i, mode=ASSISTED, group="game", source="steam",
                       ref={"app_id": i, "name": f"Game {i}", "store": "steam"}) for i in ("1", "2")]
        assert not start_tests(w, games, ask=lambda *a: RunChoice(3, 1, 0, GamePreset()))
        assert getattr(w, "run_line", []) == []
    finally:
        w.close()

def test_game_of_finds_steam_games_and_game_scripts():
    from types import SimpleNamespace
    from app.ui.run_tests import game_of
    assert game_of(entry("a", source="steam", ref={"appid": 391220, "name": "ROTTR"})) == ("391220", "ROTTR")
    script = SimpleNamespace(script={"steam_app": 1091500})
    assert game_of(entry("cyberpunk", ref=script)) == ("1091500", "cyberpunk")
    assert game_of(entry("7zip", ref=SimpleNamespace(script={}))) is None
    assert game_of(entry("lib", source="library", ref=object())) is None


def test_games_have_their_own_section(qapp):
    """Owner, 2026-10-20: Tests and Games are apart; a selection never mixes them."""
    page = TestsPage()
    page.set_entries([entry("a"), entry("g", group="game")])
    assert list(page.items) == ["a"] and page.head.text() == "Tests"
    page.set_checked("a")
    page.set_section("games")
    assert list(page.items) == ["g"] and page.head.text() == "Games" and page.selected_ids() == []
    assert page.run_btn.text() == "Run all 1 game..." and page.tools_box.isHidden()   # nothing ticked
    assert page.buttons_box.isHidden() and page.legend.isHidden()      # the mock-up: no Install row on Games
    assert [e.id for e in page.section_entries()] == ["g"] and "built-in benchmark" in page.summary.text()
    page.select_all_installed()
    assert page.selected_ids() == ["g"]
    page.set_section("tests")
    assert list(page.items) == ["a"] and page.selected_ids() == []


def test_tests_with_a_typed_score_are_apart_and_cannot_be_ticked(qapp):
    from app.catalog import TYPED_GROUP
    page = TestsPage()
    page.set_entries([entry("a"), entry("geekbench_6", source="library")])
    tops = [page.tree.topLevelItem(i).text(0) for i in range(page.tree.topLevelItemCount())]
    assert tops == ["CPU (1)", f"{TYPED_GROUP} (1)"]
    item = page.items["geekbench_6"]
    assert not item.flags() & Qt.ItemIsUserCheckable
    assert page.tree.itemWidget(item, 5).text() == "Run alone..."
    page.set_all(True)
    assert page.selected_ids() == ["a"]


def test_typed_tests_stand_by_name_with_their_names_under_each_other(qapp):
    """Owner, 2026-12-28 (Q8B): Geekbench 7, not installed and so with a box, stood further right than the others, and
    3DMark stood between Geekbench's CPU and graphics tests."""
    page = TestsPage()
    page.set_entries([entry("geekbench_6", source="library"), entry("3dmark", source="library"),
                      entry("geekbench6_gpu_opencl", source="library", group="gpu")])
    assert list(page.items) == sorted(page.items, key=lambda i: page.items[i].text(0).lower())
    # owner, 2026-12-28: they said "Automatic", as the app starts the run
    from types import SimpleNamespace
    from app.catalog import AUTOMATIC
    from app.ui.tests_page import mode_text
    assert [mode_text(SimpleNamespace(mode=AUTOMATIC, waits_for_typed_score=lambda typed=typed: typed))
            for typed in (True, False)] == ["You type the score", "Automatic"]
    item = page.items["geekbench_6"]
    assert not item.icon(0).isNull()                    # the box's place is kept free
    page.show_marks({"geekbench_6": "ok"}, ["geekbench_6"])
    page.show_marks({}, [])
    assert item.icon(0).cacheKey() == item.plain.cacheKey()


def test_nothing_starts_while_the_app_scans_and_it_says_so(qapp):
    """Owner, 2026-10-20: while the app scans for tests nothing starts, and it is clear it is scanning."""
    page = TestsPage()
    page.set_entries([entry("a"), entry("b")])
    asked = []
    page.run_requested.connect(asked.append)
    page.set_checked("a")
    page.set_scanning(True)
    assert not page.scan_banner.isHidden() and "Scanning" in page.scan_banner.text()
    assert not page.run_btn.isEnabled() and not page.rescan_btn.isEnabled()
    assert not page.tree.itemWidget(page.items["b"], 5).isEnabled()
    page.request_run([page.entry("b")])
    assert asked == []
    page.set_scanning(False)
    assert page.scan_banner.isHidden() and page.run_btn.isEnabled()
    assert page.tree.itemWidget(page.items["b"], 5).isEnabled()
    page.request_run([page.entry("b")])
    assert len(asked) == 1


def test_queue_next_shows_while_tests_run_and_hands_the_ticked_tests_to_the_run(qapp, monkeypatch):
    """Owner, 2026-10-23: while tests run, ticked tests join that run (Queue next) instead of waiting for it."""
    from types import SimpleNamespace
    from PySide6.QtWidgets import QLabel
    from app.ui.run_tests import queue_tests
    from app.ui.tests_page import RunState
    page = TestsPage()
    a, b = entry("tool_a", ref="A"), entry("tool_b", ref="B")
    game = entry("game", mode=ASSISTED, group="game", source="steam", ref={"app_id": "1"})
    typed = entry("puget", mode=ASSISTED, source="library", ref="P")
    page.set_entries([a, b, game, typed])
    taking = {"now": False}
    page.can_add = lambda: taking["now"]
    state = RunState(True, 0, 2, "x", marks={"tool_a": "running"})
    page.watch(lambda: state, lambda: None)
    row = {k: page.tree.itemWidget(page.items[k], 5) for k in ("tool_a", "tool_b")}
    assert page.run_btn.text().startswith("Run all") and not page.run_btn.isEnabled() and not page.tree.isEnabled()
    taking["now"] = True
    page.refresh_progress()                    # the plan has started: a test's Run is Queue next (2026-10-24)
    assert page.tree.isEnabled()
    assert row["tool_b"].text() == "Queue next" and row["tool_b"].isEnabled()
    assert row["tool_a"].text() == "Run..." and not row["tool_a"].isEnabled()     # it is the test running
    typed_btn = page.tree.itemWidget(page.items["puget"], 5)
    assert typed_btn.text() == "Run alone..." and not typed_btn.isEnabled()   # you type its score: greyed (2026-10-24)
    page.set_section("games")
    game_btn = page.button_of(page.items["game"])
    assert game_btn.text() == "Queue next" and game_btn.isEnabled()     # its dialog, then in line (2026-10-24)
    page.set_section("tests")
    row = {k: page.tree.itemWidget(page.items[k], 5) for k in ("tool_a", "tool_b")}
    asked, ran = [], []
    page.queue_run_requested.connect(asked.append)
    page.run_requested.connect(ran.append)
    page.set_checked("tool_b", True)
    assert page.run_btn.text().startswith("Run selected") and not page.run_btn.isEnabled()   # never changes
    row["tool_b"].click()
    assert [[e.id for e in x] for x in asked] == [["tool_b"]] and ran == []
    state.marks["tool_b"] = "queued"          # in line now: its button is Skip (owner, 2026-10-24)
    page.refresh_progress()
    assert row["tool_b"].text() == "Skip" and row["tool_b"].isEnabled()
    out = []
    page.unqueue_requested.connect(out.append)
    row["tool_b"].click()
    assert [e.id for e in out] == ["tool_b"] and [[e.id for e in x] for x in asked] == [["tool_b"]]
    taking["now"] = False
    page.refresh_progress()
    assert row["tool_b"].text() == "Skip"             # still in line: it can still be taken out
    state.marks["tool_b"] = "running"
    page.refresh_progress()
    assert row["tool_b"].text() == "Run..." and not row["tool_b"].isEnabled()

    queued_refs = []
    panel = SimpleNamespace(can_queue=lambda: True, skip_test=lambda: None, is_running=lambda: True,
                            typed_runs=lambda: False,
                            queue_workloads=lambda refs: (queued_refs.extend(refs) or ["tool_b"],
                                                          {"tool_a": "already in this run"}))
    window = SimpleNamespace(automation_panel=panel, frame_panel=SimpleNamespace(is_running=lambda: False),
                             status_label=QLabel(), tests_page=page)
    from app.ui import run_tests
    asked_for = []
    chosen = SimpleNamespace(choice=None)
    monkeypatch.setattr(run_tests, "prepare_one", lambda w, e, ask: asked_for.append(e.id) or chosen)
    assert queue_tests(window, [a, b, game], licenses=lambda w, e: e) == ["tool_b", "game"]
    assert queued_refs == ["A", "B"] and asked_for == ["game"]          # the game's dialog opened now
    assert [(w.entry.id, w.prepared) for w in window.run_line] == [("game", chosen)]
    # owner 2026-12-18: a game queued after a run makes a line: one general report at its end
    assert window.line_sessions == []
    assert run_tests.line_marks(window) == {"game": "queued"}
    text = window.status_label.text()
    assert "Queued after the tests going on (same report): tool_b." in text
    assert "tool_a (already in this run)" in text and "In line, each on its own after the run going on: game." in text
    assert queue_tests(window, [game], licenses=lambda w, e: e) == []       # not twice
    assert "game (already in line)" in window.status_label.text()
    assert queue_tests(window, [typed], licenses=lambda w, e: e) == [] and asked_for == ["game"]
    assert "puget (you type its score: run it alone)" in window.status_label.text()
    assert not page.skip_btn.isHidden()                        # a test to skip to now


def test_the_tests_in_line_start_one_by_one_after_the_run_and_a_stop_ends_the_line(qapp, monkeypatch):
    """Owner, 2026-10-24: a game or a test that needs you waits in line and starts on its own once the run
    before it is over; what you stop, the tests after it do not start."""
    from types import SimpleNamespace
    from PySide6.QtWidgets import QLabel
    from app.ui import run_tests
    busy = {"now": False}
    page = SimpleNamespace(busy=False)
    window = SimpleNamespace(automation_panel=SimpleNamespace(is_running=lambda: busy["now"]),
                             frame_panel=SimpleNamespace(is_running=lambda: False), status_label=QLabel(),
                             tests_page=page)
    g1, g2 = entry("g1", source="steam"), entry("g2", source="steam")
    window.run_line = [run_tests.Waiting(g1, "p1"), run_tests.Waiting(g2, "p2")]
    begun = []

    def begin(w, prepared, opener, after=None):
        begun.append(prepared)
        page.busy = prepared != "p1"            # g1 does not start (not installed now): g2 starts instead
        return True
    monkeypatch.setattr(run_tests, "begin", begin)
    busy["now"] = True
    assert run_tests.start_waiting(window) is False and begun == []      # the run before is still going on
    busy["now"] = False
    assert run_tests.start_waiting(window) is True and begun == ["p1", "p2"] and window.run_line == []
    assert "g1 (in line) did not start." in window.status_label.text()
    window.run_line = [run_tests.Waiting(g1, "p1")]
    run_tests.line_next(window, stopped=True)
    assert window.run_line == [] and "the tests in line were not started (g1)" in window.status_label.text()


def test_a_test_that_needs_you_lets_the_line_go_on_once_its_scores_are_typed(qapp):
    page = TestsPage()
    ended = []
    page.offer_record("Run it, then enter the score.", lambda: None, ended.append)
    page._record()
    page.offer_record("Run it again.", lambda: None, ended.append)
    page._stop()
    assert ended == [False, True]


def test_a_test_with_its_own_settings_queued_while_a_game_runs_asks_them_at_once(qapp, monkeypatch):
    """Owner, 2026-10-24: the AI test's settings menu opens when Queue next is pressed, not when its turn comes."""
    from types import SimpleNamespace
    from app.ui import run_tests

    class AI:
        id, asks_settings = "llama", True

        def configure(self, settings):
            pass
    menus = []
    panel = SimpleNamespace(choose_settings=lambda wl: menus.append(wl.id) or {"model": "m"})
    window = SimpleNamespace(automation_panel=panel)
    ai = entry("llama", ref=AI())
    monkeypatch.setattr(run_tests, "choose_run",
                        lambda w, auto, others, lone, ask: run_tests.Prepared(auto, others, run_tests.RunChoice(3, 1, 0)))
    prepared = run_tests.prepare_one(window, ai)
    assert menus == ["llama"] and prepared.settings == {"llama": {"model": "m"}}
    panel.choose_settings = lambda wl: None                 # the menu closed with nothing chosen: not queued
    assert run_tests.prepare_one(window, ai) is None
    assert run_tests.prepare_one(window, entry("puget", source="library")) is None


def test_shut_down_after_the_run_waits_for_the_tests_in_line(qapp, monkeypatch):
    """Owner, 2026-10-24: a box on the Tests screen, next to Show tests this PC cannot run, ticked at any time."""
    from types import SimpleNamespace
    from PySide6.QtWidgets import QLabel
    from app.ui import run_tests, shutdown_after
    monkeypatch.setattr(shutdown_after, "why_not_offered", lambda *a, **k: None)
    calls = []
    monkeypatch.setattr(shutdown_after, "after_run", lambda w, sid, summary, report: calls.append(sid) or True)
    page = TestsPage()
    assert page.shutdown_box.text() == "Shut down the computer when the run ends" and not page.shutdown_box.isChecked()
    window = SimpleNamespace(status_label=QLabel("Session #1 done."), tests_page=page, run_line=[])
    assert not run_tests.wants_shutdown(window, run_tests.RunChoice(1, 0, 0, shutdown_after=True))  # box rules
    page.shutdown_box.setChecked(True)                                   # ticked in the middle of the run
    assert run_tests.wants_shutdown(window, run_tests.RunChoice(1, 0, 0))
    window.run_line = [run_tests.Waiting(entry("tool_a"), "p")]
    assert run_tests.shutdown_when_done(window, 1, None, None) is False and calls == []
    assert "shuts down after the tests in line" in window.status_label.text() and page.shutdown_box.isChecked()
    window.run_line = []                                                 # the last test in line is over
    assert run_tests.shutdown_when_done(window, 2, None, None) is True and calls == [2]
    assert page.shutdown_box.isChecked()             # the owner unticks it, never the app (2026-10-24)
    page.shutdown_box.setChecked(False)
    run_tests.tick_shutdown(window)                                      # the run dialog's box ticks it
    assert page.shutdown_box.isChecked()
    monkeypatch.setattr(shutdown_after, "why_not_offered", lambda *a, **k: "not offered in WSL")
    off = TestsPage()
    assert not off.shutdown_box.isEnabled() and off.shutdown_box.toolTip() == "Not offered in wsl."
    assert not run_tests.wants_shutdown(SimpleNamespace(tests_page=off))


def test_double_click_on_the_test_running_queues_nothing(qapp):
    from app.ui.tests_page import RunState
    page = TestsPage()
    page.set_entries([entry("tool_a"), entry("tool_b")])
    page.can_add = lambda: True
    page.watch(lambda: RunState(True, 0, 2, "x", marks={"tool_a": "running"}), lambda: None)
    asked = []
    page.queue_run_requested.connect(asked.append)
    page.request_run([page.entry("tool_a")])
    page.request_run([page.entry("tool_b")])
    assert [[e.id for e in x] for x in asked] == [["tool_b"]]


def test_skip_takes_a_test_out_of_the_line(qapp):
    from types import SimpleNamespace
    from PySide6.QtWidgets import QLabel
    from app.ui import run_tests
    dropped = []
    window = SimpleNamespace(status_label=QLabel(), tests_page=SimpleNamespace(refresh_progress=lambda: None),
                             automation_panel=SimpleNamespace(drop_queued=lambda wid: dropped.append(wid) or None))
    g = entry("g", source="steam")
    window.run_line = [run_tests.Waiting(g, "p")]
    assert run_tests.unqueue(window, g) is None and window.run_line == [] and dropped == []
    assert run_tests.unqueue(window, entry("tool_b")) is None and dropped == ["tool_b"]
    assert window.status_label.text() == "tool_b was taken out of the line."
    window.automation_panel.drop_queued = lambda wid: "it is running: use Skip this test"
    assert run_tests.unqueue(window, entry("tool_a")) == "it is running: use Skip this test"


def test_a_test_skipped_in_line_can_be_queued_again(qapp):
    """Owner, 2026-10-24: Skip on a test in line by mistake left a grey dot and it could not be run again."""
    from app.ui.tests_page import RunState
    page = TestsPage()
    page.set_entries([entry("tool_a"), entry("tool_b")])
    page.can_add = lambda: True
    page.watch(lambda: RunState(True, 0, 2, "x", marks={"tool_a": "running", "tool_b": "skipped"}), lambda: None)
    page.refresh_progress()
    assert page.queueable(page.entry("tool_b")) and not page.queueable(page.entry("tool_a"))


def test_a_line_of_games_asks_windows_once(monkeypatch):
    """Owner, 2026-11-04: one UAC prompt at the start of a games line, not one per game."""
    import app.ui.run_tests as rt
    from app import elevation
    from app.frames import admin_helper
    begun = []
    monkeypatch.setattr(admin_helper, "begin", lambda: begun.append(1))
    monkeypatch.setattr(elevation, "is_elevated", lambda platform=None: False)

    class Label:
        def setText(self, text):
            self.text = text
    w = type("W", (), {"status_label": Label()})()
    assert rt._one_prompt_for_games(w, "win32") == "" and begun == [1]
    assert rt._one_prompt_for_games(w, "win32") == "" and begun == [1]          # once per line
    w.helper_asked = False                                                       # a new line
    monkeypatch.setattr(admin_helper, "begin", lambda: "the administrator prompt was declined")
    assert "each game asks for itself" in rt._one_prompt_for_games(w, "win32")
    assert rt._one_prompt_for_games(w, "linux") == ""
    monkeypatch.setattr(elevation, "is_elevated", lambda platform=None: True)
    assert rt._one_prompt_for_games(w, "win32") == ""


def test_a_line_that_starts_with_a_plan_test_asks_windows_before_it(qapp, tmp_path, monkeypatch):
    """2026-11-11: Cyberpunk (a plan test) then RDR2: the one UAC prompt came only when RDR2 started and nobody
    was there to answer it. It is asked before the first test now."""
    import app.ui.run_tests as rt
    from app.database import Database
    from app.ui.main_window import MainWindow
    with patch.object(MainWindow, "start_scan"):
        w = MainWindow(Database(str(tmp_path / "w.db")), {"cpu_brand": "quick name"})
    try:
        w.frame_panel.data_dir = tmp_path / "data"
        order = []
        monkeypatch.setattr(rt, "_one_prompt_for_games", lambda window: order.append("prompt") or "")
        monkeypatch.setattr(rt, "launch", lambda window, automatic, *a, **k: order.append(
            ("launch", automatic[0].id)) or True)
        plan = entry("cp", group="game")
        game = entry("2", mode=ASSISTED, group="game", source="steam",
                     ref={"app_id": "2", "name": "Game 2", "store": "steam"})
        p = rt.Prepared([plan], [game], RunChoice(3, 1, 0), order=["cp", "2"])
        assert rt.begin(w, p)
        assert order == ["prompt", ("launch", "cp")]
        assert [x.entry.id for x in w.run_line] == ["2"]
    finally:
        w.close()


def test_skip_on_a_game_in_line_ends_only_that_game(qapp, tmp_path, monkeypatch):
    """Owner, 2026-11-04: Skip works on games as on apps (here or from the phone): only the game going on ends,
    the next one in line starts; Stop still ends the whole line."""
    import app.ui.run_tests as rt
    from app.games.presets import GamePreset
    with patch.object(MainWindow, "start_scan"):
        w = MainWindow(Database(str(tmp_path / "w.db")), {"cpu_brand": "quick name"})
    try:
        frame = w.frame_panel
        frame.data_dir = tmp_path / "data"
        monkeypatch.setattr(rt, "read_offered", lambda games, data_dir: dict(OFFERED))
        now, stops, nexts = {"running": False}, [], []
        monkeypatch.setattr(frame, "refresh_games", lambda: None)
        monkeypatch.setattr(frame, "select_game", lambda app_id: True)
        monkeypatch.setattr(frame, "benchmark_game", lambda **kw: now.update(running=True) or True)
        monkeypatch.setattr(frame, "is_running", lambda: now["running"])
        monkeypatch.setattr(frame, "emergency_stop", lambda: stops.append(1))
        monkeypatch.setattr(rt, "when_free", lambda window, start: nexts.append(start))
        games = [entry(i, mode=ASSISTED, group="game", source="steam",
                       ref={"app_id": i, "name": f"Game {i}", "store": "steam"}) for i in ("1", "2")]
        assert start_tests(w, games, ask=lambda *a: RunChoice(3, 1, 0, GamePreset()))
        w.tests_page.timer.stop()
        page = w.tests_page
        assert page.can_skip() and page.skip_btn.text() == "Skip this game"
        state = page.get_state()
        assert (state.done, state.total) == (0, 2)      # game 1 of 2, not a full bar with no count (2026-11-13)
        assert page.skip() and stops == [1]
        sent = []
        monkeypatch.setattr("app.library.sync.after_run", lambda window, sid: sent.append(sid))
        frame.on_game_finished(None, type("S", (), {"stopped": True})())     # the skipped game ends as stopped
        assert [x.entry.id for x in w.run_line] == ["2"] and len(nexts) == 1   # the line goes on
        assert sent == []                                                       # no session: nothing to send
        now["running"] = False
        nexts[0](w)                                                             # the next game starts
        assert (page.get_state().done, page.get_state().total) == (1, 2)        # game 2 of 2
        frame.on_game_finished(7, type("S", (), {"stopped": False})())          # and ends with session 7
        assert sent == [7]                                                      # which goes to the library
    finally:
        now["running"] = False
        w.close()


def test_a_line_whose_first_test_waits_for_the_sensors_keeps_its_games(qapp, tmp_path, monkeypatch):
    """Owner, 2026-12-22: LibreHardwareMonitor was not running yet, so Cyberpunk (first of 4 games) started a moment
    later; that was taken for "not started" and the 3 games after it were dropped."""
    from types import SimpleNamespace
    import app.ui.run_tests as rt
    from app.ui import reports_folder
    monkeypatch.setattr(reports_folder, "folder", lambda window: tmp_path)
    monkeypatch.setattr(rt, "_one_prompt_for_games", lambda window: "")
    workload = SimpleNamespace(id="cp", display_name="cp", availability=lambda: (True, ""))
    game = entry("2", mode=ASSISTED, group="game", source="steam",
                 ref={"app_id": "2", "name": "Game 2", "store": "steam"})
    for starts in (True, False):               # it starts after the wait; or it is cancelled then
        with patch.object(MainWindow, "start_scan"):
            w = MainWindow(Database(str(tmp_path / f"{starts}.db")), {"cpu_brand": "quick name"})
        try:
            w.frame_panel.data_dir = tmp_path / "data"
            panel, answers = w.automation_panel, []
            panel.telemetry_box.setChecked(True)
            panel.output_root = tmp_path
            lhm = panel.lhm
            lhm.platform_name, lhm.declined = "win32", False
            lhm.running, lhm.finder, lhm.confirm = (lambda: False), (lambda: "lhm.exe"), (lambda *a: True)
            lhm.configurer = lhm.launcher = lambda exe: None
            lhm._run = lambda fn, on_done: answers.append(on_done)
            real = panel.start_plan
            monkeypatch.setattr(panel, "start_plan", lambda tools_ready=False, *a, **k:
                                starts if tools_ready else real(tools_ready, *a, **k))
            p = rt.Prepared([entry("cp", group="game", ref=workload)], [game], RunChoice(3, 1, 0), order=["cp", "2"])
            assert rt.begin(w, p) and lhm.active()
            assert [x.entry.id for x in w.run_line] == ["2"] and w.line_sessions == []
            answers[0](None)                    # LibreHardwareMonitor answers
            assert [x.entry.id for x in w.run_line] == (["2"] if starts else [])
            assert panel.on_not_started is None and (panel.on_plan_finished is not None) == starts
        finally:
            w.close()


def test_a_games_card_gives_its_lists_the_whole_width(qapp):
    """Owner, 2026-12-22: "DLSS (recommende", "On + frame genera": the lists took half of the card."""
    from app.ui.run_tests import PresetBox
    from app.games import presets
    box = PresetBox([("1091500", "Cyberpunk 2077")], {"1091500": (None, None)}, presets.GamePreset(), page=True)
    box.resize(440, 400)
    box.show()
    qapp.processEvents()
    names = [r for r in box.rows.values() if r.isVisible()]
    # measured against this PC's own font: GitHub's Windows has none and draws every letter 12 px wide
    assert names and all(120 <= r.width() and r.sizeHint().width() <= r.width() for r in names)      # none is cut
    assert box.combos["quality"].width() > box.width() - max(r.width() for r in names) - 50          # all the rest
    box.close()


def test_a_plan_with_steam_games_runs_the_plan_then_each_game_and_a_general_report(qapp, tmp_path, monkeypatch):
    """Owner, 2026-11-04: Cyberpunk (a plan test) with four Steam games ran Cyberpunk only; now the games follow it
    in line, one dialog for all, and the line ends with one general report of every session."""
    import app.ui.run_tests as rt
    from app.games.presets import GamePreset
    with patch.object(MainWindow, "start_scan"):
        w = MainWindow(Database(str(tmp_path / "w.db")), {"cpu_brand": "quick name"})
    try:
        w.frame_panel.data_dir = tmp_path / "data"
        monkeypatch.setattr(rt, "read_offered", lambda games, data_dir: dict(OFFERED))
        launched, shown, benched = [], [], []
        monkeypatch.setattr(rt, "launch", lambda window, automatic, choice, opener, after=None, settings=None, shown="",
                            confirm=None, tools_ready=False: launched.append(([e.id for e in automatic], confirm and confirm("x"))) or True)
        monkeypatch.setattr(rt, "start_other", lambda window, e, choice, after=None, confirmed=False, shown="":
                            benched.append((e.id, confirmed)) or True)

        def ask(window, entries, profile, others, games, offered, initial):
            shown.append(([e.id for e in entries], others))
            return RunChoice(3, 1, 0, GamePreset())
        cp = entry("cp", group="game")
        games = [entry(i, mode=ASSISTED, group="game", source="steam",
                       ref={"app_id": i, "name": f"Game {i}", "store": "steam"}) for i in ("1", "2")]
        assert start_tests(w, [games[0], cp, games[1]], ask=ask)              # the order of the list
        assert shown == [(["cp", "1", "2"], [])]                               # one dialog, nothing left out
        assert benched == [("1", False)] and launched == []                    # the first in the list first
        assert [(x.entry.id, [e.id for e in x.prepared.automatic], x.prepared.confirmed) for x in w.run_line] == [
            ("cp", ["cp"], True), ("2", [], True)]
        assert rt.begin(w, w.run_line[0].prepared) and launched == [(["cp"], True)]   # no second question
        written = []
        monkeypatch.setattr("app.report_set.write_line_summary", lambda exports, root, failed:
                            written.append((len(exports), [f["title"] for f in failed])) or tmp_path / "Summary.html")
        monkeypatch.setattr("app.export.build_session_export", lambda db, sid: {"sid": sid})
        opened = []
        for sid in (84, 85, 86, {"title": "Far Cry 6"}):
            rt._line_session(w, sid)
        w.run_line.clear()
        rt.line_next(w)                                        # the last game is over
        assert written == [(3, ["Far Cry 6"])]
        assert rt.line_summary(w, opener=opened.append) is None   # once only
    finally:
        w.close()


def test_a_game_shows_its_upscalers_and_ray_tracing():
    """Owner, 2026-11-04: next to each game, what upscaler it has and whether it runs with ray tracing."""
    from app.ui.tests_page import name_text
    rdr2 = entry("r", mode=ASSISTED, group="game", source="steam", ref={"app_id": "1174180", "name": "RDR2"})
    sottr = entry("s", mode=ASSISTED, group="game", source="steam", ref={"app_id": 750920, "name": "SOTTR"})
    bl3 = entry("b", mode=ASSISTED, group="game", source="steam", ref={"app_id": "397540", "name": "BL3"})
    other = entry("o", mode=ASSISTED, group="game", source="steam", ref={"app_id": "1", "name": "Other"})
    assert name_text(rdr2) == "r   (DLSS / FSR · No RT)" and name_text(sottr) == "s   (DLSS · RT ✓)"
    assert name_text(bl3) == "b   (No upscaler · No RT)" and name_text(other) == "o"
    assert name_text(entry("c")) == "c"


def test_a_line_of_games_counts_the_game_that_runs_only_while_it_runs():
    """Owner's laptop 2026-11-16: after a line of 2 games had ended the bar kept 50%."""
    from types import SimpleNamespace
    from app.ui.run_tests import line_count
    window = SimpleNamespace(line_sessions=[157], run_line=[])
    assert line_count(window, True) == (1, 2)              # SOTTR runs: half the line
    window.line_sessions.append(158)
    assert line_count(window, False) == (2, 2)             # it ended: the whole line, so the bar shows 100%
    assert line_count(SimpleNamespace(line_sessions=[157], run_line=["next"]), False) == (1, 2)


def test_a_run_with_a_model_that_most_likely_does_not_fit_asks_first(qapp):
    # owner, 2026-11-19 (Fedora): the 27B was run with no warning; it should warn before the run, not only the download
    from types import SimpleNamespace
    from app.ui import run_tests
    big = SimpleNamespace(id="llama_benchy_qwen38_27b", name="Qwen3.8 27B", group="ai", waits_for_typed_score=lambda: False)
    small = SimpleNamespace(id="sevenzip_benchmark", name="7-Zip", group="cpu", waits_for_typed_score=lambda: False)
    assert run_tests.unfit_models([big, small], fit=lambda size: "Warning" if "17" in size else "") == \
        {"llama_benchy_qwen38_27b": "Warning"}
    assert run_tests.unfit_models([SimpleNamespace(id="llama_benchy")], fit=lambda size: "Warning") == {}  # free test
    window = SimpleNamespace(status_label=SimpleNamespace(setText=lambda t: said.append(t)))
    said, asked = [], []
    got = run_tests.start_tests(window, [big, small], licenses=lambda w, e: e, unfit=lambda e: {big.id: "W"},
                                ask_fit=lambda w, names, *_: asked.append(names))
    assert got is False and asked == [["Qwen3.8 27B"]] and said == ["Nothing was run."]
    said.clear()
    got = run_tests.start_tests(window, [big], licenses=lambda w, e: e, unfit=lambda e: {big.id: "W"},
                                ask_fit=lambda w, names, *_: "without")
    assert got is False and "only AI models with a warning" in said[0]


def test_every_game_left_out_says_so_on_the_pc_and_the_phone(qapp, tmp_path, monkeypatch):
    """2026-12-03: every chosen game lacked what was asked; only the status line said it. Now a box on the PC
    (not waiting for anyone) and the phone page's Now text, until the next run starts."""
    import app.ui.run_tests as rt
    from app.games.presets import GamePreset
    from app.ui.remote_control import RemoteApi
    with patch.object(MainWindow, "start_scan"):
        w = MainWindow(Database(str(tmp_path / "w.db")), {"cpu_brand": "quick name"})
    try:
        monkeypatch.setattr(rt, "lacking_asked", lambda p: {"2": "Game 2: no DLSS (not offered)"})
        game = entry("2", mode=ASSISTED, group="game", source="steam",
                     ref={"app_id": "2", "name": "Game 2", "store": "steam"})
        p = rt.Prepared([], [game], RunChoice(3, 1, 0, GamePreset(upscaler="dlss")), [("2", "Game 2")], {})
        assert rt.begin(w, p) is False
        box = w.start_problem_box
        assert box.isVisible() and not box.isModal() and "Game 2: no DLSS" in box.text()
        assert "every chosen game was left out" in w.start_problem
        bridge = RemoteApi.__new__(RemoteApi)
        bridge.window = w
        bridge.reports = lambda: []
        assert "every chosen game was left out" in bridge._state()["text"]
        box.close()
    finally:
        w.close()


def test_one_run_button_runs_the_ticked_tests_or_all_of_them(qapp):
    """Owner 2026-12-08: the yellow button is Run selected (n) with tests ticked, Run all tests with none."""
    page = TestsPage()
    page.set_entries([entry("a"), entry("b")])
    ran, all_ = [], []
    page.run_requested.connect(ran.append)
    page.run_all_requested.connect(all_.append)
    assert page.run_btn.text() == "Run all 2 tests..." and page.run_btn.isEnabled() and not page.hint.isHidden()
    page.run_btn.click()
    assert [e.id for e in all_[0]] == ["a", "b"] and ran == []
    page.set_checked("a")
    assert page.run_btn.text() == "Run selected (1)..." and page.hint.isHidden()    # "Nothing ticked" only then
    page.run_btn.click()
    assert [e.id for e in ran[0]] == ["a"] and len(all_) == 1


def test_the_run_place_is_a_number_beside_the_dot(qapp):
    """Owner 2026-12-08: the number inside the dot was too small to read."""
    from app.ui import tests_page as tp
    pix = tp._dot("#2e7d32", 3).pixmap(38, 16)
    assert pix.width() == 38
    image = pix.toImage()
    assert image.pixelColor(pix.width() - 6, 8).green() > 100       # the dot at the right
    assert any(image.pixelColor(x, y).alpha() > 0 for x in range(0, 22) for y in range(16))    # the number left


HW = {"device": {"maker": "CWL", "model": "CWL", "kind": "laptop", "bios": "1.05", "placeholder": True,
                 "board_maker": "CWL", "board": "CWL"},
      "cpu": {"cores": 24, "threads": 24},
      "gpus": [{"name": "Intel(R) Graphics", "driver": "32.0", "vendor_id": "8086"},
               {"name": "Microsoft Remote Display Adapter", "driver": "10.0", "vendor_id": None},
               {"name": "NVIDIA GeForce RTX 5090 Laptop GPU", "driver": "621.47", "vendor_id": "10de",
                "vram_mb": 24463, "power_limit_w": 175.0, "power_default_w": 95.0}],
      "ram": {"modules": [{"size_gb": 48.0, "configured_mts": 5600, "part": "TDS5"},
                          {"size_gb": 48.0, "configured_mts": 5600, "part": "TDS5"}]},
      "drives": [{"model": "FORESEE XP2300F002T", "bus": "NVMe", "size_gb": 2048, "holds_app_data": True},
                 {"model": "KINGSTON SNV3S1000G", "bus": "NVMe", "size_gb": 1000, "holds_app_data": False}]}


def test_this_pc_gives_the_parts_in_full():
    """Owner 2026-12-08: This PC gives full, useful facts; a remote-display adapter is not a card."""
    from app.ui.this_pc_page import hardware_rows
    r = hardware_rows(HW)
    assert r["Device"][0] == ("Maker and model", 'read as "CWL CWL" (no real name from the maker)', "detected")
    assert ("BIOS", "1.05", "detected") in r["Device"]
    assert [t for _, t, _ in r["Graphics"]] == [
        "NVIDIA GeForce RTX 5090 Laptop GPU · 24 GB · driver 621.47 · power limit 175 W (default 95 W)",
        "Intel(R) Graphics · driver 32.0"]
    assert r["Memory"] == [("Modules", "2 × 48 GB · 5600 MT/s · TDS5", "detected")]
    assert r["Drives"][0][1] == "FORESEE XP2300F002T · NVMe · 2 TB · holds the app's data (drive tests run here)"
    cards = dict(spec_cards({}, {**PROFILE, "hardware": HW}))
    assert ("Cores / threads", "24 / 24", "detected") in cards["Processor"] and "Drives" in cards
    assert "GPU" not in [name for name, _, _ in cards["Graphics"]]       # the cards name themselves
    assert hardware_rows(None) == {} and "Drives" not in dict(spec_cards({}, PROFILE))
    assert hardware_rows(HW, "Mesa Rusticl (gfx1013 is not on AMD's ROCm supported list)")["Graphics"][-1] == \
        ("OpenCL", "Mesa Rusticl (gfx1013 is not on AMD's ROCm supported list)", "detected")


def test_this_pc_reads_live_every_second_but_never_while_tests_run(qapp):
    from app.ui.this_pc_page import live_texts
    reading = {"cpu_load": (2.0, "%"), "cpu_core_clock_avg": (1420.0, "MHz"), "ram_used_gib": (15.11, "GiB"),
               "ram_total_gib": (95.38, "GiB"), "plug_power": (61.2, "W")}
    texts = {label: (value, note) for label, value, note in live_texts(reading)}
    assert texts["CPU load"] == ("2 %", "") and texts["CPU clock"] == ("1.42 GHz", "")
    assert texts["RAM in use"] == ("15.1 GB", "of 95.4 GB") and texts["Whole PC"] == ("61 W", "smart plug")
    assert texts["GPU power"] == ("—", "not read on this PC")
    from types import SimpleNamespace
    from app.ui.this_pc_page import missing_notes
    notes = missing_notes(SimpleNamespace(available={"psutil": ""}, unavailable={"LibreHardwareMonitor": "off"}))
    assert notes["CPU temperature"] == "sensors off"
    assert notes["Whole PC"] == "no smart plug set up"
    assert dict((l, n) for l, _, n in live_texts({}, notes))["CPU power"] == "sensors off"

    class Fake:
        def __init__(self):
            self.result = type("R", (), {"samples": [(0.0, {"cpu_load": (1.0, "%")}),
                                                     (1.0, {"cpu_load": (5.0, "%")})]})()
            self.stopped = False

        def start(self):
            return self

        def stop(self, timeout=None):
            self.stopped = True

    made, busy = [], [False]
    page = ThisPcPage({}, sampler_factory=lambda interval: made.append(Fake()) or made[-1],
                      busy=lambda: busy[0], in_background=lambda work: work())
    page.tick()
    assert page.live_labels["CPU load"].text() == "5 %" and len(made[0].result.samples) == 1
    busy[0] = True
    page.tick()
    assert made[0].stopped and page.sampler is None and "Paused" in page.live_note.text()
    page.set_last_run(("2026-12-03T13:23", 6))
    assert page.last_label.text() == "6 tests · 2026-12-03 13:23"


def test_the_rest_check_stops_this_pcs_live_readings(qapp):
    """Owner 2026-12-08: live readings must not load the PC while it is measured at rest before a run."""
    from types import SimpleNamespace
    from app.ui.tests_page import resting
    stopped = []
    window = SimpleNamespace(this_pc_page=SimpleNamespace(stop_live=lambda: stopped.append(1)),
                             status_label=None, tests_page=None)
    resting(window, ["a"])(30)
    assert stopped == [1]


def test_games_are_cards_and_the_run_takes_the_screens_game_settings(qapp):
    """Owner, plan 4.3: a card per game with its place and dot; the game settings on the Games screen; the run dialog
    does not ask them again."""
    from types import SimpleNamespace
    from app.games import presets
    from app.ui.run_tests import GameSettings, RunTestsDialog
    from app.ui.tests_page import GameCard
    page = TestsPage()
    game = entry("steam_750920", group="game", source="steam", ref={"app_id": "750920", "name": "Game One"})
    page.set_entries([entry("a"), game])
    page.set_section("games")
    card = page.items["steam_750920"]
    assert isinstance(card, GameCard) and page.tree.isHidden() and not page.games_area.isHidden()
    page.set_checked("steam_750920")
    assert page.selected_ids() == ["steam_750920"] and page.run_btn.text() == "Run selected (1)..."
    page.show_marks({"steam_750920": "queued"}, ["steam_750920"])
    assert not card.dot.pixmap().isNull() and "1 in the run" in card.dot.toolTip()
    box = GameSettings([("750920", "Game One")], {"750920": (None, None)},
                       {"750920": presets.GamePreset(quality="high")})
    page.set_game_box(box)
    assert card.settings is box.box("750920") and card.box.isChecked()      # its settings inside its own card
    profile = SimpleNamespace(repetitions=3, warmup_runs=1, cooldown_seconds=0)
    window = QWidget()
    window.tests_page = page
    dialog = RunTestsDialog([game], profile, [], window, [("750920", "Game One")], {"750920": (None, None)})
    assert dialog.preset_box is None and dialog.choice().game_presets == {"750920": box.presets()["750920"]}
    page.set_section("tests")
    assert list(page.items) == ["a"] and not page.tree.isHidden()
    for w in (dialog, window, page):          # freed now, not at Python's exit (a crash there otherwise)
        w.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def test_results_lists_this_pcs_runs_with_their_trust_words(qapp, monkeypatch):
    """Owner, plan 4.3 (the approved mock-up): Results > My runs: a card per run, newest first, its kinds, its trust
    counts and Open report; the first run open to its tests and their trust words."""
    from app.ui import results_page
    real = results_page.my_runs
    monkeypatch.setattr(results_page, "my_runs", lambda db: [
        {"id": 7, "when": "3 Dec 2026 · 20:01", "kinds": ["CPU"], "tests": [
            {"name": "7-Zip", "detail": "", "value": "120,000", "unit": "MIPS", "level": "trusted"},
            {"name": "Cinebench", "detail": "", "value": "2,100", "unit": "pts", "level": "care"}]},
        {"id": 6, "when": "2 Dec 2026 · 10:00", "kinds": ["Games"], "tests": [
            {"name": "Far Cry 6", "detail": "", "value": "-", "unit": "", "level": "again"}]}])
    page = results_page.ResultsPage(QWidget(), lambda: object())
    asked = []
    page.report_requested.connect(asked.append)
    page.refresh()
    first, second = page.run_cards
    assert results_page.run_title(first.run) == "2 tests" and results_page.run_title(second.run) == "Far Cry 6"
    assert first.counts == ["1 Trusted", "1 Use with care"] and first.words[1] == "Use with care"
    assert "#7 · 3 Dec 2026 · 20:01" in [w.text() for w in first.findChildren(QLabel)]      # which session it is
    assert not first.body.isHidden() and second.body.isHidden()     # the newest run opens to its tests
    second.open_btn.click()
    assert asked == [6]
    assert results_page.shares([200, 100, None], lower=False) == [1.0, 0.5, 0.0]
    assert results_page.shares([10, 20], lower=True) == [1.0, 0.5]
    row = {"cells": [{"mean": 102.0}, {"mean": 100.0}], "lower_is_better": False}
    assert results_page.faster_text(row, ["A", "B"]) == "A <b>2% faster</b>"
    assert real(None) == []                                # no database: no runs, no error


def test_the_run_line_and_a_games_last_result_read_as_in_the_mock_up():
    """Owner, plan 4.3: "Running Blender... · run 2 of 3 · test 3 of 8"; a game card's last result, or none."""
    from app.ui.tests_page import RunState, last_result, progress_line, progress_percent
    state = RunState(True, 1, 3, "Running Blender...", marks={"a": "ok", "b": "ok", "c": "running"},
                     order=["a", "b", "c", "d", "e", "f", "g", "h"])
    assert progress_line(state) == "Running Blender... · run 2 of 3 · test 3 of 8"
    assert progress_line(RunState(True, 0, None, "Downloading")) == "Downloading"
    # owner 2026-12-23: "7-Zip: run 1 · run 2 of 8 (2 of them warmups, not counted) · test 1 of 2": one run count only
    state = RunState(True, 1, 8, "7-Zip: run 1 of 3", counts="", marks={"a": "running"}, order=["a", "b"])
    assert progress_line(state) == "7-Zip: run 1 of 3 · test 1 of 2" and progress_percent(state) == 12
    assert last_result(None, "rdr2") is None                    # no database: no result shown, no error


def test_a_clicked_result_opens_simple_cards_in_plain_words(qapp):
    """Owner 2026-12-08: a click on a result opens a window: its value, how often it ran, each run, plain words."""
    from app.ui.results_page import ResultDialog, plain_words
    assert plain_words([166, 165, 161], 1.7) == "It ran 3 times and the runs agree: they differ by 1.7%."
    assert plain_words([1, 2], 9.5).endswith("use the number with care.")
    assert plain_words([5], None).startswith("It ran once")
    d = ResultDialog("7-Zip", [{"when": "3 Dec", "value": "164", "unit": "GIPS", "scores": [166, 165, 161],
                                "cv": 1.7, "warmups": 1}])
    assert d.cards[0].endswith("1 warm-up run came first and is not counted.")
    d.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def test_linux_power_mode_click_picks_a_profile_and_other_parts_open_their_place():
    """Owner 2026-12-14 (BC-250, KDE, no battery): Balanced opened a settings page with no profile switch."""
    from app.ui.tests_page import power_link
    calls = []
    power_link(None, "power:mode", platform="linux", choose=lambda: "performance", set_profile=calls.append,
               fallback=lambda kind: calls.append(("open", kind)))
    power_link(None, "power:mode", platform="linux", choose=lambda: None, set_profile=calls.append)   # menu closed
    power_link(None, "power:mode", platform="win32", fallback=lambda kind: calls.append(("open", kind)))
    power_link(None, "power:source", platform="linux", fallback=lambda kind: calls.append(("open", kind)))
    assert calls == ["performance", ("open", "mode"), ("open", "source")]


def test_linux_install_with_no_password_can_wait_in_line(monkeypatch):
    """Owner 2026-12-14 (BC-250): on Bazzite the phone would not put installs in line (Linux packages never could)."""
    from app.ui.install_flow import linux_needs_no_prompt
    from app.telemetry import rapl_helper
    plan = {"family": "fedora", "package": "vkmark"}
    box = lambda f, p: ([["/usr/bin/distrobox", "enter", "detailsbench", "--", "sudo", "dnf", "install", "-y", p]], None)
    prompt = lambda f, p: ([["/usr/bin/pkexec", "dnf", "install", "-y", p]], None)
    monkeypatch.setattr(rapl_helper, "no_password", lambda commands: False)
    assert linux_needs_no_prompt(plan, box) and not linux_needs_no_prompt(plan, prompt)
    assert not linux_needs_no_prompt(plan, lambda f, p: ([], "no package"))
    assert linux_needs_no_prompt(plan, lambda f, p: ([["/usr/bin/flatpak", "install", "--user", "-y", "x.flatpak"]], None))
    monkeypatch.setattr(rapl_helper, "no_password", lambda commands: True)      # Remote mode's helper installs it
    assert linux_needs_no_prompt(plan, prompt)


def test_installs_in_line_get_an_amber_dot_with_their_place():
    """Owner 2026-12-14: the next installs in line had no dot or number, only the button text."""
    from app.ui.tests_page import RunState, with_install_dot
    state = with_install_dot(RunState(True, 0, None, "Downloading V-Ray"), "vray", ["ycruncher", "passmark"])
    assert state.marks == {"vray": "installing", "ycruncher": "queued", "passmark": "queued"}
    assert state.order == ["ycruncher", "passmark"]       # numbered as the button: in line 1, 2
    assert with_install_dot(RunState(False, 0, None, ""), "vray", ["x"]).marks == {}


def test_stop_works_during_the_rest_check():
    """Owner 2026-12-15: Stop did nothing during the 30 s rest check before a run."""
    import pytest
    from types import SimpleNamespace
    from PySide6.QtWidgets import QApplication, QLabel
    from app.ui.tests_page import RestStopped, TestsPage, rest_done, resting
    QApplication.instance() or QApplication([])
    page = TestsPage()
    window = SimpleNamespace(tests_page=page, status_label=QLabel())
    tick = resting(window, [])
    tick(30)
    assert page.stop_btn.isEnabled() and page.rest_locked
    page.stop_btn.click()
    assert page.stop_btn.text() == "Stopping..."
    with pytest.raises(RestStopped):
        tick(29)
    assert rest_done(window) is True and page.stop_btn.text() == "Stop" and not page.busy
    tick(30)
    assert rest_done(window) is False          # a later check starts clean


def test_stop_works_during_the_rest_check_after_the_sensors_started():
    """Owner 2026-12-22: LibreHardwareMonitor started first, so the screen already followed the run; Stop read
    "Stopping..." and the check went on. The emergency stop (Ctrl+Shift+X) ends the check too."""
    import pytest
    from types import SimpleNamespace
    from PySide6.QtWidgets import QApplication, QLabel
    from app.ui.main_window import MainWindow
    from app.ui.tests_page import RestStopped, RunState, TestsPage, rest_done, resting
    QApplication.instance() or QApplication([])
    page = TestsPage()
    window = SimpleNamespace(tests_page=page, status_label=QLabel())
    idle = SimpleNamespace(is_running=lambda: False, emergency_stop=lambda: None)
    window.automation_panel = window.frame_panel = idle
    for stop in (page.stop_btn.click, lambda: MainWindow.emergency_stop_all(window)):
        page.watch(lambda: RunState(True, 0, None, "Preparing the temperature sensors"), lambda: None)
        tick = resting(window, [])
        tick(30)
        stop()
        with pytest.raises(RestStopped):
            tick(29)
        assert rest_done(window) is True
        page.get_state = RunState
        page.refresh_progress()                 # not started: the screen is free again
        assert not page.busy and page.stop_btn.text() == "Stop"
    page.watch(lambda: RunState(True, 0, 3, "run 1"), lambda: None)
    page.stop_btn.click()                       # Stop in a run itself
    page.get_state = RunState
    page.refresh_progress()
    resting(window, [])(30)                     # the next run's check starts clean
    assert rest_done(window) is False


def test_the_bar_counts_the_rest_check_not_the_last_runs_end():
    """Owner 2026-12-15 (BC-250): a new run's rest check showed the last run's full bar."""
    from types import SimpleNamespace
    from PySide6.QtWidgets import QApplication, QLabel
    from app.ui.tests_page import TestsPage, rest_done, resting
    QApplication.instance() or QApplication([])
    page = TestsPage()
    page.progress_bar.setValue(100)                 # the last run ended
    page.percent_label.setText("100 %")             # owner 2026-12-29 (TUF A15): this number stayed all the check
    page.elapsed_label.setText("1:33")
    window = SimpleNamespace(tests_page=page, status_label=QLabel())
    tick = resting(window, [])
    tick(30)
    assert page.progress_bar.value() == 0
    tick(15)
    assert page.progress_bar.value() == 50 and page.percent_label.text() == "50 %" and not page.elapsed_label.text()
    rest_done(window)


def test_each_game_card_holds_its_own_settings(qapp):
    """Owner 2026-12-15: each game's settings inside its own card, in its own names (SOTTR's Highest, Cyberpunk's
    Ultra); a list changes the settings only, the tick box alone picks the game."""
    from app.games import shadow_tomb_raider as sotr
    from app.games.presets import GamePreset
    from app.ui.run_tests import GameSettings
    page = TestsPage()
    games = [entry("steam_750920", group="game", source="steam", ref={"app_id": "750920", "name": "SOTTR"}),
             entry("steam_1091500", group="game", source="steam", ref={"app_id": "1091500", "name": "Cyberpunk"})]
    page.set_entries(games)
    page.set_section("games")
    reg = {"FullscreenWidth": 1920, "FullscreenHeight": 1080, "Fullscreen": 1, "EnableDX12": 1, "RayTracing": 0}
    box = GameSettings([("750920", "SOTTR"), ("1091500", "Cyberpunk")],
                       {"750920": (sotr.choices(reg, {}), None), "1091500": OFFERED["1091500"]},
                       {"750920": GamePreset(quality="highest"), "1091500": GamePreset(quality="ultra")})
    page.set_game_box(box)
    s_card, c_card = page.items["steam_750920"], page.items["steam_1091500"]
    assert s_card.settings is box.box("750920") and c_card.settings is box.box("1091500")
    q = lambda a: [box.box(a).combos["quality"].itemData(i) for i in range(box.box(a).combos["quality"].count())]
    assert "highest" in q("750920") and "ultra" not in q("750920") and "ultra" in q("1091500")
    assert box.presets()["750920"].quality == "highest" and box.presets()["1091500"].quality == "ultra"
    ticked = page.selected_ids()
    sq = box.box("750920").combos["quality"]
    sq.setCurrentIndex(sq.findData("low"))
    assert box.presets()["750920"].quality == "low" and box.presets()["1091500"].quality == "ultra"
    assert page.selected_ids() == ticked and not s_card.box.isHidden()        # the tick box is back
    page.set_entries(games)                   # cards made again: the settings move to the new ones
    assert page.items["steam_750920"].settings is box.box("750920")
    page.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def test_the_card_lists_use_short_words_and_well_known_sizes(qapp):
    """Owner 2026-12-15: short words (Off / On, 720p), never "Game's own"; only the well-known sizes; what the game
    lacks is said once in grey."""
    from app.games.presets import GamePreset
    from app.ui.run_tests import PresetBox
    box = PresetBox([("1091500", "Cyberpunk 2077")], OFFERED, GamePreset(), "AMD Radeon RX 7900 XTX", page=True)
    texts = lambda key: [box.combos[key].itemText(i) for i in range(box.combos[key].count())]
    assert texts("mode") == ["Off", "On", "On + frame generation"] and box.combos["mode"].isVisibleTo(box)
    box.combos["mode"].setCurrentIndex(1)
    assert box.preset().upscaler == "fsr" and "FSR (recommended)" in texts("upscaler")
    assert box.missing_note.isHidden()
    many = {"1091500": ({"resolution": ["640x480", "1280x720", "1600x900", "1920x1080", "1920x1200", "2560x1440"],
                         "preset": ["Ultra"]}, None)}
    box = PresetBox([("1091500", "Cyberpunk 2077")], many, GamePreset(resolution="1920x1080"), page=True)
    assert "640x480" not in texts("resolution") and {"720p", "900p", "1080p", "1920x1200 (16:10)"} <= set(
        texts("resolution")) and box.preset().resolution == "1920x1080"
    assert box.missing_note.isHidden()
    bl3 = PresetBox([("397540", "Borderlands 3")], {"397540": ({"preset": ["Badass"]}, None)}, GamePreset(), page=True)
    assert bl3.missing_note.text() == "No upscaling or ray tracing in this game" and not bl3.missing_note.isHidden()
    assert not bl3.combos["mode"].isVisibleTo(bl3) and not bl3.combos["ray_tracing"].isVisibleTo(bl3)
    bl3 = PresetBox([("397540", "Borderlands 3")], {"397540": ({"preset": ["Low", "Ultra", "Badass"]}, None)},
                    GamePreset(quality="highest"), page=True)
    assert bl3.combos["quality"].currentText() == "Badass"           # the game's own word for its top


def test_each_game_remembers_its_own_settings(tmp_path):
    """Owner 2026-12-15: a run keeps each game's own choice for the next time."""
    from app.games.presets import GamePreset
    from app.ui.run_tests import game_presets, save_preset
    games = [("750920", "SOTTR"), ("1091500", "Cyberpunk")]
    save_preset(tmp_path, games, GamePreset(quality="high"), {}, {"750920": GamePreset(quality="highest"),
                                                                   "1091500": GamePreset(quality="ultra")})
    got = game_presets(tmp_path, games + [("397540", "BL3")])
    assert (got["750920"].quality, got["1091500"].quality, got["397540"].quality) == ("highest", "ultra", "high")


def test_stop_in_a_games_rest_check_ends_the_whole_line(qapp, monkeypatch):
    """Owner 2026-12-15 (BC-250): Stop in a line of three games stopped only one; the next game started."""
    from types import SimpleNamespace
    from PySide6.QtWidgets import QLabel
    from app.ui import run_tests
    page = SimpleNamespace(busy=False)
    frame = SimpleNamespace(is_running=lambda: False, user_stopped=False)
    window = SimpleNamespace(automation_panel=SimpleNamespace(is_running=lambda: False), frame_panel=frame,
                             status_label=QLabel(), tests_page=page)
    g1, g2, g3 = entry("g1", source="steam"), entry("g2", source="steam"), entry("g3", source="steam")
    window.run_line = [run_tests.Waiting(g1, "p1"), run_tests.Waiting(g2, "p2"), run_tests.Waiting(g3, "p3")]
    begun = []

    def begin(w, prepared, opener, after=None):
        begun.append(prepared)
        frame.user_stopped = True               # Stop pressed in g1's rest check: it did not start
        return True
    monkeypatch.setattr(run_tests, "begin", begin)
    monkeypatch.setattr(run_tests, "line_summary", lambda w: None)
    assert run_tests.start_waiting(window) is False
    assert begun == ["p1"] and window.run_line == []
    assert "Stopped" in window.status_label.text()


def test_a_game_card_shows_its_last_run_with_the_settings_shown():
    """Owner 2026-12-15 (BC-250): only Cyberpunk showed a result (the others are stored by their program's name),
    and the result shown must be a run with the settings on the card."""
    import sqlite3
    from types import SimpleNamespace
    from app.ui.tests_page import forced_matches, last_result
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE results (id INTEGER PRIMARY KEY, session_id, benchmark_name, score, unit, passed, "
                "is_warmup, is_test, timestamp, note, is_manual)")
    note = "Proof screenshot: /x/automation_runs/game_2369390_20261215_210538/run_1/a.png; Forced: resolution {r}, preset Ultra"
    rows = [(1, "frames_farcry6", 58.0, note.format(r="2560x1440"), "2026-12-15 19:27:04"),
            (2, "frames_farcry6", 90.0, note.format(r="1920x1080"), "2026-12-16 10:00:00")]
    for sid, name, score, n, ts in rows:
        con.execute("INSERT INTO results (session_id, benchmark_name, score, unit, passed, is_warmup, is_test, "
                    "timestamp, note) VALUES (?, ?, ?, 'FPS', 1, 0, 0, ?, ?)", (sid, name, score, ts, n))
    db = SimpleNamespace(_get_connection=lambda: con)
    assert last_result(db, "steam_2369390") is None                          # not by the card's own id alone
    assert last_result(db, "steam_2369390", "2369390")[0] == "90.0"          # the newest of its game
    wanted = {"resolution": "2560x1440", "preset": "Ultra"}
    assert last_result(db, "steam_2369390", "2369390", wanted) == ("58.0", "FPS", "15 Dec")
    assert last_result(db, "steam_2369390", "2369390", {"resolution": "3840x2160"}) is None
    assert not forced_matches("Settings used: a", wanted)                     # no Forced part: not this setting


def test_a_game_card_never_asks_what_its_game_lacks(qapp):
    """Owner 2026-12-17: Borderlands 3 could not be ticked; its card kept FSR and ray tracing from the shared
    settings, rows it does not have, so it was unticked again at once and left out of the run."""
    from app.games import presets
    from app.games.presets import GamePreset
    from app.ui.run_tests import GameSettings
    shared = GamePreset(upscaler="fsr", ray_tracing="on", frame_gen="x2", resolution="1920x1080")
    box = GameSettings([("397540", "Borderlands 3")], {"397540": (None, None)}, {"397540": shared})
    mine = box.presets()["397540"]
    assert mine.upscaler == mine.ray_tracing == mine.frame_gen == presets.KEEP
    assert box.missing("397540") == []


def test_a_game_queued_next_starts_without_asking_again_when_its_turn_comes(monkeypatch):
    """Owner, 2026-12-18 (BC-250): a game added to a line with Queue next asked "Capture frames?" when its turn
    came; its Queue next dialog was the OK, so it starts by itself like the line's other games."""
    from app.ui import run_tests
    from types import SimpleNamespace
    chosen = run_tests.Prepared(automatic=[], others=["game"], choice=None)
    monkeypatch.setattr(run_tests, "split_entries", lambda e: ([], [SimpleNamespace(source="steam")]))
    monkeypatch.setattr(run_tests, "choose_run", lambda *a, **k: chosen)
    entry = SimpleNamespace(waits_for_typed_score=lambda: False, ref=None)
    assert run_tests.prepare_one(None, entry) is chosen and chosen.confirmed
    monkeypatch.setattr(run_tests, "choose_run", lambda *a, **k: None)
    assert run_tests.prepare_one(None, entry) is None          # cancelled: nothing queued


def test_a_games_progress_line_counts_games_not_runs():
    """Owner, 2026-12-18 (BC-250): a game showed "run 1 of 1" (the games of its line) beside its own "run 2 of 3"."""
    from app.ui.tests_page import RunState, progress_line
    text = "Shadow of the Tomb Raider, run 2 of 3: benchmark 40 of 180 s"
    assert progress_line(RunState(True, 0, 1, text, counts="game")) == text
    assert progress_line(RunState(True, 1, 3, text, counts="game")) == text + " · game 2 of 3"
    assert progress_line(RunState(True, 1, 3, "Blender")) == "Blender · run 2 of 3"


def test_the_rest_check_keeps_the_marks_of_the_tests_in_line(qapp):
    """Owner 2026-12-21: during the 30 s check "In line" on the other games came and went each second."""
    from types import SimpleNamespace
    from app.ui.tests_page import resting
    page = TestsPage()
    page.set_entries([entry("a"), entry("b")])
    page.waiting = lambda: {"b": "queued"}
    resting(SimpleNamespace(status_label=None, tests_page=page), ["a"])(30)
    assert page.marks == {"a": "running", "b": "queued"}


def test_the_borderlands_card_lists_the_games_names_in_order(qapp):
    """Owner 2026-12-22: Badass is the top and comes last."""
    from app.games.presets import GamePreset
    from app.ui.run_tests import PresetBox
    box = PresetBox([("397540", "Borderlands 3")], {"397540": (
        {"resolution_scale": ["Scale_100"], "fps_limit": ["Unlimited"],        # as the real file has them
         "preset": ["VeryLow", "Low", "Medium", "High", "Ultra", "Badass"]}, None)}, GamePreset(), page=True)
    combo = box.combos["quality"]
    assert [combo.itemText(i) for i in range(combo.count())][:6] == [
        "Very Low", "Low", "Medium", "High", "Ultra", "Badass"]


def test_closing_during_a_game_run_waits_until_the_files_are_back(qapp, tmp_path):
    """Owner 2026-12-22: closing during God of War hung the window 15 s, then Python crashed: the run was still closing
    the game, and the save goes back only after that."""
    import threading
    import time
    from PySide6.QtCore import QThread

    class Run(QThread):
        def __init__(self):
            super().__init__()
            self.stop_event, self.files_back = threading.Event(), False

        def stop(self):
            self.stop_event.set()

        def run(self):
            self.stop_event.wait(10)
            time.sleep(0.6)                             # closing the game takes its time
            self.files_back = True

    with patch.object(MainWindow, "start_scan"):
        w = MainWindow(Database(str(tmp_path / "w.db")), {"cpu_brand": "quick name"})
    w.show()
    run = w.frame_panel.worker = Run()
    w.frame_panel.on_game_finished = lambda *a: None
    run.start()
    began = time.monotonic()
    assert w.close() is False and time.monotonic() - began < 0.5       # the window does not hang
    assert w.isVisible() and run.stop_event.is_set() and not run.files_back
    assert "saves back" in w._closing_box.labelText() and w._closing_box.isVisible()
    assert w.frame_panel.on_own_game is None                           # no report opens while closing
    assert w.frame_panel.on_game_finished is None                      # nothing of a line starts after it
    while w.isVisible() and time.monotonic() - began < 8:
        qapp.processEvents()
        time.sleep(0.02)
    assert not w.isVisible() and run.files_back and not w._closing_box.isVisible()       # closed by itself, after the run


def test_fsr_frame_generation_offers_the_desktops_resolution_only(qapp, monkeypatch):
    """Olares One 2026-12-23: 1440p was offered with it on a 1080p desktop, and every run was refused."""
    from app.games import screen_modes
    from app.games.presets import GamePreset
    from app.ui.run_tests import PresetBox
    monkeypatch.setattr(screen_modes, "desktop_resolution", lambda: "1920x1080")
    offered = {"1091500": ({"resolution": ["1920x1080", "2560x1440"], "preset": ["Ultra"], "frame_gen": ["Off", "FSR x2", "DLSS x2"],
                            "upscaler": ["Off", "DLSS Quality", "FSR Quality"]}, None)}
    box = PresetBox([("1091500", "Cyberpunk 2077")], offered,
                    GamePreset("2560x1440", "dlss", "off", "ultra", frame_gen="x2"), "NVIDIA GeForce RTX 5090", page=True)
    sizes = box.combos["resolution"]
    assert sizes.count() > 1 and box.preset().resolution == "2560x1440"
    box.combos["upscaler"].setCurrentIndex(box.combos["upscaler"].findData("fsr"))
    assert [sizes.itemData(i) for i in range(sizes.count())] == ["1920x1080"]
    assert box.preset().resolution == "1920x1080"


def test_a_typed_score_test_not_installed_can_be_ticked_but_is_not_counted(qapp, monkeypatch):
    """Owner, 2026-12-25 (G2 Plus): "Run all 36 tests" counted Geekbench AI, though a run of several leaves it out; its
    tick stays, to install it with others."""
    from types import SimpleNamespace
    from app.ui import tests_page
    monkeypatch.setattr(tests_page, "installable", lambda e, host: True)
    page = TestsPage()
    ai = entry("geekbench_ai_cpu", state=MISSING, ref=SimpleNamespace(typed_score=True))
    page.set_entries([entry("sevenzip"), entry("fio", state=MISSING), ai])
    page.set_all(True)
    assert page.selected_ids() == ["sevenzip", "fio", "geekbench_ai_cpu"]
    page.set_all(False)
    assert page.run_btn.text() == "Run all 2 tests..."
    assert page.button_of(page.items["geekbench_ai_cpu"]).text() == "Install"


def test_idle_power_without_a_plug_says_what_it_needs(qapp):
    """Owner, 2026-12-25 (Olares One): "cannot run" read as a fault; a test that truly cannot run still says so."""
    from types import SimpleNamespace
    from app.idle_power import IdlePowerWorkload
    from app.ui.tests_page import state_text
    idle = IdlePowerWorkload(plugs=lambda: [], battery=lambda: SimpleNamespace(available=lambda: False))
    assert state_text(entry("idle_power", state="unusable", ref=idle)) == "⚠ needs a smart plug"
    assert state_text(entry("idle_power", ref=idle)) == "✔ installed"
    assert state_text(entry("other", state="unusable", ref=SimpleNamespace())) == "⚠ cannot run"


LEVELS = {"1091500": (dict(OFFERED["1091500"][0], preset=["Low", "High", "Ultra"]), None)}


def test_a_game_card_keeps_several_settings_for_the_line(qapp):
    """Owner 2026-12-16: one game, several settings in a row: each kept on the card once, in the game's own words;
    the run dialog lists and counts each."""
    from types import SimpleNamespace
    from app.games.presets import GamePreset
    from app.ui.run_tests import GameSettings, RunTestsDialog
    page = TestsPage()
    game = entry("steam_1091500", group="game", source="steam", ref={"app_id": "1091500", "name": "Cyberpunk"})
    page.set_entries([game])
    page.set_section("games")
    box = GameSettings([("1091500", "Cyberpunk")], LEVELS, {"1091500": GamePreset(quality="ultra")})
    page.set_game_box(box)
    card = box.box("1091500")
    assert box.sets() == {} and card.sets_box.isHidden() and card.add_set.isEnabled()
    assert page.run_btn.text() == "Run all 1 game..." and not page.selected_ids()
    card.add_set.click()
    assert page.selected_ids() == ["steam_1091500"]         # owner 2026-12-30: added settings, and "Run all 5 games"
    assert not card.add_set.isEnabled() and card.add_set.text().startswith("Added")     # the same settings twice: no
    quality = card.combos["quality"]
    quality.setCurrentIndex(quality.findData("low"))
    assert card.add_set.isEnabled() and card.add_set.text().startswith("+ Add")
    card.add_set.click()
    assert [p.quality for p in box.sets()["1091500"]] == ["ultra", "low"]       # owner 2026-12-29: "(1)" looked like one run
    assert page.run_btn.text() == "Run selected (1 game · 2 settings)..."
    quality.setCurrentIndex(quality.findData("high"))       # not added: only the list runs
    profile = SimpleNamespace(repetitions=3, warmup_runs=1, cooldown_seconds=0)
    window = QWidget()
    window.tests_page = page
    dialog = RunTestsDialog([game], profile, [], window, [("1091500", "Cyberpunk")], LEVELS)
    assert [p.quality for p in dialog.choice().game_sets["1091500"]] == ["ultra", "low"]
    assert not dialog.choice().shutdown_after
    said = " ".join(x.text() for x in dialog.findChildren(QLabel))
    assert "2 tests" in said and "· Ultra)" in said and "· Low)" in said and "· High)" not in said
    card._drop_set(card.sets[0])
    assert [p.quality for p in box.sets()["1091500"]] == ["low"]
    assert page.run_btn.text() == "Run selected (1)..."
    for w in (dialog, window, page):
        w.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def test_one_game_runs_once_with_each_of_its_settings(qapp, tmp_path, monkeypatch):
    """Owner 2026-12-16: each settings is written before its own run, never the next one's; one dialog, one line."""
    import app.ui.run_tests as rt
    from app.games.presets import GamePreset
    from app.games.settings_file import SAVED_KEY
    from app.paths import load_settings
    with patch.object(MainWindow, "start_scan"):
        w = MainWindow(Database(str(tmp_path / "w.db")), {"cpu_brand": "quick name"})
    try:
        frame = w.frame_panel
        frame.data_dir = tmp_path / "data"
        frame.data_dir.mkdir()
        offered = {"1091500": LEVELS["1091500"], "2": LEVELS["1091500"]}
        monkeypatch.setattr(rt, "read_offered", lambda games, data_dir: offered)
        monkeypatch.setattr(frame, "refresh_games", lambda: None)
        monkeypatch.setattr(frame, "select_game", lambda app_id: True)
        now, ran = {"running": False}, []

        def bench(**kw):
            ran.append((dict(load_settings(frame.data_dir)[0][SAVED_KEY]["1091500"]), kw["confirmed"]))
            now["running"] = True
            return True
        monkeypatch.setattr(frame, "benchmark_game", bench)
        monkeypatch.setattr(frame, "is_running", lambda: now["running"])
        games = [entry(i, mode=ASSISTED, group="game", source="steam",
                       ref={"app_id": i, "name": f"Game {i}", "store": "steam"}) for i in ("1091500", "2")]
        ultra, low = GamePreset(quality="ultra"), GamePreset(quality="low")
        choice = RunChoice(3, 1, 0, ultra, game_presets={"1091500": ultra, "2": ultra},
                           game_sets={"1091500": [ultra, low]})
        assert start_tests(w, games, ask=lambda *a: choice)
        w.tests_page.timer.stop()
        assert [x.name for x in w.run_line] == ["1091500 (Low)", "2"]
        assert "1091500 (Ultra) first" in w.status_label.text()
        now["running"] = False
        monkeypatch.setattr(w.tests_page, "busy", True, raising=False)
        assert rt.start_waiting(w) and [x.name for x in w.run_line] == ["2"]
        assert ran[0][0] != ran[1][0] and [c for _, c in ran] == [False, True]
        assert "Ultra" in str(ran[0][0]) and "Low" in str(ran[1][0])
        rt.line_next(w, stopped=True)
        assert w.run_line == []
        now["running"] = False                      # the only game, with two settings: a line too
        assert start_tests(w, games[:1], ask=lambda *a: choice)
        w.tests_page.timer.stop()
        assert [x.name for x in w.run_line] == ["1091500 (Low)"] and w.line_sessions == []
        w.run_line.clear()
    finally:
        now["running"] = False
        w.close()


def _cyberpunk():
    """As the app lists it: a plan test with a script, not a Steam game."""
    from types import SimpleNamespace
    return entry("cp", group="game", ref=SimpleNamespace(script={"steam_app": 1091500}))


def test_cyberpunk_runs_once_with_each_of_its_settings(qapp, tmp_path, monkeypatch):
    """Olares 2026-12-26: six settings kept on Cyberpunk's card, only the first ran: the line knew Steam games only."""
    from types import SimpleNamespace
    import app.ui.run_tests as rt
    from app.games.presets import GamePreset
    with patch.object(MainWindow, "start_scan"):
        w = MainWindow(Database(str(tmp_path / "w.db")), {"cpu_brand": "quick name"})
    try:
        w.frame_panel.data_dir = tmp_path / "data"
        w.frame_panel.data_dir.mkdir()
        monkeypatch.setattr(rt, "read_offered", lambda games, data_dir: {"1091500": LEVELS["1091500"]})
        ran = []
        monkeypatch.setattr(rt, "launch", lambda window, automatic, choice, *a, confirm=None, **k: ran.append(
            (automatic[0].id, choice.game_presets["1091500"].quality, confirm is not None)) or True)
        ultra, high, low = (GamePreset(quality=q) for q in ("ultra", "high", "low"))

        def choice(*sets):
            return RunChoice(3, 1, 0, sets[0], game_presets={"1091500": sets[0]}, game_sets={"1091500": list(sets)})
        assert start_tests(w, [_cyberpunk()], ask=lambda *a: choice(ultra, high, low))
        assert ran == [("cp", "ultra", False)] and w.line_sessions == []         # a line: one general report
        assert [x.name for x in w.run_line] == ["cp (High)", "cp (Low)"]
        while w.run_line:
            assert rt.begin(w, w.run_line.pop(0).prepared)
        assert ran[1:] == [("cp", "high", True), ("cp", "low", True)]            # no question between them
        w.line_sessions = None
        assert start_tests(w, [_cyberpunk()], ask=lambda *a: choice(low))        # one kept: a run of its own
        assert ran[-1] == ("cp", "low", False) and not w.run_line and w.line_sessions is None
        dialog = rt.RunTestsDialog([_cyberpunk()], SimpleNamespace(
            repetitions=3, warmup_runs=1, cooldown_seconds=0), [], w, [("1091500", "Cyberpunk")], LEVELS)
        dialog.sets = {"1091500": [ultra, low]}
        assert dialog._names(_cyberpunk()) == ["cp (Ultra)", "cp (Low)"]
        dialog.deleteLater()
    finally:
        w.close()


def test_the_screen_stands_still_during_the_idle_power_test(qapp, monkeypatch):
    """G2 Plus, 2026-12-25: the blinking dots were part of the watts it measured."""
    from app.ui import tests_page as tp
    page = TestsPage()
    page.set_entries([entry("tool_a"), entry(tp.IDLE_POWER)])
    now = {"t": 0.0}
    monkeypatch.setattr(tp.time, "monotonic", lambda: now["t"])
    drawn = []
    real = tp._dot
    monkeypatch.setattr(tp, "_dot", lambda color, place=None: drawn.append(color) or real(color, place))
    state = tp.RunState(True, 0, 2, "x", marks={"tool_a": "running", tp.IDLE_POWER: "queued"},
                        order=["tool_a", tp.IDLE_POWER])
    page.watch(lambda: state, lambda: None)

    def ticks():
        drawn.clear()
        for _ in range(8):
            now["t"] += 0.25
            page.refresh_progress()
        return len(drawn)
    ticks()
    assert page.timer.interval() == 300 and ticks() == 4         # only the running dot, when it blinks
    state.marks = {"tool_a": "ok", tp.IDLE_POWER: "running"}
    page.refresh_progress()
    assert page.timer.interval() == 5000 and ticks() == 0        # solid, and read rarely
    state.marks = {"tool_a": "running", tp.IDLE_POWER: "ok"}
    page.refresh_progress()
    assert page.timer.interval() == 300 and ticks() == 4
    page.timer.stop()


def test_a_test_proven_not_to_run_here_stays_listed_and_says_so(qapp):
    """Owner, 2026-12-26: "it is strange for the user to find that a test disappeared"."""
    why = {}
    page = TestsPage()
    page.not_supported = lambda: why
    page.set_entries([entry("blender_gpu"), entry("b"), entry("gone", state=MISSING)])
    assert page.items["blender_gpu"].text(1) == "✔ installed"
    why.update(blender_gpu="Blender found no GPU it can render on", gone="x")
    page.set_busy(False)                                         # the run that showed it is over
    row = page.items["blender_gpu"]
    assert row.text(1) == "⚠ not supported here" and "found no GPU" in row.toolTip(1) and "new graphics" in row.toolTip(1)
    assert not row.flags() & Qt.ItemIsUserCheckable              # the app does not run it any more...
    assert page.run_btn.text() == "Run all 1 test..." and [e.id for e in page.section_entries() if e.can_run()] == ["b"]
    from app.ui.remote_control import remote_listing
    said = {e.id: w for e, w, _ in remote_listing(page.entries, "linux")}
    assert said["blender_gpu"] == "Not supported on this PC: Blender found no GPU it can render on" and said["b"] == ""
    runs = []
    page.run_requested.connect(lambda es: runs.append([(e.id, e.can_run()) for e in es]))
    button = page.tree.itemWidget(row, 5)
    assert button.text() == "Try again..."
    button.click()                                               # ...only when its user asks, after a new driver
    assert runs == [[("blender_gpu", True)]]
    page.set_busy(False)                                         # it failed the same way
    assert page.items["blender_gpu"].text(1) == "⚠ not supported here"
    assert page.items["b"].text(1) == "✔ installed" and "not installed" in page.items["gone"].text(1)
    why.clear()
    page.set_busy(False)
    assert page.items["blender_gpu"].text(1) == "✔ installed" and page.entry("blender_gpu").can_run()
    page.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def test_a_test_that_hung_the_card_is_tried_again_alone_by_its_user(qapp, monkeypatch):
    """Owner 2027-01-02: it cannot break a run of several tests, and who tries it again is warned."""
    from types import SimpleNamespace as NS
    import app.ui.long_question as lq
    from app.ui.automation_panel import AutomationPanel
    from app.ui.remote_control import remote_listing
    hung = {"gb": {"on": "2027-01-02", "driver": "Mesa 26.3.3"}, "game": {"on": "2027-01-02", "driver": ""}}
    asked, runs, answer = [], [], [None]
    monkeypatch.setattr(lq, "ask_buttons", lambda parent, title, text, buttons, default=0: asked.append(text) or answer[0])
    page, ref = TestsPage(), NS(id="gb")
    page.hung_here, page.driver_now = lambda: hung, lambda: "Mesa 26.4.0"
    page.set_entries([entry("gb", ref=ref), entry("b"), entry("game", group="game")])
    row = page.items["gb"]
    assert row.text(1) == "⚠ hung the graphics card" and "2027-01-02 (Mesa 26.3.3)" in row.toolTip(1)
    assert not row.flags() & Qt.ItemIsUserCheckable and [e.id for e in page.entries if e.can_run()] == ["b", "game"]
    said = {e.id: w for e, w, _ in remote_listing(page.entries, "linux")}
    assert said["gb"].endswith("Try it again at the PC.") and "Not supported" not in said["gb"]
    page.run_requested.connect(lambda es: runs.append([(e.id, e.can_run()) for e in es]))
    page.tree.itemWidget(row, 5).click()
    assert runs == [] and "another one now: Mesa 26.4.0" in asked[0] and "Save your work first" in asked[0]
    answer[0], page.driver_now = True, lambda: "Mesa 26.3.3"
    page.tree.itemWidget(page.items["gb"], 5).click()
    assert runs == [[("gb", True)]] and "same as then" in asked[1]
    assert not page.entry("gb").can_run()               # the run's dialog was cancelled: still out of the others' runs
    panel = NS(is_running=lambda: True, plan_workloads=[ref])
    assert AutomationPanel.typed_runs(panel)            # nothing waits behind it
    hung.clear()
    page.set_busy(False)
    assert page.entry("gb").can_run() and page.items["gb"].text(1) == "✔ installed" and not AutomationPanel.typed_runs(panel)
    page.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def _first_game_waits(qapp, tmp_path, monkeypatch, name, telemetry):
    """A line of two games whose first one waits for a tool; (window, its frame panel, the waiting answers)."""
    from app.frames.provision import Found
    import app.ui.run_tests as rt
    monkeypatch.setattr(rt, "_one_prompt_for_games", lambda window: "")
    monkeypatch.setattr(rt, "line_summary", lambda window: None)
    with patch.object(MainWindow, "start_scan"):
        w = MainWindow(Database(str(tmp_path / f"{name}.db")), {"cpu_brand": "quick name"})
    frame, answers = w.frame_panel, []
    frame.data_dir, frame.output_root, frame.platform_name = tmp_path / "data", tmp_path, "win32"
    installed = [{"app_id": i, "name": f"Game {i}", "store": "steam", "installed": True, "install_path": str(tmp_path)}
                 for i in ("1", "2")]
    frame.games = lambda: installed
    frame.game_open = lambda folder: []
    frame.telemetry_box.setChecked(telemetry)
    exe = tmp_path / "PresentMon.exe"
    exe.write_bytes(b"MZ")
    frame.detected = Found(path=str(exe)) if telemetry else None
    if not telemetry:
        monkeypatch.setattr(frame, "presentmon_path", lambda: "")
    monkeypatch.setattr(frame, "_run_task", lambda fn, on_done: answers.append(on_done) or True)
    lhm = frame.lhm
    lhm.platform_name, lhm.declined = "win32", False
    lhm.running, lhm.finder, lhm.confirm = (lambda: False), (lambda: "lhm.exe"), (lambda *a: True)
    lhm.configurer = lhm.launcher = lambda exe: None
    lhm._run = lambda fn, on_done: answers.append(on_done)
    games = [entry(g["app_id"], mode=ASSISTED, group="game", source="steam", ref=g) for g in installed]
    return w, frame, answers, rt.Prepared([], games, RunChoice(3, 1, 0), order=["1", "2"])


def test_a_game_refused_after_the_sensors_wait_leaves_no_line_behind(qapp, tmp_path, monkeypatch):
    """ASUS TUF A15, 2026-12-30: every setting stood twice in the line; the line before it had never been emptied."""
    import app.ui.run_tests as rt
    w, frame, answers, p = _first_game_waits(qapp, tmp_path, monkeypatch, "sensors", telemetry=True)
    try:
        frame.confirm = lambda text: False                  # "start?": No
        assert rt.begin(w, p) and [x.entry.id for x in w.run_line] == ["2"]
        answers[0](None)                                    # the sensors answer, then the question is refused
        assert w.run_line == [] and frame.on_game_finished is None
    finally:
        w.tests_page.timer.stop()
        w.close()


def test_a_line_waits_for_presentmon_and_ends_when_it_is_refused(qapp, tmp_path, monkeypatch):
    import app.ui.run_tests as rt
    from types import SimpleNamespace
    w, frame, answers, p = _first_game_waits(qapp, tmp_path, monkeypatch, "presentmon", telemetry=False)
    try:
        assert rt.begin(w, p) and frame.installing()
        assert [x.entry.id for x in w.run_line] == ["2"]    # was dropped: only the first game ran after the download
        answers[0](SimpleNamespace(error="no internet"))
        assert w.run_line == [] and not frame.installing()
    finally:
        w.tests_page.timer.stop()
        w.close()


def test_a_card_with_half_a_gigabyte_is_not_shown_as_0_gb():
    """A GEEKOM A5 under CachyOS, 2027-01-02: 512 MB for the built-in graphics read "0 GB"."""
    from app.ui.this_pc_page import hardware_rows
    cards = [{"name": "Small", "vendor_id": "0x1002", "vram_mb": 512}, {"name": "Big", "vendor_id": "0x10de", "vram_mb": 24463}]
    shown = [row[1] for rows in hardware_rows({"gpus": cards}).values() for row in rows]
    assert "Small · 0.5 GB" in shown and "Big · 24 GB" in shown
