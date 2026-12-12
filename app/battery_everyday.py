"""The battery test's everyday round (owner 2026-12-12: "nobody cares how long an idle laptop lasts").

Researched 2026-12-12 (vault "Plan - everyday battery test (2026-12-12)"): PCMark 10 Modern Office runs 10-minute
loops of writing, web browsing and video, a fixed amount of work, idle for the rest of the 10 minutes; the developer-day
test (the owner's video) does a fixed round of real work, so a faster laptop finishes early and is not punished.

One round, in the app's own window on the screen, the same fixed amount on every PC, all offline:
- writing: a fixed text typed at a person's pace into a text window, a heading and a bold line each paragraph;
- web: our own pages (text, drawings, styles, a little script) in Chromium (Qt WebEngine), scrolled like reading;
- video: our own 1080p H.264 clip (app/assets/everyday/clip.mp4, scripts/make_everyday_clip.py), played for a minute;
- compress: the same 6 MB compressed, checked and hashed (C code in zlib/hashlib: the same work on every Python;
  compiling Python files was 4x slower on Python 3.15 than 3.10, 2026-12-12, so not the same work on every PC).
No other program is started and nothing is typed into any other window.
"""

import random
import threading
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional

ASSETS = Path(__file__).resolve().parent / "assets" / "everyday"
CLIP = ASSETS / "clip.mp4"
EVERYDAY = "everyday"
PAGES = 6
PAGE_SECONDS = 20
VIDEO_SECONDS = 60
TYPE_PER_SECOND = 7.5           # a steady typist: about 90 words a minute with pauses
COMPRESS_LOOPS = 600            # about 40 s on a small laptop (StarLite: 60 loops took 3.9 s), 10-15 s on a fast one

_WORDS = ("battery screen laptop morning report meeting project notes design budget team review email update "
          "schedule client results draft summary chart office planning travel weekly idea") .split()


def writing_text(paragraphs: int = 6, words: int = 26, seed: int = 12) -> List[str]:
    """The same text on every PC: paragraphs of plain words."""
    rng = random.Random(seed)
    return [" ".join(rng.choice(_WORDS) for _ in range(words)).capitalize() + "." for _ in range(paragraphs)]


def page_html(n: int, seed: int = 3) -> str:
    """Our own page n: an article with drawings (inline SVG), a moving banner and a small script, like a news page."""
    rng = random.Random(seed + n)
    paras = "".join(f"<p>{' '.join(rng.choice(_WORDS) for _ in range(60)).capitalize()}.</p>" for _ in range(14))
    shapes = "".join(f'<circle cx="{rng.randint(0, 800)}" cy="{rng.randint(0, 300)}" r="{rng.randint(8, 60)}" '
                     f'fill="hsl({rng.randint(0, 360)},60%,55%)" opacity="0.7"/>' for _ in range(60))
    cards = "".join(f'<div class="card"><svg viewBox="0 0 200 120"><rect width="200" height="120" '
                    f'fill="hsl({rng.randint(0, 360)},50%,40%)"/><circle cx="{rng.randint(20, 180)}" cy="60" r="30" '
                    f'fill="#ffa51f"/></svg><h3>Story {i + 1}</h3><p>{" ".join(rng.choice(_WORDS) for _ in range(18))}'
                    f"</p></div>" for i in range(12))
    return ("<!doctype html><html><head><meta charset='utf-8'><style>"
            "body{font-family:sans-serif;margin:0;background:#f4f3ef;color:#222}"
            "header{background:#0f1114;color:#f2f0eb;padding:18px 40px;font-size:28px}"
            ".banner{height:60px;background:linear-gradient(90deg,#ffa51f,#7fa7c9,#ffa51f);background-size:200% 100%;"
            "animation:slide 6s linear infinite}@keyframes slide{to{background-position:200% 0}}"
            "main{max-width:980px;margin:auto;padding:20px 40px;line-height:1.6;font-size:18px}"
            ".grid{display:grid;grid-template-columns:repeat(3,1fr);gap:16px}.card{background:#fff;border-radius:8px;"
            "padding:10px;box-shadow:0 2px 6px #0002}.card svg{width:100%}"
            f"</style></head><body><header>DetailsBench news · page {n + 1}</header><div class='banner'></div>"
            f"<main><h1>Everyday page {n + 1}</h1><svg viewBox='0 0 800 300' width='100%'>{shapes}</svg>{paras}"
            f"<div class='grid'>{cards}</div>{paras}<p id='clock'></p></main>"
            "<script>setInterval(function(){document.getElementById('clock').textContent=new Date().toISOString()},"
            "1000)</script></body></html>")


def compress(loops: int = COMPRESS_LOOPS) -> float:
    """The fixed compress-and-hash work (app.battery_test.work_round): the seconds it took."""
    from app.battery_test import work_round
    return work_round(loops)


