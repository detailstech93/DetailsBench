"""Where a line of tests is (owner 2026-12-26, picture approved): each run of the line with its settings, what it gave,
the one going on and the ones waiting, the test's place and the time. The Tests and Games screens and the phone page
show the same."""

import logging
import re
import statistics
import time
from dataclasses import dataclass
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

OVER = ("ok", "again", "failed", "skipped", "stopped")
RUN = re.compile(r"(?:the )?(warm-?up)(?: run)?(?: \d+)?(?: \(not counted\))?"
                 r"|(run \d+(?: of \d+)?(?: \((?:extra|retry)\))?)", re.I)


@dataclass
class Run:
    """One run of the line that has started. id "": a plan of several tests (its own list shows them)."""
    id: str
    name: str
    settings: str = ""
    state: str = "running"          # or one of OVER
    text: str = ""                  # "80.38 FPS", "142.8 FPS · Run again", "Failed"
    started: float = 0.0
    ended: Optional[float] = None
    game: bool = False


def started(window, entries, settings: str = "", new: bool = True) -> None:
    """A run starts; new: the owner started it, so the line before it is forgotten."""
    if new or getattr(window, "line_log", None) is None:
        window.line_log = []
    one = entries[0] if len(entries) == 1 else None
    window.line_log.append(Run(one.id, one.name, settings, started=time.monotonic(),
                               game=getattr(one, "group", "") == "game") if one else
                           Run("", f"{len(entries)} tests", started=time.monotonic()))
    page = getattr(window, "tests_page", None)
    if hasattr(page, "show_line"):
        page.line_on = True
    show(window)


def show(window) -> None:
    """The cards as the line is now. Once nothing runs no timer does it (owner 2026-12-30: after Stop in the rest check
    the cards still said "In line")."""
    page = getattr(window, "tests_page", None)
    if hasattr(page, "show_line"):
        page.show_line()


def over(window, session_id: Optional[int], stopped: bool = False, skipped: bool = False) -> None:
    """The run going on is over: what it gave. session_id None: it stored no run."""
    run = next((r for r in reversed(getattr(window, "line_log", None) or []) if r.state == "running"), None)
    if run is None:
        return
    run.ended = time.monotonic()
    run.state, run.text = (("skipped", "Skipped") if skipped else ("stopped", "Stopped") if stopped else
                           ("failed", "Failed") if session_id is None else outcome(window.db, session_id))
    if run.game and run.state in ("ok", "again"):
        _keep_time(window, run)


GAME_SECONDS_KEY = "game_seconds"       # settings.json: {game's test id: seconds of its last whole goes}
GAME_TIMES_KEPT = 5


def _keep_time(window, run: Run) -> None:
    """How long the game took from start to end (rest check, loading, warm-up, runs, pauses): its stored runs hold only
    the measured part (owner 2026-12-31: "about 2 min" for five games)."""
    try:
        from app.paths import load_settings, save_setting
        data_dir = window.frame_panel.data_dir
        kept = load_settings(data_dir)[0].get(GAME_SECONDS_KEY)
        kept = dict(kept) if isinstance(kept, dict) else {}
        before = kept.get(run.id) if isinstance(kept.get(run.id), list) else []
        kept[run.id] = (before + [round(run.ended - run.started)])[-GAME_TIMES_KEPT:]
        save_setting(data_dir, GAME_SECONDS_KEY, kept)
    except Exception:
        logger.exception("Could not keep how long %s took", run.name)


def game_seconds(window) -> Dict[str, float]:
    """{game's test id: seconds one go of it takes on this PC}; a game that has not run yet is not in it."""
    from app.paths import load_settings
    kept = load_settings(window.frame_panel.data_dir)[0].get(GAME_SECONDS_KEY)
    times = {i: [t for t in ts if isinstance(t, (int, float))] for i, ts in kept.items() if isinstance(ts, list)} \
        if isinstance(kept, dict) else {}
    return {i: statistics.median(ts) for i, ts in times.items() if ts}


def outcome(db, session_id: int) -> tuple:
    """(state, text) of a session's one test."""
    try:
        from app import trust
        from app.export import build_session_export
        from app.report_set import skipped_note, tested_names
        from app.test_report import number
        export = build_session_export(db, session_id)
        names = tested_names(export)
        if len(names) != 1:
            return "ok", ""                 # several tests in one session: no one score to show
        runs = [r for r in export.get("runs") or [] if r.get("benchmark_name") == names[0]]
        scores = [r for r in runs if not r.get("is_warmup") and r.get("status") == "completed"
                  and isinstance(r.get("score"), (int, float))]
        if not scores:
            return ("skipped", "Skipped") if skipped_note(runs) else ("failed", "Failed")
        text = number(sum(r["score"] for r in scores) / len(scores), scores[0].get("unit") or "")
        if trust.verdict(export, names[0])["level"] == trust.AGAIN:
            return "again", f"{text} · Run again"
        return "ok", text
    except Exception:
        logger.exception("Could not read what session %s gave", session_id)
        return "ok", ""


