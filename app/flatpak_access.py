"""A Flatpak browser opening a report from the file manager (owner 2026-12-15, BC-250).

Dolphin hands a Flatpak browser one copy of the file (the document portal, /run/user/<id>/doc/...), so a Summary's
links to the reports beside it do not open. Once the browser may read the reports folder itself, Flatpak hands it the
real path and the links open (tried on the BC-250, Flatpak 1.18.6). The app asks once per folder and then gives the
default browser read-only access to that folder only (flatpak override --user, undone with
flatpak override --user --nofilesystem=<folder> <app>). Not asked when the default browser is not a Flatpak or can already read it.
"""

import logging
import subprocess
import sys
from pathlib import Path
from typing import Callable, Optional

logger = logging.getLogger(__name__)

ASKED_KEY = "flatpak_report_access_asked"       # settings.json: the folders already asked about


def _out(run, args) -> Optional[str]:
    try:
        r = run(args, capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def flatpak_browser(run=subprocess.run) -> Optional[str]:
    """The default browser's Flatpak id (org.mozilla.firefox), or None when it is not a Flatpak."""
    desktop = (_out(run, ["xdg-mime", "query", "default", "text/html"]) or "").strip()
    app = desktop[:-len(".desktop")] if desktop.endswith(".desktop") else ""
    if not app or _out(run, ["flatpak", "info", app]) is None:
        return None
    return app


def can_read(app: str, report: Path, run=subprocess.run) -> bool:
    """The browser's own sandbox can read this file (it has the folder, home or the whole system already)."""
    return _out(run, ["flatpak", "run", "--command=test", app, "-r", str(report)]) is not None


def offer(report: Path, data_dir: Path, ask: Callable[[str, Path], bool], run=subprocess.run,
          platform: Optional[str] = None) -> Optional[bool]:
    """Ask once (per folder) to let the default Flatpak browser read the reports folder; True when given,
    False when refused or it failed, None when nothing was asked."""
    if not (platform or sys.platform).startswith("linux"):
        return None
    from app.paths import load_settings, save_setting
    settings = load_settings(data_dir)[0]
    report = Path(report) if isinstance(report, str) else report
    root = settings.get("reports_folder")
    folder = type(report)(root) if isinstance(root, str) and root and report.is_relative_to(root) else report.parent
    asked = settings.get(ASKED_KEY) if isinstance(settings.get(ASKED_KEY), list) else []
    if str(folder) in asked or ":" in str(folder):     # ":" would end flatpak's path (":ro")
        return None
    app = flatpak_browser(run)
    if app is None or can_read(app, report, run):
        return None
    try:
        save_setting(data_dir, ASKED_KEY, asked + [str(folder)])
    except (OSError, ValueError):
        logger.exception("Could not keep the answer")
    if not ask(app, folder):
        return False
    given = _out(run, ["flatpak", "override", "--user", f"--filesystem={folder}:ro", app]) is not None
    if not given:
        logger.warning("flatpak override failed for %s", app)
    return given


def ask_dialog(app: str, folder: Path) -> bool:
    from PySide6.QtWidgets import QMessageBox
    text = (f"Your browser ({app}) is a Flatpak: opened from the file manager, a report's links to the other "
            f"reports do not open.\n\nLet it read this folder (read only, nothing else)?\n{folder}\n\n"
            f"Close and open the browser once after this. Undo: flatpak override --user --nofilesystem=\"{folder}\" {app}")
    return QMessageBox.question(None, "Reports in the browser", text) == QMessageBox.Yes
