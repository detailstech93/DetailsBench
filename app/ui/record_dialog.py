"""Dialog for recording one manual run result (always stored with is_manual=1)."""

import itertools
import math
import statistics
from typing import Optional, Tuple

from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QVBoxLayout,
)

from app.database import RESULT_STATUSES
from app.stats import AVERAGE_WITHIN


def parse_score(status: str, text: str) -> Tuple[Optional[float], Optional[str]]:
    """Return (score, error). Completed runs need a finite number >= 0;
    any other status must have no score (failures are never stored as numbers)."""
    text = (text or "").strip().replace(",", ".")
    if status != "completed":
        return (None, None) if not text else (None, f"a {status} run must not have a score")
    if not text:
        return None, "enter the score shown by the benchmark"
    try:
        value = float(text)
    except ValueError:
        return None, f"not a number: {text}"
    if not math.isfinite(value) or value < 0:
        return None, "the score must be a finite number of 0 or more"
    return value, None


def _said(value: Optional[float]) -> str:
    return "empty" if value is None else f"{value:,.10g}"


class RecordResultDialog(QDialog):
    """Ask for run type, status, score, unit and note of one run."""

    def __init__(self, benchmark_label: str, session_label: str, default_unit: str = "points", parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Record result: {benchmark_label}")
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"Session: {session_label}\nRecorded as a MANUAL entry."))
        form = QFormLayout()
        self.run_type = QComboBox()
        self.run_type.addItems(["measured", "warmup"])
        self.status = QComboBox()
        self.status.addItems(list(RESULT_STATUSES))
        self.score = QLineEdit()
        self.score.setPlaceholderText("score exactly as displayed")
        self.unit = QLineEdit(default_unit)
        self.note = QLineEdit()
        form.addRow("Run type:", self.run_type)
        form.addRow("Status:", self.status)
        form.addRow("Score:", self.score)
        form.addRow("Unit:", self.unit)
        form.addRow("Note:", self.note)
        layout.addLayout(form)
        self.error = QLabel("")
        self.error.setStyleSheet("color: #C62828;")
        layout.addWidget(self.error)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._try_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.status.currentTextChanged.connect(self._sync_score_enabled)
        self.values: Optional[dict] = None

    def _sync_score_enabled(self, status: str):
        self.score.setEnabled(status == "completed")
        if status != "completed":
            self.score.clear()

    def _try_accept(self):
        status = self.status.currentText()
        score, err = parse_score(status, self.score.text())
        if err:
            self.error.setText(err)
            return
        self.values = {
            "status": status, "score": score, "is_warmup": self.run_type.currentText() == "warmup",
            "unit": self.unit.text().strip() or "points", "note": self.note.text().strip() or None,
        }
        self.accept()


class PugetFields:
    """What ran, beside a PugetBench score: the application, its version, its benchmark's own version, the preset."""

    def __init__(self, saved: Optional[dict] = None, application: Optional[str] = None):
        """saved: what was entered before (pugetbench.from_note)."""
        from app.pro import pugetbench
        saved = saved or {}
        self.application = QComboBox()
        self.application.addItems([app for _, app, _ in pugetbench.TESTS])
        self.application.setCurrentText(application or self.application.itemText(0))
        self.version = QLineEdit(saved.get("Benchmark version") or pugetbench.version_in(saved.get("Note") or "") or "")
        self.version.setPlaceholderText("e.g. 1.0.7 (PugetBench: Puget Bench for Photoshop Version 1.0.7)")
        self.app_version = QLineEdit(saved.get("Application version") or "")
        self.app_version.setPlaceholderText("e.g. Photoshop 27.0 (shown on PugetBench's results)")
        self.preset = QComboBox()
        self.preset.addItem("Choose the preset...", None)
        for name in pugetbench.PRESETS:
            self.preset.addItem(name, name)
        self.preset.setCurrentIndex(max(0, self.preset.findData(saved.get("Preset"))))

    def add_to(self, form: QFormLayout):
        form.addRow("Benchmark version:", self.version)
        form.addRow("Application version:", self.app_version)
        form.addRow("Preset:", self.preset)

    def missing(self) -> str:
        from app.pro import pugetbench
        if not pugetbench.version_in(self.version.text()):
            return "Enter the benchmark's version: the scores of two versions cannot be compared"
        return "" if self.preset.currentData() else "Choose the preset that ran"

    def values(self, puget_version, note: str) -> dict:
        from app.pro import pugetbench
        test, version = pugetbench.test_for(self.application.currentText()), pugetbench.version_in(self.version.text())
        return {"benchmark_name": test, "display_name": pugetbench.name_of(test), "benchmark_version": version,
                "note": pugetbench.note_text(puget_version, self.app_version.text(), self.preset.currentData(), note,
                                             version)}