def info(window) -> Optional[dict]:
    """The line as it is now, or None for fewer than two runs."""
    log = getattr(window, "line_log", None) or []
    waiting = getattr(window, "run_line", None) or []
    if not log or len(log) + len(waiting) < 2:
        return None
    from app.ui.run_tests import settings_of
    rows = [{"id": r.id, "name": r.name, "settings": r.settings, "state": r.state, "text": r.text} for r in log]
    rows += [{"id": w.entry.id, "name": w.entry.name, "settings": settings_of(w.prepared, w.entry), "state": "queued",
              "text": ""} for w in waiting]
    now = time.monotonic()
    last = log[-1]
    end = now if waiting or last.ended is None else last.ended
    return {"rows": rows, "place": len(log), "total": len(rows), "gone": end - log[0].started,
            "left": time_left(log, [w.entry.id for w in waiting], now)}


def time_left(log: List[Run], waiting: List[str], now: float) -> Optional[float]:
    """Seconds, from how long the line's own finished tests took, start to start: the same game's when one is over,
    else the average of all. None until the first is over."""
    took: Dict[str, List[float]] = {}
    for n, r in enumerate(log):
        end = log[n + 1].started if n + 1 < len(log) else r.ended
        if end is not None and r.state not in ("skipped", "stopped"):
            took.setdefault(r.id, []).append(end - r.started)
    every = [t for ts in took.values() for t in ts]
    if not every:
        return None

    def usual(test_id: str) -> float:
        mine = took.get(test_id) or every
        return sum(mine) / len(mine)
    running = log[-1] if log[-1].state == "running" else None
    return sum(usual(i) for i in waiting) + (max(usual(running.id) - (now - running.started), 0) if running else 0)


def about(seconds: float) -> str:
    """"20 min", "1 h 5 min": whole minutes, by fives from an hour on."""
    from app.automation.plan_text import format_duration
    minutes = round(seconds / 60)
    if minutes < 1:
        return "less than a minute"
    return format_duration(60 * (minutes if minutes < 60 else 5 * round(minutes / 5)))


def view(line: dict, state=None) -> dict:
    """What the screens write: head ("Cyberpunk 2077 · 1080p · Ultra · run 2 of 3"), under ("Test 3 of 9 in the
    line"), time, percent of the whole line, and the rows. state: the RunState of the run going on."""
    rows = [dict(r) for r in line["rows"]]
    now = next((r for r in rows if r["state"] == "running"), None)
    text = getattr(state, "text", "") or ""
    found = RUN.search(text)
    run = "" if not found else "warm-up" if found.group(1) else found.group(2)
    detail = text
    part = 0.0
    several = now is not None and (not now["id"] or len(getattr(state, "order", None) or []) > 1)
    head = text
    if now is not None and not several:
        now["text"] = run
        head = " · ".join(x for x in (now["name"], now["settings"], run) if x)
        if found:
            detail = text[found.end():]     # before it stands the game's name, in the game's own spelling
        for start in (f"{now['settings']}: ", now["name"]):
            if detail.startswith(start):
                detail = detail[len(start):]
        detail = detail.strip(" ,:·")
        if detail.startswith("(") and detail.endswith(")"):
            detail = detail[1:-1]
        if re.fullmatch(r"[\d:]+ left", detail):
            detail = f"this run: {detail}"
    elif several:
        detail = ""
    if state is not None and state.total and state.counts != "game":
        part = min(1.0, (state.done + state.fraction) / state.total)
    elif found and found.group(2):
        nums = [int(x) for x in re.findall(r"\d+", run)]
        part = max(0.0, min(1.0, (nums[0] - 1) / nums[1])) if len(nums) > 1 and nums[1] else 0.0
    over_now = sum(r["state"] in OVER for r in rows)
    return {"rows": rows, "head": head,
            "under": f"Test {line['place']} of {line['total']} in the line" + (f" · {detail}" if detail else ""),
            "time": f"{about(line['gone'])} gone" + ("" if line["left"] is None or over_now == len(rows) else
                                                     f" · about {about(line['left'])} left"),
            "gone": about(line["gone"]), "left": "" if line["left"] is None else "about " + about(line["left"]),
            "percent": max(0, min(100, round(100 * (over_now + (part if now else 0)) / len(rows))))}


def marks(window) -> Dict[str, str]:
    """One dot per test: running, else in line, else what its runs gave."""
    line = info(window)
    out: Dict[str, str] = {}
    for want, mark in (("skipped", "skipped"), ("again", "ok"), ("ok", "ok"), ("failed", "failed"),
                       ("queued", "queued"), ("running", "running")):      # the later one wins
        out.update({r["id"]: mark for r in (line["rows"] if line else []) if r["state"] == want and r["id"]})
    return out
