"""The battery test's everyday round (owner 2026-12-12: "nobody cares how long an idle laptop lasts").

Researched 2026-12-12 (vault "Plan - everyday battery test (2026-12-12)"): PCMark 10 Modern Office runs 10-minute
loops of writing, web browsing and video, a fixed amount of work, idle for the rest of the 10 minutes; the developer-day
test (the owner's video) does a fixed round of real work, so a faster laptop finishes early and is not punished.

One round, in the app's own window on the screen, the same fixed amount on every PC, all offline:
- writing: a fixed text typed at a person's pace into a text window, a heading and a bold line each paragraph;
- web: our own pages (text, drawings, styles, a little script) in Chromium (Qt WebEngine), scrolled like reading;
- video: our own 1080p H.264 clip (app/assets/everyday/clip.mp4, scripts/make_everyday_clip.py), played for a minute;
- video call (owner 2026-12-12, PCMark 10 has one): 90 s of a 720p call in Chromium's own WebRTC (as Meet and Teams),
  our drawn scene as the camera, the call made to itself on this PC: encode, send, receive, decode, show; offline;
- compress: a fixed folder of mixed files (text, documents, photo-like data) written, zipped to disk and checked, as a
  user zips a folder (zlib is C code: the same work on every Python; compiling Python files was 4x slower on Python
  3.15 than 3.10, 2026-12-12, so a build is not the same work on every PC, and most users never build).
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
CALL_SECONDS = 90
ZIP_TIMES = 26                  # the 40 MB folder zipped this many times a round: ~25 s fast laptop, ~40 s small one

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


def make_folder(where: Path, seed: int = 21) -> int:
    """The fixed folder a user zips: 40 text files, 20 documents, 12 photo-like files (do not compress): its bytes."""
    rng = random.Random(seed)
    where.mkdir(parents=True, exist_ok=True)
    total = 0
    for i in range(40):
        data = (" ".join(rng.choice(_WORDS) for _ in range(9000)) + "\n").encode()
        (where / f"note_{i:02d}.txt").write_bytes(data)
        total += len(data)
    for i in range(20):
        data = ("<w:p>" + " ".join(rng.choice(_WORDS) for _ in range(30000)) + "</w:p>").encode() * 2
        (where / f"report_{i:02d}.xml").write_bytes(data)
        total += len(data)
    for i in range(12):
        data = rng.randbytes(2_500_000)
        (where / f"photo_{i:02d}.jpg").write_bytes(data)
        total += len(data)
    return total


def compress(times: int = ZIP_TIMES, base: Optional[Path] = None) -> float:
    """Write the folder, zip it to disk and check the zip, `times` times, then remove it all: the seconds it took."""
    import shutil
    import tempfile
    import zipfile
    start = time.perf_counter()
    work = Path(tempfile.mkdtemp(prefix="detailsbench_round_", dir=base))
    try:
        folder = work / "folder"
        make_folder(folder)
        for n in range(times):
            target = work / f"folder_{n}.zip"
            with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
                for f in sorted(folder.iterdir()):
                    z.write(f, f.name)
            with zipfile.ZipFile(target) as z:
                if z.testzip() is not None:
                    raise RuntimeError("the zip did not check out")
            target.unlink()
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return time.perf_counter() - start


def call_html() -> str:
    """A 720p call to itself: our drawn scene is the camera, Chromium's WebRTC encodes, sends, receives and decodes it;
    the title reports the frames sent and received (0 received = the call did not work)."""
    return """<!doctype html><html><head><meta charset='utf-8'><style>
