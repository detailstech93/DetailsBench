"""Plan 3.3: the battery test (app/battery_test.py) and the battery's charge (app/telemetry/battery.py)."""
from contextlib import nullcontext
from datetime import datetime

from app import battery_test as bt
from app.telemetry import battery


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def wait(self, seconds):
        self.t += seconds


def drain(start=96.0, per_hour=60.0, full=50000, plugged_at=None):
    """A battery losing per_hour % an hour, read every bt.SAMPLE_SECONDS; its drain in mW matches (full = mWh)."""
    state = {"n": 0}

    def read():
        n = state["n"]
        state["n"] += 1
        pct = start - per_hour * bt.SAMPLE_SECONDS / 3600.0 * max(0, n - 1)        # the first read is the start
        return {"percent": pct, "mwh": full * pct / 100, "full_mwh": full, "design_mwh": 60000,
                "rate_mw": full * per_hour / 100.0, "discharging": plugged_at is None or n < plugged_at,
                "volts": round(7.4 + pct / 100.0, 3)}
    return read


def make(tmp_path, mode, read, **kw):
    clock = Clock()
    return bt.BatteryTest(tmp_path, mode, read=read, work=lambda: 2.0, clock=clock, wait=clock.wait,
                          awake=nullcontext, **dict({"light": lambda: 40, "adaptive": lambda: False, "saver": lambda: 0, "saver_now": lambda: False,
                                                     "power": lambda: "Balanced", "plan": lambda: "Maker's own",
                                                     "now": lambda: datetime(2026, 12, 8, 9, 0)}, **kw))


def test_problems_before_start(tmp_path):
    assert "No battery" in make(tmp_path, bt.QUICK, lambda: None).problems()[0]
    low = lambda: {"percent": 80, "discharging": False}
    out = make(tmp_path, bt.QUICK, low).problems()
    assert any("Unplug" in x for x in out) and any("95 %" in x for x in out)
    assert make(tmp_path, bt.QUICK, drain()).problems() == []
    assert make(tmp_path, bt.QUICK, drain(start=94.99)).problems() == []   # shown as 95 %, so it starts


def test_quick_run_ends_at_75_and_works_out_the_whole_battery(tmp_path):
    test = make(tmp_path, bt.QUICK, drain())
    test.run()
    assert test.status["ended"] == bt.REACHED
    r, = bt.results(tmp_path)
    assert r["done"] and r["mode"] == bt.QUICK and r["brightness"] == 40
    # 0.5 % each 30 s = 60 % an hour; 50 Wh battery: 30 W, so 100 % lasts 50/30 h
    assert abs(r["drain_per_hour"] - 60) < 0.01 and abs(r["watts"] - 30) < 0.01
    assert abs(r["hours"] - 50 / 30) < 0.01 and abs(r["wear_percent"] - 100 * (1 - 50000 / 60000)) < 0.01
    assert r["rounds"] >= 2 and r["round_seconds"] == 2.0
    assert 8.15 <= r["volts"] <= 8.35 and r["volts_range"][0] > r["volts_range"][1]     # higher when fuller
    from app import battery_report
    page = battery_report.render(r, [])
    assert "V on average" in page


def test_the_power_mode_is_kept_and_runs_are_judged_only_with_the_same(tmp_path):
    from app import battery_report
    days = iter(range(1, 9))
    at = lambda: datetime(2026, 12, next(days), 9, 0)
    def run(**kw):
        day = at()
        make(tmp_path, bt.QUICK, drain(), now=lambda: day, **kw).run()
        return bt.results(tmp_path)[0]
    r = run()
    assert r["done"] and (r["power_mode"], r["power_plan"]) == ("Balanced", "Maker's own")
    page = battery_report.render(r, [])
    assert "On battery" in page and "Maker&#x27;s own plan" in page and "Balanced" in page
    run(power=lambda: "Power saving")
    assert bt.trust(bt.results(tmp_path)).startswith("1 of 3")          # another mode: not with the first
    run(plan=lambda: "Performance")
    assert bt.trust(bt.results(tmp_path)).startswith("1 of 3")          # another plan
    run(), run()
    found = bt.results(tmp_path)
    assert bt.trust(found).startswith("Trusted") and {x["power_mode"] for x in bt.trusted_runs(found)} == {"Balanced"}
    assert "Maker&#x27;s own plan" in battery_report.render_three(bt.trusted_runs(found), bt.trust(found))
    reads = iter(range(10 ** 6))
    r = run(power=lambda: "Balanced" if next(reads) < 200 else "Power saving")
    assert not r["done"] and r["why"] == "the power mode changed during the run (Balanced, Power saving)"
    rounds = iter(["Maker's own", "Maker's own"] + ["Performance"] * 50)
    r = run(plan=lambda: next(rounds))
    assert not r["done"] and "power plan changed" in r["why"]


