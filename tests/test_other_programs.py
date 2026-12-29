"""Trust fix 3a (owner, 2026-11-12): other programs using the CPU during a run are measured and the test is marked
"Run again" at the top of its report, in the Summary and at the end of the test."""

from types import SimpleNamespace

from app.telemetry.other_programs import OtherProgramsSource


class FakePs:
    def cpu_count(self):
        return 4

    def Process(self, pid):
        return SimpleNamespace(children=lambda recursive: [SimpleNamespace(pid=pid + 1)])


def test_only_programs_that_are_not_the_test_count():
    reads = iter([{0: ("Idle", 0.0), 10: ("app.exe", 0.0), 11: ("child.exe", 0.0), 20: ("game.exe", 0.0),
                   30: ("chrome.exe", 0.0), 31: ("PresentMon-2.exe", 0.0), 32: ("tiny.exe", 0.0)},
                  {0: ("Idle", 2.0), 10: ("app.exe", 1.0), 11: ("child.exe", 1.0), 20: ("game.exe", 3.0),
                   30: ("chrome.exe", 0.4), 31: ("PresentMon-2.exe", 1.0), 32: ("tiny.exe", 0.04)}])
    clock = iter([0.0, 1.0])
    src = OtherProgramsSource(psutil_module=FakePs(), times=lambda: next(reads), foreground=lambda: 20,
                              own_pid=10, clock=lambda: next(clock), platform_name="win32")
    assert src.available()[0]
    # 4 cores over 1 s: chrome 0.4 s = 10%, tiny 0.04 s = 1% (not named); the app, its child, the game, PresentMon not
    assert src.read() == {"cpu_other": (11.0, "%"), "cpu_desktop": (0.0, "%"), "cpu_other_chrome.exe": (10.0, "%")}


def _run(index, other, named=None, warmup=False):
    metrics = {"tel_cpu_other_avg": {"value": other, "unit": "%"}}
    metrics.update({f"tel_cpu_other_{n}_avg": {"value": v, "unit": "%"} for n, v in (named or {}).items()})
    return {"benchmark_name": "frames_bl3", "run_index": index, "is_warmup": warmup, "status": "completed",
            "score": 113.0, "unit": "FPS", "metrics": metrics}


def _export():
    return {"session": {"id": 1, "name": "s", "created_at": "2026-11-12T10:00:00"},
            "runs": [_run(0, 30.0, warmup=True), _run(1, 1.2), _run(2, 14.3, {"chrome.exe": 9.1, "x.exe": 2.2})]}


def test_a_busy_run_is_named_with_its_programs_and_a_warmup_is_not():
    from app.report_set import busy_runs, test_outcome
    assert busy_runs(_export(), "frames_bl3") == ["run 2: 14% (chrome.exe 9%, x.exe 2%), the other runs 1%"]
    assert test_outcome(_export(), "frames_bl3")["busy"] == busy_runs(_export(), "frames_bl3")
    clean = dict(_export(), runs=_export()["runs"][:2])
    assert busy_runs(clean, "frames_bl3") == []


def test_the_other_runs_are_the_others_not_this_one():
    """2026-12-29, Windows updating itself during a memory test: a run at 19% said "the other runs 19%"."""
    from app.report_set import busy_runs
    export = dict(_export(), runs=[_run(1, 19.0), _run(2, 24.9), _run(3, 8.7)])
    assert busy_runs(export, "frames_bl3") == ["run 1: 19%, the other runs 9-25%", "run 2: 25%, the other runs 9-19%"]


def test_the_report_says_run_again_at_the_top():
    from app.report import _header_section
    assert "Run again: other programs were using the CPU" in _header_section(_export())


def test_a_lone_run_is_measured_against_its_pcs_rest_never_under_5_and_always_at_10():
    """Owner, 2026-11-15: the laptop is at 6-10% with nothing open; flag 3 points over the rest before the run."""
    from app.report_set import busy_runs

    def at(rest, share):
        export = dict(_export(), runs=[_run(1, share)])
        if rest is not None:
            export["manifest"] = {"conditions": {"other_cpu_idle": rest}}
        return bool(busy_runs(export, "frames_bl3"))

    assert not at(None, 4.9) and at(None, 5.0)                   # an older session: 5% as before
    assert not at(6.5, 9.4) and at(6.5, 9.5)                     # the laptop: 6.5 + 3
    assert not at(0.5, 4.9) and at(0.5, 5.0)                     # a quiet PC: never under 5
    assert not at(9.0, 9.9) and at(9.0, 10.0)                    # a busy PC at rest: always at 10
    export = dict(_export(), runs=[_run(2, 14.3, {"chrome.exe": 9.1})], manifest={"conditions": {"other_cpu_idle": 6.5}})
    assert busy_runs(export, "frames_bl3") == ["run 2: 14% (chrome.exe 9%), 6% at rest"]


