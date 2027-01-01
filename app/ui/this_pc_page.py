"""This PC: the first screen. The PC's specs as cards; values come from the environment profile
(detected / not certain / not available) and, until it is ready, from the quick system summary."""

import threading
from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea,
                               QSizePolicy, QVBoxLayout, QWidget)

from app.environment.profile import DETECTED, UNVERIFIED
from app.telemetry import gpu_sleep
from app.telemetry.sources import LHM_NO_CPU
from app.ui import look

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


def opencl_text() -> Optional[str]:
    """Linux: which OpenCL driver the tests use and why (app/pro/opencl.py); None elsewhere."""
    import sys
    if not sys.platform.startswith("linux"):
        return None
    try:
        from app.pro import opencl
        p = opencl.plan()
    except Exception:                   # a row must never stop the page
        return None
    if p.driver == "system":
        return None
    name = opencl.NAMES[p.driver]
    where = " in the app's distrobox" if p.prefix else ""
    missing = "; not installed yet: the Install button of an OpenCL test installs it" if p.blocked else ""
    if p.driver == "nvidia" and p.blocked:
        missing = "; " + p.blocked.split(" driver is ", 1)[1]       # installable, or why not
    why = f" ({p.why})" if p.why else ""
    return f"{name}{where}{why}{missing}"


def hardware_rows(hw: Optional[dict], opencl_text: Optional[str] = None) -> dict:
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
            gb = g["vram_mb"] / 1024
            bits.append(f"{gb:.0f} GB" if gb >= 1 else f"{gb:.1f} GB")       # 512 MB was "0 GB"
        if g.get("driver"):
            bits.append(f"driver {g['driver']}")
        if g.get("power_limit_w"):
            bits.append(f"power limit {g['power_limit_w']:.0f} W"
                        + (f" (default {g['power_default_w']:.0f} W)" if g.get("power_default_w") else ""))
        rows.append((f"Card {n}" if len(gpus) > 1 else "Card", " · ".join(b for b in bits if b), DETECTED))
    if rows and opencl_text:
        rows.append(("OpenCL", opencl_text, DETECTED))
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
    extra = hardware_rows(hw, opencl_text())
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
    ram = (f"{ram[0]} GB" if ram[0] else None, ram[1])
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
        # the cards' own rows name them: then the short GPU list is not repeated
        ("Graphics", (extra.get("Graphics") or [("GPU", *gpu)]) + [
                      ("DirectX", *_field(profile, "directx")), ("Vulkan", *_field(profile, "vulkan")),
                      ("OpenGL", *_field(profile, "opengl"))]),
        ("Memory", [("Installed", *ram)] + extra.get("Memory", [])),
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
        ("GPU power", ("gpu0_power",), "W", None), ("VRAM in use", ("gpu0_vram_used", "gpumem0_dedicated"), "GB", "gpu0_vram_total"),
        ("RAM in use", ("ram_used_gib",), "GB", "ram_total_gib"),
        ("Drive temperature", ("drive_temperature",), "°C", None),
        ("Other programs", ("cpu_other",), "%", "of the CPU"),
        ("Whole PC", ("plug_power", "board_power"), "W", "smart plug"))


WINDOWS_ARM = "Windows counters"        # app/telemetry/windows_arm.py
LHM_TILES = ("CPU temperature", "CPU clock", "CPU power", "Drive temperature")   # Windows: from LibreHardwareMonitor


WHOLE_CHIP = "whole chip, with the GPU"
WITH_PASSWORD = "read during tests, with the password"      # Linux: the kernel keeps these counters for root