def test_charger_in_or_stop_is_not_a_result_and_full_survives_a_shutdown(tmp_path):
    make(tmp_path, bt.QUICK, drain(plugged_at=60)).run()
    r, = bt.results(tmp_path)
    assert not r["done"] and "charger" in r["why"]
    full = tmp_path / "full"
    # a full run cut by the shutdown: no end line, the last line half written
    lines = ['{"kind": "start", "mode": "full", "started": "2026-12-08T09:00:00", "full_mwh": 50000}',
             '{"kind": "sample", "t": 0, "percent": 96, "mwh": 48000}',
             '{"kind": "sample", "t": 7200, "percent": 6, "mwh": 3000}', '{"kind": "samp']
    (bt.folder(full)).mkdir(parents=True)
    (bt.folder(full) / "battery_20261208_090000.jsonl").write_text("\n".join(lines), encoding="utf-8")
    r, = bt.results(full)
    assert r["done"] and r["hours"] == 2.0 and "shut down" in r["why"] and abs(r["watts"] - 22.5) < 0.01


def test_trust_needs_three_quick_runs_within_five_percent():
    run = lambda h, b=40, w=bt.EVERYDAY: {"mode": bt.QUICK, "done": True, "hours": h, "brightness": b, "work": w}
    assert "2 more" in bt.trust([run(5.0)])
    assert bt.trust([run(5.0, w="idle")]) is None                                # the old idle runs never count
    assert bt.trust([run(5.0), run(5.1), run(4.95)]).startswith("Trusted")
    assert bt.trust([run(5.0), run(6.0), run(4.0)]).startswith("Not trusted")
    assert "2 more" in bt.trust([run(5.0), run(5.0, 80), run(5.0, 80)])         # another brightness: apart
    assert bt.hours_text(1.999) == "2 h 00 min"


def test_battery_state_adds_batteries_and_linux_reader(monkeypatch):
    two = lambda: [{"discharging": True, "capacity_mwh": 20000, "rate_mw": -5000, "full_mwh": 40000,
                    "design_mwh": 45000},
                   {"discharging": True, "capacity_mwh": 10000, "rate_mw": -3000, "full_mwh": 20000,
                    "design_mwh": 22000}]
    s = battery.state(batteries=two)
    assert s["percent"] == 50 and s["rate_mw"] == 8000 and s["mwh"] == 30000 and s["design_mwh"] == 67000
    assert battery.state(batteries=lambda: []) is None
    files = {"/p/BAT0/status": "Discharging", "/p/BAT0/energy_now": "30000000", "/p/BAT0/energy_full": "60000000",
             "/p/BAT0/energy_full_design": "70000000", "/p/BAT0/power_now": "9000000", "/p/BAT0/capacity": "50",
             "/p/BAT0/voltage_now": "8106000"}

    def read(path):
        path = path.replace("\\", "/")
        if path not in files:
            raise OSError(path)
        return files[path]
    monkeypatch.setattr(battery.glob, "glob", lambda pattern: ["/p/BAT0"])
    b, = battery._linux_batteries("/p", read)
    assert b["capacity_mwh"] == 30000 and b["full_mwh"] == 60000 and b["design_mwh"] == 70000
    assert b["rate_mw"] == 9000 and b["discharging"] and b["volts"] == 8.106
    del files["/p/BAT0/voltage_now"]                    # owner 2026-12-12: the voltage is kept with each reading
    assert battery._linux_batteries("/p", read)[0]["volts"] is None
    assert battery.state(batteries=lambda: [dict(b, volts=8.1)])["volts"] == 8.1


