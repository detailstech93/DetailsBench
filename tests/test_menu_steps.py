"""Checked menu steps (read the screen, then press) and Windows OCR, with fakes: no game, no screen, no keys."""

import base64
import subprocess

import pytest
from types import SimpleNamespace

from app.frames import screen_text
from app.frames.game_benchmark import OUT_OF_MEMORY, GameBenchmark
from app.frames.menu_steps import StepPlayer, step_problems
from app.simulation.desktop import parse_chord
from data.game_start_keys import GAME_MENU_STEPS, menu_steps_for
from tests.test_game_benchmark import Fakes, spec


@pytest.fixture(autouse=True)
def _windows_steps(monkeypatch):
    """These tests are of the Windows steps on any host (GitHub's Linux runner took the Linux keys and holds); the
    Linux ones set p.platform themselves."""
    from app.frames import menu_steps
    monkeypatch.setattr(menu_steps, "PLATFORM", "win32")


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, s):
        self.now += s


class Desk:
    def __init__(self, clock):
        self.clock, self.events, self.parked = clock, [], 0

    def press(self, codes):
        self.events.append(("press", codes))

    def key_down(self, codes):
        self.events.append(("down", codes, self.clock.now))

    def key_up(self, codes):
        self.events.append(("up", codes, self.clock.now))

    def mouse_to(self, x, y):
        from app.frames.menu_steps import PARK_POINT
        if (x, y) == PARK_POINT:            # out of the way after a click: counted, not in the key events
            self.parked += 1
        else:
            self.events.append(("mouse", (x, y)))

    def mouse_button(self, down):
        self.events.append(("button", down, self.clock.now))


def boxed(lines):
    """Lines as OCR reads them: line k at y = 100 k, each word 100 px wide, one after another."""
    out = []
    for k, text in enumerate(lines):
        line = screen_text.Line(text)
        line.words = tuple((w, 100 * j, 100 * k, 80, 20) for j, w in enumerate(text.split()))
        out.append(line)
    return out


def screens(clock, timeline):
    """A reader that shows the lines of the last (from second, lines) reached, and writes the 'screenshot'."""
    def reader(desktop, path):
        lines = []
        for at, shown in timeline:
            if clock.now >= at:
                lines = boxed(shown)
        path.write_bytes(b"png:" + "|".join(lines).encode())
        return lines, None
    return reader


def lit_by_keys(desk, first):
    """A fake lit item: `first` when the menu opens, one item lower per Down held, one higher per Up."""
    def lit(path, lines, menu):
        moved = sum((e[1] == parse_chord("down")) - (e[1] == parse_chord("up")) for e in desk.events if e[0] in ("down", "press"))
        return menu[menu.index(first) + moved]
    return lit


def player(tmp_path, steps, timeline, front=lambda: True):
    clock = Clock()
    desk = Desk(clock)
    p = StepPlayer(steps, desk, front, tmp_path, clock=clock, sleep=clock.sleep, reader=screens(clock, timeline))
    return p, desk, clock


def test_rdr2_path_presses_only_after_each_word_and_marks_the_start(tmp_path):
    timeline = [(0, ["Rockstar Games"]), (60, ["A strange man"]), (61, ["Story Mode", "Online", "Settings"]),
                (70, ["Graphics", "Display", "Audio"]), (76, ["Resolution", "Run Benchmark Test"]), (85, []),
                (120, ["Stop Benchmarking"])]
    p, desk, clock = player(tmp_path, menu_steps_for(1174180), timeline)
    p.run()
    assert p.problem is None and 120 <= p.mark_time < 122
    keys = [e[1] if e[0] == "press" else (e[0], e[1]) for e in desk.events]
    assert keys == [parse_chord("enter"), parse_chord("z"), ("mouse", (40, 10)), ("button", True), ("button", False),
                    ("down", parse_chord("x")), ("up", parse_chord("x")), parse_chord("enter")]
    assert "clicked 'graphics' at 40,10" in p.summary()
    buttons = [e[2] for e in desk.events if e[0] == "button"]
    assert round(buttons[1] - buttons[0], 6) == 0.15
    held = [e for e in desk.events if e[0] in ("down", "up")]
    assert held[1][2] - held[0][2] == 2.5
    assert "closed a popup ('strange')" in p.summary() and "benchmark started ('stop' seen at 12" in p.summary()
    assert (tmp_path / "benchmark_started.png").read_bytes() == b"png:Stop Benchmarking"
    assert p.started_shot == str(tmp_path / "benchmark_started.png")


@pytest.mark.parametrize("front, shown", [(False, ["ERR_GFX_D3D_DEFERRED_MEM", "Out of memory. Please reboot"]),
                                          (True, ["Error", "Out of memory"])])
def test_the_games_out_of_memory_window_ends_the_steps_at_once(tmp_path, front, shown):
    """RDR2 at Ultra on a 4 GB card (ASUS TUF A15, 2026-12-30): the window was read for 270 s and nothing done."""
    steps = [{"see": "stop", "within": 300, "mark": True}]
    p, desk, clock = player(tmp_path, steps, [(0, ["Loading"]), (15, shown), (200, ["Stop"])], front=lambda: front)
    p.run()
    assert p.mark_time is None and clock.now < 20 and p.out_of_memory == ", ".join(shown)
    assert "out of memory" in p.problem and (tmp_path / "out_of_memory.png").is_file()


def test_words_of_another_program_do_not_start_or_end_the_benchmark(tmp_path):
    """The same runs: "stop" was then read on DetailsBench's own Stop button, the game gone."""
    steps = [{"see": "stop", "within": 60, "mark": True}]
    p, desk, clock = player(tmp_path, steps, [(0, ["DetailsBench", "Stop", "ran out of memory"])], front=lambda: False)
    p.run()
    assert p.mark_time is None and p.out_of_memory == "" and "'stop' did not appear" in p.problem
    p, desk, clock = player(tmp_path, steps, [(0, ["Stop"])], front=lambda: clock.now >= 10)    # the game came back
    p.run()
    assert p.problem is None and 10 <= p.mark_time < 15


def test_a_game_out_of_memory_before_its_benchmark_is_named_and_not_started_again(tmp_path):
    fakes = PassFakes(tmp_path)

    def player_of(st):
        steps = FakeSteps(fakes, problem="step 1: the game says it is out of memory")
        steps.out_of_memory = "ERR_GFX_D3D_DEFERRED_MEM, Out of memory"
        return steps
    s = spec(install_path=str(fakes.install), steps=[{"see": "stop", "within": 60, "mark": True}],
             benchmark_seconds=60)
    cap = GameBenchmark(s, tmp_path / "run", None, lambda m: None, linux=False, elevated_runner=fakes.elevated,
                        launcher=fakes.launcher, snapshot=lambda: [], clock=fakes.clock, sleep=fakes.sleep,
                        folder_procs=fakes.folder_procs, closer=fakes.closer,
                        desktop=SimpleNamespace(foreground_pid=lambda: 100 + fakes.run),
                        exe_lister=lambda folder: ["Game.exe"], step_player=player_of).run()
    assert fakes.launches == 1 and cap.status == "recorded"         # owner 2026-12-30: kept as what it cannot run
    first, *rest = [w.result for w in cap.windows]
    assert first.status == "invalid" and first.error.startswith(OUT_OF_MEMORY) and "DEFERRED_MEM" in first.error
    assert rest and all(r.error == "not run: an earlier run did not complete" for r in rest)
    assert cap.process == ("game.exe", None)            # stored under the name its results have


def test_a_word_that_never_comes_stops_without_guessing(tmp_path):
    steps = [{"see": "settings", "within": 30, "press": "z"}, {"see": "stop", "within": 5, "mark": True}]
    p, desk, clock = player(tmp_path, steps, [(0, ["Loading", "Please wait"])])
    p.run()
    assert desk.events == [] and p.mark_time is None and p.done.is_set()
    assert p.problem.startswith("step 1: 'settings' did not appear within 30 s; the screen showed: Loading, "
                                "Please wait (screenshot ")
    assert (tmp_path / "step_1_not_found.png").is_file()


def test_no_key_when_the_game_is_not_in_front(tmp_path):
    p, desk, clock = player(tmp_path, [{"press": "enter"}, {"see": "x", "within": 1, "mark": True}], [],
                            front=lambda: False)
    p.run()
    assert desk.events == [] and p.problem == "enter not sent: the game was not in front (another window was)"


def test_a_windows_question_over_the_game_is_shown_on_the_phone_and_the_owners_tap_clicked(tmp_path, monkeypatch):
    # NucBox K10, 2026-11-13: the Firewall's question came over RDR2 and both tries failed after 10 s, with the run
    # started from the phone and nobody at the PC
    import app.frames.menu_steps as ms
    from app.frames import windows_prompt
    monkeypatch.setattr(ms, "_front_name", lambda desk: "PickerHost.exe")
    shown = ["Far Cry 6", "Windows Security", "Do you want to allow public and private",
             "networks to access this app?", "Red Dead Redemption 2", "Show more", "Allow", "Cancel"]
    seen = []

    def front():
        q = windows_prompt.asked()
        if q and not seen:
            seen.append((q, p.waiting))
            assert not windows_prompt.answer("Delete")          # only its own buttons
            assert windows_prompt.answer("Allow")               # the owner's tap on the phone
        return any(e[0] == "button" for e in desk.events)       # the game is back once the button is clicked
    p, desk, clock = player(tmp_path, [{"press": "enter"}], [(0, shown)], front=front)
    p.run()
    q, waiting = seen[0]
    assert q == {"text": "Do you want to allow public and private networks to access this app? Red Dead Redemption 2",
                 "choices": ["Allow", "Cancel"]}
    assert "answer it on the phone page" in waiting and p.waiting == "" and windows_prompt.asked() is None
    assert p.problem is None and "clicked 'Allow' on the Windows question" in p.summary()
    assert [e[0] for e in desk.events][:3] == ["mouse", "button", "button"]
    # nobody answers: the run stops after 10 min and says why
    p, desk, clock = player(tmp_path, [{"press": "enter"}], [(0, shown)], front=lambda: False)
    p.run()
    assert p.problem.endswith("(PickerHost.exe was); a Windows question waited 600 s unanswered")
    assert windows_prompt.asked() is None


def test_optional_word_and_a_black_screen(tmp_path):
    steps = [{"see": "popup", "within": 3, "optional": True, "press": "enter"},
             {"see": "menu", "within": 3, "mark": True}]
    p, desk, clock = player(tmp_path, steps, [(0, [])])
    p.run()
    assert desk.events == [] and "'popup' not seen (optional)" in p.summary()
    assert "no words at all (a black screenshot? use borderless window)" in p.problem


def test_without_a_windows_desktop_nothing_is_pressed(tmp_path):
    p = StepPlayer([{"press": "enter"}], None, lambda: True, tmp_path)
    p.run()
    assert p.problem == "keys and screen reading need Windows or a Linux X11 session"


def test_steps_data_is_checked():
    for app_id, entry in GAME_MENU_STEPS.items():
        assert isinstance(entry["verified"], bool) and entry["note"] and step_problems(entry["steps"]) == []
    assert menu_steps_for(1) is None and menu_steps_for("x") is None
    assert step_problems([{"see": "a", "press": "nokey"}]) == [
        "step 1: unknown key 'nokey'", "step 1: 'see' needs 'within' seconds", "no step marks the start of the benchmark"]
    assert step_problems([]) == ["no steps"]


def test_ocr_command_passes_the_path_inside_the_encoded_script(tmp_path):
    image = tmp_path / "it's.png"
    command = screen_text.ocr_command(image)
    assert command[:4] == ["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand"]
    script = base64.b64decode(command[4]).decode("utf-16-le")
    assert str(image.resolve()).replace("'", "''") in script and "Windows.Media.Ocr.OcrEngine" in script