def missing_notes(result) -> Dict[str, str]:
    """Why a tile has no value, from the sampler's sources: {label: note}."""
    notes = {}
    lhm = str(result.available.get("LibreHardwareMonitor", ""))
    if "LibreHardwareMonitor" in result.unavailable:
        notes.update({label: "sensors off" for label in LHM_TILES})
    elif LHM_NO_CPU in lhm:                              # its driver is missing: it reads the drives only
        notes.update({label: "sensors off" for label in LHM_TILES if label != "Drive temperature"})
    if WINDOWS_ARM in result.available:
        notes.update({"CPU power": "no sensor for it", "GPU power": "no sensor for it", "VRAM in use": "uses the RAM",
                      "CPU temperature": "sensor not known yet", "GPU temperature": "sensor not known yet"})
    if not any("smart plug" in name for name in (*result.available, *result.unavailable)):
        notes["Whole PC"] = "no smart plug set up"
    if "NVMe drives" in result.unavailable:
        notes["Drive temperature"] = "this drive reports none"
    if "root only" in str(result.unavailable.get("RAPL", "")):
        notes["CPU power"] = WITH_PASSWORD
    intel = str(result.available.get("Intel graphics", ""))
    if "in the processor" in intel:                     # one chip: no sensor and no memory of its own (GMKtec, 2026-12-24)
        notes.update({"GPU temperature": "same chip as the CPU", "VRAM in use": "uses the RAM"})
    if "needs the password" in intel:
        notes["GPU power"] = WITH_PASSWORD
    pi = result.available.get("Raspberry Pi")           # one chip, one sensor, no memory of its own (2026-12-23)
    if pi:
        notes.update({"GPU temperature": "same chip as the CPU", "VRAM in use": "uses the RAM"})
        if "power" in pi:
            notes.update({"CPU power": WHOLE_CHIP, "GPU power": "in the CPU power"})
    asleep = getattr(result, "left_out", {}).get("gpu0_power")      # a laptop's second graphics card, switched off
    if asleep:
        notes.update({label: asleep for label in ("GPU temperature", "GPU power", "VRAM in use")})
    return notes


def live_texts(reading: dict, missing: Optional[Dict[str, str]] = None) -> List[Tuple[str, str, str]]:
    """[(label, value, note)] of the live tiles from one sample {key: (value, unit)}; "—" when not read here."""
    out = []
    for label, keys, unit, extra in LIVE:
        key = next((k for k in keys if k in reading), None)
        if key is None or (missing or {}).get(label) == gpu_sleep.NOTE:     # then a value is another GPU's
            out.append((label, "—", (missing or {}).get(label, "not read on this PC")))
            continue
        value, read_unit = reading[key]
        if read_unit == "MHz":
            value /= 1000
        digits = 2 if unit == "GHz" else 1 if unit == "GB" else 0
        note = ""
        total = extra if extra in reading or key == "gpu0_vram_used" else f"{key}_total"   # gpumem0_dedicated_total
        if extra and total in reading:
            note = f"of {reading[total][0]:.1f} {unit}"
        elif extra and not extra.startswith(("gpu0", "ram")):
            note = extra
        if key == "board_power":
            note = "the board's own meter"
        if (missing or {}).get(label) == WHOLE_CHIP:
            note = WHOLE_CHIP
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
    from app.ui import look
    card = look.mark(QFrame(), "card")              # the approved look (plan 4.3): the same greys as every screen
    box = QVBoxLayout(card)
    box.setContentsMargins(16, 12, 16, 12)
    head = look.mark(QLabel(title.upper()), "h2")
    box.addWidget(head)
    return card, box


GREY = "color: palette(placeholder-text);"


