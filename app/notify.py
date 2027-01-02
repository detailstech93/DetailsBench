"""Notes to the owner's phone about a run (owner 2026-12-15: a card hung and every later test failed for 1.5 h while
nobody looked; vault "Plan - phone notifications"). Off until the owner turns it on in Advanced.

Two ways: Home Assistant's companion app (POST /api/services/notify/mobile_app_<phone>, with the address and token of
the smart plug's window) or ntfy (JSON to the server's root). A note carries the device's name, the test's name, its
score with the report's trust word, or the reason, nothing else. Notes leave between two tests, never while one
measures, and a note that cannot be sent never stops a run. After the owner's own Stop or Skip nothing is sent."""

import json
import logging
import queue
import re
import threading
import time
import urllib.request
from typing import List, Optional

from app.telemetry import home_assistant as ha

logger = logging.getLogger(__name__)

KEY = "notify"                  # settings.json: {"way": "ha" or "ntfy", "phone", "server", "topic", "token", "every"}
NTFY = "https://ntfy.sh"
TOPIC = re.compile(r"[-_A-Za-z0-9]{1,64}\Z")
TIMEOUT = 5                     # seconds for one request
WAIT = 6                        # the next test waits this long at most for the note before it
MAX_REASON, MAX_LINES = 160, 6
LINK = re.compile(r"https?://\S+")

device = ""                     # the name on this device's reports (device_name_dialog)
last_problem = ""               # why the last note was not sent, for the window in Advanced
_tests: List[dict] = []         # the tests of the run (or line of games) that are over
_held: Optional[dict] = None    # the last test's own note: the run's note says the same when nothing follows
_queue: "queue.Queue" = queue.Queue()
_sender: Optional[threading.Thread] = None


def settings() -> dict:
    from app.paths import get_data_dir, load_settings
    data = load_settings(get_data_dir())[0]
    own = data.get(KEY) if isinstance(data.get(KEY), dict) else {}
    return {**own, "ha_url": str(data.get(ha.URL_KEY) or ""), "ha_token": str(data.get(ha.TOKEN_KEY) or "")}


def missing(to: dict) -> Optional[str]:
    """What is not filled in yet, or None when a note can be sent."""
    if to.get("way") == "ha":
        if not (to.get("ha_url") and to.get("ha_token")):
            return "Fill in Home Assistant's address and token."
        return None if to.get("phone") else "Pick a phone."
    if to.get("way") == "ntfy":
        if not TOPIC.match(to.get("topic") or ""):
            return "The topic is 1 to 64 letters, numbers, - or _."
        return None
    return "Notifications are off."


def _open(req, timeout):
    return ha.open_url(req, timeout=timeout)


def _request(url: str, token: str, body: Optional[dict] = None):
    if not url.lower().startswith(("http://", "https://")):
        raise ValueError("the address must start with http:// or https://")
    headers = {"Content-Type": "application/json", **({"Authorization": f"Bearer {token}"} if token else {})}
    req = urllib.request.Request(url, headers=headers, data=None if body is None else json.dumps(body).encode("utf-8"))
    with _open(req, TIMEOUT) as res:
        return json.loads(res.read().decode("utf-8") or "null")


def phones(url: str, token: str) -> List[str]:
    """The phones with Home Assistant's app: its notify services named mobile_app_..."""
    found = _request(url.strip().rstrip("/") + "/api/services", token.strip())
    return sorted(s for d in found if d.get("domain") == "notify" for s in d.get("services") or {}
                  if s.startswith("mobile_app_"))


def send(to: dict, title: str, text: str, urgent: bool = False, link: str = "") -> None:
    """One note, now. Raises when it was not taken."""
    why = missing(to)
    if why:
        raise ValueError(why)
    if to["way"] == "ha":
        # ttl 0 + high: Android otherwise holds a note back until the screen is on
        data = {"ttl": 0, "priority": "high", "group": "DetailsBench", "channel": "DetailsBench"}
        if link:
            data.update(clickAction=link, url=link)         # Android, iOS
        _request(f"{to['ha_url'].rstrip('/')}/api/services/notify/{to['phone']}", to["ha_token"],
                 {"title": title, "message": text, "data": data})
    else:
        _request((to.get("server") or NTFY).rstrip("/"), to.get("token") or "",
                 {"topic": to["topic"], "title": title, "message": text, "priority": 4 if urgent else 3,
                  **({"click": link} if link else {})})


def _work():
    global last_problem
    while True:
        args = _queue.get()
        try:
            send(*args)
            last_problem = ""
        except Exception as e:              # the text of urllib's errors holds no address, topic or token
            last_problem = str(e)
            logger.warning("A phone note was not sent: %s", e)
        finally:
            _queue.task_done()


def _later(to: dict, title: str, text: str, urgent: bool = False, link: str = "") -> None:
    global _sender
    if _sender is None or not _sender.is_alive():
        _sender = threading.Thread(target=_work, daemon=True, name="phone-notes")
        _sender.start()
    _queue.put((to, title, text, urgent, link))


def flush(seconds: float = WAIT) -> None:
    """Wait until the notes have left, so none is sent while the next test measures."""
    end = time.monotonic() + seconds
    while _queue.unfinished_tasks and time.monotonic() < end:
        time.sleep(0.02)


def _reason(text) -> str:
    from app.problem_report import main_reason, scrub
    text = " ".join(scrub(LINK.sub("", main_reason(text) or "no reason given")).split())
    return text if len(text) <= MAX_REASON else text[:MAX_REASON - 1].rstrip() + "…"


