"""Results (owner, plan 4.3, the approved mock-up): four views chosen by four cards at the top.
My runs: this PC's runs, newest first, each a card with its kinds, its trust counts and its report; the first opens
to its tests. Devices: every PC in the library (app/ui/library_tab.py reads it), searchable, with the opened
device's newest result of each test. Compare: two to four devices side by side, a bar per device per test.
Rank: every device (or part) on one test, best first. Under them one bar with the reports folder."""

import logging
from html import escape
from datetime import datetime
from pathlib import Path
from typing import Callable, List, Optional

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QComboBox, QCompleter, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMenu, QPushButton,
                               QScrollArea, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget)

from app.blender_public import HIGH, LOW, said as public_said
from app.library import failures
from app.library.compare import IDLE_POWER, with_word
from app.stats import MIN_RUNS, average_margin, difference_text, interval_text
from app.trust import TYPED, is_typed, shown as trust_shown
from app.ui import look

logger = logging.getLogger(__name__)


def _word(trust: str, typed) -> str:
    """The verdict and, for scores typed by hand, that they were (owner 2026-12-25)."""
    return " · ".join(x for x in (trust, typed and TYPED) if x)


LEVEL = {"trusted": "Trusted", "care": "Use with care", "again": "Run again", "none": "No result"}
TONE = {"trusted": "ok", "care": "care", "again": "bad", "none": "bad"}
KIND = {"web": "Browser", "game": "Games", "stress": "Stress", "gpu": "Graphics", "cpu": "CPU", "ai": "AI",
        "storage": "Drive", "drive": "Drive", "memory": "Memory",
        "idle": "Power"}
RUNS_SHOWN = 50
VIEWS = (("My runs", "This PC's runs, newest first"), ("Devices", "Every PC in the library"),
         ("Compare", "Up to four devices, or one device alone"), ("Rank", "Every device on one test"))
BAR_COLORS = ("#FFA51F", "#7FA7C9", "#C9C4B8", "#6E7681")     # amber, steel, then two greys (brand tokens)
MUTED, PAPER = "#9BA1A9", "#F2F0EB"
ONE_DEVICE = "Add two to four devices (or parts) to see them side by side."
ONE_DEVICE_APPS = ("Apps have no options like games, so one device alone is compared only when it ran the same app on both "
                   "Windows and Linux.\nIts app scores are under Devices. Add a device to compare with.")
NO_LIBRARY = "The library has no results yet: choose its folder under Advanced."


def _when(created: str) -> str:
    try:
        return datetime.fromisoformat(str(created)).strftime("%d %b %Y · %H:%M").lstrip("0")
    except ValueError:
        return str(created)[:16].replace("T", " ")


def _number(mean) -> str:
    if mean is None:
        return "-"
    return f"{mean:,.0f}" if abs(mean) >= 100 else f"{mean:,.2f}".rstrip("0").rstrip(".")


def my_runs(db, limit: int = RUNS_SHOWN) -> List[dict]:
    """This PC's runs that have results, newest first: {id, when, kinds, tests: [{name, detail, value, unit,
    level}]}."""
    from app.export import build_session_export
    from app.report_set import one_test, tested_names
    from app.test_report import _Test
    from app.ui.run_tests import RESULT_PAGE
    try:
        cur = db._get_connection().cursor()
        cur.execute("SELECT s.id FROM sessions s JOIN results r ON r.session_id = s.id "
                    "WHERE COALESCE(s.is_test, 0) = 0 GROUP BY s.id ORDER BY s.id DESC LIMIT ?", (limit,))
        ids = [row[0] for row in cur.fetchall()]
        rows = {s["id"]: s for s in db.search_sessions(include_test=True)}
    except Exception:                               # no database (or not one of ours): no runs shown
        return []
    out = []
    for sid in ids:
        try:
            export = build_session_export(db, sid, listed=rows[sid])
            tests, kinds = [], []
            for name in tested_names(export):
                t = _Test(one_test(export, name))
                page = not t.done and next((r for r in t.measured if RESULT_PAGE.search(str(r.get("note")))), None)
                tests.append({"id": name, "page": bool(page), "name": t.title, "detail": getattr(t, "detail", "") or "", "value": _number(t.mean),
                              "unit": t.unit if t.mean is not None else "", "level": t.verdict["level"], "typed": is_typed(t.done),
                              "scores": [float(r["score"]) for r in t.done], "cv": t.spread, "average": t.average,
                              "warmups": len(t.warmups), "playable": t.playable or _kept(export, name, t)})
                kind = KIND.get(t.kind.lower(), t.kind[:1].upper() + t.kind[1:])
                if kind and kind not in kinds:
                    kinds.append(kind)
            out.append({"id": sid, "when": _when(export["session"].get("created_at")), "tests": tests,
                        "kinds": sorted(kinds)})
        except Exception:
            logger.exception("Could not read run %s", sid)
    return out


def _kept(export: dict, name: str, t) -> Optional[tuple]:
    """The verdict of a game's run from before 2026-12-23, from the numbers it kept."""
    from app.playable import generated, kept
    from app.test_report import _game_settings_list
    if t.kind != "game" or t.unit != "FPS":
        return None
    return kept((export.get("metric_summaries") or {}).get(name) or {}, t.mean, generated(_game_settings_list(t)))


def runs_stamp(db):
    """What changes when a run adds or changes results: the newest result's id and how many there are."""
    try:
        cur = db._get_connection().cursor()
        cur.execute("SELECT MAX(id), COUNT(*), MAX(timestamp) FROM results")
        return tuple(cur.fetchone())
    except Exception:
        return None


def plain_words(scores: List[float], cv: Optional[float], average: bool = False) -> str:
    """One sentence anyone understands: how often it ran and whether the runs agree."""
    if not scores:
        return "No run gave a score."
    if len(scores) == 1:
        return "It ran once. Run it again to be sure of the number."
    if cv is None:
        return f"It ran {len(scores)} times."
    from app.trust import uneven
    if average and len(scores) >= MIN_RUNS:
        known = f"its average is known to ±{average_margin(cv, len(scores)):.1f}%"
        return f"It ran {len(scores)} times and {known}" + (
            ": use the number with care." if uneven(cv, len(scores), True) else ".")
    if cv <= 3:
        return f"It ran {len(scores)} times and the runs agree: they differ by {cv:.1f}%."
    return f"It ran {len(scores)} times and the runs differ by {cv:.1f}%: use the number with care."