def test_dialog_runs_a_quick_test_and_lists_it(tmp_path):
    from PySide6.QtWidgets import QApplication
    from app.ui.battery_dialog import BatteryDialog
    QApplication.instance() or QApplication([])
    box = BatteryDialog(None, tmp_path, make=lambda d, mode: make(d, mode, lambda: None))
    assert not box.start_btn.isEnabled() and "No battery" in box.state.text()
    box = BatteryDialog(None, tmp_path, make=lambda d, mode: make(d, mode, drain()))
    assert box.start_btn.isEnabled() and box.state.text() == "Ready."
    box.start()
    box.thread.join(120)       # all cores busy (pytest -n auto): it can take longer than 10 s
    box.tick()
    assert "Ended: reached 75 %" in box.state.text() and box.list.topLevelItemCount() == 1
    assert "quick" in box.list.topLevelItem(0).text(0) and "1 of 3 quick runs" in box.trust.text()


def test_quick_from_100_counts_from_95(tmp_path):
    make(tmp_path, bt.QUICK, drain(start=100.0)).run()
    r, = bt.results(tmp_path)
    assert r["done"] and r["used_percent"] == 20.0          # 95 -> 75, not 100 -> 75
    assert abs(r["drain_per_hour"] - 60) < 0.01


def test_battery_report_page(tmp_path):
    from app import battery_report
    make(tmp_path, bt.QUICK, drain(start=100.0)).run()
    r, = bt.results(tmp_path)
    page = battery_report.render(r, bt.read_log(bt.folder(tmp_path) / r["file"]), bt.trust([r]), pc="Test laptop")
    assert "Battery life" in page and bt.hours_text(r["hours"]) in page and "Use with care" in page
    assert "60.0 % an hour" in page and "brightness" in page.lower() and "<svg" in page
    assert "<script" not in page and "http" not in page.replace("http://www.w3.org", "") and " src=" not in page


def test_dialog_writes_the_report(tmp_path):
    from PySide6.QtWidgets import QApplication
    from app.ui.battery_dialog import BatteryDialog
    QApplication.instance() or QApplication([])
    make(tmp_path, bt.QUICK, drain()).run()
    asked = []
    box = BatteryDialog(None, tmp_path, make=lambda d, mode: make(d, mode, drain()),
                        save_as=lambda start: asked.append(start) or str(tmp_path / "mine.html"))
    path = box.report_path()
    assert path == tmp_path / "mine.html" and "Battery life" in path.read_text(encoding="utf-8")
    assert asked[0].endswith(".html") and box.report_btn.text() == "Save report..."
    box.save_as = lambda start: ""                       # cancelled: nothing written
    assert box.report_path() is None


def _quick(hours, b=40):
    return {"mode": bt.QUICK, "done": True, "hours": hours, "brightness": b, "watts": 9.0, "started":
            "2026-12-08T09:00:00", "drain_per_hour": 18.0, "wear_percent": 5.0, "round_seconds": 2.0,
            "work": bt.EVERYDAY}


