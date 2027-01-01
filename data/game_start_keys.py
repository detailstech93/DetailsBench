"""Keys the app presses inside a game after launching it, to get from its menus into the scene it measures
(a gameplay capture or a built-in benchmark without a launch argument).

    GAME_START_KEYS = {app_id: {"keys": [[seconds after the launch, "chord"], ...],
                                "verified": bool, "note": "what the keys do"}}

Chords use app/simulation/desktop.py names ("enter", "esc", "down", "alt+t"). A key is pressed only when the
foreground window belongs to a process the launch started inside the game's folder; otherwise it is skipped
and the run says so (keys never go to another program). Menus change between game versions, so an entry
stays "verified": False until it was watched on a real run with the owner; the times include loading, so
they are generous. Nothing is listed yet: each game's path is found together with the owner, screenshot by
screenshot, before it is written here.
"""

from typing import Dict, List, Optional, Tuple

GAME_START_KEYS: Dict[int, dict] = {}

# Checked menu steps to a game's built-in benchmark (app/frames/menu_steps.py): every key waits for a word read
# on the screen first. Paths come from LTT Labs' MarkBench harnesses (github.com/LTTLabsOSS/markbench-tests,
# read 2026-10-18; facts only, no code taken) and stay "verified": False until watched on a real run here.
GAME_MENU_STEPS: Dict[int, dict] = {
    1174180: {      # Red Dead Redemption 2: main menu -> Settings (Z) -> Graphics -> hold X "Run Benchmark Test"
        "steps": [
            # the main menu drops a key pressed as soon as it shows (2026-10-19): wait, and press Z again if needed
            {"see": "settings", "within": 300, "dismiss": {"strange": "enter"}, "settle": 3, "press": "z", "wait": 3},
            # the settings menu starts on the item used last (Display, Camera, ...): click Graphics where it is read
            {"see": "graphics", "within": 30, "again": {"press": "z", "every": 5}, "settle": 1, "click": "graphics",
             "stay": 1, "wait": 3,
             # Linux (Fedora 2026-11-20): five clicks on Graphics were not taken (it worked earlier that night):
             # arrow keys over its 3 x 2 tiles, Enter only once Graphics has the red frame
             # BC-250 2026-12-15: no tile had the red frame until a key was pressed: "wake" presses one
             "linux": {"click": None, "stay": None, "pick": "graphics", "lit": "redframe", "columns": 3, "wake": "down",
                       "menu": ["controls", "display", "audio", "graphics", "camera", "general"]}},
            # the mouse highlights Graphics; if the click did not open it, Enter (Select) does
            # holding X 1.5 s started it once and not the next time (2026-10-19): hold longer, and again while the
            # Graphics page (its "Run Benchmark Test") is still there
            # only while the Settings list (its GRAPHICS item) shows: Fedora 2026-11-20 the click was not taken, CONTROLS
            # was the lit item and six Enters went down to its key mapping (the game refused the remap)
            {"see": "benchmark", "within": 30, "again": {"press": "enter", "every": 4, "while": "graphics"},
             "hold": "x", "seconds": 2.5, "wait": 1,
             "linux": {"again": None}},       # Linux: Graphics was entered by its Enter in the step before
            {"press": "enter"},
            # "Stop Benchmarking" in the corner: it runs. Loading took over 3 min on the first try here
            # Linux: Fedora 2026-11-20, its first load under Proton sat over 4 min on the loading screen at 3.5 FPS
            # with the CPU at 97% (building its shaders) and the 300 s ran out
            {"see": "stop", "within": 300, "mark": True, "linux": {"within": 900},
             "again": {"hold": "x", "seconds": 2.5, "press": "enter", "every": 10, "while": "benchmark test"}},
        ],
        # it writes its results file only when it quits (2026-10-18): if closing its window asks to quit, Enter
        # answers it (not seen yet here; optional, so a game that just closes goes on)
        "quit_steps": [{"see": ["quit", "exit"], "within": 15, "optional": True, "settle": 1, "press": "enter"}],
        # after it crashed (out of memory at Ultra on a NucBox K10, 2026-11-13) Rockstar's launcher stayed open
        # outside the game folder and Steam did not start the game again for 300 s: closed after a crash only
        # (owner's OK, 2026-11-13). After a run without a crash too, when one its launch started is still open 20 s
        # after the game closed (owner's laptop 2026-11-16: it stayed 10 min and Steam did not start the next run)
        "after_crash_close": ["RockstarErrorHandler.exe", "Launcher.exe"],
        "benchmark_seconds": 270,       # about 4.5 min from "Stop Benchmarking" to the results (MarkBench)
        "screen_average": True,         # it wrote no results file on 2026-11-12; its screen shows the average
        # black fades between its five scenes ran at 250 FPS for 5-9 s each on a NucBox K10 (2026-11-13) and made
        # 26 FPS read 42: the five scenes are measured, the fades left out. Its own end-screen average is its last
        # scene only (session 18, 2026-11-14: 26.34 / 26.70 / 26.47 on screen, 26.34 / 26.71 / 26.45 from the frames)
        # its last scene runs 135-136 s; lone fast frames inside it (28, 40, 120 s in, owner's laptop 2026-11-14)
        # are not its end; from its load hitch (2026-11-16, 20 runs) it runs 132-136 s, lone frames up to 129 s in
        "scene_fades": {"scenes": 5, "own_is_last_scene": True, "last_scene_min_seconds": 130},
        "verified": True,       # passed real runs with the owner (2026-10/11)
        "note": "Settings, Graphics, hold X on Run Benchmark Test, confirm; measuring starts when "
                "'Stop Benchmarking' shows. The whole benchmark takes about 4.5 min.",
    },
    750920: {       # Shadow of the Tomb Raider: main menu -> Options -> Display and Graphics -> Run Benchmark
        # its results screen shows "Average FPS: 32" (owner, 2026-11-14), read when its results file is not found
        "screen_average": True,
        "launch_args": ["-nolauncher"],         # skips the game's own launcher window (MarkBench)
        "steps": [
            # a popup about the graphics adapter or an unavailable feature may come first: Enter closes it
            # 2026-11-04: three runs clicked Options where it was read (the menu did not move) and the game opened
            # Challenge Tombs, the item above (2026-11-11: Windows OCR gave tilted words' boxes ~80 px high; fixed in
            # screen_text). Keys instead. 2026-11-11: the menu
            # once opened on Options, Down Down reached Quit Game: arrow keys until Options is the lit item
            # BC-250 2027-01-01: after "No display adapter installed" a second box, its only button OK, stayed 240 s:
            # "You are running on an older version of your GPU display driver which could cause issues"
            {"see": "options", "within": 240,
             "dismiss": {"adapter": "enter", "unavailable": "enter", "older version": "enter"},
             "settle": 12, "pick": "options", "tap": 0.15, "wait": 3,
             "menu": ["continue", "load game", "new game", "challenge tombs", "options", "credits", "quit game"]},
            # menus remember the last item: click the word where it is read, then Enter if the click was missed
            # BC-250 2026-12-18: the second run's Enter opened Audio and Languages (the lit item of the options
            # list) and the run stopped there: Esc back to the list, read by that page's own words only
            {"see": "graphics", "within": 30, "again": {"press": "enter", "every": 5, "while": "options"},
             "dismiss": {"adjust the volume": "esc", "dialogue volume": "esc"}, "tap": 0.15,
             "settle": 1, "click": "graphics", "wait": 3},
            # R runs the benchmark from the Display and Graphics page. 2026-10-29: an instant R was not seen (five
            # times) and MarkBench's up, right first changed a setting on the page: R alone, held 0.15 s
            # owner's laptop, 2026-11-14: the click on Display and Graphics was once lost (read once, clicked at
            # once) and the options list stayed: it is clicked again while that list shows
            {"see": "benchmark", "within": 30, "settle": 1, "press": "r", "tap": 0.15, "wait": 3,
             "again": {"click": "graphics", "every": 5, "while": "audio and languages"}},
            # the benchmark shows its FPS while it runs
            {"see": "fps", "within": 180, "mark": True, "tap": 0.15,
             "again": {"press": "r", "every": 10, "while": "run benchmark"}},
        ],
        # closing its window asks whether to quit (owner, 2026-10-29: left unanswered, it was closed by force)
        "quit_steps": [{"see": "yes", "within": 15, "settle": 1, "click": "yes"}],
        # 2026-11-12: its "Frames rendered" (33,633-33,834) are the ~157 s before the load to its results; since
        # 2026-11-20 the whole ~178 s from the load into it is measured (game_benchmark._marked_windows), and this
        # 157 is the span that load is looked for before
        "benchmark_seconds": 157,
        "ends_at_loading": True,
        "verified": True,       # passed real runs with the owner (2026-10/11)
        "note": "Options, Display and Graphics, R for the benchmark; measuring starts when its FPS shows. "
                "The benchmark takes about 2.5 min.",
    },
    2369390: {      # Far Cry 6: main menu -> Options -> Video -> (E) Quality -> (E E) Advanced -> F5 Benchmark
        # Steam starts it through Ubisoft Connect (signed in by the owner); MarkBench's deprecated harness,
        # read 2026-10-19: Space skips the logos and the intro, Esc closes a "later" popup
        # keys pressed in an instant were not seen on 2026-10-23 (Space in the intro, F5): F5 is held 0.15 s.
        # Space held 0.15 s, then 2 s, did not skip the intro (owner): now pressed twice (owner's idea; the first
        # press may only show a "skip" prompt), each held 0.15 s
        "steps": [
            # Space skips the intro (owner, 2026-10-23); its first words come at about 30 s
            {"see": ["government", "original", "starring"], "within": 120, "optional": True,
             "press": "space, space", "tap": 0.15, "wait": 2},
            {"see": "options", "within": 300,
             "dismiss": {"government": "space, space", "original": "space, space", "starring": "space, space",
                         "later": "esc",
                         # Fedora 2026-11-20: Ubisoft Connect's overlay opened by itself on its Challenges &
                         # Achievements page after the intro and stayed; Esc closes it (Shift+F2 would too, but that
                         # is MangoHud's stop-log key)
                         "challenges": "esc",
                         # its quit box (Fedora 2026-11-20: a second Esc for Ubisoft's slow popup opened it): Esc is
                         # its Cancel, Space its OK
                         "quit to desktop?": "esc"},
             "tap": 0.15, "settle": 2, "click": "options", "wait": 3,
             # Linux (2026-11-19): under Proton the game did not take clicks (its cursor stayed in the middle),
             # keys did: arrow keys to Options, Enter only once its box is the lit one. Video stays a click until
             # its page has been seen on Linux
             # Fedora 2026-11-20: its lit item has a thick white frame (QUIT TO DESKTOP under its mouse), not a
             # bright box: neither 12 Downs nor 12 S were seen to light anything
             # owner 2026-11-20 11:35: its menu moves with W (up) and S (down); Down left Ubisoft's cart icon lit
             "linux": {"click": None, "pick": "options", "lit": "frame", "wake": "s", "arrows": {"down": "s", "up": "w"},
                       "dismiss_wait": 15,
                       "menu": ["new game", "select save game", "add-ons", "store", "options", "quit to desktop"]}},
            {"see": "video", "within": 30, "settle": 1, "click": "video", "wait": 3,
             # Fedora 2026-11-20 (720p): the game's cursor sat on VIDEO's V, read "IDEO"; nothing clicked. Its
             # page lights VIDEO with the same white frame: keys, the mouse parked first
             "linux": {"see": ["video", "accessibility", "controller"], "click": None, "pick": "video",
                       "lit": "boxframe", "wake": "s", "arrows": {"down": "s", "up": "w"},
                       "menu": ["accessibility", "gameplay", "audio", "video", "controller", "keyboard and mouse",
                                "hud", "3rd party", "credits", "benchmark"]}},
            # the Video page has the Video Adapter setting; E moves one tab to the right
            {"see": "adapter", "within": 30, "settle": 1, "press": "e", "wait": 2},
            {"see": "filtering", "within": 30, "press": "e, e", "wait": 2},
            # the Advanced page (Enable Framerate Lock): F5 starts the benchmark
            {"see": "lock", "within": 30, "settle": 1, "press": "f5", "tap": 0.15, "wait": 3},
            # "Toggle UI" / "Exit Benchmark" show in the lower right while it runs (Fedora 2026-11-20: "Toggle" read
            # as "toogie" on the first frame, marked 5 s late, the window reached its 60 FPS results screen: +4.8%)
            {"see": ["toggle", "exit benchmark"], "within": 90, "mark": True, "tap": 0.15,
             "again": {"press": "f5", "every": 10, "while": "lock"}},
        ],
        "benchmark_seconds": 60,        # MarkBench waits 60 s after "toggle", then for its results screen
        # FarCry6.exe ends after about 5 s and Ubisoft Connect starts it again (2026-10-23): the first exit is not
        # the game closing
        "relaunches": True,
        "verified": True,       # passed real runs with the owner (2026-10/11)
        "note": "Options, Video, two tabs right, F5 for the benchmark; measuring starts when 'Toggle UI' shows. "
                "The benchmark takes about a minute.",
    },
    397540: {       # Borderlands 3: main menu -> Options -> Visuals -> Benchmark (third tab) -> Start Benchmark
        # no launch argument starts it (AnandTech); the path is PCGamingWiki's "List of games with built-in
        # benchmarks" (read 2026-10-23). Not in MarkBench. Its tab keys are Z and C (seen on its Visuals page, 2026-10-29);
        # X there is Reset to Default: never pressed.
        "steps": [
            {"see": "options", "within": 300, "dismiss": {"press any": "enter"}, "settle": 2, "click": "options",
             "wait": 3,
             # Linux (Fedora 2026-11-20): under Proton it took no click (PLAY stayed lit) and no Enter; its own key
             # bar says E selects. Its main menu opens on PLAY: Down Down is OPTIONS
             "linux": {"click": None, "press": "down, down, e", "tap": 0.15}},
            {"see": "visuals", "within": 30, "again": {"press": "enter", "every": 5, "while": "options"},
             "settle": 1, "click": "visuals", "wait": 3,
             # owner 2026-12-17 (BC-250): its slanted VISUALS was read "VIS UAL" / "VISUA|" for 30 s and the run
             # stopped; on Linux nothing is clicked, so any word of that page shows it opened (SOUND was read each
             # time; "ccessib" is ACCESSIBILITY read without its first letter)
             "linux": {"see": ["visuals", "sound", "ccessib"], "again": None, "click": None, "press": "e"}},
            # the Visuals page opens on its first tab (Basic): C moves one tab right until the Benchmark tab shows
            # marked at its Start click: measuring starts where the load after it ends (its "fps" overlay was read
            # 44 s to 2 min late, 2026-10-30)
            {"see": "start benchmark", "within": 40, "again": {"press": "c", "every": 4}, "tap": 0.15, "settle": 1,
             "click": "start", "mark": True,
             # its Benchmark tab opens on Report Type: Down is Start Benchmark (marked where it is seen, ~1.5 s early)
             "linux": {"click": None, "press": "down, e"}},
            {"gone": "start benchmark", "within": 60, "dismiss": {"are you sure": "enter"},
             "again": {"press": "enter", "every": 10, "while": "start benchmark"},
             "linux": {"dismiss": {"are you sure": "e"}, "again": {"press": "e", "every": 10, "while": "start benchmark"}}},
            # it goes back to its main menu; its Benchmark tab then shows the last run's result (owner, 2026-10-30).
            # The screen is not read while it runs (about 110 s): reading it costs frames while it is measured
            {"wait": 115},
            {"see": "options", "within": 180, "dismiss": {"press any": "enter"}, "settle": 2, "click": "options",
             "wait": 3, "linux": {"click": None, "press": "down, down, e", "tap": 0.15}},
            {"see": "visuals", "within": 30, "again": {"press": "enter", "every": 5, "while": "options"},
             "settle": 1, "click": "visuals", "wait": 3,
             # owner 2026-12-17 (BC-250): its slanted VISUALS was read "VIS UAL" / "VISUA|" for 30 s and the run
             # stopped; on Linux nothing is clicked, so any word of that page shows it opened (SOUND was read each
             # time; "ccessib" is ACCESSIBILITY read without its first letter)
             "linux": {"see": ["visuals", "sound", "ccessib"], "again": None, "click": None, "press": "e"}},
            {"see": "start benchmark", "within": 40, "again": {"press": "c", "every": 4}, "tap": 0.15, "settle": 2,
             "shot": "benchmark_result"},       # the name the report shows (app/report.py PROOF_SHOTS)
        ],
        # "nearly two minutes" (Notebookcheck); its own CSV covers 109.07 s, and 110 s took in ~0.9 s of the slow
        # cut back to the menu: the app read 0.6% under the game (owner's laptop, session 132, 2026-11-14)
        "benchmark_seconds": 109,
        "results_screen": False,        # it goes back to its menu (owner, 2026-10-29): the shot is its FPS counter
        # measuring starts at the loading frames after the Start click and stops before the loading frame back to
        # the menu (owner, 2026-10-29)
        "starts_after_loading": True,
        "verified": True,       # passed real runs with the owner (2026-10/11)
        "note": "Options, Visuals, the Benchmark tab, Start Benchmark; measuring runs from its loading screen to the next one; then its Benchmark tab (the last result) is shot and it is closed. "
                "The benchmark takes about 2 min.",
    },
}


