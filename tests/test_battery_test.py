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


def drain(start=96.0, per_sample=0.5, full=50000, plugged_at=None):
    """A battery losing per_sample % each read; full_mwh = full."""
    state = {"n": 0}

    def read():
        n = state["n"]
        state["n"] += 1
        pct = start - per_sample * max(0, n - 1)        # the first read is the start
        return {"percent": pct, "mwh": full * pct / 100, "full_mwh": full, "design_mwh": 60000,
                "rate_mw": 10000, "discharging": plugged_at is None or n < plugged_at}
    return read


def make(tmp_path, mode, read, **kw):
    clock = Clock()
    return bt.BatteryTest(tmp_path, mode, read=read, work=lambda: 2.0, clock=clock, wait=clock.wait,
                          now=lambda: datetime(2026, 12, 8, 9, 0), awake=nullcontext, light=lambda: 40, **kw)


def test_problems_before_start(tmp_path):
    assert "No battery" in make(tmp_path, bt.QUICK, lambda: None).problems()[0]
    low = lambda: {"percent": 80, "discharging": False}
    out = make(tmp_path, bt.QUICK, low).problems()
    assert any("Unplug" in x for x in out) and any("95 %" in x for x in out)
    assert make(tmp_path, bt.QUICK, drain()).problems() == []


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


def test_charger_in_or_stop_is_not_a_result_and_full_survives_a_shutdown(tmp_path):
    make(tmp_path, bt.QUICK, drain(plugged_at=5), ).run()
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
    run = lambda h, b=40: {"mode": bt.QUICK, "done": True, "hours": h, "brightness": b}
    assert "2 more" in bt.trust([run(5.0)])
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
             "/p/BAT0/energy_full_design": "70000000", "/p/BAT0/power_now": "9000000", "/p/BAT0/capacity": "50"}

    def read(path):
        path = path.replace("\\", "/")
        if path not in files:
            raise OSError(path)
        return files[path]
    monkeypatch.setattr(battery.glob, "glob", lambda pattern: ["/p/BAT0"])
    b, = battery._linux_batteries("/p", read)
    assert b["capacity_mwh"] == 30000 and b["full_mwh"] == 60000 and b["design_mwh"] == 70000
    assert b["rate_mw"] == 9000 and b["discharging"]


def test_dialog_runs_a_quick_test_and_lists_it(tmp_path):
    from PySide6.QtWidgets import QApplication
    from app.ui.battery_dialog import BatteryDialog
    QApplication.instance() or QApplication([])
    box = BatteryDialog(None, tmp_path, make=lambda d, mode: make(d, mode, lambda: None))
    assert not box.start_btn.isEnabled() and "No battery" in box.state.text()
    box = BatteryDialog(None, tmp_path, make=lambda d, mode: make(d, mode, drain()))
    assert box.start_btn.isEnabled() and box.state.text() == "Ready."
    box.start()
    box.thread.join(10)
    box.tick()
    assert "Ended: reached 75 %" in box.state.text() and box.list.count() == 1
    assert "quick" in box.list.item(0).text() and "1 of 3 quick runs" in box.trust.text()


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
    box = BatteryDialog(None, tmp_path, make=lambda d, mode: make(d, mode, drain()))
    path = box.report_path()
    assert path.exists() and "Battery life" in path.read_text(encoding="utf-8")


def _quick(hours, b=40):
    return {"mode": bt.QUICK, "done": True, "hours": hours, "brightness": b, "watts": 9.0, "started":
            "2026-12-08T09:00:00", "drain_per_hour": 18.0, "wear_percent": 5.0, "round_seconds": 2.0}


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
                 result=dict(pkg["result"], mean=7.0))
    row = next(r for r in compare.compare([pkg, other], [pkg["attribution"]["part_key"], "system:other"])["rows"])
    assert row["unit"] == "h" and not row["lower_is_better"] and row["best"] == 1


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
    assert box.add_to_library(ask=lambda text: "Battery life" in text, capture=lambda: HW).startswith("1 result")
    assert list((tmp_path / sync.OUTBOX).rglob("*.json"))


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
