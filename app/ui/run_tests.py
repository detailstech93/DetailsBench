"""Tests screen -> run: ask how many times (and, for games, a preset), run the automatic tests as one plan,
then open the report.

Automatic tests (tool specs, storage, AI, simulation scripts) run together in the automation runner.
Assisted and manual tests (Steam built-in benchmarks, library entries) keep their own flows: one of them
alone goes straight there; mixed with automatic tests they are listed to start after the plan.
"""

import dataclasses
import logging
import os
import re
import shutil
import subprocess
import sys
import webbrowser
from pathlib import Path
from collections import Counter
from typing import Callable, Dict, List, Optional, Tuple

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QFrame,
                               QGridLayout, QGroupBox, QHBoxLayout, QLabel, QMessageBox, QPushButton, QScrollArea, QSizePolicy,
                               QSpinBox, QVBoxLayout, QWidget)

from app import notify
from app.catalog import TestEntry
from app.environment import nvidia_app
from app.games import presets
from app.ui import line_progress
from app.ui.look import mark
from app.ui.tests_page import RunState, elapsed_text

logger = logging.getLogger(__name__)


@dataclasses.dataclass
class RunChoice:
    repetitions: int
    warmup_runs: int
    cooldown_seconds: int
    preset: Optional[presets.GamePreset] = None      # None: no game selected (or the dialog had no preset)
    stress_minutes: Optional[int] = None             # None: no stress test selected
    extra_runs: int = 0                              # extra runs allowed when the scores vary a lot
    game_presets: Optional[Dict[str, presets.GamePreset]] = None     # {app id: preset}; None: `preset` for all
    shutdown_after: bool = False                     # shut the computer down when the run ends (app/ui/shutdown_after.py)
    game_sets: Optional[Dict[str, List[presets.GamePreset]]] = None      # {app id: settings run one after another}


PRESET_KEY = "game_preset"          # settings.json: the last preset chosen on the Tests screen
GAME_PRESETS_KEY = "game_presets"   # settings.json: each game's own, {app id: preset} (owner 2026-12-15)
Offered = Dict[str, Tuple[Optional[dict], Optional[str]]]     # app_id -> (adapter choices, or None + why)


def game_of(entry: TestEntry) -> Optional[Tuple[str, str]]:
    """(Steam app id, name) of a game test (a Steam built-in benchmark or a game script), else None."""
    if entry.source == "steam" and isinstance(entry.ref, dict):
        app_id = entry.ref.get("app_id", entry.ref.get("appid"))
        return (str(app_id), entry.ref.get("name") or entry.name) if app_id is not None else None
    script = getattr(entry.ref, "script", None)
    if entry.source == "workload" and isinstance(script, dict) and script.get("steam_app") is not None:
        return str(script["steam_app"]), entry.name
    return None


def read_offered(games: List[Tuple[str, str]], data_dir) -> Offered:
    """What each game's settings allow (read now, so values the game was seen using are learned)."""
    from app.games.settings_file import adapter_for, read_for_dialog
    out: Offered = {}
    for app_id, _ in games:
        if adapter_for(app_id) is None:
            out[app_id] = (None, "the app cannot set this game's settings")
            continue
        try:
            out[app_id] = (read_for_dialog(app_id, data_dir)[0], None)
        except (OSError, ValueError) as e:
            out[app_id] = (None, str(e))
    return out


def save_preset(data_dir, games: List[Tuple[str, str]], preset: "presets.GamePreset", offered: Offered,
                per_game: Optional[Dict[str, "presets.GamePreset"]] = None) -> List[str]:
    """Store the preset and, per game, the settings it becomes (what every game benchmark then forces).
    per_game: a preset of its own for some games. Returns the lines that describe it."""
    from app.games.settings_file import SAVED_KEY
    from app.paths import load_settings, save_setting
    settings, _ = load_settings(data_dir)
    every = settings.get(SAVED_KEY)
    every = dict(every) if isinstance(every, dict) else {}
    lines = []
    for app_id, name in games:
        choices, problem = offered.get(app_id, (None, None))
        mine = (per_game or {}).get(app_id, preset)
        lines += presets.summary_lines(app_id, name, mine, choices, problem)
        if choices is not None:
            every[app_id] = presets.plan_preset(app_id, mine, choices)[0]
    save_setting(data_dir, SAVED_KEY, every)
    save_setting(data_dir, PRESET_KEY, preset.to_dict())
    if per_game:                        # each game remembers its own for the next time
        mine = settings.get(GAME_PRESETS_KEY)
        mine = dict(mine) if isinstance(mine, dict) else {}
        mine.update({a: p.to_dict() for a, p in per_game.items()})
        save_setting(data_dir, GAME_PRESETS_KEY, mine)
    return lines


def last_preset(data_dir) -> "presets.GamePreset":
    from app.paths import load_settings
    return presets.GamePreset.from_dict(load_settings(data_dir)[0].get(PRESET_KEY))