def menu_steps_for(app_id) -> Optional[list]:
    try:
        entry = GAME_MENU_STEPS.get(int(app_id))
    except (TypeError, ValueError):
        return None
    return [dict(s) for s in entry["steps"]] if entry else None


def _menu_entry(app_id) -> dict:
    try:
        return GAME_MENU_STEPS.get(int(app_id)) or {}
    except (TypeError, ValueError):
        return {}


def quit_steps_for(app_id) -> Optional[list]:
    """Menu steps played after the game's window is asked to close (a "quit?" question to answer), or None."""
    steps = _menu_entry(app_id).get("quit_steps")
    return [dict(s) for s in steps] if steps else None


def menu_launch_args(app_id) -> List[str]:
    """Launch flags the menu steps expect (for example a skipped launcher window)."""
    return [str(a) for a in _menu_entry(app_id).get("launch_args", [])]


def benchmark_seconds_for(app_id) -> Optional[int]:
    """About how long the game's built-in benchmark runs after the step marked as its start, or None."""
    value = _menu_entry(app_id).get("benchmark_seconds")
    return int(value) if isinstance(value, (int, float)) and value > 0 else None


def ends_at_loading(app_id) -> bool:
    """Measuring is the benchmark's length up to the loading frame before its results (Shadow of the Tomb Raider)."""
    return _menu_entry(app_id).get("ends_at_loading") is True


