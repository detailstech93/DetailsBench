"""The rest check's programs and the stuck WMI host fix (owner 2026-12-02)."""

import json
import threading

from app.environment import conditions, wmi_fix
from app.environment.conditions import timed_check     # the real one: conftest stubs conditions.timed_check
from app.environment.wmi_fix import ask_start          # the real one: conftest stubs it too
from app.environment.wmi_fix import pause_services, tests_on_intel_gpu   # real ones (conftest stubs)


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
    assert not item["ok"] and "WmiPrvSE.exe 4.1%" in item["value"] and "Fix and run" in item["advice"]
    assert conditions.rest_item(1.5, {})["ok"]
    now = timed_check(idle=lambda: (rest, programs), screen=lambda: None, power_limit=lambda: None,
                                 fs=lambda: None, mesa=lambda: None, platform="none")
    assert now["other_cpu_idle"] == 8.0 and now["other_cpu_idle_programs"] == programs
    assert wmi_fix.offer(now, platform="win32") and not wmi_fix.offer(now, platform="linux")
    assert not wmi_fix.offer({"other_cpu_idle_programs": {"WmiPrvSE.exe": 1.0}}, platform="win32")


class Proc:
    def __init__(self, pid, name, exe, used):
        self.pid, self.info, self._exe, self.used, self.ended = pid, {"name": name}, exe, used, False

    def exe(self):
        return self._exe

    def cpu_percent(self, interval):
        return 0.0 if self.ended else self.used

    def terminate(self):
        self.ended = True


class PS:
    def __init__(self, procs, alive=lambda: True):
        self.procs, self.alive = procs, alive

    def process_iter(self, attrs):
        return list(self.procs)

    def cpu_count(self):
        return 10

    def pid_exists(self, pid):
        return self.alive()


WBEM = r"c:\windows\system32\wbem\wmiprvse.exe"


def test_only_windows_own_busy_wmi_hosts_are_ended():
    stuck = Proc(1, "WmiPrvSE.exe", WBEM, 41.0)             # 4.1 % of 10 cores
    quiet = Proc(2, "WmiPrvSE.exe", WBEM, 5.0)              # 0.5 %
    fake = Proc(3, "WmiPrvSE.exe", r"c:\users\x\WmiPrvSE.exe", 90.0)
    other = Proc(4, "chrome.exe", r"c:\chrome.exe", 90.0)
    ended = wmi_fix.end_busy(PS([stuck, quiet, fake, other]), sleep=lambda s: None, path=WBEM)
    assert ended == [{"pid": 1, "share": 4.1}]
    assert stuck.ended and not quiet.ended and not fake.ended and not other.ended


def test_the_helper_answers_an_ask_and_ends_with_the_app(tmp_path, monkeypatch):
    monkeypatch.setattr(wmi_fix, "_wmi_path", lambda: WBEM)
    stuck = Proc(1, "WmiPrvSE.exe", WBEM, 41.0)
    turns = iter([True, True, False])
    (tmp_path / "ask").write_text("")
    wmi_fix.serve(99, tmp_path, PS([stuck], alive=lambda: next(turns)), sleep=lambda s: None)
    assert json.loads((tmp_path / "done.json").read_text()) == {"ended": [{"pid": 1, "share": 4.1}], "tries": 1,
                                                                "back": False}
    assert not (tmp_path / "ask").exists()


def test_fix_and_run_ends_the_host_measures_again_and_keeps_the_new_rest(tmp_path, monkeypatch):
    monkeypatch.setattr(wmi_fix, "_wmi_path", lambda: WBEM)
    stop = threading.Event()

    def launch(exe, args, cwd, timeout, show, on_started):
        on_started()
        wmi_fix.serve(1, tmp_path, PS([Proc(1, "WmiPrvSE.exe", WBEM, 41.0)], alive=lambda: not stop.is_set()),
                      sleep=lambda s: stop.wait(0.01))
    f = wmi_fix.Fixer(tmp_path, launch=launch, sleep=lambda s: stop.wait(0.01))
    monkeypatch.setattr(wmi_fix, "_FIXER", f)
    now = {"other_cpu_idle": 8.0, "other_cpu_idle_programs": {"WmiPrvSE.exe": 4.1},
           "items": [conditions.rest_item(8.0, {"WmiPrvSE.exe": 4.1})]}
    try:
        said = wmi_fix.fix_now(now, measure=lambda: (1.5, {}))
        assert "Ended a stuck WmiPrvSE.exe (4.1% of the CPU)" in said and "8.0% -> 1.5%" in said
        assert now["other_cpu_idle"] == 1.5
        # conftest: an Intel-only PC, so its service is left running and said so
        assert [i["name"] for i in now["items"]] == ["Intel Graphics Software", "Other programs at rest",
                                                     "Stuck WMI host"]
        assert now["items"][1]["ok"]
        assert wmi_fix.fix_before_test() == ""          # asked again before a test: nothing busy any more
        f.wanted = False
        assert wmi_fix.fix_before_test() == ""                                             # "Run": never
    finally:
        stop.set()


