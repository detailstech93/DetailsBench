import pytest
import threading

from app.automation.workload import RunContext
from app.report import render_session_report
from app.stress.workload import StressWorkload, stability


class FakePart:
    """A stress part: does `rate` units per tick (a list: one per tick), makes `errors`, may die at a tick."""

    def __init__(self, clock, rates, errors=0, dies_at=None, workers=None):
        self.clock, self.rates, self.err, self.dies_at = clock, rates, errors, dies_at
        self.started = self.stopped = False
        if workers:
            self.workers = workers

    def start(self):
        self.started = True
        return self

    def _tick(self):
        return int(self.clock.t)

    def read(self):
        done = sum(self.rates[:self._tick()])
        return done, self.err if self._tick() > 3 else 0

    def alive(self):
        dead = self.dies_at is not None and self._tick() >= self.dies_at
        return (0 if dead else self.workers) if hasattr(self, "workers") else not dead

    def stop(self):
        self.stopped = True


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


class TickEvent(threading.Event):
    """stop_event whose wait() moves the fake clock one second."""

    def __init__(self, clock, stop_at=None):
        super().__init__()
        self.clock, self.stop_at = clock, stop_at

    def wait(self, timeout=None):
        self.clock.t += 1
        return self.stop_at is not None and self.clock.t >= self.stop_at


def run(mode, tmp_path, cpu=None, gpu=None, minutes=1, stop_at=None):
    clock = Clock()
    parts = {"cpu": cpu(clock) if cpu else None, "gpu": gpu(clock) if gpu else None}
    wl = StressWorkload(mode, minutes=lambda: minutes, cpu_factory=lambda: parts["cpu"],
                        gpu_factory=lambda: parts["gpu"], clock=clock)
    result = wl.run(RunContext(output_dir=tmp_path, stop_event=TickEvent(clock, stop_at)))
    return result, parts


def test_stability_is_slowest_over_fastest_window():
    assert stability([100.0] * 60) == 100.0
    assert round(stability([50.0] * 10 + [100.0] * 30 + [90.0] * 20, window=10)) == 90   # ramp skipped, 10 % drop
    swings = [100.0, 100, 100, 100, 100, 86, 88, 90, 100, 100] * 18          # a laptop sharing out its power
    assert round(stability(swings, window=10)) >= 99 and round(stability(swings)) >= 99
    assert stability(swings[:120] + [80.0] * 90) < 90                           # a lasting drop still shows
    assert stability([1.0] * 5) is None
    # Windows ran new worker processes slower for their first 5 minutes (2026-12-03): a rise is not a fall
    assert stability([60.0] * 300 + [100.0] * 300) == 100.0
    assert round(stability([60.0] * 300 + [100.0] * 200 + [90.0] * 100)) == 90


def test_steady_cpu_is_stable_with_charts(tmp_path):
    result, parts = run("cpu", tmp_path, cpu=lambda c: FakePart(c, [500] * 190, workers=8), minutes=3)
    assert result.status == "completed" and result.score == 100.0 and result.unit == "%"
    assert result.metrics == {"stress_minutes": (3.0, "min"), "cpu_errors": (0.0, "count"),
                              "cpu_stability": (100.0, "%")}
    unit, points = result.series["cpu_work"]
    assert unit == "% of best second" and len(points) == 180 and all(v == 100.0 for _, v in points)
    assert "CPU stable" in result.note and parts["cpu"].stopped


def test_a_wrong_answer_is_not_stable_and_a_fall_is_speed_not_steady(tmp_path):
    rates = [100] * 90 + [80] * 100                              # 20 % slower once hot
    result, _ = run("both", tmp_path, cpu=lambda c: FakePart(c, [100] * 190, errors=3, workers=7),
                    gpu=lambda c: FakePart(c, rates), minutes=3)
    assert result.status == "completed" and round(result.score) == 80
    assert result.metrics["cpu_errors"] == (3.0, "count") and result.metrics["gpu_errors"] == (0.0, "count")
    assert "CPU NOT stable" in result.note and "GPU speed not steady" in result.note


def test_a_part_that_dies_fails_the_run_and_everything_stops(tmp_path):
    result, parts = run("both", tmp_path, cpu=lambda c: FakePart(c, [100] * 70, workers=4, dies_at=20),
                        gpu=lambda c: FakePart(c, [10] * 70))
    assert result.status == "failed" and result.score is None and "CPU stress stopped by itself" in result.error
    assert parts["cpu"].stopped and parts["gpu"].stopped


def test_progress_is_known_while_running_and_cleared_after(tmp_path):
    seen = []

    class Watching(FakePart):
        def read(self):
            seen.append(wl_ref[0].progress)
            return super().read()
    wl_ref = []
    clock = Clock()
    wl = StressWorkload("gpu", minutes=lambda: 1, gpu_factory=lambda: Watching(clock, [10] * 70), clock=clock)
    wl_ref.append(wl)
    wl.run(RunContext(output_dir=tmp_path, stop_event=TickEvent(clock)))
    assert seen[1] == (1 / 60, 59.0) and seen[-1] == (1.0, 0.0) and wl.progress is None


