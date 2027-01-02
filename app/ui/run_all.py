"""Run all tests (Tests screen): first the tests that are not installed, then everything together.

1. Every missing test this computer can install with one click (app/install/plans.py: winget on Windows, the
   distribution's package manager on Linux, the vendor's pinned file for Blender and V-Ray) is checked in the background: winget says what it would download
   (URL, size, SHA256; a URL off the vendor's host is refused), Linux gets its exact commands.
2. One question: how many, how big, and what needs a decision of its own (models that most likely do not fit,
   makers' licenses); every address, checksum and command is behind "Show details". Install and run / Run only what is
   installed / Cancel.
3. Install and run: everything the run would ask is asked now, before the downloads (the run dialog, the AI test's
   settings, LibreHardwareMonitor), so nobody has to come back when they end (owner 2026-12-24: several windows came
   after the downloads, then the whole run started).
4. Install: one after the other in the background (each installer may show UAC; Linux asks for one password at the
   start, app/install/one_password.py);
   one that fails is reported and the others go on. Then the app scans again and, once the scan is done, starts
   the tests that were chosen and can run.
Missing Steam games are not downloaded here (Steam's own dialog, often tens of GB): the question names them.

Install selected (owner, 2026-10-20: tick several tests that are not installed, install them all with one button):
the same flow with install_only, which asks only Install them / Cancel and runs nothing after the scan.
"""

import dataclasses
import logging
import re
import threading
from typing import Callable, Dict, List, Optional, Sequence, Set, Tuple

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QMessageBox

from app.catalog import MISSING, TestEntry
from app.install import direct, plans, winget
from app.short_text import with_details
from app.ui.install_flow import LINE_KINDS, QUEUE_KINDS
from app.ui.long_question import Card, ask_buttons
from app.ui.tests_page import RunState, install_plan, program_key, text_share, with_install_dot

logger = logging.getLogger(__name__)

INSTALL, INSTALLED_ONLY = "install", "installed_only"
BLENDER_CONTENT = 1.5e9             # what Blender's launcher downloads after its own file (app/pro/blender_benchmark.py)


def ask_choice(parent, text: str, install_only: bool = False, cards: Sequence[Card] = ()) -> Optional[str]:
    """`cards`: what the owner decides on its own; each card's `ticked` holds the answer."""
    if install_only:
        return ask_buttons(parent, "Install selected tests", text, [("Cancel", None), ("Install", INSTALL)], 1, cards)
    return ask_buttons(parent, "Run all tests", text, [("Cancel", None), ("Run installed only", INSTALLED_ONLY),
                                                       ("Install and run", INSTALL)], 2, cards)


def install_key(item) -> tuple:
    """What an install puts on the computer: tests that share a program (PassMark's marks, Cinebench's two runs,
    HandBrake's two encoders) have the same key."""
    return program_key(item.plan, item.entry.id)


class Item:
    """One missing test and what installing it means."""

    def __init__(self, entry: TestEntry, plan: dict):
        self.entry, self.plan = entry, plan
        self.ids = [entry.id]           # with the tests merged into it (one program for several tests)
        self.again = False              # put in line again after its program failed or was skipped in this line
        self.package: Optional[winget.Package] = None
        self.commands: List[List[str]] = []
        self.problem: Optional[str] = None
        self.root_result: Optional[str] = None     # why the line's one system-package call failed (it is not retried)
        self.warning = ""               # an AI model that most likely does not fit here (app/ai/model_fit.py)

    def size(self) -> Optional[float]:
        """Bytes to download, or None when nobody says it before the download."""
        kind, then = self.plan["kind"], self.plan.get("then")
        if kind == "zip":
            return self.plan["size"] + (BLENDER_CONTENT if then == "blender_content" else 0)
        if kind == "lmstudio_app":
            return 1e9
        if kind == "lmstudio":
            from app.ai import model_fit, model_set
            model = model_set.all_models().get(self.plan["test_id"])
            gb = model_fit.size_gb(model[3]) if model else None
            return gb * 1e9 if gb is not None else None
        return self.package.size_bytes if self.package is not None else None

    def line(self) -> str:
        if self.problem:
            return f"- {self.entry.name}: cannot be installed by the app ({self.problem})"
        if self.plan["kind"] == "zip":
            p = self.plan
            text = (f"- {self.entry.name}: {p['product']} {p['version']}, {winget.size_text(p['size'])}, from "
                    f"{p['url']} ({direct.checksum_text(p)[:24]}...)")
            if p.get("then"):
                from app.ui.install_flow import THEN
                text += ". " + THEN[p["then"]][0]()
            return text
        if self.plan["kind"] == "lmstudio_app":
            from app.ai import lmstudio_linux
            url = lmstudio_linux.WINDOWS_SCRIPT_URL if self.plan["windows"] else lmstudio_linux.SCRIPT_URL
            return (f"- LM Studio (for the AI models below): its official install script ({url}), as you; it "
                    "downloads llmster (about 1 GB) from llmster.lmstudio.ai, checked with LM Studio's SHA-512"
                    + ("; first libatomic: " + "; ".join(" ".join(c) for c in self.commands) if self.commands else ""))
        if self.plan["kind"] == "lmstudio":
            from app.ai.model_set import install_text
            first = install_text(self.plan["test_id"], fit=lambda size: "").splitlines()[0].rstrip("?")
            return f"- {self.entry.name}: {first}" + (" (MOST LIKELY DOES NOT FIT: see the warning above)"
                                                      if self.warning else "")
        if self.package is not None:
            p = self.package
            return (f"- {self.entry.name}: {p.name} {p.version} by {p.publisher or 'unknown publisher'}, "
                    f"{winget.size_text(p.size_bytes)}, from {p.url} (SHA256 {p.sha256[:16]}...)"
                    + (f". {winget.compat_pack.TEXT}" if p.compat_pack else ""))
        if self.plan.get("fetch") == "chrome":
            from app.install.chrome_linux import SERVER, TERMS_URL
            return (f"- {self.entry.name}: Google Chrome (stable), the newest from {SERVER}, kept only if size and "
                    f"SHA-256 match Google's package list, then "
                    + {"arch": "unpacked into the app's own folder", "fedora": "dnf installs it"}.get(
                        self.plan.get("family"), "apt installs it") + f" (terms: {TERMS_URL})")
        return (f"- {self.entry.name}: package {self.plan['package']!r} from your distribution "
                f"(not checked on a real {self.plan['family']} machine yet): " + "; ".join(" ".join(c) for c in
                                                                                          self.commands))


