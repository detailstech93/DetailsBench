"""This PC: the first screen. The PC's specs as cards; values come from the environment profile
(detected / not certain / not available) and, until it is ready, from the quick system summary."""

from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtGui import QFont, QGuiApplication
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout,
                               QWidget)

from app.environment.profile import DETECTED, UNVERIFIED

NOT_AVAILABLE = "not available"


def _text(value: Any) -> Optional[str]:
    if value is None or value == "" or value == []:
        return None
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (list, tuple)):
        return ", ".join(str(v) for v in value)
    return str(value)


def _field(profile: Optional[dict], name: str) -> Tuple[Optional[str], str]:
    """(text, status) of one profile field; status is detected / unverified / unavailable."""
    f = (profile or {}).get(name)
    if not isinstance(f, dict):
        return None, "unavailable"
    return _text(f.get("value")), f.get("status") or "unavailable"


def _size(gb: Optional[float]) -> Optional[str]:
    if not gb:
        return None
    return f"{gb / 1000:.0f} TB" if gb >= 1000 else f"{gb:.0f} GB"


def hardware_rows(hw: Optional[dict]) -> dict:
    """Rows from the PC's parts (app/environment/hardware.py) for each card: {card title: [(row, text, status)]}.
    Owner 2026-12-08: This PC gives full, useful facts about the PC. Only what was read; nothing guessed."""
    hw = hw if isinstance(hw, dict) else {}
    out = {}
    dev = hw.get("device") or {}
    if dev:
        name = " ".join(x for x in (dev.get("maker"), dev.get("model")) if x) or None
        if name and dev.get("placeholder"):
            name = f"read as \"{name}\" (no real name from the maker)"
        out["Device"] = [r for r in (("Maker and model", name, DETECTED), ("Kind", dev.get("kind"), DETECTED),
                                     ("Board", " ".join(x for x in (dev.get("board_maker"), dev.get("board"))
                                                        if x) or None, DETECTED),
                                     ("BIOS", dev.get("bios"), DETECTED)) if r[1]]
    gpus = [g for g in hw.get("gpus") or [] if g.get("vendor_id") or g.get("vram_mb")]    # not a remote display
    rows = []
    for n, g in enumerate(sorted(gpus, key=lambda g: -(g.get("vram_mb") or 0)), 1):
        bits = [g.get("name")]
        if g.get("vram_mb"):
            bits.append(f"{g['vram_mb'] / 1024:.0f} GB")
        if g.get("driver"):
            bits.append(f"driver {g['driver']}")
        if g.get("power_limit_w"):
            bits.append(f"power limit {g['power_limit_w']:.0f} W"
                        + (f" (default {g['power_default_w']:.0f} W)" if g.get("power_default_w") else ""))
        rows.append((f"Card {n}" if len(gpus) > 1 else "Card", " · ".join(b for b in bits if b), DETECTED))
    if rows:
        out["Graphics"] = rows
    mods = (hw.get("ram") or {}).get("modules") or []
    if mods:
        groups = {}
        for m in mods:
            key = (m.get("size_gb"), m.get("configured_mts") or m.get("speed_mts"), m.get("part"))
            groups[key] = groups.get(key, 0) + 1
        out["Memory"] = [("Modules", " · ".join(x for x in (f"{k} × {_size(size)}" if size else f"{k} modules",
                                                            f"{mts} MT/s" if mts else None, part) if x), DETECTED)
                         for (size, mts, part), k in groups.items()]
    drives = []
    for n, d in enumerate(hw.get("drives") or [], 1):
        bits = [d.get("model"), d.get("bus"), _size(d.get("size_gb")),
                "holds the app's data (drive tests run here)" if d.get("holds_app_data") else None]
        drives.append((f"Drive {n}", " · ".join(b for b in bits if b), DETECTED))
    if drives:
        out["Drives"] = drives
    return out