def test_stop_button_cancels(tmp_path):
    result, parts = run("gpu", tmp_path, gpu=lambda c: FakePart(c, [10] * 70), stop_at=5)
    assert result.status == "cancelled" and parts["gpu"].stopped


def test_a_part_that_cannot_start_fails(tmp_path):
    class Broken(FakePart):
        def start(self):
            raise RuntimeError("no GPU for compute")
    result, _ = run("gpu", tmp_path, gpu=lambda c: Broken(c, []))
    assert result.status == "failed" and "no GPU for compute" in result.error


def test_timeout_covers_the_minutes():
    assert StressWorkload("cpu", minutes=lambda: 10).timeout_seconds == 780


def _stress_export(metrics, series, status="completed"):
    run_ = {"benchmark_name": "stress_cpu_gpu", "benchmark_type": "stress", "status": status,
            "score": 99.0 if status == "completed" else None, "unit": "%", "run_index": 1, "is_warmup": False,
            "is_test": False, "note": "Stress: 10 min; CPU stable", "series": series,
            "metrics": {k: {"value": v, "unit": u} for k, (v, u) in metrics.items()}}
    summaries = {"tel_gpu0_power_avg": (150.4, "W"), "tel_gpu0_power_max": (171.0, "W")}
    return {"session": {"id": 1, "name": "s"}, "runs": [run_],
            "metric_summaries": {"stress_cpu_gpu": {k: {"unit": u, "count": 1, "mean": v, "min": v, "max": v,
                                                        "mixed_units": False} for k, (v, u) in summaries.items()}}}


def test_report_stress_verdict_numbers_and_charts():
    series = {"gpu_work": {"unit": "%", "points": [[1, 100], [2, 98], [3, 99]]},
              "tel_gpu0_power": {"unit": "W", "points": [[0.5, 120], [1.5, 160], [2.5, 171]]}}
    page = render_session_report(_stress_export({"cpu_stability": (99.2, "%"), "cpu_errors": (0, "count"),
                                                 "gpu_stability": (98.0, "%"), "gpu_errors": (0, "count")}, series))
    part = page[page.index("<h2>Stress tests"):]
    assert "CPU + GPU stress test" in part and ">Stable</div>" in part and "99 <span>%" in part
    assert "<td>GPU power</td><td>-</td><td>150 W</td><td>171 W</td>" in part
    assert part.count("<svg") == 2 and "Power&#58; GPU" in part
    for bad in ("<script", "http://", "https://", "src=", "@import"):
        assert bad not in page
    unstable = render_session_report(_stress_export({"cpu_stability": (99.0, "%"), "cpu_errors": (2, "count")}, {}))
    assert ">Not stable</div>" in unstable and "No readings over time" in unstable
    slow = render_session_report(_stress_export({"cpu_stability": (94.0, "%"), "cpu_errors": (0, "count")}, {}))
    assert ">Speed dropped</div>" in slow and ">Not stable</div>" not in slow
    failed = render_session_report(_stress_export({}, {}, status="failed"))
    assert "did not finish" in failed


def test_series_round_trip_only_for_completed_runs(tmp_path):
    import pytest
    from app.database import Database
    db = Database(str(tmp_path / "t.db"))
    sid = db.create_session("s")
    done = db.create_result(sid, "stress_cpu", "stress", 99.0, unit="%", status="completed")
    assert db.save_result_series(done, {"cpu_work": ("%", [(1, 100.0), (2, float("nan")), (3, 98.5)])}) == 1
    assert db.get_result_series(done) == {"cpu_work": {"unit": "%", "points": [[1.0, 100.0], [3.0, 98.5]]}}
    failed = db.create_result(sid, "stress_cpu", "stress", None, unit="%", status="failed")
    with pytest.raises(ValueError):
        db.save_result_series(failed, {"cpu_work": ("%", [(1, 1.0)])})


def test_longer_runs_leave_out_their_first_minute():
    from app.stress.workload import warm_up_seconds
    assert warm_up_seconds(60) == 10 and warm_up_seconds(180) == 60
    work = [50.0] * 60 + [100.0] * 120                        # power shared out in the first minute, then steady
    assert stability(work) == 100.0


def test_stress_tests_can_be_written_in_a_session_manifest():
    # the Tests screen asks every workload for its program when it creates the session
    from app.stress.workload import stress_workloads
    for wl in stress_workloads():
        assert wl.executable() == (None, "built in") and wl.version() is None