def collect(entries: List[TestEntry], host, lms=None) -> Tuple[List[Item], List[str]]:
    """(what to install, missing Steam games) for these tests; one program for several tests is one item. An AI
    model with no LM Studio here gets LM Studio installed first, in the same line (owner, 2026-10-22: "Select all
    not installed" should install everything)."""
    items, steam_missing = [], []
    for e in entries:
        if not (e.compatible and e.state == MISSING):
            continue
        plan = install_plan(e, host)
        if plan is not None and plan["kind"] == "zip":
            same = next((i for i in items if i.plan.get("folder") == plan["folder"]), None)
            if same is None:
                items.append(Item(e, plan))
            else:                           # one program for several tests (Blender CPU and GPU)
                same.entry = dataclasses.replace(same.entry, name=f"{same.entry.name} + {e.name}")
                same.ids.append(e.id)
                if plan.get("then") and not same.plan.get("then"):     # Geekbench CPU + OpenCL: its driver too
                    same.plan = dict(same.plan, then=plan["then"])
        elif plan is not None and plan["kind"] == "linux" and any(i.plan == plan for i in items):
            same = next(i for i in items if i.plan == plan)     # one browser for both web tests
            same.entry = dataclasses.replace(same.entry, name=f"{same.entry.name} + {e.name}")
            same.ids.append(e.id)
        elif plan is not None and plan["kind"] in ("winget", "linux", "lmstudio"):
            items.append(Item(e, plan))
        elif e.source == "steam":
            steam_missing.append(e.name)
    models = [i for i in items if i.plan["kind"] == "lmstudio"]
    if models:
        from app.ui.tests_page import lmstudio_one_click
        if lms is None:
            from app.ai.lmstudio import lms_path as lms
        host = host or plans.this_host()
        if lms() is None and lmstudio_one_click(host):
            app = dataclasses.replace(models[0].entry, id="lmstudio", name="LM Studio")
            items.insert(items.index(models[0]), Item(app, {"kind": "lmstudio_app", "windows": host.os == "windows",
                                                            "family": host.family}))
    return items, steam_missing


def check_items(items: List[Item], describe=winget.describe, linux_commands=plans.linux_commands) -> List[Item]:
    """What each install would download or run (winget is asked: seconds; call it off the Qt thread)."""
    for item in items:
        try:
            if item.plan["kind"] == "zip":
                item.problem = direct.problem(item.plan)
            elif item.plan["kind"] == "lmstudio_app":
                if not item.plan["windows"]:
                    item.commands, item.problem = libatomic_commands(item.plan["family"], linux_commands)
            elif item.plan["kind"] == "lmstudio":
                from app.ai.lmstudio import lms_path
                from app.ai.model_set import fit_warning
                item.warning = fit_warning(item.plan["test_id"])
                first = any(i.plan["kind"] == "lmstudio_app" and not i.problem for i in items)
                item.problem = None if first or lms_path() else ("LM Studio is not installed (Install LM Studio on "
                                                                 "the model's row first)")
            elif item.plan["kind"] == "winget":
                item.package = describe(item.entry.id)
                item.problem = item.package.problem
            else:
                item.commands, item.problem = linux_commands(item.plan["family"], item.plan["package"])
        except Exception as e:          # one broken check must not stop the others
            logger.exception("Install check failed")
            item.problem = str(e)
    return items


LIBATOMIC = {"debian": "libatomic1", "fedora": "libatomic", "arch": "gcc-libs", "suse": "libatomic1"}


