"""Remote start (plan Phase D): local-network check, one-time code and its lock, the allowed requests, a real server
on 127.0.0.1 with a fake app, which tests are offered and how a remote start runs (no dialogs)."""

import json
import sys
import threading
import time
import urllib.error
import urllib.request
from types import SimpleNamespace

import pytest

from app.catalog import TestEntry
from app.remote import server as rs


def test_only_this_pc_and_the_local_network():
    for ok in ("127.0.0.1", "192.168.1.20", "10.0.0.5", "172.16.3.4", "172.31.255.1", "169.254.1.1", "::1",
               "fe80::1%12", "fd12::5", "::ffff:192.168.0.9"):
        assert rs.allowed_client(ok), ok
    for bad in ("8.8.8.8", "172.32.0.1", "100.64.0.1", "2001:db8::1", "::ffff:8.8.8.8", "not an address"):
        assert not rs.allowed_client(bad), bad


def test_tailscale_only_through_this_pcs_tailscale_address():
    # owner, 2026-10-20: from outside the home network only through Tailscale
    assert rs.is_tailscale("100.84.145.56") and rs.is_tailscale("fd7a:115c:a1e0::8532:9139")
    assert not rs.is_tailscale("100.128.0.1") and not rs.is_tailscale(None)
    assert rs.allowed_client("100.101.7.3", local="100.84.145.56")             # a phone on the tailnet
    assert not rs.allowed_client("100.101.7.3", local="192.168.1.20")          # the same range from a provider (CGNAT)
    assert not rs.allowed_client("100.101.7.3")
    assert rs.allowed_client("fd7a:115c:a1e0::1", local="fd7a:115c:a1e0::2")
    assert not rs.allowed_client("8.8.8.8", local="100.84.145.56")             # the internet stays out
    assert rs.allowed_client("192.168.1.30", local="192.168.1.20")

def test_the_code_is_new_each_time_and_locks_after_wrong_tries():
    assert rs.new_code() != rs.new_code() and len(rs.new_code()) == rs.CODE_LENGTH
    now = [100.0]
    g = rs.Guard("ABCD2345", clock=lambda: now[0])
    assert g.check("abcd2345 ") == (True, "")
    for _ in range(rs.MAX_WRONG - 1):
        assert g.check("WRONG")[1] == "wrong code"
    ok, why = g.check("WRONG")
    assert not ok and "locked" in why
    assert not g.check("ABCD2345")[0]                  # even the right code waits for the lock
    now[0] += rs.LOCK_SECONDS + 1
    assert g.check("ABCD2345")[0]


def test_only_offered_tests_and_sane_numbers():
    good = {"ids": ["a", "a", "b"], "repetitions": 3, "warmup_runs": 1, "cooldown_seconds": 30}
    assert rs.check_start(good, ["a", "b"]) == ({"ids": ["a", "b"], "repetitions": 3, "warmup_runs": 1,
                                                 "cooldown_seconds": 30}, "")
    for bad, why in (({**good, "ids": ["a", "cmd.exe"]}, "cannot start"), ({**good, "ids": []}, "at least one"),
                     ({**good, "repetitions": 0}, "repetitions"), ({**good, "cooldown_seconds": 99999}, "cooldown"),
                     ({**good, "warmup_runs": True}, "warmup"), ({**good, "repetitions": "3"}, "repetitions"),
                     ([1], "not a start")):
        request, text = rs.check_start(bad, ["a", "b"])
        assert request is None and why in text, (bad, text)


class FakeApi:
    def __init__(self):
        self.started, self.stopped = [], 0
        self.html = None

    def info(self):
        return {"specs": [["Processor", "X"]],
                "tests": [{"id": "sevenzip_benchmark", "name": "7-Zip", "can_start": True},
                          {"id": "geekbench_6", "name": "Geekbench 6", "can_start": False, "why": "typed"}],
                "defaults": {"repetitions": 3, "warmup_runs": 1, "cooldown_seconds": 30}}

    def state(self):
        return {"running": False, "text": "", "percent": None, "report": False}

    def start(self, **kw):
        self.started.append(kw)
        return True, "Started"

    def stop(self):
        self.stopped += 1
        return "Stopping"

    def skip(self):
        self.skipped = getattr(self, "skipped", 0) + 1
        return "Skipping"

    def reports(self):
        return [{"name": "session_1_x.html", "time": "2026-10-19 20:07"}] if self.html else []

    def report(self, name=None):
        return self.html if name in (None, "session_1_x.html") else None


@pytest.fixture
def served():
    api = FakeApi()
    server = rs.RemoteServer(api, local_only=True, port=0, code="ABCD2345")
    server.start()
    yield api, server, f"http://127.0.0.1:{server.port}"
    server.stop()


def call(url, code=None, body=None, method=None):
    headers = {"X-Code": code} if code else {}
    data = None
    if body is not None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.headers, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read()


def test_the_server_answers_only_with_the_code(served):
    api, server, base = served
    assert server.addresses() == [f"http://127.0.0.1:{server.port}/"]
    status, headers, body = call(base + "/")
    assert status == 200 and b"DetailsBench" in body
    assert "frame-ancestors 'none'" in headers["Content-Security-Policy"] and "Set-Cookie" not in headers
    assert call(base + "/api/info")[0] == 401
    assert call(base + "/api/info", "WRONG123")[0] == 401
    status, _, body = call(base + "/api/info", "abcd2345")
    assert status == 200 and json.loads(body)["tests"][0]["id"] == "sevenzip_benchmark"
    assert call(base + "/api/report", "ABCD2345")[0] == 404
    api.html = "<h1>report</h1>"
    status, headers, body = call(base + "/api/report", "ABCD2345")
    assert status == 200 and body == b"<h1>report</h1>" and headers["Content-Type"].startswith("text/html")
    assert call(base + "/../settings.json", "ABCD2345")[0] == 404
    assert call(base + "/api/info", "ABCD2345", method="PUT")[0] == 405


def test_start_and_stop_through_the_server(served):
    api, server, base = served
    req = {"ids": ["sevenzip_benchmark"], "repetitions": 2, "warmup_runs": 0, "cooldown_seconds": 5}
    assert call(base + "/api/start", body=req)[0] == 401 and not api.started
    status, _, body = call(base + "/api/start", "ABCD2345", {**req, "ids": ["powershell"]})
    assert status == 400 and b"cannot start" in body and not api.started
    status, _, body = call(base + "/api/start", "ABCD2345", {**req, "ids": ["geekbench_6"]})
    assert status == 400 and b"cannot start" in body and not api.started     # listed, but not startable here
    assert call(base + "/api/start", "ABCD2345", b"not json")[0] == 400
    assert call(base + "/api/start", "ABCD2345", b"x" * (rs.MAX_BODY + 1))[0] == 413
    status, _, body = call(base + "/api/start", "ABCD2345", req)
    assert status == 200 and json.loads(body)["ok"] and api.started == [req]
    assert call(base + "/api/skip", "ABCD2345", {})[0] == 200 and api.skipped == 1 and api.stopped == 0
    assert call(base + "/api/skip", None, {})[0] == 401 and api.skipped == 1
    assert call(base + "/api/stop", "ABCD2345", {})[0] == 200 and api.stopped == 1


def test_a_guesser_is_locked_out(served):
    _, _, base = served
    for _ in range(rs.MAX_WRONG):
        call(base + "/api/state", "NOPE")
    status, _, body = call(base + "/api/state", "ABCD2345")
    assert status == 401 and b"too many wrong codes" in body
    assert 0 < json.loads(body)["wait"] <= rs.LOCK_SECONDS        # the phone page counts it down


def test_the_lock_tells_its_seconds_and_the_page_counts_them_down():
    """Plan E1 (2026-11-16): the phone page counted nothing; Connect works again at 0."""
    from app.remote.page import PAGE
    now = [100.0]
    guard = rs.Guard("ABCD2345", clock=lambda: now[0])
    assert guard.wait() == 0
    for _ in range(rs.MAX_WRONG):
        guard.check("NOPE")
    assert guard.wait() == rs.LOCK_SECONDS
    now[0] += rs.LOCK_SECONDS - 0.5
    assert guard.wait() == 1
    now[0] += 1
    assert guard.wait() == 0 and guard.check("ABCD2345") == (True, "")
    assert 'logout(d.error || "wrong code", d.wait)' in PAGE and "try again in \" + left + \" s" in PAGE
    assert '$("enter").disabled = false' in PAGE and 'if ($("enter").disabled) return;' in PAGE


def _entry(test_id, source="workload", ref=None, group="cpu", mode="automatic", state="installed"):
    ref = ref if ref is not None else SimpleNamespace()
    return TestEntry(id=test_id, name=test_id, group=group, mode=mode, state=state, state_reason="",
                     compatible=True, compatibility_reason="", verified=False, source=source, ref=ref)


def get(url, cookie=None):
    req = urllib.request.Request(url, headers={"Cookie": cookie} if cookie else {})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.headers, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read()


def test_the_report_opens_as_a_page_after_the_code(served):
    api, server, base = served
    assert get(base + "/report")[0] == 401
    assert get(base + "/report", "pcbm=guess")[0] == 401
    status, headers, _ = call(base + "/api/state", "ABCD2345")
    cookie = headers["Set-Cookie"]
    assert status == 200 and "HttpOnly" in cookie and "SameSite=Strict" in cookie
    cookie = cookie.split(";")[0]
    assert get(base + "/report", cookie)[0] == 404                       # no report yet
    api.html = "<h1>report</h1>"
    status, headers, body = get(base + "/report", cookie)
    assert status == 200 and body == b"<h1>report</h1>"
    assert "script-src" not in headers["Content-Security-Policy"] and headers["X-Frame-Options"] == "SAMEORIGIN"
    assert get(base + "/report/session_1_x.html", cookie)[0] == 200
    assert get(base + "/report/..%2Fsettings.json", cookie)[0] == 404
    status, _, body = call(base + "/api/reports", "ABCD2345")
    assert status == 200 and json.loads(body)["reports"][0]["name"] == "session_1_x.html"
    other = rs.RemoteServer(api, local_only=True, port=0, code="ABCD2345")
    other.start()
    try:                                                # a new switch-on: the old cookie is no good
        assert get(f"http://127.0.0.1:{other.port}/report", cookie)[0] == 401
    finally:
        other.stop()


