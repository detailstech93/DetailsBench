"""Notes to the owner's phone (owner 2026-12-15), with a fake server: nothing is sent from here."""

import io
import json
import threading
import types

import pytest
from PySide6.QtWidgets import QApplication

from app import notify
from app.automation.runner import DROPPED_BY_USER, AutomationRunner, PlanItem
from app.automation.workload import Workload, WorkloadResult
from app.database import Database
from app.paths import get_data_dir, load_settings, save_setting

HA = {"way": "ha", "phone": "mobile_app_pixel", "every": False}


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def sent(monkeypatch):
    """Each request as (address, headers, body); the answer is the list of notify services."""
    out = []

    def opener(req, timeout):
        out.append((req.full_url, dict(req.header_items()), json.loads(req.data) if req.data else None))
        return io.BytesIO(json.dumps([{"domain": "light", "services": {"mobile_app_no": {}}},
                                      {"domain": "notify", "services": {"mobile_app_pixel": {}, "notify": {},
                                                                        "mobile_app_ana": {}}}]).encode())
    monkeypatch.setattr(notify, "_open", opener)
    return out


def turn_on(**own):
    save_setting(get_data_dir(), "plug_url", "http://ha.test:8123/")
    save_setting(get_data_dir(), "plug_token", "SECRET")
    save_setting(get_data_dir(), notify.KEY, {**HA, **own})


def texts(sent):
    notify.flush()
    return [(b["title"], b["message"]) for _, _, b in sent]


class Tool(Workload):
    def __init__(self, wid, results, kind="cpu", on_run=None):
        self.id = self.display_name = wid
        self.benchmark_type, self.results, self.on_run = kind, list(results), on_run

    def version(self):
        return "1"

    def run(self, ctx):
        if self.on_run:
            self.on_run()
        return self.results.pop(0)


def ok(score):
    return WorkloadResult(status="completed", score=score, unit="MIPS")


def bad(error="exit code 1", status="failed"):
    return WorkloadResult(status=status, error=error)


def run(tmp_path, *tools, runs=1, **kw):
    db = Database(str(tmp_path / "n.db"))
    runner = AutomationRunner(db, db.create_session("s"), [PlanItem(t, runs, 0, retries=kw.pop("retries", 0)) for t in tools],
                              tmp_path / "o", on_test_over=notify.one_over, **kw)
    return runner, runner.run()


def test_off_until_the_owner_turns_it_on(sent, tmp_path):
    run(tmp_path, Tool("a", [bad()]), Tool("b", [bad()]))
    notify.run_over()
    assert texts(sent) == []


def test_a_failed_test_is_told_before_the_next_one_starts(sent, tmp_path):
    turn_on()
    seen = []
    run(tmp_path, Tool("7-Zip", [bad("exit code 1 https://x.test/1?key=9 me@mail.test")]),
        Tool("Blender", [ok(5.0)], on_run=lambda: seen.append(len(sent))), Tool("V-Ray", [ok(2.0)]))
    assert seen == [1]                      # it had left when Blender started
    notify.device = "K10"
    notify.run_over(link="http://pc/report")
    assert texts(sent) == [("DetailsBench: test failed", "7-Zip: failed: exit code 1 <email>"),
                           ("K10: run ended", "2 OK, 1 failed\n7-Zip: failed: exit code 1 <email>")]
    url, headers, body = sent[-1]
    assert url == "http://ha.test:8123/api/services/notify/mobile_app_pixel"
    assert headers["Authorization"] == "Bearer SECRET" and "SECRET" not in json.dumps([b for _, _, b in sent])
    assert (body["data"]["ttl"], body["data"]["priority"], body["data"]["clickAction"]) == (0, "high", "http://pc/report")
    notify.run_over()                       # said once
    assert len(texts(sent)) == 2


def test_every_test_with_its_score_and_one_note_for_a_run_of_one(sent, tmp_path):
    turn_on(every=True)
    run(tmp_path, Tool("a", [ok(14768.4), ok(14768.0)]), Tool("b", [ok(30.56), ok(30.56)]), runs=2)
    notify.run_over()
    assert texts(sent) == [("DetailsBench: test done", "a: 14,768 MIPS · Use with care"),
                           ("DetailsBench: run ended", "2 OK\nb: 30.56 MIPS · Use with care")]
    sent.clear()
    run(tmp_path, Tool("a", [bad("timeout", "timed_out")]))
    notify.run_over()
    assert texts(sent) == [("DetailsBench: run ended", "a: failed: timeout")]


def test_the_note_carries_the_word_at_the_top_of_the_report(sent, tmp_path):
    """Owner 2026-12-29: the word only, no reasons."""
    turn_on(every=True)
    run(tmp_path, Tool("a", [ok(100.0), ok(100.2), ok(100.1)]), Tool("b", [ok(100.0), ok(140.0), ok(70.0)]), runs=3)
    assert texts(sent) == [("DetailsBench: test done", "a: 100.1 MIPS · Trusted")]
    notify.run_over()
    assert texts(sent)[1][1] == "2 OK\nb: 103.3 MIPS · Use with care"