class ResultDialog(QDialog):
    """Owner 2026-12-08: a click on a result opens a window of simple cards: each result, its value, how often it
    ran, what each run gave, in plain words. results: [{when, who, value, unit, word, scores, cv, warmups}]."""

    def __init__(self, title: str, results: List[dict], parent=None):
        super().__init__(parent)
        # owner 2026-12-08: no Close button; the window covers the whole app, dimmed, and a click on the dim part
        # closes it, so that click reaches nothing behind (a popup let it through and opened another result)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setObjectName("shade")
        self.setModal(True)
        self.setWindowTitle(title)
        self.panel = look.mark(QFrame(), "card")
        self.panel.setObjectName("popup")
        self.panel.setFixedWidth(820)
        self.panel.mousePressEvent = lambda _e: None     # a click inside keeps it open
        centre = QVBoxLayout(self)
        centre.addWidget(self.panel, 0, Qt.AlignCenter)
        outer = QVBoxLayout(self.panel)
        outer.setContentsMargins(20, 16, 20, 20)
        head = QLabel(title)
        head.setWordWrap(True)
        head.setStyleSheet("font-weight: bold; font-size: 20px;")
        outer.addWidget(head)
        if len(results) > 1:
            outer.addWidget(_label(f"{len(results)} results, newest first.", "sub"))
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.NoFrame)
        body = QWidget()
        col = QVBoxLayout(body)
        col.setContentsMargins(0, 0, 0, 0)
        self.cards = []
        for r in results:
            card = look.mark(QFrame(), "card")
            box = QVBoxLayout(card)
            box.setContentsMargins(16, 12, 16, 12)
            top = QHBoxLayout()
            top.addWidget(_label(" · ".join(x for x in (r.get("when"), r.get("who")) if x), "sub"), 1)
            if r.get("word"):
                top.addWidget(_label(r["word"], "", tone=TONE.get(r.get("level"), "")))
            box.addLayout(top)
            value = QLabel(f'<span style="font-size:32px; font-weight:bold; font-family:Consolas,monospace">'
                           f'{escape(str(r["value"]))}</span> <span style="color:{MUTED}">{escape(r.get("unit") or "")}</span>')
            box.addWidget(value)
            if r.get("playable"):
                box.addWidget(_playable(r["playable"], why=True))
            if r.get("public"):
                f = r["public"]
                if "low" in f:
                    box.addWidget(PublicBar(f["at"]))
                text = public_said(f)
                box.addWidget(_label(f"{text[0].upper()}{text[1:]}. Blender Open Data, {f['date']}.", "sub"))
            words = plain_words(r.get("scores") or [], r.get("cv"), r.get("average")) if r.get("scores") or not r.get("tiles") else \
                f"It ran {r['runs']} times. Only the lowest and the highest run were kept."
            if r.get("warmups"):
                words += f" {r['warmups']} warm-up run{'s' if r['warmups'] != 1 else ''} came first and "                          f"{'are' if r['warmups'] != 1 else 'is'} not counted."
            said = QLabel(words)
            said.setWordWrap(True)
            box.addWidget(said)
            then = r.get("then") or ""
            for why in [x for x in (then[:1].upper() + then[1:], r.get("signed")) if x] + (r.get("left_out") or []):
                line = _label(f"{why}.", "sub")
                line.setWordWrap(True)
                box.addWidget(line)
            tiles = QHBoxLayout()
            for step, v in r.get("tiles") or [(f"Run {n}", v) for n, v in enumerate(r.get("scores") or [], 1)]:
                tile = look.mark(QFrame(), "tile")
                t = QVBoxLayout(tile)
                t.setContentsMargins(10, 6, 10, 6)
                t.addWidget(_label(step, "sub"))
                num = QLabel(_number(v))
                num.setStyleSheet("font-family: Consolas, monospace; font-weight: bold; font-size: 22px;")
                t.addWidget(num)
                tiles.addWidget(tile)
            tiles.addStretch(1)
            if r.get("scores_text"):
                btn = look.mark(QPushButton(r["scores_text"]), "outline")
                btn.clicked.connect(lambda _=False, r=r: (self.accept(), r["enter_scores"]()))
                tiles.addWidget(btn, 0, Qt.AlignBottom)
            box.addLayout(tiles)
            col.addWidget(card)
            self.cards.append(words)
        col.addStretch(1)
        area.setWidget(body)
        self.area = area
        outer.addWidget(area)

    def showEvent(self, event):
        top = self.parent().window() if self.parent() is not None else None
        if top is not None:
            self.setGeometry(top.geometry())    # over the whole app window
        # as tall as the cards, no empty space under them; only now: a button has its full size once the style is on
        body = self.area.widget()
        for w in body.findChildren(QWidget):
            w.ensurePolished()
        self.area.setFixedHeight(min(body.sizeHint().height(), 600))
        super().showEvent(event)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(0, 0, 0, 150))
        p.end()

    def mousePressEvent(self, event):
        if not self.panel.geometry().contains(event.position().toPoint()):
            self.reject()                       # the click outside closes it and goes nowhere else


def counts(tests: List[dict]) -> List[tuple]:
    """[(level, "4 Trusted"), ...] in the order of LEVEL, only the levels the run has."""
    levels = [t["level"] for t in tests]
    return [(k, f"{levels.count(k)} {word}") for k, word in LEVEL.items() if levels.count(k)]


def run_title(run: dict) -> str:
    tests = run["tests"]
    return tests[0]["name"] if len(tests) == 1 else f"{len(tests)} tests"


def faster_text(row: dict, names: List[str]) -> str:
    """"GMKtec ... 2% faster": the best device against the next one (lower is better: the smaller value)."""
    vals = [(c["mean"], n) for c, n in zip(row["cells"], names) if c is not None and c["mean"]]
    if len(vals) < 2:
        return ""
    vals.sort(key=lambda v: v[0], reverse=not row["lower_is_better"])
    (best, who), (second, _) = vals[0], vals[1]
    watts = (row.get("key") or ("",))[0] == IDLE_POWER         # less power is not speed
    gain = round(100 - 100 * best / second if watts else
                 ((second / best) if row["lower_is_better"] else (best / second)) * 100 - 100)
    if not gain:
        return "<b>the same</b>"
    said = f"{who} <b>{gain}% {'less power' if watts else 'more' if row.get('no_best') else 'faster'}</b>"      # more: W drawn
    return with_word(said, row.get("lead"))


def shares(means: List[Optional[float]], lower: bool) -> List[float]:
    """Each value as a part of the best one (0..1): the bars' lengths ("% of the faster one")."""
    have = [m for m in means if m]
    if not have:
        return [0.0 for _ in means]
    best = min(have) if lower else max(have)
    return [0.0 if not m else (best / m if lower else m / best) for m in means]


class Bar(QWidget):
    """A thin bar: its part (0..1) filled in its colour over a dark track."""

    def __init__(self, share: float, color: str, parent=None):
        super().__init__(parent)
        self.share, self.color = max(0.0, min(1.0, share)), color
        self.setFixedHeight(12)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#0F1114"))
        p.drawRoundedRect(self.rect(), 3, 3)
        if self.share > 0:
            r = self.rect()
            r.setWidth(max(4, int(r.width() * self.share)))
            p.setBrush(QColor(self.color))
            p.drawRoundedRect(r, 3, 3)
        p.end()


def _label(text: str = "", look_: str = "", **props) -> QLabel:
    label = QLabel(text)
    if look_ or props:
        look.mark(label, look_, **props)
    return label


def _is_game(p: dict) -> bool:
    return (p.get("test") or {}).get("group") == "game"