def screen_average(app_id) -> bool:
    """The game's own average is read from its results screen ("Average FPS: 88.9376"; Red Dead Redemption 2)."""
    return _menu_entry(app_id).get("screen_average") is True


def starts_after_loading(app_id) -> bool:
    """Measuring runs from the loading frame before the marked step to the next one (Borderlands 3)."""
    return _menu_entry(app_id).get("starts_after_loading") is True


def scene_fades(app_id) -> Optional[dict]:
    """Its benchmark's scenes, each after a fast fade that is not part of the measure (Red Dead Redemption 2)."""
    found = _menu_entry(app_id).get("scene_fades")
    return dict(found) if isinstance(found, dict) else None


def after_crash_close(app_id) -> list:
    """Programs outside the game folder that keep the game from starting again after it crashed (its launcher)."""
    return list(_menu_entry(app_id).get("after_crash_close") or [])


def shows_results_for(app_id) -> bool:
    """The game shows a results screen after its benchmark (Borderlands 3 does not: it goes back to its menu)."""
    return _menu_entry(app_id).get("results_screen", True) is not False


def relaunches_for(app_id) -> bool:
    """The game's first process ends and its launcher starts it again: its exit does not end the capture."""
    return bool(_menu_entry(app_id).get("relaunches"))


def start_keys_for(app_id) -> List[Tuple[float, str]]:
    try:
        entry = GAME_START_KEYS.get(int(app_id))
    except (TypeError, ValueError):
        return []
    if not entry:
        return []
    return [(float(at), str(chord)) for at, chord in entry.get("keys", [])]