class ThisPcPage(QWidget):
    """Owner 2026-12-08 (plan 4.3): calm, no colours. Two equal halves: the PC's full facts at the left, what it
    reads now (every second, paused while tests run) at the right; under both one bar with the last run, the
    reports and Start Testing."""
    choose_tests = Signal()
    runs_requested = Signal()
    report_requested = Signal()
    live_started = Signal(object, str)          # the sampler, and why it could not start

    def __init__(self, system_info: dict, parent=None, sampler_factory=None, busy=None, in_background=None):
        super().__init__(parent)
        self.system_info = system_info or {}
        self.profile: Optional[dict] = None
        self.value_labels: Dict[Tuple[str, str], QLabel] = {}
        self.sampler_factory = sampler_factory
        self.busy = busy or (lambda: False)
        self.sampler = None
        # its start asks each source once: 2 s for LibreHardwareMonitor when it is off, and the window stood still each
        # time this screen opened (owner 2026-12-29)
        self.starting = None
        self.in_background = in_background or (lambda fn: threading.Thread(target=fn, name="live-start",
                                                                           daemon=True).start())
        self.live_started.connect(self._live_started)
        self.lhm = None

        from app.ui import look
        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        title_row = QHBoxLayout()
        title_row.addWidget(look.mark(QLabel("This PC"), "h1"))
        title_row.addSpacing(10)
        self.note = look.mark(QLabel("Reading the system... values marked \"not certain\" could not be confirmed."),
                              "sub")
        title_row.addWidget(self.note, 1)
        layout.addLayout(title_row)

        cols = QHBoxLayout()
        hw_card, hw_box = _card("Hardware")
        self.copy_btn = QPushButton("Copy specs")
        self.copy_btn.clicked.connect(self.copy_specs)
        hw_box.itemAt(0).widget().setParent(None)           # the title goes in one row with Copy specs
        hw_head = QHBoxLayout()
        title = look.mark(QLabel("HARDWARE"), "h2")
        hw_head.addWidget(title, 1)
        hw_head.addWidget(self.copy_btn)
        hw_box.addLayout(hw_head)
        inner = QWidget()
        sides = QHBoxLayout(inner)                          # two columns of parts, each its own rows
        sides.setContentsMargins(0, 0, 6, 0)
        sides.setSpacing(28)
        self.grids = []
        for _ in range(2):
            g = QGridLayout()
            g.setColumnStretch(1, 1)
            g.setHorizontalSpacing(16)
            g.setVerticalSpacing(5)
            sides.addLayout(g, 1)
            self.grids.append(g)
        scroll = QScrollArea()                              # scrolls only on a small window
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        scroll.setWidget(inner)
        hw_box.addWidget(scroll, 1)
        cols.addWidget(hw_card, 2)                          # owner: the parts take two thirds, no scrolling

        now_card, now_box = _card("Now · read every second")
        self.live_grid = QGridLayout()
        self.live_labels: Dict[str, QLabel] = {}
        self.live_notes: Dict[str, QLabel] = {}
        for i, (label, *_rest) in enumerate(LIVE):
            tile = look.mark(QFrame(), "tile")
            tile.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)   # tiles grow with the half
            t = QVBoxLayout(tile)
            name = QLabel(label)
            look.mark(name, "sub")
            value = QLabel("—")
            value.setStyleSheet("font-size: 18px; font-family: 'IBM Plex Mono', Consolas, monospace;")
            note = QLabel("")
            look.mark(note, "sub")
            note.setWordWrap(True)
            t.addWidget(name)
            t.addStretch(1)
            t.addWidget(value)
            t.addWidget(note)
            self.live_labels[label] = value
            self.live_notes[label] = note
            self.live_grid.addWidget(tile, i // 3, i % 3)
        for r in range((len(LIVE) + 2) // 3):
            self.live_grid.setRowStretch(r, 1)
        now_box.addLayout(self.live_grid, 1)
        self.live_note = QLabel("")
        look.mark(self.live_note, "sub")
        self.live_note.setWordWrap(True)
        now_box.addWidget(self.live_note)
        plug_row = QHBoxLayout()
        self.sensors_btn = QPushButton("Check device...")
        self.sensors_btn.setToolTip("Start LibreHardwareMonitor for CPU temperature, clock and power and the "
                                    "drive temperature (asks first; Windows asks for administrator rights).")
        self.sensors_btn.clicked.connect(self.start_sensors)
        self.sensors_btn.hide()
        plug_row.addWidget(self.sensors_btn)
        self.power_btn = QPushButton("Read power...")
        self.power_btn.setToolTip("Asks for your password once, then shows the CPU's and the built-in graphics' power "
                                  "until the app closes.\nLinux lets only root read them. Tests then do not ask again.")
        self.power_btn.clicked.connect(self.read_power)
        self.power_btn.hide()
        plug_row.addWidget(self.power_btn)
        plug_row.addStretch(1)
        self.plug_btn = QPushButton("Plug and room...")
        self.plug_btn.setToolTip("Read this PC's power from a smart plug and the room's temperature, through Home "
                                 "Assistant, with every test.")
        self.plug_btn.clicked.connect(self.choose_plug)
        plug_row.addWidget(self.plug_btn)
        now_box.addLayout(plug_row)
        cols.addWidget(now_card, 1)
        layout.addLayout(cols, 1)

        bar = look.mark(QFrame(), "bar")       # the bar of every screen, as on Games (owner 2026-12-08)
        bar_row = QHBoxLayout(bar)
        bar_row.setContentsMargins(16, 10, 14, 10)
        last_head = look.mark(QLabel("LAST RUN"), "h2")
        bar_row.addWidget(last_head)
        self.last_label = QLabel("No run on this PC yet.")
        bar_row.addWidget(self.last_label)
        self.report_btn = QPushButton("Open reports")
        self.report_btn.clicked.connect(self.ask_report)
        self.runs_btn = QPushButton("All my runs")
        self.runs_btn.clicked.connect(self.ask_runs)
        bar_row.addSpacing(12)
        bar_row.addWidget(self.report_btn)
        bar_row.addWidget(self.runs_btn)
        bar_row.addStretch(1)
        self.tests_btn = QPushButton("Start Testing  →")
        look.mark(self.tests_btn, "amber")                  # amber, as the Run button of the other screens
        self.tests_btn.clicked.connect(self.ask_tests)
        bar_row.addWidget(self.tests_btn)
        layout.addWidget(bar)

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
            self.last_label.setText(f"{tests} test{'s' if tests != 1 else ''} · {when.replace('T', ' ')}")

    def cards(self):
        return spec_cards(self.system_info, self.profile)

    def refresh(self):
        for grid in self.grids:
            while grid.count():
                item = grid.takeAt(0)
                if item.widget():
                    item.widget().hide()        # not drawn under the new rows until it is deleted
                    item.widget().deleteLater()
            for r in range(grid.rowCount()):
                grid.setRowStretch(r, 0)        # the last refresh's stretch row
        self.value_labels.clear()
        cards = [(t, [r for r in rows if r[1]]) for t, rows in self.cards()]   # only what was read; Copy specs
        cards = [(t, rows) for t, rows in cards if rows]                         # still lists the rest
        half, done, split = sum(len(r) + 1 for _, r in cards) / 2, 0, len(cards)
        for n, (_, rows) in enumerate(cards):     # the first parts fill the left column up to about half
            if done and done + (len(rows) + 1) / 2 > half:
                split = n
                break
            done += len(rows) + 1
        for grid, part in zip(self.grids, (cards[:split], cards[split:])):
            grid.setRowStretch(self._fill(grid, part), 1)

    def _fill(self, grid, cards) -> int:
        row = 0
        for title, rows in cards:
            if row:
                line = QFrame()
                line.setFixedHeight(1)
                line.setProperty("look", "line")
                grid.addWidget(line, row, 0, 1, 2)
                row += 1
            t = QLabel(title)
            t.setStyleSheet("font-weight: bold;")
            grid.addWidget(t, row, 0, 1, 2)
            row += 1
            for name, text, status in rows:
                key = QLabel(name)
                look.mark(key, "sub")
                key.setAlignment(Qt.AlignLeft | Qt.AlignTop)
                value = QLabel(text + ("  (not certain)" if status == UNVERIFIED else ""))
                value.setWordWrap(True)
                value.setTextInteractionFlags(Qt.TextSelectableByMouse)
                if status != DETECTED:              # no colours (owner): grey, not orange
                    look.mark(value, "sub")
                f = (self.profile or {}).get({"CPU": "cpu", "GPU": "gpu"}.get(name, ""))
                if isinstance(f, dict) and f.get("source"):
                    value.setToolTip(f"source: {f['source']}")
                self.value_labels[(title, name)] = value
                grid.addWidget(key, row, 0)
                grid.addWidget(value, row, 1)
                row += 1
        return row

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
        for sampler in (self.sampler, self.starting):
            if sampler is not None:
                sampler.stop(timeout=0)         # its thread ends by itself after the read it is in
        self.sampler = self.starting = None

    def start_live(self):
        factory = self.sampler_factory
        if factory is None:
            from app.telemetry.sources import new_sampler as factory
        try:
            sampler = self.starting = factory(1.0)
        except Exception as e:
            self.live_note.setText(f"Not read: {e}")
            return

        def work():
            why = ""
            try:
                sampler.start()
            except Exception as e:
                why = str(e) or type(e).__name__
            try:
                self.live_started.emit(sampler, why)
            except RuntimeError:                # the window was closed meanwhile
                sampler.stop(timeout=0)
        self.in_background(work)

    def _live_started(self, sampler, why: str):
        if sampler is not self.starting:        # stopped meanwhile
            sampler.stop(timeout=0)
            return
        self.starting = None
        if why:
            self.live_note.setText(f"Not read: {why}")
            return
        self.sampler = sampler
        unavailable = getattr(sampler.result, "unavailable", {})
        read = getattr(sampler.result, "available", {})
        arm = WINDOWS_ARM in read
        off = "LibreHardwareMonitor" in unavailable
        no_cpu = not arm and LHM_NO_CPU in str(read.get("LibreHardwareMonitor", ""))
        self.live_note.setText(("The drive temperature comes" if arm else
                                "CPU temperature, clock and power and the drive temperature come") +
                               " from LibreHardwareMonitor, which is not running: Check device starts it."
                               if off else "LibreHardwareMonitor gives no CPU temperature, clock or power: its "
                               "driver may be missing." if no_cpu else "")
        self.sensors_btn.setVisible((off or no_cpu)
                                    and not (self.lhm and (self.lhm.busy() or self.lhm.declined)))
        self.power_btn.setVisible("root only" in str(unavailable.get("RAPL", "")))

    def tick(self):
        if self.busy():
            self.stop_live()                    # never an extra reader while a test runs
            self.live_note.setText("Paused while tests run.")
            self.sensors_btn.hide()
            self.power_btn.hide()
            return
        if self.sampler is None and self.starting is None:
            self.start_live()
        if self.sampler is None:
            return                              # still starting: the next second looks again
        samples = self.sampler.result.samples
        if samples:
            reading = samples[-1][1]
            del samples[:-1]                    # only the newest is shown: the list never grows
            result = self.sampler.result
            missing = missing_notes(result) if hasattr(result, "unavailable") else {}
            for label, value, note in live_texts(reading, missing):
                self.live_labels[label].setText(value)
                self.live_notes[label].setText(note)

    def start_sensors(self):
        """The same LibreHardwareMonitor check a run makes (asks, then starts it through UAC); then read again."""
        from app.ui.lhm_setup import LhmPreflight
        if self.lhm is None:
            self.lhm = LhmPreflight(self.live_note.setText, self)
        self.sensors_btn.hide()
        self.lhm.ensure(self.stop_live)         # the next tick starts a sampler that finds it

    def read_power(self):
        """Linux: one password, then the power counters are read here and by the runs until the app closes."""
        from app.telemetry import rapl_helper
        self.power_btn.setEnabled(False)
        self.live_note.setText("Waiting for your password...")
        try:
            why = rapl_helper.hold()
        finally:
            self.power_btn.setEnabled(True)
        self.live_note.setText(f"Power is not read: {why}." if why else "")
        if why is None:
            self.power_btn.hide()
            self.stop_live()                    # the next tick starts a sampler that reads it

    def choose_plug(self) -> None:
        from app.paths import get_data_dir
        from app.ui.plug_dialog import PlugDialog
        PlugDialog(get_data_dir(), self).exec()
        self.stop_live()                        # a plug just set up is read from the next second

    def copy_specs(self) -> str:
        text = specs_text(self.cards())
        QGuiApplication.clipboard().setText(text)
        return text