def test_library_package_needs_trust_and_lines_up_in_compare():
    from app.library import compare
    from app.library import package as pk
    from tests.test_library_store import HW
    pkg, why = pk.battery_package([_quick(5.0)], HW)
    assert pkg is None and "trusted" in why
    pkg, why = pk.battery_package([_quick(5.0), _quick(5.1), _quick(4.95)], HW)
    assert why is None and pkg["test"]["unit"] == "h" and pkg["attribution"]["part"] == "system"
    assert pkg["result"]["runs"] == 3 and abs(pkg["result"]["mean"] - 5.0167) < 0.01 and pk.check(pkg) is None
    other = dict(pkg, attribution=dict(pkg["attribution"], part_key="system:other", part_name="Other laptop"),
                 result=dict(pkg["result"], mean=7.0, scores=[6.9, 7.0, 7.1]))
    row = next(r for r in compare.compare([pkg, other], [pkg["attribution"]["part_key"], "system:other"])["rows"])
    assert row["unit"] == "h" and not row["lower_is_better"] and row["best"] == 1
    # owner 2026-12-13: the full run picked goes in, even with 3 trusted quick runs (it was never added before)
    full = dict(_quick(5.29), mode=bt.FULL, started="2026-12-12T23:27:23")
    found = [full, _quick(5.0), _quick(5.1), _quick(4.95)]
    pkg, why = pk.battery_package(found, HW, pick=bt.FULL)
    assert pkg["result"]["power"] == "battery"
    assert why is None and pkg["test"]["id"] == "battery_full" and pkg["result"]["mean"] == 5.29
    assert pk.battery_package(found, HW, pick=bt.QUICK)[0]["test"]["id"] == "battery_quick"
    assert pk.battery_package(found, HW)[0]["test"]["id"] == "battery_quick"
    assert pk.battery_package(found[1:], HW, pick=bt.FULL) == (None, "no finished full run yet")
    # owner 2026-12-13: the start is kept, and a comparison says when two full runs started at another %
    full98 = dict(full, start_percent=98.01)
    p98 = pk.battery_package([full98], HW, pick=bt.FULL)[0]
    assert p98["run"]["battery"]["start_percent"] == 98.01
    p100 = dict(p98, run={"battery": dict(p98["run"]["battery"], start_percent=100.0)})
    assert "another battery start: 100 % / 98 %" in compare.run_notes([p98, p100])


