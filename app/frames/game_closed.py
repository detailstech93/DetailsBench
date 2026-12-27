"""A game that closes or crashes before its benchmark ended (owner 2026-12-27, all five games: Cyberpunk 2077 crashed
at every start and the app waited 10 min each time on its crash window). The game's own process is watched, not each
game's crash window; two in a row and its other runs are not started."""

import ntpath
from typing import Dict, Optional

CLOSED = "the game closed before its benchmark ended"
CRASHED = "the game crashed before its benchmark ended"
TWICE = " (2 tries in a row)"
GRACE_SECONDS = 10.0
# helpers in the game's folder: never the game itself (REDEngineErrorReporter.exe and crashpad_handler.exe run in good
# runs too), and some stay open after it
HELPER_WORDS = ("crash", "errorreport", "bugreport")
CRASH_WINDOWS = ("crashreporter.exe",)          # open only after a crash: Cyberpunk 2077, session 276


def exe_name(info) -> str:
    return ntpath.basename(str(getattr(info, "exe", info)).replace("/", "\\")).lower()


def is_helper(info) -> bool:
    return any(word in exe_name(info) for word in HELPER_WORDS)


def game_ended(started: Dict[int, object], alive, exe: Optional[str] = None) -> bool:
    """No process of the game is left among those its launch started. exe: the one that owned the game's window."""
    game = [i for i in started.values() if (exe_name(i) == exe if exe else not is_helper(i))]
    return bool(game) and not any(alive(i) for i in game)


def closed_text(started: Dict[int, object], alive) -> str:
    """'crashed' only when the game's crash window is open; closed by hand looks the same as any other end."""
    return CRASHED if any(exe_name(i) in CRASH_WINDOWS and alive(i) for i in started.values()) else CLOSED


def is_closed(error) -> bool:
    return str(error or "").startswith((CLOSED, CRASHED))