def test_a_notes_link_goes_where_the_phone_came_in(monkeypatch):
    # owner, 2026-12-27: the phone comes through Tailscale, the link said the home network's address
    monkeypatch.setattr(rs, "local_addresses", lambda: ["10.0.0.2", "100.75.0.1"])
    server = rs.RemoteServer(FakeApi(), port=8737)
    assert server.phone_address() == "http://10.0.0.2:8737/"            # nobody came yet: the first one
    server.came_to("100.75.0.1:8737")
    assert server.phone_address() == "http://100.75.0.1:8737/"
    for other in (None, "", "127.0.0.1:8737", "localhost:8737", "a/b", "x@y"):
        server.came_to(other)
        assert server.phone_host == "100.75.0.1", other
    monkeypatch.setattr(rs, "local_addresses", lambda: ["10.0.0.2"])    # Tailscale is off now
    assert server.phone_address() == "http://10.0.0.2:8737/"
    server.came_to("olares:8737")                                       # a name (MagicDNS)
    assert server.phone_address() == "http://olares:8737/"
    monkeypatch.setattr(rs, "local_addresses", lambda: [])
    server.phone_host = ""
    assert server.phone_address() == ""


def test_only_the_right_code_sets_the_links_address(served):
    _, server, base = served
    for code, host in (("WRONG", ""), ("ABCD2345", "olares")):
        req = urllib.request.Request(base + "/api/state", headers={"X-Code": code, "Host": "olares:8737"})
        try:
            urllib.request.urlopen(req, timeout=10).read()
        except urllib.error.HTTPError as e:
            assert e.code == 401
        assert server.phone_host == host


def test_a_report_link_without_the_cookie_asks_for_the_code(served):
    _, _, base = served
    status, headers, body = get(base + "/report")
    assert status == 401 and b'id="code"' in body and "script-src" in headers["Content-Security-Policy"]
    assert headers["X-Frame-Options"] == "DENY"


def test_the_phones_address_is_kept_for_the_next_start(tmp_path):
    from app.ui.remote_control import RemoteControl
    window = SimpleNamespace(frame_panel=SimpleNamespace(data_dir=tmp_path))
    control = RemoteControl.__new__(RemoteControl)
    control.window, control.api, control.server = window, FakeApi(), None
    control.server_class = lambda api, local_only, port: rs.RemoteServer(api, local_only=True, port=0)
    assert control.start(False, 8737)[0]
    control.server.came_to("100.75.0.1:8737")
    control.stop()
    assert control.settings()["phone"] == "100.75.0.1" and control.settings()["port"] == 8737
    assert control.start(False, 8737)[0] and control.server.phone_host == "100.75.0.1"
    control.stop()


def test_only_tests_that_need_nobody_are_offered():
    from app.ui.remote_control import remote_entries, remote_listing
    lic = SimpleNamespace(license=("vray", "V-Ray", str), license_ok=lambda: False)
    accepted = SimpleNamespace(license=("vray", "V-Ray", str), license_ok=lambda: True)
    entries = [_entry("sevenzip_benchmark"), _entry("vray_benchmark", ref=lic), _entry("vray_gpu", ref=accepted),
               _entry("llama_benchy", ref=SimpleNamespace(configure=lambda s: None), group="ai"),
               _entry("llama_benchy_gemma4_12b", ref=SimpleNamespace(configure=None, asks_settings=False),
                      group="ai"),
               _entry("geekbench_6", source="library"), _entry("steam_game", source="steam", group="game")]
    ids = [e.id for e in remote_entries(entries, "linux") if e.can_run()]
    assert set(ids) == {"llama_benchy", "sevenzip_benchmark", "vray_gpu", "llama_benchy_gemma4_12b"}
    admin = [_entry("passmark_cpu", ref=SimpleNamespace(needs_admin=True)),
             _entry("cyberpunk", ref=SimpleNamespace(script={"steam_app": 1091500}), group="game")]
    assert [e.id for e in remote_entries(admin, "linux")] == ["passmark_cpu", "cyberpunk"]
    # on Windows they can start too (the owner asked for every test, games too), with a warning about the prompt
    listing = {e.id: (why, warning) for e, why, warning in remote_listing(admin, "win32")}
    assert listing["passmark_cpu"][0] == "" and "administrator" in listing["passmark_cpu"][1]
    assert listing["cyberpunk"][0] == "" and "game" in listing["cyberpunk"][1].lower()
    # tests run by hand (typed score, a game played) are not shown on the phone at all (owner, 2026-10-21); the
    # others are listed, and the ones that cannot start from there say why
    shown = {e.id: why for e, why, _ in remote_listing(entries + [_entry("blender", state="missing")], "linux")}
    assert set(shown) == {e.id for e in entries} - {"geekbench_6", "steam_game"} | {"blender"}
    assert "license" in shown["vray_benchmark"]
    assert shown["llama_benchy"] == "" and "Not ready" in shown["blender"]      # its settings: chosen on the page


def _window(tmp_path, entries, running=False):
    status = SimpleNamespace(text=lambda: "", setText=lambda t: None)
    lhm = SimpleNamespace(platform_name="linux", declined=False, running=lambda: False, busy=lambda: False)
    panel = SimpleNamespace(is_running=lambda: running, lhm=lhm, status_label=status,
                            telemetry_box=SimpleNamespace(isChecked=lambda: True))
    return SimpleNamespace(automation_panel=panel, frame_panel=SimpleNamespace(is_running=lambda: False,
                                                                               data_dir=tmp_path),
                           tests_page=SimpleNamespace(busy=False, entries=entries), status_label=status)


def test_a_remote_start_asks_nothing_at_the_pc(tmp_path):
    from app.ui.remote_control import remote_start
    seen = {}

    def launch(window, entries, choice, confirm=None, tools_ready=False):
        seen.update(ids=[e.id for e in entries], choice=choice, answer=confirm("Run automated benchmarks?"),
                    tools_ready=tools_ready)
        return True
    w = _window(tmp_path, [_entry("sevenzip_benchmark"), _entry("geekbench_6", source="library")])
    ok, text = remote_start(w, ["sevenzip_benchmark"], 2, 0, 10, launch=launch)
    assert ok and "Started 1 test(s), 2 measured run(s)" in text
    assert seen["ids"] == ["sevenzip_benchmark"] and seen["answer"] is True and not seen["tools_ready"]
    assert (seen["choice"].repetitions, seen["choice"].warmup_runs, seen["choice"].cooldown_seconds) == (2, 0, 10)
    ok, text = remote_start(w, ["geekbench_6"], 2, 0, 10, launch=launch)
    assert not ok and "cannot start from here" in text
    ok, text = remote_start(_window(tmp_path, [_entry("sevenzip_benchmark")], running=True), ["sevenzip_benchmark"],
                            1, 0, 0, launch=launch)
    assert not ok and "already going on" in text


def test_without_sensor_tool_running_the_run_goes_on_without_it(tmp_path):
    from app.ui.remote_control import remote_start
    seen = {}
    w = _window(tmp_path, [_entry("sevenzip_benchmark")])
    w.automation_panel.lhm.platform_name = "win32"
    ok, text = remote_start(w, ["sevenzip_benchmark"], 1, 0, 0,
                            launch=lambda *a, **k: seen.update(k) or True)
    assert ok and seen["tools_ready"] is True and "Without CPU temperature" in text


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication(sys.argv)


def test_answers_are_made_on_the_qt_thread(qapp):
    from PySide6.QtCore import QCoreApplication, QThread
    from app.ui.remote_control import MainThread
    main = MainThread()
    out = {}

    def worker():
        out["same"] = main.run(lambda: QThread.currentThread() is main.thread())
        try:
            main.run(lambda: 1 / 0)
        except ZeroDivisionError:
            out["error"] = True
    t = threading.Thread(target=worker)
    t.start()
    end = time.monotonic() + 10
    while t.is_alive() and time.monotonic() < end:
        QCoreApplication.processEvents()
        time.sleep(0.01)
    assert out == {"same": True, "error": True}


def test_the_switch_window_shows_a_new_code(tmp_path, qapp, monkeypatch):
    from app.ui import folder_check
    looked = []
    # its folders, while the owner is at the PC; a main window left by another test may look at its own meanwhile
    monkeypatch.setattr(folder_check, "look", lambda w, now: looked.append(w) if w is window else None)
    from app.ui.remote_control import RemoteControl, RemoteDialog
    window = SimpleNamespace(frame_panel=SimpleNamespace(data_dir=tmp_path),
                             automation_panel=SimpleNamespace(output_root=str(tmp_path / "runs")),
                             status_label=SimpleNamespace(setText=lambda t: None))
    control = RemoteControl.__new__(RemoteControl)
    control.window, control.api, control.server = window, FakeApi(), None
    control.server_class = lambda api, local_only, port: rs.RemoteServer(api, local_only=True, port=0)
    d = RemoteDialog(control)
    assert not control.running() and d.code.text() == "" and d.card.isHidden()
    assert not d.switch.isChecked() and "OFF" in d.switch.text() and d.pill.text() == "OFF"
    assert d.reports.text() == str(tmp_path / "reports")
    assert d.toggle() and d.code.text() == control.server.code and "127.0.0.1" in d.address.text()
    assert d.switch.isChecked() and "ON" in d.switch.text() and d.pill.text() == "ON" and not d.card.isHidden()
    d.layout().activate()
    needed = d.layout().totalMinimumSize()
    assert d.minimumHeight() >= needed.height() > 0 and d.minimumWidth() >= 500   # never squashed (Wayland)
    first = control.server.code
    assert not d.toggle() and d.code.text() == ""
    assert d.toggle() and control.server.code != first and looked == [window, window]
    control.stop()
    saved = json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))["remote_start"]
    assert set(saved) == {"port", "local_only", "phone"}            # the server's "on" is never stored