def test_a_note_leaves_without_the_word_when_it_cannot_be_read(sent):
    turn_on()
    r = types.SimpleNamespace(is_warmup=False, run_index=1, workload_id="a", result=ok(5.0))
    notify.one_over("a", [r], last=True, session=(None, 1))
    notify.run_over()
    assert texts(sent) == [("DetailsBench: run ended", "a: 5 MIPS")]


def test_a_try_that_worked_the_second_time_is_no_problem(sent, tmp_path):
    turn_on()
    run(tmp_path, Tool("a", [bad(), ok(1.0)]), Tool("b", [ok(1.0)]), retries=1)
    assert texts(sent) == []
    r = types.SimpleNamespace
    records = [r(is_warmup=False, run_index=1, result=ok(4.0)), r(is_warmup=False, run_index=2, result=bad())]
    assert notify.outcome("a", records)["text"] == "4 MIPS (1 of 2 runs failed: exit code 1)"


def test_a_hung_card_is_told_once(sent, tmp_path):
    turn_on()
    run(tmp_path, Tool("g1", [bad("reason :GPU Hang")], "gpu"), Tool("g2", [], "gpu"), Tool("g3", [], "gpu"),
        Tool("c", [ok(1.0)]))
    notify.run_over()
    got = texts(sent)
    assert len(got) == 2 and got[0][1].endswith("The other tests that use it are not run. Restart the PC.")
    assert got[1][1] == "1 OK, 1 failed, 2 skipped\ng1: failed: reason :GPU Hang"


def test_nothing_after_the_owners_own_stop_or_skip(sent, tmp_path):
    turn_on(every=True)
    event = threading.Event()
    _, summary = run(tmp_path, Tool("a", [bad()], on_run=event.set), Tool("b", [ok(1.0)]), stop_event=event)
    assert summary.stopped
    notify.run_over(stopped=True)
    r = types.SimpleNamespace
    skipped = [r(is_warmup=False, run_index=1, result=bad(DROPPED_BY_USER, "skipped"))]
    notify.one_over("a", skipped)
    notify.one_over("b", skipped, last=True)
    notify.run_over()
    assert texts(sent) == []


def test_a_note_that_cannot_be_sent_never_stops_the_run(monkeypatch, tmp_path):
    turn_on()                               # conftest's _open refuses
    _, summary = run(tmp_path, Tool("a", [bad()]), Tool("b", [ok(1.0)]))
    assert [r.result.status for r in summary.records] == ["failed", "completed"]
    notify.flush()
    assert notify.last_problem == "no notes in tests"


def test_a_line_of_games_ends_with_one_note(sent, monkeypatch):
    from app.ui import run_tests
    monkeypatch.setattr(run_tests, "when_free", lambda *a: None)
    monkeypatch.setattr(run_tests, "_end_helper", lambda *a: None)
    turn_on()
    server = types.SimpleNamespace(running=lambda: True, local_only=False,
                                   phone_address=lambda: "http://10.0.0.2:8/")
    window = types.SimpleNamespace(run_line=["game 2"], line_sessions=None, remote=types.SimpleNamespace(server=server))
    notify.failed("Far Cry 6", "failed: the game was not started")
    run_tests.line_next(window)
    assert len(texts(sent)) == 1            # game 1's own, now that game 2 follows
    window.run_line = []
    r = types.SimpleNamespace
    notify.one_over("RDR2", [r(is_warmup=False, run_index=1, result=ok(60.0))], last=True)
    run_tests.line_next(window)
    assert texts(sent)[1:] == [("DetailsBench: run ended",
                                "1 OK, 1 failed\nFar Cry 6: failed: the game was not started")]
    assert sent[-1][2]["data"]["url"] == "http://10.0.0.2:8/report"
    server.local_only = True                # this PC only: the phone cannot open it
    assert run_tests._report_link(window) == ""


def test_ntfy(sent):
    turn_on(way="ntfy", topic="bench-1", server="http://nas:80/", token="tk_x")
    notify.failed("a", "boom")
    notify.run_over(link="http://pc/report")
    notify.flush()
    url, headers, body = sent[0]
    assert (url, headers["Authorization"]) == ("http://nas:80", "Bearer tk_x")
    assert body == {"topic": "bench-1", "title": "DetailsBench: run ended", "message": "a: failed: boom", "priority": 4,
                    "click": "http://pc/report"}


def test_the_window(qapp, sent):
    from app.problem_report import clean_settings
    from app.ui.notify_dialog import NotifyDialog
    data = get_data_dir()
    d = NotifyDialog(data)
    assert d.off.isChecked() and d.ha_box.isHidden() and d.try_btn.isHidden()
    d.by_ha.setChecked(True)
    d.save()
    assert "address" in d.status.text() and notify.KEY not in load_settings(data)[0]
    d.url.setText("http://ha.test")
    d.token.setText("T")
    d.find()
    assert [d.phone.itemData(i) for i in range(d.phone.count())] == ["mobile_app_ana", "mobile_app_pixel"]
    d.phone.setCurrentIndex(1)
    d.try_it()
    assert sent[-1][0].endswith("/mobile_app_pixel") and d.status.text() == "Sent. Look at your phone."
    d.save()
    assert notify.settings()["phone"] == "mobile_app_pixel" and load_settings(data)[0]["plug_token"] == "T"
    again = NotifyDialog(data)
    assert again.by_ha.isChecked() and again.phone.currentData() == "mobile_app_pixel"
    again.by_ntfy.setChecked(True)
    assert notify.TOPIC.match(again.topic.text())
    again.save()
    assert notify.missing(notify.settings()) is None
    clean = clean_settings(load_settings(data)[0])[notify.KEY]
    assert clean["topic"] == clean["token"] == "<removed>"


