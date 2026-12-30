"""Checked steps through a game's menus to its built-in benchmark: each key is pressed only after the word
the step expects was read on the screen (app/frames/screen_text.py), and only into the game.

    {"see": "settings", "within": 300, "press": "z", "dismiss": {"strange": "enter"}}
        wait up to `within` s until a word is on screen, then press. While waiting, a "dismiss" word (a popup)
        gets its own key (or keys: "space, space" presses it twice). "settle": 2 waits that long after the word is seen before pressing (a menu that has
        just appeared may drop keys).
    {"see": "graphics", "within": 30, "again": {"press": "z", "every": 5}}
        while the word is not there yet, press the previous step's key again every 5 s (it was dropped).
        "again" may also "hold" a key ("seconds") before its "press", or "click" a word, and only while a "while"
        word is still on the screen (the menu that should have gone away).
    {"see": "graphics", "within": 30, "click": "graphics"}
        click the middle of that word where it was read (a menu that remembers its last item is not reached
        the same way by arrow keys each time).
    {"see": "options", "within": 30, "pick": "options", "menu": ["new game", "challenge tombs", "options"]}
        arrow keys to an item of a menu, then Enter only once that item is the lit one (an orange-red bar
        behind it, SOTTR): the lit item is read again after each Down or Up. A menu that opens on another
        item than last time (SOTTR, 2026-11-11: Down Down from a lit Options reached Quit Game) is still
        reached; when no lit item can be told, nothing is pressed and the run stops
        "lit": "bright" tells the lit item by a bright box instead (Far Cry 6); "wake": "down" presses that key
        while no item is lit yet (a menu lit only once a key is pressed), never Enter; "arrows": {"down": "s",
        "up": "w"} moves with other keys than the arrows (Far Cry 6 on Linux); "columns": 3 for a grid of tiles
        (the menu listed row by row): Down/Up to its row, then Right/Left
    {"see": "options", "within": 30, "click": "options", "linux": {"click": None, "pick": "options", ...}}
        "linux": this step's keys on Linux (None takes one out): a game under Proton may not take clicks
    {"press": "up, up, left, left, down, enter"}      chords one after another (PAUSE_SECONDS apart)
    {"hold": "x", "seconds": 1.5}                    hold a key (some menus need a long press)
    {"wait": 3}                                      let the menu open
    {"see": "lock", "within": 30, "press": "f5", "tap": 0.15}
        every key of this step (press, dismiss, again) is held that long by scan code: a game that reads the
        keyboard once a frame misses an instant press (Far Cry 6's F5 and Space, 2026-10-23)
    {"see": "stop", "within": 120, "mark": True}     the benchmark is running: measuring starts here
    {"gone": "start benchmark", "within": 60}       wait until a word has left the screen (the menu closed)
    {"see": "start benchmark", "within": 40, "shot": "results"}
        after the mark: keep this screen as the results shot (a game whose results show on a menu page,
        Borderlands 3); the game is closed as soon as it is kept

A "see" with "optional": True goes on when the word does not come. Anything else that goes wrong (the word
never comes, the game is not in front, the screen cannot be read) stops the steps: no key is guessed, the
run fails with what was last seen, and that screenshot stays in the run folder. Runs in its own thread so
the capture loop keeps its timing.
"""

import sys
import threading
import time
from pathlib import Path
from typing import Callable, List, Optional

from app.frames.screen_text import find_word, read_screen, word_center

PAUSE_SECONDS = 0.5
LOOK_EVERY_SECONDS = 1.0
CLICK_SETTLE_SECONDS = 0.3          # the menu highlights the item under the mouse before the click
DISMISS_PAUSE_SECONDS = 3.0         # a popup closes before the screen is read again
PARK_POINT = (1, 1)                 # the mouse waits here after a click: a menu item under it lights up and is
                                    # misread (BL3's Options under the spot of Start, 2026-10-30)
