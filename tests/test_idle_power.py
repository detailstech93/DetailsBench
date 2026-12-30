"""Idle power (owner 2026-12-24): the whole PC's watts at rest; no hardware, a fake clock, plug and battery."""
import threading

import pytest

from app import idle_power as ip
from app.automation.workload import RunContext
from app.library import compare, view
from tests.test_library_compare import pkg
from tests.test_test_report import _export, _run, _series


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class Stop:
    """A stop event whose waiting moves the fake clock."""
    def __init__(self, clock, at=None):
        self.clock, self.at = clock, at

    def is_set(self):
        return self.at is not None and self.clock.now >= self.at

    def wait(self, seconds):
        self.clock.now += max(seconds, 0.001)
        return self.is_set()


class Source:
    def __init__(self, key, watts, ok=(True, "")):
        self.key, self.watts, self.ok, self.reads = key, watts, ok, 0

    def available(self):
        return self.ok

    def read(self):
        self.reads += 1
        value = self.watts(self.reads) if callable(self.watts) else self.watts
        if value is None:
            raise OSError("no answer")
        return {self.key: (value, "W")}


def _go(tmp_path, stop_at=None, plug=None, charger=None, flow=None, battery=None, **kw):
    clock = Clock()
    wl = ip.IdlePowerWorkload(plugs=lambda: [plug] if plug else [], battery=lambda: battery, clock=clock,
                              on_charger=charger if callable(charger) else lambda: charger,
                              flow=flow if callable(flow) else lambda: flow,
                              brightness=kw.get("brightness", lambda: None), watchers=kw.get("watchers", lambda: []))
    return wl, wl.run(RunContext(tmp_path, 400, Stop(clock, stop_at), 1, False))


def test_the_average_of_the_plug_over_four_minutes(tmp_path):
    plug = Source("plug_power", lambda n: 10.0 if n % 2 else 12.0)
    _, r = _go(tmp_path, plug=plug)
    assert (r.status, r.unit) == ("completed", "W") and r.score == pytest.approx(11.0, abs=0.05)
    assert plug.reads == pytest.approx(240, abs=2)
    assert r.measured_window[0] == ip.SETTLE and r.measured_window[1] == pytest.approx(260, abs=1.5)
    assert r.metrics["tel_plug_power_max"] == (12.0, "W") and r.series["tel_plug_power"][0] == "W"


def test_on_battery_its_drain_is_read_and_the_screen_said(tmp_path):
    _, r = _go(tmp_path, plug=Source("plug_power", 1.0), charger=False, battery=Source("battery_power", 6.3),
               brightness=lambda: 60, watchers=lambda: ["HWiNFO64"])
    assert r.score == 6.3 and "tel_battery_power_avg" in r.metrics
    assert "60% bright" in r.note and "HWiNFO64" in r.note and "same number all the time" in r.note


@pytest.mark.parametrize("flow,word", [("charging", "is charging"), ("discharging", "gives a part")])
def test_a_working_battery_beside_the_charger_gives_no_result(tmp_path, flow, word):
    _, r = _go(tmp_path, plug=Source("plug_power", 30.0), charger=True, flow=flow)
    assert (r.status, r.score) == ("skipped", None) and word in r.error


def test_no_whole_pc_reading_means_no_result(tmp_path):
    wl, r = _go(tmp_path)
    assert r.status == "skipped" and "smart plug" in r.error
    assert wl.availability()[0] is False
    assert _go(tmp_path, plug=Source("plug_power", 0.0))[1].status == "failed"
    lost = Source("plug_power", lambda n: 9.0 if n % 2 else None)           # half the answers
    assert _go(tmp_path, plug=lost)[1].status == "failed"


def test_a_charge_that_starts_and_a_pulled_charger_end_the_reading(tmp_path):
    seen = iter([None] + ["charging"] * 9)
    assert "charging" in _go(tmp_path, plug=Source("plug_power", 9.0), charger=True, flow=lambda: next(seen))[1].error
    plugged = iter([True] + [False] * 9)
    _, r = _go(tmp_path, plug=Source("plug_power", 9.0), charger=lambda: next(plugged))
    assert r.status == "failed" and "plugged in or out" in r.error