def spec_cards(system_info: dict, profile: Optional[dict]) -> List[Tuple[str, List[Tuple[str, Optional[str], str]]]]:
    """The cards as data: [(card title, [(row title, text or None, status)])]. Pure, for tests."""
    si = system_info or {}
    hw = (profile or {}).get("hardware") if isinstance(profile, dict) else None
    extra = hardware_rows(hw)
    hw_cpu = (hw or {}).get("cpu") or {}

    def pick(name: str, fallback: Any) -> Tuple[Optional[str], str]:
        text, status = _field(profile, name)
        if text is None and _text(fallback) is not None:
            return _text(fallback), UNVERIFIED if profile else DETECTED
        return text, status

    cpu = pick("cpu", si.get("cpu_brand"))
    cores = si.get("core_count") or hw_cpu.get("cores")
    threads = si.get("thread_count") or hw_cpu.get("threads")
    ram = pick("ram_gb", si.get("ram_size_gb"))
    gpu = pick("gpu", si.get("gpu_name"))
    os_name = pick("os_name", si.get("operating_system"))
    version, build = _field(profile, "os_version"), _field(profile, "os_build")
    native, app_arch = _field(profile, "native_arch"), _field(profile, "process_arch")
    emulated = _field(profile, "x64_emulated")
    arch_rows = [("Architecture", *native)]
    if app_arch[0] and native[0] and app_arch[0] != native[0]:
        arch_rows.append(("This app runs as", f"{app_arch[0]} (emulated)", app_arch[1]))
    if emulated[0] is not None:
        arch_rows.append(("x64 programs run emulated", *emulated))
    cards = [
        ("Device", extra.get("Device", [])),
        ("Processor", [("CPU", *cpu),
                       ("Cores / threads", f"{cores} / {threads}" if cores and threads else None,
                        DETECTED if cores and threads else "unavailable")]),
        ("Graphics", [("GPU", *gpu)] + extra.get("Graphics", []) + [
                      ("DirectX", *_field(profile, "directx")), ("Vulkan", *_field(profile, "vulkan")),
                      ("OpenGL", *_field(profile, "opengl"))]),
        ("Memory", [("RAM (GB)", *ram)] + extra.get("Memory", [])),
        ("Drives", extra.get("Drives", [])),
        ("Operating system", [("OS", *os_name), ("Version", *version), ("Build", *build),
                              ("Virtual machine", *_field(profile, "is_virtual_machine"))]),
        ("Platform", arch_rows),
    ]
    return [(title, rows) for title, rows in cards if rows]


def specs_text(cards) -> str:
    """Plain text for the clipboard (the computer name is never part of the specs)."""
    lines = []
    for title, rows in cards:
        lines.append(title)
        for name, text, status in rows:
            mark = " (not certain)" if status == UNVERIFIED and text else ""
            lines.append(f"  {name}: {text or NOT_AVAILABLE}{mark}")
    return "\n".join(lines)


# the live tiles: (label, reading keys tried in order, unit shown, "of" key or note)
LIVE = (("CPU load", ("cpu_load",), "%", None), ("CPU temperature", ("cpu_temperature_hottest",), "°C", None),
        ("CPU clock", ("cpu_core_clock_avg", "cpu_clock_avg"), "GHz", None),
        ("CPU power", ("cpu_package_power",), "W", None),
        ("GPU load", ("gpu0_load",), "%", None), ("GPU temperature", ("gpu0_temperature",), "°C", None),
        ("GPU power", ("gpu0_power",), "W", None), ("VRAM in use", ("gpu0_vram_used",), "GB", "gpu0_vram_total"),
        ("RAM in use", ("ram_used_gib",), "GB", "ram_total_gib"),
        ("Drive temperature", ("drive_temperature",), "°C", None),
        ("Other programs", ("cpu_other",), "%", "of the CPU"), ("Whole PC", ("plug_power",), "W", "smart plug"))


def live_texts(reading: dict) -> List[Tuple[str, str, str]]:
    """[(label, value, note)] of the live tiles from one sample {key: (value, unit)}; "—" when not read here."""
    out = []
    for label, keys, unit, extra in LIVE:
        key = next((k for k in keys if k in reading), None)
        if key is None:
            out.append((label, "—", "not read on this PC"))
            continue
        value, read_unit = reading[key]
        if read_unit == "MHz":
            value /= 1000
        digits = 2 if unit == "GHz" else 1 if unit == "GB" else 0
        note = ""
        if extra and extra in reading:
            note = f"of {reading[extra][0]:.1f} {unit}"
        elif extra and not extra.startswith(("gpu0", "ram")):
            note = extra
        out.append((label, f"{value:.{digits}f} {unit}", note))
    return out