def root_packages(items: List[Item], family: Optional[str], ncurses_present=None, which=None,
                  opencl_present=None) -> List[Tuple[Item, str]]:
    """The system packages the line would install one by one, each with its own password prompt: distribution
    packages (glmark2, vkmark, Chromium), LM Studio's libatomic, PassMark's ncurses 5 and flatpak for HandBrake's file
    (owner, 2026-11-19: four prompts nobody answered waited 15 minutes each and failed). Chrome's own file is not a
    package name: it is installed on its own, with the same password (root_commands)."""
    import shutil
    from app.pro import geekbench, handbrake, opencl, passmark
    from data.installers import HANDBRAKE_CLI
    present = ncurses_present or passmark.ncurses5_present
    opencl_present = opencl_present or geekbench.opencl_ready
    which = which or shutil.which
    found = []
    for item in items:
        kind = item.plan["kind"]
        if kind == "linux" and not item.plan.get("fetch"):
            found.append((item, item.plan["package"]))
        elif kind == "lmstudio_app" and item.commands and LIBATOMIC.get(family or ""):
            found.append((item, LIBATOMIC[family]))
        elif kind == "zip" and item.plan.get("then") == "handbrake_cli" and not which("flatpak")                 and handbrake.user_flathub() and handbrake.cli_path() is None:
            found.append((item, "flatpak"))         # HandBrake's Flatpak needs flatpak (owner, 2026-11-19)
        elif kind == "zip" and item.plan.get("then") == "handbrake_cli" and HANDBRAKE_CLI["linux"].get(family or "") \
                and not handbrake.user_flathub() and handbrake.cli_path() is None:
            found.append((item, HANDBRAKE_CLI["linux"][family]))    # ARM (owner 2026-12-23: it asked on its own)
        elif kind == "zip" and item.plan.get("then") == "ncurses5" and passmark.NCURSES5_PACKAGES.get(family or "")                 and not present():
            found.append((item, passmark.NCURSES5_PACKAGES[family]))
        elif kind == "zip" and item.plan.get("then") == "opencl" and not opencl_present():
            found += [(item, p) for p in opencl.packages(family)]       # Geekbench's OpenCL test (2026-11-19)
    return found


def line_family(items: List[Item]) -> Optional[str]:
    return next((i.plan["family"] for i in items if i.plan.get("family")), None) or plans.this_host().family


def root_commands(items: List[Item], linux_commands=plans.linux_commands) -> Tuple[List[List[str]], dict]:
    """(every command these installs run as root, {file: SHA-256} of Chrome's): what the one password at the start is
    asked for (app/install/one_password.py)."""
    from app.install import chrome_linux
    from app.install.linux_admin import as_root
    from app.pro import handbrake
    family = line_family(items)
    if not family:                                      # not Linux
        return [], {}
    names = sorted({package for _, package in root_packages(items, family)})
    commands = list(linux_commands(family, names)[0]) if names else []
    files = {}
    for item in items:
        if item.plan.get("fetch") == "chrome" and any(as_root(c) is not None for c in item.commands):
            commands += item.commands
            files.update(chrome_linux.checksums(item.plan))
        elif item.plan.get("then") == "handbrake_cli" and not names and not handbrake.user_flathub() \
                and handbrake.cli_path() is None:
            commands += handbrake.flatpak_commands()[0]         # no package here (Fedora on ARM): Flathub's
    return commands, files


def libatomic_commands(family, linux_commands, missing=None) -> Tuple[List[List[str]], Optional[str]]:
    """Linux: LM Studio's install.sh stops without libatomic; its package for this distribution, when missing."""
    from app.ai import lmstudio_linux
    if not (missing or lmstudio_linux.libatomic_missing)():
        return [], None
    package = LIBATOMIC.get(family or "")
    if not package:
        return [], "it needs the system library libatomic, which is missing: install it with your package manager"
    return linux_commands(family, package)


def download_text(items: List[Item]) -> str:
    sizes = [i.size() for i in items]
    known, unknown = [s for s in sizes if s], sum(1 for s in sizes if not s)
    total = sum(known)
    text = (f"About {total / 1e9:.1f} GB to download" if total >= 1e9 else
            f"About {total / 1e6:.0f} MB to download") if known else ""
    if unknown:
        programs = f"{unknown} program{'' if unknown == 1 else 's'}"
        text = f"{text}, plus {programs} of unknown size" if text else f"The size of {programs} is not known in advance"
    return text + "." if text else ""


def rights_text(items: List[Item]) -> str:
    """The system's own prompt these installs bring, in one line."""
    from app.install.linux_admin import as_root
    from app.telemetry import rapl_helper
    if any(i.plan["kind"] == "winget" for i in items):
        return "Windows may ask for administrator rights (UAC)."
    commands = [c for i in items for c in i.commands if as_root(c) is not None]
    if (commands and not rapl_helper.no_password(commands)) or root_packages(items, line_family(items)):
        return "One password, at the start."
    return ""


def model_name(item: Item) -> str:
    from app.ai import model_set
    model = model_set.all_models().get(item.plan.get("test_id", ""))
    return model[0] if model else item.entry.name