class PugetResultDialog(RecordResultDialog):
    """PugetBench for Creators: which application ran, its Overall Score and what ran (versions, preset)."""

    def __init__(self, session_label: str, puget_version=None, parent=None):
        super().__init__("PugetBench for Creators", session_label, "points", parent)
        self.puget_version = puget_version
        self.puget = PugetFields()
        self.score.setPlaceholderText("Overall Score exactly as displayed")
        form = self.findChild(QFormLayout)
        form.insertRow(0, "Application:", self.puget.application)
        self.puget.add_to(form)

    def _try_accept(self):
        if self.puget.missing():
            self.error.setText(self.puget.missing())
            return
        super()._try_accept()
        if self.values is not None:
            self.values.update(self.puget.values(self.puget_version, self.values["note"] or ""))


ODD = 0.15              # a typed score this far from the other runs' middle is asked about


def odd_scores(typed: dict, labels: dict, earlier: Optional[dict] = None) -> list:
    """[(keys, "Run 2: ... look swapped"), ...]: typed scores that do not fit the other runs. typed: {(run, field):
    score}; earlier: {field: [scores typed before these]}. No order of the fields is assumed: Geekbench AI's Half
    Precision is under Single Precision on one device and above it on another (Olares CPU and NPU, 2026-12-25)."""
    runs = sorted({n for n, _ in typed})
    if len(runs) == 2 and not earlier:          # which of the two is wrong is not known
        return [(((runs[0], f, a), (runs[1], f, b)), f"{label}: {_said(a)} in run {runs[0] + 1}, {_said(b)} in run {runs[1] + 1}")
                for f, label in labels.items() for a, b in [(typed.get((runs[0], f)), typed.get((runs[1], f)))]
                if a and b and max(a, b) / min(a, b) - 1 > ODD]
    # the middle of 3 or more, its own score too: one wrong run cannot pull it away from the right ones
    middle = {}
    for f in labels:
        values = [v for (_, field), v in typed.items() if field == f] + list((earlier or {}).get(f) or ())
        if len(values) > 2 and statistics.median(values) > 0:
            middle[f] = statistics.median(values)

    def off(n, f, against):
        return abs(typed[n, f] / middle[against] - 1)
    out = []
    for n in runs:
        left = [f for f in middle if (n, f) in typed]
        for a, b in itertools.combinations(list(left), 2):
            now = off(n, a, a), off(n, b, b)
            if a in left and b in left and max(now) > AVERAGE_WITHIN / 100 and off(n, a, b) + off(n, b, a) < sum(now):
                left = [f for f in left if f not in (a, b)]
                out.append((((n, a, typed[n, a]), (n, b, typed[n, b])),
                            f"Run {n + 1}: {labels[a]} {_said(typed[n, a])} and {labels[b]} {_said(typed[n, b])} look swapped"))
        out += [(((n, f, typed[n, f]),), f"Run {n + 1}: {labels[f]} {_said(typed[n, f])} is far from the other runs "
                                         f"(about {_said(middle[f])})") for f in left if off(n, f, f) > ODD]
    return out