def test_switching_remote_on_starts_the_cpu_sensors_while_somebody_is_at_the_pc(tmp_path):
    # owner 2026-12-26: runs started from the phone had no CPU temperature or power
    from app.ui.remote_control import RemoteControl, remote_start
    asked, telemetry = [], [True]
    lhm = SimpleNamespace(ensure=lambda done: asked.append(control.running()), busy=lambda: True, declined=True)
    window = SimpleNamespace(frame_panel=SimpleNamespace(data_dir=tmp_path, is_running=lambda: False),
                             tests_page=SimpleNamespace(busy=False, entries=[]),
                             automation_panel=SimpleNamespace(
                                 lhm=lhm, is_running=lambda: False,
                                 telemetry_box=SimpleNamespace(isChecked=lambda: telemetry[0])))
    control = RemoteControl.__new__(RemoteControl)
    control.window, control.api, control.server = window, FakeApi(), None
    control.server_class = lambda api, local_only, port: rs.RemoteServer(api, local_only=True, port=0)
    try:
        assert control.start(True, 8765)[0] and asked == [True] and not lhm.declined
        ok, text = remote_start(window, ["sevenzip_benchmark"], 1, 0, 0)     # the question is still open at the PC
        assert not ok and "CPU sensors ready" in text
        telemetry[0] = False                    # readings switched off: nothing to ask
        assert control.start(True, 8765)[0] and asked == [True]
    finally:
        control.stop()


def test_a_refused_sensor_question_is_said_on_the_phone(tmp_path):
    from app.ui.remote_control import remote_start
    w = _window(tmp_path, [_entry("sevenzip_benchmark")])
    w.automation_panel.lhm.platform_name, w.automation_panel.lhm.declined = "win32", True
    ok, text = remote_start(w, ["sevenzip_benchmark"], 1, 0, 0, launch=lambda *a, **k: True)
    assert ok and "Without CPU temperature" in text


def test_the_reports_folder_is_asked_once(tmp_path, monkeypatch):
    from app.ui import reports_folder
    texts = []
    window = SimpleNamespace(frame_panel=SimpleNamespace(data_dir=tmp_path),
                             automation_panel=SimpleNamespace(output_root=str(tmp_path / "runs")),
                             status_label=SimpleNamespace(setText=texts.append))
    asked = []
    answer = [""]
    monkeypatch.setattr(reports_folder, "pick", lambda parent, title, start: asked.append(start) or answer[0])
    assert reports_folder.folder(window) == tmp_path / "reports"           # nothing picked yet: the data folder
    assert reports_folder.choose(window) == tmp_path / "reports" and len(asked) == 1
    assert reports_folder.saved_folder(window) is None                    # cancelled: asked again next time
    answer[0] = str(tmp_path / "My reports")
    assert reports_folder.choose(window) == tmp_path / "My reports" and len(asked) == 2
    assert (tmp_path / "My reports").is_dir() and "My reports" in texts[-1]
    assert reports_folder.choose(window) == tmp_path / "My reports" and len(asked) == 2   # never asked again
    assert reports_folder.folder(window) == tmp_path / "My reports"
    answer[0] = ""
    assert reports_folder.choose(window, always=True) == tmp_path / "My reports" and len(asked) == 3
    # owner 2026-12-12: the picked folder is on a share that is not mounted: the data folder until it is back
    import shutil
    shutil.rmtree(tmp_path / "My reports")
    from app.paths import save_setting
    save_setting(tmp_path, reports_folder.SETTINGS_KEY, str(tmp_path / "share" / "Reports"))
    assert reports_folder.saved_folder(window, check=True) is None and reports_folder.folder(window) == tmp_path / "reports"
    assert reports_folder.saved_folder(window) == tmp_path / "share" / "Reports"     # shown as picked, no disk look


def test_the_page_follows_each_test_of_the_plan():
    from app.ui.remote_control import plan_tests

    def item(wid, name, runs, warmups):
        return SimpleNamespace(workload=SimpleNamespace(id=wid, display_name=name), repetitions=runs,
                               warmup_runs=warmups)
    plan = [item("sevenzip_benchmark", "7-Zip", 3, 1), item("blender_cpu", "Blender CPU", 2, 0),
            item("ycruncher", "y-cruncher", 1, 0)]
    rows = [{"benchmark_name": "sevenzip_benchmark", "is_warmup": 1, "score": 170000.0, "status": "completed"},
            {"benchmark_name": "sevenzip_benchmark", "is_warmup": 0, "score": 173304.0, "status": "completed",
             "unit": "MIPS"},
            {"benchmark_name": "sevenzip_benchmark", "is_warmup": 0, "score": 172726.0, "status": "completed",
             "unit": "MIPS"},
            {"benchmark_name": "sevenzip_benchmark", "is_warmup": 0, "score": None, "status": "failed"}]
    panel = SimpleNamespace(worker=SimpleNamespace(runner=SimpleNamespace(plan=plan, session_id=24)),
                            last_session_id=24, step=(4, 6, "Blender CPU: run 1"))
    db = SimpleNamespace(get_session=lambda sid: {"results": rows} if sid == 24 else None)
    tests = plan_tests(panel, db, True)
    assert [t["state"] for t in tests] == ["done", "running", "waiting"]
    first = tests[0]
    assert (first["runs"], first["planned"], first["failed"], first["unit"]) == (3, 3, 1, "MIPS")
    assert first["scores"] == ["173,304", "172,726"] and first["average"] == "173,015"
    assert [t["state"] for t in plan_tests(panel, db, False)] == ["done", "not run", "not run"]
    # a skipped test says so, not "running" (owner, 2026-10-21)
    rows.append({"benchmark_name": "blender_cpu", "is_warmup": 1, "score": None, "status": "skipped",   # in its warm-up
                 "note": "Skipped by the user before any result"})
    panel.step = (5, 5, "y-cruncher: run 1")
    assert [t["state"] for t in plan_tests(panel, db, True)] == ["done", "skipped", "running"]
    assert [t["state"] for t in plan_tests(panel, db, False)] == ["done", "skipped", "not run"]
    panel.last_session_id = 25                           # another session since: nothing to show
    assert plan_tests(panel, db, False) == []


def test_reports_are_listed_and_only_those_can_be_read(tmp_path, qapp):
    import os
    from app.ui.remote_control import MainThread, RemoteApi
    folder = tmp_path / "reports"
    folder.mkdir()
    (folder / "session_1_a.html").write_text("<p>one</p>", encoding="utf-8")
    (folder / "session_2_b.html").write_text("<p>two</p>", encoding="utf-8")
    old = time.time() - 100
    os.utime(folder / "session_1_a.html", (old, old))
    (tmp_path / "secret.html").write_text("no", encoding="utf-8")
    window = SimpleNamespace(frame_panel=SimpleNamespace(data_dir=tmp_path), last_report_path=None,
                             automation_panel=SimpleNamespace(output_root=str(tmp_path / "runs")))
    api = RemoteApi(window, MainThread())
    assert [r["name"] for r in api.reports()] == ["session_2_b.html", "session_1_a.html"]
    assert api.report() == "<p>two</p>"                  # nothing written since the app started: the newest
    assert api.report("session_1_a.html") == "<p>one</p>"
    for bad in ("../secret.html", "..\\secret.html", "secret.html", "session_3.html", "x.txt"):
        assert api.report(bad) is None, bad
    window.last_report_path = folder / "session_1_a.html"
    assert api.report() == "<p>one</p>"
    run = folder / "2026-12-03_00-28-11"                 # a run's folder: every report in it opens, not only the
    run.mkdir()                                          # newest listed (its Summary links to all of them)
    for i in range(20):
        (run / f"test {i}_2026-12-03_00-28-11.html").write_text(f"<p>{i}</p>", encoding="utf-8")
    assert api.report("2026-12-03_00-28-11/test 0_2026-12-03_00-28-11.html") == "<p>0</p>"
    assert api.report("2026-12-03_00-28-11/../../secret.html") is None


def test_install_and_license_only_where_the_app_offers_them():
    tests = [{"id": "vray_benchmark", "install": False, "license": True},
             {"id": "ycruncher_pi_1b", "install": True, "license": False}]
    assert rs.check_action({"id": "vray_benchmark", "what": "license"}, tests) == ("vray_benchmark", "license")
    assert rs.check_action({"id": "ycruncher_pi_1b", "what": "install"}, tests) == ("ycruncher_pi_1b", "install")
    for bad in ({"id": "vray_benchmark", "what": "install"}, {"id": "nope", "what": "license"},
                {"id": "ycruncher_pi_1b", "what": "run"}, {"id": 5, "what": "install"}, ["x"]):
        assert rs.check_action(bad, tests)[0] is None, bad


def test_the_page_asks_and_installs_through_the_server(served):
    api, server, base = served
    seen = []
    api.info = lambda: {"tests": [{"id": "ycruncher_pi_1b", "install": True, "license": False}]}
    api.question = lambda tid, what: seen.append(("q", tid, what)) or (True, "Download 47 MB from numberworld.org?")
    api.act = lambda tid, what: seen.append(("a", tid, what)) or (True, "Installing")
    req = {"id": "ycruncher_pi_1b", "what": "install"}
    assert call(base + "/api/question", body=req)[0] == 401 and not seen
    status, _, body = call(base + "/api/question", "ABCD2345", req)
    assert status == 200 and b"numberworld" in body
    assert call(base + "/api/act", "ABCD2345", {**req, "what": "license"})[0] == 400
    assert call(base + "/api/act", "ABCD2345", req)[0] == 200
    assert seen == [("q", "ycruncher_pi_1b", "install"), ("a", "ycruncher_pi_1b", "install")]


def test_the_phones_question_comes_in_two_parts(served):
    from app.short_text import with_details
    api, server, base = served
    api.info = lambda: {"tests": [{"id": "ycruncher_pi_1b", "install": True, "license": False}]}
    api.question = lambda tid, what: (True, with_details("Install it?", "SHA-256 abc"))
    status, _, body = call(base + "/api/question", "ABCD2345", {"id": "ycruncher_pi_1b", "what": "install"})
    answer = json.loads(body)
    assert status == 200 and (answer["text"], answer["details"]) == ("Install it?", "SHA-256 abc")