def _playable(found: Optional[tuple], why: bool = False) -> QLabel:
    """A game's verdict in its colour: the word, with why beside it or on hover."""
    word, colour, said = found
    label = _label(f"{word}: {said}" if why else word, "", tone=colour)
    label.setToolTip("" if why else said)
    label.setWordWrap(why)
    return label


class PublicBar(QWidget):
    """Where a Blender score stands among the public results of its chip: the report's bar, small."""

    def __init__(self, at: float, parent=None):
        super().__init__(parent)
        self.at = at
        self.setFixedSize(150, 12)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        w = self.width()
        for start, end, color in ((0, LOW, "#6E7681"), (LOW, HIGH, "#FDD663"), (HIGH, 100, "#81C995")):
            p.setBrush(QColor(color))
            p.drawRoundedRect(QRectF(w * start / 100 + 1, 4, w * (end - start) / 100 - 2, 4), 2, 2)
        p.setBrush(QColor(PAPER))
        p.setPen(QPen(QColor("#0F1114"), 2))       # a dark ring: the dot is seen on the yellow too
        p.drawEllipse(QPointF(min(w - 6, max(6, w * self.at / 100)), 6), 4.5, 4.5)
        p.end()


def _public(f: dict) -> QWidget:
    """The bar and its word; the numbers on hover."""
    both = QWidget()
    row = QHBoxLayout(both)
    row.setContentsMargins(0, 2, 0, 0)
    row.addWidget(PublicBar(f["at"]))
    row.addWidget(_label(f"{f['word']} among public results", "sub"))
    row.addStretch(1)
    both.setToolTip(f"Yellow: the middle 80% of {f['count']} public results of the same chip on {f['system']}, "
                    f"{f['low']:,.0f} to {f['high']:,.0f}. Blender Open Data, {f['date']}")
    return both


def _ran_as(cell: dict) -> str:
    """What stands under a result's bar: a game's options and the power mode it ran in."""
    return " · ".join(x for x in (cell["options"], cell["power_mode"]) if x)


def _with_options(widget: QWidget, options: str, playable: Optional[tuple] = None,
                  public: Optional[dict] = None) -> QWidget:
    """A game result's options (ray tracing, upscaler, frame generation) under it: 429 FPS with frame generation x4
    read as the plain "Max (Ultra)" (owner 2026-12-22). Any other result: the widget alone."""
    public = public if public and "low" in public else None
    if not options and not playable and not public:
        return widget
    both = QWidget()
    box = QVBoxLayout(both)
    box.setContentsMargins(0, 0, 0, 0)
    box.setSpacing(1)
    box.addWidget(widget)
    if options:
        said = _label(options, "sub")
        said.setWordWrap(True)
        box.addWidget(said)
    if playable:
        box.addWidget(_playable(playable))
    if public:
        box.addWidget(_public(public))
    return both


def _link(text: str, slot) -> QPushButton:
    b = look.mark(QPushButton(text), "link")
    b.setCursor(Qt.PointingHandCursor)
    b.clicked.connect(slot)
    return b