def test_stop_ends_it_at_once(tmp_path):
    assert _go(tmp_path, stop_at=5, plug=Source("plug_power", 9.0))[1].status == "cancelled"
    assert _go(tmp_path, stop_at=100, plug=Source("plug_power", 9.0))[1].status == "cancelled"


def test_the_readings_of_the_run_never_touch_the_graphics_card(monkeypatch):
    from app.telemetry import sources
    monkeypatch.setattr(sources, "_room_sources", lambda: [])
    for platform in ("linux", "win32"):
        monkeypatch.setattr(ip.sys, "platform", platform)
        names = {type(s).__name__ for s in ip.quiet_sampler().sources}
        assert not names & {"NvidiaSmiSource", "GpuMemorySource", "AmdGpuSource", "IntelGpuSource", "LhmSource",
                            "GpuProgramsSource"}
        assert "OtherProgramsSource" in names


def test_the_runner_uses_the_tests_own_readings():
    from types import SimpleNamespace
    from app.automation.runner import AutomationRunner
    said = []
    runner = SimpleNamespace(telemetry=lambda: SimpleNamespace(start=lambda: said.append("all")), on_progress=print)
    own = SimpleNamespace(new_sampler=lambda: SimpleNamespace(start=lambda: said.append("own")), benchmark_type="idle")
    AutomationRunner._start_telemetry(runner, own)
    AutomationRunner._start_telemetry(SimpleNamespace(telemetry=None, on_progress=print), own)
    AutomationRunner._start_telemetry(runner, SimpleNamespace(benchmark_type="cpu"))
    assert said == ["own", "own", "all"]


def test_it_is_listed_and_filed_under_the_device():
    from app.catalog import _group
    from app.efficiency import SKIP
    from app.library.attribution import attribute
    from data.test_catalog import TEST_INFO
    assert ip.KIND in SKIP and _group(ip.TEST_ID, TEST_INFO[ip.TEST_ID]["group"]) == "other"
    hw = {"device": {"maker": "Acme", "model": "Mini"}, "cpu": {"model": "Intel N150"}}
    found = attribute(ip.TEST_ID, ip.KIND, hw)
    assert found["part"] == "system" and found["ranked"]


def test_battery_flow_is_read_on_both_systems():
    from app.telemetry.battery import flow
    assert flow(batteries=lambda: [{"charging": True}]) == "charging"
    assert flow(batteries=lambda: [{"charging": False, "discharging": True}]) == "discharging"
    assert flow(batteries=lambda: [{"charging": False, "discharging": False}]) is None
    assert flow(batteries=lambda: []) is None


def test_fewer_watts_lead_and_other_watts_keep_no_better_side():
    a = pkg("system:a", ip.TEST_ID, 9.0, unit="W", name="Idle power")
    b = pkg("system:b", ip.TEST_ID, 12.0, unit="W", name="Idle power")
    b["pc"]["unit_id"] = "u2"
    result = compare.ranking([a, b], compare._test_key(a))
    assert [p["key"] for p in result["parts"]] == ["system:a", "system:b"]
    assert result["rows"][0]["lower_is_better"] is True
    assert compare.lower_is_better("W") is False
    from app.ui.results_page import faster_text
    assert "<b>25% less power</b>" in faster_text(result["rows"][0], ["A", "B"])