def test_a_license_is_read_and_accepted_from_the_page(qapp):
    from app.ui.remote_control import MainThread, RemoteApi
    accepted = []
    ref = SimpleNamespace(license=("vray", "V-Ray Benchmark", lambda: "Read https://www.chaos.com/eula first."),
                          license_ok=lambda: bool(accepted), accept_license=lambda: accepted.append(1))
    e = _entry("vray_benchmark", ref=ref)
    window = SimpleNamespace(tests_page=SimpleNamespace(entries=[e], host=None))
    api = RemoteApi(window, MainThread())
    assert api.question("vray_benchmark", "license") == (True, "Read https://www.chaos.com/eula first.")
    assert api.act("vray_benchmark", "license") == (True, "V-Ray Benchmark: license accepted.") and accepted
    assert api.question("vray_benchmark", "license")[0] is False         # nothing left to accept
    assert api.question("nope", "license")[0] is False


def test_the_list_says_what_each_report_is_about_and_the_newest_is_known(tmp_path, qapp):
    from app.ui.remote_control import MainThread, RemoteApi, report_title
    folder = tmp_path / "reports"
    folder.mkdir()
    (folder / "session_12_a.html").write_text("<html><head><title>Benchmark report: PassMark CPU Mark - Automated "
                                              "2026-10-19 21&#58;27</title></head></html>", encoding="utf-8")
    (folder / "session_3_b.html").write_text("<p>no title</p>", encoding="utf-8")
    assert report_title(folder / "session_12_a.html") == "PassMark CPU Mark - Automated 2026-10-19 21:27"
    assert report_title(folder / "missing.html") == ""
    window = SimpleNamespace(frame_panel=SimpleNamespace(data_dir=tmp_path), last_report_path=None,
                             automation_panel=SimpleNamespace(output_root=str(tmp_path / "runs")))
    titles = {r["name"]: r["title"] for r in RemoteApi(window, MainThread()).reports()}
    assert titles == {"session_12_a.html": "PassMark CPU Mark - Automated 2026-10-19 21:27", "session_3_b.html": ""}


def test_the_tests_key_changes_when_a_test_is_installed_or_its_license_accepted():
    from app.ui.remote_control import tests_key
    accepted = []
    ref = SimpleNamespace(license=("vray", "V-Ray", str), license_ok=lambda: bool(accepted))
    before = tests_key([_entry("vray_benchmark", ref=ref), _entry("blender", state="missing")])
    assert before == tests_key([_entry("vray_benchmark", ref=ref), _entry("blender", state="missing")])
    assert before != tests_key([_entry("vray_benchmark", ref=ref), _entry("blender")])
    accepted.append(1)
    assert before != tests_key([_entry("vray_benchmark", ref=ref), _entry("blender", state="missing")])


def test_the_page_keeps_install_buttons_out_of_the_grey_and_follows_the_newest_report():
    from app.remote.page import PAGE
    assert "item.append(actButton(" in PAGE and "txt.append(actButton(" not in PAGE
    assert "s.newest_report" in PAGE and "s.tests_key" in PAGE and '"?t=" + Date.now()' in PAGE
    assert 'id="reportReload"' in PAGE
    assert "reportToggle" in PAGE and "pcbm-report" in PAGE        # the report opens and closes on the phone
    # several tests: each finished test's report shows while the run goes on (owner, 2026-10-21)
    assert "(s.running ? s.newest_report : (s.report_name || s.newest_report))" in PAGE
    assert "newest && !s.running" not in PAGE
    # owner, 2026-10-22: while a test, an install or a scan goes on, every choice is greyed out until it ends
    assert "freeze(!!(s.running || s.scanning));" in PAGE and 'id="busyNote"' in PAGE
    assert '#tests button.act:not(.qn), #installMany, #all, #none' in PAGE and "freeze(frozen);" in PAGE
    # during an install, Install stays for downloads that can wait in line (owner, 2026-10-22)
    assert 'if (what === "install" && t.queueable) b.dataset.queue = t.id;' in PAGE
    assert '"Skip (in line " + n + ")"' in PAGE and "skipInLine(t)" in PAGE and "queueOpen = !!s.queue_open" in PAGE
    assert 'b.textContent = "Installed"' in PAGE and "installedNow = s.installed || []" in PAGE
    assert '$("skip").textContent = "Skip this " + skipWhat;' in PAGE and "Skip the download going on?" in PAGE


def test_a_download_moves_the_bar():
    from app.ui.tests_page import RunState, progress_percent
    assert progress_percent(RunState(True, 0, None, "Downloading V-Ray: 300 of 1,200 MB", share=0.25)) == 25
    assert progress_percent(RunState(True, 0, None, "Installing...")) is None          # no known part: moving bar
    assert progress_percent(RunState(True, 1, 4, "", fraction=0.5)) == 38                # runs keep their own count


def test_the_remote_button_says_admin_is_needed_for_every_test():
    from app.ui import remote_control as rc
    assert rc.admin_notice("linux") is None and rc.admin_notice("win32", elevated=True) is None
    text = rc.admin_notice("win32", elevated=False)
    assert "administrator" in text and "every test" in text and "PassMark" in text
    shown, restarted = [], []
    assert rc.admin_first(None, choose=lambda t: shown.append(t) or False, restart=lambda: restarted.append(1),
                          notice=lambda: text) is False                 # Continue: the remote window opens
    assert shown == [text] and restarted == []
    assert rc.admin_first(None, choose=lambda t: True, restart=lambda: True, notice=lambda: text) is True
    assert rc.admin_first(None, choose=lambda t: 1 / 0, notice=lambda: None) is False   # admin: no notice


def test_stress_length_from_the_page_or_ten_minutes_in_a_run_of_several(tmp_path):
    """Owner, 2026-10-20: a run of several tests whose stress length was not chosen runs 10 minutes (the real run
    used 1 minute, the last length chosen, too short to judge)."""
    from app.remote import server as rsrv
    from app.ui.remote_control import remote_start
    from app.stress.workload import DEFAULT_MINUTES
    good = {"ids": ["a"], "repetitions": 3, "warmup_runs": 1, "cooldown_seconds": 0}
    assert "stress_minutes" not in rsrv.check_start(good, ["a"])[0]
    assert rsrv.check_start(dict(good, stress_minutes=20), ["a"])[0]["stress_minutes"] == 20
    assert rsrv.check_start(dict(good, stress_minutes=0), ["a"])[0] is None
    seen = []
    launch = lambda window, entries, choice, **k: seen.append(choice.stress_minutes) or True
    (tmp_path / "settings.json").write_text('{"stress_minutes": 1}', encoding="utf-8")
    both = [_entry("stress_cpu"), _entry("sevenzip_benchmark")]
    remote_start(_window(tmp_path, both), ["stress_cpu", "sevenzip_benchmark"], 1, 0, 0, launch=launch)
    remote_start(_window(tmp_path, both), ["stress_cpu", "sevenzip_benchmark"], 1, 0, 0, launch=launch,
                 stress_minutes=30)
    assert seen == [DEFAULT_MINUTES, 30] and DEFAULT_MINUTES == 10


def test_the_games_section_sends_a_preset_per_game():
    """Owner, 2026-10-20: games have their own section on the page with the preset chosen there."""
    from app.games import presets
    req = {"ids": ["cp", "rdr2"], "repetitions": 3, "warmup_runs": 0, "cooldown_seconds": 30,
           "game_presets": {"cp": {"mode": "upscaling_fg", "upscaler": "dlss", "frame_gen": "x2", "quality": "high",
                                   "resolution": "2560x1440", "ray_tracing": "on"},
                            "rdr2": {"mode": "raw", "upscaler": "dlss", "frame_gen": "x2", "quality": "ultra",
                                     "resolution": "1920x1080", "ray_tracing": "off"}}}
    out, why = rs.check_start(req, ["cp", "rdr2"])
    assert why == "" and out["game_presets"]["cp"] == presets.GamePreset(
        "2560x1440", "dlss", "on", "high", "x2").to_dict()
    assert out["game_presets"]["rdr2"]["upscaler"] == "off" and out["game_presets"]["rdr2"]["frame_gen"] == "off"
    assert rs.check_start(dict(req, game_presets={"other": {}}), ["cp", "rdr2"])[0] is None
    bad = dict(req, game_presets={"cp": {"mode": "upscaling", "upscaler": "nope"}})
    assert rs.check_start(bad, ["cp", "rdr2"]) == (None, "a game preset is not valid")
    choices = presets.page_choices("AMD Radeon RX 7900 XTX")
    assert [u[0] for u in choices["upscalers"]] == ["fsr", "xess"] and choices["frame_gens"]["xess"] == []
    from app.remote.page import PAGE
    assert 'id="secGames"' in PAGE and "game_presets" in PAGE and "Upscaling" in PAGE


def test_games_and_tests_are_not_started_together(monkeypatch):
    from types import SimpleNamespace
    from app.ui import remote_control as rc
    game = _entry("steam_1", group="game")
    test = _entry("sevenzip_benchmark")
    page = SimpleNamespace(entries=[game, test], busy=False)
    panel = SimpleNamespace(is_running=lambda: False, lhm=SimpleNamespace(busy=lambda: False))
    window = SimpleNamespace(automation_panel=panel, tests_page=page,
                             frame_panel=SimpleNamespace(is_running=lambda: False, data_dir=None))
    monkeypatch.setattr(rc, "remote_entries", lambda entries, platform=None: entries)
    ok, text = rc.remote_start(window, ["steam_1", "sevenzip_benchmark"], 1, 0, 0)
    assert not ok and "do not run together" in text


def test_nothing_starts_from_the_phone_while_the_pc_scans(tmp_path):
    """Owner, 2026-10-20: no test starts while the app scans the PC for tests."""
    from app.ui.remote_control import remote_start
    w = _window(tmp_path, [_entry("sevenzip_benchmark")])
    w.tests_page.scanning = True
    ok, text = remote_start(w, ["sevenzip_benchmark"], 1, 0, 0, launch=lambda *a, **k: True)
    assert not ok and "scanning" in text
    from app.remote.page import PAGE as html
    assert "s.running || !!s.scanning" in html


def test_wsl_loopback_addresses_are_not_offered_and_wsl_explains_why_the_phone_cannot_reach_it(monkeypatch):
    import socket
    from types import SimpleNamespace

    import psutil

    from app.remote import server
    a = lambda ip: SimpleNamespace(family=socket.AF_INET, address=ip)
    monkeypatch.setattr(psutil, "net_if_addrs", lambda: {"lo": [a("127.0.0.1"), a("10.255.255.254")],
                                                          "eth0": [a("172.24.101.72")]})
    assert server.local_addresses() == ["172.24.101.72"]
    note = server.wsl_note(["http://172.24.101.72:8765/"], wsl=True)
    assert "WSL" in note and "Tailscale" in note and "mirrored" in note
    assert server.wsl_note(["http://172.24.101.72:8765/", "http://100.84.145.56:8765/"], wsl=True) == ""
    assert server.wsl_note(["http://192.168.1.5:8765/"], wsl=False) == ""