def test_a_stress_test_runs_once_without_warm_up_whatever_the_profile():
    from types import SimpleNamespace
    from app.ui.automation_panel import AutomationPanel
    plan = AutomationPanel.build_plan(None, [StressWorkload("cpu", minutes=lambda: 10)],
                                      SimpleNamespace(warmup_runs=1, repetitions=3))
    assert (plan[0].warmup_runs, plan[0].repetitions) == (0, 1)


def test_a_run_under_three_minutes_is_not_judged_unless_it_gave_wrong_answers(tmp_path):
    rates = [100] * 30 + [60] * 40                               # the laptop shares out its power: CPU slows down
    result, _ = run("cpu", tmp_path, cpu=lambda c: FakePart(c, rates, workers=8))
    assert result.metrics["stress_minutes"] == (1.0, "min") and "too short to judge" in result.note
    page = render_session_report(_stress_export({"cpu_stability": (60.0, "%"), "cpu_errors": (0, "count"),
                                                 "stress_minutes": (1.0, "min")}, {}))
    assert ">Too short<" in page and ">Not stable</div>" not in page
    wrong = render_session_report(_stress_export({"cpu_stability": (99.0, "%"), "cpu_errors": (1, "count"),
                                                  "stress_minutes": (1.0, "min")}, {}))
    assert ">Not stable</div>" in wrong


def test_gpu_pass_size_ignores_the_fixed_cost_and_hiccups():
    from app.stress.gpu import pass_loops
    now = [0.0]
    calls = [0]

    def one_pass(loops):                     # 40 ms fixed CPU-side cost, 1 us per loop, every 4th pass a hiccup
        calls[0] += 1
        now[0] += 0.040 + loops * 1e-6 + (0.5 if calls[0] % 4 == 0 else 0.0)
    loops = pass_loops(one_pass, 0.25, clock=lambda: now[0])
    assert 240_000 <= loops <= 260_000       # 0.25 s of GPU work, not 0.25 s including the fixed cost


def test_memory_patterns_flip_every_bit_every_other_pass():
    from itertools import islice
    from app.stress.memory import ALL_BITS, masks
    m = list(islice(masks(1), 6))
    assert m[0] == 0 and m[1] == ALL_BITS and m[3] == m[2] ^ ALL_BITS and m[5] == m[4] ^ ALL_BITS
    assert len({m[2], m[4]}) == 2 and all(0 <= x <= ALL_BITS for x in m)


class _StopAfter:
    def __init__(self, calls):
        self.calls = calls

    def is_set(self):
        self.calls -= 1
        return self.calls < 0


def _memory_parts():
    import multiprocessing as mp
    return mp.Array("q", 1), mp.Array("q", 1), mp.Value("b", 0)


def test_memory_worker_checks_every_word_up_and_down(monkeypatch):
    import numpy as np
    from app.stress import memory
    monkeypatch.setattr(memory, "BLOCK_WORDS", 1024)
    monkeypatch.setattr(memory, "CHUNK_WORDS", 256)
    counts, errors, short = _memory_parts()
    memory._worker(0, 4096 + 100, _StopAfter(30), counts, errors, short)    # an uneven last piece too
    assert counts[0] >= 20 and errors[0] == 0 and short.value == 0
    buf = np.arange(4096, dtype=np.uint64)
    ref, tmp = np.arange(256, dtype=np.uint64), np.empty(256, dtype=np.uint64)
    assert memory._sweep(buf, 0, 7, ref, tmp, True, counts, errors, 0, _StopAfter(99))
    assert errors[0] == 0 and int(buf[5]) == 5 ^ 7                         # the next pattern is written


def test_memory_worker_counts_each_wrong_word_and_repairs_it(monkeypatch):
    import numpy as np
    from app.stress import memory
    monkeypatch.setattr(memory, "BLOCK_WORDS", 1024)
    monkeypatch.setattr(memory, "CHUNK_WORDS", 256)
    counts, errors, short = _memory_parts()
    buf = np.arange(2048, dtype=np.uint64)
    buf[10] ^= np.uint64(1 << 40)                                           # one flipped bit
    buf[1500] = np.uint64(3)                                                # one word written to the wrong place
    ref, tmp = np.arange(256, dtype=np.uint64), np.empty(256, dtype=np.uint64)
    memory._sweep(buf, 0, memory.ALL_BITS, ref, tmp, False, counts, errors, 0, _StopAfter(99))
    assert errors[0] == 2
    memory._sweep(buf, memory.ALL_BITS, 0, ref, tmp, True, counts, errors, 0, _StopAfter(99))
    assert errors[0] == 2 and np.array_equal(buf, np.arange(2048, dtype=np.uint64))


