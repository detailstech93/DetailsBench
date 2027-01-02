"""What did not work on a device, for the library (owner 2026-12-25: a test that failed in every run left no trace
there, as if it had never been tried). Only what says something of the device: not what the user stopped or skipped,
a program that is not installed or allowed, or a slip of the app's own. Vault "Plan - what did not work in the
library (2026-12-25)"."""

import re
from typing import Dict, List, Mapping, Optional

FROM = "2026-12-25"             # earlier sessions' failures are mostly the app's own of those days, fixed since
KIND = "failed"
TOO_LONG = ("Skipped after one counted run: ", "Skipped: ")     # app/automation/runner.py writes them
FAILED = ("failed", "timed_out", "invalid", "crashed")
# a test that was not run because this device cannot run it (any other "skipped": not installed, not accepted...)
CANNOT_RUN = ("not enough memory", "found no GPU it can render on", "found no NVIDIA GPU")
# its graphics (or their driver) cannot do what the test asks: the same in every run, until one of them changes
NOT_SUPPORTED = ("found no GPU it can render on", "found no NVIDIA GPU", "graphics driver refused a step of Geekbench",
                 "suitable memory type", "graphics driver has no OpenCL of its own", "GPU workloads failed in the driver",
                 "does not list the card through Microsoft's Vulkan", "No local sizes available",
                 "gives no 3D Graphics Mark on Windows ARM", "PerformanceTest 12 found no NPU")
# the run's own error, or what the check of the card after it said (app/automation/runner.py GPU_BACK...)
HUNG = ("the graphics card hung", "After it: the graphics card", "After it: whether the graphics card")
HUNG_ROCM = "the graphics card hung with ROCm's OpenCL"
OPEN_WINDOW = "is already open: close it"       # PassMark 12: its own window stood open
NOT_THE_DEVICE = ("the app ended during this run", "workload raised:", "the screen was locked", "not answered", "declined",
                  OPEN_WINDOW,
                  "stopped answering in",                   # not run: another test hung the card
                  "did not happen within", "brought to the front", "happened (closed or crashed)",      # app/simulation
                  "before its benchmark ended",             # a game closed by hand looks the same as one that crashed
                  "DevTools", "browser connection", "too briefly to measure",
                  "printed no scores, only its result page", "only on its result page")      # the score waits to be typed
# why a game cannot run at its settings on a device: known, of its hardware, with no way around it (owner 2026-12-30). A
# game that closed for any other reason leaves nothing in the library
GAME_CANNOT = {"the game ran out of graphics memory at these settings": "not enough graphics memory"}
TIMEOUT = re.compile(r"^(?:timeout after|no score within) ([\d.]+) s\b.*", re.S)


def _own_words(note) -> str:
    """The run's own error, without why it was an extra run, the cooling wait before it or a game's settings."""
    text = re.sub(r"^Extra run: .*?extra run \d+ of \d+; ", "", str(note or ""))
    return re.split(r"; (?:Before it|After it|Graphics card|Forced): ", text)[0]


def reason(run: Mapping) -> str:
    from app.report import failure_reason
    text = failure_reason(_own_words(run.get("note")))
    limit = TIMEOUT.match(text)
    if limit:
        return f"not finished within {float(limit.group(1)) / 60:.0f} min"
    return text if len(text) <= 240 else text[:240].rstrip() + "..."


def _stopped(runs: List[Mapping]) -> bool:
    from app.automation.runner import SKIPPED_BY_USER
    return any(r.get("status") == "cancelled" or str(r.get("note") or "").startswith(SKIPPED_BY_USER) for r in runs)


def did_not_work(runs: List[Mapping], created_at) -> Optional[dict]:
    """{"why", "tried"} of a test without one measured result, or None when it says nothing of the device. The warm-up
    counts: an AI model too slow for the PC never gets past it."""
    if str(created_at or "") < FROM or _stopped(runs):
        return None
    found = [r for r in runs if (r.get("status") in FAILED or r.get("status") == "skipped"
                                 and any(x in str(r.get("note")) for x in CANNOT_RUN))
             and not any(x in str(r.get("note")) for x in NOT_THE_DEVICE)]
    if not found:
        return None
    return {"why": reason(found[-1]), "tried": sum(r.get("status") in FAILED for r in found)}


def game_cannot(text) -> Optional[str]:
    """Why the game could not run, in a few words, when the reason is one of the device's own; else None."""
    return next((why for found, why in GAME_CANNOT.items() if found in str(text or "")), None)


def game_reason(note) -> Optional[str]:
    """Why this device cannot run a game at the settings this run's note keeps, or None."""
    return game_cannot(note) if "; Settings used: " in str(note or "") else None


def game_did_not_run(runs: List[Mapping], created_at) -> Optional[dict]:
    """{"why", "tried", "note"} of a game without one measured run that this device cannot run at its settings, or None."""
    if str(created_at or "") < FROM or _stopped(runs):
        return None
    found = [r for r in runs if r.get("status") in FAILED and game_reason(r.get("note"))]
    return {"why": game_reason(found[-1]["note"]), "tried": len(found), "note": found[-1]["note"]} if found else None


def not_supported(db) -> Dict[str, str]:
    """{test id: why} of the tests this PC tried and its graphics cannot run; one that gave a score since is not among
    them. They stay listed with it and are not run any more (owner 2026-12-26: a test that disappears after a run is strange)."""
    try:
        cur = db._get_connection().cursor()
        cur.execute("SELECT benchmark_name, note, timestamp FROM results r WHERE COALESCE(is_test, 0) = 0 AND ("
                    + " OR ".join(["note LIKE ?"] * len(NOT_SUPPORTED)) + ") AND NOT EXISTS (SELECT 1 FROM results n "
                    "WHERE n.benchmark_name = r.benchmark_name AND n.session_id >= r.session_id AND n.passed = 1 "
                    "AND n.score IS NOT NULL) ORDER BY id", [f"%{x}%" for x in NOT_SUPPORTED])
        return {name: f"{reason({'note': note})} (tried on {str(when)[:10]})" for name, note, when in cur.fetchall()}
    except Exception:                       # no database (or an older one): nothing is said
        return {}