def _word(session, test_id: str) -> str:
    """The word at the top of the test's report (owner 2026-12-29): Trusted, Use with care or Run again. "" unknown."""
    try:
        from app import trust
        from app.export import build_session_export
        db, session_id = session
        row = next(s for s in db.search_sessions(include_test=True) if s["id"] == session_id)
        return trust.WORD.get(trust.verdict(build_session_export(db, session_id, listed=row), test_id)["level"], "")
    except Exception:                       # the note goes without the word
        logger.exception("Phone note: no trust word")
        return ""


def outcome(name: str, records) -> dict:
    """{"name", "kind": ok, failed or skipped, "text", "tell": worth a note of its own when only problems are sent}."""
    from app.automation.runner import DROPPED_BY_USER, GPU_BACK, GPU_NOT_RUN, NOT_RUN, SKIPPED_BY_USER, gpu_hung
    from app.library.failures import game_cannot
    from app.problem_report import FAILED
    from app.ui.run_tests import RESULT_PAGE
    measured = [r for r in records if not r.is_warmup]
    good = [r for r in measured if r.result.status == "completed"]
    bad = [r for r in records if r.result.status in FAILED]
    if any(RESULT_PAGE.search(str(r.result.error or "")) for r in measured) and not good:
        return {"name": name, "kind": "ok", "tell": False,
                "text": "done. Its scores are not in yet: type them on the PC, now or later (Results > My runs)."}
    if good:
        scores = [r.result.score for r in good if r.result.score is not None]
        mean = sum(scores) / len(scores) if scores else None
        text = "done" if mean is None else (f"{mean:,.0f}" if mean >= 1000 else f"{mean:,.4g}")
        text = f"{text} {good[-1].result.unit or ''}".strip() if scores else text
        # a failed try that worked when it was run again is no problem
        lost = ({r.run_index for r in bad if not r.is_warmup} - {r.run_index for r in good})
        if lost:
            text += f" ({len(lost)} of {len(lost | {r.run_index for r in good})} runs failed: {_reason(bad[-1].result.error)})"
        return {"name": name, "kind": "ok", "text": text, "tell": bool(lost), "scored": True}
    # the runs after a failed one only say that they were not run (RDR2 on a laptop, 2026-12-30)
    told = [r for r in bad if not str(r.result.error or "").startswith(NOT_RUN)]
    last = (told or bad or list(records))[-1].result
    error = str(last.error or "").split("; After it: ")[0]
    if last.status == "skipped":
        quiet = error.startswith((SKIPPED_BY_USER, DROPPED_BY_USER, GPU_NOT_RUN))
        return {"name": name, "kind": "skipped", "text": _reason(error), "tell": not quiet, "quiet": quiet}
    text = f"failed: {game_cannot(error) or _reason(error or last.status)}"
    if gpu_hung(last):
        text += "\nThe graphics card stopped answering. " + (
            "It works again: the other tests go on." if GPU_BACK in f"{last.error} {last.note}" else
            "The other tests that use it are not run. Restart the PC.")
    return {"name": name, "kind": "failed", "text": text, "tell": True}


def _title(what: str) -> str:
    return f"{device or 'DetailsBench'}: {what}"


def _release() -> None:
    global _held
    held, _held = _held, None
    if held is None:
        return
    to = settings()
    if missing(to) is None and (held["tell"] or (to.get("every") and not held.get("quiet"))):
        what = {"ok": "test done", "failed": "test failed", "skipped": "test skipped"}[held["kind"]]
        _later(to, _title(what), f"{held['name']}: {held['text']}", held["tell"])


def _over(result: dict, last: bool) -> None:
    global _held
    _release()
    _tests.append(result)
    _held = result
    if not last:
        _release()
        flush()


def one_over(name: str, records, last: bool = False, session=None) -> None:
    """A test ended (the runner's thread, before the next test starts). `last`: nothing follows it in its plan.
    session: (database, session id), for the trust word."""
    try:
        if records:
            result = outcome(name, records)
            if result.pop("scored", False) and session and missing(settings()) is None:
                word = _word(session, records[0].workload_id)
                result["text"] += f" · {word}" if word else ""
            _over(result, last)
    except Exception:                       # a note is never worth a failed run
        logger.exception("Phone note")


def failed(name: str, why: str) -> None:
    """A game or a plan that left no run at all."""
    try:
        why = str(why or "")
        why = why[len("failed: "):] if why.startswith("failed: ") else why
        _over({"name": name, "kind": "failed", "text": f"failed: {_reason(why)}", "tell": True}, True)
    except Exception:
        logger.exception("Phone note")


def next_in_line() -> None:
    """Another test of the line follows: the note held for the last one leaves now."""
    try:
        _release()
    except Exception:
        logger.exception("Phone note")


def run_over(stopped: bool = False, link: str = "") -> None:
    """The run, with the games in line after it, is over. Nothing when the owner stopped it, or no test ran."""
    global _held
    tests, held = list(_tests), _held
    _tests.clear()
    _held = None
    try:
        to = settings()
        if stopped or not tests or missing(to) is not None or all(t.get("quiet") for t in tests):
            return
        if len(tests) == 1:
            lines = [f"{tests[0]['name']}: {tests[0]['text']}"]
        else:
            counts = [f"{sum(t['kind'] == kind for t in tests)} {word}"
                      for kind, word in (("ok", "OK"), ("failed", "failed"), ("skipped", "skipped"))]
            lines = [", ".join(c for c in counts if not c.startswith("0 "))]
            told = [t for t in tests if t["tell"] or (t is held and to.get("every") and not t.get("quiet"))]
            lines += [f"{t['name']}: {t['text'].splitlines()[0]}" for t in told[:MAX_LINES]]
            lines += [f"and {len(told) - MAX_LINES} more"] if len(told) > MAX_LINES else []
        _later(to, _title("run ended"), "\n".join(lines), any(t["tell"] for t in tests), link)
    except Exception:
        logger.exception("Phone note")