def test_memory_stress_passes_by_wrong_words_with_speed_as_information(tmp_path):
    clock = Clock()
    rates = [400] * 120 + [300] * 70                                         # the speed drops: still PASS
    part = FakePart(clock, rates, workers=8)
    part.gigabytes, part.total_gb, part.gb_per_unit, part.passes = 15.5, 31.0, 0.125, 12
    wl = StressWorkload("memory", minutes=lambda: 3, memory_factory=lambda: part, clock=clock)
    result = wl.run(RunContext(output_dir=tmp_path, stop_event=TickEvent(clock)))
    assert result.status == "completed" and result.unit == "GB/s" and part.stopped
    assert result.metrics["memory_errors"] == (0.0, "count") and result.metrics["memory_share"] == (50.0, "%")
    assert result.metrics["memory_passes"] == (12.0, "count") and round(result.metrics["memory_steadiness"][0]) == 75
    assert "15.5 GB of RAM checked (50 % of 31 GB)" in result.note and "MEMORY PASS: 0 wrong words" in result.note
    unit, points = result.series["memory_work"]
    assert unit == "GB/s" and points[5][1] == 50.0 and wl.id == "stress_memory"
    part.err = 2
    clock.t = 0
    failed = wl.run(RunContext(output_dir=tmp_path, stop_event=TickEvent(clock)))
    assert "MEMORY FAIL: 2 wrong words" in failed.note and failed.metrics["memory_errors"] == (2.0, "count")


def test_report_shows_memory_stress_like_memtest86():
    series = {"memory_work": {"unit": "GB/s", "points": [[1, 70], [2, 69], [3, 71]]},
              "tel_ram_used_gib": {"unit": "GiB", "points": [[1, 80], [2, 83], [3, 83]]},
              "tel_cpu_package_power": {"unit": "W", "points": [[1, 100], [2, 102], [3, 101]]},
              "tel_gpu0_power": {"unit": "W", "points": [[1, 10], [2, 12], [3, 11]]}}
    export = _stress_export({"memory_errors": (0, "count"), "memory_gbps": (70.2, "GB/s"), "memory_gb": (69.0, "GB"),
                             "memory_share": (72.0, "%"), "memory_passes": (36, "count"),
                             "memory_steadiness": (83.0, "%")}, series)
    export["runs"][0]["benchmark_name"] = "stress_memory"
    page = render_session_report(export)
    part = page[page.index("<h2>Stress tests"):]
    assert "Memory (RAM) stress test" in part and ">PASS</div>" in part and "Not stable" not in part
    assert "69.0 <span>GB</span> <span>(72 %)</span>" in part and "70.2 <span>GB/s" in part and ">36</div>" in part
    assert "Speed steadiness (info)" in part and part.count("<svg") == 3
    assert part.index("Memory checked each second") < part.index("The processor running the test")
    export["runs"][0]["metrics"]["memory_errors"]["value"] = 3
    assert ">FAIL</div>" in render_session_report(export)


def test_memory_stress_goes_with_the_memory():
    from app.library import attribution as at
    from tests.test_library_attribution import LAPTOP
    a = at.attribute("stress_memory", "stress", LAPTOP)
    assert a["part"] == "memory" and a["library"] and not a["ranked"]


def test_memory_run_is_void_when_its_buffer_leaves_the_ram(monkeypatch):
    import psutil
    from types import SimpleNamespace
    from app.stress.memory import MemoryStress
    stress = MemoryStress(2, 2 * 64 * 2 ** 20)                              # 64 MB a worker, never started
    stress._procs = [SimpleNamespace(pid=1, is_alive=lambda: True), SimpleNamespace(pid=2, is_alive=lambda: True)]
    held = {1: 64 * 2 ** 20, 2: 10 * 2 ** 20}
    monkeypatch.setattr(psutil, "Process", lambda pid: SimpleNamespace(
        memory_info=lambda: SimpleNamespace(rss=held[pid])))
    assert stress.alive() == 2 and stress.failure is None                    # worker 2 still filling its buffer
    stress._counts[0] = stress._counts[1] = 1
    assert stress.alive() == 0 and "left the RAM" in stress.failure and stress.total_gb > 0
    held[2] = 64 * 2 ** 20
    assert stress.alive() == 0                                               # stays void


def test_what_held_it_back_from_the_driver_and_the_sensors():
    from app.telemetry.lhm import LhmSensor
    from app.telemetry.nvidia_smi import parse_query_output
    from app.telemetry.sources import lhm_cpu_reading
    line = "0, GPU, 83, 2200, 14001, 174.6, 100, 900, 24463, 175.00, Active, Not Active, Not Active, Active"
    gpu = parse_query_output(line).gpus[0]
    assert (gpu.power_limit_w, gpu.limit_power, gpu.limit_heat) == (175.0, True, True)
    old = parse_query_output("0, GPU, 43, 240, 405, 10.5, 0, 822, 24463").gpus[0]      # older reading still read
    assert old.vram_total_mib == 24463 and old.limit_power is None
    sensors = [LhmSensor(f"/intelcpu/0/temperature/{i}", "/intelcpu/0", "CPU", n, "Temperature", v, "C")
               for i, (n, v) in enumerate([("P-Core #1", 99.0), ("P-Core #1 Distance to TjMax", 1.0),
                                           ("E-Core #1 Distance to TjMax", 9.0)])]
    r = lhm_cpu_reading(sensors)
    assert r["cpu_temperature_hottest"] == (99.0, "C") and r["cpu_tjmax_distance"] == (1.0, "C")
    assert r["cpu_at_heat_limit"] == (1.0, "share")