def test_shut_down_after_the_run_from_the_page(tmp_path, monkeypatch):
    """Owner, 2026-10-21: the shutdown box on the remote page too; refused where the PC does not offer it (WSL)."""
    from app.remote import server as rs
    from app.ui import shutdown_after
    from app.ui.remote_control import remote_start
    good = {"ids": ["a"], "repetitions": 1, "warmup_runs": 0, "cooldown_seconds": 0}
    assert "shutdown_after" not in rs.check_start(good, ["a"])[0]
    assert rs.check_start(dict(good, shutdown_after=True), ["a"])[0]["shutdown_after"] is True
    assert rs.check_start(dict(good, shutdown_after="yes"), ["a"])[0] is None
    seen = []

    def launch(window, entries, choice, confirm=None, tools_ready=False):
        seen.append(choice.shutdown_after)
        return True
    monkeypatch.setattr(shutdown_after, "why_not_offered", lambda *a, **k: None)
    w = _window(tmp_path, [_entry("sevenzip_benchmark")])
    ok, text = remote_start(w, ["sevenzip_benchmark"], 1, 0, 0, launch=launch, shutdown_after=True)
    assert ok and "shuts down when the run ends" in text
    ok, text = remote_start(w, ["sevenzip_benchmark"], 1, 0, 0, launch=launch)
    assert ok and "shuts down" not in text
    monkeypatch.setattr(shutdown_after, "why_not_offered", lambda *a, **k: "not offered in WSL")
    ok, text = remote_start(w, ["sevenzip_benchmark"], 1, 0, 0, launch=launch, shutdown_after=True)
    assert seen == [True, False, False] and "shuts down" not in text


def test_install_several_only_tests_the_page_offers_to_install():
    tests = [{"id": "a", "install": True}, {"id": "b", "install": True}, {"id": "c", "install": False}]
    assert rs.check_action({"what": "install_many", "ids": ["a", "b", "a"]}, tests) == (["a", "b"], "install_many")
    for bad in ({"what": "install_many", "ids": ["a", "c"]}, {"what": "install_many", "ids": []},
                {"what": "install_many", "ids": "a"}, {"what": "install_many", "ids": [5]}):
        assert rs.check_action(bad, tests)[0] is None, bad


def test_install_several_from_the_page_shows_the_list_then_installs_with_no_window_at_the_pc(qapp, monkeypatch):
    from app.ui import run_all
    from app.ui.remote_control import MainThread, RemoteApi
    started = []
    a, b = _entry("fio", state="missing"), _entry("sevenzip_benchmark", state="missing")
    flow = SimpleNamespace(busy=lambda: False, start=lambda entries, **kw: started.append(([e.id for e in entries],
                                                                                          kw)) or True)
    window = SimpleNamespace(tests_page=SimpleNamespace(entries=[a, b], host=None, busy=False),
                             automation_panel=SimpleNamespace(is_running=lambda: False),
                             install_flow=SimpleNamespace(busy=lambda: False), run_all_flow=flow)
    api = RemoteApi(window, MainThread())
    monkeypatch.setattr(RemoteApi, "_can_install", lambda self, e: True)
    item = run_all.Item(a, {"kind": "linux", "family": "debian", "package": "fio"})
    item.commands = [["pkexec", "apt-get", "install", "-y", "fio"]]
    monkeypatch.setattr(run_all, "collect", lambda entries, host: ([item], []))
    monkeypatch.setattr(run_all, "check_items", lambda items: items)
    ok, text = api.question(["fio", "sevenzip_benchmark"], "install_many")
    assert ok and "apt-get install -y fio" in text and "someone must type it at the PC" in text
    ok, text = api.act(["fio", "sevenzip_benchmark"], "install_many")
    assert ok and started == [(["fio", "sevenzip_benchmark"], {"install_only": True, "confirmed": True})]
    window.run_all_flow = SimpleNamespace(busy=lambda: True)
    assert api.act(["fio"], "install_many") == (False, "Something is going on at the PC; wait for it first.")


def test_a_silent_connection_is_closed(served, monkeypatch):
    """Security review (2026-10-21): a client that connects and sends nothing must not hold a thread forever."""
    import socket
    _, server, _ = served
    assert server.httpd.RequestHandlerClass.timeout == rs.REQUEST_TIMEOUT
    monkeypatch.setattr(server.httpd.RequestHandlerClass, "timeout", 0.5)
    with socket.create_connection(("127.0.0.1", server.port), timeout=10) as s:
        start = time.monotonic()
        assert s.recv(100) == b"" and time.monotonic() - start < 9     # the server hung up


def test_stop_on_the_phone_cancels_the_shutdown_countdown(monkeypatch):
    """Owner, 2026-10-21: after the run, during the 60 s countdown, the phone's button cancels the shutdown."""
    from app.ui import shutdown_after
    from app.ui.remote_control import RemoteApi
    stopped = []
    w = SimpleNamespace(tests_page=SimpleNamespace(busy=False, _stop=lambda: stopped.append("page")),
                        emergency_stop_all=lambda: stopped.append("all"))
    api = RemoteApi(w, SimpleNamespace(run=lambda fn: fn()))
    monkeypatch.setattr(shutdown_after, "cancel_pending", lambda: True)
    assert "stays on" in api.stop() and stopped == []
    monkeypatch.setattr(shutdown_after, "cancel_pending", lambda: False)
    assert api.stop() == "Nothing is running."


def test_the_page_shows_the_shutdown_countdown():
    from app.remote.page import PAGE
    assert 'id="shutdownNote"' in PAGE and "s.shutdown_left" in PAGE and "Cancel the shutdown" in PAGE


def test_install_from_the_phone_during_an_install_waits_in_line(monkeypatch):
    from app.ui.remote_control import MainThread, RemoteApi
    queued = []
    window = SimpleNamespace(tests_page=SimpleNamespace(entries=[_entry("model_b", state="missing")], host=None,
                                                        busy=True),
                             automation_panel=SimpleNamespace(is_running=lambda: False),
                             install_flow=SimpleNamespace(busy=lambda: True), run_all_flow=SimpleNamespace(busy=lambda: False),
                             install_queue_open=lambda e=None: True, queued_installs=lambda: [],
                             queue_install=lambda e, remote=False: queued.append((e.id, remote)) or (True, "in line (1)"),
                             dequeue_install=lambda e: queued.remove((e.id, True)) or (True, "taken out"))
    api = RemoteApi(window, MainThread())
    monkeypatch.setattr(RemoteApi, "_can_install", lambda self, e: True)
    assert api.act("model_b", "install") == (True, "in line (1)") and queued == [("model_b", True)]
    window.queued_installs = lambda: [i for i, _ in queued]   # "Skip (in line 1)" on the phone (owner, 2026-11-19)
    assert api.act("model_b", "install") == (True, "taken out") and queued == []
    window.queued_installs = lambda: []
    window.install_queue_open = lambda e=None: False          # a test run, or an installer that needs a prompt
    assert api.act("model_b", "install") == (False, "Something is going on at the PC; wait for it first.")


def test_the_phone_dot_blinks_green_and_turns_red_when_a_test_failed():
    # owner, 2026-10-22: at a glance, during the run, which test passed and which failed
    from app.remote.page import PAGE
    from app.ui.remote_control import plan_tests
    assert ".dot.running { background:var(--accent); animation:blink" in PAGE
    plan = [SimpleNamespace(workload=SimpleNamespace(id="a", display_name="A"), repetitions=1, warmup_runs=0),
            SimpleNamespace(workload=SimpleNamespace(id="b", display_name="B"), repetitions=1, warmup_runs=0)]
    rows = [{"benchmark_name": "a", "is_warmup": 0, "score": None, "status": "failed"}]
    panel = SimpleNamespace(worker=SimpleNamespace(runner=SimpleNamespace(plan=plan, session_id=3)),
                            last_session_id=3, step=(1, 2, "B: run 1"))
    db = SimpleNamespace(get_session=lambda sid: {"results": rows})
    assert [t["state"] for t in plan_tests(panel, db, True)] == ["failed", "running"]


def test_queue_next_skip_in_line_and_the_shutdown_box_from_the_page(served):
    """Owner, 2026-10-24: the phone does what the Tests screen does during a run."""
    api, server, base = served
    seen = []
    api.queue = lambda tid: seen.append(("queue", tid)) or (True, "Queued")
    api.unqueue = lambda tid: seen.append(("unqueue", tid)) or (False, "not in this run")
    api.set_shutdown = lambda on: seen.append(("off", on)) or (True, "ok")
    status, _, body = call(base + "/api/queue", "ABCD2345", {"id": "sevenzip_benchmark"})
    assert status == 200 and json.loads(body)["text"] == "Queued"
    assert call(base + "/api/unqueue", "ABCD2345", {"id": "x"})[0] == 409
    assert call(base + "/api/shutdown", "ABCD2345", {"on": True})[0] == 200
    assert call(base + "/api/shutdown", "ABCD2345", {"on": "yes"})[0] == 400
    assert call(base + "/api/queue", "ABCD2345", {"id": 5})[0] == 400
    assert call(base + "/api/queue", None, {"id": "x"})[0] == 401
    assert seen == [("queue", "sevenzip_benchmark"), ("unqueue", "x"), ("off", True)]
    page = call(base + "/")[2].decode()
    assert "Queue next" in page and "/api/unqueue" in page and "/api/shutdown" in page