class PresetBox(QGroupBox):
    """The games' preset (owner, 2026-10-20): mode (raw / upscaling / upscaling + frame generation), the upscaler
    and frame generation this PC's card runs (the best one marked "recommended", the others not offered), quality,
    resolution and ray tracing; one preset for every game or one per game, with what each game will get. Each list
    holds only what the game has (owner, 2026-10-23: no DLSS row value for Far Cry 6; a setting the game lacks has
    no row); one preset for several games offers what any of them has."""

    KEYS = ("mode", "upscaler", "upscaler_mode", "frame_gen", "quality", "resolution", "ray_tracing")
    NAMES = {"mode": "Mode", "upscaler": "Upscaler", "upscaler_mode": "Upscaler mode", "frame_gen": "Frame generation", "quality": "Quality",
             "resolution": "Resolution", "ray_tracing": "Ray tracing"}

    # the Games screen's lists: short words (owner 2026-12-15: easy for anyone); the row is named Upscaling there
    SHORT = {("mode", "raw"): "Off", ("mode", "upscaling"): "On", ("mode", "upscaling_fg"): "On + frame generation",
             ("resolution", "1280x720"): "720p", ("resolution", "1920x1080"): "1080p",
             ("resolution", "2560x1440"): "1440p", ("resolution", "3840x2160"): "4K",
             ("resolution", "1280x800"): "1280x800 (Steam Deck)", ("resolution", "1600x900"): "900p",
             ("resolution", "1920x1200"): "1920x1200 (16:10)", ("resolution", "3440x1440"): "3440x1440 (ultrawide)"}
    # plus the special cases games are often run at: handhelds (Steam Deck), 900p, 16:10 and 21:9 ultrawide
    COMMON = ("1280x720", "1280x800", "1600x900", "1920x1080", "1920x1200", "2560x1440", "3440x1440", "3840x2160")

    def __init__(self, games: List[Tuple[str, str]], offered: Offered, initial: "presets.GamePreset",
                 gpu: str = "", parent=None, page: bool = False):
        super().__init__("" if page else "Game settings", parent)
        self.games, self.offered, self.gpu, self.page = games, offered, gpu, page
        from app.games import screen_modes
        self.screens = screen_modes.resolutions()    # None: unknown, every resolution offered
        self.main_screen = screen_modes.main_screen()    # its own size and the sizes it announces
        self.desktop = screen_modes.desktop_resolution()
        hint = screen_modes.bigger_hint(self.screens, screen_modes.native_size(), screen_modes.screen_adapter())
        self.per_game: Dict[str, presets.GamePreset] = {app_id: initial for app_id, _ in games}
        self.all_preset = initial
        self.sets: List[presets.GamePreset] = []     # a game card's settings to run one after another
        self.on_sets: Callable[[], None] = lambda: None
        grid = QGridLayout(self)
        grid.setColumnStretch(2, 1)
        grid.setHorizontalSpacing(14)
        rows = [0]

        def add(*widgets, span=False):
            """One row: a widget across the box, or (name, choice[, note])."""
            if span or len(widgets) == 1:
                grid.addWidget(widgets[0], rows[0], 0, 1, 3)
            else:
                for col, w in enumerate(widgets):
                    grid.addWidget(w, rows[0], col)
            rows[0] += 1

        def grey(text: str) -> QLabel:
            label = QLabel(text)
            label.setWordWrap(True)
            label.setProperty("look", "sub")
            label.setStyleSheet("" if page else "color: palette(placeholder-text);")
            return label

        if page:        # owner 2026-12-15: inside the game's own card on the Games screen, one game each
            self.setFlat(True)
            self.setStyleSheet("QGroupBox { border: none; margin: 0; padding: 0; }")
            grid.setContentsMargins(0, 4, 0, 0)
            grid.setVerticalSpacing(4)
            grid.setColumnStretch(1, 1)             # the lists fill the card
            grid.setColumnStretch(2, 0)             # no notes here: they took half of it and cut the choices
        self.same = QCheckBox("One preset for every game")
        self.same.setChecked(True)
        self.which = QComboBox()
        for app_id, name in games:
            self.which.addItem(name, app_id)
        self.same_note = grey("Every ticked game gets these values where it has them. Untick to give each game its "
                              "own.")
        self.same_note.setParent(self)      # not a window of its own when it is not laid out (one game)
        self.pills: List[QPushButton] = []
        self.pills_row = QWidget(self)
        pr = QHBoxLayout(self.pills_row)
        pr.setContentsMargins(0, 0, 0, 0)
        pr.addWidget(grey("Settings of"))
        for i, (_, name) in enumerate(games):
            pill = QPushButton(name)
            pill.setProperty("look", "pill")
            pill.setCheckable(True)
            pill.clicked.connect(lambda checked=False, n=i: self.which.setCurrentIndex(n))
            pill.setVisible(False)              # owner 2026-12-08: a click on the game's card picks it
            pr.addWidget(pill)
            self.pills.append(pill)
        self.which_name = QLabel("")
        pr.addWidget(self.which_name)
        pr.addStretch(1)
        if len(games) > 1:
            add(self.same)
            if page:
                add(self.same_note)
                add(self.pills_row)
            else:
                add(QLabel("Preset of:"), self.which)
        self.same.toggled.connect(self._target_changed)
        self.which.currentIndexChanged.connect(self._target_changed)
        self.combos: Dict[str, QComboBox] = {}
        self.rows: Dict[str, QLabel] = {}
        self.notes: Dict[str, QLabel] = {}
        self.bigger = QLabel(hint or "")             # owner 2026-12-02: 1440p / 4K on a smaller screen
        self.bigger.setWordWrap(True)
        self.bigger.setVisible(bool(hint))
        for key in self.KEYS:
            combo = QComboBox()
            combo.currentIndexChanged.connect(lambda _=0, k=key: self._changed(k))
            name = "Upscaling" if page and key == "mode" else self.NAMES[key]
            label = grey(name) if page else QLabel(name + ":")
            if page:
                label.setWordWrap(False)                # "Ray tracing" on one line
                label.setMinimumWidth(120)              # the lists start at one place in every card; a wide font gets more
                # owner 2026-12-15: a long choice must not widen the card (cards of one width, no side scrollbar)
                combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
                combo.setMinimumContentsLength(6)
                combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            add(label, combo)
            self.combos[key], self.rows[key] = combo, label
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        if page:                                    # the card holds only its lists
            self.bigger.setParent(self)
            self.bigger.setVisible(False)
            self.summary.setParent(self)
            self.summary.setVisible(False)
            self.missing_note = grey("")
            add(self.missing_note)
            # owner 2026-12-16: one game, several settings in a row: each one kept here is a run of its own
            self.add_set = QPushButton("+ Add these settings to the line")
            self.add_set.setProperty("look", "link")
            self.add_set.setToolTip("Keep these settings, change them and add again: Run then plays the game once "
                                    "with each, one after another, and compares them in the general report.")
            self.add_set.clicked.connect(self._add_set)
            add(self.add_set)
            self.sets_box = QWidget(self)
            self.sets_rows = QVBoxLayout(self.sets_box)
            self.sets_rows.setContentsMargins(0, 0, 0, 0)
            self.sets_rows.setSpacing(2)
            add(self.sets_box)
        else:
            add(self.bigger)
            if gpu:
                add(grey(f"Graphics card: {gpu}. Only what it can run and what the game has are offered."))
            add(self.summary)
            add(grey("Before each game starts, the app copies its settings, writes these values and checks them; "
                     "after the run it puts your own settings back. A value a game does not have is not set"
                     " (listed above), never guessed."))
        self._load(initial)
        self._target_changed()
        if page and len(games) == 1:
            self._show_sets()
        elif page:
            self.add_set.setVisible(False)

    # ---- what the card runs and the game has --------------------------------------------------------------
    def _one(self) -> bool:
        return self.same.isChecked() or len(self.games) <= 1

    def _allowed(self, choice: str, candidates: List[str]) -> Optional[List[str]]:
        """The candidates the shown game(s) have (any of them for one preset); None: none has the setting."""
        ids = [a for a, _ in self.games] if self._one() else [self.which.currentData()]
        if not [a for a in ids if a is not None]:
            return list(candidates)
        found = [presets.game_values(a, (self.offered.get(a) or (None, None))[0], choice, candidates)
                 for a in ids if a is not None]
        if all(f is None for f in found):
            return None
        have = {v for f in found if f for v in f}
        return presets.in_order(choice, [c for c in candidates if c in have])

    def _upscalers(self, with_frame_gen: bool) -> List[str]:
        out = presets.upscalers_for(self.gpu) if self.gpu else ["dlss", "fsr", "xess"]
        out = self._allowed("upscaler", out) or []
        return [u for u in out if not with_frame_gen or self._frame_gens(u)]

    def _frame_gens(self, upscaler: str) -> List[str]:
        if not self.gpu:
            out = ["x2", "x3", "x4"] if upscaler == "dlss" else ["x2"]
        else:
            out = presets.frame_gens_for(self.gpu, upscaler)
        return self._allowed("frame_gen", out) or []

    def _fill(self, key: str, pairs: List[Tuple[str, str]], value: str):
        combo = self.combos[key]
        combo.blockSignals(True)
        combo.clear()
        if self.page:       # owner 2026-12-15: no "Game's own" on the Games screen, ever
            pairs = [(d, t) for d, t in pairs if d != presets.KEEP]
        for data, text in pairs:
            combo.addItem(self.SHORT.get((key, data), text) if self.page else text, data)
        index = combo.findData(value)
        index = index if index >= 0 else combo.findData(presets.KEEP)     # a value this game lacks: its own
        if index < 0 and self.page and combo.count():   # nothing chosen yet: High, the screen's size, else the first
            index = {"quality": max(combo.findData("high"), 0), "resolution": combo.count() - 1}.get(key, 0)
        combo.setCurrentIndex(index if index >= 0 else 0)
        combo.blockSignals(False)

    def _load(self, p: "presets.GamePreset"):
        """Show a preset in the boxes (the lists follow the mode and the upscaler)."""
        # nothing chosen yet: Raw, the upscaler off (owner, 2026-11-20: "I must choose it for it to run")
        mode = presets.mode_of(p)
        self.loaded = p
        has_upscaler = self._allowed("upscaler", ["off"]) is not None
        modes = [m for m in presets.MODES if has_upscaler and (m == "raw" or self._upscalers(m == "upscaling_fg"))]
        self._fill("mode", [(presets.KEEP, "Keep the game's own")] +
                   [(m, presets.MODE_LABELS[m]) for m in modes], mode)
        mode = self.combos["mode"].currentData()
        ups = self._upscalers(mode == "upscaling_fg")
        best = presets.recommended_upscaler(self.gpu) if self.gpu else None
        best = best if best in ups else (ups[0] if ups else None)
        self._fill("upscaler", presets.choice_labels(ups, best), p.upscaler if p.upscaler in ups else best)
        modes_of = self._allowed("upscaler_mode", list(presets.UPSCALER_MODES[1:]))
        ids = [a for a, _ in self.games] if self._one() else [self.which.currentData()]
        with_it = {m for a in ids if a is not None for m in presets.modes_with(
            a, (self.offered.get(a) or (None, None))[0], self.combos["upscaler"].currentData())}
        modes_of = [m for m in modes_of or [] if m in with_it]      # each upscaler has its own
        self._fill("upscaler_mode", [(m, presets.LABELS[m]) for m in modes_of or []] +
                   [(presets.KEEP, "Keep the game's own")], p.upscaler_mode)
        gens = self._frame_gens(self.combos["upscaler"].currentData() or "")
        self._fill("frame_gen", presets.choice_labels(gens, "x2" if "x2" in gens else None),
                   p.frame_gen if p.frame_gen in gens else "x2")
        keep = [(presets.KEEP, "Keep the game's own")]
        quality = self._allowed("quality", list(presets.QUALITIES[1:]))
        self._fill("quality", [(q, self._own_word(q)) for q in quality or []] + keep, p.quality)
        res = presets.resolutions_offered([o for o, _ in self.offered.values() if o])
        from app.games import screen_modes
        from app.games.screen_modes import refusal
        # owner, 2026-10-29: 2560x1440 was offered on a 1080p screen and the run stayed at 1080p
        res = [r for r in res if refusal(r, self.screens) is None]
        # owner 2026-12-21: not a size the screen announces beyond its own (a KVM showed black at 1440p)
        res = [r for r in res if not screen_modes.beyond_screen(r, self.main_screen)]
        res = self._allowed("resolution", res[1:])
        ids = [a for a, _ in self.games] if self._one() else [self.which.currentData()]
        if len(ids) == 1 and self.desktop in (res or []) and mode == "upscaling_fg" and presets.desktop_only(
                ids[0], self.combos["upscaler"].currentData(), self.combos["frame_gen"].currentData()):
            res = [self.desktop]        # Olares One 2026-12-23: 1440p chosen on a 1080p desktop, every run refused
        if self.page and res:       # owner 2026-12-15: only the well-known sizes on the Games screen
            res = [r for r in res if r in self.COMMON] or res
        self._fill("resolution", [(r, presets.LABELS.get(r, r)) for r in res or []] + keep, p.resolution)
        rt = self._allowed("ray_tracing", list(presets.RAY_TRACING[1:]))
        self._fill("ray_tracing", [(v, presets.LABELS[v]) for v in rt or []] + keep, p.ray_tracing)
        for key, shown in (("mode", has_upscaler), ("upscaler", mode in ("upscaling", "upscaling_fg")),
                           ("upscaler_mode", mode in ("upscaling", "upscaling_fg") and bool(modes_of)),
                           ("frame_gen", mode == "upscaling_fg"), ("quality", quality is not None),
                           ("resolution", res is not None), ("ray_tracing", rt is not None)):
            self.combos[key].setVisible(shown)
            self.rows[key].setVisible(shown)
        self.hidden = {"mode": not has_upscaler, "ray_tracing": rt is None}
        if self.page:       # owner 2026-12-15: what the game has not, said once in grey instead of a list
            lacks = [n for n, h in (("upscaling", not has_upscaler), ("ray tracing", rt is None)) if h]
            self.missing_note.setText(f"No {' or '.join(lacks)} in this game" if lacks else "")
            self.missing_note.setVisible(bool(lacks))

    def _own_word(self, quality: str) -> str:
        """On a game's card, the game's own name for the level (BL3's Badass), else the app's (owner 2026-12-15)."""
        if self.page and len(self.games) == 1:
            app_id = self.games[0][0]
            return presets.quality_word(app_id, (self.offered.get(app_id) or (None, None))[0], quality)
        return presets.LABELS[quality]

    def _read(self) -> "presets.GamePreset":
        c = {k: self.combos[k].currentData() for k in self.KEYS}
        if c["mode"] == presets.KEEP:
            return self._kept(presets.GamePreset(resolution=c["resolution"], quality=c["quality"],
                                                 ray_tracing=c["ray_tracing"]))
        p = presets.game_preset(c["mode"], c["upscaler"] or "off", c["frame_gen"] or "off", c["quality"],
                                c["resolution"], c["ray_tracing"], c["upscaler_mode"] or presets.KEEP)
        if self._allowed("frame_gen", ["x2"]) is None:     # a game without frame generation: nothing to turn off
            p = dataclasses.replace(p, frame_gen=presets.KEEP)
        return self._kept(p)

    def _kept(self, p: "presets.GamePreset") -> "presets.GamePreset":
        """A row these games lack keeps the value chosen before (Fedora 2026-11-19: BL3 alone, which has no
        upscaler, saved "keep" over Raw, and Cyberpunk then ran with FSR 2)."""
        loaded = getattr(self, "loaded", None)
        if loaded is None:
            return p
        if self.page:       # owner 2026-12-17: one game's own card; a row it lacks asks nothing (BL3 was unticked
            keep = presets.KEEP     # for the FSR / ray tracing it kept from the shared settings, with no row to change)
            if self.hidden.get("mode"):
                p = dataclasses.replace(p, upscaler=keep, upscaler_mode=keep, frame_gen=keep)
            if self.hidden.get("ray_tracing"):
                p = dataclasses.replace(p, ray_tracing=keep)
            return p
        if self.hidden.get("mode"):
            p = dataclasses.replace(p, upscaler=loaded.upscaler, upscaler_mode=loaded.upscaler_mode,
                                    frame_gen=loaded.frame_gen)
        if self.hidden.get("ray_tracing"):
            p = dataclasses.replace(p, ray_tracing=loaded.ray_tracing)
        return p

    # ---- one preset for all, or one per game --------------------------------------------------------------
    def _target_changed(self, *_):
        one = self._one()
        self.which.setEnabled(not one)
        laid = self.page and len(self.games) > 1
        self.same_note.setVisible(one and laid)
        self.pills_row.setVisible(not one and laid)
        for i, pill in enumerate(self.pills):
            pill.setChecked(i == self.which.currentIndex())
        self.which_name.setText(f"<b>{self.which.currentText()}</b> &nbsp;·&nbsp; click another game above for "
                                f"its own settings")
        if one:
            self._load(self.all_preset)
            self.all_preset = self._read()          # a value no game has becomes the game's own
            self.per_game = {app_id: self.all_preset for app_id, _ in self.games}
        elif self.which.currentData() is not None:
            self._load(self.per_game[self.which.currentData()])
            self.per_game[self.which.currentData()] = self._read()
        self.update_summary()

    def _changed(self, key: str):
        p = self._read()
        if key in ("mode", "upscaler"):
            self._load(p)                       # the upscaler / frame generation lists follow
            p = self._read()
        if self.same.isChecked() or len(self.games) <= 1:
            self.all_preset = p
            self.per_game = {app_id: p for app_id, _ in self.games}
        elif self.which.currentData() is not None:
            self.per_game[self.which.currentData()] = p
        self.update_summary()

    def preset(self) -> "presets.GamePreset":
        """One preset for every game (or the first game's when each has its own)."""
        if self.same.isChecked() or len(self.games) <= 1:
            return self.all_preset
        return self.per_game[self.games[0][0]]

    def missing(self, app_id: str) -> List[str]:
        """What this game lacks of its chosen preset (empty: it has all of it)."""
        chosen = self.presets().get(app_id)
        if chosen is None:
            return []
        return presets.missing(app_id, (self.offered.get(app_id) or (None, None))[0], chosen)

    def presets(self) -> Dict[str, "presets.GamePreset"]:
        """{app id: its preset}."""
        if self.same.isChecked() or len(self.games) <= 1:
            return {app_id: self.all_preset for app_id, _ in self.games}
        return dict(self.per_game)

    # ---- several settings of one game, one after another (a card on the Games screen) -----------------------
    def _add_set(self):
        mine = self.preset()
        if mine not in self.sets and not self.missing(self.games[0][0]):
            self.sets.append(mine)
            self._show_sets()

    def _drop_set(self, preset: "presets.GamePreset"):
        self.sets.remove(preset)
        self._show_sets()

    def _show_sets(self):
        while self.sets_rows.count():
            old = self.sets_rows.takeAt(0).widget()
            old.hide()
            old.deleteLater()
        app_id = self.games[0][0]
        for n, p in enumerate(self.sets, 1):
            row = QWidget()
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 0, 0, 0)
            name = QLabel(f"{n}. {settings_name(app_id, p, (self.offered.get(app_id) or (None, None))[0])}")
            name.setWordWrap(True)
            line.addWidget(name, 1)
            drop = QPushButton("Remove")
            drop.setProperty("look", "link")
            drop.clicked.connect(lambda checked=False, x=p: self._drop_set(x))
            line.addWidget(drop)
            self.sets_rows.addWidget(row)
        if self.sets:
            note = QLabel("Run plays only the settings in this list." if len(self.sets) > 1 else
                          "Change the settings and add again.")
            note.setProperty("look", "sub")
            note.setWordWrap(True)
            self.sets_rows.addWidget(note)
        self.sets_box.setVisible(bool(self.sets))
        self._sync_add()
        self.on_sets()

    def _sync_add(self):
        """Nothing to add twice, and nothing the game lacks."""
        there = self.preset() in self.sets
        self.add_set.setText("Added: change the settings to add more" if there else "+ Add these settings to the line")
        self.add_set.setEnabled(not there and not self.missing(self.games[0][0]))

    def lines(self) -> List[str]:
        out = []
        chosen = self.presets()
        for app_id, name in self.games:
            choices, problem = self.offered.get(app_id, (None, None))
            out += presets.summary_lines(app_id, name, chosen[app_id], choices, problem)
        return out

    def update_summary(self, *_):
        self.summary.setText("\n".join(self.lines()))
        if self.page and hasattr(self, "add_set"):
            self._sync_add()


def settings_name(app_id, preset: "presets.GamePreset", offered: Optional[dict] = None) -> str:
    """"1440p · Ultra · FSR Quality": one of a game's settings in the line (owner 2026-12-16), in the game's own words."""
    c, name = preset.chosen(), presets.LABELS
    up = "" if c.get("upscaler", "off") == "off" else name[c["upscaler"]] + (
        f" {name[c['upscaler_mode']]}" if "upscaler_mode" in c else "")
    rt, fg = c.get("ray_tracing", "off"), c.get("frame_gen", "off")
    res = c.get("resolution", "")
    return " · ".join(x for x in (
        PresetBox.SHORT.get(("resolution", res), res).split(" (")[0],
        presets.quality_word(app_id, offered, c["quality"]) if "quality" in c else "", up,
        "" if rt == "off" else "ray tracing" + ("" if rt == "on" else f" {name[rt]}"),
        "" if fg == "off" else f"frame generation {fg[1:]}x") if x) or "the game's own settings"


def leave_out_typed(entries: List[TestEntry]) -> Tuple[List[TestEntry], List[TestEntry]]:
    """(entries to run, tests left out). A test that waits for a typed score only runs alone, never in a run of
    several tests (a test selected by mistake must not stop the others waiting for someone to type)."""
    if len(entries) <= 1:
        return list(entries), []
    return ([e for e in entries if not e.waits_for_typed_score()], [e for e in entries if e.waits_for_typed_score()])


def split_entries(entries: List[TestEntry]):
    """(automatic workloads for one plan, other entries that keep their own flow)."""
    runnable = [e for e in entries if e.can_run()]
    return ([e for e in runnable if e.source == "workload"], [e for e in runnable if e.source != "workload"])


class GameSettings:
    """The Games screen's settings (owner 2026-12-15): each game's own, in a one-game PresetBox inside its card;
    answers as the screen's one box did (games, offered, presets(), missing()) for the run and its dialog."""

    def __init__(self, games: List[Tuple[str, str]], offered: Offered, initial: Dict[str, "presets.GamePreset"],
                 gpu: str = ""):
        self.games, self.offered = list(games), offered
        self.boxes: Dict[str, PresetBox] = {
            app_id: PresetBox([(app_id, name)], {app_id: offered.get(app_id, (None, None))},
                              initial.get(app_id) or presets.GamePreset(), gpu, page=True)
            for app_id, name in games}

    def box(self, app_id: str) -> Optional[PresetBox]:
        return self.boxes.get(app_id)

    def presets(self) -> Dict[str, "presets.GamePreset"]:
        return {app_id: box.preset() for app_id, box in self.boxes.items()}

    def preset(self) -> "presets.GamePreset":
        return self.boxes[self.games[0][0]].preset()

    def sets(self) -> Dict[str, List["presets.GamePreset"]]:
        """{app id: the settings to run one after another}, only for the games that have some."""
        return {app_id: list(box.sets) for app_id, box in self.boxes.items() if box.sets}

    def missing(self, app_id: str) -> List[str]:
        box = self.boxes.get(app_id)
        return box.missing(app_id) if box is not None else []