def test_a_cpu_temperature_of_zero_is_a_failed_read():
    """ASUS TUF A15 (Ryzen 7 6800H), 2026-12-30: 0 C as the lowest of four loaded tests."""
    from app.telemetry.lhm import LhmSensor
    from app.telemetry.sources import lhm_cpu_reading

    def tctl(value):
        return [LhmSensor("/amdcpu/0/temperature/2", "/amdcpu/0", "CPU", "Core (Tctl/Tdie)", "Temperature", value, "C")]
    assert "cpu_temperature_hottest" not in lhm_cpu_reading(tctl(0.0))
    assert lhm_cpu_reading(tctl(89.0))["cpu_temperature_hottest"] == (89.0, "C")


def test_linux_reads_the_cpu_power_limit():
    from tests.test_lhm_provision import FakeSys
    fs = FakeSys({"intel-rapl:0": ("package-0", 0, 10**12)})
    fs.files["/rapl/intel-rapl:0/constraint_0_power_limit_uw"] = "55000000"
    t = [0.0]
    src = fs.source(clock=lambda: t[0])
    src.read()
    t[0] = 1.0
    fs.files["/rapl/intel-rapl:0/energy_uj"] = "54000000"
    r = src.read()
    assert r["cpu_power_limit"] == (55.0, "W") and r["cpu_at_power_limit"] == (1.0, "share")


def test_lowest_skips_the_start_and_a_steady_power_is_seen():
    from app.telemetry.sampler import TelemetryResult, summarize
    flat = [(float(t), {"cpu_load": (100.0, "%"), "cpu_package_power": (20.0 if t < 10 else 149.0, "W")})
            for t in range(90)]
    out = summarize(TelemetryResult(samples=flat))
    assert out["tel_cpu_package_power_min"] == (149.0, "W") and out["tel_cpu_power_steady_share"][0] == 100.0
    wavy = [(float(t), {"cpu_load": (100.0, "%"), "cpu_package_power": (100.0 + 8 * (t % 3), "W")})
            for t in range(90)]
    assert summarize(TelemetryResult(samples=wavy))["tel_cpu_power_steady_share"][0] < 50


def _held(readings, parts):
    from app.report import _held_back
    return _held_back({k: {"mean": v, "min": v, "max": v} for k, v in readings.items()}, parts)


def test_report_says_what_held_each_part_back():
    heat = _held({"tel_cpu_package_power_avg": 120, "tel_cpu_temperature_hottest_max": 100,
                  "tel_cpu_at_heat_limit_avg": 0.4}, ["cpu"])
    assert "CPU: slowed by heat" in heat and "40 % of the time" in heat
    cap = _held({"tel_gpu0_power_avg": 174, "tel_gpu0_limit_power_avg": 0.9, "tel_gpu0_power_limit_min": 175,
                 "tel_gpu0_power_limit_max": 175,
                 "tel_gpu0_limit_heat_avg": 0.0, "tel_gpu0_temperature_max": 80}, ["gpu"])
    assert "GPU: power limit." in cap and "its limit of 175 W 90 %" in cap
    steady = _held({"tel_cpu_package_power_avg": 149, "tel_cpu_power_steady_share": 96,
                    "tel_cpu_at_heat_limit_avg": 0.0}, ["cpu"])
    assert "read from its steady power" in steady and "limit itself was not read" in steady and "Windows" not in steady
    free = _held({"tel_cpu_package_power_avg": 102, "tel_cpu_power_steady_share": 30,
                  "tel_cpu_temperature_hottest_max": 90, "tel_cpu_at_heat_limit_avg": 0.0}, ["cpu"])
    assert "CPU: nothing held it back" in free and "102 W on average, hottest 90" in free
    assert "not measured" in _held({}, ["cpu"])
    # no limit was read: never "nothing" (Windows ARM, 2026-12-28: 94 C and a clock that had fallen)
    blind = _held({"tel_cpu_temperature_hottest_max": 96, "tel_cpu_clock_avg_avg": 2360,
                   "tel_cpu_clock_avg_max": 2720}, ["cpu"])
    assert "nothing held it back" not in blind and "CPU: not known." in blind
    assert "2.36 GHz on average, 2.72 GHz at its highest" in blind and "hottest 96" in blind

    moved = _held({"tel_cpu_package_power_avg": 116, "tel_cpu_package_power_min": 33, "tel_cpu_package_power_max": 140,
                   "tel_cpu_load_avg": 98, "tel_cpu_power_steady_share": 56, "tel_cpu_at_heat_limit_avg": 0.0,
                   "tel_cpu_temperature_hottest_max": 96}, ["cpu"])
    assert "CPU: no clear limit seen" in moved and "between 33 and 140 W" in moved
    assert "Windows" not in moved
    boost = _held({"tel_gpu0_power_avg": 11, "tel_gpu0_limit_power_avg": 0.0, "tel_gpu0_limit_heat_avg": 0.0,
                   "tel_gpu0_power_limit_min": 130, "tel_gpu0_power_limit_max": 175}, ["gpu"])
    assert "GPU: nothing held it back" in boost and "its power limit: 130-175 W" in boost