def test_the_page_shows_tests_queued_skipped_and_in_line():
    from app.ui.remote_control import plan_tests
    from app.ui.run_tests import Waiting

    def item(wid, runs=1):
        return SimpleNamespace(workload=SimpleNamespace(id=wid, display_name=wid), repetitions=runs, warmup_runs=0)
    runner = SimpleNamespace(plan=[item("a"), item("b"), item("c")], _queued=[item("d")], dropped={"c"},
                             session_id=1)
    panel = SimpleNamespace(worker=SimpleNamespace(runner=runner), last_session_id=1, step=(1, 3, "a: run 1"))
    db = SimpleNamespace(get_session=lambda sid: {"results": []})
    line = [Waiting(SimpleNamespace(id="g", name="Game"), SimpleNamespace(settings_name="Low"))]
    tests = plan_tests(panel, db, True, line)
    assert tests[-1]["name"] == "Game (Low)"            # one game twice in line: told apart by its settings
    assert [(t["id"], t["state"], t["can_unqueue"]) for t in tests] == [
        ("a", "running", False), ("b", "waiting", True), ("c", "skipped", False), ("d", "waiting", True),
        ("g", "queued", True)]
    panel.is_running = lambda: False                    # a game of the line runs now, the plan is over
    assert [t["state"] for t in plan_tests(panel, db, True, line)][:2] == ["not run", "not run"]


def test_the_phone_queues_only_what_needs_nobody_at_the_pc(qapp, monkeypatch):
    from app.ui import shutdown_after
    from app.ui.remote_control import RemoteApi
    from app.ui.tests_page import RunState, TestsPage
    monkeypatch.setattr(shutdown_after, "why_not_offered", lambda *a, **k: None)

    class AI:
        asks_settings = True

        def configure(self, settings):
            pass

    def entry(tid, source="workload", ref=None):
        return TestEntry(id=tid, name=tid, group="cpu", mode="automatic", state="installed", state_reason="",
                         compatible=True, compatibility_reason="", verified=True, official_url=None, source=source,
                         ref=ref)
    page = TestsPage()
    page.set_entries([entry("a"), entry("b"), entry("ai", ref=AI()), entry("g", source="steam"), entry("back", ref=AI())])
    page.can_add = lambda: True
    page.watch(lambda: RunState(True, 0, 2, "x", marks={"a": "running", "back": "skipped"}), lambda: None)
    page.refresh_progress()
    runner = SimpleNamespace(dropped={"back"})
    panel = SimpleNamespace(can_queue=lambda: True, worker=SimpleNamespace(runner=runner))
    window = SimpleNamespace(tests_page=page, automation_panel=panel)
    api = RemoteApi(window, SimpleNamespace(run=lambda fn, timeout=20.0: fn()))
    assert api._phone_queueable() == ["b", "back"]      # not running, no settings menu, not a game
    panel.can_queue = lambda: False                      # a game runs, or a resumed plan: nothing from the phone
    assert api._phone_queueable() == []
    assert api.set_shutdown(True)[0] and page.shutdown_box.isChecked()
    assert api.set_shutdown(False)[0] and not page.shutdown_box.isChecked()


def test_the_page_gets_each_games_own_lists_and_none_while_a_run_goes(monkeypatch):
    """Owner, 2026-10-29: the phone offers what the PC's run dialog offers (SOTTR's own presets, its DLSS modes)."""
    from app.games import shadow_tomb_raider as sotr
    from app.ui import remote_control as rc, run_tests
    reg = {"FullscreenWidth": 1920, "FullscreenHeight": 1080, "Fullscreen": 1, "ExclusiveFullscreen": 0, "DLSS": 3,
           "RayTracing": 0}
    game = _entry("steam_750920", source="steam", ref={"app_id": 750920, "name": "SOTTR"}, group="game")
    w = SimpleNamespace(tests_page=SimpleNamespace(entries=[game, _entry("sevenzip_benchmark")]),
                        frame_panel=SimpleNamespace(data_dir=None))
    monkeypatch.setattr(run_tests, "read_offered", lambda games, d: {"750920": (sotr.choices(reg, {}), None)})
    monkeypatch.setattr(run_tests, "running", lambda window: False)
    lists = rc.game_lists(w)
    assert list(lists) == ["steam_750920"] and lists["steam_750920"]["qualities"][0] == ["lowest", "Lowest"]
    monkeypatch.setattr(run_tests, "running", lambda window: True)
    assert rc.game_lists(w) == {}


def test_each_game_reaches_the_phone_with_its_own_last_settings_and_the_words_of_its_card(tmp_path, monkeypatch):
    """Owner 2026-12-26: the phone's games as the PC's cards: each game's own settings, 1080p, Upscaling Off / On, and
    no size beyond the screen's own."""
    from app.games import screen_modes
    from app.ui import remote_control as rc, run_tests
    (tmp_path / "settings.json").write_text(json.dumps({"game_presets": {
        "2369390": {"resolution": "1920x1080", "upscaler": "fsr", "ray_tracing": "on", "quality": "ultra",
                    "frame_gen": "off", "upscaler_mode": "performance"}}}), encoding="utf-8")
    games = [_entry(f"steam_{a}", source="steam", ref={"app_id": a, "name": n}, group="game")
             for a, n in ((2369390, "Far Cry 6"), (397540, "Borderlands 3"))]
    w = SimpleNamespace(tests_page=SimpleNamespace(entries=games, host=None), system_info={},
                        frame_panel=SimpleNamespace(data_dir=tmp_path),
                        selected_profile=lambda: SimpleNamespace(repetitions=3, warmup_runs=1, cooldown_seconds=0))
    monkeypatch.setattr(run_tests, "read_offered", lambda games, d: {})
    monkeypatch.setattr(run_tests, "running", lambda window: False)
    monkeypatch.setattr(screen_modes, "resolutions", lambda: None)
    monkeypatch.setattr(screen_modes, "main_screen", lambda: None)
    monkeypatch.setattr(screen_modes, "desktop_resolution", lambda: "1920x1080")
    monkeypatch.setattr(screen_modes, "beyond_screen", lambda r, main: r == "3840x2160")
    sent = rc.RemoteApi(w, SimpleNamespace(run=lambda fn: fn())).info()["games"]
    fc6, bl3 = sent["last_of"]["steam_2369390"], sent["last_of"]["steam_397540"]
    assert (fc6["mode"], fc6["upscaler"], fc6["quality"], fc6["ray_tracing"]) == ("upscaling", "fsr", "ultra", "on")
    assert (bl3["mode"], bl3["quality"], bl3["resolution"]) == ("raw", "high", "1920x1080")
    sizes = sent["per_game"]["steam_2369390"]["resolutions"]
    assert ["1920x1080", "1080p"] in sizes and "3840x2160" not in dict(sizes)
    assert set(dict(sizes)) <= set(run_tests.PresetBox.COMMON)
    assert ["raw", "Off"] in sent["modes"] and ["upscaling", "On"] in sent["modes"]


def test_steam_built_in_benchmarks_show_on_the_phone_and_start_in_line(tmp_path, monkeypatch):
    """Owner, 2026-11-13 (NucBox K10): the phone's Games showed only Cyberpunk, the one game run as a script."""
    from app.ui import remote_control as rc, run_tests
    bench = _entry("steam_397540", source="steam", ref={"app_id": 397540, "name": "BL3"}, group="game")
    played = _entry("steam_1", source="steam", ref={"app_id": 1, "name": "X"}, group="game", mode="assisted")
    assert [e.id for e, _, _ in rc.remote_listing([bench, played], platform="linux")] == ["steam_397540"]
    monkeypatch.setattr(run_tests, "save_preset", lambda *a, **k: [])
    monkeypatch.setattr(run_tests, "read_offered", lambda games, d: {})
    seen = []
    ok, _ = rc.remote_start(_window(tmp_path, [bench, played]), ["steam_397540"], 3, 1, 0,
                            launch=lambda window, p: seen.append(p) or True)
    assert ok and seen[0].others == [bench] and seen[0].automatic == [] and seen[0].confirmed   # no question at the PC


def test_a_windows_question_is_answered_from_the_page(served):
    """Owner, NucBox K10 2026-11-13: the Firewall's question over RDR2, answered from the phone (nobody at the PC)."""
    api, server, base = served
    seen = []
    api.answer_windows = lambda choice: seen.append(choice) or (choice == "Allow", "ok")
    status, _, body = call(base + "/api/windows", "ABCD2345", {"choice": "Allow"})
    assert status == 200 and json.loads(body)["ok"]
    assert call(base + "/api/windows", "ABCD2345", {"choice": "Cancel"})[0] == 409
    assert call(base + "/api/windows", "ABCD2345", {"choice": 5})[0] == 400
    assert call(base + "/api/windows", None, {"choice": "Allow"})[0] == 401
    assert seen == ["Allow", "Cancel"]
    page = call(base + "/")[2].decode()
    assert "showWindowsQuestion(s.windows_question)" in page and "/api/windows" in page


def test_check_again_for_the_folders_from_the_page(served):
    api, server, base = served
    seen = []
    api.check_folders = lambda: seen.append(1) or "Checking"
    assert call(base + "/api/folders", None, {})[0] == 401 and not seen
    assert call(base + "/api/folders", "ABCD2345", {})[0] == 200 and seen == [1]
    assert "showFolders(s.folders || [])" in call(base + "/")[2].decode()


def test_the_windows_question_reaches_the_page_and_only_its_buttons_answer_it():
    from app.frames import windows_prompt
    from app.ui.remote_control import RemoteApi
    api = RemoteApi(None, None)
    assert api.answer_windows("Allow")[0] is False              # no question on the screen
    windows_prompt.ask("Do you want to allow ...?", ["Allow", "Cancel"])
    try:
        assert api.answer_windows("Allow") == (True, "Allow: clicking it on the PC...")
        assert windows_prompt.take() == "Allow" and windows_prompt.take() is None
    finally:
        windows_prompt.clear()


def test_an_install_of_several_tests_takes_more_in_line_and_shows_each_ones_place():
    """Owner, 2026-11-17 (GEEKOM, phone): each one's place shows; 2026-11-19 (Fedora): it takes more in line too."""
    from types import SimpleNamespace
    from app.ui.main_window import MainWindow
    from app.ui.tests_page import TestsPage
    line = SimpleNamespace(queue_open=lambda: True, queued_ids=lambda: ["cinebench_2026", "handbrake_x264_1080p"])
    w = SimpleNamespace(automation_panel=SimpleNamespace(is_running=lambda: False),
                        install_flow=SimpleNamespace(queue_open=lambda: False), run_all_flow=line)
    w._queueing_flow = lambda: MainWindow._queueing_flow(w)
    # every test of a program has its program's place, on the phone as at the PC (owner, Dragon Q8B 2026-12-28)
    both = ["cinebench_2026", "cinebench_2026_single"]
    page = SimpleNamespace(siblings={t: both for t in both})
    w.tests_page = SimpleNamespace(places=lambda ids: TestsPage.places(page, ids))
    assert w._queueing_flow() is line                       # Install pressed now waits in that line
    assert MainWindow.queued_installs(w) == {"cinebench_2026": 1, "cinebench_2026_single": 1,
                                              "handbrake_x264_1080p": 2}
    one = SimpleNamespace(queue_open=lambda: True, queued_ids=lambda: ["fio"])     # a single install still takes them
    w.install_flow = one
    assert w._queueing_flow() is one and MainWindow.queued_installs(w) == {"fio": 1}