def test_a_declined_prompt_runs_without_the_fix(tmp_path, monkeypatch):
    f = wmi_fix.Fixer(tmp_path, launch=lambda *a, **k: None, sleep=lambda s: None)
    monkeypatch.setattr(wmi_fix, "_FIXER", f)
    now = {"other_cpu_idle": 8.0, "items": []}
    assert "declined" in wmi_fix.fix_now(now)
    assert now["items"][0]["name"] == "Stuck WMI host" and not now["items"][0]["ok"]
    assert wmi_fix.before_test(lambda stop, say: "waited 1 min", None, lambda t: None) == "waited 1 min"


def test_the_start_question_always_offers_the_fix_on_windows(tmp_path, monkeypatch):
    import app.ui.long_question as lq
    f = wmi_fix.Fixer(tmp_path, launch=lambda *a, **k: None, sleep=lambda s: None)
    monkeypatch.setattr(wmi_fix, "_FIXER", f)
    seen = {}

    def ask(parent, title, text, buttons, default=0):
        seen["buttons"], seen["text"] = [b[0] for b in buttons], text
        return True
    monkeypatch.setattr(lq, "ask_buttons", ask)
    quiet = {"other_cpu_idle": 1.0, "items": []}
    assert ask_start(None, "Run?", "Run these?", quiet, lambda t: False, platform="win32")
    assert seen["buttons"] == ["Run, fix if needed", "Run", "Cancel"] and "administrator" in seen["text"]
    busy = {"other_cpu_idle_programs": {"WmiPrvSE.exe": 4.1}}
    ask_start(None, "Run?", "Run these?", busy, lambda t: False, platform="win32")
    assert seen["buttons"][0] == "Fix and run"
    assert ask_start(None, "Run?", "x", quiet, lambda t: "plain", platform="linux") == "plain"
    assert not f.wanted


def test_a_phone_start_with_the_box_does_not_wait_for_the_prompt(tmp_path, monkeypatch):
    started = threading.Event()
    import app.elevation as elevation
    monkeypatch.setattr(elevation, "is_elevated", lambda *a, **k: False)
    f = wmi_fix.Fixer(tmp_path, launch=lambda *a, **k: started.set(), sleep=lambda s: None)
    monkeypatch.setattr(wmi_fix, "_FIXER", f)
    assert "administrator prompt at the PC" in wmi_fix.choose_remote(True)
    assert f.wanted and started.wait(2)
    assert wmi_fix.choose_remote(False) == "" and not f.wanted


def test_the_phone_page_sends_the_fix_box():
    from app.remote.server import check_start
    out, why = check_start({"ids": ["cinebench_2026"], "repetitions": 1, "warmup_runs": 0, "cooldown_seconds": 0,
                            "fix_wmi": True}, ["cinebench_2026"])
    assert out and out["fix_wmi"] is True, why


def test_a_phone_start_with_the_app_run_as_administrator_fixes_at_once(tmp_path, monkeypatch):
    import app.elevation as elevation
    monkeypatch.setattr(elevation, "is_elevated", lambda *a, **k: True)
    hold = threading.Event()

    def launch(*a, on_started, **k):
        on_started()
        hold.wait(2)
    f = wmi_fix.Fixer(tmp_path, launch=launch, sleep=lambda s: hold.wait(0.01))
    monkeypatch.setattr(wmi_fix, "_FIXER", f)
    try:
        assert wmi_fix.choose_remote(True) == "" and f.running()
    finally:
        hold.set()


class Respawning(PS):
    """Intel Graphics Software running: an ended host is replaced by a new busy one at once."""
    def process_iter(self, attrs):
        alive = [p for p in self.procs if not p.ended]
        if not alive:
            self.procs.append(Proc(len(self.procs) + 1, "WmiPrvSE.exe", WBEM, 41.0))
        return [p for p in self.procs if not p.ended]


def test_a_host_that_comes_back_is_tried_twice_then_named_and_left_alone(tmp_path, monkeypatch):
    waits = []
    result = wmi_fix.end_and_check(Respawning([Proc(1, "WmiPrvSE.exe", WBEM, 41.0)]), sleep=waits.append,
                                   path=WBEM)
    assert result["tries"] == 2 and result["back"] and len(result["ended"]) == 2
    assert waits.count(wmi_fix.SETTLE_SECONDS) == 2
    said = wmi_fix.describe(result)
    assert "came back after 2 tries" in said and "Intel Graphics Software" in said

    class Fake(wmi_fix.Fixer):
        def running(self):
            return True

        def fix(self):
            return result
    f = Fake(tmp_path, sleep=lambda s: None)
    monkeypatch.setattr(wmi_fix, "_FIXER", f)
    now = {"other_cpu_idle": 7.6, "items": []}
    assert "came back" in wmi_fix.fix_now(now)
    assert now["other_cpu_idle"] == 7.6 and not now["items"][-1]["ok"]      # nothing claimed fixed
    assert wmi_fix.fix_before_test() == ""                                  # not tried again this session
    f.wanted, f.gave_up = True, False
    assert "came back" in wmi_fix.fix_before_test() and f.gave_up