def test_read_image_lines_and_errors(tmp_path, monkeypatch):
    monkeypatch.setattr(screen_text, "_on_windows", lambda: True)     # not os.name: pathlib reads it too
    monkeypatch.setattr(subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    ok = lambda *a, **k: SimpleNamespace(returncode=0, stdout="Story Mode\r\n\r\n Settings \r\n".encode(), stderr=b"")
    boxes = lambda *a, **k: SimpleNamespace(returncode=0, stderr=b"",
                                            stdout="Story Mode\r\nSettings\x1f12|30|80|20|Settings\r\n".encode())
    assert screen_text.read_image(tmp_path / "a.png", run=ok) == (["Story Mode", "Settings"], None)
    lines = screen_text.read_image(tmp_path / "a.png", run=boxes)[0]
    assert lines[1].words == (("Settings", 12, 30, 80, 20),) and screen_text.word_center(lines, "sett") == (52, 40)
    assert screen_text.word_center(lines, "story") is None          # a line without word boxes
    bad = lambda *a, **k: SimpleNamespace(returncode=3, stdout=b"", stderr=b"no OCR language is installed in Windows\n")
    assert screen_text.read_image(tmp_path / "a.png", run=bad) == ([], "Windows OCR failed: no OCR language is "
                                                                     "installed in Windows")

    def slow(*a, **k):
        raise subprocess.TimeoutExpired("powershell.exe", 30)
    assert "did not answer" in screen_text.read_image(tmp_path / "a.png", run=slow)[1]
    monkeypatch.setattr(screen_text, "_on_windows", lambda: False)       # Linux: Tesseract
    monkeypatch.setattr(screen_text.shutil, "which", lambda name: None)
    assert "Tesseract (the OCR program for Linux) is not installed" in screen_text.read_image(tmp_path / "a.png",
                                                                                              run=ok)[1]
    assert screen_text.find_word(["Run Benchmark Test"], ["stop", "BENCHMARK"]) == "BENCHMARK"
    assert screen_text.find_word([], "x") is None


class FakeSteps:
    """Sees the benchmark start `mark_after` s after it was started, or gives up with a problem."""

    def __init__(self, fakes, mark_after=None, problem=None):
        self.fakes, self.mark_after, self.problem = fakes, mark_after, problem
        self.stop = SimpleNamespace(set=lambda: None)
        self.done = SimpleNamespace(is_set=lambda: self.problem is not None and self.fakes.now[0] >= self.t + 5)

    def start(self):
        self.t = self.fakes.now[0]
        return self

    @property
    def mark_time(self):
        if self.mark_after is not None and self.fakes.now[0] >= self.t + self.mark_after:
            return self.t + self.mark_after
        return None

    def join(self, timeout=None):
        pass

    def summary(self):
        return "menu steps: test" + (f"; {self.problem}" if self.problem else "")


def bench(tmp_path, fakes, steps_obj):
    s = spec(install_path=str(fakes.install), steps=[{"see": "stop", "within": 60, "mark": True}])
    return s, GameBenchmark(s, tmp_path / "run", None, lambda m: None, linux=False, elevated_runner=fakes.elevated,
                            launcher=fakes.launcher, snapshot=fakes.snapshot, clock=fakes.clock, sleep=fakes.sleep,
                            folder_procs=fakes.folder_procs, closer=fakes.closer,
                            exe_lister=lambda folder: ["Game.exe"], step_player=lambda steps: steps_obj).run()


def test_measuring_starts_when_the_benchmark_starts(tmp_path):
    fakes = Fakes(tmp_path, game_frames=4000)          # 200 s of frames: menus first, then the benchmark
    s, cap = bench(tmp_path, fakes, FakeSteps(fakes, mark_after=40))
    assert cap.status == "recorded" and "menu steps: test" in cap.message
    starts = [w.result.metrics["window_start_s"][0] for w in cap.windows]
    assert starts[1] - starts[0] == 20 and starts[2] - starts[1] == 20
    assert 98 <= starts[0] - 10 <= 100                 # shifted past the time spent in the menus
    assert all(w.result.status == "completed" for w in cap.windows)
    assert s.max_record_seconds() > spec().max_record_seconds()
    assert all(w.result.note is None for w in cap.windows)        # no screenshot kept: no proof line


def test_the_runs_carry_the_proof_screenshot_and_the_game_build(tmp_path):
    from app.frames.game_benchmark import plan_for
    fakes = Fakes(tmp_path, game_frames=4000)
    steps = FakeSteps(fakes, mark_after=40)
    steps.started_shot = str(tmp_path / "run" / "benchmark_started.png")
    s, cap = bench(tmp_path, fakes, steps)
    assert {w.result.note for w in cap.windows} == {f"Proof screenshot: {steps.started_shot}"}
    s.version = "15427801"
    assert plan_for(cap, s)[0].workload.version() == "15427801"
    assert plan_for(cap, s, "1")[0].workload.version() == "1"


def test_menus_that_do_not_reach_the_benchmark_store_nothing(tmp_path):
    fakes = Fakes(tmp_path)
    s, cap = bench(tmp_path, fakes, FakeSteps(fakes, problem="step 1: 'stop' did not appear within 60 s"))
    assert cap.status == "failed" and cap.windows == []
    assert cap.message.startswith("the app did not reach the game's benchmark; game closed (Game.exe)")
    assert cap.message.endswith("menu steps: test; step 1: 'stop' did not appear within 60 s")
    assert fakes.closed == [[7]]


def test_every_read_is_logged(tmp_path):
    steps = [{"see": "menu", "within": 2, "press": "enter"}, {"see": "stop", "within": 1, "mark": True}]
    p, desk, clock = player(tmp_path, steps, [(0, ["Loading"]), (1, ["Main menu", "Settings"]), (2, ["Stop"])])
    p.run()
    log = (tmp_path / "screen_log.txt").read_text(encoding="utf-8").splitlines()
    assert log[0] == "0 s\tstep 1\tLoading" and log[1] == "1 s\tstep 1\tMain menu | Settings"
    assert log[-1].endswith("step 2\tStop") and p.mark_time is not None


def test_a_remote_desktop_capture_is_never_a_score(tmp_path):
    fakes = Fakes(tmp_path, game_frames=4000)
    s = spec(install_path=str(fakes.install))
    cap = GameBenchmark(s, tmp_path / "run", None, lambda m: None, linux=False, elevated_runner=fakes.elevated,
                        launcher=fakes.launcher, snapshot=fakes.snapshot, clock=fakes.clock, sleep=fakes.sleep,
                        folder_procs=fakes.folder_procs, closer=fakes.closer, exe_lister=lambda folder: ["Game.exe"],
                        remote_session=lambda: True).run()
    assert cap.status == "recorded" and cap.windows
    for w in cap.windows:
        assert w.result.status == "invalid" and w.result.score is None
        assert w.result.error.startswith("captured in a Remote Desktop session") and "not stored" in w.result.error


def test_a_dropped_key_is_pressed_again_until_the_menu_opens(tmp_path):
    steps = [{"see": "settings", "within": 10, "settle": 3, "press": "z"},
             {"see": "graphics", "within": 30, "again": {"press": "z", "every": 5}, "mark": True}]
    p, desk, clock = player(tmp_path, steps, [(0, ["Story", "Settings"]), (14, ["Settings", "Graphics"])])
    p.run()
    assert p.problem is None and p.mark_time >= 14
    assert [e[1] for e in desk.events] == [parse_chord("z")] * 3     # 3 s after the menu, then again at 8 and 13 s
    assert "pressed z again" in p.summary()
    assert step_problems([{"see": "a", "within": 1, "again": {"press": "z"}, "mark": True}]) == [
        "step 1: 'again' needs 'see', 'press', 'hold' or 'click', and 'every' seconds"]


def test_a_click_needs_the_word_s_place(tmp_path):
    steps = [{"see": "graphics", "within": 2, "click": "graphics", "mark": True}]
    clock = Clock()
    desk = Desk(clock)
    p = StepPlayer(steps, desk, lambda: True, tmp_path, clock=clock, sleep=clock.sleep,
                   reader=lambda d, path: (["Graphics"], None))          # text, but no word boxes
    p.run()
    assert desk.events == [] and p.problem == ("step 1: 'graphics' was read but not where it is on the screen; "
                                               "nothing clicked")
    assert step_problems([{"click": "x", "mark": True}]) == ["step 1 does nothing", "step 1: 'click' needs 'see'"]


def test_a_click_the_menu_missed_is_clicked_again(tmp_path):
    steps = [{"see": "graphics", "within": 30, "again": {"click": "settings", "every": 5, "while": "new game"},
              "mark": True}]
    timeline = [(0, ["Continue", "New Game", "Settings"]), (7, ["Sound", "Graphics"])]
    p, desk, clock = player(tmp_path, steps, timeline)
    p.run()
    assert p.problem is None
    assert [(e[0], e[1]) for e in desk.events] == [("mouse", (40, 210)), ("button", True), ("button", False)]
    assert "clicked 'settings' at 40,210 again" in p.summary()


def test_a_hold_is_tried_again_only_while_the_menu_is_still_there(tmp_path):
    steps = [{"see": "stop", "within": 60, "mark": True,
              "again": {"hold": "x", "seconds": 2.5, "press": "enter", "every": 10, "while": "benchmark test"}}]
    timeline = [(0, ["Graphics", "Run Benchmark Test"]), (15, []), (40, ["Stop Benchmarking"])]
    p, desk, clock = player(tmp_path, steps, timeline)
    p.run()
    assert p.problem is None and p.mark_time >= 40
    kinds = [e[0] for e in desk.events]
    assert kinds == ["down", "up", "press"]           # once at 10 s; the loading screen (no menu) gets nothing
    assert "held x 2.5 s again" in p.summary() and "pressed enter again" in p.summary()


def test_windows_fit_inside_the_built_in_benchmark():
    from app.frames.game_benchmark import fit_to_benchmark
    s = spec(seconds=60, warmup_runs=1, repetitions=3, settle_seconds=30)
    note = fit_to_benchmark(s, 150)
    assert s.settle_seconds == 5 and s.seconds == 36 and s.settle_seconds + s.seconds * s.count <= 150
    assert note.startswith("each window 36 s instead of 60 s")
    s = spec(seconds=60, warmup_runs=1, repetitions=3, settle_seconds=30)
    assert fit_to_benchmark(s, 270) is None and s.seconds == 60 and s.settle_seconds == 5
    s = spec(seconds=60, warmup_runs=2, repetitions=10, settle_seconds=30)
    assert "only 7 of 12 windows fit" in fit_to_benchmark(s, 150) and s.seconds == 20


def test_shadow_of_the_tomb_raider_path_and_launch(tmp_path):
    from app.ui.frame_capture_panel import game_launch_args
    from data.game_start_keys import benchmark_seconds_for, menu_launch_args
    from data.steam_benchmarks import STEAM_BENCHMARK_APPS_BY_ID
    assert menu_launch_args(750920) == ["-nolauncher"] and game_launch_args(750920) == ["-nolauncher"]
    assert benchmark_seconds_for(750920) == 157 and benchmark_seconds_for(1174180) == 270
    assert benchmark_seconds_for(1) is None and menu_launch_args("x") == []
    assert STEAM_BENCHMARK_APPS_BY_ID[750920]["exe"] == "SOTTR.exe"
    timeline = [(0, ["Square Enix"]), (30, ["Your graphics adapter is not supported"]),
                (32, ["Continue", "New Game", "Options", "Exit"]), (48, ["Display and Graphics", "Audio"]),
                (58, ["Display", "Graphics", "Run Benchmark"]), (68, ["Loading"]), (78, ["FPS 141"])]
    p, desk, clock = player(tmp_path, menu_steps_for(750920), timeline)
    p.lit = lit_by_keys(desk, "new game")
    p.run()
    assert p.problem is None and 78 <= p.mark_time < 80
    keys = [e[1] if e[0] == "press" else (e[0], e[1]) for e in desk.events]
    down, enter = parse_chord("down"), parse_chord("enter")
    # Options by keys (its mouse landed one item high, 2026-11-04), each held 0.15 s like the popup's Enter
    assert keys == [("down", enter), ("up", enter), ("down", down), ("up", down), ("down", down), ("up", down),
                    ("down", enter), ("up", enter), ("mouse", (240, 10)), ("button", True), ("button", False),
                    ("down", parse_chord("r")), ("up", parse_chord("r"))]     # R alone, held (2026-10-29)
    assert "closed a popup ('adapter')" in p.summary()



def test_sottr_back_from_audio_and_languages_when_enter_opened_it(tmp_path):
    """BC-250 2026-12-18: the second run's Enter opened Audio and Languages and the run stopped there; Esc goes
    back to the options list and the run goes on."""
    timeline = [(0, ["Square Enix"]), (32, ["Continue", "New Game", "Options", "Exit"]),
                (48, ["AUDIO AND LANGUAGES", "MUSIC VOLUME", "Adjust the volume of the game music."]),
                (60, ["Display and Graphics", "Audio and Languages"]),
                (70, ["Display", "Graphics", "Run Benchmark"]), (80, ["Loading"]), (90, ["FPS 41"])]
    p, desk, clock = player(tmp_path, menu_steps_for(750920), timeline)
    p.lit = lit_by_keys(desk, "new game")
    p.run()
    assert p.problem is None and 90 <= p.mark_time < 92
    esc = parse_chord("esc")
    assert any(e[:2] == ("down", esc) for e in desk.events) and "closed a popup ('adjust the volume')" in p.summary()

def test_far_cry_6_path(tmp_path):
    from data.game_start_keys import benchmark_seconds_for
    assert benchmark_seconds_for(2369390) == 60
    timeline = [(0, ["Ubisoft"]), (20, ["The Government of Yara"]), (22, ["Loading"]),
                (30, ["An original story"]), (32, ["Loading"]), (34, ["Remind me later"]), (39, ["Loading"]),
                (40, ["Continue", "Options", "Exit"]), (50, ["Video", "Quality"]), (60, ["Video Adapter"]),
                (66, ["Texture Filtering"]), (72, ["Enable Framerate Lock"]), (80, ["Toggle UI"])]
    p, desk, clock = player(tmp_path, menu_steps_for(2369390), timeline)
    p.run()
    assert p.problem is None and 80 <= p.mark_time < 82
    keys = [e[1] if e[0] == "press" else (e[0], e[1]) for e in desk.events]
    space, esc, f5 = parse_chord("space"), parse_chord("esc"), parse_chord("f5")
    # Space (the intro), then Space, Esc for the popups and F5: held, not pressed in an instant (2026-10-23)
    assert keys == [("down", space), ("up", space)] * 4 + [("down", esc), ("up", esc),
                    ("mouse", (40, 110)), ("button", True), ("button", False),
                    ("mouse", (40, 10)), ("button", True), ("button", False),
                    parse_chord("e"), parse_chord("e"), parse_chord("e"), ("down", f5), ("up", f5)]
    held = [e for e in desk.events if e[0] in ("down", "up")]
    assert [round(up[2] - down[2], 2) for down, up in zip(held[::2], held[1::2])] == [0.15] * 6
    assert "benchmark started ('toggle' seen at 8" in p.summary()
    # the first frame's "Toggle" misread, "Exit Benchmark" read (Fedora 2026-11-20): marked there, not 5 s later
    timeline[-1:] = [(80, ["GD toogie ur EBB exit Benchmark"]), (85, ["Toggle UI", "Exit Benchmark"])]
    (tmp_path / "b").mkdir()
    p, desk, clock = player(tmp_path / "b", menu_steps_for(2369390), timeline)
    p.run()
    assert p.problem is None and 80 <= p.mark_time < 82


def test_borderlands_3_path(tmp_path):
    from data.game_start_keys import benchmark_seconds_for
    assert benchmark_seconds_for(397540) == 109
    timeline = [(0, ["Gearbox"]), (20, ["Press any key"]), (24, ["Loading"]),
                (30, ["Play", "Options", "Social", "Quit"]), (40, ["Visuals", "Sound", "Gameplay"]),
                (50, ["Basic", "Display Mode"]), (60, ["Start Benchmark"]), (70, ["Loading"]), (80, ["FPS 140"]),
                # after it, its main menu; its Benchmark tab shows the last result (owner, 2026-10-30)
                (190, ["Loading"]), (200, ["Play", "Options", "Social", "Quit"]), (210, ["Visuals", "Sound"]),
                (220, ["Start Benchmark", "Average FPS 165"])]
    p, desk, clock = player(tmp_path, menu_steps_for(397540), timeline)
    p.run()
    assert p.problem is None and 60 <= p.mark_time < 66       # after its Start click, not its late "fps"
    assert "marked at the click" in p.summary()
    assert b"Average FPS 165" in (tmp_path / "benchmark_result.png").read_bytes()
    assert p.result_shot == str(tmp_path / "benchmark_result.png")
    assert desk.parked == 5          # after each click the mouse leaves the menu (Options sat under Start's spot)
    from app.frames.game_benchmark import after_mark_seconds
    assert after_mark_seconds(menu_steps_for(397540)) >= 60 + 115 + 180 + 30 + 40      # not cut on its Visuals page
    keys = [e[1] if e[0] == "press" else (e[0], e[1]) for e in desk.events]
    after = keys[16:]                   # back from its main menu: Options and Visuals clicked, Start never
    assert after[:6] == [("mouse", (40, 110)), ("button", True), ("button", False),
                         ("mouse", (40, 10)), ("button", True), ("button", False)]
    assert all(k[0] in ("down", "up") for k in after[6:])
    keys = keys[:16]
    assert keys == [parse_chord("enter"),
                    ("mouse", (40, 110)), ("button", True), ("button", False),
                    ("mouse", (40, 10)), ("button", True), ("button", False),
                    *[("down", parse_chord("c")), ("up", parse_chord("c"))] * 3,
                    ("mouse", (40, 10)), ("button", True), ("button", False)]
    assert "benchmark started ('start benchmark' seen at 6" in p.summary() and "'start benchmark' gone at 7" in p.summary()
    from data.game_start_keys import shows_results_for
    assert not shows_results_for(397540) and shows_results_for(1174180)     # BL3 goes back to its menu


def test_the_games_results_screen_is_kept_and_the_screen_mode_read(tmp_path):
    """Owner, 2026-10-23: the result the game showed (not its first frame) and the resolution it ran at."""
    fakes = Fakes(tmp_path, game_frames=4000)
    steps = FakeSteps(fakes, mark_after=40)
    steps.started_shot = str(tmp_path / "run" / "benchmark_started.png")
    reads = []

    def reader(desktop, path):
        reads.append(path)
        path.write_bytes(b"\x89PNG\r\n\x1a\n")
        return (["Loading"] if len(reads) < 3 else ["BENCHMARK RESULTS", "Average FPS 71"]), None

    s = spec(install_path=str(fakes.install), steps=[{"see": "stop", "within": 60, "mark": True}])
    cap = GameBenchmark(s, tmp_path / "run", None, lambda m: None, linux=False, elevated_runner=fakes.elevated,
                        launcher=fakes.launcher, snapshot=fakes.snapshot, clock=fakes.clock, sleep=fakes.sleep,
                        folder_procs=fakes.folder_procs, closer=fakes.closer, desktop=object(),
                        exe_lister=lambda folder: ["Game.exe"], step_player=lambda st: steps,
                        screen_mode=lambda: "2560x1440 at 144 Hz", screen_reader=reader).run()
    shot = tmp_path / "run" / "benchmark_result.png"
    assert len(reads) == 4 and cap.display_mode == "2560x1440 at 144 Hz"     # once more after its words show
    assert {w.result.note for w in cap.windows} == {f"Proof screenshot: {shot}"}
    assert "results screen kept ('result' seen)" in cap.message
    assert all(len(w.frames) > 100 for w in cap.windows if w.result.status == "completed")


def test_the_game_is_closed_once_its_results_page_is_kept(tmp_path):
    """Owner, 2026-10-30: BL3 waited long after its benchmark; its results page is shot, then it is closed."""
    fakes = Fakes(tmp_path, game_frames=4000)
    steps = FakeSteps(fakes, mark_after=40)
    steps.result_shot = str(tmp_path / "run" / "benchmark_results.png")
    steps.done = SimpleNamespace(is_set=lambda: fakes.now[0] >= steps.t + 50)
    closed_at = []
    closer = fakes.closer
    fakes.closer = lambda started: closed_at.append(fakes.now[0]) or closer(started)
    bench(tmp_path, fakes, steps)
    assert closed_at and closed_at[0] < steps.t + 55        # not the whole wait (settle and every window)


def test_a_shot_of_another_window_is_not_the_games_results(tmp_path):
    """Owner, 2026-10-29: BL3's results were missed and a shot of the desktop was kept as them."""
    from types import SimpleNamespace
    fakes = Fakes(tmp_path, game_frames=4000)
    steps = FakeSteps(fakes, mark_after=40)
    steps.started_shot = str(tmp_path / "run" / "benchmark_started.png")

    def reader(desktop, path):
        path.write_bytes(b"\x89PNG\r\n\x1a\n")
        return ["Open reports", "Results"], None            # this app's own window, not the game's screen
    s = spec(install_path=str(fakes.install), steps=[{"see": "stop", "within": 60, "mark": True}])
    cap = GameBenchmark(s, tmp_path / "run", None, lambda m: None, linux=False, elevated_runner=fakes.elevated,
                        launcher=fakes.launcher, snapshot=fakes.snapshot, clock=fakes.clock, sleep=fakes.sleep,
                        folder_procs=fakes.folder_procs, closer=fakes.closer,
                        desktop=SimpleNamespace(foreground_pid=lambda: 999),
                        exe_lister=lambda folder: ["Game.exe"], step_player=lambda st: steps,
                        screen_mode=lambda: None, screen_reader=reader).run()
    assert "results screen not recognized; the last screenshot was kept" in cap.message


def test_fps_over_time_and_the_charts_a_game_run_stores(tmp_path):
    from app.automation.workload import RunContext, WorkloadResult
    from app.frames.game_benchmark import RecordedWindow, WindowOutcome, fps_over_time
    assert fps_over_time([10.0] * 250) == [(1.0, 100.0), (2.0, 100.0)]          # the last half second left out
    result = WorkloadResult("completed", score=100.0, unit="fps")
    samples = [(0.0, {"gpu0_load": (90.0, "%")}), (1.0, {"gpu0_load": (95.0, "%")})]
    w = RecordedWindow("game", "Game", [WindowOutcome(False, 1, result, samples, frames=[10.0] * 200)])
    out = w.run(RunContext(output_dir=str(tmp_path)))
    assert out.series["fps"] == ("FPS", [(1.0, 100.0), (2.0, 100.0)])
    assert out.series["tel_gpu0_load"][1] == [(0.0, 90.0), (1.0, 95.0)]


class PassFakes:
    """A game started once per run (pid 100, 101, ...): 30 s of menus at 100 FPS, then its benchmark at
    1000 / (20 + run) FPS until it is closed."""

    def __init__(self, tmp_path):
        self.install = tmp_path / "steamapps" / "common" / "Game"
        self.now, self.run, self.up, self.closed, self.launches = [0.0], -1, False, [], 0
        self.halted = None

    def clock(self):
        return self.now[0]

    def sleep(self, s):
        import time
        time.sleep(0.001)           # a real moment, so the PresentMon thread starts before the fake UAC wait ends
        self.now[0] += s

    def folder_procs(self):
        from app.frames.game_close import ProcInfo
        return {100 + self.run: ProcInfo(100 + self.run, 1.0, str(self.install / "Game.exe"))} if self.up else {}

    def launcher(self, *a, **kw):
        self.run, self.up, self.launches = self.run + 1, True, self.launches + 1
        return {"status": "launched", "message": "ok"}

    def closer(self, started):
        self.closed.append(sorted(started))
        self.up = False
        return "game closed"

    def elevated(self, exe, args, cwd, timeout, halt, on_started=None):
        from app.frames.elevated import ElevatedOutcome
        self.args = list(args)
        on_started()
        halt.wait(10)
        rows = []
        for r in range(self.run + 1):
            rows += [f"Game.exe,{100 + r},10.0"] * 3000 + [f"Game.exe,{100 + r},{20.0 + r}"] * (60000 // (20 + r))
        with open(args[args.index("--output_file") + 1], "w", encoding="utf-8") as f:
            f.write("Application,ProcessID,MsBetweenPresents\n" + "\n".join(rows) + "\n")
        return ElevatedOutcome("stopped", exit_code=1, terminated=True)


def test_a_built_in_benchmark_is_measured_whole_once_per_launch(tmp_path):
    """Owner, 2026-10-23: each run is the game's whole benchmark (the span its own result covers), the game is
    started anew for each, the first run is the warm-up, and the game's own numbers go next to the app's."""
    fakes = PassFakes(tmp_path)
    desk = SimpleNamespace(foreground_pid=lambda: 100 + fakes.run)
    own = []

    def own_result(app_id, since):
        own.append(app_id)
        return {"avg": 48.0, "min": 45.0, "max": 55.0}

    s = spec(install_path=str(fakes.install), steps=[{"see": "stop", "within": 60, "mark": True}],
             benchmark_seconds=60)
    assert s.whole_benchmark and s.max_record_seconds() > 3 * 60
    cap = GameBenchmark(s, tmp_path / "run", None, lambda m: None, linux=False, elevated_runner=fakes.elevated,
                        launcher=fakes.launcher, snapshot=lambda: [], clock=fakes.clock, sleep=fakes.sleep,
                        folder_procs=fakes.folder_procs, closer=fakes.closer, desktop=desk,
                        exe_lister=lambda folder: ["Game.exe"],
                        step_player=lambda st: FakeSteps(fakes, mark_after=30), own_result=own_result).run()
    assert cap.status == "recorded", cap.message
    assert "--terminate_on_proc_exit" not in fakes.args                # PresentMon outlives each run's game
    assert fakes.launches == 3 and fakes.closed == [[100], [101], [102]] and own == ["123"] * 3
    assert [(w.is_warmup, w.run_index) for w in cap.windows] == [(True, 0), (False, 1), (False, 2)]
    for r, w in enumerate(cap.windows):
        assert w.result.status == "completed", w.result.error
        assert abs(w.result.score - 1000 / (20 + r)) < 0.2                # the benchmark only, not its menus
        assert abs(w.result.metrics["duration_seconds"][0] - 60) < 0.1
        assert w.result.metrics["game_avg_fps"] == (48.0, "FPS")
        assert "Measured: the game's whole benchmark (60 s" in w.result.note
        assert "Game's own result: Average 48, Minimum 45, Maximum 55 FPS" in w.result.note
        assert f"the game's own average next to the app's: the app {w.result.score:.2f} FPS, the game 48 (" in w.result.note


def test_a_benchmark_is_measured_over_the_seconds_of_the_games_own_result(tmp_path):
    """Far Cry 6, 2026-12-23: its start word was read up to 3.6 s late, and the 60 s from there ran into the load of
    its results page. The game's own FPS per second say where its benchmark is."""
    fakes = PassFakes(tmp_path)

    def run(seconds, folder):
        fakes.run = -1
        s = spec(install_path=str(fakes.install), steps=[{"see": "stop", "within": 60, "mark": True}],
                 benchmark_seconds=50)
        return GameBenchmark(s, tmp_path / folder, None, lambda m: None, linux=False, elevated_runner=fakes.elevated,
                             launcher=fakes.launcher, snapshot=lambda: [], clock=fakes.clock, sleep=fakes.sleep,
                             folder_procs=fakes.folder_procs, closer=fakes.closer,
                             desktop=SimpleNamespace(foreground_pid=lambda: 100 + fakes.run),
                             exe_lister=lambda folder: ["Game.exe"],
                             step_player=lambda st: FakeSteps(fakes, mark_after=35),
                             own_result=lambda app_id, since: {"avg": 50.0, "seconds": seconds}).run().windows[0].result

    # 100 FPS menus, then 50 FPS: a list that begins on the last two seconds of 100 FPS
    found = run([100.0] * 2 + [50.0] * 50, "a")
    assert found.status == "completed", found.error
    assert found.metrics["duration_seconds"][0] == pytest.approx(52.0, abs=0.05)
    assert found.score == pytest.approx((200 + 2500) / 52, abs=0.05)
    assert "(52 s, the seconds in the game's own result)" in found.note
    missed = run([30.0] * 52, "b")                          # not these frames' list: as before, and said
    assert missed.score == pytest.approx(50.0, abs=0.05)
    assert "(50 s from its start)" in missed.note and "were not found in the frames" in missed.note


def test_a_run_recorded_only_from_after_its_benchmark_started_is_invalid(tmp_path):
    """RDR2, 2026-11-11: PresentMon had run 1's frames only from 135 s after the launch; its window came out as
    -17.8..252 s and was stored as a run."""
    fakes = PassFakes(tmp_path)
    desk = SimpleNamespace(foreground_pid=lambda: 100 + fakes.run)
    whole = fakes.elevated

    def elevated(exe, args, cwd, timeout, halt, on_started=None):
        out = whole(exe, args, cwd, timeout, halt, on_started)
        path = args[args.index("--output_file") + 1]
        rows = open(path, encoding="utf-8").read().splitlines()
        late = [r for r in rows if r.startswith("Game.exe,101,")][-2000:]         # only its last 42 s
        rows = [r for r in rows if not r.startswith("Game.exe,101,")] + late
        open(path, "w", encoding="utf-8").write("".join(r + chr(10) for r in rows if r))
        return out

    s = spec(install_path=str(fakes.install), steps=[{"see": "stop", "within": 60, "mark": True}],
             benchmark_seconds=60)
    cap = GameBenchmark(s, tmp_path / "run", None, lambda m: None, linux=False, elevated_runner=elevated,
                        launcher=fakes.launcher, snapshot=lambda: [], clock=fakes.clock, sleep=fakes.sleep,
                        folder_procs=fakes.folder_procs, closer=fakes.closer, desktop=desk,
                        exe_lister=lambda folder: ["Game.exe"],
                        step_player=lambda st: FakeSteps(fakes, mark_after=30)).run()
    assert [w.result.status for w in cap.windows] == ["completed", "invalid", "completed"], cap.message
    bad = cap.windows[1].result
    assert bad.score is None and "after its benchmark started" in bad.error and "not stored" in bad.error


def test_a_run_measured_over_part_of_its_benchmark_is_invalid(tmp_path, monkeypatch):
    """BL3, 2026-11-11 15:41: a 7.5 s frame 83 s into run 3's benchmark was taken for the fade back to its menu
    (loading_bounds cut the window there) and the run was stored with 75 of its 110 s."""
    from app.frames.game_benchmark import GameBenchmark as GB
    whole, calls = GB._marked_windows, []

    def cut(self, frametimes, windows, mark_shift):          # the second run's window ends early, as BL3's did
        out = whole(self, frametimes, windows, mark_shift)
        calls.append(1)
        return [(a, a + 40.0) for a, b in out] if len(calls) == 2 else out

    monkeypatch.setattr(GB, "_marked_windows", cut)
    fakes = PassFakes(tmp_path)
    desk = SimpleNamespace(foreground_pid=lambda: 100 + fakes.run)
    s = spec(install_path=str(fakes.install), steps=[{"see": "stop", "within": 60, "mark": True}],
             benchmark_seconds=60)
    cap = GameBenchmark(s, tmp_path / "run", None, lambda m: None, linux=False, elevated_runner=fakes.elevated,
                        launcher=fakes.launcher, snapshot=lambda: [], clock=fakes.clock, sleep=fakes.sleep,
                        folder_procs=fakes.folder_procs, closer=fakes.closer, desktop=desk,
                        exe_lister=lambda folder: ["Game.exe"],
                        step_player=lambda st: FakeSteps(fakes, mark_after=30)).run()
    assert [w.result.status for w in cap.windows] == ["completed", "invalid", "completed"], cap.message
    bad = cap.windows[1].result
    assert bad.score is None and "only 40 s of the benchmark's 60 s" in bad.error and "not stored" in bad.error


def test_a_run_whose_results_screen_never_shows_is_invalid(tmp_path):
    """SOTTR, 2026-11-11: a "Content is currently installing" box ended the warm-up's benchmark after 55 s; the menu
    behind it ran at 550 FPS for the rest of the measured time and the run would have been a score."""
    fakes = PassFakes(tmp_path)
    desk = SimpleNamespace(foreground_pid=lambda: 100 + fakes.run)

    def reader(desktop, path):
        path.write_bytes(b"png")
        return (["Content is currently installing"] if fakes.run == 1 else ["Results", "Average FPS 50"]), None

    s = spec(install_path=str(fakes.install), steps=[{"see": "stop", "within": 60, "mark": True}],
             benchmark_seconds=60)
    cap = GameBenchmark(s, tmp_path / "run", None, lambda m: None, linux=False, elevated_runner=fakes.elevated,
                        launcher=fakes.launcher, snapshot=lambda: [], clock=fakes.clock, sleep=fakes.sleep,
                        folder_procs=fakes.folder_procs, closer=fakes.closer, desktop=desk,
                        exe_lister=lambda folder: ["Game.exe"],
                        step_player=lambda st: FakeSteps(fakes, mark_after=30), screen_reader=reader).run()
    assert cap.status == "recorded", cap.message
    assert [w.result.status for w in cap.windows] == ["completed", "invalid", "completed"]      # the others count
    bad = cap.windows[1].result
    assert bad.score is None and "did not show its results within 60 s" in bad.error
    assert "Content is currently installing" in bad.error


def test_an_out_of_memory_crash_is_named_ends_the_runs_and_closes_the_launcher(tmp_path, monkeypatch):
    """RDR2 at Ultra on a NucBox K10, 2026-11-13: "ERR_GFX_D3D_DEFERRED_MEM Out of memory" in the warm-up, and
    Rockstar's launcher, left open, kept the next run from starting for 300 s."""
    import data.game_start_keys as keys
    monkeypatch.setattr(keys, "after_crash_close", lambda app_id: ["Launcher.exe"])
    fakes = PassFakes(tmp_path)
    desk = SimpleNamespace(foreground_pid=lambda: 100 + fakes.run)

    def reader(desktop, path):
        path.write_bytes(b"png")
        return (["ERR_GFX_D3D_DEFERRED_MEM", "Out of memory"] if fakes.run == 1 else ["Results", "Average FPS 50"]), None

    s = spec(install_path=str(fakes.install), steps=[{"see": "stop", "within": 60, "mark": True}],
             benchmark_seconds=60)
    bench = GameBenchmark(s, tmp_path / "run", None, lambda m: None, linux=False, elevated_runner=fakes.elevated,
                          launcher=fakes.launcher, snapshot=lambda: [], clock=fakes.clock, sleep=fakes.sleep,
                          folder_procs=fakes.folder_procs, closer=fakes.closer, desktop=desk,
                          exe_lister=lambda folder: ["Game.exe"],
                          step_player=lambda st: FakeSteps(fakes, mark_after=30), screen_reader=reader)
    asked = []
    # the app's own close_named (not set on the bench): it was never imported there (GEEKOM, 2026-11-18)
    import app.frames.game_close as game_close
    monkeypatch.setattr(game_close, "close_named", lambda names, **kw: asked.append((names, kw)) or ["Launcher.exe"])
    cap = bench.run()
    assert asked[0] == (["Launcher.exe"], {"since": asked[0][1]["since"], "grace_seconds": 20.0})   # the warm-up
    assert asked[1] == (["Launcher.exe"], {})                                                       # the crash
    bad = cap.windows[1].result
    assert bad.score is None and "ran out of graphics memory" in bad.error and "not stored" in bad.error
    assert [w.result.status for w in cap.windows[2:]] and all(w.result.status != "completed" for w in cap.windows[2:])
    assert "after the crash, closed Launcher.exe" in cap.message
    assert "run 0: " in cap.message and "Launcher.exe stayed open after the game closed: closed it" in cap.message


def test_a_run_that_does_not_reach_the_benchmark_ends_the_runs(tmp_path):
    fakes = PassFakes(tmp_path)
    desk = SimpleNamespace(foreground_pid=lambda: 100 + fakes.run)
    made = []

    def player(st):
        made.append(FakeSteps(fakes, mark_after=30) if not made else FakeSteps(fakes, problem="no 'stop' seen"))
        return made[-1]

    s = spec(install_path=str(fakes.install), steps=[{"see": "stop", "within": 60, "mark": True}],
             benchmark_seconds=60)
    cap = GameBenchmark(s, tmp_path / "run", None, lambda m: None, linux=False, elevated_runner=fakes.elevated,
                        launcher=fakes.launcher, snapshot=lambda: [], clock=fakes.clock, sleep=fakes.sleep,
                        folder_procs=fakes.folder_procs, closer=fakes.closer, desktop=desk,
                        exe_lister=lambda folder: ["Game.exe"], step_player=player).run()
    # the run whose menus missed is started once more (RDR2, 2026-11-11); missed again, the runs end
    assert fakes.launches == 3 and [w.result.status for w in cap.windows] == ["completed", "invalid", "invalid"]
    assert "did not reach the game's benchmark" in cap.windows[1].result.error
    assert "earlier run did not complete" in cap.windows[2].result.error
    assert "first try: " in cap.message and "second try: " in cap.message


def test_a_run_whose_menus_missed_once_is_started_again_and_counts(tmp_path):
    """RDR2, 2026-11-11: one click that opened nothing ended the whole game. The run is started once more."""
    fakes = PassFakes(tmp_path)
    desk = SimpleNamespace(foreground_pid=lambda: 100 + fakes.run)
    made = []

    def player(st):
        made.append(FakeSteps(fakes, problem="no 'stop' seen") if len(made) == 1 else FakeSteps(fakes, mark_after=30))
        return made[-1]

    s = spec(install_path=str(fakes.install), steps=[{"see": "stop", "within": 60, "mark": True}],
             benchmark_seconds=60)
    cap = GameBenchmark(s, tmp_path / "run", None, lambda m: None, linux=False, elevated_runner=fakes.elevated,
                        launcher=fakes.launcher, snapshot=lambda: [], clock=fakes.clock, sleep=fakes.sleep,
                        folder_procs=fakes.folder_procs, closer=fakes.closer, desktop=desk,
                        exe_lister=lambda folder: ["Game.exe"], step_player=player).run()
    assert fakes.launches == 4, cap.message                 # warm-up, run 1 missed, run 1 again, run 2
    assert [w.result.status for w in cap.windows] == ["completed", "completed", "completed"]
    assert (tmp_path / "run" / "run_1_again").is_dir() and "second try: " in cap.message


def test_a_run_whose_menus_missed_after_its_benchmark_is_started_again(tmp_path, monkeypatch):
    """BL3, 2026-11-11 15:32: after run 0's benchmark, Options on its main menu was never read (180 s), so its
    results page was not reached and the other runs never ran. Missed menus too: started once more, once."""
    import data.game_start_keys as keys
    monkeypatch.setattr(keys, "shows_results_for", lambda app_id: False)     # its results page is a menu step
    fakes = PassFakes(tmp_path)
    desk = SimpleNamespace(foreground_pid=lambda: 100 + fakes.run)

    class MissedAfter(FakeSteps):
        def start(self):
            super().start()
            self.done = SimpleNamespace(is_set=lambda: self.fakes.now[0] >= self.t + 90)   # at its end
            return self

    made = []

    def player(st):
        made.append(MissedAfter(fakes, mark_after=30, problem="step 6: 'options' did not appear")
                    if len(made) in (1, 3) else FakeSteps(fakes, mark_after=30))
        return made[-1]

    s = spec(install_path=str(fakes.install), steps=[{"see": "stop", "within": 60, "mark": True}],
             benchmark_seconds=60)
    cap = GameBenchmark(s, tmp_path / "run", None, lambda m: None, linux=False, elevated_runner=fakes.elevated,
                        launcher=fakes.launcher, snapshot=lambda: [], clock=fakes.clock, sleep=fakes.sleep,
                        folder_procs=fakes.folder_procs, closer=fakes.closer, desktop=desk,
                        exe_lister=lambda folder: ["Game.exe"], step_player=player).run()
    # warm-up, run 1 missed after its benchmark, run 1 again, run 2 missed: no third try, never a score
    assert fakes.launches == 4, cap.message
    assert [w.result.status for w in cap.windows] == ["completed", "completed", "invalid"], cap.message
    assert "results page" in cap.windows[2].result.error and cap.windows[2].result.score is None
    assert (tmp_path / "run" / "run_1_again").is_dir() and "second try: " in cap.message


def test_sottr_answers_its_quit_question_and_the_closer_gets_it():
    from data.game_start_keys import quit_steps_for
    from app.frames.game_close import close_game
    from app.frames.menu_steps import step_problems
    steps = quit_steps_for(750920)
    assert steps and not step_problems(steps, marked=False) and steps[0]["click"] == "yes" and quit_steps_for(397540) is None
    assert not step_problems(quit_steps_for(1174180), marked=False)
    asked, alive = [], [True]

    def polite(pids):
        asked.append(pids)
        alive[0] = False                    # the quit question answered: the game ends
        return 1
    from app.frames.game_close import ProcInfo
    out = close_game({7: ProcInfo(7, 1.0, r"C:\g\SOTTR.exe")}, alive=lambda i: alive[0], polite=polite,
                     sleep=lambda s: None)
    assert asked == [[7]] and out == "game closed (SOTTR.exe)"


def test_the_quit_steps_play_after_the_window_is_asked_to_close(tmp_path, monkeypatch):
    from app.frames import game_close, menu_steps
    played = []

    class Player:
        def __init__(self, steps, desktop, in_front, folder):
            played.append(steps)
        def run(self):
            played.append("run")
        def summary(self):
            return "clicked 'yes'"
    monkeypatch.setattr(menu_steps, "StepPlayer", Player)
    monkeypatch.setattr(game_close, "post_close", lambda pids: played.append(("close", pids)) or 1)
    s = spec(install_path=str(tmp_path), steps=[{"see": "stop", "within": 60, "mark": True}])
    s.quit_steps = [{"see": "yes", "within": 15, "click": "yes"}]
    bench = GameBenchmark(s, tmp_path / "run", None, lambda m: None, linux=False, desktop=object())
    assert bench._close_and_answer([7]) == 1
    assert played == [("close", [7]), s.quit_steps, "run"] and bench.key_notes == ["quit: clicked 'yes'"]


def test_bl3_whole_benchmark_is_measured_between_its_loads_and_closed_after_its_results_page(tmp_path):
    """Owner, 2026-10-30: BL3's numbers were far from its own (114.7 FPS): its late mark took the load back to
    its menu and the menu. Marked at its Start click, measured between the loading frames after it; closed once
    its Benchmark tab was shot."""
    from app.frames.elevated import ElevatedOutcome

    class Bl3Fakes(PassFakes):
        def elevated(self, exe, args, cwd, timeout, halt, on_started=None):
            on_started()
            halt.wait(10)
            rows = (["Game.exe,100,10.0"] * 3000 + ["Game.exe,100,250.0"] + ["Game.exe,100,20.0"] * 5700     # 114 s, as BL3's
                    + ["Game.exe,100,6800.0"] + ["Game.exe,100,3.0"] * 2000)
            with open(args[args.index("--output_file") + 1], "w", encoding="utf-8") as f:
                f.write("Application,ProcessID,MsBetweenPresents\n" + "\n".join(rows) + "\n")
            return ElevatedOutcome("stopped", exit_code=1, terminated=True)

    fakes = Bl3Fakes(tmp_path)
    steps = FakeSteps(fakes, mark_after=25)                 # its Start click, 5 s before its load
    steps.result_shot = str(tmp_path / "benchmark_result.png")
    steps.done = SimpleNamespace(is_set=lambda: fakes.now[0] >= steps.t + 164)
    s = spec(app_id="397540", install_path=str(fakes.install), warmup_runs=0, repetitions=1,
             steps=[{"see": "start", "within": 60, "mark": True}, {"see": "start", "within": 9, "shot": "x"}],
             benchmark_seconds=110)
    cap = GameBenchmark(s, tmp_path / "run", None, lambda m: None, linux=False, elevated_runner=fakes.elevated,
                        launcher=fakes.launcher, snapshot=lambda: [], clock=fakes.clock, sleep=fakes.sleep,
                        folder_procs=fakes.folder_procs, closer=fakes.closer,
                        desktop=SimpleNamespace(foreground_pid=lambda: 100), exe_lister=lambda folder: ["Game.exe"],
                        step_player=lambda st: steps, own_result=lambda *a: None).run()
    w = cap.windows[0].result
    assert w.status == "completed", w.error
    assert abs(w.score - 50.0) < 0.01                       # the benchmark's 20 ms frames only
    assert abs(w.metrics["window_start_s"][0] - (30.25 + 5)) < 0.01
    assert abs(w.metrics["duration_seconds"][0] - (114.0 - 5 - 3)) < 0.1
    assert f"Proof screenshot: {steps.result_shot}" in w.note
    assert fakes.now[0] < steps.t + 200                     # closed after its results page, not the whole wait


def test_a_word_still_sliding_in_is_clicked_where_it_stops(tmp_path):
    """BL3, 2026-10-30: its main menu slid in after the benchmark; Options was clicked where it had been read and
    Quit Game was hit. The word is read again until it holds still, and clicked there."""
    timeline = [(0, ["Back", "Social", "Store", "Options"]), (0.5, ["Play", "Options", "Store", "Quit Game"])]
    p, desk, clock = player(tmp_path, [{"see": "options", "within": 10, "settle": 1, "click": "options"},
                                       {"see": "options", "within": 10, "mark": True}], timeline)
    p.run()
    assert p.problem is None
    assert [e for e in desk.events if e[0] == "mouse"] == [("mouse", (40, 110))]       # its second line


def test_a_menu_that_grows_when_the_mouse_comes_is_clicked_where_the_word_moved(tmp_path):
    """SOTTR, 2026-11-04: Options was clicked where it was read and Challenge Tombs (the item that moved there)
    opened. With the mouse on the word the screen is read again and the click follows the word."""
    clock = Clock()
    desk = Desk(clock)

    def reader(desktop, path):
        moved = any(e[0] == "mouse" for e in desk.events)
        return boxed((["Continue"] if moved else []) + ["New Game", "Challenge Tombs", "Options"]), None
    p = StepPlayer([{"see": "options", "within": 10, "click": "options"}], desk, lambda: True, tmp_path,
                   clock=clock, sleep=clock.sleep, reader=reader)
    p.run()
    assert p.problem is None
    assert [e for e in desk.events if e[0] == "mouse"] == [("mouse", (40, 210)), ("mouse", (40, 310))]
    assert [e[1] for e in desk.events if e[0] == "button"] == [True, False]        # one click, at the new place
    assert "'options' moved under the mouse to 40,310" in p.summary()


def test_a_word_read_once_elsewhere_under_the_mouse_is_clicked_where_it_held(tmp_path):
    """SOTTR, 2026-11-04: one read while its Options page faded put 'graphics' elsewhere, the next read had no
    words; the click followed that one read and missed. A move is followed only when two reads agree."""
    clock = Clock()
    desk = Desk(clock)
    reads = []

    def reader(desktop, path):
        if any(e[0] == "mouse" for e in desk.events):
            reads.append(1)
            if len(reads) == 1:
                return boxed(["Gameplay", "Mouse", "Display and Graphics"]), None      # fading: words elsewhere
            if len(reads) == 2:
                return [], None
        return boxed(["Gameplay", "Display and Graphics"]), None
    p = StepPlayer([{"see": "graphics", "within": 10, "click": "graphics"}], desk, lambda: True, tmp_path,
                   clock=clock, sleep=clock.sleep, reader=reader)
    p.run()
    assert p.problem is None
    assert [e for e in desk.events if e[0] == "mouse"] == [("mouse", (240, 110))]     # clicked where it held
    assert [e[1] for e in desk.events if e[0] == "button"] == [True, False]
    assert "moved under the mouse" not in p.summary()


def test_a_word_read_to_the_side_under_the_mouse_is_not_followed(tmp_path):
    """BL3, 2026-11-11: with the mouse on 'Start Benchmark' its side panel showed the same words as a heading and
    the row read "S or Benchmark"; the click followed the panel and the benchmark never started."""
    clock = Clock()
    desk = Desk(clock)

    def reader(desktop, path):
        lines = boxed(["Report Type", "Start Benchmark"])
        if any(e[0] == "mouse" for e in desk.events):
            lines = boxed(["Report Type", "S or Benchmark"])
            panel = screen_text.Line("Start Benchmark")
            panel.words = (("Start", 780, 90, 80, 20), ("Benchmark", 880, 90, 80, 20))
            lines.append(panel)
        return lines, None
    p = StepPlayer([{"see": "start benchmark", "within": 10, "click": "start"}], desk, lambda: True, tmp_path,
                   clock=clock, sleep=clock.sleep, reader=reader)
    p.run()
    assert p.problem is None
    assert [e for e in desk.events if e[0] == "mouse"] == [("mouse", (40, 110))]      # clicked on the row
    assert "'start' also read at 820,100, to the side: not followed" in p.summary()


def test_the_mouse_stays_on_a_clicked_word_a_moment_before_it_leaves(tmp_path):
    """RDR2, 2026-11-11: the mouse left Graphics the moment the button came up and the page never opened (it
    stayed there on 2026-10-29 and the page opened)."""
    clock = Clock()
    desk = Desk(clock)
    parked_at = []
    to = desk.mouse_to
    desk.mouse_to = lambda x, y: (parked_at.append(clock.now) if (x, y) == (1, 1) else None, to(x, y))
    p = StepPlayer([{"see": "graphics", "within": 10, "click": "graphics", "stay": 1},
                    {"see": "graphics", "within": 10, "click": "graphics"}], desk, lambda: True, tmp_path,
                   clock=clock, sleep=clock.sleep, reader=lambda d, path: (boxed(["Graphics"]), None))
    p.run()
    assert p.problem is None
    up = [e[2] for e in desk.events if e[:2] == ("button", False)]
    # with "stay" (RDR2) it waits; without (BL3: Start sits where Options comes back) it leaves at once
    assert len(up) == 2 and len(parked_at) == 2
    assert parked_at[0] - up[0] >= 1.0 and parked_at[1] == up[1]


def test_sottr_menu_that_opens_on_options_gets_only_enter(tmp_path):
    """2026-11-11: the menu opened with Options lit; Down Down reached Quit Game and the game quit. Now the lit
    item is read first: Options lit, so Enter alone."""
    steps = [menu_steps_for(750920)[0]]
    p, desk, clock = player(tmp_path, steps, [(0, ["New Game", "Challenge Tombs", "Options", "Quit Game"])])
    p.lit = lit_by_keys(desk, "options")
    p.run()
    assert p.problem is None
    enter = parse_chord("enter")
    assert [e[:2] for e in desk.events] == [("down", enter), ("up", enter)]
    assert "'options' lit after 0 arrow key(s)" in p.summary() and desk.parked == 1    # mouse out of the way


def test_a_pick_goes_up_from_below_and_never_presses_enter_when_nothing_is_lit(tmp_path):
    step = {"see": "options", "within": 10, "pick": "options", "menu": ["new game", "options", "credits", "quit"]}
    p, desk, clock = player(tmp_path, [step], [(0, ["New Game", "Options", "Credits", "Quit"])])
    p.lit = lit_by_keys(desk, "quit")
    p.run()
    assert p.problem is None
    assert [e[1] for e in desk.events] == [parse_chord("up"), parse_chord("up"), parse_chord("enter")]
    p, desk, clock = player(tmp_path, [step], [(0, ["New Game", "Options", "Credits", "Quit"])])
    p.lit = lambda path, lines, menu: None
    p.run()
    assert "the lit item of the menu could not be told; Enter not pressed" in p.problem and desk.events == []
    assert step_problems([dict(step, menu=["new game"]), {"see": "x", "within": 5, "mark": True}]) == [
        "step 1: 'pick' needs 'see' and a 'menu' list that holds it"]


def test_lit_word_finds_the_item_on_an_orange_bar(tmp_path):
    from PySide6.QtGui import QColor, QImage
    from app.frames.menu_steps import lit_word
    image = QImage(400, 300, QImage.Format.Format_RGB32)
    image.fill(QColor(20, 22, 18))
    for x in range(40, 300):
        for y in range(100, 140):
            image.setPixelColor(x, y, QColor(190, 60, 30))          # the bar behind the second item
    path = tmp_path / "screen.png"
    image.save(str(path))
    lines = boxed(["Gamepad", "Gameplay", "Mouse"])                 # y 0, 100, 200
    assert lit_word(path, lines, ["gamepad", "gameplay", "mouse"]) == "gameplay"
    image.fill(QColor(20, 22, 18))
    image.save(str(path))
    assert lit_word(path, lines, ["gamepad", "gameplay", "mouse"]) is None    # nothing lit: no guess


def test_a_tall_ocr_box_below_the_lit_bar_does_not_hide_it(tmp_path):
    """BC-250 2026-12-15, SOTTR run 2: OCR read CREDITS with the line above as one box 103 px tall that reached into
    OPTIONS' red bar, so two items looked lit and Enter was not pressed. That box is cut to the others' height."""
    from PySide6.QtGui import QColor, QImage
    from app.frames import screen_text
    from app.frames.menu_steps import lit_word
    image = QImage(500, 500, QImage.Format.Format_RGB32)
    image.fill(QColor(20, 22, 18))
    for x in range(30, 300):
        for y in range(195, 265):               # OPTIONS' bar, its bottom under the word; its white letters
            white = 200 <= y < 230 and 45 <= x < 195 and x % 6 < 3
            image.setPixelColor(x, y, QColor(240, 240, 240) if white else QColor(190, 60, 30))
    path = tmp_path / "screen.png"
    image.save(str(path))
    words = [("NEW", 40, 20, 80, 30), ("CHALLENGE", 40, 110, 200, 30), ("OPTIONS", 45, 200, 150, 30),
             ("CREDITS", 40, 235, 150, 100), ("QUIT", 40, 380, 80, 30)]       # CREDITS read 100 px tall
    lines = []
    for w in words:
        line = screen_text.Line(w[0])
        line.words = (w,)
        lines.append(line)
    menu = ["new game", "challenge tombs", "options", "credits", "quit game"]
    assert lit_word(path, lines, menu) == "options"


def test_a_word_that_never_holds_still_is_not_clicked(tmp_path):
    p, desk, clock = player(tmp_path, [{"see": "options", "within": 10, "click": "options"},
                                       {"see": "x", "within": 1, "mark": True}],
                            [(t, ["x"] * (t % 3) + ["Options"]) for t in range(30)])
    p.run()
    assert "did not hold still" in p.problem and not [e for e in desk.events if e[0] == "mouse"]


def test_a_read_that_misses_the_word_does_not_stop_the_click(tmp_path):
    """BL3, 2026-10-30: its moving main menu read Options as "soffiAC" on the re-reads; the run stopped."""
    p, desk, clock = player(tmp_path, [{"see": "options", "within": 30, "click": "options"},
                                       {"see": "x", "within": 1, "mark": True, "optional": True}],
                            [(0, ["Options"]), (0.5, ["soffiAC"]), (6.5, ["Options"])])
    p.run()
    assert p.problem is None and ("mouse", (40, 10)) in desk.events


def test_bl3_results_shot_is_one_the_report_shows():
    """Owner, 2026-10-30: the BL3 results page was kept as benchmark_results.png, which the report does not show."""
    from app.report import PROOF_SHOTS
    shots = [s["shot"] for s in menu_steps_for(397540) if s.get("shot")]
    assert shots and all(f"{s}.png" in PROOF_SHOTS for s in shots)


def test_marks_glued_to_a_word_do_not_move_it():
    """NucBox K10, 2026-11-13: BL3's Options read now as "OPTIONS", now as "(zVOPTIONS" (a wider box), so its middle
    moved and the click gave up; the middle of its own letters stays put."""
    plain, glued = screen_text.Line("OPTIONS"), screen_text.Line("(zVOPTIONS")
    plain.words, glued.words = (("OPTIONS", 120, 400, 91, 20),), (("(zVOPTIONS", 81, 400, 130, 20),)
    assert screen_text.word_center([glued], "options") == (146, 410)                 # the whole box: 19 px off
    a = screen_text.word_center([plain], "options", own_letters=True)
    b = screen_text.word_center([glued], "options", own_letters=True)
    assert a == (165, 410) and abs(a[0] - b[0]) <= 1


def test_an_italic_a_read_as_o_still_finds_the_word():
    # owner's laptop at 1440p, 2026-11-14: BL3's "Start Benchmark" was read "Stort Benchmark" and the step gave up
    line = screen_text.Line("Stort Benchmark")
    line.words = (("Stort", 100, 400, 80, 20), ("Benchmark", 190, 400, 120, 20))
    assert screen_text.find_word([line], "start benchmark") == "start benchmark"
    assert screen_text.word_center([line], "start", own_letters=True) == (140, 410)
    assert screen_text.find_word(["Options | Visuals"], "start") is None


class Guard:
    """ForcedSettings' rewrite/check, faked: the settings were changed during the runs listed in `changed`."""
    def __init__(self, fakes, changed):
        self.fakes, self.changed, self.rewrites = fakes, changed, 0

    def rewrite(self):
        self.rewrites += 1
        return ("written again: dlss was 'Quality', set back to 'Off'" if self.fakes.run + 1 in self.changed
                and self.fakes.run >= 0 else ""), None

    def check(self):
        return "the game did not keep the forced settings: dlss was 'Quality', not 'Off'" \
            if self.fakes.run in self.changed else None


def _guarded(tmp_path, changed):
    fakes = PassFakes(tmp_path)
    s = spec(install_path=str(fakes.install), steps=[{"see": "stop", "within": 60, "mark": True}],
             benchmark_seconds=60)
    b = GameBenchmark(s, tmp_path / "run", None, lambda m: None, linux=False, elevated_runner=fakes.elevated,
                      launcher=fakes.launcher, snapshot=lambda: [], clock=fakes.clock, sleep=fakes.sleep,
                      folder_procs=fakes.folder_procs, closer=fakes.closer,
                      desktop=SimpleNamespace(foreground_pid=lambda: 100 + fakes.run),
                      exe_lister=lambda folder: ["Game.exe"], step_player=lambda st: FakeSteps(fakes, mark_after=30),
                      own_result=lambda app_id, since: None)
    b.settings_guard = guard = Guard(fakes, changed)
    return b.run(), guard


def test_settings_changed_during_one_run_make_only_that_run_invalid(tmp_path):
    # owner's laptop, 2026-11-14: NVIDIA App set SOTTR's DLSS and ray tracing between runs; all 4 were thrown away
    cap, guard = _guarded(tmp_path, changed={1})
    assert guard.rewrites == 3 and [w.result.status for w in cap.windows] == ["completed", "invalid", "completed"]
    assert "did not keep the forced settings" in cap.windows[1].result.error
    assert cap.windows[1].result.score is None


def test_settings_changed_in_two_runs_in_a_row_stop_the_runs(tmp_path):
    cap, guard = _guarded(tmp_path, changed={0, 1})
    assert guard.rewrites == 2 and [w.result.status for w in cap.windows] == ["invalid"] * 3
    assert "keeps changing the game's settings" in cap.windows[1].result.error


def test_a_game_ended_by_force_is_measured_from_where_it_really_started(tmp_path):
    """SOTTR's warm-up, owner's laptop 2026-11-14: 'Yes' to its quit question did not close it; it drew 30 s more
    until it was ended by force, and the benchmark's start put from the close request was 30 s late."""
    fakes = PassFakes(tmp_path)
    plain = fakes.elevated

    def elevated(exe, args, cwd, timeout, halt, on_started=None):
        out = plain(exe, args, cwd, timeout, halt, on_started)
        path = args[args.index("--output_file") + 1]
        rows = open(path, encoding="utf-8").read().splitlines()
        first = [i for i, r in enumerate(rows) if r.startswith("Game.exe,101,")][0]
        rows[first:first] = ["Game.exe,100,10.0"] * 3000            # run 0 drew 30 s of its menu after the close
        open(path, "w", encoding="utf-8").write("\n".join(rows) + "\n")
        return out

    def closer(started):
        fakes.closed.append(sorted(started))
        fakes.up = False
        if len(fakes.closed) == 1:
            fakes.now[0] += 30.0
            return "game closed by force after 30 s (Game.exe)"
        return "game closed"

    s = spec(install_path=str(fakes.install), steps=[{"see": "stop", "within": 60, "mark": True}],
             benchmark_seconds=60)
    cap = GameBenchmark(s, tmp_path / "run", None, lambda m: None, linux=False, elevated_runner=elevated,
                        launcher=fakes.launcher, snapshot=lambda: [], clock=fakes.clock, sleep=fakes.sleep,
                        folder_procs=fakes.folder_procs, closer=closer,
                        desktop=SimpleNamespace(foreground_pid=lambda: 100 + fakes.run),
                        exe_lister=lambda folder: ["Game.exe"], step_player=lambda st: FakeSteps(fakes, mark_after=30),
                        own_result=lambda app_id, since: None).run()
    assert cap.status == "recorded", cap.message
    for r, w in enumerate(cap.windows):
        assert w.result.status == "completed" and abs(w.result.score - 1000 / (20 + r)) < 0.2, (r, w.result)


def test_sottr_display_and_graphics_is_clicked_again_when_the_click_is_lost(tmp_path):
    # owner's laptop, 2026-11-14 (run 1, first try): the click was lost and the options list stayed 30 s
    timeline = [(0, ["Continue", "New Game", "Options", "Exit"]),
                (20, ["Audio and Languages", "Display and Graphics"]),
                (40, ["Display", "Graphics", "Run Benchmark"]), (50, ["Loading"]), (60, ["FPS 141"])]
    p, desk, clock = player(tmp_path, menu_steps_for(750920), timeline)
    p.lit = lit_by_keys(desk, "options")
    p.run()
    assert p.problem is None, p.summary()
    assert sum(1 for e in desk.events if e[0] == "button" and e[1] is True) >= 2
    assert "clicked 'graphics'" in p.summary() and "again" in p.summary()


def test_bl3_start_benchmark_misread_in_its_small_italic_font_is_still_found():
    """GEEKOM, 2026-11-17: at 1280x720 Windows read "Slorr Benchmark" and the step gave up."""
    from app.frames.screen_text import find_word
    for read in ("Slorr Benchmark", "Sturr Benchmork", "Stort Benchmark", "Start Benchmark"):
        assert find_word([read], "start benchmark") == "start benchmark"
    assert find_word(["Last Benchmark Report", "Report Type"], "start benchmark") is None


def test_far_cry_6_on_linux_reaches_options_by_keys_and_enter_only_when_it_is_lit(tmp_path):
    """Fedora 2026-11-19: under Proton Far Cry 6 did not take the app's clicks; keys reached it. 2026-11-20: not its
    lit item has a white frame, not a bright box."""
    steps = [menu_steps_for(2369390)[1]]
    words = ["New Game", "Select Save Game", "Add-ons", "Store", "Options", "Quit to Desktop"]
    p, desk, clock = player(tmp_path, steps, [(0, words)])
    p.platform = "linux"
    downs = lambda: sum(e[1] == parse_chord("s") for e in desk.events if e[0] == "down")
    # nothing lit until the first S (owner 2026-11-20: W/S move its menu), which lights New Game; each S one lower
    p.lit = lambda path, lines, menu, style="bar": (menu[downs() - 1] if downs() and style == "frame" else None)
    p.run()
    assert p.problem is None and downs() == 5, p.problem
    assert not [e for e in desk.events if e[0] == "button"]          # no click
    assert [e[:2] for e in desk.events[-2:]] == [("down", parse_chord("enter")), ("up", parse_chord("enter"))]
    p, desk, clock = player(tmp_path, steps, [(0, words)])
    p.platform = "linux"
    p.lit = lambda path, lines, menu, style="bar": None                # never lit: arrows only, no Enter
    p.run()
    assert "Enter not pressed" in p.problem and parse_chord("enter") not in [e[1] for e in desk.events]
    assert "step_1_not_lit.png" in p.problem                         # the screen it could not tell, kept
    p, desk, clock = player(tmp_path, steps, [(0, words)])
    p.lit = lambda *a, **k: None
    p.run()                                                              # Windows: the click as before
    assert p.problem is None and [e for e in desk.events if e[0] == "button"]


def test_far_cry_6_on_linux_presses_esc_once_for_a_popup_that_closes_slowly(tmp_path):
    """Fedora 2026-11-20: Ubisoft Connect's popup still showed 5 s after its Esc; a second Esc opened QUIT TO
    DESKTOP? over the menu and no Down lit anything."""
    steps = [menu_steps_for(2369390)[1]]
    words = ["New Game", "Select Save Game", "Add-ons", "Store", "Options", "Quit to Desktop"]
    p, desk, clock = player(tmp_path, steps, [(0, ["UBISOFT CONNECT", "Later"]), (8, words)])
    p.platform = "linux"
    p.lit = lambda path, lines, menu, style="bar": "options"
    p.run()
    assert p.problem is None, p.problem
    assert [e[1] for e in desk.events if e[0] == "down"].count(parse_chord("esc")) == 1


def test_far_cry_6_cancels_its_quit_box_over_the_menu_before_going_on(tmp_path):
    """Fedora 2026-11-20: Ubisoft's popup showed 17 s after its Esc, the second Esc opened QUIT TO DESKTOP? over the
    menu (its OPTIONS still read) and the app looked for the lit item under the box."""
    steps = [menu_steps_for(2369390)[1]]
    words = ["New Game", "Select Save Game", "Add-ons", "Store", "Options", "Quit to Desktop"]
    p, desk, clock = player(tmp_path, steps, [(0, ["UBISOFT CONNECT", "Later"]),
                                               (17, words + ["QUIT TO DESKTOP?", "OK", "Cancel"]), (33, words)])
    p.platform = "linux"
    p.lit = lambda path, lines, menu, style="bar": "options"
    p.run()
    assert p.problem is None, p.problem
    keys = [e[1] for e in desk.events if e[0] == "down"]
    assert keys.count(parse_chord("esc")) == 3 and parse_chord("space") not in keys
    assert "closed a popup ('quit to desktop?')" in p.summary()


def test_rdr2_on_linux_goes_to_graphics_by_its_grid_and_never_enters_another_tile(tmp_path):
    """Fedora 2026-11-20: five clicks on Graphics were not taken and Enter opened CONTROLS (its key mapping)."""
    steps = menu_steps_for(1174180)[1:3]
    tiles = ["SETTINGS", "Controls", "Display", "Audio", "Graphics", "Camera", "General"]
    p, desk, clock = player(tmp_path, steps, [(0, tiles), (12, ["GRAPHICS", "Run Benchmark Test"])])
    p.platform = "linux"
    tiles_menu = ["controls", "display", "audio", "graphics", "camera", "general"]
    at = {"i": 1}                                                    # Display lit first

    def lit(path, lines, menu, style="bar", grid=False):
        assert style == "redframe" and grid and menu == tiles_menu
        keys = [e[1] for e in desk.events if e[0] == "down"]
        i = at["i"] + 3 * keys.count(parse_chord("down")) - keys.count(parse_chord("left"))
        return tiles_menu[i]
    p.lit = lit
    p.run()
    assert p.problem is None, p.problem
    keys = [e[1] for e in desk.events if e[0] == "down"]
    assert keys[:3] == [parse_chord("down"), parse_chord("left"), parse_chord("enter")]
    assert not [e for e in desk.events if e[0] == "button"]


def test_borderlands_3_on_linux_goes_by_keys_and_selects_with_e(tmp_path):
    """Fedora 2026-11-20: under Proton BL3 took no click on Options and no Enter (PLAY stayed lit)."""
    steps = menu_steps_for(397540)[:4]
    timeline = [(0, ["PLAY", "SOCIAL", "OPTIONS", "STORE", "QUIT GAME"]), (10, ["VISUALS", "SOUND", "CONTROLS"]),
                (20, ["BASIC", "General"]), (30, ["BENCHMARK", "Report Type", "Start Benchmark"]), (40, [])]
    p, desk, clock = player(tmp_path, steps, timeline)
    p.platform = "linux"
    p.run()
    assert p.problem is None and p.mark_time is not None, p.problem
    assert any("marked at its keys" in n for n in p.notes)              # after its E, not where it was read
    assert not [e for e in desk.events if e[0] == "button"]          # no click
    keys = [e[1] for e in desk.events if e[0] == "down"]
    assert keys[:4] == [parse_chord(k) for k in ("down", "down", "e", "e")]       # Options, then Visuals
    assert keys[-2:] == [parse_chord("down"), parse_chord("e")] and parse_chord("enter") not in keys
    p, desk, clock = player(tmp_path, steps, timeline)
    p.run()                                                              # Windows: its clicks as before
    assert p.problem is None and len([e for e in desk.events if e[0] == "button"]) >= 3


def test_lit_word_finds_a_bright_box(tmp_path):
    from PySide6.QtGui import QColor, QImage
    from app.frames.menu_steps import lit_word
    image = QImage(400, 300, QImage.Format.Format_RGB32)
    image.fill(QColor(20, 22, 18))
    for x in range(0, 300):
        for y in range(100, 140):
            image.setPixelColor(x, y, QColor(235, 230, 220))        # the second item's box, filled bright
    path = tmp_path / "screen.png"
    image.save(str(path))
    lines = boxed(["Gamepad", "Gameplay", "Mouse"])
    assert lit_word(path, lines, ["gamepad", "gameplay", "mouse"], style="bright") == "gameplay"
    assert lit_word(path, lines, ["gamepad", "gameplay", "mouse"]) is None          # not an orange bar


def test_lit_word_finds_a_white_frame(tmp_path):
    """Far Cry 6 on Fedora 2026-11-20: QUIT TO DESKTOP lit by a thick white frame, the other boxes thin and dim."""
    from PySide6.QtGui import QColor, QImage
    from app.frames.menu_steps import lit_word
    image = QImage(400, 300, QImage.Format.Format_RGB32)
    image.fill(QColor(30, 25, 20))
    for y in range(90, 150):
        for x in range(72, 79):
            image.setPixelColor(x, y, QColor(240, 235, 225))        # the left side of the second item's frame
    for y in range(20, 260):
        image.setPixelColor(81, y, QColor(120, 115, 110))          # the thin dim frames of all of them
    path = tmp_path / "screen.png"
    image.save(str(path))
    lines = boxed(["Gamepad", "Gameplay", "Mouse"])
    for line in lines:                                              # words from x 100, as in its menu
        line.words = tuple((w, x + 100, y, ww, hh) for w, x, y, ww, hh in line.words)
    assert lit_word(path, lines, ["gamepad", "gameplay", "mouse"], style="frame") == "gameplay"
    image.fill(QColor(30, 25, 20))
    image.save(str(path))
    assert lit_word(path, lines, ["gamepad", "gameplay", "mouse"], style="frame") is None
    # its Options page (2026-11-20): words centred in wide boxes, the frame's top side above the lit one's words
    for y in range(72, 80):
        for x in range(90, 200):
            image.setPixelColor(x, y, QColor(240, 235, 225))
    image.save(str(path))
    assert lit_word(path, lines, ["gamepad", "gameplay", "mouse"], style="boxframe") == "gameplay"
    assert lit_word(path, lines, ["gamepad", "gameplay", "mouse"], style="frame") is None


def test_lit_word_places_an_unread_lit_item_on_the_menus_column(tmp_path):
    """Fedora 2026-11-19, SOTTR: NEW GAME on its orange bar was not read, and "new" matched the description below
    ("In New Game +"), so no item scored and Enter was never pressed."""
    from PySide6.QtGui import QColor, QImage
    from app.frames.menu_steps import lit_word
    image = QImage(600, 700, QImage.Format.Format_RGB32)
    image.fill(QColor(40, 42, 41))
    for x in range(90, 320):
        for y in range(195, 235):
            image.setPixelColor(x, y, QColor(200, 60, 40))           # the bar behind the third item (y 200)
    path = tmp_path / "screen.png"
    image.save(str(path))
    lines = []
    for text, y in (("CHALLENGE TOMBS", 300), ("OPTIONS", 400), ("CREDITS", 500), ("In New Game +", 640)):
        line = screen_text.Line(text)
        line.words = tuple((w, 100 + 60 * j, y, 50, 20) for j, w in enumerate(text.split()))
        lines.append(line)
    menu = ["continue", "load game", "new game", "challenge tombs", "options", "credits"]
    assert lit_word(path, lines, menu) == "new game"


def test_a_kde_question_over_the_game_is_waited_for_not_given_up_after_10_s(tmp_path):
    """Fedora 2026-11-20: KDE's 'python is asking to control input devices' came over BL3 and Far Cry 6 at their
    first key; the runs stopped after 10 s, named "python" (the app itself: a Wayland window has no X pid)."""
    from app.frames.menu_steps import WAYLAND_FRONT
    clock_box = []
    p, desk, clock = player(tmp_path, [{"press": "enter"}], [], front=lambda: clock_box[0].now >= 40)
    clock_box.append(clock)
    desk.foreground_pid = lambda: None
    p.platform = "linux"
    p.run()
    assert p.problem is None and any(e[0] == "down" for e in desk.events)       # pressed once Allow was given
    assert any("a desktop window came in front of the game" in n for n in p.notes)
    p, desk, clock = player(tmp_path, [{"press": "enter"}], [], front=lambda: False)
    desk.foreground_pid = lambda: None
    p.run()
    assert desk.events == [] and WAYLAND_FRONT in p.problem and "python" not in p.problem.split("(", 1)[1][:10]


def test_rdr2_waits_longer_for_its_first_load_on_linux(tmp_path):
    """Fedora 2026-11-20: its first load under Proton (shaders built, CPU 97%) outlasted 300 s."""
    from app.frames.game_benchmark import steps_bound_seconds
    steps = menu_steps_for(1174180)
    timeline = [(0, ["Story Mode", "Online", "Settings"]), (10, ["Graphics", "Display", "Audio"]),
                (20, ["Resolution", "Run Benchmark Test"]), (30, []), (700, ["Stop Benchmarking"])]
    p, desk, clock = player(tmp_path, steps, timeline)
    p.platform = "linux"
    p.lit = lambda *a, **k: "graphics"                       # Linux picks its Graphics tile by keys
    p.run()
    assert p.problem is None and 700 <= p.mark_time < 705
    p, desk, clock = player(tmp_path, steps, timeline)
    p.run()                                                  # Windows: 300 s as before
    assert p.problem and "stop" in p.problem
    assert steps_bound_seconds(steps) >= 900


def test_a_benchmark_measured_load_to_load_says_so_in_its_note(tmp_path, monkeypatch):
    """Laptop s160, 2026-11-27: SOTTR's note said "157 s from its start" over a 177 s load-to-load span."""
    import data.game_start_keys as keys
    monkeypatch.setattr(keys, "ends_at_loading", lambda app_id: True)
    fakes = PassFakes(tmp_path)
    s = spec(install_path=str(fakes.install), steps=[{"see": "stop", "within": 60, "mark": True}],
             benchmark_seconds=60)
    cap = GameBenchmark(s, tmp_path / "run", None, lambda m: None, linux=False, elevated_runner=fakes.elevated,
                        launcher=fakes.launcher, snapshot=lambda: [], clock=fakes.clock, sleep=fakes.sleep,
                        folder_procs=fakes.folder_procs, closer=fakes.closer,
                        desktop=SimpleNamespace(foreground_pid=lambda: 100 + fakes.run),
                        exe_lister=lambda folder: ["Game.exe"],
                        step_player=lambda st: FakeSteps(fakes, mark_after=30),
                        own_result=lambda app_id, since: {"avg": 48.0}).run()
    notes = [w.result.note for w in cap.windows if w.result.status == "completed"]
    assert notes and all(" s, from the load into it to the load before its results)" in n for n in notes)
    assert not any("from its start" in n for n in notes)


def test_rdr2_red_frame_is_found_at_1440p(tmp_path):
    """BC-250 2026-12-15 (1440p): the red frame is 21-26 px left of the word; the 1080p strip (8-16) missed it, so
    no tile was ever lit. A brighter picture alone is not the lit tile (it opened CONTROLS once): never a guess."""
    from PySide6.QtGui import QColor, QImage
    from app.frames.menu_steps import lit_word
    image = QImage(2560, 1440, QImage.Format.Format_RGB32)
    image.fill(QColor(8, 8, 8))
    names = ["Controls", "Display", "Audio", "Graphics", "Camera", "General"]
    words = []
    for i, name in enumerate(names):
        x0, y0 = 128 + 792 * (i % 3), 290 + 467 * (i // 3)
        words.append((name, x0 + 21, y0 + 340, 130, 35))
        shade = 40 if name == "General" else 24             # a brighter picture that is not lit
        for x in range(x0 + 10, x0 + 700, 4):
            for y in range(y0 + 10, y0 + 380, 4):
                image.setPixelColor(x, y, QColor(shade, shade, shade))
    gx, gy = 128, 290 + 467                                   # Graphics: its red frame's left side, 5 px wide
    for x in range(gx - 4, gx + 1):
        for y in range(gy - 4, gy + 395):
            image.setPixelColor(x, y, QColor(200, 30, 30))
    path = tmp_path / "screen.png"
    image.save(str(path))
    lines = [SimpleNamespace(words=words)]
    menu = [n.lower() for n in names]
    assert lit_word(path, lines, menu, style="redframe", grid=True) == "graphics"
    image.fill(QColor(8, 8, 8))
    image.save(str(path))
    assert lit_word(path, lines, menu, style="redframe", grid=True) is None


def test_far_cry_6_options_frame_is_found_at_1440p(tmp_path):
    """BC-250 2026-12-15 (1440p): the white frame's top side was 32-37 px above BENCHMARK's words, past the 1080p
    band (16-30 px): nothing was lit, 20 S keys went by and the run failed."""
    from PySide6.QtGui import QColor, QImage
    from app.frames.menu_steps import lit_word
    image = QImage(400, 1440, QImage.Format.Format_RGB32)
    image.fill(QColor(30, 25, 20))
    lines = boxed(["Gamepad", "Gameplay", "Mouse"])
    for y in range(100 - 37, 100 - 32):                          # above the second item's words (y 100)
        for x in range(0, 200):
            image.setPixelColor(x, y, QColor(240, 235, 225))
    path = tmp_path / "screen.png"
    image.save(str(path))
    assert lit_word(path, lines, ["gamepad", "gameplay", "mouse"], style="boxframe") == "gameplay"


def test_a_pick_puts_the_mouse_on_its_word_when_the_keys_light_nothing(tmp_path):
    """BC-250 2026-12-15, Far Cry 6: Ubisoft's cart icon stayed lit and 12 S lit nothing in the menu; the mouse on
    OPTIONS lights it, then Enter."""
    step = {"see": "options", "within": 10, "pick": "options", "wake": "s", "lit": "frame",
            "menu": ["new game", "store", "options", "quit to desktop"]}
    p, desk, clock = player(tmp_path, [step], [(0, ["New Game", "Store", "Options", "Quit to Desktop"])])
    moves = []
    to = desk.mouse_to
    desk.mouse_to = lambda x, y: (moves.append((x, y)), to(x, y))
    p.lit = lambda path, lines, menu, **k: "options" if moves and moves[-1] != (1, 1) else None
    p.run()
    assert p.problem is None
    assert "nothing lit after 8 key(s): the mouse on 'options'" in p.summary()
    assert "'options' lit after 8 arrow key(s)" in p.summary()
    assert [e[1] for e in desk.events if e[0] in ("down", "press")][-1] == parse_chord("enter")


def test_bl3_options_page_on_linux_is_known_by_any_of_its_words(tmp_path):
    """Owner 2026-12-17 (BC-250): BL3's slanted VISUALS was read "VIS UAL," for 30 s and the run stopped; SOUND was
    read each time. On Linux nothing is clicked there, so any word of the page is enough."""
    steps = menu_steps_for(397540)[:2]
    timeline = [(0, ["PLAY", "SOCIAL", "OPTIONS"]), (8, ["VIS UAL,", "SOUND", "CONTR ROI"])]
    p, desk, clock = player(tmp_path, steps, timeline)
    p.platform = "linux"
    p.run()
    assert p.problem is None
    assert [e[1] for e in desk.events if e[0] in ("press", "up")][-1] == parse_chord("e")


def closing_bench(tmp_path, fakes, closes, mark_after=30, extra=None):
    """The game closes by itself 20 s into its benchmark on the launches named in `closes` (0, 1, ...)."""
    plain = fakes.folder_procs

    def folder_procs():
        found = plain()
        started = getattr(fakes, "steps", None)
        if found and started is not None and fakes.run in closes and fakes.now[0] >= started.t + mark_after + 20:
            return dict(extra or {})
        return found

    def player(st):
        fakes.steps = FakeSteps(fakes, mark_after=mark_after)
        return fakes.steps

    def launcher(*a, **kw):
        fakes.steps = None
        return fakes.launcher(*a, **kw)
    s = spec(install_path=str(fakes.install), steps=[{"see": "stop", "within": 60, "mark": True}],
             benchmark_seconds=60)
    b = GameBenchmark(s, tmp_path / "run", None, lambda m: None, linux=False, elevated_runner=fakes.elevated,
                      launcher=launcher, snapshot=lambda: [], clock=fakes.clock, sleep=fakes.sleep,
                      folder_procs=folder_procs, closer=fakes.closer,
                      desktop=SimpleNamespace(foreground_pid=lambda: 100 + fakes.run),
                      exe_lister=lambda folder: ["Game.exe"], step_player=player,
                      own_result=lambda app_id, since: {"avg": 48.0})
    b.alive = lambda info: False                    # the fakes' processes are not this PC's
    b.close_named = lambda names, *a, **kw: ""
    return b


def test_a_game_that_closes_in_its_benchmark_is_run_once_more_and_goes_on(tmp_path):
    """Owner, 2026-12-27: all five games. One close may be chance: that run is repeated and the others are run."""
    fakes = PassFakes(tmp_path)
    cap = closing_bench(tmp_path, fakes, closes={1}).run()
    assert fakes.launches == 4                                                  # warm-up, run 1 twice, run 2
    assert [w.result.status for w in cap.windows] == ["completed"] * 3, [w.result.error for w in cap.windows]
    assert (tmp_path / "run" / "run_1_after_close").is_dir()


def test_a_game_that_closes_twice_in_a_row_is_not_started_again(tmp_path):
    fakes = PassFakes(tmp_path)
    cap = closing_bench(tmp_path, fakes, closes={1, 2}).run()
    assert fakes.launches == 3
    assert [w.result.status for w in cap.windows] == ["completed", "invalid", "invalid"]
    bad = cap.windows[1].result
    assert bad.score is None and bad.error.startswith("the game closed before its benchmark ended (2 tries in a row)")
    assert cap.windows[2].result.error == "not run: an earlier run did not complete"


def test_closes_with_a_good_run_between_them_do_not_end_the_game(tmp_path):
    fakes = PassFakes(tmp_path)
    cap = closing_bench(tmp_path, fakes, closes={0, 2, 4}).run()                # each run's first try
    assert fakes.launches == 6 and [w.result.status for w in cap.windows] == ["completed"] * 3


def test_a_closed_game_is_called_crashed_only_with_its_crash_window():
    from app.frames.game_close import ProcInfo
    from app.frames import game_closed as gc
    game, reporter, window = (ProcInfo(n, 1.0, f"C:\\g\\{e}.exe") for n, e in
                              enumerate(("Game", "REDEngineErrorReporter", "CrashReporter")))
    started = {1: game, 2: reporter}
    assert not gc.game_ended(started, lambda i: i is game) and not gc.game_ended({2: reporter}, lambda i: False)
    assert gc.game_ended(started, lambda i: i is reporter)
    assert gc.closed_text(started, lambda i: i is reporter) == gc.CLOSED
    assert gc.closed_text({**started, 3: window}, lambda i: i is not game) == gc.CRASHED
    launcher = ProcInfo(9, 1.0, "C:\\g\\Launcher.exe")                          # RDR2's own launcher stays open
    assert gc.game_ended({1: game, 9: launcher}, lambda i: i is launcher, "game.exe")


def test_a_short_gap_between_two_processes_of_the_game_is_no_close(tmp_path):
    """Under the grace: the process is back before 10 s have passed."""
    fakes = PassFakes(tmp_path)
    b = closing_bench(tmp_path, fakes, closes=set())
    plain = b.folder_procs

    def folder_procs():
        s = getattr(fakes, "steps", None)
        away = s is not None and s.t + 50 <= fakes.now[0] < s.t + 57
        return {} if away else plain()
    b.folder_procs = folder_procs
    cap = b.run()
    assert fakes.launches == 3 and [w.result.status for w in cap.windows] == ["completed"] * 3


def test_tomb_raider_closes_both_boxes_about_the_graphics_card(tmp_path):
    """BC-250, 2027-01-01: its second box (one button, OK) was read for 240 s and left open; the words as OCR read them."""
    timeline = [(0, ["Warning! No display adapter installed. Do you want to", "continue?"]),
                (5, ["You are running on an older version of your GPU", "display driver which could cause issues. We"]),
                (12, []), (60, ["Continue", "New Game", "Options"])]
    step = menu_steps_for(750920)[0]
    p, desk, clock = player(tmp_path, [step], timeline)
    p._t0 = clock()
    assert p._see(1, step) == "options"
    assert {"closed a popup ('adapter')", "closed a popup ('older version')"} <= set(p.notes)
