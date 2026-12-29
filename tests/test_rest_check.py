"""The rest check before a run (owner 2026-12-02): each program's share, the countdown and the locked screen, and
who starts programs when WmiPrvSE is busy (no program is named as its asker: owner 2026-12-02)."""

from types import SimpleNamespace

from app.environment import conditions
from app.environment.conditions import timed_check     # the real one: conftest stubs conditions.timed_check


class Src:
    def __init__(self, reads):
        self.reads = iter(reads)

    def available(self):
        return True, ""

    def read(self):
        return next(self.reads)


def test_the_rest_check_keeps_each_programs_middle_and_flags_over_two_percent():
    reads = [{"cpu_other": (8.0, "%"), "cpu_other_WmiPrvSE.exe": (4.1, "%"), "cpu_other_chrome.exe": (2.5, "%")},
             {"cpu_other": (7.0, "%"), "cpu_other_WmiPrvSE.exe": (4.0, "%")},
             {"cpu_other": (9.0, "%"), "cpu_other_WmiPrvSE.exe": (4.2, "%")}]
    rest, programs = conditions.other_rest(Src(reads), reads=3, sleep=lambda s: None)
    assert rest == 8.0
    assert programs == {"WmiPrvSE.exe": 4.1}          # chrome was busy in one read of three: its middle is 0
    item = conditions.rest_item(rest, programs)
    assert not item["ok"] and "WmiPrvSE.exe 4.1%" in item["value"] and "keeps asking it" in item["advice"]
    assert conditions.rest_item(1.5, {})["ok"]
    now = timed_check(idle=lambda: (rest, programs), screen=lambda: None, power_limit=lambda: None,
                      fs=lambda: None, mesa=lambda: None, platform="none")
    assert now["other_cpu_idle"] == 8.0 and now["other_cpu_idle_programs"] == programs


def test_over_the_limit_the_biggest_programs_are_named_even_when_each_is_small():
    """TUF A15, 2026-12-29: "2.5% of the CPU" named nothing; Claude's processes were each under the naming share."""
    from app.telemetry.other_programs import OtherProgramsSource
    now = [0.0]
    ps = SimpleNamespace(cpu_count=lambda: 10, cpu_times=lambda percpu=False: [], Process=None,
                         process_iter=lambda *a: [])

    def times():                        # 0.9% + 0.9% + 0.3% + 0.2% + 0.02% + 0.3% of ten cores each second
        t = now[0]
        return {1: ("claude.exe", 0.09 * t), 2: ("claude.exe", 0.09 * t), 3: ("a.exe", 0.03 * t),
                4: ("WmiPrvSE.exe", 0.02 * t), 5: ("b.exe", 0.002 * t), 6: ("a.exe", 0.03 * t)}
    source = OtherProgramsSource(ps, times=times, foreground=lambda: None, own_pid=99, clock=lambda: now[0],
                                 platform_name="win32")
    source._test_pids, source._core_times = lambda: set(), lambda: None
    rest, programs = conditions.other_rest(source, reads=3, sleep=lambda s: now.__setitem__(0, now[0] + 1))
    assert rest == 2.6 and programs == {"claude.exe": 1.8, "a.exe": 0.6, "WmiPrvSE.exe": 0.2}
    item = conditions.rest_item(rest, programs)
    assert "claude.exe 1.8%" in item["value"] and "WMI host" not in item["advice"]      # 0.2% is not a busy WMI


def test_programs_that_start_at_rest_are_counted_by_who_starts_them():
    pids = [[1, 2], [1, 2, 10, 11], [1, 2, 10, 11, 12], [1, 2, 12, 13]]
    parents = {10: 5, 11: 5, 12: 6}
    names = {5: "claude.exe", 6: "explorer.exe"}

    def process(pid):
        if pid in parents:
            return SimpleNamespace(ppid=lambda: parents[pid])
        if pid in names:
            return SimpleNamespace(name=lambda: names[pid])
        raise ProcessLookupError(pid)               # 13: gone before it was named
    s = conditions.Starts(pids=lambda: pids.pop(0) if len(pids) > 1 else pids[0], process=process)
    seen = []
    reads = [{"cpu_other": (1.0, "%")}] * 2
    conditions.other_rest(Src(reads), reads=2, sleep=lambda t: seen.append(t), starts=s)
    assert seen == [0.05] * 40                      # looked 20 times a second
    assert s.by == {"claude.exe": 2, "explorer.exe": 1, "?": 1}
    assert s.summary(2.0) == {"per_s": 2.0, "top": "claude.exe", "top_per_s": 1.0}


