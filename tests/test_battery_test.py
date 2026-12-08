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