def test_a_long_tests_question_is_answered_at_the_pc_or_on_the_phone(qapp):
    """Owner, 2026-11-17: the question of a test far over its usual time shows on the phone too; the first answer
    counts and the other place's question goes away."""
    import threading
    from PySide6.QtWidgets import QMessageBox, QWidget
    from app.ui.automation_panel import AutomationPanel
    from app.ui.remote_control import RemoteApi

    class Panel(QWidget):
        long_question = None
        ask = AutomationPanel._on_long_asked
        answer_long = AutomationPanel.answer_long
    panel = Panel()
    api = RemoteApi(SimpleNamespace(automation_panel=panel), SimpleNamespace(run=lambda fn: fn()))
    assert api.answer_windows("Go on")[0] is False                  # nothing asked
    answer = {"done": threading.Event(), "go_on": True}
    panel.ask("MLPerf: one run took 47 min", answer)
    box = panel.long_question[2]
    assert box.isVisible() and "Go on and wait" in box.text()
    assert api.answer_windows("Skip") == (True, "Skip: done.")      # tapped on the phone
    assert answer["done"].is_set() and answer["go_on"] is False and not box.isVisible()
    assert panel.long_question is None
    answer = {"done": threading.Event(), "go_on": False}
    panel.ask("MLPerf: one run took 47 min", answer)
    panel.long_question[2].button(QMessageBox.Yes).click()  # answered at the PC
    assert answer["done"].is_set() and answer["go_on"] is True and api.answer_windows("Go on")[0] is False
    answer = {"done": threading.Event(), "go_on": False}
    panel.ask("MLPerf: one run took 47 min", answer)                # owner 2026-12-13: nobody answers
    box = panel.long_question[2]
    assert "Goes on by itself in 120 s" in box.informativeText()
    box.left = 1
    box.countdown.timeout.emit()
    assert answer["done"].is_set() and answer["go_on"] is True and panel.long_question is None


def test_the_phone_warns_before_running_a_model_that_most_likely_does_not_fit():
    # owner, 2026-11-19: before the download and, once downloaded, before the run; on every system
    from app.remote.page import PAGE
    assert "t.fit && !t.install" in PAGE and "WARNING before the run" in PAGE and "confirm(" in PAGE


def test_a_phone_start_is_answered_at_once_and_starts_right_after(tmp_path, qapp):
    """s170 (2026-12-02): the PC measures its rest for 30 s before a run; the phone closed the request meanwhile."""
    from PySide6.QtCore import QCoreApplication
    from app.ui.remote_control import remote_start
    seen = []
    w = _window(tmp_path, [_entry("sevenzip_benchmark")])
    ok, text = remote_start(w, ["sevenzip_benchmark"], 1, 0, 0, launch=lambda *a, **k: seen.append(1) or True,
                            defer=True)
    assert ok and "measures itself at rest for 30 s" in text and not seen
    QCoreApplication.processEvents()
    assert seen == [1]


def test_kde_without_input_permission_stops_games_from_the_phone(tmp_path, monkeypatch):
    """Plan "KDE input from the phone" steps 1-2 (owner 2026-12-11, B9): said on the page and before a game start."""
    from app.ui import remote_control as rc
    assert rc.kde_line(lambda: ("python3", False)) == rc.KDE_NOT_ALLOWED
    assert rc.kde_line(lambda: ("python3", True)) == "" and rc.kde_line(lambda: None) == ""
    monkeypatch.setattr(rc, "kde_line", lambda state=None: rc.KDE_NOT_ALLOWED)
    game = _entry("cyberpunk", ref=SimpleNamespace(script={"steam_app": 1091500}), group="game")
    ok, text = rc.remote_start(_window(tmp_path, [game]), ["cyberpunk"], 1, 0, 0, launch=lambda *a, **k: True)
    assert not ok and text == rc.KDE_NOT_ALLOWED
    ok, _ = rc.remote_start(_window(tmp_path, [_entry("sevenzip_benchmark")]), ["sevenzip_benchmark"], 1, 0, 0,
                            launch=lambda *a, **k: True)
    assert ok                                   # tests without keys and clicks still start


def test_a_summarys_links_to_the_reports_beside_it_open_on_the_phone():
    """BC-250 2026-12-15: the run folder's "/" was sent as %2F, so the Summary's links lost the folder."""
    from app.remote.page import PAGE
    assert 'name.split("/").map(encodeURIComponent).join("/")' in PAGE
    assert '"/report/" + encodeURIComponent(' not in PAGE


def test_the_check_window_answers_itself_after_4_minutes_and_a_games_shows_on_the_phone(qapp, monkeypatch):
    """Owner 2026-12-17: nobody answers -> Check again after 4 min; still CHECK and no answer 4 min later -> Run
    anyway (8 min in all). A game's check window shows on the phone too, as the tests' did."""
    from app.ui import check_dialog
    from app.ui.frame_capture_panel import FrameCapturePanel
    from app.ui.remote_control import RemoteApi
    items = [{"name": "Background load", "value": "5% CPU in use", "advice": "Close other programs", "ok": False}]
    d = check_dialog.CheckDialog(items, auto=check_dialog.AGAIN, after=2)
    assert "check again in 0:02" in d.auto_note.text()
    d.tick()
    assert not d.timed_out and "0:01" in d.auto_note.text()
    d.tick()
    assert d.timed_out and d.choice == check_dialog.AGAIN
    assert check_dialog.AUTO_SECONDS == 240 and check_dialog.auto_choice(True) == check_dialog.RUN
    answered = check_dialog.CheckDialog(items, auto=check_dialog.RUN, after=2)
    answered.answer(check_dialog.CANCEL)                    # pressed at the PC: the count stops
    assert not answered.timer.isActive() and not answered.timed_out

    asked = []

    def fake_ask(parent, its, on_open, timed_out_before):
        asked.append(timed_out_before)
        on_open("open")
        assert parent.check_question == "open"
        return check_dialog.auto_choice(timed_out_before), True
    monkeypatch.setattr(check_dialog, "ask", fake_ask)
    panel = SimpleNamespace(check_timed_out=False, check_question=None)
    assert FrameCapturePanel.ask_check(panel, items) == check_dialog.AGAIN
    assert FrameCapturePanel.ask_check(panel, items) == check_dialog.RUN
    assert asked == [False, True] and panel.check_question is None

    game = SimpleNamespace(check_question=check_dialog.CheckDialog(items))
    game.answer_check = lambda choice: FrameCapturePanel.answer_check(game, choice)
    api = RemoteApi(SimpleNamespace(automation_panel=SimpleNamespace(), frame_panel=game),
                    SimpleNamespace(run=lambda fn: fn()))
    dialog = game.check_question
    assert api.answer_windows(check_dialog.RUN) == (True, "Run anyway: done.")
    assert dialog.choice == check_dialog.RUN and game.check_question is None
    assert api.answer_windows(check_dialog.RUN)[0] is False


def test_the_phone_says_which_resolution_fsr_frame_generation_needs(tmp_path, monkeypatch):
    from app.games import screen_modes
    from app.ui import run_tests
    from app.ui.remote_control import remote_start
    monkeypatch.setattr(screen_modes, "desktop_resolution", lambda: "1920x1080")
    monkeypatch.setattr(run_tests, "game_of", lambda e: ("1091500", "Cyberpunk 2077"))
    w, started = _window(tmp_path, [_entry("cp", group="game")]), []
    chosen = {"mode": "upscaling_fg", "upscaler": "fsr", "frame_gen": "x2", "resolution": "2560x1440"}
    ok, text = remote_start(w, ["cp"], 1, 0, 0, launch=lambda *a, **k: started.append(1) or True,
                            game_presets={"cp": chosen})
    assert not ok and "Choose 1920x1080" in text and not started


BENCHY = {"model": "qwen/qwen3.5-4b", "pp": 512, "tg": 128, "depths": [4096, 0], "concurrency": [1], "mtp": False,
          "prefix_caching": False}


def test_llama_benchys_settings_from_the_page_are_checked():
    """Owner, 2026-12-14: the free llama-benchy starts from the phone too, its settings chosen on the page."""
    good = {"ids": ["llama_benchy"], "repetitions": 1, "warmup_runs": 0, "cooldown_seconds": 0}
    request, why = rs.check_start({**good, "test_settings": {"llama_benchy": {**BENCHY, "x": 1}}}, ["llama_benchy"])
    assert why == "" and request["test_settings"] == {"llama_benchy": {**BENCHY, "depths": [0, 4096]}}
    for change, text in (({"model": ""}, "model"), ({"model": 5}, "model"), ({"pp": 0}, "pp"), ({"tg": True}, "tg"),
                         ({"depths": []}, "depths"), ({"depths": [-1]}, "depths"), ({"depths": "0 4096"}, "depths"),
                         ({"depths": list(range(11))}, "depths"), ({"concurrency": [0]}, "concurrency"),
                         ({"mtp": "on"}, "mtp"), ({"prefix_caching": 1}, "prefix_caching")):
        request, why = rs.check_start({**good, "test_settings": {"llama_benchy": {**BENCHY, **change}}},
                                      ["llama_benchy"])
        assert request is None and text in why, change
    request, why = rs.check_start({**good, "test_settings": {"other": BENCHY}}, ["llama_benchy", "other"])
    assert request is None and "tests picked" in why