def test_a_benchmark_reads_its_busy_seconds_only():
    from app.report import _during_test
    load = [[t, 100.0 if t % 10 < 6 else 2.0] for t in range(60)]                  # parts with pauses between
    power = [[t, (140.0 if t % 20 < 10 else 100.0) if t % 10 < 6 else 15.0] for t in range(60)]   # parts differ
    run = {"benchmark_type": "cpu", "series": {"tel_cpu_load": {"points": load},
                                               "tel_cpu_package_power": {"points": power}}}
    html = _during_test(run, {"tel_ram_used_avg": {"mean": 20}})
    assert "the 36 seconds the processor was working" in html and "of 60" in html
    assert "<td>CPU power</td><td>100 W</td><td>120 W</td><td>140 W</td>" in html
    assert "CPU: no limit seen" in html and "RAM used" not in html                 # not kept per second: left out
    old = _during_test({"benchmark_type": "cpu"}, {"tel_cpu_package_power_avg": {"mean": 50},
                                                   "tel_cpu_package_power_max": {"max": 90}})
    assert "<th>Lowest</th>" not in old and "<td>CPU power</td><td>50 W</td><td>90 W</td>" in old
    assert _during_test({"benchmark_type": "storage", "series": run["series"]}, {}).count("Lowest") == 0


def test_a_game_reads_every_second_of_its_benchmark_scene():
    from app.report import _during_test
    fps = [[t + 0.5, 90.0] for t in range(10, 40)]
    load = [[t, 40.0 if t % 2 else 99.0] for t in range(0, 60)]                    # CPU-bound seconds count too
    power = [[t, 120.0 + t] for t in range(0, 60)]
    run = {"benchmark_type": "game", "series": {"fps": {"points": fps}, "tel_gpu0_load": {"points": load},
                                                "tel_gpu0_power": {"points": power},
                                                "tel_gpu0_limit_heat": {"points": [[t, 0.0] for t in range(60)]}}}
    html = _during_test(run, {}, scene=True)
    assert "the 31 seconds of the benchmark scene" in html and "GPU: no limit seen" in html
    assert "<td>GPU load</td><td>40 %</td>" in html and "<td>GPU power</td><td>130 W</td>" in html


def test_the_busiest_drive_is_read_on_windows_and_linux():
    from app.telemetry.lhm import LhmSensor
    from app.telemetry.sources import NvmeDriveSource, lhm_drive_reading

    def sensor(hw, kind, name, value):
        return LhmSensor(f"{hw}/{name}", hw, "drive", name, kind, value, "")
    sensors = [sensor("/nvme/0", "Temperature", "Composite Temperature", 47.0),
               sensor("/nvme/0", "Temperature", "Warning Temperature", 85.0),
               sensor("/nvme/0", "Load", "Total Activity", 2.0),
               sensor("/nvme/1", "Temperature", "Composite Temperature", 76.0),
               sensor("/nvme/1", "Temperature", "Temperature #2", 80.0),
               sensor("/nvme/1", "Temperature", "Warning Temperature", 74.0),
               sensor("/nvme/1", "Temperature", "Critical Temperature", 79.0),
               sensor("/nvme/1", "Load", "Total Activity", 100.0)]
    assert lhm_drive_reading(sensors) == {"drive_activity": (100.0, "%"), "drive_temperature": (76.0, "C"),
                                          "drive_warning_temperature": (74.0, "C"), "drive_at_heat_limit": (1.0, "share")}
    files = {"/h/hwmon3/name": "nvme\n", "/h/hwmon3/temp1_input": "52850\n", "/h/hwmon3/temp1_max": "84850\n",
             "/h/hwmon1/name": "coretemp\n", "/b/nvme0n1/stat": " ".join(["0"] * 9 + ["1000"] + ["0"] * 7)}
    dirs = {"/h": ["hwmon1", "hwmon3"], "/b": ["nvme0n1", "sda"]}
    t = [0.0]
    src = NvmeDriveSource("/h", "/b", clock=lambda: t[0], listdir=lambda p: dirs[p],
                          read_text=lambda p: files[p], realpath=lambda p: "/sys/devices/pci/nvme/nvme0")
    assert src.available() == (True, "1 NVMe drive(s)") and src.read() == {}          # activity needs two reads
    t[0] = 2.0
    files["/b/nvme0n1/stat"] = " ".join(["0"] * 9 + ["2600"] + ["0"] * 7)            # 1.6 s busy of 2 s
    r = src.read()
    assert r["drive_activity"][0] == pytest.approx(80.0) and r["drive_temperature"] == (52.85, "C")
    assert r["drive_warning_temperature"] == (84.85, "C") and r["drive_at_heat_limit"] == (0.0, "share")