def game_presets(data_dir, games: List[Tuple[str, str]]) -> Dict[str, "presets.GamePreset"]:
    """Each game's own preset, as last chosen (the last shared one for a game without its own)."""
    from app.paths import load_settings
    settings = load_settings(data_dir)[0]
    mine = settings.get(GAME_PRESETS_KEY)
    mine = mine if isinstance(mine, dict) else {}
    shared = presets.GamePreset.from_dict(settings.get(PRESET_KEY))
    return {a: presets.GamePreset.from_dict(mine[a]) if isinstance(mine.get(a), dict) else shared for a, _ in games}


def kinds_text(entries: List[TestEntry]) -> str:
    """'CPU 8 · GPU 7 · Stress tests 6': what a long line of tests is made of."""
    from app.catalog import GROUPS
    count = {g: sum(1 for e in entries if getattr(e, "group", "other") == g) for g, _ in GROUPS}
    return " · ".join(f"{name} {count[g]}" for g, name in GROUPS if count[g])


class RunTestsDialog(QDialog):
    def __init__(self, entries: List[TestEntry], profile, others: List[TestEntry], parent=None,
                 games: Optional[List[Tuple[str, str]]] = None, offered: Optional[Offered] = None,
                 initial: Optional["presets.GamePreset"] = None, saved: Optional[dict] = None):
        super().__init__(parent)
        self.setWindowTitle("Run tests" if saved is None else "Run a saved plan")
        page_box = getattr(getattr(parent, "tests_page", None), "game_box", None)
        kept = page_box.sets() if games and saved is None and hasattr(page_box, "sets") else {}
        self.sets = {a: kept[a] for a, _ in games or [] if a in kept}      # each is a run of the game of its own
        names = [name for e in entries for name in self._names(e)]
        outer = QVBoxLayout(self)
        # everything but the buttons scrolls: with many tests and games the dialog is taller than the screen
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QScrollArea.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)     # owner 2026-12-08: long lines wrap instead
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        # owner 2026-12-24: the count, the kinds and the time first; the list and what the time leaves out on a click
        layout.addWidget(mark(QLabel(f"{len(names)} tests" if len(names) != 1 else names[0]), "big"))
        self.time = QLabel()
        self.time.setWordWrap(True)
        layout.addWidget(self.time)
        kinds = QHBoxLayout()
        if len(entries) > 1:
            kinds.addWidget(mark(QLabel(kinds_text(entries)), "sub"))
        self.more = mark(QPushButton("Show details"), "link")
        self.more.setAutoDefault(False)
        self.more.clicked.connect(self._toggle)
        kinds.addWidget(self.more)
        kinds.addStretch(1)
        layout.addLayout(kinds)
        self.details = mark(QFrame(), "card")
        inside = QVBoxLayout(self.details)
        inside.setContentsMargins(16, 12, 16, 12)
        if len(names) > 1:
            inside.addWidget(QLabel("\n".join(f"• {name}" for name in names)))
        self.expected = mark(QLabel(), "sub")
        self.expected.setWordWrap(True)
        inside.addWidget(self.expected)
        self.details.setVisible(False)
        layout.addWidget(self.details)
        if saved is not None:
            layout.addWidget(QLabel(f"Numbers from the saved plan ({saved.get('created') or 'no date'}); you can "
                                    "still change them."))
        form = QFormLayout()
        form.setVerticalSpacing(10)
        options = QVBoxLayout()
        options.setSpacing(6)
        self.repetitions = QSpinBox()
        self.repetitions.setRange(1, 50)
        self.repetitions.setValue(max(1, int(profile.repetitions)))
        self.warmup = QSpinBox()
        self.warmup.setRange(0, 10)
        self.warmup.setValue(int(profile.warmup_runs))
        self.cooldown = QSpinBox()
        self.cooldown.setRange(0, 3600)
        self.cooldown.setSuffix(" s")
        self.cooldown.setValue(int(profile.cooldown_seconds))
        form.addRow("Measured runs of each test:", self.repetitions)
        form.addRow("Warm-up runs (not counted):", self.warmup)
        form.addRow("Pause between runs:", self.cooldown)
        from app.stats import AVERAGE_WITHIN
        from app.ui.automation_panel import EXTRA_RUNS
        self.extra_runs = QCheckBox(f"Up to {EXTRA_RUNS} more runs until the average is known to "
                                    f"±{AVERAGE_WITHIN:g}%")
        self.extra_runs.setChecked(True if saved is None else saved.get("extra_runs", 0) > 0)
        self.extra_runs_count = EXTRA_RUNS
        options.addWidget(self.extra_runs)
        failed = QLabel("Needs 3 runs or more. A run that fails is stored as failed and run once more by itself.")
        failed.setProperty("look", "sub")
        failed.setWordWrap(True)
        options.addWidget(failed)
        options.addSpacing(6)
        from app.ui import shutdown_after
        self.shutdown_after = QCheckBox("Shut down the computer when the run ends")
        not_offered = shutdown_after.why_not_offered()
        if not_offered:
            self.shutdown_after.setEnabled(False)
            self.shutdown_after.setToolTip(not_offered.capitalize() + ".")
        options.addWidget(self.shutdown_after)
        after = QLabel("Only once every result and report is saved; 60 s to cancel.")
        after.setProperty("look", "sub")
        after.setWordWrap(True)
        options.addWidget(after)
        self.stress_minutes = None
        if any(e.id.startswith("stress_") for e in entries):
            from app.stress.workload import MINUTE_CHOICES, stress_minutes
            self.stress_minutes = QComboBox()
            for m in MINUTE_CHOICES:
                self.stress_minutes.addItem(f"{m} min", m)
            from app.stress.workload import DEFAULT_MINUTES
            # not chosen for this plan yet: 10 minutes in a run of several tests (owner, 2026-10-20), else the last
            current = (saved or {}).get("stress_minutes") or (DEFAULT_MINUTES if len(entries) > 1 else stress_minutes())
            self.stress_minutes.setCurrentIndex(max(0, self.stress_minutes.findData(current)))
            form.addRow("Length of a stress test run:", self.stress_minutes)
        self.entries = entries
        for box in (self.repetitions, self.warmup, self.cooldown):
            box.valueChanged.connect(self.update_expected)
        if self.stress_minutes is not None:
            self.stress_minutes.currentIndexChanged.connect(self.update_expected)
        self.update_expected()
        for content in (form, options):
            content.setContentsMargins(16, 12, 16, 12)
            card = mark(QFrame(), "card")
            card.setLayout(content)
            layout.addWidget(card)
        self.preset_box = None
        self.page_box, self.page_games = None, []
        if games and saved is None and page_box is not None and                 {a for a, _ in games} <= {a for a, _ in page_box.games}:
            # owner, plan 4.3: the game settings are set on the Games screen; here only what each game gets
            self.page_box, self.page_games = page_box, list(games)
            chosen = page_box.presets()
            lines = [line for a, n in games for p in self.sets.get(a) or [chosen[a]]
                     for line in presets.summary_lines(a, n, p, *(page_box.offered.get(a) or (None, None)))]
            got = QLabel("Game settings (set on the Games screen):\n" + "\n".join(lines))
            got.setWordWrap(True)
            layout.addWidget(got)
        elif games:
            info = getattr(parent, "system_info", None) or {}
            gpu = presets.main_gpu(str(info.get("gpu_name") or "").split(", "))
            self.preset_box = PresetBox(games, offered or {}, initial or presets.GamePreset(), gpu)
            layout.addWidget(self.preset_box)
        if others:
            note = QLabel("Not in this plan (they need you, start them after it from the Tests screen):\n"
                          + "\n".join(f"  • {e.name}" for e in others))
            note.setStyleSheet("color: #B26A00;")
            layout.addWidget(note)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Next: review and start")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.scroll.setWidget(body)
        outer.addWidget(self.scroll)
        outer.addWidget(buttons)
        self._fit_screen(body)

    def _names(self, e: TestEntry) -> List[str]:
        """The test's name, or one per settings of a game that runs with several."""
        app_id = (game_of(e) or ("",))[0] if self.sets else ""
        return [f"{e.name} ({settings_name(app_id, p)})" for p in self.sets.get(app_id, [])] or [e.name]

    def update_expected(self, *_):
        """The plan's expected time from this PC's past runs (owner's plan 4.1); follows the numbers chosen."""
        from app.automation.plan_text import expected_text, expected_total, short_time
        runs = self.warmup.value() + self.repetitions.value()
        parts = [((self.stress_minutes.currentData() * 60, 1, "set") if e.id.startswith("stress_") and
                  self.stress_minutes is not None else
                  ((getattr(e, "expected_minutes", None) or 0) * 60 or None, runs, getattr(e, "time_source", ""))) for e in self.entries
                 for _ in self._names(e)]
        from app.environment.conditions import IDLE_READS        # the rest check comes after this dialog
        from app.automation.runner import REST_SECONDS
        from data.test_catalog import GROUP_PARTS
        between = REST_SECONDS * sum(GROUP_PARTS.get(e.group) == "cpu" for e in self.entries[1:])
        total = expected_total(parts, self.cooldown.value(), IDLE_READS, between)
        text = short_time(total)
        self.time.setText(text[0].upper() + text[1:])
        self.expected.setText(expected_text(total))

    def _toggle(self):
        show = self.details.isHidden()
        self.details.setVisible(show)
        self.more.setText("Hide details" if show else "Show details")
        QTimer.singleShot(0, self._fit)

    def _fit_screen(self, body: QWidget):
        """As tall as the content, but never taller than the screen (then the content scrolls)."""
        screen = (self.parent().screen() if self.parent() is not None else None) or QApplication.primaryScreen()
        room = screen.availableGeometry().height() * 0.85 if screen is not None else 800
        for box in (self.repetitions, self.warmup, self.cooldown, self.stress_minutes):
            if box is not None:
                box.setFixedWidth(140)                  # owner 2026-12-08: short numbers, not full-width bars
        self._room, self._body = room, body
        self.resize(780, int(min(body.sizeHint().height() + 90, room)))

    def showEvent(self, event):
        """Owner 2026-12-08: no scrollbar when it fits: the height is measured at the width it really has, with the
        long lines wrapped (before it shows, the wrapped lines are not known and it came out too short)."""
        super().showEvent(event)
        self._fit()

    def _fit(self):
        body, view = self._body, self.scroll.viewport()
        layout = body.layout()
        need = layout.totalHeightForWidth(view.width()) if layout.hasHeightForWidth() else -1
        need = max(need, body.sizeHint().height())
        extra = self.height() - view.height()           # the buttons and the margins around the scroll area
        self.resize(self.width(), int(min(need + extra + 4, self._room)))
        QTimer.singleShot(0, self._grow)

    def _grow(self):
        """Still a scrollbar once laid out (a bigger font, a wrapped line the measure missed): taller by what scrolls."""
        hidden = self.scroll.verticalScrollBar().maximum()
        if hidden > 0:
            self.resize(self.width(), int(min(self.height() + hidden + 4, self._room)))

    def choice(self) -> RunChoice:
        if self.page_box is not None:
            chosen = {a: (self.sets.get(a) or [self.page_box.presets()[a]])[0] for a, _ in self.page_games}
            return RunChoice(self.repetitions.value(), self.warmup.value(), self.cooldown.value(),
                             chosen[self.page_games[0][0]],
                             self.stress_minutes.currentData() if self.stress_minutes is not None else None,
                             self.extra_runs_count if self.extra_runs.isChecked() else 0, chosen,
                             self.shutdown_after.isChecked() and self.shutdown_after.isEnabled(), self.sets or None)
        return RunChoice(self.repetitions.value(), self.warmup.value(), self.cooldown.value(),
                         self.preset_box.preset() if self.preset_box is not None else None,
                         self.stress_minutes.currentData() if self.stress_minutes is not None else None,
                         self.extra_runs_count if self.extra_runs.isChecked() else 0,
                         self.preset_box.presets() if self.preset_box is not None else None,
                         self.shutdown_after.isChecked() and self.shutdown_after.isEnabled(), self.sets or None)


def ask_choice(window, entries, profile, others, games=None, offered=None, initial=None,
               saved=None) -> Optional[RunChoice]:
    dialog = RunTestsDialog(entries, profile, others, window, games, offered, initial, saved)
    return dialog.choice() if dialog.exec() == QDialog.Accepted else None


def plan_profile(profile, choice: RunChoice):
    """The selected profile with the counts chosen here (its name is kept, so the manifest says where they came from)."""
    return dataclasses.replace(profile, repetitions=choice.repetitions, warmup_runs=choice.warmup_runs,
                               cooldown_seconds=choice.cooldown_seconds,
                               name=f"{profile.name} (Tests screen: {choice.repetitions}x)", builtin=False)


def write_report(db, session_id: int, folder: Path, only: Optional[str] = None, at: Optional[str] = None,
                 again: bool = False) -> Path:
    """One report per test, named after the test and the run's start time; several tests go into a folder named by
    that time with a final report (app/report_set.py). Returns the report to open."""
    from app.export import build_session_export
    from app.report_set import write_report_set
    return write_report_set(build_session_export(db, session_id), folder, only, at, again)


def run_again_note(db, session_id) -> str:
    """The tests that are not trusted, with why ("7-Zip: Run again: other programs were using the CPU"), for the end
    of a test (Tests screen, phone)."""
    try:
        from app.export import build_session_export
        from app.trust import session_text      # Run again and Use with care, test by test (plan 4.2)
        text = session_text(build_session_export(db, session_id))
    except Exception:
        logger.exception("Could not check the runs for other programs")
        return ""
    return f" {text}" if text else ""


def open_report(path: Path) -> bool:
    """Open the HTML file in the default browser (on Windows the file's own handler, as a double-click does)."""
    if sys.platform == "win32":
        try:
            os.startfile(str(path.resolve()))
            return True
        except OSError:
            logger.exception("Could not open the report")
    # WSL with no Linux browser: Python still "opens" it through gio, which only says it found no application
    # (owner, 2026-10-20), so Windows' browser is used first there
    if sys.platform.startswith("linux") and not linux_html_app() and open_in_windows(path):
        return True
    if sys.platform.startswith("linux"):
        # a Flatpak / Snap browser gets only this one file from file://, so a Summary's links to the reports beside
        # it did not open (owner 2026-12-15, BC-250): the app serves the folder to this PC's browser (127.0.0.1)
        try:                            # the file manager's way too: ask once to let a Flatpak browser read it
            from app import flatpak_access
            from app.paths import get_data_dir
            flatpak_access.offer(path, get_data_dir(), flatpak_access.ask_dialog)
        except Exception:
            logger.exception("Could not check the browser's access to the reports")
        from app.report_server import address
        url = address(path)
        if url and webbrowser.open(url):
            return True
    if webbrowser.open(path.resolve().as_uri()):
        return True
    return open_in_windows(path)