def test_runs_are_measured_against_their_sessions_runs_two_points_over_their_middle():
    """Owner, 2026-11-16: the owner's laptop's real sessions; the rest before them was 0.8-1.4%."""
    from app.report_set import busy_runs

    def flagged(*shares, rest=0.8):
        export = dict(_export(), runs=[_run(i + 1, v) for i, v in enumerate(shares)],
                      manifest={"conditions": {"other_cpu_idle": rest}})
        return [b.split(":")[0] for b in busy_runs(export, "frames_bl3")]

    assert flagged(6.3, 6.2, 6.3) == []                          # RDR2 s156: WmiPrvSE in every run alike
    assert flagged(7.2, 5.1, 4.9, rest=5.4) == ["run 1"]         # BL3 s146: 2.8% lower, missed before
    assert flagged(7.8, 4.9, 5.2, rest=1.3) == ["run 1"]         # SOTTR s149: 2.4% lower
    assert flagged(7.3, 2.6, 2.6, rest=4.4) == ["run 1"]         # Cyberpunk s155: 5% lower, missed before
    assert flagged(10.1, 8.8, 5.9) == ["run 1"]                  # SOTTR s138: always at 10
    assert flagged(10.5, 10.4, 10.6) == ["run 1", "run 2", "run 3"]


def test_the_rest_is_the_middle_of_its_reads_and_missing_when_it_cannot_be_read():
    from app.environment.conditions import other_rest

    class Src:
        def __init__(self, values):
            self.values = iter(values)

        def available(self):
            return True, ""

        def read(self):
            return {"cpu_other": (next(self.values), "%")}

    assert other_rest(Src([7.0, 6.0, 30.0, 6.5, 8.0]), reads=5, sleep=lambda s: None)[0] == 7.0
    assert other_rest(object(), sleep=lambda s: None) is None


def test_on_linux_the_game_is_what_steam_launched_not_another_program():
    """Fedora 2026-11-20: no window in front is known there, so the game counted as another program (BL3 20%, SOTTR
    34%) and every Linux game run said "Run again". Now Steam's reaper for the game and all it started are the test,
    with the prefix's wineserver and ntfs-3g serving the game's NTFS drive."""
    class Ps(FakePs):
        def process_iter(self, attrs):
            return [SimpleNamespace(pid=50, info={"name": "reaper", "cmdline": ["/x/reaper", "SteamLaunch",
                                                                                "AppId=397540", "--", "/x/proton"]}),
                    SimpleNamespace(pid=60, info={"name": "reaper", "cmdline": ["/x/reaper"]}),
                    SimpleNamespace(pid=70, info={"name": "firefox", "cmdline": ["firefox"]})]

        def Process(self, pid):
            return SimpleNamespace(children=lambda recursive: [SimpleNamespace(pid=51), SimpleNamespace(pid=52)]
                                   if pid == 50 else [])
    names = {10: "python", 51: "Borderlands3.ex", 52: "steam.exe", 53: "wineserver", 54: "mount.ntfs",
             70: "firefox", 80: "kswapd0"}
    reads = iter([{pid: (n, 0.0) for pid, n in names.items()}, {pid: (n, 2.0) for pid, n in names.items()}])
    clock = iter([0.0, 1.0, 1.0])
    src = OtherProgramsSource(psutil_module=Ps(), times=lambda: next(reads), foreground=lambda: None, own_pid=10,
                              clock=lambda: next(clock), platform_name="linux",
                              box_id=lambda: "")
    src.available()
    # 4 cores over 1 s: firefox and kswapd0 2 s each = 50% each; the game, its Wine and its NTFS reads are the test
    assert src.read() == {"cpu_other": (100.0, "%"), "cpu_desktop": (0.0, "%"), "cpu_other_firefox": (50.0, "%"), "cpu_other_kswapd0": (50.0, "%")}


def test_a_stress_test_is_never_run_again_its_other_programs_are_information():
    from app.report import _header_section
    from app.report_set import busy_runs
    export = _export()
    for r in export["runs"]:
        r.update(benchmark_name="stress_memory", benchmark_type="stress")
    assert busy_runs(export, "stress_memory") == []
    assert busy_runs(export, "stress_memory", stress=True)[0].startswith("run 2: 14% (chrome.exe 9%")
    top = _header_section(export)
    assert "Run again" not in top and "Other programs during" in top and "(information;" in top


