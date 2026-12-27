"""At start, the folders the owner picked (results library, reports) are checked; one that cannot be reached is said,
with how to fix it (owner 2026-12-12: the StarLite's reports folder was a NAS share that was not mounted, and the
3 runs' report was lost without a word). Read only: nothing is created or changed."""

import logging
import threading
import time
from pathlib import Path
from typing import Callable, List, Tuple

logger = logging.getLogger(__name__)
AGAIN = 10.0
UNTIL = {"Results library": "New results stay on the PC until it is back.",
         "Reports": "New reports are saved on the PC until it is back."}
TRIES, PAUSE = 6, 5.0       # a share is connected at its first use after a start and may not answer at once (2026-12-26)

HOW = {"Results library": "Turn on the NAS or connect its share, or pick another folder: Advanced > Library folder > "
                          "Change... Until then new results stay on this PC.",
       "Reports": "Turn on the NAS or connect its share, or pick another folder: Advanced > Reports folder > "
                  "Change... Until then reports are saved in the app's own folder."}


def there(ready: Callable[[], bool], what: object, sleep: Callable = time.sleep, tries: int = TRIES) -> bool:
    """ready(), asked again for some seconds before the answer is no. Never on the window's thread."""
    for n in range(tries):
        if n:
            sleep(PAUSE)
        try:
            if ready():
                if n:
                    logger.info("Folder %s answered at try %d", what, n + 1)
                return True
        except OSError as e:
            logger.info("Folder %s: %s", what, e)
    if tries > 1:                       # a single try is asked again and again: look() logs it once
        logger.warning("Folder %s cannot be reached (%d tries)", what, tries)
    return False


def unreachable(data_dir: Path, sleep: Callable = time.sleep, tries: int = TRIES) -> List[Tuple[str, str]]:
    """[(name, folder)] for each picked folder that is not there now; empty when all are (or none was picked)."""
    from app.elevation import connect_own_drive
    from app.library import sync
    from app.paths import load_settings
    from app.ui import reports_folder
    out = []
    library = sync.folder_setting(data_dir)
    def reach(folder):
        said = connect_own_drive(folder)
        if said:
            logger.info("Drive %s", said)
    if library is not None:
        reach(library)
    if library is not None and not there(library.is_dir, library, sleep, tries):
        out.append(("Results library", str(library)))
    value = load_settings(data_dir)[0].get(reports_folder.SETTINGS_KEY)
    if isinstance(value, str) and value.strip():
        path = Path(value)
        reach(path)
        if not there(lambda: path.is_dir() or path.parent.is_dir(), path, sleep, tries):      # a new folder in a reachable place is fine
            out.append(("Reports", value))
    return out


def message(found: List[Tuple[str, str]]) -> str:
    return "\n\n".join(f"{name} folder cannot be reached:\n{folder}\n{HOW[name]}" for name, folder in found)


def _thread(fn: Callable) -> None:
    threading.Thread(target=fn, name="folder-check", daemon=True).start()


def look(window, start: Callable = None, then: Callable = None, now: bool = False) -> None:
    """In the background (a NAS that is off can take many seconds to answer): what cannot be reached is kept in
    window.folders_missing for the phone page and the Remote window (owner 2026-12-27, G2 Plus: said only at the PC).
    now: one try, answered at once, beside a patient look still going on (about a minute with two folders gone); a
    share that answers a little later is found by the next look. then(found) is called on the look's own thread.
    Never raises."""
    busy = "_folder_looking_now" if now else "_folder_looking"
    if getattr(window, busy, False):
        return
    setattr(window, busy, True)

    def work():
        found = getattr(window, "folders_missing", [])
        try:
            found = unreachable(window.frame_panel.data_dir, tries=1 if now else TRIES)
        except Exception:
            logger.exception("The folders could not be checked")
        if now and found != getattr(window, "folders_missing", []):
            logger.warning("Folders not reached: %s", found or "none, all are there again")
        window.folders_missing, window._folder_looked = found, time.monotonic()
        setattr(window, busy, False)
        if then is not None:
            then(found)
    (start or _thread)(work)


def missing(window, idle: bool) -> List[dict]:
    """The missing folders for the phone page and the Remote window. While nothing runs they are looked for again every AGAIN seconds, so
    the notice leaves by itself; never during a run (nothing extra on the PC it measures)."""
    found = getattr(window, "folders_missing", [])
    if found and idle and time.monotonic() - window._folder_looked >= AGAIN:
        look(window, now=True)
    return [{"name": name, "folder": folder, "until": UNTIL[name]} for name, folder in found]


def check_later(window, start: Callable = None) -> None:
    """The look, then said in a window that does not block the app."""
    from PySide6.QtCore import QObject, Signal

    class Post(QObject):
        found = Signal(object)
    post = Post(window)
    window._folder_check = post             # kept alive until it answers

    def say(found):
        old, window._folder_box = getattr(window, "_folder_box", None), None
        if old is not None:
            old.close()
        if not found:
            return
        from PySide6.QtWidgets import QApplication, QMessageBox
        front = QApplication.activeModalWidget()        # over it, else it could not be seen or closed until that closes
        if getattr(front, "says_folders", False):       # the Remote window says it itself
            return
        box = QMessageBox(QMessageBox.Warning, "A folder cannot be reached", message(found), QMessageBox.Ok,
                          front or window)
        box.setModal(False)
        box.show()
        window._folder_box = box
        try:
            window.status_label.setText(f"{found[0][0]} folder cannot be reached: {found[0][1]}")
        except Exception:
            pass
    post.found.connect(say)

    look(window, start, post.found.emit)