def test_a_host_gone_on_the_second_try_says_so():
    calls = []

    class Twice(PS):
        def process_iter(self, attrs):
            calls.append(1)
            alive = [p for p in self.procs if not p.ended]
            if not alive and len(self.procs) == 1:
                self.procs.append(Proc(2, "WmiPrvSE.exe", WBEM, 41.0))
            return [p for p in self.procs if not p.ended]
    result = wmi_fix.end_and_check(Twice([Proc(1, "WmiPrvSE.exe", WBEM, 41.0)]), sleep=lambda s: None, path=WBEM)
    assert result["tries"] == 2 and not result["back"]
    assert wmi_fix.describe(result) == "ended a stuck WmiPrvSE.exe (4.1%, 4.1% of the CPU, 2 tries)"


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
        stop_btn = SimpleNamespace(setEnabled=lambda on: None)
        progress_box = SimpleNamespace(setVisible=lambda on: None)

        def set_busy(self, busy):
            self.busy = busy

        def show_marks(self, marks):
            self.marks = marks
    page, panel = Page(), SimpleNamespace()
    window = SimpleNamespace(tests_page=page, status_label=SimpleNamespace(setText=lambda t: None))
    resting(window, ["cinebench_2026"], panel)(30)
    assert page.busy and page.marks == {"cinebench_2026": "running"} and panel.rest_left == 30
    rest_done(window)
    assert not page.busy
    page.busy = True                    # a run going on locked it: measuring does not unlock it
    resting(window, [], panel)(5)
    rest_done(window)
    assert page.busy


def test_the_intel_service_is_stopped_only_when_running_and_counted_only_when_it_stopped():
    states = {"IntelGraphicsSoftwareService": ["running", "running", "stopped", "stopped"], "Quiet": ["stopped"],
              "Stubborn": ["running"] * 100}
    ran = []
    status = lambda n: states[n].pop(0) if len(states[n]) > 1 else states[n][0]
    run = lambda args, **kw: ran.append(args)
    names = ("IntelGraphicsSoftwareService", "Quiet", "Stubborn")
    assert pause_services(run=run, status=status, sleep=lambda s: None, names=names) == ["IntelGraphicsSoftwareService"]
    assert ran == [["sc.exe", "stop", "IntelGraphicsSoftwareService"], ["sc.exe", "stop", "Stubborn"]]


def test_the_helper_pauses_resumes_and_starts_again_what_it_stopped_when_it_ends(tmp_path):
    started = []
    turns = iter([True, True, False])

    def pause():
        (tmp_path / "ask").write_text("resume")         # the next ask
        return ["IntelGraphicsSoftwareService"]
    (tmp_path / "ask").write_text("pause")
    wmi_fix.serve(99, tmp_path, PS([], alive=lambda: next(turns)), sleep=lambda s: None, pause=pause,
                  resume=lambda names: started.append(list(names)) or list(names))
    assert json.loads((tmp_path / "done.json").read_text()) == {"resumed": ["IntelGraphicsSoftwareService"]}
    assert started == [["IntelGraphicsSoftwareService"]]            # once: not again when it ends

    started.clear()
    turns = iter([True, False])                                     # the app closed mid-run
    (tmp_path / "ask").write_text("pause")
    wmi_fix.serve(99, tmp_path, PS([], alive=lambda: next(turns)), sleep=lambda s: None,
                  pause=lambda: ["IntelGraphicsSoftwareService"], resume=lambda n: started.append(list(n)))
    assert started == [["IntelGraphicsSoftwareService"]]


def test_tests_on_an_intel_card_only_when_every_card_is_intel(monkeypatch):
    import app.system_info as si
    monkeypatch.setattr(si, "get_gpu_names", lambda: None)
    assert tests_on_intel_gpu(["Intel(R) Arc(TM) Graphics"])
    assert tests_on_intel_gpu() and tests_on_intel_gpu([])          # unknown: the service is left alone
    assert not tests_on_intel_gpu(["Intel(R) UHD Graphics 770", "NVIDIA GeForce RTX 4090"])


def test_the_service_is_paused_once_unless_intel_and_started_again_when_the_line_ends(tmp_path, monkeypatch):
    f = wmi_fix.Fixer(tmp_path, launch=lambda *a, **k: None, sleep=lambda s: None)
    monkeypatch.setattr(wmi_fix, "_FIXER", f)
    monkeypatch.setattr(f, "running", lambda: True)
    asked = []
    monkeypatch.setattr(f, "command", lambda what: asked.append(what) or (
        {"paused": ["IntelGraphicsSoftwareService"]} if what == "pause" else {"resumed": []}))
    assert "left running" in wmi_fix.pause_once(f, intel=lambda: True) and asked == []
    f.pause_checked = False
    assert "stopped for the run" in wmi_fix.pause_once(f, intel=lambda: False)
    assert wmi_fix.pause_once(f, intel=lambda: False) == "" and asked == ["pause"]     # once a session
    wmi_fix.after_run(False)                        # tests still in line
    assert asked == ["pause"] and f.paused
    wmi_fix.after_run(True)
    assert asked == ["pause", "resume"] and f.paused == [] and not f.pause_checked
