"""Windows on ARM: readings from Windows' own counters where LibreHardwareMonitor gives none (values measured on the
Radxa Dragon Q8B, 2026-12-28)."""

import html
import json
import threading
from types import SimpleNamespace

import pytest

from app.telemetry import windows_arm
from app.telemetry.sampler import TelemetrySampler
from app.telemetry.sources import LhmSource
from app.telemetry.windows_arm import WindowsArmSource, card_load, hottest

Q8B = ("Snapdragon (TM) 8cx Gen 3 @ 3.0 GHz", "Radxa Dragon Q8B")
LUID = (0, 0xB7A8)
ENGINE = "pid_{}_luid_0x00000000_0x0000B7A8_phys_0_eng_0_engtype_{}"


def _tenths(celsius):
    return (celsius + 273.15) * 10


VALUES = {"clock": {"_Total": 2716.0}, "meter": {"SYSTEM_TOTAL": 25921.6},
          "engine": {ENGINE.format(10, "3D"): 60.0, ENGINE.format(11, "3D"): 12.0, ENGINE.format(10, "Copy"): 5.0,
                     "pid_10_luid_0x00000000_0x00000001_phys_0_eng_0_engtype_3D": 90.0},       # another adapter
          "zones": {r"\_SB.TZ0": _tenths(65.2), r"\_SB.TZ2": _tenths(83.5), r"\_SB.TZ5": _tenths(44.2),
                    r"\_SB.TZ35": _tenths(95.0), r"\_SB.TZ20": 0.0, r"\_SB.TZ99": _tenths(84.0)}}


@pytest.fixture(autouse=True)
def _counter_answers(monkeypatch):
    monkeypatch.setattr(windows_arm, "_silent", threading.Event(), raising=False)       # one app's life each


def _source(names=Q8B, lhm=None, values=VALUES):
    asked = []

    def counters(paths):
        asked.append(paths)
        return SimpleNamespace(read=lambda: {k: values[k] for k in paths})
    cards = lambda: [SimpleNamespace(vendor_id=0x4D4F4351, dedicated_total=0, luid=LUID)]
    return WindowsArmSource(lhm, cards, counters, lambda: names), asked


def test_the_measured_board_gives_all_it_was_measured_for():
    source, _ = _source()
    ok, said = source.available()
    assert ok and "temperature" in said
    assert source.read() == {"cpu_clock_avg": (2716.0, "MHz"), "gpu0_load": (72.0, "%"),
                             "cpu_temperature_hottest": (83.5, "C"),         # not TZ35, not TZ99
                             "gpu0_temperature": (44.2, "C"), "board_power": (25.92, "W")}


def test_an_unmeasured_chip_gets_no_temperature_and_no_power():
    source, asked = _source(("Snapdragon(R) X Elite", "Some laptop"))
    ok, said = source.available()
    assert ok and "not known for Snapdragon(R) X Elite" in said and set(asked[0]) == {"clock", "engine"}
    assert set(source.read()) == {"cpu_clock_avg", "gpu0_load"}
    laptop, asked = _source((Q8B[0], "Some laptop"))                # the same chip on another board: its meter unchecked
    assert laptop.available()[0] and "meter" not in asked[0] and "board_power" not in laptop.read()


def test_what_librehardwaremonitor_gives_is_left_to_it():
    source, _ = _source(lhm=SimpleNamespace(gives={"cpu_temperature_hottest", "cpu_core_clock_avg"}))
    source.available()
    assert set(source.read()) == {"gpu0_load", "gpu0_temperature", "board_power"}


def test_a_source_closing_during_a_run_never_mixes_two_sources():
    class Lhm:
        name, gives, dead = "LibreHardwareMonitor", {"cpu_temperature_hottest"}, False

        def available(self):
            return True, "cpu_temperature_hottest"

        def read(self):
            if self.dead:
                raise OSError("closed")
            return {"cpu_temperature_hottest": (50.0, "C")}
    lhm = Lhm()
    sampler = TelemetrySampler([lhm, _source(lhm=lhm)[0]], interval_seconds=60).start()
    sampler.stop()
    lhm.dead = True
    sampler.sample_once()
    assert "cpu_temperature_hottest" not in sampler.result.samples[-1][1]
    assert sampler.result.samples[-1][1]["cpu_clock_avg"] == (2716.0, "MHz")