def test_the_report_says_power_not_speed():
    from app.run_report import render_run_report
    from app.test_report import WATTS, faster_percent, render_test_report
    assert faster_percent(9.0, 12.0, WATTS) == 25.0
    runs = []
    for i, w in enumerate((9.2, 9.0, 9.1, 9.0)):
        r = _run(i, w, kind="idle", name=ip.TEST_ID, unit="W", warmup=i == 0)
        r["series"]["tel_plug_power"] = _series([w] * 10, "W")
        r["note"] = "Measured from: the smart plug"
        runs.append(r)
    export = _export(runs, kind="idle", name=ip.TEST_ID, mean=9.03)
    for page in (render_test_report(export), render_run_report(export)):
        assert "lower is better" in page and "faster" not in page and "slower" not in page
    page = render_test_report(export)
    assert "% more power" in page and "the smart plug" in page and "4 minutes of rest, not counted" in page
    assert "Whole PC power (plug)" in page


@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_the_device_page_shows_them_with_care(qapp):
    from types import SimpleNamespace
    from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget
    from app.ui.results_page import ResultsPage
    box = QWidget()
    fake = SimpleNamespace(_results=lambda: [_rest(1, {"plug_power": 80.0}), _rest(2, {"plug_power": 84.0})])
    ResultsPage._rest_checks(fake, QVBoxLayout(box), "system:acme")
    said = [label.text() for label in box.findChildren(QLabel)]
    assert "Use with care" in said and "82.0 W" in said and "middle of 2 checks, 80.0 to 84.0 W" in said


def _rest(session, watts, os="Windows 11", unit="u1", system="system:acme", **more):
    p = pkg("cpu:x", f"t{session}", 1.0, os=os)
    p["session"]["id"], p["pc"]["unit_id"], p["pc"]["system_key"] = session, unit, system
    p["run"] = {"power_at_rest": watts}
    return dict(p, **more)


def test_old_checks_are_one_value_per_session_each_system_apart():
    results = [_rest(1, {"plug_power": 80.0, "cpu_package_power": 5.0}), _rest(1, {"plug_power": 80.0}),
               _rest(2, {"plug_power": 84.0}), _rest(3, {"plug_power": 95.0}),
               _rest(4, {"plug_power": 60.0}, os="Fedora Linux 45", unit="u2"),
               _rest(5, {"plug_power": 1.0}, deleted="2026-12-24"), _rest(6, {"plug_power": 2.0}, system="system:other")]
    plug = [r for r in view.rest_checks(results, "system:acme") if r["part"] == "whole PC"]
    assert plug == [{"os": "Linux", "part": "whole PC", "watts": 60.0, "low": 60.0, "high": 60.0, "checks": 1},
                    {"os": "Windows", "part": "whole PC", "watts": 84.0, "low": 80.0, "high": 95.0, "checks": 3}]
    assert view.rest_checks(results, "cpu:x") == []


def test_the_report_does_not_ask_for_the_charger_when_the_battery_is_measured():
    """Owner 2026-12-27 (StarLite s17): "on battery: Check, plug the charger in" in a test of the battery's drain."""
    from app.test_report import render_test_report
    said = {"name": "Power", "value": "on battery (94%)", "ok": False, "advice": "plug the charger in: many laptops"}
    export = _idle_export(1.0, 8)
    export["manifest"]["conditions"] = {"items": [said]}
    page = render_test_report(export)
    assert "on battery (94%)" in page and "all 1 checks OK" in page and "plug the charger in" not in page
    for r in export["runs"]:                                    # any other test: said as before
        r["benchmark_type"] = "cpu"
    assert "plug the charger in" in render_test_report(export)