CLICK_HOLD_SECONDS = 0.15           # button down this long: a game that reads the mouse once a frame sees it
STILL_PIXELS = 8                    # a word read twice this close is not moving
STILL_READS = 10                    # reads to wait for a menu that is still sliding in
HOVER_READS = 3                     # reads with the mouse on the word: a menu may change when the mouse comes
PICK_READS = 5                      # reads to tell the lit item before a pick gives up
FRONT_GRACE_SECONDS = 10.0          # the game may lose the front briefly while it changes video mode
# Windows' own questions over a new game (the Firewall's "allow networks to access this app?", NucBox K10
# 2026-11-13: RDR2 failed twice behind it). Someone must answer it at the PC: the app waits, says so, never answers
# The phone page shows its words and buttons (app/frames/windows_prompt.py); the owner's tap is clicked here
WINDOWS_PROMPTS = {"pickerhost.exe"}
# Fedora KDE 2026-11-19/20: "python is asking to control input devices" (XWayland's question for the app's keys)
# came in front at the first key of BL3, Far Cry 6 and RDR2 runs; the run gave up after 10 s
WAYLAND_FRONT = "a desktop window, not the game (KDE's question 'python is asking to control input devices'?)"
PROMPT_WAIT_SECONDS = 600.0
PROMPT_CHOICES = ("Allow", "Cancel")


def prompt_text(lines: List[str]) -> str:
    """The question's own words out of a screen read: from "Do you want" up to its buttons or "Show more"."""
    low = [x.lower() for x in lines]
    start = next((k for k, x in enumerate(low) if "do you want" in x), 0)
    out = []
    for line in lines[start:start + 8]:
        if line.strip().lower() in ("show more",) + tuple(c.lower() for c in PROMPT_CHOICES):
            break
        out.append(line.strip())
    return " ".join(out)[:400]
LOG_NAME = "screen_log.txt"          # what every read saw


def step_problems(steps, marked: bool = True) -> List[str]:
    """What is wrong in a steps list (empty when usable). marked False: no start mark needed (quit steps)."""
    from app.simulation.desktop import parse_chord
    out = []
    if not isinstance(steps, list) or not steps:
        return ["no steps"]
    for i, s in enumerate(steps, 1):
        if not isinstance(s, dict):
            out.append(f"step {i} is not a dict")
            continue
        chords = [c.strip() for c in str(s.get("press", "")).split(",") if c.strip()]
        chords += [str(s["hold"])] if "hold" in s else []
        chords += [c.strip() for k in (s.get("dismiss") or {}).values() for c in str(k).split(",") if c.strip()]
        again = s.get("again")
        if again is not None:
            if not (isinstance(again, dict) and (again.get("press") or again.get("hold") or again.get("click"))
                    and isinstance(again.get("every"), (int, float)) and again["every"] > 0
                    and ("see" in s or "gone" in s)):
                out.append(f"step {i}: 'again' needs 'see', 'press', 'hold' or 'click', and 'every' seconds")
            else:
                chords += [str(again[k]) for k in ("press", "hold") if again.get(k)]
        out += [f"step {i}: unknown key {c!r}" for c in chords if parse_chord(c) is None]
        if not any(k in s for k in ("see", "gone", "press", "hold", "wait")):
            out.append(f"step {i} does nothing")
        if "shot" in s and "see" not in s:
            out.append(f"step {i}: 'shot' needs 'see'")
        if "click" in s and "see" not in s:
            out.append(f"step {i}: 'click' needs 'see'")
        if "pick" in s and not ("see" in s and isinstance(s.get("menu"), list)
                                and str(s["pick"]).lower() in [str(m).lower() for m in s["menu"]]):
            out.append(f"step {i}: 'pick' needs 'see' and a 'menu' list that holds it")
        if ("see" in s or "gone" in s) and not (isinstance(s.get("within"), (int, float)) and s["within"] > 0):
            out.append(f"step {i}: {'see' if 'see' in s else 'gone'!r} needs 'within' seconds")
    if marked and not any(s.get("mark") for s in steps if isinstance(s, dict)):
        out.append("no step marks the start of the benchmark")
    return out



def _word_box(lines, word):
    for line in lines:
        for text, x, y, w, h in getattr(line, "words", ()):
            if word.lower() in text.lower():
                return x, y, w, h
    return None