def test_a_test_in_the_apps_distrobox_is_the_test_not_another_program():
    """BC-250 2026-12-15: glmark2 ran in the app's box under podman's conmon, was flagged as another program (graphics
    card 42%) and every run said "Run again"."""
    names = {10: "python", 40: "glmark2-wayland", 70: "firefox"}
    reads = iter([{pid: (n, 0.0) for pid, n in names.items()}, {pid: (n, 2.0) for pid, n in names.items()}])
    clock = iter([0.0, 1.0, 1.0])
    asked = []
    src = OtherProgramsSource(psutil_module=FakePs(), times=lambda: next(reads), foreground=lambda: None, own_pid=10,
                              clock=lambda: next(clock), platform_name="linux",
                              box_id=lambda: asked.append(1) or "abc", in_box=lambda pid, box: pid == 40 and box == "abc")
    src._game_roots = lambda: set()
    src.available()
    assert src.read() == {"cpu_other": (50.0, "%"), "cpu_desktop": (0.0, "%"), "cpu_other_firefox": (50.0, "%")}
    assert 40 in src._test and asked == [1]


def test_the_bc250_gpu_governor_is_part_of_the_pc_not_another_program():
    """Owner 2026-12-15: the BC-250's GPU governor always runs (28% of one thread at rest, a whole thread in a game);
    it is part of the PC, so it is kept apart in `services`, not counted as another program."""
    names = {10: "python", 20: "cyan-skillfish-", 70: "firefox"}
    reads = iter([{pid: (n, 0.0) for pid, n in names.items()}, {pid: (n, 2.0) for pid, n in names.items()}])
    clock = iter([0.0, 1.0, 1.0])
    src = OtherProgramsSource(psutil_module=FakePs(), times=lambda: next(reads), foreground=lambda: None, own_pid=10,
                              clock=lambda: next(clock), platform_name="linux", box_id=lambda: "")
    src.available()
    assert src.read() == {"cpu_other": (50.0, "%"), "cpu_desktop": (0.0, "%"), "cpu_other_firefox": (50.0, "%")}
    assert src.services == {"cyan-skillfish-": 50.0}


def test_the_desktops_own_share_is_read_apart_on_linux_and_windows():
    for name, system in (("gnome-shell", "linux"), ("dwm.exe", "win32")):
        reads = iter([{10: ("app", 0.0), 30: (name, 0.0), 31: ("firefox", 0.0)},
                      {10: ("app", 0.0), 30: (name, 0.64), 31: ("firefox", 0.04)}])
        clock = iter([0.0, 1.0])
        ps = FakePs()
        ps.process_iter = lambda attrs: []
        src = OtherProgramsSource(psutil_module=ps, times=lambda: next(reads), foreground=lambda: None, own_pid=10,
                                  clock=lambda: next(clock), platform_name=system, box_id=lambda: "")
        src._game_roots = lambda: set()
        assert src.available()[0]
        got = src.read()
        assert got["cpu_other"] == (17.0, "%") and got["cpu_desktop"] == (16.0, "%")


def test_the_desktop_drawing_a_graphics_tests_window_is_not_run_again():
    """Owner, 2026-12-25: the G2 Plus' vkmark, gnome-shell 16% in every run, said "Run again" however often it ran."""
    from app.report_set import busy_runs

    def of(kind, *runs):
        out = []
        for i, (other, desktop) in enumerate(runs, 1):
            r = dict(_run(i, other, {"gnome-shell": desktop or 16.0}), benchmark_type=kind)
            if desktop is not None:
                r["metrics"]["tel_cpu_desktop_avg"] = {"value": desktop, "unit": "%"}
            out.append(r)
        return busy_runs(dict(_export(), runs=out), "frames_bl3")

    same = [(16.1, 15.5), (16.0, 15.6), (15.6, 15.4)]
    assert of("gpu", *same) == [] and of("gpu", same[0]) == []
    assert len(of("cpu", *same)) == 3                                      # a CPU test loses that share
    assert len(of("gpu", *[(o, None) for o, _ in same])) == 3              # an older result: no reading, the old rule
    assert of("gpu", *same[:2], (19.0, 18.5)) == ["run 3: 19% (gnome-shell 18%), the other runs 16%"]
    assert len(of("gpu", *[(o + 11, d) for o, d in same])) == 3            # another program busy in every run
    assert of("gpu", *same[:2], (19.0, 15.5)) == ["run 3: 19% (gnome-shell 16%), the other runs 16%"]