class ScoresDialog(QDialog):
    """A test whose score is typed, run several times (owner, 2026-10-21): one field per run, every score is stored
    as its own measured MANUAL run, so the report shows their average like any other test. An empty field is a run
    not done (nothing stored for it); failures are never typed as numbers. The scores are typed twice (owner
    2026-12-25; Paulsen 2012: 0.370 wrong fields per 1000 typed once, 0.046 twice), and one that does not fit the
    other runs is asked about."""

    def __init__(self, benchmark_label: str, session_label: str, count: int, default_unit: str = "points",
                 links=(), puget: bool = False, puget_version=None, parent=None,
                 metric: Optional[Tuple[str, str]] = None, score_label: str = "score", earlier: Optional[dict] = None,
                 saved: Optional[dict] = None, checked: bool = False, tests=(), test: Optional[str] = None,
                 puget_saved: Optional[dict] = None, application: Optional[str] = None):
        """metric: (name, label) of a second number typed beside each run's score (Geekbench CPU: Single-Core next
        to the Multi-Core score); stored as that run's metric. Several: a tuple of them (Geekbench AI's three scores).
        earlier: {metric name, or "" for the score: [scores of the runs typed before these]}.
        saved: {(run, metric name or ""): score} already in, to correct. checked: they were typed twice, so they are
        shown and only a changed one is typed again; else each is typed once more and compared with the saved one.
        tests: (id, name) of a program's tests (3DMark), one must be chosen; test: the one it was saved as.
        puget_saved, application: what was entered before with a PugetBench score."""
        super().__init__(parent)
        # not "metric": that name is QWidget.metric(), which Qt calls on every paint
        self.second_metrics = [metric] if metric and isinstance(metric[0], str) else list(metric or ())
        self.setWindowTitle(f"Scores: {benchmark_label}")
        self.puget_version = puget_version
        self.labels = {**dict(self.second_metrics), "": score_label[0].upper() + score_label[1:]}
        self.earlier = earlier
        self.saved = dict(saved or {})
        self.first: Optional[dict] = self.saved or None     # typed before; the scores count once two typings agree
        self.said_right = set()                 # odd scores the owner said are on the page like that
        layout = QVBoxLayout(self)
        self.head = QLabel(f"Session: {session_label}\n" + (
            "Change the wrong score, then press OK." if checked else
            "Type every score from the page: each is compared with the saved one." if saved else
            "Type each score exactly as displayed, then once more to check. Leave a run that did not finish empty."))
        layout.addWidget(self.head)
        form = QFormLayout()
        self.puget = self.test = None
        if tests:
            self.test = QComboBox()
            self.test.addItem("Choose which test ran...", None)
            for test_id, name in tests:
                self.test.addItem(name, test_id)
            self.test.setCurrentIndex(max(0, self.test.findData(test)))
            form.addRow("Test:", self.test)
        if puget:
            self.puget = PugetFields(puget_saved, application)
            form.addRow("Application:", self.puget.application)
        self.scores, self.seconds = [], []
        for n in range(count):
            field = QLineEdit()
            field.setPlaceholderText(f"{score_label} exactly as displayed")
            link = links[n] if n < len(links) else None
            row = field
            if self.second_metrics:
                row = QHBoxLayout()
                for _, label in self.second_metrics:
                    second = QLineEdit()
                    second.setPlaceholderText(f"{label} exactly as displayed")
                    row.addWidget(QLabel(label + ":"))
                    row.addWidget(second)
                    self.seconds.append(second)
                row.addWidget(QLabel(score_label + ":"))
                row.addWidget(field)
            if link:
                page = QLabel(f'Run {n + 1}: <a href="{link}">open its result page</a>')
                page.setOpenExternalLinks(True)
                form.addRow(page)
            form.addRow(f"Run {n + 1}:", row)
            self.scores.append(field)
        self.unit = QLineEdit(default_unit)
        self.note = QLineEdit()
        form.addRow("Unit:", self.unit)
        if puget:
            self.puget.add_to(form)
            self.note.setText((puget_saved or {}).get("Note") or "")
        form.addRow("Note:", self.note)
        layout.addLayout(form)
        self.error = QLabel("")
        self.error.setStyleSheet("color: #C62828;")
        layout.addWidget(self.error)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._try_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.values: Optional[dict] = None
        for key, field in self._fields().items():
            if checked and key in self.saved:
                field.setText(f"{self.saved[key]:.10g}")

    def _fields(self) -> dict:
        """(run, metric name or "" for the score): its field, in the order they are typed."""
        k = len(self.second_metrics)
        return {(n, key): field for n, score in enumerate(self.scores) for key, field in
                zip([key for key, _ in self.second_metrics] + [""], self.seconds[n * k:(n + 1) * k] + [score])}

    def _try_accept(self):
        values = self._read()
        if values is None:
            return
        typed = {(n, ""): s for n, s in values["runs"]}
        typed.update({(n, key): v for n, m in values["metrics"].items() for key, v in m.items()})
        empty = [f"Run {n + 1}, {self.labels[key]}: still empty" for n, key in self._fields()
                 if (n, key) in self.saved and (n, key) not in typed]
        if empty:
            self.error.setText("\n".join(empty))
            return
        odd = [x for x in odd_scores(typed, self.labels, self.earlier) if x[0] not in self.said_right]
        if odd:
            text = "\n".join(line for _, line in odd)
            if not self.ask(text):
                self.error.setText(text)
                return
            self.said_right |= {keys for keys, _ in odd}
        if self.first == typed:
            self.values = values
            self.accept()
            return
        fields, again = self._fields(), self.first is not None
        before = "saved" if self.first == self.saved else "first"
        wrong = [k for k in fields if again and self.first.get(k) != typed.get(k)]
        lines = [f"Run {n + 1}, {self.labels[key]}: {_said(self.first.get((n, key)))} {before}, "
                 f"{_said(typed.get((n, key)))} now. Type the one on the page" for n, key in wrong]
        self.first = typed
        for k in wrong or fields:
            fields[k].clear()
            fields[k].setPlaceholderText("again")
        self.head.setText("Type the scores once more, from the page.")
        self.error.setText("\n".join(lines))
        fields[(wrong or list(fields))[0]].setFocus()

    def ask(self, text: str) -> bool:
        """The page really says so?"""
        from app.ui.long_question import ask_buttons
        return ask_buttons(self, "Check these scores", f"{text}\n\nDoes the page say so?",
                           [("Let me check", False), ("Yes, it says so", True)]) is True

    def _read(self) -> Optional[dict]:
        """The fields as they are now; None, with the reason in the window, when they cannot be right."""
        self.error.setText("")
        if self.test is not None and not self.test.currentData():
            self.error.setText("Choose which test ran: the scores of two tests cannot be compared")
            return
        if self.puget is not None and self.puget.missing():
            self.error.setText(self.puget.missing())
            return
        scores, metrics = [], {}
        for n, field in enumerate(self.scores):
            k = len(self.second_metrics)
            seconds = [w.text().strip() for w in self.seconds[n * k:(n + 1) * k]]
            if not field.text().strip():
                if any(seconds):
                    self.error.setText(f"Run {n + 1}: enter its score too, or leave both empty")
                    return
                continue
            score, err = parse_score("completed", field.text())
            if err:
                self.error.setText(f"Run {n + 1}: {err}")
                return
            for (key, label), second in zip(self.second_metrics, seconds):
                if not second:
                    continue
                value, err = parse_score("completed", second)
                if err:
                    self.error.setText(f"Run {n + 1}, {label}: {err}")
                    return
                if key == "single_core_score" and value > score:
                    self.error.setText(f"Run {n + 1}: the Single-Core score is above the Multi-Core one: "
                                       "swapped? Single-Core is the smaller number")
                    return
                metrics.setdefault(n, {})[key] = value
            scores.append((n, score))
        if not scores:
            self.error.setText("enter at least one score")
            return
        values = {"scores": [s for _, s in scores], "runs": scores, "unit": self.unit.text().strip() or "points",
                  "note": self.note.text().strip() or None, "metrics": metrics, "twice": True}
        if self.test is not None:
            values["benchmark_name"] = self.test.currentData()
        if self.puget is not None:
            values.update(self.puget.values(self.puget_version, values["note"] or ""))
        return values