def test_other_programs_before_it_are_held_to_its_own_limit():
    """TUF A15 2026-12-30: 2.3% at rest, many small programs, stopped at the 2% that is about CPU scores; a reading of
    this test may have 3.1% on 16 threads."""
    from app.environment.conditions import idle_items, rest_item
    from app.trust import idle_limit, verdict
    assert idle_limit(16) == 3.125 and idle_limit(64) == 2.0 and idle_limit(4) == idle_limit(None) == 5.0
    row = lambda rest, threads: idle_items([rest_item(rest, {})], threads)[0]
    assert row(2.3, 16)["ok"] and row(2.3, 16)["value"] == "2.3% of the CPU" and not row(2.3, 16)["advice"]
    assert not row(3.4, 16)["ok"] and "every core" not in row(3.4, 16)["advice"]
    assert not row(2.3, 32)["ok"] and row(1.9, 32)["ok"]
    unread = {"name": "Other programs at rest", "value": "?", "ok": False, "advice": ""}
    assert not idle_items([unread], 16)[0]["ok"]

    def judged(rest):
        export = _idle_export(1.0, 16)
        export["manifest"]["conditions"] = {"items": [rest_item(rest, {})]}
        return verdict(export, "idle_power")["reasons"]
    assert judged(2.3) == [] and judged(3.4) == ["before the run: Other programs at rest"]


def _idle_export(load, threads):
    runs = []
    for i in range(4):
        r = _run(i, 12.5, kind="idle", name=ip.TEST_ID, unit="W", warmup=i == 0)
        r["metrics"] = {"tel_cpu_load_avg": {"value": load, "unit": "%"}}
        runs.append(r)
    export = _export(runs, kind="idle", name=ip.TEST_ID, mean=12.5)
    export["manifest"].setdefault("environment", {})["hardware"] = {"cpu": {"threads": threads}}
    return export


@pytest.mark.parametrize("load, threads, said", [
    (9.2, 4, "the CPU was 9% busy, not at rest"),        # G2 Plus, 2026-12-25: it was "Trusted"
    (0.8, 24, ""), (4.0, 4, ""), (4.0, 24, "the CPU was 4% busy, not at rest"), (1.7, 64, ""), (6.0, None, "the CPU was 6% busy, not at rest")])
def test_a_busy_cpu_is_not_idle_power(load, threads, said):
    from app.trust import verdict, verdict_today
    assert [x for x in verdict(_idle_export(load, threads), ip.TEST_ID)["reasons"] if "busy" in x] == ([said] if said else [])
    old = {"test": {"id": ip.TEST_ID, "group": "idle", "unit": "W"},
           "attribution": {"linked": [{"part": "cpu", "part_key": f"cpu:x:4c{threads}t"}]},
           "result": {"trust": "Trusted", "scores": [12.4, 12.6, 12.5], "runs": 3,
                      "metrics": {"tel_cpu_load_avg": {"count": 3, "max": load}}}}
    assert verdict_today(old) == (f"Use with care: {said}" if said else "")       # the file itself is not changed
    old["result"]["trust"] = "Run again: other programs were using the CPU"
    assert verdict_today(old) == ""


def test_an_old_idle_result_says_both_verdicts():
    said = view.then_said({"trust": "Use with care: the CPU was 9% busy, not at rest", "trust_then": "Trusted"})
    assert said == "when measured: Trusted (rule changed 2026-12-26)"


def test_a_brightness_that_changed_during_the_reading_is_said(tmp_path):
    values = iter([30, 44])
    _, r = _go(tmp_path, charger=False, battery=Source("battery_power", 6.3), brightness=lambda: next(values))
    assert "Built-in screen: on, 30% to 44% bright" in r.note


def test_the_library_says_another_screen_brightness():
    a, b, desktop = pkg("a", "idle_power", 4), pkg("b", "idle_power", 5), pkg("c", "idle_power", 9)
    for p, kind in ((a, "laptop"), (b, "laptop"), (desktop, "desktop")):
        p["test"]["group"], p["pc"]["device"] = "idle", {"kind": kind}
    a["run"], b["run"] = {"screen_brightness": "30%"}, {"screen_brightness": "44%"}
    said = "screen brightness (its watts are in the result): "
    assert said + "30% / 44%" in compare.run_notes([a, b, desktop])
    assert "built-in screen 30% bright" in view.ran_with(a)
    b["run"] = {"screen_brightness": "30%"}
    assert not [n for n in compare.run_notes([a, b, desktop]) if "bright" in n]
    b["run"] = {}
    assert said + "30% / not recorded for some" in compare.run_notes([a, b])
