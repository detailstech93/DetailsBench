"""What did not work on a device, for the library (owner 2026-12-25: a test that failed in every run left no trace
there, as if it had never been tried). Only what says something of the device: not what the user stopped or skipped,
a program that is not installed or allowed, or a slip of the app's own. Vault "Plan - what did not work in the
library (2026-12-25)"."""

import re
from typing import List, Mapping, Optional

FROM = "2026-12-25"             # earlier sessions' failures are mostly the app's own of those days, fixed since
KIND = "failed"
TOO_LONG = ("Skipped after one counted run: ", "Skipped: ")     # app/automation/runner.py writes them
FAILED = ("failed", "timed_out", "invalid", "crashed")
# a test that was not run because this device cannot run it (any other "skipped": not installed, not accepted...)
CANNOT_RUN = ("not enough memory", "found no GPU it can render on", "found no NVIDIA GPU")
NOT_THE_DEVICE = ("the app ended during this run", "workload raised:", "the screen was locked", "not answered", "declined",
                  "stopped answering in",                   # not run: another test hung the card
                  "did not happen within", "brought to the front", "happened (closed or crashed)",      # app/simulation
                  "DevTools", "browser connection", "too briefly to measure",
                  "printed no scores, only its result page", "only on its result page")      # the score waits to be typed
TIMEOUT = re.compile(r"^(?:timeout after|no score within) ([\d.]+) s\b.*", re.S)


def _own_words(note) -> str:
    """The run's own error, without why it was an extra run, the cooling wait before it or a game's settings."""
    text = re.sub(r"^Extra run: .*?extra run \d+ of \d+; ", "", str(note or ""))
    return re.split(r"; (?:Before it|Forced): ", text)[0]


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


def on_device(results: List[Mapping], part_key: str, names: Optional[Mapping[str, str]] = None) -> List[dict]:
    """The tests that did not work on a device or part, newest first: [{"test", "why", "tried", "date", "os"}]. One that
    gave a result there on the same system later is left out: it works now."""
    from app.library import view
    from app.library.compare import os_family
    kept = [p for p in results if not p.get("deleted")]
    by_id = {p["package_id"]: p for p in kept}
    here = [by_id[r["package_id"]] for r in view.rows(kept, part_key, names)]
    when = lambda p: str(p["session"].get("created_at") or "").replace("T", " ")
    same = lambda p: (p["pc"]["unit_id"], os_family(p), p["test"].get("run_as") or p["test"]["id"], p["test"].get("name"))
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