def _median(values):
    values = sorted(values)
    return values[len(values) // 2] if len(values) % 2 else (values[len(values) // 2 - 1] + values[len(values) // 2]) / 2


def _menu_boxes(lines, menu) -> dict:
    """{item: box} of the menu's items, placed on the menu's own column. OCR often misses the lit item (Fedora
    2026-11-19, SOTTR: white NEW GAME on its orange bar was read as noise) and the first word may match other text
    (the description below: "In New Game +"). From the items read, the line they stand on is found (the step most pairs agree on);
    a match off that line is dropped, and an item not read gets the box where it must be."""
    found = {i: box for i, item in enumerate(menu) if (box := _word_box(lines, item.split()[0])) is not None}
    centre = {i: y + h / 2 for i, (x, y, w, h) in found.items()}
    steps = [(centre[j] - centre[i]) / (j - i) for i in centre for j in centre if i < j]
    agree = lambda s: sum(abs(t - s) <= 0.1 * abs(s) for t in steps)
    step = max(steps, key=agree, default=0.0)          # the step most pairs agree on (a wrong match is outvoted)
    if len(found) < 3 or abs(step) < 5:                # too few to tell a column (or not a vertical list)
        return {menu[i]: box for i, box in found.items()}
    start = _median([c - step * i for i, c in centre.items()])
    on_line = {i: box for i, box in found.items() if abs(centre[i] - (start + step * i)) <= 0.4 * abs(step)}
    if len(on_line) < 2:
        return {menu[i]: box for i, box in found.items()}
    x = round(_median([b[0] for b in on_line.values()]))
    w = round(_median([b[2] for b in on_line.values()]))
    h = round(_median([b[3] for b in on_line.values()]))
    # BC-250 2026-12-15 (SOTTR): OCR read CREDITS with the line above as one box 103 px tall, reaching into OPTIONS'
    # lit bar; a box much taller than the others is cut to their height on its own line
    fit = lambda i, b: b if b[3] <= 1.5 * h else (b[0], round(start + step * i - h / 2), b[2], h)
    return {item: fit(i, on_line[i]) if i in on_line else (x, round(start + step * i - h / 2), w, h)
            for i, item in enumerate(menu)}


def lit_word(image_path, lines, menu, style: str = "bar", grid: bool = False) -> Optional[str]:
    """The item of `menu` with an orange-red bar behind it (SOTTR's lit item), or None when none clearly is.
    style "bright": the item whose box is filled bright (dark letters on it). style "frame": the item with a
    thick white frame (Far Cry 6's main menu, Fedora 2026-11-20: QUIT TO DESKTOP's left side 0.52 bright, the
    others 0.00-0.01). style "boxframe": that frame seen above centred words (its Options page, Fedora
    2026-11-20: VIDEO's top side 1.0 white, the others 0.0). style "redframe": a red frame round its tile (RDR2's Settings, Fedora 2026-11-20: the lit
    Controls 0.38 red left of its word, the others 0.00).
    An item is found by its first word (OCR may misread the rest). grid: tiles in rows (RDR2's Settings), each item
    where it was read (the column fit of _menu_boxes is for a list)."""
    from PySide6.QtGui import QImage
    image = QImage(str(image_path))
    if image.isNull():
        return None
    scores = {}
    boxes = ({m: b for m in menu if (b := _word_box(lines, m.split()[0])) is not None} if grid
             else _menu_boxes(lines, menu))
    for item, box in boxes.items():
        x, y, w, h = box
        hits = total = 0
        if style == "boxframe":         # the band above its words, where the frame's top side is (centred words)
            # measured at 1080p; at 1440p Far Cry 6's frame is 32-37 px above the word (BC-250 2026-12-15)
            k = max(1.0, image.height() / 1080)
            for px in range(x, min(image.width(), x + w), 3):
                for py in range(max(0, y - round(30 * k)), max(0, y - round(16 * k))):
                    total += 1
                    hits += image.pixelColor(px, py).lightness() > 200
            scores[item] = hits / total if total else 0.0
            continue
        if style in ("frame", "redframe"):      # the strip left of its words, where the frame's left side is
            near, far = (14, 30) if style == "frame" else (8, 16)
            # measured at 1080p; at 1440p RDR2's red frame is 21-26 px left of the word (BC-250 2026-12-15)
            k = max(1.0, image.height() / 1080)
            near, far = (round(near * k), round(far * k)) if style == "frame" else (round(6 * k), round(22 * k))
            for px in range(max(0, x - far), max(0, x - near)):
                for py in range(max(0, y - 20), min(image.height(), y + h + 20)):
                    c = image.pixelColor(px, py)
                    total += 1
                    hits += (c.lightness() > 200 if style == "frame" else
                             c.red() > 120 and c.red() > 1.6 * c.green() and c.red() > 1.8 * c.blue())
            scores[item] = hits / total if total else 0.0
            continue
        for px in range(max(0, x - 10), min(image.width(), x + w + 10), 3):
            for py in range(max(0, y), min(image.height(), y + h), 3):
                c = image.pixelColor(px, py)
                total += 1
                if style == "bright":
                    hits += c.lightness() > 170
                else:
                    hits += c.red() > 120 and c.red() > 1.6 * c.green() and c.red() > 1.8 * c.blue()
        scores[item] = hits / total if total else 0.0
    if style in ("frame", "redframe", "boxframe"):
        best = max(scores, key=scores.get, default=None)
        if best is None or scores[best] < 0.2 or any(v > 0.5 * scores[best] for k, v in scores.items() if k != best):
            return None
        return best
    if style == "bright":           # white letters on a dark box light up part of it: a lit box is mostly bright
        best = max(scores, key=scores.get, default=None)
        if best is None or scores[best] < 0.6 or any(v > 0.5 * scores[best] for k, v in scores.items() if k != best):
            return None
        return best
    best = max(scores, key=scores.get, default=None)
    # SOTTR on Fedora 2026-11-20: QUIT GAME lit, its box (QUIT only) 0.14 red between white letters, the others 0.0
    if best is None or scores[best] < 0.05 or any(v > scores[best] / 2 for k, v in scores.items() if k != best):
        return None
    return best


def _front_name(desktop) -> str:
    """The program in front, for the note (the game lost the front to it)."""
    try:
        import psutil
        pid = desktop.foreground_pid()
        if pid is None:         # Linux: a Wayland window (psutil.Process(None) would name this app: "python")
            return WAYLAND_FRONT
        return psutil.Process(pid).name()
    except Exception:
        return "another window"

PLATFORM = sys.platform           # the tests set it: they must not depend on the host
LINUX_TAP_SECONDS = 0.15


class StepPlayer:
    def __init__(self, steps: List[dict], desktop, in_front: Callable[[], bool], folder: Path,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
                 reader: Callable = read_screen, stop: Optional[threading.Event] = None, lit: Callable = lit_word):
        self.steps = steps
        self.lit = lit
        self.platform = PLATFORM
        self.desktop = desktop
        self.in_front = in_front
        self.folder = Path(folder)
        self.clock = clock
        self.sleep = sleep
        self.reader = reader
        self.stop = stop or threading.Event()
        self.notes: List[str] = []
        self.started_shot: Optional[str] = None     # benchmark_started.png, kept for the report
        self.result_shot: Optional[str] = None      # a "shot" step's screenshot: the benchmark's results
        self.problem: Optional[str] = None
        self.out_of_memory = ""                      # the game's own window says so: what it said
        self.mark_time: Optional[float] = None       # clock() when the mark step's word was seen
        self.done = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._t0 = None
        self._lines: List[str] = []            # the last screen read
        self.waiting = ""                       # a Windows question in front of the game, for the run's status

    # thread
    def start(self) -> "StepPlayer":
        self._t0 = self.clock()
        self._thread = threading.Thread(target=self.run, name="menu-steps", daemon=True)
        self._thread.start()
        return self

    def join(self, timeout: Optional[float] = None) -> None:
        if self._thread is not None:
            self._thread.join(timeout)

    def run(self) -> None:
        if self._t0 is None:
            self._t0 = self.clock()
        try:
            if self.desktop is None:
                raise _Stop("keys and screen reading need Windows or a Linux X11 session")
            for i, step in enumerate(self.steps, 1):
                if self.stop.is_set():
                    raise _Stop("stopped")
                self._step(i, step)
        except _Stop as e:
            self.problem = str(e)
        except Exception as e:                  # a bug or a Windows error: stop, never guess
            self.problem = f"steps stopped: {e}"
        finally:
            self.done.set()

    # steps
    def _at(self) -> str:
        return f"{self.clock() - self._t0:.0f} s"

    def _step(self, i: int, step: dict) -> None:
        if self.platform.startswith("linux") and isinstance(step.get("linux"), dict):
            # Linux's own way for this step (Far Cry 6, 2026-11-19: under Proton the game did not take the app's
            # clicks, its cursor stayed in the middle; keys reached it): None takes a key out
            step = {k: v for k, v in {**step, **step["linux"]}.items() if v is not None}
        if "see" in step or "gone" in step:
            found = self._see(i, step)
            if found is None:
                return                          # optional and not seen
            if step.get("mark"):
                self.mark_time = self.clock()
                self.notes.append(f"benchmark started ({found!r} seen at {self._at()})")
                self.started_shot = self._keep_shot("benchmark_started.png")
            if step.get("settle"):
                self.sleep(float(step["settle"]))
            if step.get("shot"):
                self.reader(self.desktop, self.folder / "screen.png")      # after the settle: the page drawn
                self.result_shot = self._keep_shot(f"{step['shot']}.png")
                self.notes.append(f"kept the results screen at {self._at()}")
            if "click" in step:
                self._click(i, str(step["click"]), float(step.get("stay", 0)))
                if step.get("mark"):        # marked at its click, not where its word was first read: on a NucBox
                    self.mark_time = self.clock()       # K10 (2026-11-13) BL3's click came 8 s later, and a menu
                    self.notes.append(f"marked at the click ({self._at()})")    # stutter between was taken for its load
            if "pick" in step:
                self._pick(i, step)
        chords = [c.strip() for c in str(step.get("press", "")).split(",") if c.strip()]
        for chord in chords:
            self._press(chord, step.get("tap"))
            self.sleep(PAUSE_SECONDS)
        if chords and step.get("mark") and "see" in step and "click" not in step:
            # marked at its keys, as a click is (BL3 on Linux, Fedora 2026-11-20: marked where Start Benchmark was
            # read, 3 s before its E, the app read 4.4% over the game's own)
            self.mark_time = self.clock()
            self.notes.append(f"marked at its keys ({self._at()})")
        if "hold" in step:
            self._hold(str(step["hold"]), float(step.get("seconds", 1.0)))
        if "wait" in step:
            self.sleep(float(step["wait"]))

    def _see(self, i: int, step: dict) -> Optional[str]:
        gone = "see" not in step
        words = step["gone"] if gone else step["see"]
        dismiss = step.get("dismiss") or {}
        again = step.get("again")
        deadline = self.clock() + float(step["within"])
        next_again = self.clock() + float(again["every"]) if again else None
        last: List[str] = []
        error = None
        while True:
            if self.stop.is_set():
                raise _Stop("stopped")
            try:
                front = self.in_front()     # brings the game back when it lost the front (it minimizes itself)
            except Exception:
                front = True                # cannot tell
            lines, error = self.reader(self.desktop, self.folder / "screen.png")
            self._log(i, lines, error)
            if not error:
                last = self._lines = lines
                # RDR2 at Ultra on a 4 GB card (ASUS TUF A15, 2026-12-30): its window was read for 270 s and nothing
                # done. By its own code, or in the game's window: another program may show these words too
                if find_word(lines, "out of memory") and (front or find_word(lines, "err_gfx")):
                    self.out_of_memory = ", ".join(lines)[:200]
                    self._keep_shot("out_of_memory.png")
                    raise _Stop(f"step {i}: the game says it is out of memory ({self._at()})")
                found = find_word(lines, words)
                if found and step.get("mark") and not front:
                    found = None            # the same day: "stop" read on this app's own Stop button, the game gone
                popup = find_word(lines, list(dismiss))
                if gone and not found and not popup:
                    self.notes.append(f"{words!r} gone at {self._at()}")
                    return str(words)
                # a popup first, even over the wanted word: FC6's QUIT TO DESKTOP? box sits over its menu
                # (Fedora 2026-11-20) and the menu cannot be used under it
                if found and not gone and not popup:
                    self.notes.append(f"saw {found!r} at {self._at()}")
                    return found
                if popup:
                    for n, chord in enumerate(c.strip() for c in str(dismiss[popup]).split(",") if c.strip()):
                        if n:
                            self.sleep(PAUSE_SECONDS)
                        self._press(chord, step.get("tap"))
                    self.notes.append(f"closed a popup ({popup!r})")
                    # one key per popup: a second Enter would hit the menu. Fedora 2026-11-20: Ubisoft Connect's
                    # popup still showed 5 s after its Esc under Proton; a second Esc opened QUIT TO DESKTOP?
                    self.sleep(float(step.get("dismiss_wait", DISMISS_PAUSE_SECONDS)))
                elif again and self.clock() >= next_again and (not again.get("while")
                                                               or find_word(lines, again["while"])):
                    if again.get("hold"):
                        self._hold(str(again["hold"]), float(again.get("seconds", 1.0)))
                        self.notes[-1] += " again"
                    if again.get("press"):
                        self._press(str(again["press"]), step.get("tap"))
                        self.notes[-1] += " again"
                    if again.get("click"):
                        self._click(i, str(again["click"]))
                        self.notes[-1] += " again"
                    next_again = self.clock() + float(again["every"])
            if self.clock() >= deadline:
                break
            self.sleep(LOOK_EVERY_SECONDS)
        wanted = words if isinstance(words, str) else " / ".join(words)
        if step.get("optional"):
            self.notes.append(f"{wanted!r} not seen (optional)")
            return None
        shot = self._keep_shot(f"step_{i}_not_found.png")
        seen = ", ".join(last[:8]) if last else ("nothing: " + error if error else
                                                 "no words at all (a black screenshot? use borderless window)")
        raise _Stop(f"step {i}: {wanted!r} did not {'go away' if gone else 'appear'} within {step['within']:g} s; the screen showed: "
                    f"{seen}" + (f" (screenshot {shot})" if shot else ""))

    def _check_front(self, what: str) -> None:
        deadline = self.clock() + FRONT_GRACE_SECONDS
        asked = None
        from app.frames import windows_prompt
        try:
            while not self.in_front():
                front = _front_name(self.desktop)
                if asked is None and front == WAYLAND_FRONT:
                    asked = self.clock()
                    deadline = asked + PROMPT_WAIT_SECONDS
                    self.waiting = ("A desktop question is in front of the game (KDE: 'python is asking to control "
                                    "input devices'): tick 'Always allow' and press Allow at the PC; the run goes on.")
                    self.notes.append(f"a desktop window came in front of the game ({self._at()}"
                                      + (f"; {self.desktop.front_why}" if getattr(self.desktop, "front_why", "") else "")
                                      + ")")
                if asked is None and front.lower() in WINDOWS_PROMPTS:
                    asked = self.clock()
                    deadline = asked + PROMPT_WAIT_SECONDS
                    lines, error = self.reader(self.desktop, self.folder / "screen.png")
                    self._log(0, lines, error)
                    lines = [] if error else lines
                    choices = [c for c in PROMPT_CHOICES if word_center(lines, c, own_letters=True)]
                    windows_prompt.ask(prompt_text(lines) or "A Windows question is in front of the game.", choices)
                    self.waiting = ("A Windows question is in front of the game: answer it on the phone page or at "
                                    "the PC; the run goes on after it.")
                    self.notes.append(f"a Windows question came in front of the game ({front}, at {self._at()}): "
                                      f"{prompt_text(lines)[:120]!r}")
                choice = windows_prompt.take() if asked is not None else None
                if choice:
                    lines, error = self.reader(self.desktop, self.folder / "screen.png")
                    point = None if error else word_center(lines, choice, own_letters=True)
                    if point is None:
                        self.notes.append(f"{choice!r} answered on the phone, but not read on the screen: not clicked")
                    else:
                        self.desktop.mouse_to(*point)
                        self.sleep(CLICK_SETTLE_SECONDS)
                        self.desktop.mouse_button(True)
                        try:
                            self.sleep(CLICK_HOLD_SECONDS)
                        finally:
                            self.desktop.mouse_button(False)
                        self.desktop.mouse_to(*PARK_POINT)
                        self.notes.append(f"clicked {choice!r} on the Windows question: the owner's answer on the "
                                          f"phone page ({self._at()})")
                        windows_prompt.clear()
                        deadline = self.clock() + FRONT_GRACE_SECONDS   # the game comes back in front
                if self.clock() >= deadline or self.stop.is_set():
                    raise _Stop(f"{what} not sent: the game was not in front ({front} was)"
                                + (f"; a Windows question waited {PROMPT_WAIT_SECONDS:.0f} s unanswered"
                                   if asked is not None and windows_prompt.asked() else ""))
                self.sleep(0.5)
        finally:
            self.waiting = ""
            if asked is not None:
                windows_prompt.clear()

    def _press(self, chord: str, tap: Optional[float] = None) -> None:
        # Linux: a key let go at once is missed by a Proton game that reads keys once a frame (Fedora 2026-11-19,
        # RDR2 at about 25 FPS: Z six times, its Settings never opened); held as SOTTR's and BL3's taps are
        tap = tap or (LINUX_TAP_SECONDS if self.platform.startswith("linux") else None)
        if tap:
            self._hold(chord, float(tap))           # its note says "held"
            return
        from app.simulation.desktop import parse_chord
        self._check_front(chord)
        self.desktop.press(parse_chord(chord))
        self.notes.append(f"pressed {chord}")

    def _pick(self, i: int, step: dict) -> None:
        menu = [str(m).lower() for m in step["menu"]]
        target = str(step["pick"]).lower()
        self.desktop.mouse_to(*PARK_POINT)          # an item under the mouse lights up
        moves = misses = 0
        hovered = False
        style = {"style": step["lit"]} if "lit" in step else {}
        if int(step.get("columns", 1)) > 1:
            style["grid"] = True
        wake = str(step.get("wake", ""))        # a menu with no lit item until a key is pressed (Far Cry 6)
        keys = {"down": "down", "up": "up", **(step.get("arrows") or {})}
        while True:
            if self.stop.is_set():
                raise _Stop("stopped")
            lines, error = self.reader(self.desktop, self.folder / "screen.png")
            self._log(i, lines, error)
            lit = None if error else self.lit(self.folder / "screen.png", lines, menu, **style)
            if lit is None and wake and not error and moves < 2 * len(menu):
                self._press(wake, step.get("tap"))     # an arrow key: lights an item, never chooses one
                moves += 1
                self.sleep(PAUSE_SECONDS)
                continue
            # BC-250 2026-12-15, Far Cry 6: the game kept Ubisoft's cart icon lit and 12 S lit nothing in its
            # menu; an item under the mouse lights up (Fedora 2026-11-20): the mouse goes to the word once
            point = None if (lit is not None or hovered or not wake or error) else word_center(lines, target,
                                                                                              own_letters=True)
            if point is not None:
                hovered = True
                self.desktop.mouse_to(*point)
                self.notes.append(f"nothing lit after {moves} key(s): the mouse on {target!r}")
                self.sleep(CLICK_SETTLE_SECONDS)
                continue
            if lit is None:
                misses += 1
                if misses >= PICK_READS:      # its screen kept: the quit steps after it write screen.png again
                    shot = self._keep_shot(f"step_{i}_not_lit.png")
                    raise _Stop(f"step {i}: the lit item of the menu could not be told; Enter not pressed"
                                + (f" (screenshot {shot})" if shot else ""))
                self.sleep(LOOK_EVERY_SECONDS)
                continue
            misses = 0
            if lit == target:
                self._press("enter", step.get("tap"))
                self.notes.append(f"{target!r} lit after {moves} arrow key(s), Enter at {self._at()}")
                return
            if moves >= 2 * len(menu):
                raise _Stop(f"step {i}: {target!r} did not light up after {moves} arrow keys ({lit!r} lit); "
                            "Enter not pressed")
            here, there, cols = menu.index(lit), menu.index(target), int(step.get("columns", 1))
            if here // cols != there // cols:       # a grid of tiles (RDR2's Settings): the row first
                key = keys["down"] if here < there else keys["up"]
            else:
                key = "right" if here % cols < there % cols else "left"
            self._press(key, step.get("tap"))
            moves += 1
            self.sleep(PAUSE_SECONDS)

    def _click(self, i: int, word: str, stay: float = 0.0) -> None:
        point = word_center(self._lines, word, own_letters=True)    # marks glued to it do not move it
        if point is None:
            raise _Stop(f"step {i}: {word!r} was read but not where it is on the screen; nothing clicked")
        # read again: a menu still sliding in moves its words, and BL3's Quit Game was clicked for Options
        # where Options had been read (2026-10-30)
        # a read that misses the word is skipped: BL3's moving main menu reads Options as "soffiAC" now and then,
        # and five such misses stopped its run (2026-10-30)
        for _ in range(STILL_READS):
            self.sleep(LOOK_EVERY_SECONDS)
            lines, error = self.reader(self.desktop, self.folder / "screen.png")
            self._log(i, lines, error)
            now = None if error else word_center(lines, word, own_letters=True)
            if now is None:
                continue
            if abs(now[0] - point[0]) <= STILL_PIXELS and abs(now[1] - point[1]) <= STILL_PIXELS:
                break
            point = now
        else:
            raise _Stop(f"step {i}: {word!r} did not hold still on the screen; nothing clicked")
        self._check_front(f"click on {word!r}")
        self.desktop.mouse_to(*point)
        self.sleep(CLICK_SETTLE_SECONDS)
        # SOTTR, 2026-11-04: Options read at y 367 and clicked there opened Challenge Tombs (2026-10-29 it was
        # read at 443): its menu seems to grow when the mouse comes. Read again with the mouse there; follow a move
        # only when two reads agree (2026-11-04: one read while SOTTR's Options page faded put 'graphics' 90 px off)
        near = lambda a, b: abs(a[0] - b[0]) <= STILL_PIXELS and abs(a[1] - b[1]) <= STILL_PIXELS
        seen = point
        for _ in range(HOVER_READS):
            self.sleep(LOOK_EVERY_SECONDS)
            lines, error = self.reader(self.desktop, self.folder / "screen.png")
            self._log(i, lines, error)
            now = None if error else word_center(lines, word, own_letters=True)
            if now is None or near(now, point):
                break
            # a growing menu moves its words up or down; a word far to the side is another copy of it: BL3's side
            # panel heads "Start Benchmark" while its row read "S or Benchmark", and that click missed (2026-11-11)
            if abs(now[0] - point[0]) > max(STILL_PIXELS, abs(now[1] - point[1]) / 4):
                self.notes.append(f"{word!r} also read at {now[0]},{now[1]}, to the side: not followed")
                break
            if not near(now, seen):         # a new place: the next read must find it there too
                seen = now
                continue
            self.notes.append(f"{word!r} moved under the mouse to {now[0]},{now[1]}")
            point = now
            self.desktop.mouse_to(*point)
            self.sleep(CLICK_SETTLE_SECONDS)
        self._check_front(f"click on {word!r}")
        self.desktop.mouse_button(True)
        try:
            self.sleep(CLICK_HOLD_SECONDS)
        finally:
            self.desktop.mouse_button(False)
        self.notes.append(f"clicked {word!r} at {point[0]},{point[1]}")
        # a step's "stay": RDR2 acts on a click a moment later, where the mouse is then (its Graphics click opened
        # nothing when parked at once, 2026-11-11). Only there: BL3's Start click sits where Options comes back,
        # and a mouse left there 1 s kept Options lit and unread (2026-11-11 15:40)
        if stay:
            self.sleep(stay)
        self.desktop.mouse_to(*PARK_POINT)

    def _hold(self, chord: str, seconds: float) -> None:
        from app.simulation.desktop import parse_chord
        codes = parse_chord(chord)
        self._check_front(f"holding {chord}")
        self.desktop.key_down(codes)
        try:
            self.sleep(seconds)
        finally:
            self.desktop.key_up(codes)
        self.notes.append(f"held {chord} {seconds:g} s")

    def _log(self, i: int, lines: List[str], error: Optional[str]) -> None:
        """What each read saw, one line per read (screen_log.txt in the run folder): shows afterwards where a
        game stayed, without keeping a full screenshot every second."""
        said = error or (" | ".join(lines)[:300] if lines else "(no words)")
        try:
            with open(self.folder / LOG_NAME, "a", encoding="utf-8") as f:
                f.write(f"{self._at()}\tstep {i}\t{said}\n")
        except OSError:
            pass

    def _keep_shot(self, name: str) -> Optional[str]:
        src = self.folder / "screen.png"
        try:
            if src.is_file():
                dest = self.folder / name
                dest.write_bytes(src.read_bytes())
                return str(dest)
        except OSError:
            pass
        return None

    def summary(self) -> str:
        return "menu steps: " + (", ".join(self.notes) or "none") + (f"; {self.problem}" if self.problem else "")


class _Stop(Exception):
    pass