def hung_here(db) -> Dict[str, dict]:
    """{test id: {"on": date, "driver": the graphics driver then}} of the tests that hung this PC's graphics card. Each
    stays out of runs of several tests until a later session finished all its runs (owner 2027-01-02: a hang comes and
    goes, so one good run is not enough). A hang with ROCm's OpenCL is not among them: the next run uses Mesa's."""
    try:
        cur = db._get_connection().cursor()
        cur.execute("SELECT benchmark_name, MAX(session_id), MAX(timestamp) FROM results r WHERE COALESCE(is_test, 0) = 0 "
                    "AND (" + " OR ".join(["note LIKE ?"] * len(HUNG)) + ") AND note NOT LIKE ? AND NOT EXISTS ("
                    "SELECT 1 FROM results n WHERE n.benchmark_name = r.benchmark_name AND n.session_id > r.session_id "
                    "GROUP BY n.session_id HAVING SUM(n.score IS NOT NULL AND n.passed = 1) > 0 "
                    "AND SUM(n.status IS NOT 'completed') = 0) GROUP BY benchmark_name",
                    [*(f"%{x}%" for x in HUNG), f"%{HUNG_ROCM}%"])
        rows = list(cur.fetchall())
    except Exception:                       # no database (or an older one): nothing is said
        return {}
    from app.test_report import drivers_of
    out = {}
    for name, sid, when in rows:
        try:
            driver = drivers_of(db.get_session_manifest(sid) or {})
        except Exception:                   # an older session: its driver is not known
            driver = ""
        out[name] = {"on": str(when)[:10], "driver": driver}
    return out


def left_out(runs: List[Mapping]) -> List[str]:
    """Why a result has fewer runs than it should: the runs that failed, and those the app skipped as too long."""
    done = {r.get("run_index") for r in runs if r.get("status") == "completed" and not r.get("is_warmup")}
    why = {}
    for r in runs:                          # a failed try and its retry have one number: the last one says it
        if r.get("status") in FAILED and not r.get("is_warmup") and r.get("run_index") not in done:
            why[r.get("run_index")] = reason(r)
    out = []
    for text in dict.fromkeys(why.values()):
        which = [str(n) for n, w in why.items() if w == text]
        out.append(f"Run{'s' if len(which) > 1 else ''} {' and '.join(which)} failed: {text}")
    for r in runs:
        note = str(r.get("note") or "")
        if r.get("status") == "skipped" and note.startswith(TOO_LONG):
            out.append("The other runs were skipped, it takes too long: " + note.split(": ", 1)[1])
    return out


def is_failure(pkg: Mapping) -> bool:
    return pkg["attribution"].get("kind") == KIND


def games_not_run(results: List[Mapping]) -> List[Mapping]:
    """The games a device cannot run at their settings (owner 2026-12-30): one that gave a number there at the same
    settings later is left out, on another build of the game too."""
    from app.library import games, view
    from app.library.compare import os_family
    when = lambda p: str(p["session"].get("created_at") or "").replace("T", " ")
    same = lambda p: (view.unit_of(p), os_family(p), *(games.of(p)[k] for k in ("game", "resolution", "preset")),
                      games.option_set(p, exact=True))
    kept = [p for p in results if games.of(p) and not p.get("deleted")]
    found, works = [p for p in kept if is_failure(p)], {}
    for p in kept if found else ():
        if not is_failure(p):
            works[same(p)] = max(works.get(same(p), ""), when(p))
    return [p for p in found if works.get(same(p), "") < when(p)]


def said(pkg: Mapping) -> str:
    """In a result's place: "Does not run: not enough graphics memory" of a game, "Did not work: ..." of a test."""
    from app.library import games
    return f"{'Does not run' if games.of(pkg) else 'Did not work'}: {pkg['result'].get('why')}"


def on_device(results: List[Mapping], part_key: str, names: Optional[Mapping[str, str]] = None) -> List[dict]:
    """The tests that did not work on a device or part, newest first: [{"test", "why", "tried", "date", "os"}]. One that
    gave a result there on the same system later is left out: it works now."""
    from app.library import view
    from app.library.compare import os_family
    kept = [p for p in results if not p.get("deleted")]
    by_id = {p["package_id"]: p for p in kept}
    from app.library import games                # a game stands with its settings among the games
    here = [p for p in (by_id[r["package_id"]] for r in view.rows(kept, part_key, names)) if not games.of(p)]
    when = lambda p: str(p["session"].get("created_at") or "").replace("T", " ")
    same = lambda p: (view.unit_of(p), os_family(p), p["test"].get("run_as") or p["test"]["id"], p["test"].get("name"))
    works = {}
    for p in kept:
        if not is_failure(p):
            for key in (same(p), same(p)[:3]) if p["test"].get("run_as") else (same(p),):   # Geekbench AI: three names
                works[key] = max(works.get(key, ""), when(p))
    out = {}
    for p in sorted((p for p in here if is_failure(p)), key=when, reverse=True):
        key = same(p)
        if key not in out and max(works.get(key, ""), works.get(key[:3], "")) < when(p):
            out[key] = {"test": p["test"].get("name") or p["test"]["id"], "why": p["result"].get("why") or "",
                        "tried": p["result"].get("tried") or 0, "date": when(p)[:10], "os": os_family(p)}
    return list(out.values())