def test_add_to_library_asks_first(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    from app.library import sync
    from app.ui.battery_dialog import BatteryDialog
    from tests.test_library_store import HW
    QApplication.instance() or QApplication([])
    box = BatteryDialog(None, tmp_path, make=lambda d, mode: make(d, mode, drain()))
    box.found = [_quick(5.0), _quick(5.1), _quick(4.95)]
    monkeypatch.setattr(sync, "folder_setting", lambda d: tmp_path / "lib")
    sent = []
    monkeypatch.setattr(sync, "send_waiting", lambda d: sent.append(d) or "1 result(s) added to the library.")
    assert box.add_to_library(ask=lambda text: False, capture=lambda: HW) == "" and not sent
    assert box.add_to_library(ask=lambda text: "Battery life" in text, capture=lambda: HW,
                              in_background=lambda fn: fn()).startswith("1 result")
    assert list((tmp_path / sync.OUTBOX).rglob("*.json"))


def test_the_battery_result_carries_the_device_s_name(tmp_path, monkeypatch):
    """Owner 2026-12-31: a laptop named on its reports stood under its firmware's name after a battery test."""
    import json
    from PySide6.QtWidgets import QApplication
    from app import device_name
    from app.library import sync
    from app.paths import save_setting
    from app.ui.battery_dialog import BatteryDialog
    from tests.test_library_store import HW
    QApplication.instance() or QApplication([])
    save_setting(tmp_path, device_name.SETTING, "My Laptop")
    box = BatteryDialog(None, tmp_path, make=lambda d, mode: make(d, mode, drain()))
    box.found = [_quick(5.0), _quick(5.1), _quick(4.95)]
    monkeypatch.setattr(sync, "folder_setting", lambda d: tmp_path / "lib")
    monkeypatch.setattr(sync, "send_waiting", lambda d: "")
    box.add_to_library(ask=lambda text: True, capture=lambda: HW, in_background=lambda fn: fn())
    kept = [json.loads(f.read_text(encoding="utf-8")) for f in (tmp_path / sync.OUTBOX).rglob("*.json")]
    assert [p["pc"]["name"] for p in kept if "pc" in p] == ["My Laptop"]
    assert device_name.KEY not in HW


def test_phone_line_shows_the_newest_result(tmp_path):
    from types import SimpleNamespace
    from app.ui.remote_control import battery_line
    w = SimpleNamespace(frame_panel=SimpleNamespace(data_dir=tmp_path), battery_dialog=None)
    assert battery_line(w) == ""
    make(tmp_path, bt.QUICK, drain()).run()
    assert battery_line(w).startswith("Last battery test: ")
    w.battery_dialog = SimpleNamespace(running=lambda: True, state=SimpleNamespace(text=lambda: "waiting for 95 %"))
    assert battery_line(w) == "Battery test: waiting for 95 %"


def test_report_has_the_pc_its_conditions_and_earlier_runs(tmp_path):
    from app import battery_report
    first = make(tmp_path, bt.QUICK, drain())
    first.run()
    t = make(tmp_path, bt.QUICK, drain(start=100.0))
    t.about = lambda: {"environment": {"cpu": {"value": "AMD Ryzen AI 9 HX 370"}, "os_name": {"value": "Windows 11"}},
                       "items": [{"name": "Power plan", "value": "Balanced", "ok": True}], "junk": 1}
    t.now = lambda: datetime(2026, 12, 9, 9, 0)
    t.run()
    found = bt.results(tmp_path)
    r = next(x for x in found if x["file"] == t.path.name)
    page = battery_report.render(r, bt.read_log(t.path), others=found)
    assert "PC and conditions" in page and "AMD Ryzen AI 9 HX 370" in page and "Balanced" in page
    assert "On this PC before" in page and "1 earlier quick run" in page


def test_a_broken_about_never_stops_the_run(tmp_path):
    t = make(tmp_path, bt.QUICK, drain())
    t.about = lambda: 1 / 0
    t.run()
    assert bt.results(tmp_path)


def test_battery_report_says_first_time(tmp_path):
    from app import battery_report
    make(tmp_path, bt.QUICK, drain()).run()
    found = bt.results(tmp_path)
    page = battery_report.render(found[0], [], others=found)
    assert "On this PC before" in page and "first time here" in page


def test_a_screen_that_dims_by_itself_is_not_a_result(tmp_path):
    """Owner 2026-12-12 (Fedora GNOME): the screen dimmed from 44 to 30 % mid run; the run is not the same test."""
    calls = []
    test = make(tmp_path, bt.QUICK, drain(), light=lambda: calls.append(1) or (44 if len(calls) <= 3 else 30))
    test.run()
    r, = bt.results(tmp_path)
    assert not r["done"] and "brightness changed" in r["why"] and "30-44" in r["why"]


def test_the_window_shows_it_is_running(tmp_path):
    """Owner 2026-12-12: a bar, a clock and the time left, so the window shows the test is going."""
    from types import SimpleNamespace
    from PySide6.QtWidgets import QApplication
    from app.ui.battery_dialog import BatteryDialog
    QApplication.instance() or QApplication([])
    box = BatteryDialog(None, tmp_path, make=lambda d, mode: make(d, mode, drain()))
    box.test = SimpleNamespace(mode=bt.QUICK, status={"percent": 85.0, "seconds": 600, "rounds": 2, "watts": 8.4,
                                                      "ended": None})
    box.thread = SimpleNamespace(is_alive=lambda: True)
    box.t0, box.clock = 0.0, lambda: 1265.0
    box.bar.setVisible(True)
    box.tick()
    assert box.state.text().startswith("Running 0:21:05") and "8.4 W now" in box.state.text()
    assert box.bar.value() == 500 and "50 % of the run (95 -> 75 %)" in box.bar.format()
    assert "left" in box.state.text()
    box.test.status["percent"] = 97.0                   # above 95 %: the count has not started
    box.tick()
    assert box.bar.value() == 0 and "waiting for 95 %" in box.state.text()


def test_automatic_brightness_is_found_on_each_system(tmp_path):
    """Owner 2026-12-12: the screen must stay at one brightness; automatic brightness is a 'not ready' line."""
    from types import SimpleNamespace
    win = "Power Setting Index: 0x00000001" + chr(10) + "Current AC Power Setting Index: 0x00000000" + chr(10) + \
          "Current DC Power Setting Index: 0x00000001"
    run = lambda *a, **k: SimpleNamespace(stdout=win)
    assert bt.adaptive_brightness("win32", run=run) is True
    assert bt.adaptive_brightness("win32", run=lambda *a, **k: SimpleNamespace(stdout=win[:-1] + "0")) is False
    assert bt.adaptive_brightness("linux", sensors=str(tmp_path)) is False          # no light sensor
    (tmp_path / "iio_device0").mkdir()
    (tmp_path / "iio_device0" / "in_illuminance_raw").write_text("5")
    gnome = lambda *a, **k: SimpleNamespace(stdout="true" + chr(10))
    assert bt.adaptive_brightness("linux", run=gnome, sensors=str(tmp_path)) is True
    assert bt.adaptive_brightness("darwin") is None
    out = make(tmp_path, bt.QUICK, drain(), adaptive=lambda: True).problems()
    assert out == [bt.ADAPTIVE]



def test_a_run_taken_out_keeps_its_readings_but_not_its_place(tmp_path):
    """Owner 2026-12-12: today's run (the screen dimmed) out of the count; its log stays on disk."""
    make(tmp_path, bt.QUICK, drain()).run()
    log, = bt.folder(tmp_path).glob("battery_*.jsonl")
    bt.exclude(log, "the screen dimmed mid run")
    r = bt.summarize(bt.read_log(log))
    assert not r["done"] and "taken out of the count" in r["why"] and bt.trust([r]) is None
    assert bt.results(tmp_path) == [] and log.exists()          # not listed, its readings kept


def test_three_quick_runs_save_their_report_by_themselves(tmp_path):
    """Owner 2026-12-12: one run saves no report; the third saves one file, 'Trusted' or 'Not trusted'."""
    from datetime import datetime as dt
    from PySide6.QtWidgets import QApplication
    from app.ui.battery_dialog import BatteryDialog
    QApplication.instance() or QApplication([])
    for i in range(2):
        make(tmp_path, bt.QUICK, drain(), now=lambda i=i: dt(2026, 12, 8, 9 + i, 0)).run()
    opened = []
    box = BatteryDialog(None, tmp_path, make=lambda d, mode: make(d, mode, drain(), now=lambda: dt(2026, 12, 8, 12, 0)),
                        opener=opened.append)
    assert box.save_three() is None and not list(tmp_path.rglob("*.html"))     # 2 runs: nothing saved
    box.start()
    box.thread.join(120)       # all cores busy (pytest -n auto): it can take longer than 10 s
    box.tick()
    saved, = tmp_path.rglob("battery_3runs_*.html")
    page = saved.read_text(encoding="utf-8")
    assert "Trusted" in page and "3 quick runs" in page and page.split("How it was measured")[0].count("<tr><td>") == 3
    assert "report is saved" in box.state.text()
    assert "<script" not in page and "http" not in page
    assert opened == [saved]                                  # owner 2026-12-12: opened as well
    # owner 2026-12-12: the 3 runs are one row, their average, which opens to the three; its report saved on asking
    box.show_results()
    top = box.list.topLevelItem(0)
    assert box.list.topLevelItemCount() == 1 and top.childCount() == 3
    assert "Average of 3 quick runs" in top.text(0) and "trusted" in top.text(0)
    box.list.setCurrentItem(top)
    box.save_as = lambda start: str(tmp_path / "average.html")
    assert box.report_path() == tmp_path / "average.html" and "3 quick runs" in (tmp_path / "average.html").read_text(
        encoding="utf-8")
    box.list.setCurrentItem(top.child(1))                     # one of the three: its own report
    box.save_as = lambda start: str(tmp_path / "one.html")
    assert box.report_path() == tmp_path / "one.html"
    # the chosen reports folder is a share that is not mounted: kept with the app's data instead, still opened
    box._reports = lambda: tmp_path / "gone" / "x"
    again = box.save_three()
    assert again.exists() and again.parent == bt.folder(tmp_path) and opened[-1] == again


def test_the_automatic_power_saver_is_named_before_a_full_run(tmp_path):
    """Owner 2026-12-12: Microsoft's battery test setup: battery saver off, or never engaging during the test."""
    from types import SimpleNamespace
    gnome = lambda value: (lambda *a, **k: SimpleNamespace(stdout=value + chr(10)))
    assert bt.low_battery_saver("linux", run=gnome("true")) == 20
    assert bt.low_battery_saver("linux", run=gnome("false")) == 0
    assert bt.low_battery_saver("linux", run=gnome("")) is None          # not GNOME
    win = "Current AC Power Setting Index: 0x00000000" + chr(10) + "Current DC Power Setting Index: 0x00000014"
    assert bt.low_battery_saver("win32", run=lambda *a, **k: SimpleNamespace(stdout=win)) == 20
    assert bt.low_battery_saver("win32", run=lambda *a, **k: SimpleNamespace(stdout="")) is None
    assert bt.low_battery_saver("darwin") is None
    assert bt.SAVER in make(tmp_path, bt.FULL, drain(), saver=lambda: 20).problems()
    assert bt.SAVER not in make(tmp_path, bt.QUICK, drain(), saver=lambda: 20).problems()   # stops at 75 %
    assert bt.SAVER in make(tmp_path, bt.QUICK, drain(), saver=lambda: 80).problems()
    assert bt.SAVER not in make(tmp_path, bt.FULL, drain(), saver=lambda: None).problems()


def test_the_power_saver_on_kde_and_during_the_run_on_any_desktop(tmp_path):
    """Owner 2026-12-12: every Linux desktop, not only GNOME: KDE's file before; the live profile with each sample."""
    from types import SimpleNamespace
    rc = tmp_path / ".config"
    rc.mkdir()
    assert bt._kde_low_battery_saver(tmp_path) is None                                   # no file: not known
    (rc / "powerdevilrc").write_text("[LowBattery][Performance]" + chr(10) + "PowerProfile=power-saver" + chr(10)
                                     + "[BatteryManagement]" + chr(10) + "BatteryLowLevel=15" + chr(10))
    assert bt._kde_low_battery_saver(tmp_path) == 15
    (rc / "powerdevilrc").write_text("[LowBattery][Performance]" + chr(10) + "PowerProfile=balanced" + chr(10))
    assert bt._kde_low_battery_saver(tmp_path) == 0
    bus = lambda value: (lambda *a, **k: SimpleNamespace(stdout=value))
    assert bt.power_saver_now("linux", run=bus('s "power-saver"')) is True
    assert bt.power_saver_now("linux", run=bus('s "balanced"')) is False
    assert bt.power_saver_now("linux", run=bus("")) is None
    assert bt.power_saver_now("darwin") is None
    assert "power saver is on now" in " ".join(make(tmp_path, bt.QUICK, drain(), saver_now=lambda: True).problems())
    # the system switches it on part way: the report says at which %
    calls = {"n": 0}

    def later():
        calls["n"] += 1
        return calls["n"] > 30
    test = make(tmp_path, bt.QUICK, drain(), saver_now=later)
    test.run()
    r, = bt.results(tmp_path)
    assert r["saver_at"] is not None and r["saver_read"]
    from app import battery_report
    assert "turned on by the system at" in battery_report.render(r, [])


def test_a_full_run_closed_by_the_system_at_the_end_still_counts(tmp_path):
    """Owner 2026-12-12: the full run is hard to do again: closed as the laptop powers off (2 %) is not a stop."""
    def line(**kw):
        return dict(kw)
    start = line(kind="start", mode=bt.FULL, started="2026-12-13T09:00:00", brightness=44, full_mwh=36000,
                 design_mwh=37000, work=bt.EVERYDAY)
    samples = [line(kind="sample", t=60.0 * n, percent=100 - n, mwh=360.0 * (100 - n), rate_mw=6500.0,
                    brightness=44) for n in range(99)]                  # 100 % down to 2 %
    r = bt.summarize([start, *samples, line(kind="end", t=5940.0, reason="stopped")])
    assert r["done"] and "shut down" in r["why"]
    r = bt.summarize([start, *samples[:50], line(kind="end", t=2940.0, reason="stopped")])
    assert not r["done"] and r["why"] == "stopped"                      # stopped at 51 %: the owner's stop
    r = bt.summarize([start, *samples])                                 # no end line: killed by the power off
    assert r["done"] and r["why"] == "ran until the laptop shut down" and abs(r["hours"] - 98 / 60) < 0.01