def test_a_busy_wmi_host_names_who_starts_programs():
    starts = {"per_s": 1.7, "top": "claude.exe", "top_per_s": 0.9}
    advice = conditions.rest_item(5.0, {"WmiPrvSE.exe": 4.1}, starts)["advice"]
    assert "keeps asking it" in advice and "Adobe" not in advice
    assert "1.7 programs a second started at rest, most by claude.exe (0.9 a second)" in advice
    quiet = conditions.rest_item(5.0, {"WmiPrvSE.exe": 4.1}, {"per_s": 0.1, "top": None, "top_per_s": 0})
    assert "a second" not in quiet["advice"]
    assert "a second" not in conditions.rest_item(5.0, {"chrome.exe": 4.0}, starts)["advice"]


def test_the_rest_check_counts_down_while_it_measures():
    left = []
    reads = [{"cpu_other": (1.0, "%")}] * 3
    conditions.other_rest(Src(reads), reads=3, sleep=lambda s: None, tick=left.append)
    assert left == [3, 2, 1]


def test_the_tests_screen_is_locked_while_the_pc_is_measured_at_rest():
    from types import SimpleNamespace
    from app.ui.tests_page import rest_done, resting

    class Page:
        busy = False
        progress_label = SimpleNamespace(setText=lambda t: None)
        progress_bar = SimpleNamespace(setRange=lambda a, b: None, setValue=lambda v: None)
        percent_label = elapsed_label = SimpleNamespace(setText=lambda t: None)
        stop_btn = SimpleNamespace(setEnabled=lambda on: None, text=lambda: "Stop", setText=lambda t: None)
        skip_btn = SimpleNamespace(setEnabled=lambda on: None)
        progress_box = SimpleNamespace(setVisible=lambda on: None)

        def set_busy(self, busy):
            self.busy = busy

        def show_marks(self, marks):
            self.marks = marks
    page, panel = Page(), SimpleNamespace()
    status = {"text": ""}
    label = SimpleNamespace(setText=lambda t: status.update(text=t), text=lambda: status["text"])
    window = SimpleNamespace(tests_page=page, status_label=label)
    resting(window, ["cinebench_2026"], panel)(30)
    assert page.busy and page.marks == {"cinebench_2026": "running"} and panel.rest_left == 30
    assert status["text"].startswith("Measuring the PC at rest")
    rest_done(window)
    assert not page.busy and status["text"] == ""       # owner 2026-12-13: the countdown does not stay up
    page.busy = True                    # a run going on locked it: measuring does not unlock it
    resting(window, [], panel)(5)
    rest_done(window)
    assert page.busy


def test_a_system_service_is_recorded_apart_and_never_a_problem(tmp_path):
    """Owner 2026-12-15: the BC-250's GPU governor is part of the PC: its share at rest is its own row, always OK,
    with the governor's method (it changes what the governor costs)."""
    class Svc(Src):
        def read(self):
            reading = next(self.reads)
            self.services = reading.pop("services")
            return reading
    reads = [{"cpu_other": (0.4, "%"), "services": {"cyan-skillfish-governor-smu": v}} for v in (1.7, 1.8, 2.9)]
    services = {}
    rest, programs = conditions.other_rest(Svc(reads), reads=3, sleep=lambda s: None, services=services)
    assert rest == 0.4 and services == {"cyan-skillfish-governor-smu": 1.8}
    item = conditions.service_item(services)
    assert item["ok"] and item["value"] == ("cyan-skillfish-governor-smu 1.8% of the CPU "
                                            "(part of this PC, not another program)")
    (tmp_path / "cyan-skillfish-governor-smu").mkdir()
    (tmp_path / "cyan-skillfish-governor-smu" / "config.toml").write_text(
        '[gpu-usage]\nfix-metrics = true\nmethod = "process" # "busy-flag" , "process" or "kernel"\n')
    assert conditions.governor_method("cyan-skillfish-governor-smu", str(tmp_path)) == "process"
    assert conditions.governor_method("oberon-governor", str(tmp_path)) is None