def last_run(db) -> Optional[Tuple[str, int]]:
    """(when, how many tests) of this PC's newest session that has results, or None."""
    try:
        cur = db._get_connection().cursor()
        cur.execute("SELECT s.created_at, COUNT(DISTINCT r.benchmark_name) FROM sessions s "
                    "JOIN results r ON r.session_id = s.id WHERE COALESCE(s.is_test, 0) = 0 "
                    "GROUP BY s.id ORDER BY s.id DESC LIMIT 1")
        row = cur.fetchone()
        return (str(row[0])[:16], int(row[1])) if row else None
    except Exception:                               # no database (or not one of ours): no last run shown
        return None


def _card(title: str):
    card = QFrame()
    card.setFrameShape(QFrame.StyledPanel)
    box = QVBoxLayout(card)
    head = QLabel(title.upper())
    head.setStyleSheet("color: palette(placeholder-text); font-weight: bold; letter-spacing: 1px;")
    box.addWidget(head)
    return card, box


class ThisPcPage(QWidget):
    """Owner 2026-12-08 (plan 4.3): calm, no colours; the PC's full facts at the left, what it reads now (every
    second, paused while tests run), the smart plug and the last run at the right."""
    choose_tests = Signal()
    runs_requested = Signal()
    report_requested = Signal()

    def __init__(self, system_info: dict, parent=None, sampler_factory=None, busy=None):
        super().__init__(parent)
        self.system_info = system_info or {}
        self.profile: Optional[dict] = None
        self.value_labels: Dict[Tuple[str, str], QLabel] = {}
        self.sampler_factory = sampler_factory
        self.busy = busy or (lambda: False)
        self.sampler = None

        layout = QVBoxLayout(self)
        head = QLabel("This PC")
        font = QFont()
        font.setPointSize(16)
        font.setBold(True)
        head.setFont(font)
        layout.addWidget(head)
        self.note = QLabel("Reading the system... values marked \"not certain\" could not be confirmed.")
        self.note.setStyleSheet("color: palette(placeholder-text);")
        layout.addWidget(self.note)

        cols = QHBoxLayout()
        hw_card, hw_box = _card("Hardware")
        self.grid = QGridLayout()
        self.grid.setColumnStretch(1, 1)
        self.grid.setVerticalSpacing(4)
        hw_box.addLayout(self.grid)
        hw_box.addStretch(1)
        copy_row = QHBoxLayout()
        self.copy_btn = QPushButton("Copy specs")
        self.copy_btn.clicked.connect(self.copy_specs)
        copy_row.addWidget(self.copy_btn)
        copy_row.addStretch(1)
        hw_box.addLayout(copy_row)
        cols.addWidget(hw_card, 3)

        right = QVBoxLayout()
        now_card, now_box = _card("Now · read every second")
        self.live_grid = QGridLayout()
        self.live_labels: Dict[str, QLabel] = {}
        for i, (label, *_rest) in enumerate(LIVE):
            tile = QFrame()
            tile.setFrameShape(QFrame.StyledPanel)
            t = QVBoxLayout(tile)
            name = QLabel(label)
            name.setStyleSheet("color: palette(placeholder-text);")
            value = QLabel("—")
            value.setStyleSheet("font-size: 18px; font-family: 'IBM Plex Mono', Consolas, monospace;")
            t.addWidget(name)
            t.addWidget(value)
            self.live_labels[label] = value
            self.live_grid.addWidget(tile, i // 3, i % 3)
        now_box.addLayout(self.live_grid)
        self.live_note = QLabel("")
        self.live_note.setStyleSheet("color: palette(placeholder-text);")
        now_box.addWidget(self.live_note)
        plug_row = QHBoxLayout()
        plug_row.addWidget(QLabel("Whole PC power from a smart plug, through Home Assistant"), 1)
        self.plug_btn = QPushButton("Smart plug...")
        self.plug_btn.setToolTip("Read this PC's power from a smart plug through Home Assistant, with every test.")
        self.plug_btn.clicked.connect(self.choose_plug)
        plug_row.addWidget(self.plug_btn)
        now_box.addLayout(plug_row)
        right.addWidget(now_card)

        run_card, run_box = _card("Last run")
        self.last_label = QLabel("No run on this PC yet.")
        run_box.addWidget(self.last_label)
        run_row = QHBoxLayout()
        self.report_btn = QPushButton("Open reports")
        self.report_btn.clicked.connect(self.ask_report)
        self.runs_btn = QPushButton("All my runs")
        self.runs_btn.clicked.connect(self.ask_runs)
        run_row.addWidget(self.report_btn)
        run_row.addWidget(self.runs_btn)
        run_row.addStretch(1)
        run_box.addLayout(run_row)
        right.addWidget(run_card)
        tests_row = QHBoxLayout()
        self.tests_btn = QPushButton("Choose tests  →")
        self.tests_btn.setMinimumHeight(40)
        self.tests_btn.setStyleSheet("QPushButton { font-size: 14px; font-weight: bold; padding: 6px 24px; }")
        self.tests_btn.clicked.connect(self.ask_tests)
        tests_row.addWidget(self.tests_btn)
        tests_row.addStretch(1)
        right.addLayout(tests_row)
        right.addStretch(1)
        cols.addLayout(right, 2)
        layout.addLayout(cols, 1)

        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.tick)
        self.refresh()

    # buttons call methods, never a signal's emit directly (that crashed Python on exit, see about_page.py)
    def ask_tests(self):
        self.choose_tests.emit()

    def ask_report(self):
        self.report_requested.emit()

    def ask_runs(self):
        self.runs_requested.emit()

    def set_profile(self, profile: Optional[dict]):
        self.profile = profile
        self.note.setText("Values marked \"not certain\" could not be confirmed; hover a value for details.")
        self.refresh()

    def set_last_run(self, run: Optional[Tuple[str, int]]):
        if run:
            when, tests = run
            self.last_label.setText(f"{tests} test{'s' if tests != 1 else ''} · {when}")

    def cards(self):
        return spec_cards(self.system_info, self.profile)

    def refresh(self):
        while self.grid.count():
            item = self.grid.takeAt(0)
            if item.widget():
                item.widget().hide()            # not drawn under the new rows until it is deleted
                item.widget().deleteLater()
        self.value_labels.clear()
        row = 0
        for title, rows in self.cards():
            t = QLabel(title)
            t.setStyleSheet("font-weight: bold; padding-top: 6px;")
            self.grid.addWidget(t, row, 0, 1, 2)
            row += 1
            for name, text, status in rows:
                value = QLabel(f"{name}: {text or NOT_AVAILABLE}" + ("  (not certain)" if status == UNVERIFIED
                                                                      and text else ""))
                value.setWordWrap(True)
                value.setTextInteractionFlags(Qt.TextSelectableByMouse)
                if not (status == DETECTED and text):       # no colours (owner): grey, not orange
                    value.setStyleSheet("color: palette(placeholder-text);")
                f = (self.profile or {}).get({"CPU": "cpu", "GPU": "gpu"}.get(name, ""))
                if isinstance(f, dict) and f.get("source"):
                    value.setToolTip(f"source: {f['source']}")
                self.value_labels[(title, name)] = value
                self.grid.addWidget(value, row, 0, 1, 2)
                row += 1

    # ---- live readings: only while this screen shows and no test runs ------------------------------------------
    def showEvent(self, event):
        super().showEvent(event)
        self.timer.start()
        self.tick()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.timer.stop()
        self.stop_live()

    def stop_live(self):
        if self.sampler is not None:
            self.sampler.stop(timeout=0)        # its thread ends by itself after the read it is in
            self.sampler = None

    def tick(self):
        if self.busy():
            self.stop_live()                    # never an extra reader while a test runs
            self.live_note.setText("Paused while tests run.")
            return
        if self.sampler is None:
            factory = self.sampler_factory
            if factory is None:
                from app.telemetry.sources import new_sampler as factory
            try:
                self.sampler = factory(1.0).start()
            except Exception as e:
                self.live_note.setText(f"Not read: {e}")
                return
            self.live_note.setText("")
        samples = self.sampler.result.samples
        if samples:
            reading = samples[-1][1]
            del samples[:-1]                    # only the newest is shown: the list never grows
            for label, value, note in live_texts(reading):
                self.live_labels[label].setText(value)
                self.live_labels[label].setToolTip(note)

    def choose_plug(self) -> None:
        from app.paths import get_data_dir
        from app.ui.plug_dialog import PlugDialog
        PlugDialog(get_data_dir(), self).exec()

    def copy_specs(self) -> str:
        text = specs_text(self.cards())
        QGuiApplication.clipboard().setText(text)
        return text