def test_storage_report_says_whether_the_drive_slowed_from_heat():
    from app.report import _during_test
    act = [[t, 100.0 if 5 <= t < 45 else 0.0] for t in range(50)]
    temp = [[t, 60.0 + t * 0.4] for t in range(50)]
    hot = [[t, 1.0 if 60.0 + t * 0.4 >= 74 else 0.0] for t in range(50)]
    run = {"benchmark_type": "storage", "series": {"tel_drive_activity": {"points": act},
                                                   "tel_drive_temperature": {"points": temp},
                                                   "tel_drive_warning_temperature": {"points": [[t, 74.0] for t in range(50)]},
                                                   "tel_drive_at_heat_limit": {"points": hot}}}
    html = _during_test(run, {})
    assert "the 40 seconds the drive was working" in html and "Drive: slowed by heat" in html
    assert "it slows itself at 74" in html and "<td>Drive temperature</td><td>62" in html


def test_drive_stress_catches_a_block_read_back_wrong(monkeypatch):
    from app.stress import drive
    monkeypatch.setattr(drive, "BLOCK", 4096)
    store = {}

    class MemFile:
        def __init__(self, path):
            pass

        def io(self, buf, block, write):
            if write:
                store[block] = bytes(buf)
            else:
                data = bytearray(store[block])
                if block == 2:
                    data[100] ^= 1                                  # one bit flipped on the drive
                buf[:] = bytes(data)

        def close(self):
            pass

    monkeypatch.setattr(drive, "_File", MemFile)
    s = drive.DriveStress("unused", size_bytes=4 * 4096)
    s._stop.is_set = lambda calls=[0]: calls.__setitem__(0, calls[0] + 1) or calls[0] > 40
    s._run()
    moved, errors = s.read()
    assert s.failure is None and errors >= 3 and s.written >= 4 * 4096     # each of 3 reads of block 2 caught
    want = bytearray(4096)
    drive.fill(want, 1, 1)
    import numpy as np
    first = int(np.frombuffer(bytes(want), dtype=np.uint64)[0])
    assert first == (512 ^ (2 ** 64 - 1))                    # block 1 starts at word 512; odd passes inverted


def test_drive_test_size_leaves_free_space():
    from app.stress.drive import BLOCK, MAX_BYTES, test_size
    assert test_size(1000 * 1024 ** 3) == MAX_BYTES
    assert test_size(20 * 1024 ** 3) == 4 * 1024 ** 3 // BLOCK * BLOCK
    assert test_size(4 * 1024 ** 3) == 0


def test_drive_stress_passes_by_wrong_blocks_with_speed_and_wear(tmp_path):
    clock = Clock()
    part = FakePart(clock, [900] * 200)
    part.gigabytes, part.written = 16.0, 40 * 1024 ** 3
    wl = StressWorkload("drive", minutes=lambda: 3, drive_factory=lambda: part, clock=clock)
    result = wl.run(RunContext(output_dir=tmp_path, stop_event=TickEvent(clock)))
    assert result.status == "completed" and result.unit == "MB/s" and result.score == 900 and part.stopped
    assert "DRIVE PASS: 0 blocks read back wrong, 900 MB/s" in result.note and "40 GB written" in result.note
    assert wl.id == "stress_drive" and result.series["drive_work"][1][3][1] == 900.0
    part.err, clock.t = 1, 0
    assert "DRIVE FAIL: 1 blocks" in wl.run(RunContext(output_dir=tmp_path, stop_event=TickEvent(clock))).note