def test_a_game_that_failed_and_one_that_was_stopped(qapp, sent, tmp_path):
    from app.ui.frame_capture_panel import FrameCapturePanel, GameBenchmarkWorker
    turn_on()
    p = FrameCapturePanel(Database(str(tmp_path / "g.db")), lambda: None, lambda: None, data_dir=tmp_path)
    p.worker = GameBenchmarkWorker(types.SimpleNamespace(game_name="RDR2"), tmp_path, None, None, tmp_path)
    p._on_finished("failed: the settings were refused; the game was not started")
    assert texts(sent) == [("DetailsBench: run ended",
                            "RDR2: failed: the settings were refused; the game was not started")]
    p._on_finished("failed: the game closed before its benchmark ended (2 tries in a row); run 0: first try: the game "
                   "closed before its benchmark ended; menu steps: saw 'options' at 49 s")
    assert texts(sent)[1][1] == "RDR2: failed: the game closed before its benchmark ended (2 tries in a row)"
    p.worker.stop()
    p._on_finished("stopped: stopped by you")
    assert len(texts(sent)) == 2


def test_a_plan_started_from_advanced_ends_with_a_note(qapp, sent, tmp_path):
    from app.ui.automation_panel import AutomationPanel, AutomationWorker
    turn_on()
    db = Database(str(tmp_path / "p.db"))
    p = AutomationPanel(db, lambda: None, lambda: None, loader=lambda: ([], []))
    p.last_session_id = db.create_session("s")
    p.worker = AutomationWorker(db, p.last_session_id, [PlanItem(Tool("a", [ok(2.0)]), 1, 0)], tmp_path / "o", 0, False)
    p.worker.finished_plan.connect(p._on_finished)
    p.worker.run()
    assert texts(sent) == [("DetailsBench: run ended", "a: 2 MIPS · Use with care")]


def test_a_typed_test_asks_for_its_scores_and_links_no_empty_report(sent, monkeypatch):
    """Owner 2026-12-27: the note's link opened a report without a result. The first run and an extra run alike: the
    note leaves when the run ends, not once the scores are typed."""
    from app.ui import run_tests
    turn_on()
    page = "https://browser.geekbench.com/v6/cpu/123"
    monkeypatch.setattr(run_tests, "_result_pages", lambda *a: {page: 1})
    server = types.SimpleNamespace(running=lambda: True, local_only=False,
                                   phone_address=lambda: "http://10.0.0.2:8/")
    tests_page = types.SimpleNamespace(open_url=lambda url: None, offer_record=lambda *a: None)
    window = types.SimpleNamespace(db=None, tests_page=tests_page, remote=types.SimpleNamespace(server=server))
    entry = types.SimpleNamespace(id="geekbench6_cpu", name="Geekbench 6 CPU")
    for extra in ({}, {"run": 4, "nth": 1, "why": "average known only to 7.7%"}):
        sent.clear()
        notify.one_over(entry.name, [types.SimpleNamespace(is_warmup=False, run_index=1,
                                                           result=bad(f"only on its result page: {page}", "invalid"))], last=True)
        assert run_tests.typed_followup(window, entry, 7, **extra) == [page]
        assert texts(sent) == [("DetailsBench: run ended", "Geekbench 6 CPU: done. Its scores are not in yet: type them "
                                                           "on the PC, now or later (Results > My runs).")]
        assert "url" not in sent[-1][2]["data"] and "clickAction" not in sent[-1][2]["data"]


def test_the_token_does_not_follow_a_redirect_to_another_host():
    """Security check 2026-12-27: urllib sent Home Assistant's token along to wherever the answer pointed."""
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from app.telemetry import home_assistant
    got, target = [], []

    class Answer(BaseHTTPRequestHandler):
        def do_GET(self):
            got.append(self.headers.get("Authorization"))
            if self.path == "/api/states":
                self.send_response(302)
                self.send_header("Location", target[0])
                self.end_headers()
                return
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"[]")

        def log_message(self, *a):
            pass
    server = HTTPServer(("127.0.0.1", 0), Answer)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        for host, second in (("127.0.0.1", "Bearer made-up"), ("localhost", None)):
            got.clear()
            target[:] = [f"http://{host}:{server.server_port}/moved"]
            assert home_assistant._get(f"http://127.0.0.1:{server.server_port}", "made-up", "/api/states") == []
            assert got == ["Bearer made-up", second]
    finally:
        server.shutdown()
        server.server_close()