def decisions(items: List[Item], to_run: Sequence[TestEntry] = (), unfit: Optional[Dict[str, str]] = None) -> List[Card]:
    """What the owner decides on its own before the installs (nothing is ticked for them): the models that most likely
    do not fit, and before a run (`to_run`) the installed ones with a warning (`unfit`) and the makers' licenses."""
    from app.ai import model_fit, model_set
    cards = []
    warned = [i for i in items if i.warning and not i.problem]
    if warned:
        one = len(warned) == 1
        room = model_fit.room_text()
        ticks = []
        for i in warned:
            model = model_set.all_models().get(i.plan.get("test_id", ""))
            ticks.append((f"install:{i.entry.id}", model_name(i), model_fit.need_text(model[3]) if model else ""))
        cards.append(Card(f"{len(warned)} AI model{'' if one else 's'} most likely do{'es' if one else ''} not fit: "
                          "tick to install anyway", [room] if room else [], ticks))
    for e in to_run:
        if (unfit or {}).get(e.id):
            cards.append(Card(f"{e.name}: installed, with a warning", [unfit[e.id]],
                              [(f"run:{e.id}", "Run it anyway", "")]))
    seen = set()
    for e in to_run:
        lic = getattr(e.ref, "license", None)
        if not lic or lic[0] in seen or e.ref.license_ok():
            continue
        seen.add(lic[0])
        text = lic[2]()
        link = re.search(r"https://\S+", text)
        cards.append(Card(f"{lic[1]}: license", [getattr(e.ref, "license_short", "") or text.split("\n\n")[0]],
                          [(f"license:{lic[0]}", "I read it, my use is allowed and I accept it", "")],
                          link.group(0) if link else "", "Open the license"))
    return cards


def question(items: List[Item], steam_missing: List[str], install_only: bool, cards: Sequence[Card] = ()) -> str:
    """`cards` say the warnings themselves (the PC's window); without them the text does (the phone page)."""
    good = [i for i in items if not i.problem]
    warned = [i for i in good if i.warning]
    text = ""
    if warned and not cards:                      # first, not inside a long list (owner, 2026-10-22: the 27B's warning was missed)
        one = len(warned) == 1
        text = ("WARNING: " + ("this model most likely does" if one else f"these {len(warned)} models most likely do")
                + " not fit on this computer:\n"
                + "\n".join(f"- {i.entry.name}: " + i.warning.replace("Warning: this model most likely does not "
                                                                      "fit. ", "").replace(" Download it anyway?", "")
                            for i in warned)
                + "\n\n")
    failed = [i.entry.name for i in items if i.problem]
    sized = good if not cards else [i for i in good if not i.warning]
    n = len(sized) or len(good)             # the models of a card are not ticked
    head = f"Install {n} program{'' if n == 1 else 's'}" + ("" if install_only else ", then run all tests")
    facts = [" ".join(t for t in (download_text(sized), rights_text(good)) if t)]
    if failed:
        facts.append("Cannot be installed by the app: " + ", ".join(failed) + ".")
    if steam_missing:
        facts.append("Not downloaded here, install them from Steam: " + ", ".join(steam_missing) + ".")
    facts.append("By installing you accept each program's license."
                 + (" One not ticked below is left out of the run."
                    if any(key.startswith("license:") for c in cards for key, *_ in c.ticks) else ""))
    short = text + head + "\n\n" + "\n".join(f for f in facts if f)
    text = (f"{len(items)} {'selected tests' if install_only else 'tests for this PC'} are not "
             f"installed:\n\n" + "\n".join(i.line() for i in items))
    if steam_missing:
        text += "\n\nNot downloaded here (install them from Steam if you want them): " + ", ".join(steam_missing)
    if good:
        text += ("\n\nInstall them: one after the other; each comes from the address shown; Windows may ask for "
                 "administrator rights (UAC); Linux asks for your password once, at the start. By installing you accept each "
                 "program's license.")
        text += ("" if install_only else " Then all tests run.\nRun installed only: nothing is downloaded.")
    if warned:
        text += "\n\n" + "\n".join(f"{i.entry.name}: {i.warning.replace(' Download it anyway?', '')}" for i in warned)
    licenses = [c for c in cards if any(key.startswith("license:") for key, *_ in c.ticks)]
    if licenses:
        text += "\n\nLicenses to read: " + ", ".join(f"{c.title.split(':')[0]} ({c.link})" for c in licenses)
    return with_details(short, text)