def test_whole_system_stress_judges_cpu_gpu_and_the_ram(tmp_path):
    clock = Clock()
    mem = FakePart(clock, [400] * 200, workers=4)
    mem.gigabytes, mem.total_gb, mem.gb_per_unit = 40.0, 64.0, 0.125
    wl = StressWorkload("system", minutes=lambda: 3, clock=clock, memory_factory=lambda: mem,
                        cpu_factory=lambda: FakePart(clock, [100] * 200, workers=4),
                        gpu_factory=lambda: FakePart(clock, [50] * 200))
    result = wl.run(RunContext(output_dir=tmp_path, stop_event=TickEvent(clock)))
    assert result.status == "completed" and result.unit == "%" and wl.id == "stress_system"
    assert result.metrics["cpu_stability"][0] == 100 and result.metrics["gpu_stability"][0] == 100
    assert result.metrics["memory_errors"] == (0.0, "count") and result.metrics["memory_gbps"] == (50.0, "GB/s")
    assert "MEMORY PASS" in result.note and "CPU stable" in result.note and "memory_work" in result.series
    series = {"memory_work": {"unit": "GB/s", "points": [[1, 50], [2, 50]]}}
    export = _stress_export({k: v for k, v in result.metrics.items()}, series)
    export["runs"][0]["benchmark_name"] = "stress_system"
    part = render_session_report(export)
    part = part[part.index("<h2>Stress tests"):]
    assert "Whole system stress test" in part and ">Stable</div>" in part and ">PASS</div>" in part
    export["runs"][0]["metrics"]["memory_errors"]["value"] = 2
    assert ">Not stable</div>" in render_session_report(export)


def test_report_shows_drive_stress_like_h2testw():
    series = {"drive_work": {"unit": "MB/s", "points": [[1, 900], [2, 880], [3, 910]]},
              "tel_drive_temperature": {"unit": "C", "points": [[1, 50], [2, 60], [3, 66]]}}
    export = _stress_export({"drive_errors": (0, "count"), "drive_mbps": (897, "MB/s"), "drive_test_gb": (16, "GB"),
                             "drive_written_gb": (40, "GB")}, series)
    export["runs"][0]["benchmark_name"] = "stress_drive"
    page = render_session_report(export)
    part = page[page.index("<h2>Stress tests"):]
    assert "Drive stress test" in part and ">PASS</div>" in part and "897 <span>MB/s" in part
    assert "40 <span>GB</span>" in part and part.count("<svg") == 2 and "Drive:" in part
    export["runs"][0]["metrics"]["drive_errors"]["value"] = 1
    assert ">FAIL</div>" in render_session_report(export)


def test_drive_and_system_stress_go_with_their_parts():
    from app.library import attribution as at
    from tests.test_library_attribution import LAPTOP
    assert at.attribute("stress_system", "stress", LAPTOP)["part"] == "system"
    drive = at.attribute("stress_drive", "stress", LAPTOP)
    assert drive["part"] in ("storage", None) and not drive["ranked"]


def test_a_drive_test_file_left_by_a_closed_app_is_removed_but_never_one_in_use(tmp_path):
    from app.stress import drive
    left = tmp_path / drive.FILE_NAME
    left.write_bytes(b"x" * 1000)
    (tmp_path / "other.bin").write_bytes(b"keep")
    drive._IN_USE.add(str(left))
    try:
        assert drive.remove_leftover(str(tmp_path)) == 0 and left.exists()      # a test is using it
    finally:
        drive._IN_USE.discard(str(left))
    assert drive.remove_leftover(str(tmp_path)) == 1000 and not left.exists()
    assert (tmp_path / "other.bin").exists() and drive.remove_leftover(str(tmp_path)) == 0


def test_busy_readings_match_a_thinned_out_runs_readings_by_nearest_time():
    """A long run's readings are thinned to one every ~3 s, each series with its own times (Cinebench 2026, session
    168: its power matched none of its load times, and the report said the CPU was not measured)."""
    from app.report import _busy_readings
    load = [[1.2 + 3 * i, 99.0 if 5 <= i < 95 else 10.0] for i in range(100)]
    power = [[0.7 + 3 * i, 120.0 if 5 <= i < 95 else 30.0] for i in range(100)]
    run = {"series": {"tel_cpu_load": {"points": load}, "tel_cpu_package_power": {"points": power}}}
    readings, busy, total = _busy_readings(run, ["cpu"])
    assert readings["tel_cpu_package_power_avg"]["mean"] == 120.0 and (busy, total) == (270, 300)


def test_full_speed_is_windows_only(monkeypatch):
    """Windows' power throttling is turned off in each worker (2026-12-03); elsewhere nothing is called."""
    import app.stress.cpu as cpu
    monkeypatch.setattr(cpu.os, "name", "posix")
    assert cpu.full_speed() is True


def test_cpu_worker_catches_a_wrong_answer():
    """The worker writes each answer into the same memory (2026-12-03) and still compares every bit."""
    import time
    import numpy as np
    import app.stress.cpu as cpu
    bad = np.zeros(cpu.SIZE * cpu.SIZE).tobytes()
    for expected, wrong in ((None, False), (bad, True)):     # None: the reference made like the app's, one thread
        s = cpu.CpuStress(1).start(expected=expected)
        end = time.monotonic() + 30
        while s.read()[0] < 20 and time.monotonic() < end:
            time.sleep(0.1)
        s.stop()
        answers, errors = s.read()
        assert answers >= 20 and (errors > 0) == wrong