def test_a_dead_zone_is_no_reading_and_no_engine_is_no_load():
    assert hottest({r"\_SB.TZ0": 0.0, r"\_SB.TZ1": _tenths(-40.1)}, ("TZ0", "TZ1")) is None
    assert card_load({}, LUID) is None and card_load({ENGINE.format(4, "3D"): 0.0}, LUID) == 0.0


def test_the_drive_is_read_where_librehardwaremonitor_has_no_cpu_sensors():
    def sensor(sid, text, kind, raw):
        return {"id": 0, "Text": text, "SensorId": sid, "Type": kind, "RawValue": raw, "Children": []}
    tree = {"id": 0, "Text": "S", "Children": [{"id": 1, "Text": "SSD", "HardwareId": "/nvme/0", "Children": [
        sensor("/nvme/0/temperature/0", "Composite Temperature", "Temperature", "44.0 °C"),
        sensor("/nvme/0/load/53", "Total Activity", "Load", "0.0 %")]}]}

    class Answer:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return json.dumps(tree).encode("utf-8")
    source = LhmSource(opener=lambda *a, **k: Answer())
    ok, said = source.available()
    assert ok and "drive_temperature" in said and "no CPU sensors" in said
    assert source.read()["drive_temperature"] == (44.0, "C") and "drive_temperature" in source.gives


def test_the_tiles_say_why_and_name_the_boards_own_meter():
    from app.ui.this_pc_page import live_texts, missing_notes
    lhm = "drive_temperature; LibreHardwareMonitor shows no CPU sensors (its driver may be missing)"
    arm = missing_notes(SimpleNamespace(available={"LibreHardwareMonitor": lhm, "Windows counters": ""}, unavailable={}))
    texts = {l: (v, n) for l, v, n in live_texts({"board_power": (4.1, "W"), "cpu_clock_avg": (1190.0, "MHz")}, arm)}
    assert texts["Whole PC"] == ("4 W", "the board's own meter") and texts["CPU clock"][0] == "1.19 GHz"
    assert texts["CPU power"] == ("—", "no sensor for it") and texts["CPU temperature"][1] == "sensor not known yet"
    assert {l: v for l, v, n in live_texts({"plug_power": (6.0, "W"), "board_power": (4.1, "W")})}["Whole PC"] == "6 W"
    x64 = missing_notes(SimpleNamespace(available={"LibreHardwareMonitor": lhm}, unavailable={}))
    assert x64["CPU temperature"] == "sensors off" and "Drive temperature" not in x64


def test_waiting_for_the_sensors_does_not_stop_at_the_drive_on_an_x64_pc(monkeypatch):
    from app.frames import provision
    from app.ui.lhm_setup import wait_until_answering
    said = "drive_temperature; LibreHardwareMonitor shows no CPU sensors (its driver may be missing)"
    monkeypatch.setattr(LhmSource, "available", lambda self: (True, said))
    now = [0.0]
    wait = lambda: wait_until_answering(3, sleep=lambda s: now.__setitem__(0, now[0] + s), clock=lambda: now[0])
    monkeypatch.setattr(provision, "native_arch", lambda: "x64")
    assert wait() == said
    monkeypatch.setattr(provision, "native_arch", lambda: "arm64")
    assert wait() is None