def _clear(layout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        if item.widget() is not None:
            item.widget().hide()
            item.widget().deleteLater()
        elif item.layout() is not None:
            _clear(item.layout())


class ViewCard(QFrame):
    """One of the four cards at the top: a click shows its view."""
    clicked = Signal()

    def __init__(self, title: str, sub: str):
        super().__init__()
        look.mark(self, "tab")
        self.setCursor(Qt.PointingHandCursor)
        box = QVBoxLayout(self)
        box.setContentsMargins(14, 10, 14, 12)
        box.setSpacing(2)
        name = QLabel(title)
        name.setStyleSheet("font-weight: bold; font-size: 15px;")
        box.addWidget(name)
        box.addWidget(_label(sub, "sub"))

    def mousePressEvent(self, event):
        self.clicked.emit()
        super().mousePressEvent(event)


class RunCard(QFrame):
    """A run of My runs: title, date, kinds, trust counts, Open report; a click opens its tests."""

    def __init__(self, run: dict, report: Callable[[int], None], opened: bool = False,
                 scores: Optional[Callable[[int, str, str], None]] = None, typed_ids=()):
        """scores(session id, test id, title): typed scores entered or corrected; typed_ids: the tests that have them."""
        super().__init__()
        look.mark(self, "card")
        self.run, self.report, self.scores = run, report, scores
        self.setCursor(Qt.PointingHandCursor)
        box = QVBoxLayout(self)
        box.setContentsMargins(16, 10, 16, 10)
        head = QHBoxLayout()
        title = QLabel(run_title(run))
        title.setStyleSheet("font-weight: bold; font-size: 15px;")
        head.addWidget(title)
        head.addSpacing(6)
        # the number the other windows name it by (owner 2027-01-01: "how do I know which session it is?")
        head.addWidget(_label(f"#{run['id']} · {run['when']}", "sub"))
        for kind in run.get("kinds") or []:
            head.addWidget(_label(kind, "chip"))
        head.addStretch(1)
        self.counts = []
        for level, text in counts(run["tests"]):
            count = _label(text, "", tone=TONE[level])
            count.setStyleSheet("font-weight: bold;")
            head.addWidget(count)
            self.counts.append(text)
        self.open_btn = look.mark(QPushButton("Open report"), "outline")
        self.open_btn.clicked.connect(self.ask_report)
        head.addWidget(self.open_btn)
        box.addLayout(head)
        self.body = QWidget()
        rows = QGridLayout(self.body)
        rows.setContentsMargins(0, 6, 0, 0)
        rows.setColumnStretch(0, 1)
        self.words = []
        self.show_dialog = lambda d: d.exec()
        self.body.mousePressEvent = lambda _e: None     # a click inside the open run keeps it open
        for n, t in enumerate(run["tests"]):
            name = _label(f'{escape(t["name"])} <span style="color:{MUTED}">{escape(t["detail"])}</span>' if t["detail"]
                          else t["name"], "", tone=TONE[t["level"]])
            value = QLabel(f'<span style="font-family:Consolas,monospace">{escape(str(t["value"]))}</span> '
                           f'<span style="color:{MUTED}; font-size:11px">{escape(t["unit"] or "")}</span>')
            value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            word = _label(_word(LEVEL.get(t["level"], t["level"]), t.get("typed")), "", tone=TONE[t["level"]])
            self.words.append(word.text())
            for w in (name, value, word):       # a click on the result: a window with its runs (owner)
                w.setCursor(Qt.PointingHandCursor)
                w.mousePressEvent = lambda _e, x=t: self.show_result(x)
            rows.addWidget(name, n, 0)
            rows.addWidget(value, n, 1)
            if t.get("playable"):
                rows.addWidget(_playable(t["playable"]), n, 2)
            # its run ended and its scores were never typed (Cancel, Stop, or the app was closed)
            t["enter"] = bool(scores and t.get("page") and t["id"] in typed_ids)
            rows.addWidget(_link("Enter the scores ›", lambda _=False, x=t: self.ask_scores(x)) if t["enter"] else word, n, 3)
            rows.addWidget(_link("Report ›", self.ask_report), n, 4)
        rows.setHorizontalSpacing(16)
        rows.setColumnMinimumWidth(3, 120)
        self.body.setVisible(opened)
        box.addWidget(self.body)

    def ask_report(self):
        self.report(self.run["id"])

    def ask_scores(self, t: dict):
        self.scores(self.run["id"], t["id"], t["name"])

    def show_result(self, t: dict):
        title = t["name"] + (f" {t['detail']}" if t.get("detail") else "")
        if self.scores and (t.get("typed") or t.get("enter")):
            t = {**t, "scores_text": "Correct the scores..." if t.get("typed") else "Enter the scores...",
                 "enter_scores": lambda t=t: self.ask_scores(t)}
        self.show_dialog(ResultDialog(title, [{**t, "when": self.run["when"], "who": "This PC",
                                                "word": _word(LEVEL.get(t["level"], t["level"]), t.get("typed"))}], self))

    def mousePressEvent(self, event):
        self.body.setVisible(not self.body.isVisible())
        super().mousePressEvent(event)


class ResultsPage(QWidget):
    report_requested = Signal(int)          # a run's session id: write its report again and open it
    scores_requested = Signal(int, str, str)        # a run's typed scores, to enter or correct: session, test, title
    folder_requested = Signal()             # Open reports: the folder itself

    def __init__(self, library, db_fn: Callable[[], object], parent=None):
        super().__init__(parent)
        self.typed_ids: Callable[[], set] = set         # the tests whose score is typed (the main window knows them)
        self.library, self.db_fn = library, db_fn       # the library tab reads the index (load) and keeps it
        self.kind, self.opened, self.chosen, self.rank_key = "system", None, [], None
        self.rank_options = None                # the game options ranked (games.option_set)
        self._search_text = ""
        self.show_dialog = lambda d: d.exec()
        self.run_cards: List[RunCard] = []
        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        cards = QHBoxLayout()
        self.cards = []
        for n, (title, sub) in enumerate(VIEWS):
            card = ViewCard(title, sub)
            card.clicked.connect(lambda n=n: self.show_view(n))
            cards.addWidget(card)
            self.cards.append(card)
        layout.addLayout(cards)
        self.games = False                      # Apps or Games, chosen first (owner 2026-12-22)
        self.rt, self.upscaling = "", ""        # the games' own filters, right above the results
        self.stack = QStackedWidget()
        self.views = []
        for _ in VIEWS:
            area = QScrollArea()
            area.setWidgetResizable(True)
            area.setFrameShape(QFrame.NoFrame)
            area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            body = QWidget()
            col = QVBoxLayout(body)
            col.setContentsMargins(0, 0, 0, 0)
            col.setSpacing(8)
            area.setWidget(body)
            self.stack.addWidget(area)
            self.views.append(col)
        layout.addWidget(self.stack, 1)

        bar = look.mark(QFrame(), "bar")    # the bar of every screen, as on Games (owner 2026-12-08)
        row = QHBoxLayout(bar)
        row.setContentsMargins(16, 10, 14, 10)
        row.addWidget(_label("Every report is saved in your reports folder (change it under Advanced).", "sub"), 1)
        self.folder_btn = QPushButton("Open reports folder")
        self.folder_btn.clicked.connect(self.ask_folder)
        row.addWidget(self.folder_btn)
        layout.addWidget(bar)
        self.view = 0
        self.show_view(0, fill=False)

    # buttons call methods, never a signal's emit directly (that crashed Python on exit, see about_page.py)
    def ask_folder(self):
        self.folder_requested.emit()

    def ask_report(self, session_id: int):
        self.report_requested.emit(session_id)

    def ask_scores(self, session_id: int, test_id: str, title: str):
        self.scores_requested.emit(session_id, test_id, title)

    def show_view(self, n: int, fill: bool = True):
        self.view = n
        for i, card in enumerate(self.cards):
            card.setProperty("picked", i == n)
            look.restyle(card)
        self.stack.setCurrentIndex(n)
        if fill:
            self.refresh()

    def refresh(self):
        if self.view == 0:
            self.fill_runs()
            return
        stamp = self._index_stamp()
        if stamp is None or stamp != getattr(self, "_loaded", None):
            try:
                self.library.load()         # read again only when the index changed (owner: Results was slow)
                self._loaded = stamp
            except Exception:
                logger.exception("Results library: not read")
        (self.fill_devices, self.fill_compare, self.fill_rank)[self.view - 1]()

    def _index_stamp(self):
        try:
            from app.library import sync
            return (Path(self.library.data_dir()) / sync.INDEX).stat().st_mtime_ns
        except Exception:
            return None

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()

    # ---- My runs ---------------------------------------------------------------------------------------------
    def fill_runs(self):
        db = self.db_fn()
        stamp = runs_stamp(db)
        if stamp is not None and stamp == getattr(self, "_runs_stamp", None):
            return                              # nothing new since they were drawn (owner: Results was slow)
        self._runs_stamp = stamp
        col = self.views[0]
        _clear(col)
        runs = my_runs(db) if db is not None else []
        if not runs:
            col.addWidget(_label("No run on this PC yet.", "sub"))
        self.run_cards = [RunCard(run, self.ask_report, n == 0, self.ask_scores, self.typed_ids()) for n, run in enumerate(runs)]
        for card in self.run_cards:
            col.addWidget(card)
        col.addStretch(1)

    # ---- the library -------------------------------------------------------------------------------------------
    def _kept(self) -> list:
        found = getattr(self.library, "results", [])
        games_not_run = {id(p) for p in failures.games_not_run(found)}
        return [p for p in found if not p.get("deleted")        # a test's failures have their own list on the device page
                and (not failures.is_failure(p) or id(p) in games_not_run)]

    def _results(self) -> list:
        """The library's results, each score of a test with several a line of its own (owner 2026-12-25)."""
        from app.library.scores import split
        kept, before = self._kept(), getattr(self, "_split_of", None)
        if before is None or len(before) != len(kept) or any(a is not b for a, b in zip(before, kept)):
            self._split_of, self._split = kept, split(kept)
        return self._split

    def _filtered(self, game: bool, every: bool = False) -> list:
        """The apps' results, or the games' that pass the games' filters. A game whose options were not recorded
        (imported notes) passes none of them. every: whatever the filters say (where they are not shown)."""
        from app.library import games
        shown = [p for p in self._results() if _is_game(p) == game]
        if not game or every or not (self.rt or self.upscaling):
            return shown
        return [p for p in shown if games.of(p) and games.passes(p, self.rt, self.upscaling)]

    def _of_devices(self, keys: list) -> list:
        from app.library import view
        ids = {r["package_id"] for k in keys for r in view.rows(self._results(), k)}
        return [p for p in self._results() if p["package_id"] in ids]

    def _apps_or_games(self, row, here: list) -> bool:
        """Apps or Games, chosen first (owner 2026-12-22): True when the games are shown. No choice where there is
        only one of them."""
        kinds = {_is_game(p) for p in here}
        if len(kinds) < 2:
            return True in kinds
        row.addWidget(_label("Show", "sub"))
        self.kind_pills = []
        for text, game in (("Apps", False), ("Games", True)):
            pill = look.mark(QPushButton(text), "pill")
            pill.setCheckable(True)
            pill.setChecked(game == self.games)
            pill.clicked.connect(lambda checked=False, g=game: self._filter("games", g))
            row.addWidget(pill)
            self.kind_pills.append(pill)
        return self.games

    def _game_filters(self, row, here: list) -> None:
        """The games' filters (owner 2026-11-12), under the devices and right above the results."""
        from app.library import games
        if not any(games.of(p) for p in here):
            return
        self.rt_filter, self.up_filter = QComboBox(), QComboBox()
        for box, name, choices in (
                (self.rt_filter, "rt", (("Any ray tracing", ""), ("Ray tracing on", "on"), ("Ray tracing off", "off"))),
                (self.up_filter, "upscaling", (("Any upscaling", ""), ("Upscaler or frame gen on", "on"),
                                               ("Native (no upscaler, no frame gen)", "off")))):
            for text, value in choices:
                box.addItem(text, value)
            box.setCurrentIndex(box.findData(getattr(self, name)))
            box.currentIndexChanged.connect(lambda _, b=box, n=name: self._filter(n, b.currentData()))
            row.addWidget(box)

    def _filters(self, col, keys: list) -> bool:
        """Above these devices' results: Apps or Games, then the games' filters. True when the games are shown."""
        here = self._of_devices(keys)
        row = QHBoxLayout()
        game = self._apps_or_games(row, here)
        if game:
            self._game_filters(row, here)
        row.addStretch(1)
        col.addLayout(row)
        return game

    def _filter(self, name: str, value) -> None:
        setattr(self, name, value)
        self.refresh()

    def _names(self) -> dict:
        return getattr(self.library, "names", {}) or {}

    def _mine(self) -> set:
        """The keys of this PC's device and parts in the library."""
        try:
            unit = self.library._unit()
        except Exception:
            return set()
        out = set()
        for p in self._results():
            if p["pc"].get("unit_id") == unit:
                out.add(p["attribution"]["part_key"])
                if p["pc"].get("system_key"):
                    out.add(p["pc"]["system_key"])
        return out

    def _parts(self) -> dict:
        from app.library import view
        return view.parts(self._kept(), self._names())       # counted as they are kept

    def _empty(self, col, text: str):
        col.addWidget(_label(text, "sub"))
        col.addStretch(1)

    def fill_devices(self):
        from app.library import view
        col = self.views[1]
        _clear(col)
        if not getattr(self.library, "results", []):
            return self._empty(col, NO_LIBRARY)
        parts = self._parts()
        top = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search devices, processors, graphics cards...")
        self.search.setFixedWidth(360)
        self.search.setText(self._search_text)
        self.search.textChanged.connect(self._searched)
        top.addWidget(self.search)
        for kind, title in view.KINDS:
            if not parts.get(kind):
                continue
            pill = look.mark(QPushButton(f"{title} {len(parts[kind])}"), "pill")
            pill.setCheckable(True)
            pill.setChecked(kind == self.kind)
            pill.clicked.connect(lambda checked=False, k=kind: self._kind(k))
            top.addWidget(pill)
        top.addStretch(1)
        col.addLayout(top)
        mine = self._mine()
        grid = QGridLayout()
        grid.setSpacing(8)
        needle = self._search_text.lower()
        shown = [p for p in parts.get(self.kind, []) if needle in p["name"].lower()]
        shown.sort(key=lambda p: (p["key"] not in mine, -p["results"], p["name"].lower()))   # this PC first
        if self.opened not in {p["key"] for p in shown}:
            self.opened = next((p["key"] for p in shown if p["key"] in mine), shown[0]["key"] if shown else None)
        self.device_cards = []
        for n, part in enumerate(shown):
            card = look.mark(QFrame(), "card", picked=part["key"] == self.opened)
            self.device_cards.append(card)
            card.setCursor(Qt.PointingHandCursor)
            card.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)   # five equal columns, any name
            box = QVBoxLayout(card)
            box.setContentsMargins(12, 8, 12, 8)
            box.setSpacing(1)
            name = _label(part["name"], "", tone="me" if part["key"] in mine else "")
            name.setWordWrap(True)
            name.setStyleSheet("font-weight: bold;")
            box.addWidget(name)
            box.addWidget(_label(f"{part['results']} results" + (" · this PC" if part["key"] in mine else ""),
                                 "sub"))
            card.mousePressEvent = lambda _e, k=part["key"]: self._open(k)
            grid.addWidget(card, n // 5, n % 5)
        for c in range(5):
            grid.setColumnStretch(c, 1)
        col.addLayout(grid)
        if self.opened:
            self._device_tests(col, next(p for p in shown if p["key"] == self.opened))
        col.addStretch(1)

    def _searched(self, text: str):
        self._search_text = text
        self.fill_devices()
        self.search.setFocus()

    def _kind(self, kind: str):
        self.kind, self.opened = kind, None
        self.fill_devices()

    def _open(self, key: str):
        self.opened = key
        self.fill_devices()

    def _device_tests(self, col, part: dict):
        from app.library import compare, games, view
        head = QHBoxLayout()
        name = QLabel(part["name"])
        name.setStyleSheet("font-weight: bold; font-size: 15px;")
        head.addWidget(name)
        head.addWidget(_label("opened: its newest result of each test ·", "sub"))
        head.addWidget(_link("Compare with...", lambda: self.compare_with(part["key"])))
        head.addWidget(_label("· Rank shows where it stands", "sub"))
        head.addStretch(1)
        col.addSpacing(8)
        col.addLayout(head)
        self._rest_checks(col, part["key"])
        self._did_not_work(col, part["key"])
        found = self._filtered(self._filters(col, [part["key"]]))
        tests = view.by_test(view.rows(found, part["key"], self._names()))
        if not tests:
            return col.addWidget(_label("No result with the filters above.", "sub"))
        card = look.mark(QFrame(), "card")
        rows = QGridLayout(card)
        rows.setContentsMargins(16, 8, 16, 8)
        rows.setColumnStretch(0, 1)
        by_id = {p["package_id"]: p for p in found}
        for n, (test, results) in enumerate(tests):
            newest = results[0]
            title = QLabel(test)
            title.setStyleSheet("font-weight: bold;")
            title.setWordWrap(True)             # a long name wraps; the value and date stay in view
            rows.addWidget(_with_options(title, newest["options"], newest["playable"], newest["public"]), n, 0)
            value = QLabel(newest["result"])
            value.setStyleSheet("font-family: Consolas, monospace;")
            value.setWordWrap(True)             # a long note (imported device notes) wraps, the name keeps its room
            value.setMaximumWidth(460)
            value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            rows.addWidget(value, n, 1)
            rows.addWidget(_label(newest["date"][:10], "sub"), n, 2)
            pkg = by_id.get(newest["package_id"])
            if pkg is not None and not newest["stress"] and not failures.is_failure(pkg):
                rows.addWidget(_link("Rank ›", lambda checked=False, k=compare._test_key(pkg), o=games.option_set(pkg):
                                     self.rank_by(k, o)),
                               n, 3)
            shown = []                          # owner 2026-12-08: a click opens a window of its results and runs
            for r in results[:8]:
                q = by_id.get(r["package_id"]) or {}
                res = q.get("result") or {}
                mean = res.get("mean")
                shown.append({"when": r["date"], "who": " · ".join(x for x in (r.get("pc"), r["options"]) if x),
                              "value": _number(mean) if mean is not None else r["result"],
                              "unit": ((q.get("test") or {}).get("unit") or "") if mean is not None else "",
                              "word": _word(trust_shown(res.get("trust")), res.get("typed")), "level": "", "playable": r["playable"], "public": r["public"],
                              "scores": [float(v) for v in res.get("scores") or [] if v is not None],
                              "left_out": r["left_out"], "then": r["then"], "signed": q.get("signed"), "tiles": res.get("tiles"), "runs": res.get("runs"),
                              "cv": res.get("cv_percent"), "average": bool(res.get("trust_rule"))})
            for w in (title, value):
                w.setCursor(Qt.PointingHandCursor)
                w.mousePressEvent = lambda _e, t=f"{test} · {part['name']}", x=shown: self.show_dialog(
                    ResultDialog(t, x, self))
        col.addWidget(card)

    def _rest_checks(self, col, key: str):
        """The watts of the short checks before tests: with care, in no ranking."""
        from app.library import view
        found = view.rest_checks(self._results(), key)
        if not found:
            return
        card = look.mark(QFrame(), "card")
        grid = QGridLayout(card)
        grid.setContentsMargins(16, 8, 16, 8)
        grid.setColumnStretch(3, 1)
        title = QLabel("Power at rest, from the 30-second checks before tests")
        title.setStyleSheet("font-weight: bold;")
        grid.addWidget(title, 0, 0, 1, 3)
        grid.addWidget(_label(LEVEL["care"], "", tone=TONE["care"]), 0, 3)
        grid.addWidget(_label("Too short to rank. The Idle power test measures it properly.", "sub"), 1, 0, 1, 4)
        for n, r in enumerate(found, 2):
            grid.addWidget(QLabel(" · ".join(x for x in (r["part"], r["os"]) if x)), n, 0)
            value = QLabel(f"{r['watts']:.1f} W")
            value.setStyleSheet("font-family: Consolas, monospace;")
            value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            grid.addWidget(value, n, 1)
            grid.addWidget(_label(f"middle of {r['checks']} checks, {r['low']:.1f} to {r['high']:.1f} W"
                                  if r["checks"] > 1 else "one check", "sub"), n, 2)
        col.addWidget(card)

    def _did_not_work(self, col, key: str):
        """The tests that were tried here and gave no number, with why (owner 2026-12-25)."""
        found = failures.on_device(self.library.results, key, self._names())
        if not found:
            return
        card = look.mark(QFrame(), "card")
        grid = QGridLayout(card)
        grid.setContentsMargins(16, 8, 16, 8)
        grid.setColumnStretch(0, 1)
        title = QLabel("Did not work")
        title.setStyleSheet("font-weight: bold;")
        grid.addWidget(title, 0, 0)
        for n, f in enumerate(found, 1):
            grid.addWidget(_with_options(QLabel(f["test"]), f"{f['why'][:1].upper()}{f['why'][1:]}."), n, 0)
            tried = f"tried {f['tried']} time{'s' if f['tried'] != 1 else ''}" if f["tried"] else "cannot run here"
            grid.addWidget(_label(f"{f['os']} · {tried}", "sub"), n, 1)
            grid.addWidget(_label(f["date"], "sub"), n, 2)
        col.addWidget(card)

    # ---- Compare -----------------------------------------------------------------------------------------------
    def compare_with(self, key: str):
        if key not in self.chosen:
            self.chosen = ([key] + self.chosen)[:4]
        self.show_view(2)

    def _all_parts(self) -> List[dict]:
        from app.library import view
        parts = self._parts()
        return [p for kind, _ in view.KINDS for p in parts.get(kind, [])]

    def _usual(self, row: dict) -> QLabel:
        """How much this test's runs usually differ, in the whole library; empty while too few results say it."""
        from app.library.compare import usual_spread
        found = usual_spread(self._results(), row["key"][0])
        if not found:
            return _label("", "sub")
        label = _label(f"· runs usually differ {found['percent']:.1f}%" + (", a noisy test" if found["noisy"] else ""),
                       "sub")
        label.setToolTip(f"{found['low']:.1f}% to {found['high']:.1f}% from one PC to another (its Windows and Linux count apart)\n"
                         f"{found['results']} results from {found['pcs']} of them (standard deviation of the runs)")
        return label

    def _compare_card(self, row: dict, names: List[str], colors: List[str]) -> QFrame:
        """One test, a bar for each of the names."""
        from app.library import games
        card = look.mark(QFrame(), "card")
        grid = QGridLayout(card)
        grid.setContentsMargins(16, 10, 16, 10)
        grid.setColumnStretch(1, 1)
        head = QHBoxLayout()
        title = QLabel(row["test"])
        title.setStyleSheet("font-weight: bold;")
        head.addWidget(title)
        head.addWidget(_label((games.set_name(row["options"]) + " · " if row["options"] else "")
                              + f"{row['os'] or 'OS not recorded'} · {row['unit']}", "sub"))
        head.addWidget(self._usual(row))
        head.addStretch(1)
        said = _label(faster_text(row, names), "sub")
        between = interval_text(row["lead"])
        said.setToolTip(f"95% interval {between}" if between else "")
        head.addWidget(said)
        grid.addLayout(head, 0, 0, 1, 3)
        lengths = shares([c["mean"] if c else None for c in row["cells"]], row["lower_is_better"])
        for n, (name, cell, share) in enumerate(zip(names, row["cells"], lengths), 1):
            color = colors[n - 1]
            who = QLabel(name)
            who.setStyleSheet(f"color: {color if n == 1 else PAPER};")
            who.setWordWrap(True)          # a long name was cut
            who.setFixedWidth(240)
            grid.addWidget(who, n, 0)
            if row["dead"][n - 1]:              # no number and no bar: why it does not run there
                grid.addWidget(QLabel(row["dead"][n - 1]), n, 1, 1, 2)
                continue
            grid.addWidget(_with_options(Bar(share, color), _ran_as(cell) if cell else "",
                                         cell["playable"] if cell else None, cell["public"] if cell else None), n, 1)
            value = QLabel(cell["text"] if cell else "-")
            value.setStyleSheet(f"font-family: Consolas, monospace; color: {color if n == 1 else PAPER};")
            value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            value.setMinimumWidth(90)
            grid.addWidget(value, n, 2)
        other = [n for n in row["notes"] if n.endswith("not the same test")]     # another version or settings
        if other:
            grid.addWidget(_label("; ".join(other), "sub"), grid.rowCount(), 0, 1, 3)
        return card

    def _fill_one(self, col, key: str):
        """One device alone (owner 2026-12-22): Windows against Linux on it, and each of its games on its different
        options."""
        from app.library import compare
        row = QHBoxLayout()
        game = self._apps_or_games(row, self._of_devices([key]))
        row.addStretch(1)
        col.addLayout(row)
        # a whole device: what its parts measured, a game once (not again under its CPU)
        mine = [p for p in self._filtered(game, True) if p["attribution"]["part_key"] == key
                or p["pc"].get("system_key") == key and not p["attribution"].get("paired")]
        systems = compare.device_systems(mine, self._names())
        cards = compare.options_compare(mine, self._names()) if game else []
        if not systems and not cards:
            return self._empty(col, "No game here on different options, or on both Windows and Linux. "
                                    "Add a device to compare with." if game else ONE_DEVICE_APPS)
        if systems:
            col.addWidget(_label("Windows against Linux on this device, the same test and options.", "sub"))
        for row in systems:
            col.addWidget(self._compare_card(row, ["Windows", "Linux"], BAR_COLORS))
        if cards:
            col.addWidget(_label("Each game with and without upscaling, frame generation and ray tracing on this "
                                 "device.", "sub"))
        for found in cards:
            card = look.mark(QFrame(), "card")
            grid = QGridLayout(card)
            grid.setContentsMargins(16, 10, 16, 10)
            grid.setColumnStretch(1, 1)
            head = QHBoxLayout()
            title = QLabel(found["test"])
            title.setStyleSheet("font-weight: bold;")
            head.addWidget(title)
            head.addWidget(_label(" · ".join(x for x in (found["os"] or "OS not recorded", found["unit"], found["power"],
                                                         found["pc"]) if x), "sub"))
            head.addStretch(1)
            grid.addLayout(head, 0, 0, 1, 4)
            lengths = shares([x["mean"] for x in found["lines"]], False)
            for n, (line, share) in enumerate(zip(found["lines"], lengths), 1):
                who = QLabel(line["name"])
                who.setWordWrap(True)
                who.setFixedWidth(370)
                grid.addWidget(who, n, 0)
                grid.addWidget(_with_options(Bar(share, BAR_COLORS[0] if n == 1 else "#4A5261"), line["driver"],
                                             line["playable"]), n, 1)
                value = QLabel(line["text"])
                value.setStyleSheet("font-family: Consolas, monospace;")
                value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
                value.setMinimumWidth(90)
                grid.addWidget(value, n, 2)
                diff = _label("" if line["diff"] is None else with_word(
                    f"{round(line['diff']) or 0:+d}% vs {line['against']}", line["difference"]), "sub")
                between = interval_text(line["difference"])
                diff.setToolTip(f"95% interval {between}" if between else "")
                diff.setFixedWidth(290)
                grid.addWidget(diff, n, 3)
            col.addWidget(card)
        col.addStretch(1)

    def fill_compare(self):
        from app.library import compare, games
        col = self.views[2]
        _clear(col)
        if not getattr(self.library, "results", []):
            return self._empty(col, NO_LIBRARY)
        every = {p["key"]: p for p in self._all_parts()}
        self.chosen = [k for k in self.chosen if k in every]
        top = QHBoxLayout()
        top.addWidget(_label("Devices", "sub"))
        for n, key in enumerate(self.chosen):
            chip = QPushButton(f"{every[key]['name']}  ×")
            chip.setStyleSheet(f"QPushButton {{ color: {BAR_COLORS[n]}; font-weight: bold; border-radius: 13px; "
                               f"border: 1px solid #2A2F36; background: #1A1D22; padding: 4px 12px; }}")
            chip.setToolTip("Take it out of the comparison")
            chip.clicked.connect(lambda checked=False, k=key: self._drop(k))
            top.addWidget(chip)
        if len(self.chosen) < 4:
            self.add_btn = look.mark(QPushButton("+ Add a device"), "pill")
            menu = QMenu(self.add_btn)
            for key, part in every.items():
                if key not in self.chosen:
                    menu.addAction(part["name"], lambda k=key: self._add(k))
            self.add_btn.setMenu(menu)
            top.addWidget(self.add_btn)
        top.addStretch(1)
        col.addLayout(top)
        if not self.chosen:
            return self._empty(col, ONE_DEVICE)
        if len(self.chosen) == 1:
            return self._fill_one(col, self.chosen[0])
        game = self._filters(col, self.chosen)
        found = self._filtered(game)
        result = compare.compare(found, self.chosen, self._names())
        names = [p["name"] for p in result["parts"]]
        left = [p["key"] for p in result["parts"]]
        without = [every[k]["name"] for k in self.chosen if k not in left]
        if without:                             # not compared as if it were not chosen
            col.addWidget(_label("No result of this kind: " + ", ".join(without), "sub"))
        if len(names) < 2:
            return col.addStretch(1)
        both = [r for r in result["rows"] if r["all"]]
        one = [r for r in result["rows"] if not r["all"]]
        ran_all = sum(all(r["cells"]) for r in both)
        col.addWidget(_label(f"{ran_all} test{'' if ran_all == 1 else 's'} {'both' if len(names) == 2 else 'all'} ran on the same system. "
                             f"Bars: % of the faster one.\nWindows against Linux: leave one device alone.", "sub"))
        colors = [BAR_COLORS[self.chosen.index(k)] for k in left]       # as on the chips above
        for row in both:
            col.addWidget(self._compare_card(row, names, colors))
        # every one of them ran the game, never on the same options: said, no percentage (owner 2026-12-22)
        by_game = {}
        for r in result["rows"]:
            if r["options"]:
                by_game.setdefault(r["key"], []).append(r)
        for mine in by_game.values():
            ran = [[games.set_name(r["options"]) for r in mine if r["cells"][n]] for n in range(len(names))]
            if any(r["all"] for r in mine) or not all(ran):
                continue
            one = [r for r in one if r not in mine]
            card = look.mark(QFrame(), "card")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(16, 10, 16, 10)
            title = QLabel(mine[0]["test"])
            title.setStyleSheet("font-weight: bold;")
            cl.addWidget(title)
            cl.addWidget(_label("Not compared, the options differ:\n" + "\n".join(
                f"{name}: {' / '.join(sets)}" for name, sets in zip(names, ran)), "sub"))
            col.addWidget(card)
        rest = look.mark(QFrame(), "card")
        rl = QVBoxLayout(rest)
        rl.setContentsMargins(16, 8, 16, 8)
        toggle = QPushButton(f"▸ Not compared   {len(one)} tests not run on {'both' if len(names) == 2 else 'all'} with the same system{' and options' if game else ''}")
        toggle.setStyleSheet("QPushButton { background: transparent; border: none; text-align: left; "
                             "font-weight: bold; }")
        rl.addWidget(toggle)
        listing = _label("\n".join(f"{r['test']} ({(games.set_name(r['options']) + ', ') if r['options'] else ''}"
                                   f"{r['os'] or 'OS not recorded'})" for r in one), "sub")
        listing.setVisible(False)
        rl.addWidget(listing)
        toggle.clicked.connect(lambda: listing.setVisible(not listing.isVisible() and bool(one)))
        col.addWidget(rest)
        col.addStretch(1)

    def _drop(self, key: str):
        self.chosen = [k for k in self.chosen if k != key]
        self.fill_compare()

    def _add(self, key: str):
        self.chosen = (self.chosen + [key])[:4]
        self.fill_compare()

    # ---- Rank --------------------------------------------------------------------------------------------------
    def rank_by(self, key, options=None):
        """The ranking of a test; a game's, on these options (else native without ray tracing)."""
        self.rank_key, self.rank_options = tuple(key), options
        from app.library import compare
        self.games = any(_is_game(p) for p in self._results() if compare._test_key(p) == self.rank_key[:3])
        self.show_view(3)

    def fill_rank(self):
        from app.library import compare, games
        col = self.views[3]
        _clear(col)
        if not getattr(self.library, "results", []):
            return self._empty(col, NO_LIBRARY)
        kind = QHBoxLayout()
        game = self._apps_or_games(kind, self._results())
        kind.addStretch(1)
        col.addLayout(kind)
        results = [p for p in self._results() if _is_game(p) == game]
        tests = compare.tests(results)
        labels = dict(tests)
        mine = self._mine()
        # the pills: the tests this PC ran, then the ones most parts ran (four at most)
        ran = {}
        for p in compare.power(results):
            k = compare._test_key(p)
            if k in labels:
                ran.setdefault(k, set()).add(p["attribution"]["part_key"])
        ours = {compare._test_key(p) for p in results if p["attribution"]["part_key"] in mine}
        pills = sorted(ran, key=lambda k: (k not in ours, -len(ran[k]), labels[k].lower()))[:3]
        if self.rank_key not in labels:
            self.rank_key = pills[0] if pills else None
        if self.rank_key is not None and self.rank_key not in pills:
            pills = [self.rank_key] + pills[:2]
        top = QHBoxLayout()
        top.addWidget(_label("Test", "sub"))
        for key in pills:
            name, _, os_ = labels[key].rpartition(" (")
            short = name if len(name) <= 32 else name[:30] + "..."
            pill = look.mark(QPushButton(f"{short}  {os_.rstrip(')')}"), "pill")
            pill.setToolTip(labels[key])
            pill.setCheckable(True)
            pill.setChecked(key == self.rank_key)
            pill.clicked.connect(lambda checked=False, k=key: self.rank_by(k))
            top.addWidget(pill)
        self.find = QLineEdit()
        self.find.setPlaceholderText("Search every test...")
        self.find.setFixedWidth(200)
        completer = QCompleter([label for _, label in tests], self.find)
        completer.setCaseSensitivity(Qt.CaseInsensitive)
        completer.setFilterMode(Qt.MatchContains)
        completer.activated.connect(lambda text: self.rank_by(next(k for k, v in tests if v == text)))
        self.find.setCompleter(completer)
        top.addWidget(self.find)
        top.addStretch(1)
        col.addLayout(top)
        if self.rank_key is None:
            return self._empty(col, "No test with a score in the library yet.")
        result = compare.ranking(results, self.rank_key, self._names(), self.rank_options)
        if result["sets"]:                      # one set of options at a time (owner 2026-12-22)
            row = QHBoxLayout()
            row.addWidget(_label("Options", "sub"))
            self.set_box = QComboBox()
            for options in result["sets"]:
                self.set_box.addItem(games.set_name(options))
            self.set_box.setCurrentIndex(result["sets"].index(result["options"]))
            self.set_box.currentIndexChanged.connect(
                lambda n, sets=result["sets"]: self._filter("rank_options", sets[n]))
            row.addWidget(self.set_box)
            row.addStretch(1)
            col.addLayout(row)
        row = result["rows"][0] if result["rows"] else None
        card = look.mark(QFrame(), "card")
        grid = QGridLayout(card)
        grid.setContentsMargins(16, 12, 16, 12)
        grid.setColumnStretch(2, 1)
        head = QHBoxLayout()
        title = QLabel(row["test"] if row else labels[self.rank_key])
        title.setStyleSheet("font-weight: bold; font-size: 15px;")
        head.addWidget(title)
        aside = result.get("set_aside") or 0
        if row:
            head.addWidget(_label(f"{row['os'] or 'OS not recorded'} · {len(result['parts'])} devices · "
                                  f"{row['unit']} · " + ("lower is better" if row["key"][0] == IDLE_POWER else
                                                         "lower is faster" if row["lower_is_better"] else
                                                         "higher is faster") + " · % of the best"
                                  + (f" · {aside} set aside (VM, emulated or on battery)" if aside else ""), "sub"))
            head.addWidget(self._usual(row))
        head.addStretch(1)
        grid.addLayout(head, 0, 0, 1, 5)
        self.rank_rows = []
        if row:
            lengths = shares([c["mean"] for c in row["cells"]], row["lower_is_better"])
            for n, (part, cell, share, place) in enumerate(zip(result["parts"], row["cells"], lengths,
                                                               result["places"]), 1):
                me = part["key"] in mine
                rank = _label(place, "sub")
                rank.setToolTip("Too close to call: the same place" if place.endswith("=") else "")
                grid.addWidget(rank, n, 0)
                name = QLabel(escape(part["name"]) + (' <span style="font-size:11px">this PC</span>' if me else ""))
                name.setWordWrap(True)
                name.setFixedWidth(240)
                name.setStyleSheet(f"color: {BAR_COLORS[0]}; font-weight: bold;" if me else "")
                grid.addWidget(name, n, 1)
                grid.addWidget(_with_options(Bar(share, BAR_COLORS[0] if me else "#4A5261"), _ran_as(cell),
                                             cell["playable"], cell["public"]), n, 2)
                value = QLabel(cell["text"])
                value.setStyleSheet("font-family: Consolas, monospace;")
                value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
                value.setMinimumWidth(90)
                grid.addWidget(value, n, 3)
                pct = _label(f"{round(share * 100)}%", "sub")
                between = interval_text(cell["difference"])
                pct.setToolTip(f"{difference_text(cell['difference'])}, 95% interval {between}" if between else
                               difference_text(cell["difference"]) if cell["difference"] else "")
                pct.setStyleSheet("font-family: Consolas, monospace;")
                pct.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
                pct.setMinimumWidth(50)
                grid.addWidget(pct, n, 4)
                self.rank_rows.append((part["name"], cell["text"], f"{round(share * 100)}%"))
            for d in result["does_not_run"]:                    # no place and no bar
                n = grid.rowCount()
                name = QLabel(escape(d["name"]))
                name.setWordWrap(True)
                name.setFixedWidth(240)
                name.setStyleSheet(f"color: {BAR_COLORS[0]}; font-weight: bold;" if d["key"] in mine else "")
                grid.addWidget(_label("-", "sub"), n, 0)
                grid.addWidget(name, n, 1)
                grid.addWidget(QLabel(d["text"]), n, 2, 1, 3)
            if row["notes"]:
                notes = _label("; ".join(row["notes"]), "sub")
                notes.setWordWrap(True)
                grid.addWidget(notes, grid.rowCount(), 0, 1, 5)
        col.addWidget(card)
        col.addStretch(1)