class RunAllFlow(QObject):
    checked = Signal(object)        # [Item] (from the worker thread)
    installed = Signal(object)      # [str] one line per install

    def __init__(self, window, ask: Callable[..., Optional[str]] = ask_choice, describe=winget.describe,
                 install=winget.install, linux_commands=plans.linux_commands, run_commands=None,
                 start_thread: Optional[Callable[[Callable[[], None]], None]] = None):
        super().__init__(window)
        self.window = window
        self.ask, self.describe_fn, self.install_fn = ask, describe, install
        self.linux_commands = linux_commands
        if run_commands is None:
            from app.ui.frame_capture_panel import run_commands
        self.run_commands = run_commands
        self.start_thread = start_thread or (lambda fn: threading.Thread(target=fn, daemon=True,
                                                                         name="run-all").start())
        self.state = RunState()
        self.steam_missing: List[str] = []
        self.install_only = self.confirmed = False
        self.prepared = None                        # the run after the installs, asked before them (run_tests.Prepared)
        self.left_out: Set[str] = set()             # tests of that run the owner left out
        self.lines: List[str] = []
        self.stop_event = threading.Event()
        self.item_cancel = threading.Event()        # the item going on: Stop or Skip ends its download
        self.installed_ids: List[str] = []
        self.marked: tuple = ()        # (in line, installed) as the buttons last showed them
        self.pending: List[Item] = []               # what is being installed, in order (more can join: enqueue)
        self.position = 0
        self.installing = False
        self.line_lock = threading.Lock()
        self.checked.connect(self._on_checked)
        self.installed.connect(self._on_installed)

    def busy(self) -> bool:
        return self.state.running

    def start(self, entries: List[TestEntry], install_only: bool = False, confirmed: bool = False) -> bool:
        """`confirmed`: the owner already answered the list on the remote page (install only, no window here)."""
        page = self.window.tests_page
        if self.busy() or page.busy:
            return False
        self.install_only, self.confirmed = install_only or confirmed, confirmed
        self.stop_event = threading.Event()
        self.pending, self.position, self.installing = [], 0, False
        self.installed_ids = []        # installed in this line so far: the phone shows them at once
        self.prepared, self.left_out = None, set()
        install_only = self.install_only
        items, self.steam_missing = collect(entries, page.host)
        if not items:
            if install_only:
                self._show("")
                self._end("Nothing to install: the selected tests have no one-click install here.")
                return False
            return self._run_tests()
        self._show(f"Checking the {len(items)} tests that are not installed...")
        self.start_thread(lambda: self.checked.emit(self._check(items)))
        return True

    def _check(self, items: List[Item]) -> List[Item]:
        return check_items(items, self.describe_fn, self.linux_commands)

    def _show(self, text: str):
        self.state = RunState(True, 0, None, text)
        page = self.window.tests_page
        page.watch(self._shown, self._stop, self._skip, skip_what="download")

    def _shown(self) -> RunState:
        """What the Tests screen's timer reads. The line moves in the worker, so the buttons are written again here:
        they kept the numbers of the line's start while the dots moved (owner, Dragon Q8B 2026-12-28)."""
        if self.marked != (self.queued_ids(), list(self.installed_ids)):
            self._mark()
        item = self._current()
        return with_install_dot(self.state, item and item.entry.id, self.queued_ids())

    def _stop(self):
        """Stop (owner, 2026-10-22): a download ends at once; an installer that is running is not cut off (it
        finishes); nothing after it starts, and no test runs."""
        self.stop_event.set()
        self.item_cancel.set()
        self.state = RunState(True, self.state.done, self.state.total,
                              "Stopping: a download ends now; an installer that is running finishes first...")
        self._mark()

    def _current(self) -> Optional[Item]:
        return self.pending[self.position] if self.installing and self.position < len(self.pending) else None

    def _skip(self):
        """Skip (owner, 2026-10-22): the download going on ends and the next one starts."""
        item = self._current()
        if item is None:
            return
        if item.plan["kind"] not in QUEUE_KINDS:
            self.state = RunState(True, self.state.done, self.state.total, f"{item.entry.name} is installing and "
                                  "cannot be cut off: the next one starts when it ends.")
            return
        self.item_cancel.set()
        self.state = RunState(True, self.state.done, self.state.total, f"Skipping {item.entry.name}...")

    # ---- the line (owner, 2026-10-22: Install during an install puts the download in line) -----------------------
    def queue_open(self) -> bool:
        return self.installing and not self.stop_event.is_set()

    def queued_ids(self) -> List[str]:
        """One test per program still to come: PassMark's four tests are one install, so one place in line (the dots
        counted each test and the buttons each program: owner, Dragon Q8B 2026-12-28)."""
        if not self.installing:
            return []
        with self.line_lock:
            items, position = list(self.pending), self.position
        seen, out = {install_key(i) for i in items[:position + 1]}, []
        for item in items[position + 1:]:
            key = install_key(item)
            if key not in seen or item.again:
                out.append(item.entry.id)
            seen.add(key)
        return out

    def enqueue(self, entry: TestEntry, remote: bool = False) -> Tuple[bool, str]:
        if not self.queue_open():
            return False, "Nothing is installing now: press Install again."
        plan = install_plan(entry, self.window.tests_page.host)
        key = plan and program_key(plan, entry.id)
        if any(entry.id in i.ids or install_key(i) == key for i in self.pending[self.position:]):
            return False, f"{entry.name} is already in line."
        if plan is None or plan["kind"] not in LINE_KINDS:
            return False, f"{entry.name} cannot wait in line (its installer needs a prompt at the PC)."
        item = Item(entry, plan)
        if plan["kind"] != "winget":            # winget takes seconds: the worker asks it at its turn
            check_items([item], self.describe_fn, self.linux_commands)
        if item.problem:
            return False, f"{entry.name} cannot be installed by the app ({item.problem})."
        with self.line_lock:
            item.again = any(install_key(i) == key for i in self.pending)      # it failed or was skipped before
            self.pending.append(item)
        self._mark()
        if not remote and plan["kind"] == "zip":        # its password now, not at its turn
            self.start_thread(lambda: self._ask_password([item]))
        return True, f"{entry.name} is in line ({len(self.queued_ids())}): it downloads after the " \
                     "ones before it."

    def dequeue(self, test_id: str) -> Tuple[bool, str]:
        """A download waiting in line leaves it before it starts (owner, 2026-11-19); the one going on is Skip's."""
        with self.line_lock:            # the worker reads the next item under the same lock
            waiting = self.pending[self.position + 1:] if self.installing else []
            item = next((i for i in waiting if test_id in i.ids), None)
            if item is None:
                return False, "It is not waiting in line (the one installing now is skipped with Skip this download)."
            for other in [i for i in waiting if install_key(i) == install_key(item)]:     # its program's other tests too
                self.pending.remove(other)
        self._mark()
        return True, f"{item.entry.name} was taken out of the line; nothing of it was downloaded."

    def _mark(self):
        mark = getattr(self.window.tests_page, "show_queue", None)
        self.marked = (self.queued_ids(), list(self.installed_ids))
        if mark is not None:
            mark(*self.marked)

    def _end(self, text: str):
        self.state = RunState(False, 0, None, text)

    def _on_checked(self, items: List[Item]):
        if self.stop_event.is_set():
            self._end("Stopped; nothing was downloaded or run.")
            return
        good = [i for i in items if not i.problem]
        if self.install_only and not good:
            self._end("Nothing was installed: " + " ".join(i.line()[2:] for i in items))
            return
        if self.confirmed:
            choice = INSTALL                # answered on the remote page
        else:
            from app.ui.run_tests import unfit_models
            to_run = [] if self.install_only else self._to_run(good)
            cards = decisions(good, to_run, unfit_models([e for e in to_run if e.can_run()]))
            text = question(items, self.steam_missing, self.install_only, cards)
            extra = {"cards": cards} if cards else {}
            choice = (self.ask(self.window, text, install_only=True, **extra) if self.install_only
                      else self.ask(self.window, text, **extra))
            if choice == INSTALL:
                ticked = {key for c in cards for key in c.ticked}
                good = [i for i in good if not i.warning or f"install:{i.entry.id}" in ticked]
                if self.install_only and not good:
                    self._end("Nothing was installed: no model that most likely does not fit was ticked.")
                    return
                self.left_out = {key[4:] for c in cards for key, *_ in c.ticks
                                 if key.startswith("run:") and key not in ticked}
                self._accept(to_run, ticked)
        if self.install_only and choice != INSTALL:
            self._end("Cancelled; nothing was downloaded.")
            return
        if choice is None:
            self._end("Cancelled; nothing was downloaded or run.")
            return
        if choice != INSTALL:
            self._end("Running the tests that are installed...")
            self._run_tests()
            return
        if self.install_only or getattr(self.window, "automation_panel", None) is None:
            self._begin_installs(good)
            return
        ok, why = self._ask_run(good)
        if not ok:
            self._end(why)
            return
        panel = self.window.automation_panel
        # Windows' sensors now too: their question and prompt came after the downloads (nothing to do elsewhere)
        if self.prepared is None or not panel.telemetry_box.isChecked() \
                or not panel.lhm.ensure(lambda: self._begin_installs(good)):
            self._begin_installs(good)

    def _to_run(self, good: List[Item]) -> List[TestEntry]:
        """The tests a run after these installs would have, as the screen shows them now."""
        coming = {t for i in good for t in i.ids}
        return [e for e in self.window.tests_page.section_entries()
                if e.compatible and (e.can_run() or e.id in coming) and not e.waits_for_typed_score()]

    def _accept(self, to_run: List[TestEntry], ticked: Set[str]):
        """The licenses ticked are accepted; the tests of the others are left out of this run."""
        done = set()
        for e in to_run:
            lic = getattr(e.ref, "license", None)
            if not lic or e.ref.license_ok():
                continue
            if f"license:{lic[0]}" in ticked and lic[0] not in done:
                try:
                    e.ref.accept_license()
                    done.add(lic[0])
                except (OSError, ValueError) as err:
                    logger.warning("The answer about %s's license could not be saved: %s", lic[1], err)
            if lic[0] not in done:
                self.left_out.add(e.id)

    def _ask_run(self, good: List[Item]) -> Tuple[bool, str]:
        """The run dialog, and the AI test's settings when they can be chosen already, before the downloads. False: the
        owner closed it. A run with tests that need a person keeps its questions for after the installs."""
        from app.ai.lmstudio import lms_path
        from app.ui import run_tests
        entries = [e for e in self._to_run(good) if e.id not in self.left_out]
        if not entries or any(e.source != "workload" for e in entries):
            return True, ""
        settings = {}
        for e in list(entries):
            if hasattr(e.ref, "configure") and getattr(e.ref, "asks_settings", True):
                picked = self.window.automation_panel.choose_settings(e.ref) if lms_path() else None
                if picked:
                    settings[e.id] = picked
                else:                       # it would wait for an answer with nobody there
                    entries.remove(e)
                    self.left_out.add(e.id)
        prepared = run_tests.choose_run(self.window, entries, [], False) if entries else None
        if entries and prepared is None:
            return False, "Cancelled; nothing was downloaded or run."
        if prepared is not None:
            prepared.settings, prepared.confirmed = settings, True      # answered here: no question when it starts
            prepared.order = [e.id for e in entries]
        self.prepared = prepared
        return True, ""

    def _begin_installs(self, good: List[Item]):
        if not good:                        # only models that were not ticked
            self._after_installs()
            return
        self.state = RunState(True, 0, len(good), f"Installing {len(good)} tests...")
        self.pending, self.position, self.installing = list(good), 0, True
        self.window.tests_page.set_busy(True)          # Install works again for downloads that can wait in line
        self._mark()
        self.start_thread(lambda: self.installed.emit(self._install(self.pending)))

    def _ask_password(self, items: List[Item]):
        from app.install import one_password
        commands, files = root_commands(items, getattr(self, "linux_commands", plans.linux_commands))
        one_password.begin(commands, files)
        if self._run_follows() and not one_password.helping() and not one_password.declined():
            from app.telemetry import rapl_helper       # nothing to install as root: the run's own password, now
            if rapl_helper.current() is None and rapl_helper.needed():
                rapl_helper.begin()

    def _run_follows(self) -> bool:
        """A run prepared before the installs, that reads the CPU's power (Linux: the same password)."""
        return (getattr(self, "prepared", None) is not None and not self.stop_event.is_set()
                and self.window.automation_panel.telemetry_box.isChecked())

    def _install(self, items: List[Item]) -> List[str]:
        """One password at the start for everything the line installs as root (owner 2026-12-23), then the line."""
        from app.install import one_password
        try:
            self._ask_password(items)
            return self._install_line(items)
        finally:
            one_password.end(run_follows=self._run_follows())

    def _install_line(self, items: List[Item]) -> List[str]:
        """`items` is self.pending: Install pressed meanwhile adds to it (enqueue), so its length is read each time."""
        lines = self._root_packages_first(items)
        done = set()            # one program for several tests is installed once (Windows ARM, 2026-10-22: PassMark
        n = 0                   # was installed four times, once per PassMark test, and said so four times)
        while True:
            with self.line_lock:        # dequeue may remove a waiting item meanwhile
                if n >= len(items):
                    break
                item = items[n]
                self.position = n
            n += 1
            key = install_key(item)
            if key in done and not item.again:
                continue
            done.add(key)
            if self.stop_event.is_set():
                lines.append(f"{item.entry.name}: not installed (stopped).")
                continue
            self.item_cancel = threading.Event()
            self.state = RunState(True, n - 1, len(items), f"Installing {item.entry.name} "
                                                           f"(accept the system prompt if one appears)...")
            try:
                if item.plan["kind"] == "zip":
                    outcome = self.install_zip(item)
                    ok = outcome.ok
                    skipped = not outcome.ok and self.item_cancel.is_set() and not self.stop_event.is_set()
                    # Skip read as "stopped by user" and looked like the whole install had stopped (owner, 2026-10-22)
                    lines.append(f"{item.entry.name}: skipped, not installed." if skipped else outcome.message)
                elif item.plan["kind"] == "lmstudio_app":
                    from app.ai import lmstudio_linux
                    result = item.root_result or (self.run_commands(item.commands) if item.commands else "done")
                    out = lmstudio_linux.install(windows=item.plan["windows"]) if result == "done" else None
                    ok = out is not None and out.ok
                    lines.append(out.message if out is not None
                                 else f"LM Studio was not installed: libatomic could not be installed ({result}).")
                elif item.plan["kind"] == "lmstudio":
                    from app.ai.model_set import install
                    out = install(item.plan["test_id"], stop=self.item_cancel)
                    ok = out.ok
                    lines.append(out.message)
                elif item.package is not None or item.plan["kind"] == "winget":
                    item.package = item.package or self.describe_fn(item.entry.id)
                    out = self.install_fn(next((i.package for i in items if install_key(i) == key and i.package
                                                and i.package.compat_pack), item.package))   # Geekbench CPU + GPU
                    ok = out.ok
                    lines.append(out.message)
                else:
                    from app.install import chrome_linux, one_password
                    what = item.plan.get("label") or item.plan["package"]
                    # the line's one call failed, or its password was not given: nothing is downloaded for it
                    why = item.root_result or (one_password.DECLINED if one_password.declined() and item.commands
                                               else chrome_linux.prepare(item.plan))
                    result = self.run_commands(item.commands) if why is None else why
                    chrome_linux.cleanup(item.plan)
                    ok = result == "done"
                    lines.append(f"{what} installed." if result == "done" else f"{what} was not installed: {result}")
                if ok:      # every test this program serves (Cinebench's two runs merged into one item, PassMark's marks;
                    # owner, 2026-11-17: the merged ones kept their Install button on the phone)
                    self.installed_ids += [t for i in items if install_key(i) == key for t in i.ids]
            except Exception as e:
                logger.exception("Install failed")
                lines.append(f"{item.entry.name}: the install failed ({e})")
            logger.info("Install line: %s", lines[-1][:300] if lines else item.entry.name)   # followed in the log too
        return lines

    def _root_packages_first(self, items: List[Item]) -> List[str]:
        """Linux: every system package of the line in one call before the downloads, so the password is asked once
        at the start (owner, 2026-11-19). Each item then reads the result instead of asking again."""
        family = line_family(items)
        found = root_packages(items, family)
        if not found or self.stop_event.is_set():
            return []
        names = sorted({package for _, package in found})
        commands, problem = self.linux_commands(family, names)
        from app.install import one_password
        self.state = RunState(True, 0, len(items), f"Installing the system packages first: {', '.join(names)}...")
        result = problem or self.run_commands(commands)
        if result != "done" and one_password.helping():     # one name failed them all: each on its own, no new prompt
            logger.info("Install line: together: %s", result)
            return []
        for item, _ in found:
            if result == "done":
                item.commands = []
            elif item.plan["kind"] == "zip":
                item.plan = dict(item.plan, then=None)      # PassMark is unpacked; ncurses is not asked for again
            item.root_result = None if result == "done" else result
        line = (f"System packages installed: {', '.join(names)}." if result == "done"
                else f"System packages not installed ({', '.join(names)}): {result}")
        logger.info("Install line: %s", line)
        return [line]

    def install_zip(self, item: Item) -> "winget.Outcome":
        from app.install import direct
        from app.ui.install_flow import THEN, Stopped
        cancel = self.item_cancel

        def downloaded(done: int, total: int):     # the bar and the line follow the download (Windows ARM, 2026-10-22:
            if cancel.is_set():                    # Cinebench's download sat at 0% with no MB)
                raise Stopped()
            if total > 0:
                self.state = RunState(True, self.state.done, self.state.total,
                                      f"Downloading {item.entry.name}: {done / 1e6:,.0f} of {total / 1e6:,.0f} MB",
                                      fraction=min(1.0, done / total))
        outcome = direct.install(item.entry.name, item.plan, progress=downloaded)
        then = THEN.get(item.plan.get("then", ""))
        if outcome.ok and then:
            name = item.entry.name

            def progress(text):         # "Downloading Blender 5.2.0... 70 %" moves the bar too (Fedora, 2026-10-22)
                if cancel.is_set():     # Skip / Stop end Blender's launcher too (owner 2026-12-14, BC-250)
                    raise Stopped()
                self.state = RunState(True, self.state.done, self.state.total, f"{name}: {text}",
                                      fraction=text_share(text) or 0.0)
            outcome = then[1](direct.target_folder(item.plan) / item.plan["exe"], progress)
        return outcome

    def _on_installed(self, lines: List[str]):
        self.installing = False
        self._mark()
        self.lines = list(lines)
        self.state = RunState(True, 0, None, " ".join(lines) + " Checking the installed tests again...")
        self.window.after_scan.append(self._after_scan)
        self.window.start_scan()

    def _after_scan(self):
        self._after_installs()
        if self.prepared is not None and not self.window.automation_panel.is_running():
            from app.telemetry import rapl_helper
            rapl_helper.end()               # the run did not start: nothing reads as root any more

    def _after_installs(self):
        if self.stop_event.is_set():
            self._end("Stopped: " + " ".join(self.lines) + " No test was run.")
            return
        if self.install_only:
            self._end("Installs done: " + " ".join(self.lines) + " Tick the tests and run them when you want.")
            return
        self._end("Installs done. Starting the tests...")
        if self.prepared is not None:
            self._run_prepared()
        else:
            self._run_tests()

    def _run_prepared(self) -> bool:
        """The run as it was answered before the installs, with the tests that can run now."""
        from app.ui import run_tests
        now = {e.id: e for e in self.window.tests_page.section_entries() if e.can_run()}
        entries = [now[i] for i in self.prepared.order if i in now]
        if not entries:
            run_tests.nothing_started(self.window, "No test can run on this PC yet. " + " ".join(self.lines))
            return False
        return run_tests.begin(self.window, dataclasses.replace(self.prepared, automatic=entries))

    def _run_tests(self) -> bool:
        runnable = [e for e in self.window.tests_page.section_entries()
                    if e.can_run() and not e.waits_for_typed_score() and e.id not in self.left_out]
        if not runnable:
            QMessageBox.information(self.window, "Run all tests", "No test can run on this PC yet.")
            return False
        self.window.run_tests(runnable)
        return True