def test_the_report_says_the_readings_came_from_windows():
    from app.test_report import render_test_report
    from tests.test_test_report import _export, _run
    runs = [_run(i, 19.3) for i in (1, 2, 3)]
    for r in runs:
        r["metrics"].update({"tel_cpu_clock_avg_avg": {"value": 2716.0}, "tel_board_power_avg": {"value": 25.9},
                             "tel_board_power_max": {"value": 26.0}})
    export = _export(runs)
    export["metric_summaries"] = {runs[0]["benchmark_name"]: {"tel_board_power_avg": {"min": 25.8, "mean": 25.9, "max": 26.0}}}
    page = render_test_report(export)
    said = html.unescape(page)
    assert "from Windows' own counters: CPU clock, GPU load, board power" in said and "Power (board's own meter)" in said
    assert "own counters" not in html.unescape(render_test_report(_export([_run(1, 19.3)])))


class _StuckZones:
    """Windows' counters; the temperature one never answers from its `last`-th read on (Dragon Q8B, 2026-12-28)."""

    def __init__(self, last):
        self.left, self.asked, self.release = last, 0, threading.Event()

    def __call__(self, paths):
        def read():
            if "zones" in paths:
                self.asked += 1
                self.left -= 1
                if self.left < 0:
                    self.release.wait(20)
            return {k: VALUES[k] for k in paths}
        return SimpleNamespace(read=read)


def _stuck(monkeypatch, last):
    monkeypatch.setattr(windows_arm, "ZONES_ANSWER_WITHIN", 0.2, raising=False)
    counters = _StuckZones(last)
    cards = lambda: [SimpleNamespace(vendor_id=0x4D4F4351, dedicated_total=0, luid=LUID)]
    return counters, lambda: WindowsArmSource(None, cards, counters, lambda: Q8B)


def test_a_temperature_counter_that_stops_answering_costs_only_the_temperature(monkeypatch):
    counters, new = _stuck(monkeypatch, 2)
    source, got = new(), []

    def use():
        source.available()
        got.extend([source.read(), source.read(), source.read()])
        later = new()                                   # the next test, and the cooling check before it
        got.extend([later.available(), later.read(), later.lost])
    thread = threading.Thread(target=use, daemon=True)
    thread.start()
    thread.join(5)
    counters.release.set()
    assert not thread.is_alive(), "it waits for Windows for ever"
    assert got[0]["cpu_temperature_hottest"] == (83.5, "C")
    rest = {"cpu_clock_avg", "gpu0_load", "board_power"}
    assert set(got[1]) == set(got[2]) == set(got[4]) == rest
    assert got[3][0] and "stopped answering" in got[3][1] and got[5].startswith("Temperature: not read, ")
    assert counters.asked == 3                          # never asked again


def test_the_line_goes_on_and_the_run_says_it(monkeypatch, tmp_path):
    from app.automation.runner import AutomationRunner, PlanItem
    from app.automation.workload import WorkloadResult
    from app.environment import conditions
    from app.telemetry import sources
    counters, new = _stuck(monkeypatch, 2)
    monkeypatch.setattr(sources, "default_sources", lambda *a, **k: [new()])
    stored = []
    db = SimpleNamespace(create_result=lambda *a, **k: stored.append((a[1], k["note"])) or len(stored),
                         save_result_series=lambda *a: None, add_metric=lambda *a, **k: None)

    def workload(wid):
        return SimpleNamespace(id=wid, display_name=wid, benchmark_type="cpu", is_test=False, version=lambda: "1",
                               run=lambda ctx: ctx.stop_event.wait(0.6) or WorkloadResult("completed", score=1.0))
    runner = AutomationRunner(db, 1, [PlanItem(workload(w), repetitions=1, warmup_runs=0) for w in ("one", "two")],
                              tmp_path, telemetry=lambda: TelemetrySampler([new()], interval_seconds=0.1),
                              cool=lambda stop, say: conditions.cool_down(stop, say))
    thread = threading.Thread(target=runner.run, daemon=True)
    thread.start()
    thread.join(10)
    counters.release.set()
    assert not thread.is_alive(), "the line stands still"
    assert [w for w, _ in stored] == ["one", "two"]
    assert all("Temperature: not read" in note for _, note in stored)