body{margin:0;background:#0f1114;color:#f2f0eb;font-family:sans-serif}
#them{width:100%;height:100vh;object-fit:contain;background:#000}
#me{position:fixed;right:16px;bottom:16px;width:22%;border:2px solid #ffa51f;border-radius:8px}
</style></head><body><video id=them autoplay muted playsinline></video><video id=me autoplay muted playsinline></video>
<canvas id=c width=1280 height=720 style='display:none'></canvas><script>
const c=document.getElementById('c'),x=c.getContext('2d');let f=0;
function draw(){f++;x.fillStyle='hsl('+(200+30*Math.sin(f/90))+',35%,30%)';x.fillRect(0,0,1280,720);
x.fillStyle='#e8c9a0';x.beginPath();x.arc(640+40*Math.sin(f/40),330+10*Math.sin(f/25),150,0,7);x.fill();
x.fillStyle='#2a2f36';x.fillRect(470,480,340,240);
for(let i=0;i<120;i++){x.fillStyle='hsla('+((i*11+f)%360)+',50%,60%,.5)';x.beginPath();
x.arc((i*97+f*2)%1280,(i*53+f)%720,6+i%14,0,7);x.fill()}requestAnimationFrame(draw)}draw();
const cam=c.captureStream(30);document.getElementById('me').srcObject=cam;
const a=new RTCPeerConnection(),b=new RTCPeerConnection();window.pcs=[a,b];
a.onicecandidate=e=>e.candidate&&b.addIceCandidate(e.candidate);
b.onicecandidate=e=>e.candidate&&a.addIceCandidate(e.candidate);
b.ontrack=e=>{document.getElementById('them').srcObject=e.streams[0]};
cam.getTracks().forEach(t=>a.addTrack(t,cam));
(async()=>{const o=await a.createOffer();await a.setLocalDescription(o);await b.setRemoteDescription(o);
const r=await b.createAnswer();await b.setLocalDescription(r);await a.setRemoteDescription(r)})();
setInterval(async()=>{let sent=0,got=0;
(await a.getStats()).forEach(r=>{if(r.type=='outbound-rtp'&&r.kind=='video')sent=r.framesEncoded||0});
(await b.getStats()).forEach(r=>{if(r.type=='inbound-rtp'&&r.kind=='video')got=r.framesDecoded||0});
document.title='call '+sent+' '+got},1000);
</script></body></html>"""


def make_window(parent=None):
    """The round's window (Qt): writing, web and video one after the other; run(done) calls done(parts) at the end."""
    from PySide6.QtCore import Qt, QTimer, QUrl, Signal
    from PySide6.QtGui import QFont, QKeySequence, QShortcut, QTextCharFormat
    from PySide6.QtWidgets import (QHBoxLayout, QLabel, QProgressBar, QPushButton, QStackedWidget, QTextEdit,
                                   QVBoxLayout, QWidget)
    from app.battery_test import ROUND_SECONDS

    class RoundWindow(QWidget):
        stop_wanted = Signal()          # owner 2026-12-12: the window covered the test's Stop button

        def __init__(self):
            # a window of its own, but the battery window's child: that window is modal (exec) and blocks every other
            # window of the app, so a window without it as parent got no clicks, keys or close (owner 2026-12-12)
            super().__init__(parent, Qt.Window)
            self.setWindowTitle("DetailsBench - everyday battery round")
            layout = QVBoxLayout(self)
            top = QHBoxLayout()
            self.label = QLabel("")
            top.addWidget(self.label, 1)
            self.stop_btn = QPushButton("Stop the battery test (Ctrl+Shift+X)")
            self.stop_btn.setProperty("look", "outline")
            self.stop_btn.clicked.connect(self.stop_wanted.emit)
            top.addWidget(self.stop_btn)
            layout.addLayout(top)
            # owner 2026-12-12: during the zip and the idle part the screen looked frozen; a clock shows it is running
            self.wait_bar = QProgressBar()
            self.wait_bar.setRange(0, ROUND_SECONDS)
            self.wait_bar.setTextVisible(False)
            self.wait_bar.setMaximumHeight(6)
            self.wait_bar.setVisible(False)
            layout.addWidget(self.wait_bar)
            self.clock = QTimer(self)
            self.clock.timeout.connect(self._tick)
            self.round_started = time.monotonic()
            self.zipping_since: Optional[float] = None
            QShortcut(QKeySequence("Ctrl+Shift+X"), self, activated=self.stop_wanted.emit)   # the app's stop keys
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
            self.round_started, self.zipping_since = time.monotonic(), None
            self.clock.stop()
            self.wait_bar.setVisible(False)
            self.steps = [("writing", self._writing()), ("web", self._web()), ("video", self._video()),
                          ("call", self._call())]
            self._next()

        def _next(self):
            self.timer.stop()
            if not self.steps:
                # owner 2026-12-12: the video's last frame looked like a hang; idle shows the typed document (still,
                # like reading it), and the label says what comes next
                self.stack.setCurrentWidget(self.text)
                self.zipping_since = time.monotonic()
                self.wait_bar.setVisible(True)
                self.clock.start(1000)
                self._tick()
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

        def _call(self):
            self.stack.setCurrentWidget(self.web)
            self.web.setHtml(call_html(), QUrl("https://localhost/"))     # a secure page, as a real call site
            yield CALL_SECONDS * 1000
            got = self.web.title().split()
            self.parts["call_frames"] = float(got[2]) if len(got) == 3 and got[0] == "call" else 0.0
            self.web.setHtml("<html><body></body></html>")                # the call ends

        def zip_done(self):
            self.zipping_since = None
            self._tick()

        def _tick(self):
            now = time.monotonic()
            if self.zipping_since is not None:
                self.label.setText(f"Everyday round: zipping a folder ({now - self.zipping_since:.0f} s)")
            else:
                left = max(0, int(self.round_started + ROUND_SECONDS - now))
                self.label.setText(f"Idle, the test is running: the next round starts in {left // 60}:{left % 60:02d}")
            self.wait_bar.setValue(min(ROUND_SECONDS, int(now - self.round_started)))

        def halt(self):
            self.clock.stop()
            self.timer.stop()
            self.player.pause()
            self.web.setHtml("<html><body></body></html>")

        def closeEvent(self, event):
            self.stop_wanted.emit()                                       # closing it stops the test too
            super().closeEvent(event)

    return RoundWindow()


class GuiRound:
    """work() for BatteryTest from its own thread: runs the round in the window (on the screen's thread) and waits;
    then the folder zip part in this thread. Returns the round's seconds and each part's."""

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
        self.post(getattr(self.window, "zip_done", lambda: None))
        got["seconds"] = time.perf_counter() - start
        return got