def make_window(parent=None):
    """The round's window (Qt): writing, web and video one after the other; run(done) calls done(parts) at the end."""
    from PySide6.QtCore import QTimer, QUrl
    from PySide6.QtGui import QFont, QTextCharFormat
    from PySide6.QtWidgets import QLabel, QStackedWidget, QTextEdit, QVBoxLayout, QWidget

    class RoundWindow(QWidget):
        def __init__(self):
            super().__init__(parent)
            self.setWindowTitle("DetailsBench - everyday battery round")
            layout = QVBoxLayout(self)
            self.label = QLabel("")
            layout.addWidget(self.label)
            self.stack = QStackedWidget()
            layout.addWidget(self.stack, 1)
            self.text = QTextEdit()
            self.text.setFont(QFont("Sans", 13))
            self.stack.addWidget(self.text)
            from PySide6.QtWebEngineWidgets import QWebEngineView
            self.web = QWebEngineView()
            self.stack.addWidget(self.web)
            from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
            from PySide6.QtMultimediaWidgets import QVideoWidget
            self.video = QVideoWidget()
            self.stack.addWidget(self.video)
            self.player = QMediaPlayer(self)
            self.audio = QAudioOutput(self)
            self.audio.setMuted(True)               # no sound: speakers would change the drain between rooms
            self.player.setAudioOutput(self.audio)
            self.player.setVideoOutput(self.video)
            self.player.setLoops(QMediaPlayer.Infinite)
            self.player.setSource(QUrl.fromLocalFile(str(CLIP)))
            self.timer = QTimer(self)
            self.timer.timeout.connect(self._step)
            self.steps: List = []
            self.parts: Dict[str, float] = {}
            self.done: Optional[Callable[[dict], None]] = None

        def run(self, done: Callable[[dict], None]) -> None:
            self.done, self.parts = done, {}
            self.steps = [("writing", self._writing()), ("web", self._web()), ("video", self._video())]
            self._next()

        def _next(self):
            self.timer.stop()
            if not self.steps:
                # owner 2026-12-12: the video's last frame looked like a hang; idle shows the typed document (still,
                # like reading it), and the label says what comes next
                self.stack.setCurrentWidget(self.text)
                self.label.setText("Round done: compressing files, then idle (the screen stays still) "
                                   "until the next round starts, every 10 minutes")
                self.done(dict(self.parts))
                return
            self.name, self.gen = self.steps.pop(0)
            self.started = time.perf_counter()
            self.label.setText(f"Everyday round: {self.name}")
            self._step()

        def _step(self):
            try:
                wait_ms = next(self.gen)
            except StopIteration:
                self.parts[self.name] = time.perf_counter() - self.started
                self._next()
                return
            self.timer.start(max(0, int(wait_ms)))

        def _writing(self):
            self.stack.setCurrentWidget(self.text)
            self.text.clear()
            bold = QTextCharFormat()
            bold.setFontWeight(QFont.Bold)
            plain = QTextCharFormat()
            for i, para in enumerate(writing_text()):
                cursor = self.text.textCursor()
                cursor.insertText(f"Heading {i + 1}\n", bold)
                for ch in para:
                    cursor = self.text.textCursor()
                    cursor.insertText(ch, plain)
                    self.text.ensureCursorVisible()
                    yield 1000 / TYPE_PER_SECOND * (2.5 if ch == " " and i % 2 else 1.0)
                self.text.textCursor().insertText("\n\n", plain)
                yield 1500                          # a pause between paragraphs, as a person does

        def _web(self):
            self.stack.setCurrentWidget(self.web)
            for n in range(PAGES):
                self.web.setHtml(page_html(n))
                yield 1500                          # the page draws
                for _ in range(int(PAGE_SECONDS * 1000 / 250) - 6):
                    self.web.page().runJavaScript("window.scrollBy(0, 40)")
                    yield 250

        def _video(self):
            self.stack.setCurrentWidget(self.video)
            self.player.setPosition(0)
            self.player.play()
            yield VIDEO_SECONDS * 1000
            self.player.pause()

    return RoundWindow()


class GuiRound:
    """work() for BatteryTest from its own thread: runs the round in the window (on the screen's thread) and waits;
    then the compress part in this thread. Returns the round's seconds and each part's."""

    def __init__(self, window, post: Callable[[Callable[[], None]], None], build_part: Callable[[], float] = compress,
                 timeout: float = 540.0):
        self.window, self.post, self.build_part, self.timeout = window, post, build_part, timeout

    def __call__(self) -> dict:
        start = time.perf_counter()
        finished = threading.Event()
        got: Dict[str, float] = {}

        def done(parts):
            got.update(parts)
            finished.set()
        self.post(lambda: self.window.run(done))
        if not finished.wait(self.timeout):
            got["timed_out"] = 1.0
        got["compress"] = self.build_part()
        got["seconds"] = time.perf_counter() - start
        return got