def test_llama_benchys_settings_reach_the_run_and_no_window_opens_at_the_pc(tmp_path):
    from app.ui.remote_control import remote_start
    ref, seen = SimpleNamespace(configure=lambda s: None), []
    w = _window(tmp_path, [_entry("llama_benchy", ref=ref, group="ai"), _entry("sevenzip_benchmark")])
    launch = lambda *a, **k: seen.append(k) or True
    ok, text = remote_start(w, ["llama_benchy"], 1, 0, 0, launch=launch)
    assert not ok and text == "Choose the settings first: llama_benchy" and not seen
    assert remote_start(w, ["llama_benchy"], 1, 0, 0, launch=launch, test_settings={"llama_benchy": BENCHY})[0]
    assert seen[-1]["settings"] == {"llama_benchy": BENCHY}
    assert remote_start(w, ["sevenzip_benchmark"], 1, 0, 0, launch=launch)[0] and "settings" not in seen[-1]


def test_only_a_model_of_lm_studios_own_list_is_taken_from_the_page(monkeypatch):
    from app.ai.llama_benchy import LlamaBenchyWorkload
    from app.ui import automation_panel, remote_control
    ref, started, busy = LlamaBenchyWorkload(None, exe="x"), [], [False]
    entry = _entry("llama_benchy", ref=ref, group="ai")
    window = SimpleNamespace(tests_page=SimpleNamespace(entries=[entry, _entry("a")], host=None, busy=False),
                             automation_panel=SimpleNamespace(is_running=lambda: busy[0]),
                             install_flow=SimpleNamespace(busy=lambda: False),
                             run_all_flow=SimpleNamespace(busy=lambda: False))
    api = remote_control.RemoteApi(window, SimpleNamespace(run=lambda fn: fn()))
    monkeypatch.setattr(remote_control, "remote_start", lambda *a, **k: started.append(k) or (True, "Started"))
    asked = []
    monkeypatch.setattr(automation_panel, "find_language_models", lambda: asked.append(1) or (
        [{"id": "qwen/qwen3.5-4b", "quantization": "Q4_K_M", "state": "loaded"},
         {"id": "big", "quantization": None, "state": "not-loaded", "fit": "It needs 21 GB."}], ""))
    send = {"llama_benchy": BENCHY}
    assert not api.start(["llama_benchy"], 1, 0, 0, test_settings=send)[0] and not started     # no list given yet
    busy[0] = True
    assert "wait for it" in api.settings("llama_benchy")["text"] and not asked        # LM Studio left alone in a run
    busy[0] = False
    found = api.settings("llama_benchy")
    assert found["ok"] and found["current"]["depths"] == [0] and found["current"]["mtp"] is False
    assert found["models"] == [{"id": "qwen/qwen3.5-4b", "fit": "", "label": "qwen/qwen3.5-4b (Q4_K_M, loaded)"},
                               {"id": "big", "fit": "It needs 21 GB.", "label": "big (?, not-loaded)"}]
    ok, why = api.start(["llama_benchy"], 1, 0, 0, test_settings={"llama_benchy": {**BENCHY, "model": "--all"}})
    assert not ok and "not in LM Studio's list" in why and not started
    assert api.start(["llama_benchy"], 1, 0, 0, test_settings=send)[0] and started[0]["test_settings"] == send
    assert not api.settings("a")["ok"]
    monkeypatch.setattr(automation_panel, "find_language_models", lambda: (None, "LM Studio's server is not reachable"))
    assert api.settings("llama_benchy") == {"ok": False, "text": "LM Studio's server is not reachable"}


def test_the_settings_are_asked_through_the_server(served):
    api, _, base = served
    info = api.info()
    info["tests"].append({"id": "llama_benchy", "name": "llama-benchy", "can_start": True, "settings": True})
    api.info = lambda: info
    api.settings = lambda test_id: {"ok": True, "models": [], "asked": test_id}
    assert call(base + "/api/settings", None, {"id": "llama_benchy"})[0] == 401
    assert call(base + "/api/settings", "ABCD2345", {"id": "sevenzip_benchmark"})[0] == 400
    status, _, body = call(base + "/api/settings", "ABCD2345", {"id": "llama_benchy"})
    assert status == 200 and json.loads(body)["asked"] == "llama_benchy"


def test_one_game_with_several_settings_from_the_phone(tmp_path, monkeypatch):
    """Owner 2026-12-25: the settings kept on the page run one after another, as from the PC's game card."""
    from app.games import screen_modes
    from app.ui import run_tests
    from app.ui.remote_control import remote_start
    raw = {"mode": "raw", "quality": "ultra", "resolution": "1920x1080", "ray_tracing": "off"}
    fsr = dict(raw, mode="upscaling", upscaler="fsr", upscaler_mode="quality")
    req = {"ids": ["cp"], "repetitions": 1, "warmup_runs": 0, "cooldown_seconds": 0, "game_presets": {"cp": raw}}
    out, why = rs.check_start(dict(req, game_sets={"cp": [raw, fsr, dict(raw, upscaler="dlss")]}), ["cp"])
    assert why == "" and [s["upscaler"] for s in out["game_sets"]["cp"]] == ["off", "fsr"]      # the same one once
    assert "game_sets" not in rs.check_start(req, ["cp"])[0]
    for bad in ({"other": [raw]}, {"cp": []}, {"cp": [raw] * 11}, {"cp": raw}, {"cp": ["x"]}, [raw]):
        assert rs.check_start(dict(req, game_sets=bad), ["cp"])[0] is None, bad

    lists = {"resolution": ["1920x1080", "2560x1440"], "preset": ["Low", "Ultra"], "upscaling": ["Off", "FSR3"],
             "fsr3_mode": ["Quality", "Balanced"], "ray_tracing": [False, True]}
    monkeypatch.setattr(run_tests, "game_of", lambda e: ("1091500", "Cyberpunk 2077"))
    monkeypatch.setattr(run_tests, "read_offered", lambda games, data_dir: {"1091500": (lists, None)})
    monkeypatch.setattr("app.games.presets.missing",
                        lambda app_id, offered, p: ["High"] if p.quality == "high" else [])
    monkeypatch.setattr(screen_modes, "desktop_resolution", lambda: "1920x1080")
    game = _entry("cp", group="game")       # Cyberpunk: a plan test, not a Steam game
    assert game.source == "workload"
    w, started = _window(tmp_path, [game]), []

    def start(sets, now=raw):
        return remote_start(w, ["cp"], 1, 0, 0, launch=lambda window, p, **k: started.append(p) or True,
                            game_presets={"cp": now}, game_sets={"cp": sets})
    fg = dict(fsr, mode="upscaling_fg", frame_gen="x2", resolution="2560x1440")
    ok, text = start([raw, dict(raw, quality="high")])
    assert not ok and "does not have High" in text and not started
    ok, text = start([raw, fg])
    assert not ok and "Choose 1920x1080" in text and not started
    ok, text = start(out["game_sets"]["cp"], now=fg)            # what the lists show now is not run: not judged
    assert ok and "Started 2 test(s)" in text
    runs = run_tests.by_settings(started[0], game)
    assert [r.choice.game_presets["1091500"].upscaler for r in runs] == ["off", "fsr"]


def test_the_phone_never_offers_the_games_own_settings(monkeypatch):
    """Owner 2026-12-26: "Keep the game's own" goes from the phone too, as on the PC's Games screen."""
    import json
    from app.games import presets, screen_modes
    from app.remote.page import PAGE
    lists = [presets.page_choices("NVIDIA GeForce RTX 5090")] + [presets.page_game_lists(a, None) for a in (
        1091500, 750920, 1174180, 397540, 2369390)]
    assert "game's own" not in json.dumps(lists) and '"keep"' not in json.dumps(lists)
    assert "Keep the game's own" not in PAGE
    monkeypatch.setattr(screen_modes, "desktop_resolution", lambda: "2560x1440")
    first = presets.page_first(presets.GamePreset())
    assert (first["mode"], first["quality"], first["resolution"], first["ray_tracing"]) == (
        "raw", "high", "2560x1440", "off")
    last = presets.GamePreset("1920x1080", "dlss", "ultra", "ultra", "off", "quality")
    assert presets.page_first(last) == dict(last.to_dict(), mode="upscaling")


def test_the_rest_check_fills_the_phones_bar(monkeypatch):
    """Owner 2026-12-26: the countdown said 27 s left and the bar stood full."""
    from types import SimpleNamespace
    from PySide6.QtWidgets import QApplication, QLabel
    from app.ui.remote_control import RemoteApi
    from app.ui import remote_control
    from app.ui.tests_page import TestsPage, resting
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(remote_control, "plan_tests", lambda *a: [])
    page = TestsPage()
    window = SimpleNamespace(tests_page=page, db=None, status_label=QLabel(), automation_panel=SimpleNamespace(
        is_running=lambda: False, plan_started_at=1.0, plan_ended_at=2.0))
    api = RemoteApi(window, None)
    monkeypatch.setattr(api, "_phone_queueable", lambda: False)
    monkeypatch.setattr(api, "reports", lambda: [])
    for left, percent in ((30, 0), (27, 10), (3, 90)):
        resting(window, [])(left)
        state = api._state_core()
        assert state["percent"] == percent and f"{left} s" in state["text"] and state["elapsed"] == state["left"] == ""


def test_requests_without_a_code_lock_nobody_out(served):
    """Security check 2026-12-27: any web page open on the network could lock the phone out with five of them."""
    _, _, base = served
    for _ in range(rs.MAX_WRONG + 1):
        assert call(base + "/api/state")[0] == 401
    assert call(base + "/api/state", "ABCD2345")[0] == 200


def test_a_phone_that_is_in_keeps_its_stop_while_another_guesses(served):
    api, _, base = served
    cookie = call(base + "/api/state", "ABCD2345")[1]["Set-Cookie"].split(";")[0]
    for _ in range(rs.MAX_WRONG):
        call(base + "/api/state", "NOPE")
    assert call(base + "/api/stop", "ABCD2345", {})[0] == 401       # not in yet: it waits
    req = urllib.request.Request(base + "/api/stop", data=b"{}", method="POST",
                                 headers={"X-Code": "ABCD2345", "Cookie": cookie, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        assert r.status == 200 and api.stopped == 1


def test_a_report_may_run_no_script_on_either_address(served):
    api, _, base = served
    api.html = "<h1>report</h1>"
    assert call(base + "/api/report", "ABCD2345")[1]["Content-Security-Policy"] == rs.REPORT_POLICY
