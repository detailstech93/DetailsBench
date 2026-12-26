"""Putting a finished file in its place in the library folder."""

import os
import time
from pathlib import Path

TRIES = 5


def put(tmp: Path, path: Path) -> None:
    """Renames `tmp` to `path`, over the one there. A network share may refuse it for a moment while another PC reads
    the old file: GNOME's share mount deletes the old one, then renames, and says "File exists" (GMKtec s17,
    2026-12-26: a typed result stayed on the PC until the app's next start); Windows says "Access is denied"."""
    for left in reversed(range(TRIES)):
        try:
            os.replace(tmp, path)
            return
        except (FileExistsError, PermissionError):
            if not left:
                raise
            time.sleep(1)