LINUX_BROWSERS = ("firefox", "google-chrome", "chromium", "chromium-browser", "brave-browser", "microsoft-edge",
                  "epiphany", "konqueror", "falkon")


def linux_html_app(run=subprocess.run, which=shutil.which) -> bool:
    """A Linux program opens HTML files here (a default for text/html, or a known browser installed)."""
    if any(which(b) for b in LINUX_BROWSERS):
        return True
    xdg = which("xdg-mime")
    if not xdg:
        return False
    try:
        out = run([xdg, "query", "default", "text/html"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return bool(out.strip())


def on_wsl(version_file: str = "/proc/version") -> bool:
    """Linux inside Windows (WSL): its kernel name says Microsoft."""
    try:
        return "microsoft" in Path(version_file).read_text(encoding="utf-8", errors="replace").lower()
    except OSError:
        return False


def open_in_windows(path: Path, platform: Optional[str] = None, wsl=on_wsl, run=subprocess.run,
                    which=shutil.which) -> bool:
    """WSL with no Linux browser (owner, 2026-10-20): the report opens in Windows' own browser through explorer.exe
    with the file's Windows path. Anywhere else, or without wslpath and explorer.exe, nothing is opened."""
    if not (platform or sys.platform).startswith("linux") or not wsl():
        return False
    wslpath, explorer = which("wslpath"), which("explorer.exe")
    if not (wslpath and explorer):
        return False
    try:
        win = run([wslpath, "-w", str(path)], capture_output=True, text=True, timeout=10).stdout.strip()
        if not win:
            return False
        run([explorer, win], capture_output=True, timeout=30)     # explorer.exe answers 1 even when it opened
        return True
    except (OSError, subprocess.SubprocessError):
        logger.exception("Could not open the report in Windows")
        return False


def plan_state(panel, result: dict) -> RunState:
    """Progress of the automation plan (also while LibreHardwareMonitor is being prepared before it), with each
    test's dot (RunState.marks)."""
    state = _plan_state(panel, result)
    worker = getattr(panel, "worker", None)
    if worker is not None and result.get("started"):
        state.marks = worker.runner.marks()
        state.order = worker.runner.order()
    return state


def _plan_state(panel, result: dict) -> RunState:
    if "final" in result:
        return RunState(False, *result["final"])
    if panel.is_running():
        result["started"] = True
        done, total, text = panel.step
        progress = panel.run_progress() if hasattr(panel, "run_progress") else None
        if progress is not None:
            fraction, left = progress
            # past its usual time a test counts no further down: it only says so (its fraction stays under 1)
            rest = "taking longer than usual" if left <= 0 and fraction < 1 else f"{elapsed_text(left)} left"
            return RunState(True, done, total, f"{text} ({rest})", fraction,
                            counts="")
        return RunState(True, done, total, text, counts="")
    if result.get("started"):
        # the thread has ended but its "finished" signal is not delivered yet: the report comes next
        done, total, _ = panel.step
        return RunState(True, done, total, "Writing the report...")
    if getattr(panel, "asking", False):
        # the start question comes after the sensors are ready; the screen polls while it is open
        # owner 2026-12-22: before lhm.active(), true until the run starts: its line hid the 30 s countdown
        left = getattr(panel, "rest_left", None)
        if left:
            from app.environment.conditions import IDLE_READS
            return RunState(True, 0, None, f"Measuring the PC at rest before the run: {left} s left...",
                            share=1 - left / IDLE_READS)        # the bar fills over the check
        return RunState(True, 0, None, "Waiting for you to confirm the run...")
    if panel.lhm.active():
        return RunState(True, 0, None, "Preparing the temperature sensors (LibreHardwareMonitor)...")
    panel.on_plan_finished = None          # it never started: a later plan must not open this report
    return RunState(False, 0, None, "Not started.")


def _ask_license(window, product: str, text: str) -> Optional[str]:
    from app.ui.long_question import ask_buttons
    return ask_buttons(window, f"{product}: license agreement", text,
                       [("Open the agreement", "open"), ("I accept", "yes"), ("I do not accept", "no")], default=0)


def check_licenses(window, entries: List[TestEntry], ask=_ask_license, open_url=None) -> List[TestEntry]:
    """Tests whose maker's license must be accepted in the app first (a workload's `license`): ask once per
    license; the tests of a license not accepted are left out of the run."""
    open_url = open_url or webbrowser.open
    refused, decided = set(), set()
    for e in entries:
        ref = e.ref
        lic = getattr(ref, "license", None)
        if not lic or lic[0] in decided or ref.license_ok():
            continue
        key, product, question = lic
        decided.add(key)
        text = question()
        while True:
            answer = ask(window, product, text)
            if answer == "open":
                open_url(re.search(r"https://\S+", text).group(0))
                continue
            break
        if answer == "yes":
            try:
                ref.accept_license()
            except (OSError, ValueError) as err:
                QMessageBox.warning(window, "Run tests", f"Your answer could not be saved: {err}")
                refused.add(key)
        else:
            refused.add(key)
    return [e for e in entries if not (getattr(e.ref, "license", None) and e.ref.license[0] in refused)]


def _save_plan(data_dir, entries: List[TestEntry], choice: RunChoice) -> Optional[Path]:
    """The plan file for "Run a saved plan..." (app/experiment.py); a failure is logged, the run goes on."""
    from app import experiment
    try:
        return experiment.save(data_dir, [e.id for e in entries], choice)
    except (OSError, ValueError, TypeError):
        logger.exception("Could not save the plan file")
        return None


def unfit_models(entries: List[TestEntry], fit=None) -> Dict[str, str]:
    """{test id: warning} of the fixed AI models that most likely do not fit here (app/ai/model_fit.py)."""
    from app.ai.model_set import fit_warning, saved_warning
    found = {}
    for e in entries:
        try:
            text = "\n".join(t for t in (fit_warning(e.id, fit).replace(" Download it anyway?", ""),
                                          saved_warning(e.id)) if t)
        except Exception:               # a check that breaks never stops the run
            text = ""
        if text:
            found[e.id] = text
    return found


def ask_unfit(window, names: List[str], texts: Optional[List[str]] = None) -> Optional[str]:
    """"without", "anyway" or None (cancel). texts: each model's own warning (does not fit, LM Studio's saved
    settings), shown under its name (owner 2026-12-14)."""
    from app.ui.long_question import ask_buttons
    if texts:
        text = "WARNING before the run:\n\n" + "\n\n".join(f"{n}: {t}" for n, t in zip(names, texts))
    else:
        text = ("WARNING: " + ("this AI model most likely does" if len(names) == 1 else "these AI models most likely do")
                + " not fit on this computer: " + ", ".join(names) + ".")
    return ask_buttons(window, "Run tests", text, [("Run without " + ("it" if len(names) == 1 else "them"), "without"),
                                                   ("Run anyway", "anyway"), ("Cancel", None)])


def start_tests(window, entries: List[TestEntry], ask=ask_choice, opener=open_report, licenses=check_licenses,
                saved: Optional[dict] = None, unfit=unfit_models, ask_fit=ask_unfit) -> bool:
    """`saved`: a plan read by app/experiment.py; its numbers fill the dialog (the owner still confirms)."""
    asked = licenses(window, entries)
    if len(asked) < len(entries):
        if not asked:
            window.status_label.setText("Nothing was run: the license agreement was not accepted.")
            return False
        window.status_label.setText("Tests whose license agreement was not accepted are left out.")
    entries = asked
    if any(e.group == "game" for e in entries) and any(e.group != "game" for e in entries):
        # owner, 2026-10-20: games and tests never run together (a saved plan from before could mix them)
        QMessageBox.information(window, "Run tests", "Games and tests do not run together: run the tests from "
                                "Tests and the games from Games.")
        return False
    entries, typed = leave_out_typed(entries)
    if typed:
        names = ", ".join(e.name for e in typed)
        if not entries:
            QMessageBox.information(window, "Run tests", f"Not started: {names} wait for a score typed by you, "
                                    "so they only run one at a time. Select one of them alone.")
            return False
        window.status_label.setText(f"Left out (they wait for a score typed by you; run each alone): {names}")
    big = unfit(entries)                # before the run too, not only before the download (owner, 2026-11-19)
    if big:
        flagged = [e for e in entries if e.id in big]
        answer = ask_fit(window, [e.name for e in flagged], [big[e.id] for e in flagged])
        if answer is None:
            window.status_label.setText("Nothing was run.")
            return False
        if answer == "without":
            entries = [e for e in entries if e.id not in big]
            if not entries:
                window.status_label.setText("Nothing was run: only AI models with a warning were chosen.")
                return False
    automatic, others = split_entries(entries)
    lone_game = not automatic and len(others) == 1 and others[0].source == "steam"
    # several Steam games: one dialog, then each runs alone, one after another (owner, 2026-11-04)
    lone_game = lone_game or (not automatic and len(others) > 1 and all(e.source == "steam" for e in others))
    # a plan with Steam games: the plan first, then each game alone in line (owner, 2026-11-04)
    lone_game = lone_game or bool(automatic and others and all(e.source == "steam" for e in others))
    if not automatic and len(others) == 1 and not lone_game:
        return start_other(window, others[0])
    if not automatic and not lone_game:
        QMessageBox.information(window, "Run tests", "These tests need you; start them one at a time.")
        return False
    panel = window.automation_panel
    if panel.is_running() or window.frame_panel.is_running():
        QMessageBox.information(window, "Run tests", "A run is already going on; wait for it or stop it first.")
        return False
    line_of(window).clear()         # nothing runs, so nothing waits: a line left behind never joins this one
    prepared = warned(window, choose_run(window, automatic, others, lone_game, ask, saved), ask_fit)
    if prepared is not None:
        prepared.order = [e.id for e in entries]
    return prepared is not None and begin(window, prepared, opener)


@dataclasses.dataclass
class Prepared:
    """Tests and what the run dialog chose for them, before they start (now, or later from the line)."""
    automatic: List[TestEntry]
    others: List[TestEntry]
    choice: RunChoice
    games: List[Tuple[str, str]] = dataclasses.field(default_factory=list)
    offered: Offered = dataclasses.field(default_factory=dict)
    settings: Optional[Dict[str, dict]] = None      # {test id: its own settings} chosen at Queue next (AI test)
    confirmed: bool = False                         # a game after the first of a line of games: no question
    order: List[str] = dataclasses.field(default_factory=list)     # the tests' order in the list (a line runs so)
    tools_ready: bool = False                       # the phone's start: no LibreHardwareMonitor question at the PC
    settings_name: str = ""                         # one of several settings of the same game: which


def choose_run(window, automatic: List[TestEntry], others: List[TestEntry], lone_game: bool, ask=ask_choice,
               saved: Optional[dict] = None) -> Optional[Prepared]:
    """The run dialog (or the number of runs of a test whose score is typed). Nothing is saved yet."""
    from app.ui import reports_folder
    reports_folder.choose(window)                  # the first time: where all reports go
    data_dir = window.frame_panel.data_dir
    games = [g for g in (game_of(e) for e in automatic + others) if g]
    offered = read_offered(games, data_dir) if games else {}
    profile, initial = window.selected_profile(), last_preset(data_dir) if games else None
    extra = {}
    if saved is not None:
        profile = dataclasses.replace(profile, repetitions=saved["repetitions"], warmup_runs=saved["warmup_runs"],
                                      cooldown_seconds=saved["cooldown_seconds"])
        if games and saved.get("game_preset"):
            initial = presets.GamePreset.from_dict(saved["game_preset"])
        extra = {"saved": saved}
    if len(automatic) == 1 and automatic[0].waits_for_typed_score():
        count = ask_count(window, automatic[0].name)
        if count is None:
            return None
        choice = RunChoice(count, 0, 0)     # no warm-up: each run's page opens and the owner types its score
    else:
        shown = automatic + others if lone_game and automatic else automatic or others     # games after a plan
        choice = ask(window, shown, profile, [] if lone_game else others, games, offered, initial, **extra)
    if choice is None:
        return None
    return Prepared(automatic, others, choice, games, offered)


def by_settings(p: Prepared, entry: TestEntry) -> List[Prepared]:
    """The game's runs in the line: one, or one per settings kept on its card, each written before its own run and
    the owner's put back after it (owner 2026-12-16)."""
    game = game_of(entry)       # a Steam game, or a game that runs as a plan test (Cyberpunk)
    sets = (getattr(p.choice, "game_sets", None) or {}).get(game[0]) if game else None
    if not sets:
        return [p]
    offered = (p.offered.get(game[0]) or (None, None))[0]
    return [dataclasses.replace(p, games=[game], settings_name=settings_name(game[0], s, offered),
                                choice=dataclasses.replace(p.choice, game_presets={game[0]: s}, game_sets=None))
            for s in sets]


def settings_of(p: Prepared, entry: TestEntry) -> str:
    """The settings a game of the line runs with, in the game's own words; "" for any other test."""
    named, choice = getattr(p, "settings_name", ""), getattr(p, "choice", None)
    game = game_of(entry) if choice is not None else None
    if named or not game:
        return named
    mine = (getattr(choice, "game_presets", None) or {}).get(game[0], getattr(choice, "preset", None))
    return settings_name(game[0], mine, (p.offered.get(game[0]) or (None, None))[0]) if mine is not None else ""


def cannot_run(window, p: Prepared) -> List[Tuple[TestEntry, Prepared, str, str]]:
    """(game, its run, its name with the settings, warning) of the runs whose exact settings this PC was found not to run (owner 2026-12-30)."""
    from app.ui.tests_page import does_not_run
    out = []
    for e in p.automatic + p.others:
        try:
            game = game_of(e)
            for one in by_settings(p, e) if game else ():
                preset = (one.choice.game_presets or {}).get(game[0], one.choice.preset)
                if preset is None:
                    continue
                wanted = presets.plan_preset(game[0], preset, (p.offered.get(game[0]) or (None, None))[0] or {})[0]
                found = does_not_run(getattr(window, "db", None), game[0], wanted)
                if found:
                    out.append((e, one, f"{e.name} ({settings_of(one, e)})",
                                f"does not run on this PC, {found[0]} (tried {found[1]})."))
        except Exception:                           # a check that breaks never stops the run
            logger.exception("Could not look up whether %s runs here", getattr(e, "name", e))
    return out


def leave_out(p: Prepared, flagged) -> Optional[Prepared]:
    """The same runs without the flagged ones: a game's other settings stay. None when nothing is left."""
    sets = dict(p.choice.game_sets or {})
    gone = set()
    for e, one, *_ in flagged:
        app_id = game_of(e)[0]
        if app_id in sets:
            sets[app_id] = [s for s in sets[app_id] if s != one.choice.game_presets[app_id]]
        if not sets.get(app_id):
            sets.pop(app_id, None)
            gone.add(app_id)
    kept = lambda e: (game_of(e) or ("",))[0] not in gone
    out = dataclasses.replace(p, automatic=[e for e in p.automatic if kept(e)], others=[e for e in p.others if kept(e)],
                              games=[g for g in p.games if g[0] not in gone],
                              choice=dataclasses.replace(p.choice, game_sets=sets or None))
    return out if out.automatic or out.others else None


def ask_nvidia(window) -> bool:
    """Whether to go on although the NVIDIA App changes game settings by itself (owner 2026-12-30)."""
    from app.ui.long_question import ask_buttons
    text = f"WARNING before the run:\n\n{nvidia_app.TEXT}\n\n{nvidia_app.HOW}"
    while nvidia_app.optimizes_games():
        answer = ask_buttons(window, "Run tests", text, [("I turned it off", "again"), ("Run anyway", "anyway"),
                                                         ("Cancel", None)])
        if answer != "again":
            return answer == "anyway"
        text = f"It is still on.\n\n{nvidia_app.TEXT}\n\n{nvidia_app.HOW}"
    return True


def warned(window, p: Optional[Prepared], ask_fit=None) -> Optional[Prepared]:
    """The runs after the warnings about games (the NVIDIA App, those that do not run here), or None (Cancel, or
    nothing left)."""
    if p is not None and p.games and not ask_nvidia(window):
        window.status_label.setText("Nothing was run.")
        return None
    flagged = cannot_run(window, p) if p is not None else []
    if not flagged:
        return p
    answer = (ask_fit or ask_unfit)(window, [name for _, _, name, _ in flagged], [why for *_, why in flagged])
    if answer == "anyway":
        return p
    left = leave_out(p, flagged) if answer == "without" else None
    if left is None:
        window.status_label.setText("Nothing was run.")
    return left


def lacking_asked(p: Prepared) -> Dict[str, str]:
    """{app id: why} for the games whose preset asks an upscaler or ray tracing the game cannot be set to (owner,
    2026-11-14: such a game is left out of the run, not run without it)."""
    out = {}
    for app_id, name in p.games:
        mine = (p.choice.game_presets or {}).get(app_id, p.choice.preset)
        asked = [c for c in ("upscaler", "ray_tracing")
                 if mine is not None and getattr(mine, c) not in ("off", presets.KEEP)]
        if not asked:
            continue
        choices, problem = p.offered.get(app_id, (None, None))
        if choices is None:
            out[app_id] = f"{name}: {problem or 'its settings cannot be set'}"
            continue
        skipped = presets.plan_preset(app_id, mine, choices)[1]
        why = ["no %s (%s)" % (presets.LABELS.get(mine.upscaler, mine.upscaler) if c == "upscaler" else "ray tracing",
                               skipped[c]) for c in asked if c in skipped]
        if not why and presets.mode_lacking(app_id, choices, mine):     # never run at another mode without a word
            why = [f"no {presets.LABELS[mine.upscaler]} {presets.LABELS[mine.upscaler_mode]}"]
        if why:
            out[app_id] = f"{name}: " + ", ".join(why)
    return out


def nothing_started(window, text: str) -> None:
    """Why a run did not start, on the PC (a box that waits for nobody: the run may come from the phone or the line)
    and on the phone page (start_problem, shown until the next run starts). Before 2026-12-03: the status line only."""
    logger.info(text)
    window.start_problem = text
    box = QMessageBox(QMessageBox.Warning, "Run tests", text, QMessageBox.Ok, window)
    box.setModal(False)
    box.show()
    window.start_problem_box = box          # kept, or Qt closes it at once


def begin(window, p: Prepared, opener=open_report, after=None) -> bool:
    """Start what the dialog chose. The choices (game settings, stress minutes) are saved only now, so a test in
    line never changes the run before it. after(stopped): what comes once it is over (the line goes on)."""
    dropped = lacking_asked(p)
    if dropped:
        def kept(e):
            return (game_of(e) or ("",))[0] not in dropped
        p = dataclasses.replace(p, automatic=[e for e in p.automatic if kept(e)],
                                others=[e for e in p.others if kept(e)],
                                games=[g for g in p.games if g[0] not in dropped])
        note = "Left out of the run, without what was asked: " + "; ".join(dropped.values())
        logger.info(note)
        window.status_label.setText(note[:300])
        if not p.automatic and not p.others:
            nothing_started(window, "Nothing was started: every chosen game was left out, without what was asked.\n\n"
                            + "\n".join(dropped.values()) + "\n\nChoose another setting (or Off) for these games.")
            return False
    window.start_problem = ""
    automatic, others, choice, games, offered = p.automatic, p.others, p.choice, p.games, p.offered
    data_dir = window.frame_panel.data_dir
    _save_plan(data_dir, automatic + others, choice)
    if games and choice.preset is not None:
        try:
            lines = save_preset(data_dir, games, choice.preset, offered, choice.game_presets)
            window.status_label.setText(((note + " ") if dropped else "") +
                                        " ".join(line.strip() for line in lines)[:300])
        except (OSError, ValueError) as e:
            QMessageBox.warning(window, "Run tests", f"The game settings could not be saved: {e}")
            return False
    if choice.stress_minutes is not None:
        from app.paths import save_setting
        from app.stress.workload import MINUTES_KEY
        try:
            save_setting(data_dir, MINUTES_KEY, int(choice.stress_minutes))
        except (OSError, ValueError) as e:
            QMessageBox.warning(window, "Run tests", f"The stress test length could not be saved: {e}")
            return False
    several = [one for e in automatic for one in by_settings(p, e)]
    if len(automatic) == 1 and not others and len(several) == 1 and several[0] is not p:    # one settings kept
        return begin(window, several[0], opener, after)
    if automatic and (others or len(several) > len(automatic)) and all(e.source == "steam" for e in others):
        # plan tests and Steam games: each alone, in the order of the list (owner, 2026-11-04: the first one first)
        rank = {i: n for n, i in enumerate(p.order)}
        seq = sorted(automatic + others, key=lambda e: rank.get(e.id, len(rank)))
        steps = [Waiting(e, dataclasses.replace(one, automatic=[e] if e in automatic else [],
                                                others=[] if e in automatic else [e]))
                 for e in seq for one in by_settings(p, e)]
        for w in steps[1:]:
            w.prepared.confirmed = True
        line = line_of(window)
        line[:0] = steps[1:]
        window.line_sessions = []
        # ask Windows now, while the owner is here: with a plan test first it was asked only when the first game
        # came, and nobody answered it (2026-11-11: Cyberpunk then RDR2)
        _one_prompt_for_games(window)
        _one_password_for_line(window)
        if not begin(window, steps[0].prepared, opener, after):
            line[:] = [w for w in line if w not in steps]
            _end_helper(window)
            window.line_sessions = None
            line_progress.over(window, None, stopped=True)
            line_progress.show(window)
            return False
        window.status_label.setText(f"{steps[0].name} first; then, each alone: "
                                    + ", ".join(w.name for w in steps[1:]) + ". Stopping one stops the rest.")
        return True
    steps = [] if automatic else [Waiting(e, dataclasses.replace(one, others=[e]))
                                  for e in others for one in by_settings(p, e)]
    if len(steps) > 1:                  # a line of games: the first now, each next one when it ends
        rest = steps[1:]
        for w in rest:
            w.prepared.confirmed = True
        line = line_of(window)
        line[:0] = rest
        window.line_sessions = []
        helper = _one_prompt_for_games(window)
        begin(window, steps[0].prepared, opener, after)         # confirmed (the phone's start): no question
        waits = getattr(window.frame_panel, "installing", lambda: False)       # PresentMon first, then the game
        if not (running(window) or window.frame_panel.lhm.active() or waits()):     # cancelled or refused: none
            line[:] = [w for w in line if w not in rest]
            _end_helper(window)
            window.line_sessions = None
            line_progress.over(window, None, stopped=True)
            line_progress.show(window)
            return False
        window.status_label.setText(f"{steps[0].name} first; then, each alone: "
                                    + ", ".join(w.name for w in rest) + ". Stopping one stops the rest."
                                    + (f" {helper}" if helper else ""))
        return True
    one = automatic + others
    shown = {"shown": settings_of(p, one[0])} if len(one) == 1 and settings_of(p, one[0]) else {}
    if not automatic:
        if any(w.entry.source == "steam" for w in getattr(window, "run_line", [])):
            _one_prompt_for_games(window)       # the games after a plan: one prompt for all of them
        if steps[0].prepared.choice is not choice:      # one settings kept on its card: those, not the card's
            return begin(window, steps[0].prepared, opener, after)
        return start_other(window, others[0], choice, after, confirmed=p.confirmed,
                           **({"settings": p.settings_name} if p.settings_name else {}), **shown)
    if p.confirmed:         # a plan test in a line: the run dialog was the owner's OK (owner, 2026-11-04)
        def confirm(text: str) -> bool:
            logger.info("In line, started without asking again: %s", text.splitlines()[0] if text else "")
            return True
        return launch(window, automatic, choice, opener, after=after, settings=p.settings, confirm=confirm,
                      tools_ready=p.tools_ready, **shown)
    return launch(window, automatic, choice, opener, after=after, settings=p.settings, **shown)


def running(window) -> bool:
    return window.automation_panel.is_running() or window.frame_panel.is_running()


@dataclasses.dataclass
class Waiting:
    """A test in line after the run going on: it starts on its own when that run is over."""
    entry: TestEntry
    prepared: Prepared

    @property
    def name(self) -> str:
        which = getattr(self.prepared, "settings_name", "")
        return self.entry.name + (f" ({which})" if which else "")


def line_of(window) -> List[Waiting]:
    if not hasattr(window, "run_line"):
        window.run_line = []
    return window.run_line


def line_marks(window) -> Dict[str, str]:
    """The dot of each test of the line: in line, running, or what it gave (kept until the next line)."""
    return {**{w.entry.id: "queued" for w in getattr(window, "run_line", [])}, **line_progress.marks(window)}


def prepare_one(window, entry: TestEntry, ask=ask_choice) -> Optional[Prepared]:
    """Queue next on a game, or on a test the run going on cannot take (a game runs): its dialog, and a test's
    own settings menu (the AI test's), open now (owner, 2026-10-24); it runs alone later. None: not queued."""
    if entry.waits_for_typed_score():
        return None
    automatic, others = split_entries([entry])
    lone_game = not automatic and len(others) == 1 and others[0].source == "steam"
    if not automatic and not lone_game:
        return None
    prepared = warned(window, choose_run(window, automatic, others, lone_game, ask))
    wl = entry.ref
    if prepared is not None and automatic and hasattr(wl, "configure") and getattr(wl, "asks_settings", True):
        settings = window.automation_panel.choose_settings(wl)
        if not settings:
            return None
        prepared.settings = {wl.id: settings}
    if prepared is not None:
        # owner 2026-12-18: this dialog, answered now, is the OK: no "Capture frames?" when its turn comes
        prepared.confirmed = True
    return prepared


def queue_tests(window, entries: List[TestEntry], licenses=check_licenses, ask=ask_choice) -> List[str]:
    """Queue next (owner, 2026-10-23): automatic tests join the run of tests going on, after its tests, with its
    numbers of runs, in the same session and report (a test's own settings menu opens now). A game, or any test
    while a game runs, gets its dialog now and waits in line: it runs alone once the run before it is over
    (owner, 2026-10-24). A test whose score you type is never queued, and nothing is queued after it (owner
    2026-12-25). Returns the names queued."""
    panel = window.automation_panel
    if not running(window):
        QMessageBox.information(window, "Queue next", "No run is going on; start them with Run.")
        return []
    if panel.typed_runs():
        QMessageBox.information(window, "Queue next", "The test that runs is one that runs alone. Start the next one "
                                                      "after it.")
        return []
    entries = [e for e in licenses(window, entries) if e.can_run()]
    joining = ([e for e in entries if e.source == "workload" and not e.waits_for_typed_score()]
               if panel.can_queue() else [])
    queued, refused = panel.queue_workloads([e.ref for e in joining]) if joining else ([], {})
    line, later, dropped = line_of(window), [], []
    for e in entries:
        if e in joining:
            continue
        if e.waits_for_typed_score():
            refused[e.name] = "you type its score: run it alone"
            continue
        if any(w.entry.id == e.id for w in line):
            refused[e.name] = "already in line"
            continue
        prepared = prepare_one(window, e, ask)
        if prepared is None:
            dropped.append(e.name)
            continue
        steps = [Waiting(e, one) for one in by_settings(prepared, e)]
        line.extend(steps)
        later.extend(w.name for w in steps)
        if e.source == "workload":
            _one_password_for_line(window)      # now, while the owner is here
    if later and getattr(window, "line_sessions", None) is None:
        # owner 2026-12-18 (BC-250): one game run, games queued after it: a line like the one started together,
        # one general report at its end (the run going on now joins it when it ends)
        window.line_sessions = []
    parts = [f"Queued after the tests going on (same report): {', '.join(queued)}."] if queued else []
    if later:
        parts.append(f"In line, each on its own after the run going on: {', '.join(later)}.")
    if refused:
        parts.append("Not queued: " + "; ".join(f"{name} ({why})" for name, why in refused.items()) + ".")
    if dropped:
        parts.append(f"Not queued (nothing chosen): {', '.join(dropped)}.")
    window.status_label.setText(" ".join(parts) or "Nothing was queued.")
    if queued or (later and panel.is_running()):    # the test going on now has a test to skip to
        window.tests_page.allow_skip(panel.skip_test)
    elif later and window.frame_panel.is_running() and getattr(window, "skip_game", None):
        window.tests_page.allow_skip(window.skip_game)     # a game going on now has a test to skip to
    return queued + later


def unqueue(window, entry: TestEntry, settings: Optional[str] = None) -> Optional[str]:
    """Skip on a test in line (owner, 2026-10-24): out of the line before it starts. None when done, else why.
    settings: only the run of a game with these settings (owner 2026-12-26), else all of its runs in line."""
    line = getattr(window, "run_line", [])
    out = [w for w in line if w.entry.id == entry.id and (settings is None or settings_of(w.prepared, w.entry) == settings)]
    if out:
        line[:] = [w for w in line if w not in out]
        why = None
    elif settings is not None:
        why = "it is not in line"
    else:
        why = window.automation_panel.drop_queued(entry.id)
    name = entry.name + (f" ({settings})" if settings else "")
    window.status_label.setText(f"{name} was taken out of the line." if why is None
                                else f"{name} was not taken out: {why}.")
    window.tests_page.refresh_progress()
    return why


def _one_prompt_for_games(window, platform: str = sys.platform) -> str:
    """A line of games on Windows, not administrator: one UAC prompt now, for PresentMon in every game of the line
    (owner, 2026-11-04). Declined or failed: each game asks for itself, as before. Returns a note for the status."""
    from app import elevation
    from app.frames import admin_helper
    if platform != "win32" or elevation.is_elevated(platform) or getattr(window, "helper_asked", False):
        return ""
    window.helper_asked = True                  # asked once per line, even when declined
    window.status_label.setText("Asking Windows once for administrator permission for the games in line...")
    why = admin_helper.begin()
    return f"No administrator helper ({why}): each game asks for itself." if why else ""


def _one_password_for_line(window):
    """Linux, tests in a line with games: the password for the CPU's power once, now, not at each test's turn."""
    panel = getattr(window, "automation_panel", None)
    if panel is not None and not panel.line_password:
        panel.line_password = True              # asked once per line, even when declined
        panel.ask_password()


def _end_helper(window=None):
    from app.frames import admin_helper
    admin_helper.end()
    if window is not None:
        window.helper_asked = False
        panel = getattr(window, "automation_panel", None)
        if getattr(panel, "line_password", False):
            from app.telemetry import rapl_helper
            panel.line_password = False
            rapl_helper.end()


def line_count(window, running: bool) -> Tuple[int, int]:
    """(games done, games in the line) for the bar (owner, 2026-11-13: the phone showed a full bar and no count in a
    line of 5 games). The game that runs counts only while it runs (owner's laptop 2026-11-16: the bar kept 50% after
    a line of 2 games ended)."""
    done = len(getattr(window, "line_sessions", None) or [])
    return done, done + int(running) + len(getattr(window, "run_line", []))


def _line_session(window, session_id) -> None:
    """A run of a line of games is over: its session joins the line's general report."""
    sessions = getattr(window, "line_sessions", None)
    if sessions is not None and session_id is not None and session_id not in sessions:
        sessions.append(session_id)


def _report_root(window, session_id: int, folder: Path) -> Path:
    """Where a run's report goes: in a line of games, the line's own folder from its first game on (owner 2026-12-30:
    they lay loose until the whole line had ended). A run of several tests has its own folder."""
    sessions = getattr(window, "line_sessions", None)
    if sessions is None:
        return folder
    from app.export import build_session_export
    from app.report_set import line_folder, tested_names
    if len(tested_names(build_session_export(window.db, session_id))) > 1:
        return folder
    first = next((s for s in sessions if not isinstance(s, dict)), session_id)
    return line_folder(build_session_export(window.db, first), folder)


def line_summary(window, opener=None) -> Optional[Path]:
    """The line is over (or stopped): one general report of its runs, with each test's report again (owner,
    2026-11-04). Nothing for fewer than two runs."""
    sessions, window.line_sessions = getattr(window, "line_sessions", None), None
    failed = [s for s in sessions or [] if isinstance(s, dict)]     # games that stored no run
    sessions = [s for s in sessions or [] if not isinstance(s, dict)]
    # shortcut: a line where every game failed gets no general report (it needs one session for the PC section)
    if not sessions or len(sessions) + len(failed) < 2:
        return None
    from app.export import build_session_export
    from app.report_set import write_line_summary
    from app.ui import reports_folder
    folder = reports_folder.folder(window)
    if folder is None:
        return None
    try:
        path = write_line_summary([build_session_export(window.db, sid) for sid in sessions], folder, failed)
    except Exception as e:
        logger.exception("Could not write the general report")
        window.status_label.setText(f"{window.status_label.text()}  The general report could not be written: {e}")
        return None
    window.last_report_path = path
    window.status_label.setText(f"{window.status_label.text()}  General report: {path}")
    window.tests_page.offer_report(lambda: (opener or open_report)(path))
    (opener or open_report)(path)
    return path


def _report_link(window) -> str:
    """The last report on the remote page, while remote mode is on for the network (it asks for the code there)."""
    server = getattr(getattr(window, "remote", None), "server", None)
    if server is None or not server.running() or server.local_only:
        return ""
    address = server.phone_address()
    return address + "report" if address else ""


def line_next(window, stopped: bool = False, start=None):
    """The run before is over: the next test in line starts (after the run's own callbacks are done). A stopped
    run ends the line: what you stop, the tests after it do not start."""
    line = getattr(window, "run_line", None)
    if not line:
        line_progress.show(window)
        _end_helper(window)             # the line is over: the administrator helper of a games line ends
        line_summary(window)
        notify.run_over(stopped, _report_link(window))
        return
    if stopped:
        _end_helper(window)
        names = ", ".join(w.name for w in line)
        line.clear()
        line_progress.show(window)
        window.status_label.setText(f"{window.status_label.text()} Stopped: the tests in line were not started "
                                    f"({names}).".strip())
        line_summary(window)
        notify.run_over(True)
        return
    notify.next_in_line()
    when_free(window, start or start_waiting)


def _shutdown_box(window):
    return getattr(getattr(window, "tests_page", None), "shutdown_box", None)


def tick_shutdown(window, on: bool = True) -> None:
    """The run dialog's (or the phone's) "shut down when it ends" ticks the box on the Tests screen."""
    box = _shutdown_box(window)
    if box is not None and box.isEnabled():
        box.setChecked(on)


def wants_shutdown(window, choice=None) -> bool:
    """The box on the Tests screen as it is when the run ends (owner, 2026-10-24: ticked in the middle of a
    run, or unticked); without that screen, the run's own choice."""
    box = _shutdown_box(window)
    if box is None:
        return bool(getattr(choice, "shutdown_after", False))
    return box.isChecked() and box.isEnabled()


def shutdown_when_done(window, session_id, summary, report) -> bool:
    """The box is ticked and a run is over: with tests in line the last of them decides (the box is read again
    then); else the shutdown (once every result and report is saved, 60 s to cancel). True when handed on."""
    if getattr(window, "run_line", []):
        window.status_label.setText(f"{window.status_label.text()}  The computer shuts down after the tests in "
                                    f"line.")
        return False
    from app.ui import shutdown_after
    return shutdown_after.after_run(window, session_id, summary, report)


def when_free(window, start, tries: int = 120):
    """The run's "finished" comes just before its thread ends: wait for it (half a second at a time, a minute)."""
    if running(window) and tries > 0:
        QTimer.singleShot(500, lambda: when_free(window, start, tries - 1))
    else:
        QTimer.singleShot(0, lambda: start(window))


def start_waiting(window, opener=open_report) -> bool:
    """Start the first test in line (the next ones follow it). False when none started."""
    line = getattr(window, "run_line", [])
    while line and not running(window):
        w = line.pop(0)
        frame = getattr(window, "frame_panel", None)
        if frame is not None:
            frame.user_stopped = False          # a Stop of an earlier game is not this one's
        started = begin(window, w.prepared, opener, after=lambda stopped: line_next(window, stopped))
        stopped = getattr(frame, "user_stopped", False)     # asked first: the screen can still be busy with the last game
        if started and window.tests_page.busy and not stopped:
            return True
        if stopped:
            line_progress.over(window, None, stopped=True)
            line_next(window, stopped=True)     # owner 2026-12-15: Stop in its rest check ends the line, not one game
            return False
        line_progress.over(window, None)
        window.status_label.setText(f"{w.name} (in line) did not start.")
        notify.failed(w.name, "it did not start")
    if not line and not running(window):
        line_progress.show(window)
        _end_helper(window)
    if not running(window):
        notify.run_over(link=_report_link(window))
    return False


def resume_line(window, opener=open_report) -> bool:
    """A line of tests cut short goes on in its own session, as a run from this screen: progress, Stop, each test's
    report, the library (Dragon Q8B, 2026-12-28: its Resume button was on a screen that is hidden since the new look)."""
    if running(window) or window.tests_page.busy:
        return False
    panel = window.automation_panel
    what = panel.ask_to_resume()
    if what is None:
        return False
    ids = {wl.id for wl in what["left"]}
    return launch(window, [e for e in window.tests_page.entries if e.id in ids], RunChoice(0, 0, 0), opener,
                  start=lambda: panel.run_resumed(what))


def launch(window, automatic: List[TestEntry], choice: RunChoice, opener=open_report,
           confirm=None, tools_ready: bool = False, after=None, settings: Optional[Dict[str, dict]] = None,
           shown: str = "", start: Optional[Callable[[], bool]] = None) -> bool:
    """Start the plan of automatic tests; the report is written (and opened) when it ends. shown: the game settings
    it runs with, for the line's progress. start: what starts it instead (an interrupted plan resumed)."""
    panel = window.automation_panel
    from app.ui import folder_check, reports_folder
    folder_check.look(window)           # owner 2026-12-27: a share lost since the start is said on the phone
    folder = reports_folder.folder(window)
    result: dict = {}
    if getattr(choice, "shutdown_after", False):
        tick_shutdown(window)

    written, seen = set(), {"now": None}

    def step_report(done: int, total: int, text: str):
        """Several tests: each test's report is saved in the run's folder once it is over (not opened; only the
        final report opens at the end)."""
        from app.export import build_session_export
        from app.report_set import finished_tests, test_of_step, write_test_report
        now = test_of_step(text)
        data_dir = getattr(getattr(window, "frame_panel", None), "data_dir", None)
        if data_dir and panel.last_session_id is not None:      # a run cut short is added at the next app start
            from app.library.sync import mark_running
            mark_running(data_dir, panel.last_session_id)
        if len(getattr(panel, "plan_workloads", automatic)) < 2:
            return                              # one test (until one is queued): only the final report
        if folder is None or panel.last_session_id is None or now == seen["now"] or text.startswith("Pause"):
            return                              # the same test still going on: nothing new is over
        seen["now"] = now
        export = build_session_export(window.db, panel.last_session_id)
        over = [name for name in finished_tests(export, text) if name not in written]
        for name in over:
            write_test_report(export, folder, name)
            written.add(name)

    def finished(session_id: int, text: str):
        stopped = bool(getattr(getattr(panel, "last_summary", None), "stopped", False))
        typed = (len(automatic) == 1 and automatic[0].waits_for_typed_score() and not stopped
                 and not printed_score(window.db, session_id, automatic[0].id))
        # a score still to be typed: the report is saved but opens only once the scores are in (owner, Fedora s10
        # 2026-11-19: a report of "invalid" runs opened before the scores were typed)
        # owner 2026-12-21: in a line of games only the general report opens (Cyberpunk's opened on its own)
        report = written_report(session_id, text,
                                show=not typed and getattr(window, "line_sessions", None) is None)
        from app.library.sync import after_run
        after_run(window, session_id)           # the results library (in the background; never raises)
        _line_session(window, session_id)
        line_progress.over(window, session_id, stopped)
        go_on = after or (lambda s: line_next(window, s))           # the tests in line
        if typed:
            if typed_followup(window, automatic[0], session_id, opener, after=go_on) is None:
                go_on(False)                    # no score to type: the line goes on
        else:
            go_on(stopped)
        if wants_shutdown(window, choice):
            shutdown_when_done(window, session_id, panel.last_summary, report)

    def written_report(session_id: int, text: str, show: bool = True) -> Optional[Path]:
        panel.on_step_report = None
        done, total, _ = panel.step
        first = text.splitlines()[0]
        result["final"] = (done, total, first)
        window.status_label.setText(first)
        if folder is None:
            return None
        try:
            path = write_report(window.db, session_id, _report_root(window, session_id, folder))
        except Exception as e:
            logger.exception("Could not write the report")
            result["final"] = (done, total, f"{first} The report could not be written: {e}")
            window.status_label.setText(f"Session #{session_id} done; the report could not be written: {e}")
            return None
        # owner 2026-12-08: short lines; Open report beside it opens the report, its file name is not needed here
        note = run_again_note(window.db, session_id).strip()
        result["final"] = (done, total, first + (f"\n{note}" if note else ""))
        window.last_report_path = path
        window.status_label.setText(f"Session #{session_id} done. Report: {path}")
        window.tests_page.offer_report(lambda: opener(path))
        if show:
            opener(path)
        return path

    panel.on_plan_finished = finished
    panel.on_step_report = step_report
    line_progress.started(window, automatic, shown, new=after is None)
    started = start() if start is not None else panel.start_plan(
        tools_ready=tools_ready, workloads=[e.ref for e in automatic],
        profile=plan_profile(window.selected_profile(), choice), extra_runs=choice.extra_runs,
        confirm=confirm, **({"settings": settings} if settings else {}))
    # owner 2026-12-22: LibreHardwareMonitor starting first is a run on its way, not a refused one (Cyberpunk, first
    # in a line of 4 games, ran and the 3 others were dropped)
    waiting = not started and panel.lhm.active()
    if waiting:
        def not_started():                     # cancelled after all: the line ends like a stopped one
            panel.on_plan_finished = panel.on_step_report = None
            line_progress.over(window, None, stopped=True)
            (after or (lambda s: line_next(window, s)))(True)
        panel.on_not_started = not_started
    if started or waiting:
        # stay on the Tests screen: green bar, percent and Stop there (Ctrl+Shift+X still works)
        # Skip also when other tests wait in line after it (owner, 2026-11-19: Cyberpunk, a script game, ran alone
        # in its plan with games in line, and only Stop or Ctrl+Shift+X could end it)
        window.tests_page.watch(lambda: plan_state(panel, result), panel.emergency_stop,
                                skip=panel.skip_test if len(automatic) > 1 or getattr(window, "run_line", [])
                                else None, line=True)
    else:
        panel.on_plan_finished = None          # cancelled; a later plan must not open this report
        panel.on_step_report = None
    return started or waiting


RESULT_PAGE = re.compile(r"https://browser\.geekbench\.com/(?:v\d+/(?:cpu|gpu|compute)|ai/v\d+)/\d+(?![\w/?])")


def not_sure_enough(db, session_id: int, test_id: str) -> str:
    """"Half Precision: average known only to ±7.0%" when the typed scores of a test need more runs, by the same rule
    as the runs whose score the app reads (runner.least_sure); "" when they do not, or with fewer than 3 runs."""
    from app.automation.cli_workload import WorkloadResult
    from app.automation.runner import least_sure
    from app.stats import AVERAGE_WITHIN
    typed = [WorkloadResult(status="completed", score=r["score"], unit=r["unit"], metrics=db.get_result_metrics(r["id"]))
             for r in db.get_runs(session_id, test_id, include_test=True)
             if r["is_manual"] and r["status"] == "completed" and r["score"] is not None]
    if not typed:
        return ""
    label, margin = least_sure(test_id, typed)
    return f"{label + ': ' if label else ''}average known only to ±{margin:.1f}%" if margin > AVERAGE_WITHIN else ""


def _typed_before(db, session_id: int, test_id: str) -> dict:
    """{metric name, "" for the score: [values]} of the scores of this test typed in this session so far."""
    out = {}
    for r in db.get_runs(session_id, test_id, include_test=True):
        if r["is_manual"] and r["status"] == "completed" and r["score"] is not None:
            out.setdefault("", []).append(r["score"])
            for key, value in db.get_result_metrics(r["id"]).items():
                if key.endswith("_score"):
                    out.setdefault(key, []).append(value[0])
    return out


def ask_more(window, name: str, why: str, nth: int) -> bool:
    from app.stats import AVERAGE_WITHIN
    from app.ui.automation_panel import EXTRA_RUNS
    from app.ui.long_question import ask_buttons
    return ask_buttons(window, "One more run?", f"{name}\n\n{why} (limit ±{AVERAGE_WITHIN:g}%).\n\n"
                       f"One more run makes it surer (extra run {nth} of {EXTRA_RUNS}). You type its score after it. "
                       "The PC is checked for 30 s first: do not use it until the run ends.",
                       [("Run once more", True), ("Keep these scores", False)]) is True


def run_more(window, entry: TestEntry, session_id: int, why: str, nth: int, opener, after, show) -> None:
    """One more run of a typed-score test in its session; then its own score is typed. show(): opens the report as it
    is, when the run did not start or left no page."""
    panel, result = window.automation_panel, {}
    rows = window.db.get_runs(session_id, entry.id, include_test=True)
    run = max((r["run_index"] or 0) for r in rows if not r["is_warmup"]) + 1

    def not_started():
        panel.on_plan_finished = None
        show()
        if after is not None:
            after(True)

    def finished(sid: int, text: str):
        done, total, _ = panel.step
        result["final"] = (done, total, text.splitlines()[0])
        stopped = bool(getattr(panel.last_summary, "stopped", False))
        if stopped or typed_followup(window, entry, sid, opener, after=after, run=run, nth=nth, why=why,
                                     earlier=show) is None:
            show()
            if after is not None:
                after(stopped)
    panel.on_plan_finished = finished
    started = panel.run_once_more(session_id, entry.ref, run)
    if not started and not panel.lhm.active():
        not_started()
        return
    if not started:
        panel.on_not_started = not_started
    window.tests_page.watch(lambda: plan_state(panel, result), panel.emergency_stop)


def printed_score(db, session_id: int, test_id: str) -> bool:
    """The program gave the score itself after all (Geekbench 7 on Windows ARM: 7.0.0 printed only the link, newer ones
    are not known): nothing is left to type."""
    try:
        runs = [r for r in db.get_runs(session_id, test_id) if not r.get("is_warmup") and not r.get("is_manual")]
    except Exception:
        logger.exception("Could not read the runs back")
        return False
    return bool(runs) and all(r.get("status") == "completed" and r.get("score") is not None for r in runs)


def _result_pages(db, session_id: int, test_id: str, run: Optional[int] = None) -> dict:
    """{result page: run number} of the counted runs of a test (of one run)."""
    try:
        rows = db.get_runs(session_id, test_id, include_test=True)
    except Exception:
        logger.exception("Could not read the run back")
        rows = []
    return {m: r.get("run_index") for r in rows if not r.get("is_warmup") and run in (None, r.get("run_index"))
            for m in RESULT_PAGE.findall(" ".join(str(v) for v in dict(r).values() if v))}


def _ask_typed(window, entry: TestEntry, session_id: int, pages: List[str], ask=None, **more):
    metric = getattr(entry.ref, "typed_metric", None)
    main = getattr(entry.ref, "typed_main", None)       # (metric, label) of the score itself, when it has a name
    return (ask or _ask_scores)(window, entry.name, f"#{session_id}", len(pages), pages, **more,
                                **({"metric": metric} if metric else {}), **({"score_label": main[1]} if main else {}))


def _store_typed(window, entry: TestEntry, session_id: int, run_of: dict, values: dict, said: str = "") -> bool:
    """One typed score per run, as manual entries next to the runs, with what was read during them."""
    from app.trust import TWICE
    pages, main = list(run_of), getattr(entry.ref, "typed_main", None)
    try:
        for n, score in values.get("runs") or list(enumerate(values["scores"])):
            result_id = window.db.create_result(
                session_id, entry.id, getattr(entry.ref, "benchmark_type", "cpu"), score, values["unit"],
                benchmark_version=entry.ref.version(), is_manual=True, status="completed", is_warmup=False,
                run_index=run_of[pages[n]] or n + 1, note="; ".join(x for x in (
                    said, values["note"], getattr(entry.ref, "typed_note", None), values.get("twice") and TWICE,
                    f"typed from {pages[n]}") if x))
            extra = dict((values.get("metrics") or {}).get(n) or {}, **({main[0]: score} if main else {}))
            if extra:
                window.db.save_result_metrics(result_id, {k: (v, values["unit"]) for k, v in extra.items()})
    except Exception as e:
        logger.exception("Could not save the typed score")
        window.status_label.setText(f"The score was NOT saved: {e}")
        return False
    try:
        from app.library import readings
        readings.add_to_typed(window.db, session_id, entry.id,
                              getattr(getattr(window, "automation_panel", None), "output_root", None))
    except Exception:                       # the scores are in: a report without readings beats none
        logger.exception("Could not store the readings of the typed runs")
    return True


def typed_followup(window, entry: TestEntry, session_id: int, opener=None, ask=None, after=None,
                   run: Optional[int] = None, nth: int = 0, why: str = "",
                   earlier=None) -> Optional[List[str]]:
    """A workload whose score is typed (Geekbench 6 on Linux): the result page of each run opens, then "Enter the
    scores..." stores one typed score per run in the same session, as manual entries next to the runs, and writes
    the report again (with their average). The result pages, or None when the runs left none. While the average is
    not sure enough, one more run is offered, twice at most (owner 2026-12-25); run, nth, why: that run's number, which
    extra run it is and why it was added; earlier(): the report of the scores typed before it."""
    run_of = _result_pages(window.db, session_id, entry.id, run)
    pages = list(run_of)
    if not pages:
        window.status_label.setText(f"{entry.name} left no result page to read its score from.")
        return None
    # the note goes now, after an extra run too, not once the scores are typed; no link: the report has no result yet
    # (owner 2026-12-27)
    notify.run_over()
    from app.ui.automation_panel import EXTRA_RUNS
    for page in pages:
        window.tests_page.open_url(page)
    more = {}                               # typed: the scores are in; why: one more run is needed

    def record():
        # an extra run's scores are checked against the runs typed before it
        before = {} if not nth else {"earlier": _typed_before(window.db, session_id, entry.id)}
        values = _ask_typed(window, entry, session_id, pages, ask, **before)
        if values is None:
            return False                    # Cancel: they can still be entered
        if not _store_typed(window, entry, session_id, run_of, values,
                            f"Extra run: {why}, extra run {nth} of {EXTRA_RUNS}" if nth else ""):
            return None
        if nth < EXTRA_RUNS:
            try:
                more["why"] = not_sure_enough(window.db, session_id, entry.id)
            except Exception:
                logger.exception("Could not judge the typed scores")
        more["typed"] = True
        return None if more.get("why") else show()      # else once the question below is answered

    def show():
        """Once no other run follows: written with all of them."""
        return show_typed(window, session_id, entry.id, opener)

    def then(stopped: bool):
        if more.get("why") and not stopped and ask_more(window, entry.name, more["why"], nth + 1):
            when_free(window, lambda w: run_more(w, entry, session_id, more["why"], nth + 1, opener, after, show))
            return
        if more.get("why"):
            show()
        elif earlier is not None and not more.get("typed"):
            earlier()                       # the extra run's score was not typed: the first ones stand
        if after is not None:
            after(stopped)
    window.tests_page.offer_record(f"{entry.name} finished: the score of each run is on the page that opened "
                                   f"({len(pages)} page(s)). Enter them now, or press "
                                   "Stop and enter them later in Results > My runs.", record, then)
    return pages


def show_typed(window, session_id: int, test_id: str, opener=None):
    """Typed scores into the library, and the run's report written again and opened."""
    from app.library.sync import after_run
    after_run(window, session_id)       # typed after the run ended: sent again (GEEKOM s31, 2026-11-18)
    from app.ui import reports_folder
    folder = reports_folder.folder(window)
    if folder is None:
        return None
    path = write_report(window.db, session_id, folder, only=test_id, again=True)    # the run's report, again
    window.tests_page.offer_report(lambda: (opener or open_report)(path))
    (opener or open_report)(path)
    return path


def enter_scores(window, session_id: int, test_id: str, opener=None, ask=None, name: Optional[str] = None):
    """Results > My runs (owner 2026-12-25): the typed scores of a test corrected, or entered when they were not. The
    report's path (True without one); None when nothing changed. A saved score is never overwritten: the right one is a new row that
    names the row it replaces and what it said, so the first number can always be read."""
    db = window.db
    entry = next((e for e in window.tests_page.entries if e.id == test_id), None)
    ref = getattr(entry, "ref", None)
    typed = [r for r in db.get_runs(session_id, test_id, include_test=True)
             if r["is_manual"] and r["status"] == "completed" and r["score"] is not None]
    if not typed:
        run_of = _result_pages(db, session_id, test_id)         # never typed: Cancel, Stop, or the app was closed
        values = _ask_typed(window, entry, session_id, list(run_of), ask) if entry and run_of else None
        saved = values is not None and _store_typed(window, entry, session_id, run_of, values)
        return (show_typed(window, session_id, test_id, opener) or True) if saved else None
    from datetime import date
    from app.trust import TWICE
    metric, main = getattr(ref, "typed_metric", None), getattr(ref, "typed_main", None)
    keys = [k for k, _ in ([metric] if metric and isinstance(metric[0], str) else metric or ())]
    kept = [db.get_result_metrics(r["id"]) for r in typed]
    saved = {(n, ""): r["score"] for n, r in enumerate(typed)}
    saved.update({(n, k): m[k][0] for n, m in enumerate(kept) for k in keys if k in m})
    checked = all(TWICE in str(r["note"] or "") for r in typed)
    pages = [(RESULT_PAGE.findall(str(r["note"] or "")) or [None])[-1] for r in typed]
    from app.pro import pugetbench, threedmark
    which = {"tests": threedmark.TESTS, "test": test_id} if threedmark.is_one(test_id) else {}
    said = pugetbench.from_note(typed[-1]["note"]) if pugetbench.name_of(test_id) else None
    if said is not None:
        which = {"puget": True, "puget_version": said.get("PugetBench version"), "puget_saved": said,
                 "application": pugetbench.name_of(test_id).removeprefix("PugetBench ")}
    values = (ask or _ask_scores)(window, entry.name if entry else name or test_id, f"#{session_id}", len(typed), pages, **which,
                                  saved=saved, checked=checked, unit=typed[0]["unit"], **({"metric": metric} if metric else {}),
                                  **({"score_label": main[1]} if main else {}))
    if values is None:
        return None
    labels, changed = {**{k: name for k, name in ([metric] if keys and isinstance(metric[0], str) else metric or ())},
                       "": main[1] if main else "Multi-Core" if keys == ["single_core_score"] else "Score"}, 0
    today = date.today().isoformat()
    now_id = values.get("benchmark_name") or test_id
    if which and now_id != test_id and len(values["runs"]) < len(typed):
        raise ValueError("every run needs its score when the test is changed")
    for n, score in values["runs"]:
        r, new = typed[n], {"": score, **((values.get("metrics") or {}).get(n) or {})}
        was = [f"{labels[k]} was {saved[n, k]:,.10g}" if (n, k) in saved else f"{labels[k]} was empty"
               for k, v in new.items() if saved.get((n, k)) != v]
        old = str(r["note"] or "")
        if now_id != test_id:
            was.append(f"the test was {pugetbench.name_of(test_id) or dict(threedmark.TESTS).get(test_id, 'not named')}")
        version = values.get("benchmark_version") or r["benchmark_version"]
        if said is not None:            # its version and preset are part of what is corrected
            before, now = pugetbench.from_note(old), pugetbench.from_note(values["note"])
            was += [f"{k} was {before.get(k) or 'empty'}" for k in pugetbench.KEYS[2:] if before.get(k) != now.get(k)]
            old = "; ".join(p for p in old.split("; ") if p.partition(": ")[0] not in pugetbench.KEYS)
        if not was and TWICE in str(r["note"] or "") and values["unit"] == r["unit"]:
            continue
        if values["unit"] != r["unit"]:
            was.append(f"the unit was {r['unit']}")
        page = f"typed from {pages[n]}" if pages[n] else None
        note = "; ".join(x for x in (
            *(p for p in old.split("; ") if p and p not in (TWICE, page)), values["note"],
            (f"Corrected {today}: {', '.join(was)}" if was else f"Typed again {today}: the same")
            + f" (replaces result {r['id']})", TWICE, page) if x)
        numbers = {**kept[n], **{k: (v, values["unit"]) for k, v in new.items() if k}}
        if main:
            numbers[main[0]] = (score, values["unit"])
        series = db.get_result_series(r["id"])
        result_id = db.create_result(session_id, now_id, r["benchmark_type"], score, values["unit"],
                                     benchmark_version=version, is_manual=True, status="completed",
                                     is_warmup=False, run_index=r["run_index"], note=note,
                                     duration_seconds=r["duration_seconds"])
        # the same run, only its typed numbers change: what was read during it stays with it
        db.save_result_metrics(result_id, numbers)
        db.save_result_series(result_id, {k: (s["unit"], s["points"]) for k, s in series.items()})
        changed += 1
    if changed and which:
        threedmark.name_test(db, session_id, now_id)
        pugetbench.name_test(db, session_id, now_id, values.get("benchmark_version"))
    return (show_typed(window, session_id, now_id, opener) or True) if changed else None


def record_scores(window, bm, count: int, ask=None, since=None, power=None,
                  save_now=None) -> Optional[int]:
    """Ask for the scores of `count` runs and store each one as a measured MANUAL run; the session id, or None.
    since: when the program was started; 3DMark's own files give the scores of the runs after it, nothing is typed.
    power: read then (app/by_hand.read_power); it is read again once the scores are here."""
    from app.pro import pugetbench, threedmark
    label = f"#{window.current_session_id}" if window.current_session_id else "new session"
    which = {"tests": threedmark.TESTS} if bm.name == threedmark.LIBRARY_ID else {}
    saved = threedmark.saved_since(since) if which and since else []
    if saved:
        found = Counter(run["name"] for run in saved)
        if max(found.values()) < count and not (save_now or _save_fewer)(window, found, count):
            return None                     # still running: the bar keeps waiting (owner 2026-12-31)
        return _store_saved(window, bm, saved, power)
    values = (ask or _ask_scores)(window, bm.display_name, label, count, puget=bm.name == pugetbench.LIBRARY_ID,
                                  puget_version=bm.version, **which)
    if values is None:
        return None
    sid = window._ensure_session()
    if sid is None:
        window.run_log.append("No database available; result not saved.")
        return None
    name = values.get("benchmark_name") or bm.name           # PugetBench: one test per application
    try:
        store = _store_by_hand(window.db, power)
        first = len(window.db.get_runs(sid, name, include_test=True)) + 1
        for n, score in enumerate(values["scores"]):
            store(sid, name, bm.type.value, score, values["unit"],
                  benchmark_version=values.get("benchmark_version") or bm.version,
                  is_manual=True, status="completed", is_warmup=False, run_index=first + n, note=values["note"])
    except Exception as exc:
        logger.exception("Could not save result")
        window.run_log.append(f"Result NOT saved: {exc}")
        return None
    if which:
        threedmark.name_test(window.db, sid, name)
    elif bm.name == pugetbench.LIBRARY_ID:
        pugetbench.name_test(window.db, sid, name, values.get("benchmark_version"))
    window.run_log.append(f"Saved {len(values['scores'])} measured run(s) of "
                          f"{values.get('display_name') or bm.display_name} in session #{sid} [MANUAL]")
    window.refresh_history_screen()
    from app.library.sync import after_run
    after_run(window, sid)                  # typed scores go to the library too (GEEKOM 3DMark, 2026-11-18)
    return sid


def _save_fewer(window, found, count: int) -> bool:
    """Fewer runs than asked for are in 3DMark's files: go on running them, unless the owner wants only these saved."""
    from PySide6.QtWidgets import QMessageBox
    most = max(found.values())
    names = "\n".join(f"{name}: {n} of {count} runs" for name, n in found.items())
    box = QMessageBox(QMessageBox.Information, "The test is not finished",
                      f"{names}\n\nRun it {count - most} more time{'s' if count - most > 1 else ''} in 3DMark, "
                      "then press Enter the score again.", parent=window)
    go_on = box.addButton("Continue the test", QMessageBox.RejectRole)
    fewer = box.addButton("Save only these", QMessageBox.AcceptRole)
    box.setDefaultButton(go_on)
    box.setEscapeButton(go_on)
    box.exec()
    return box.clickedButton() is fewer


def _store_by_hand(db, start: Optional[dict]):
    """db.create_result, each run with the power it ran on: start as read when the program was started, and now."""
    if start is None:
        return db.create_result
    from app import by_hand
    now = by_hand.read_power()

    def store(*args, note=None, **kwargs):
        result_id = db.create_result(*args, note=by_hand.with_power(note, start, now), **kwargs)
        db.save_result_metrics(result_id, by_hand.metrics(start, now))
        return result_id
    return store


def _store_saved(window, bm, saved: List[dict], power=None) -> Optional[int]:
    """The runs 3DMark saved itself, each under its own test; the session id, or None."""
    from app.pro import threedmark
    sid = window._ensure_session()
    if sid is None:
        window.run_log.append("No database available; result not saved.")
        return None
    try:
        store = _store_by_hand(window.db, power)
        for run in saved:
            store(sid, run["test"], bm.type.value, run["score"], "points", benchmark_version=bm.version,
                  is_manual=True, status="completed", is_warmup=False,
                  run_index=len(window.db.get_runs(sid, run["test"], include_test=True)) + 1,
                  note=f"{threedmark.FROM_FILE}: {run['file']}")
            threedmark.name_test(window.db, sid, run["test"])
    except Exception as exc:
        logger.exception("Could not save result")
        window.run_log.append(f"Result NOT saved: {exc}")
        return None
    for run in saved:
        window.run_log.append(f"3DMark {run['name']}: {run['score']:,.0f} points, read from {run['file']}")
    window.refresh_history_screen()
    from app.library.sync import after_run
    after_run(window, sid)
    return sid


def ask_count(window, name: str) -> Optional[int]:
    """How many times the owner will run a test whose score is typed (owner, 2026-10-21: then one field per run)."""
    from PySide6.QtWidgets import QInputDialog
    count, ok = QInputDialog.getInt(window, f"Run {name}", "How many times will you run it? (one score field per "
                                    "run; the report shows their average)", 3, 1, 10)
    return count if ok else None


def _ask_scores(window, name: str, session_label: str, count: int, links=(), puget=False, puget_version=None,
                metric=None, score_label=None, earlier=None, unit="points", saved=None, checked=False, **which):
    from app.ui.record_dialog import ScoresDialog
    dialog = ScoresDialog(name, session_label, count, unit or "points", links, puget, puget_version, window, metric=metric,
                          score_label=score_label or ("Multi-Core" if metric and metric[0] == "single_core_score"
                                                         else "score"), earlier=earlier, saved=saved,
                          checked=checked, **which)
    return dialog.values if dialog.exec() == QDialog.Accepted else None


def record_and_report(window, entry: TestEntry, opener=None, count: int = 1, since=None, power=None) -> Optional[Path]:
    """The typed scores are stored, then the session's report is written and opened (PugetBench gets its own
    section there)."""
    from app.ui import reports_folder
    reports_folder.choose(window)                  # the first time: where all reports go
    before = max((r["id"] for r in window.db.get_runs(include_test=True)), default=0) if since and window.db else 0
    sid = record_scores(window, entry.ref, count, since=since, power=power)
    folder = reports_folder.folder(window)
    if sid is None:
        return False                    # Cancel, or not saved: the scores can still be entered
    if folder is None:
        return None
    try:
        from datetime import datetime
        runs = window.db.get_runs(sid, include_test=True)
        # two of 3DMark's tests can end together: a report each
        new = [r["benchmark_name"] for r in sorted(runs, key=lambda r: r["id"]) if since and r["id"] > before]
        latest = max(runs, key=lambda r: r["id"])["benchmark_name"] if runs else None
        paths = [write_report(window.db, sid, folder, only=one, at=datetime.now().isoformat(timespec="seconds"))
                 for one in dict.fromkeys(new) or [latest]]
        path = paths[-1]
    except Exception as e:
        logger.exception("Could not write the report")
        window.status_label.setText(f"The score was saved; the report could not be written: {e}")
        return None
    opener = opener or open_report
    window.status_label.setText(f"Score saved in session #{sid}. Report: {path}")
    window.tests_page.offer_report(lambda: opener(path))
    for one in paths:
        opener(one)
    return path


def game_report(window, session_id: Optional[int], summary, opener=None) -> Optional[Path]:
    """A Steam game run from the Tests screen: its report, written and opened like a plan's (owner, 2026-10-23:
    Shadow of the Tomb Raider ran and no report came). Nothing when no run was stored."""
    from app.automation.runner import RunSummary
    from app.ui import reports_folder
    if session_id is None or not isinstance(summary, RunSummary) or not summary.records:
        return None
    folder = reports_folder.folder(window)
    if folder is None:
        return None
    try:
        path = write_report(window.db, session_id, _report_root(window, session_id, folder))
    except Exception as e:
        logger.exception("Could not write the report")
        window.status_label.setText(f"Session #{session_id} done; the report could not be written: {e}")
        return None
    opener = opener or open_report
    window.last_report_path = path
    window.status_label.setText(f"Session #{session_id} done. Report: {path}")
    note = run_again_note(window.db, session_id)
    frame = getattr(window, "frame_panel", None)
    if note and frame is not None:                  # the game's last line on the Tests screen and the phone
        frame.status_label.setText(frame.status_label.text() + note)
        if getattr(window.tests_page, "get_state", None) is not None:
            window.tests_page.refresh_progress()
    window.tests_page.offer_report(lambda: opener(path))
    if getattr(window, "line_sessions", None) is None:     # owner 2026-12-21: in a line only the general report opens
        opener(path)
    return path


def start_other(window, entry: TestEntry, choice: Optional[RunChoice] = None, after=None,
                confirmed: bool = False, settings: str = "", shown: str = "") -> bool:
    """One assisted or manual test: hand it to the flow that already runs it. With a choice from the run
    dialog, a Steam game uses its counts and the preset saved for it (no settings window)."""
    if window.automation_panel.is_running() or window.frame_panel.is_running():
        QMessageBox.information(window, "Run tests", "A run is already going on; wait for it or stop it first.")
        return False
    from app.ui import folder_check
    folder_check.look(window)
    if entry.source == "steam":
        game = entry.ref if isinstance(entry.ref, dict) and entry.ref.get("store") == "steam" else None
        frame = window.frame_panel
        if game is None:
            return False
        frame.refresh_games()
        if not frame.select_game(game["app_id"]):
            QMessageBox.information(window, "Run tests", f"{game['name']} is not fully installed.")
            return False
        skipped = []

        def game_over(sid, summary):
            report = game_report(window, sid, summary)
            if sid is not None:     # a game's results go to the library too, like the Tests screen's (2026-11-13)
                from app.library.sync import after_run
                after_run(window, sid)
            # owner 2026-12-15: Stop ends the whole line; a stop before the runner began gives a text summary
            stop_event = getattr(getattr(frame, "worker", None), "stop_event", None)
            stopped = (bool(getattr(summary, "stopped", False))
                       or bool(stop_event is not None and stop_event.is_set())) and not skipped
            if getattr(summary, "records", None):
                _line_session(window, sid)
            else:                               # no run stored: the general report still names it (owner, 2026-11-04)
                why = getattr(frame.worker, "capture_message", "") or str(summary or "") or "no run stored"
                why = why[len("failed: "):] if why.lower().startswith("failed: ") else why
                _line_session(window, {"title": entry.name + (f" ({settings})" if settings else ""), "passed": False, "skipped": "", "runs": "no run stored",
                                       "result": f"FAILED: {why}"[:400], "time": "", "seconds": None})
            line_progress.over(window, sid if getattr(summary, "records", None) else None, stopped, bool(skipped))
            (after or (lambda s: line_next(window, s)))(stopped)
            if wants_shutdown(window, choice):
                shutdown_when_done(window, sid, summary, report)
        frame.on_game_finished = game_over
        frame.rest_ids = [entry.id]             # its dot blinks while the PC is measured at rest
        line_progress.started(window, [entry], shown or settings, new=after is None)
        frame.on_not_started = None
        if choice is None:
            frame.benchmark_game()
        else:
            frame.benchmark_game(ask_settings=False, counts=(choice.warmup_runs, choice.repetitions),
                                 confirmed=confirmed)
        installing = getattr(frame, "installing", lambda: False)
        if frame.is_running() or frame.lhm.active() or installing():
            def game_state() -> RunState:      # a game on its own gets its blinking dot too (owner, 2026-10-22)
                busy = installing()             # owner 2026-12-15: the tool it needs installs first (blue dot)
                left = getattr(frame, "rest_left", None)     # owner 2026-12-21: the rest check before it
                # owner 2026-12-21: during the rest check its mark and text came and went each second, not only the dot
                running = frame.is_running() or frame.lhm.active() or busy or left is not None
                text = f"Measuring the PC at rest before the run: {left} s left..." if left else frame.status_label.text()
                text = f"{settings}: {text}" if settings else text      # which of the game's settings runs now
                return RunState(running, *line_count(window, running), text,
                                marks={entry.id: "installing" if busy else "running"} if running else {},
                                counts="game")

            def skip_game():                    # owner, 2026-11-04: as Skip in a plan; the line goes on
                skipped.append(True)
                frame.emergency_stop()
            def not_started():      # TUF A15, 2026-12-30: refused after a wait, its line stayed and joined the next
                frame.on_game_finished = None
                line_progress.over(window, None, stopped=True)
                (after or (lambda s: line_next(window, s)))(True)
            if not frame.is_running():
                frame.on_not_started = not_started
            window.skip_game = skip_game
            window.tests_page.watch(game_state, frame.emergency_stop,
                                    skip=skip_game if getattr(window, "run_line", []) else None, skip_what="game",
                                    line=True)
        else:
            frame.on_game_finished = None      # it never started: a later game must not open this report
        return True
    if entry.source == "library":
        count = ask_count(window, entry.name)
        return count is not None and start_library(window, entry, count, after)
    return False


def start_library(window, entry: TestEntry, count: int, after=None) -> bool:
    """A test that needs you: its app opens, you run it and type its scores (then the line goes on)."""
    from datetime import datetime
    from app import by_hand
    since, power = datetime.now(), by_hand.read_power()
    window._on_launch_clicked(entry.ref)
    times = "once" if count == 1 else f"{count} times"
    from app.pro.threedmark import LIBRARY_ID
    own = " The app reads them from 3DMark's result files when it finds them." if entry.id == LIBRARY_ID else ""
    window.tests_page.offer_record(f"{entry.name} was started. Run its benchmark {times}, then enter the "
                                   f"score{'s' if count > 1 else ''}.{own}",
                                   lambda: record_and_report(window, entry, count=count, since=since, power=power),
                                   after or (lambda stopped: line_next(window, stopped)))
    return True
