"""Speedometer 3.1 and JetStream 3.0 as automated workloads (owner, 2026-10-20), through app/web/cdp.py.

Each run: a new empty browser profile, the official page with ?startAutomatically (both pages read it: Speedometer
3.1 resources/shared/params.mjs and main.mjs, JetStream 3.0 utils/params.js, read on browserbench.org 2026-10-20),
then the score the page shows when it has finished:
- Speedometer 3.1: when benchmarkClient has results (main.mjs: _hasResults), #result-number holds the score and
  #summary the class "invalid" after an error (it is "valid" from the start, seen in Chrome 150 on 2026-10-20);
  its default 10 iterations, the official score.
- JetStream 3.0: #result-summary gets the class "done" and its .score the overall score (JetStreamDriver.js); a
  loading error turns #status into "error".
The browser window must be visible and the screen unlocked (needs_desktop): a hidden page is slowed down by the
browser. The browser's name and version (DevTools /json/version) are kept in the run's note: scores compare only
with the same browser and version. Nothing is uploaded by these pages.
"""

import shutil
import tempfile
import ntpath
import threading
import time
import urllib.request
from pathlib import Path
from typing import Callable, Optional, Tuple

from app.automation.workload import RunContext, Workload, WorkloadResult
from app.web import cdp

def _page(test_id: str, title: str) -> dict:
    """The current page of the benchmark (data/benchmark_definitions.py is the one place for its address)."""
    from data.benchmark_definitions import DEFINITIONS_BY_ID, get_default_page_version
    page = get_default_page_version(DEFINITIONS_BY_ID[test_id]) or {}
    version = str(page.get("version") or "")
    return {"id": test_id, "name": f"{title} {version}".strip(), "version": version or None,
            "url": str(page.get("url") or "") + "?startAutomatically"}


SPEEDOMETER = {
    **_page("speedometer", "Speedometer"), "unit": "score",
    "expected": 240, "timeout": 1200,
    # None while it runs; then "ERR:<text>" or the score's text
    # #summary is "valid" from the start (index.html): the run is over when benchmarkClient (main.mjs) has results
    "read": ("(() => { const c = globalThis.benchmarkClient; if (!c || !c._hasResults) return null;"
             " const s = document.getElementById('summary');"
             " if (s && s.className === 'invalid') return 'ERR:the page reported an error';"
             " return (document.getElementById('result-number') || {}).textContent || null; })()"),
}
JETSTREAM = {
    **_page("jetstream", "JetStream"), "unit": "points",
    "expected": 420, "timeout": 1800,
    "read": ("(() => { const st = document.getElementById('status');"
             " if (st && st.classList.contains('error')) return 'ERR:' + st.textContent.trim().slice(0, 200);"
             " const r = document.getElementById('result-summary');"
             " if (!r || !r.classList.contains('done')) return null;"
             " const s = r.querySelector('.score'); return s ? s.textContent : null; })()"),
}


NOT_LOADED = "encountered during page load"
# Chrome keeps 4086 MiB of the profile's drive free, and JetStream's big files do not load below that (Chromium's
# blob_memory_controller.cc). The Pi 5's /tmp is 4.0 GB of RAM: JetStream did not load there in most tries, and in
# none of the same tries with the profile on its card (2026-12-24)
PROFILE_FREE = 6 * 1024 ** 3


def _free(folder: Path) -> int:
    try:
        return shutil.disk_usage(folder).free
    except OSError:
        return 0


def profile_place(free: Callable = _free) -> Path:
    """The folder for a new browser profile: the temporary one, or the app's own when that has more room."""
    from app.paths import get_data_dir
    temp = Path(tempfile.gettempdir())
    if free(temp) >= PROFILE_FREE:
        return temp
    own = get_data_dir()
    try:
        own.mkdir(parents=True, exist_ok=True)
    except OSError:
        return temp
    return max(temp, own, key=free)


def _quiet(fn: Callable):
    """fn's value, or None while the browser is not ready (no answer yet, the page still loading)."""
    def call():
        try:
            return fn()
        except ConnectionError:         # the browser was closed: no use waiting
            raise
        except (OSError, ValueError, RuntimeError):
            return None
    return call


def parse_score(text) -> Tuple[Optional[float], Optional[str]]:
    if not isinstance(text, str) or not text.strip():
        return None, "no score on the page"
    if text.startswith("ERR:"):
        return None, text[4:].strip() or "the page reported an error"
    try:
        value = float(text.strip().replace(",", ""))
    except ValueError:
        return None, f"the score is not a number: {text.strip()[:40]!r}"
    return (value, None) if value > 0 else (None, f"score {value:g} is not above 0")


class WebBenchmarkWorkload(Workload):
    benchmark_type = "web"
    needs_desktop = True            # a hidden or locked page is slowed down
    warning = ("Opens the official page in a new browser window with an empty profile of its own (not your "
               "browser's profile); leave the window in front and the PC alone while it runs.")

    def __init__(self, spec: dict, browser: Optional[str] = None, finder: Callable = cdp.find_browser,
                 popen=None, connect=None, opener=None, clock=time.monotonic, others: Optional[Callable] = None,
                 chrome_offered: Optional[Callable[[], bool]] = None):
        self.spec = None            # not a tool spec (app/ui/automation_panel.py reads attributes then)
        self.page = spec
        self.id, self.display_name = spec["id"], spec["name"]
        self.timeout_seconds = spec["timeout"]
        self.verified = True        # real scores in the results library (read 2026-12-27)
        self._browser, self._finder = browser, finder
        self._chrome_offered = chrome_offered or self._chrome_installable
        # NucBox K10, 2026-11-14: Chrome 157 started by the app opened no DevTools port in 60 s (it did when started
        # by hand); the next browser found (Edge) is tried before the run fails
        self._others = others or ((lambda: [b for b in cdp.installed_browsers() if b != self.browser])
                                  if browser is None else (lambda: []))
        self._popen, self._connect, self._opener, self.clock = popen, connect, opener, clock
        self._started: Optional[float] = None

    @property
    def browser(self) -> Optional[str]:
        # looked up each time: Fedora 2026-11-19, Google Chrome installed while the app was open was not used
        return self._browser if self._browser is not None else self._finder()

    @property
    def progress(self):
        if self._started is None:
            return None
        gone = self.clock() - self._started
        return min(0.97, gone / self.page["expected"]), max(0.0, self.page["expected"] - gone)

    def _chrome_installable(self) -> bool:
        from app.install import plans
        return (plans.plan_for(self.id) or {}).get("fetch") == "chrome"

    def availability(self) -> Tuple[bool, str]:
        exe = self.browser
        if not exe:
            return False, "browser not installed: no Chrome, Edge or Chromium found (the web tests use one of them)"
        if is_chromium(exe) and self._chrome_offered():
            # owner, 2026-11-19: Google Chrome wherever Google ships it; Chromium only where it does not (Arch)
            return False, ("browser not installed: only Chromium found, and its scores are not comparable with "
                           "Google Chrome's: the Install button installs Google Chrome")
        return True, exe

    def executable(self) -> Tuple[Optional[str], str]:
        return self.browser, "Chrome, Edge or Chromium"

    def version(self) -> Optional[str]:
        return self.page["version"]

    def describe_command(self) -> Optional[str]:
        if not self.browser:
            return None
        return f'"{self.browser}" (new empty profile) {self.page["url"]}'

    def run(self, ctx: RunContext) -> WorkloadResult:
        """JetStream refuses to start when one of its files did not arrive (owner's Pi 5, 2026-12-23: 2 of 5 runs,
        after 13 s): nothing was measured yet, so the page is opened once more, and the note says so."""
        result = self._once(ctx)
        if (result.status == "invalid" and NOT_LOADED in (result.error or "")
                and not (ctx.stop_event and ctx.stop_event.is_set())):
            result = self._once(ctx)
            free = _free(self._place())
            if NOT_LOADED in (result.error or "") and free < PROFILE_FREE:
                result.error += f" The browser needs about 6 GB free for its files; {free / 1024 ** 3:.1f} GB are free."
            if result.note:
                result.note += "; opened twice: its files did not all load the first time"
        return result

    def _place(self) -> Path:
        return profile_place() if self.page is JETSTREAM else Path(tempfile.gettempdir())

    def _once(self, ctx: RunContext) -> WorkloadResult:
        first = self.browser
        if not first:
            return WorkloadResult(status="skipped", error=self.availability()[1])
        import subprocess
        popen = self._popen or subprocess.Popen
        stop = ctx.stop_event or threading.Event()
        timeout = float(ctx.timeout_seconds or self.timeout_seconds)
        shown = [first, "(new empty profile)", self.page["url"]]
        started = self.clock()
        self._started = started
        proc = ws = profile = port = None
        tried = []
        try:
            for exe in [first] + [b for b in self._others() if b != first]:
                if proc is not None:            # the one before did not answer: closed, its profile removed
                    cdp.end_browser(proc)
                    cdp.remove_profile(profile)
                    proc = None
                profile = Path(tempfile.mkdtemp(prefix="pcbm-browser-", dir=str(self._place())))
                shown = [exe, "(new empty profile)", self.page["url"]]
                try:
                    proc = popen(cdp.browser_command(exe, profile, self.page["url"]), stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                except OSError as e:
                    tried.append(f"{_name(exe)} could not start: {e}")
                    continue
                port = cdp.wait_for(lambda: cdp.read_active_port(profile), 60, stop)
                if port is not None or stop.is_set():
                    break
                tried.append(_no_port(exe, proc, profile))
            if port is None:
                return self._end(stop, "; ".join(tried) or "no browser could be started", shown, started)
            opener = self._opener or urllib.request.urlopen
            browser_name = ""
            try:
                browser_name = str(cdp.http_json(port, "/json/version", opener).get("Browser") or "")
            except (OSError, ValueError):
                pass
            url = cdp.wait_for(_quiet(lambda: cdp.page_socket_url(cdp.http_json(port, "/json/list", opener))), 30,
                               stop)
            if url is None:
                return self._end(stop, "the browser showed no page", shown, started)
            ws = cdp.WebSocket(url, **({"connect": self._connect} if self._connect else {}))
            page = cdp.Page(ws)
            left = max(1.0, timeout - (self.clock() - started))
            text = cdp.wait_for(_quiet(lambda: page.evaluate(self.page["read"])), left, stop, every=2.0)
            if stop.is_set():
                return WorkloadResult(status="cancelled", error="stopped by user", command=shown,
                                      duration_seconds=round(self.clock() - started, 3))
            if text is None:
                return WorkloadResult(status="timed_out", error=f"no score within {timeout:g} s", command=shown,
                                      duration_seconds=round(self.clock() - started, 3))
            score, why = parse_score(text)
            duration = round(self.clock() - started, 3)
            if score is None:
                return WorkloadResult(status="invalid", error=why, command=shown, duration_seconds=duration)
            # Chromium and Google Chrome both say "Chrome/157": the program run tells them apart (Fedora, 2026-11-19)
            note = (f"Browser: {browser_name or 'unknown'} ({_name(exe)}); Page: {self.page['url']}; new empty profile; "
                    "the page's default length")
            if is_chromium(exe):
                note += "; " + CHROMIUM_NOTE
            return WorkloadResult(status="completed", score=score, unit=self.page["unit"], note=note,
                                  metrics={}, command=shown, duration_seconds=duration)
        except (OSError, ValueError, RuntimeError, ConnectionError) as e:
            return WorkloadResult(status="failed", error=f"browser connection: {e}", command=shown,
                                  duration_seconds=round(self.clock() - started, 3))
        finally:
            self._started = None
            if ws is not None:
                ws.close()
            if proc is not None:
                cdp.end_browser(proc)
            if profile is not None:
                cdp.remove_profile(profile)

    def _end(self, stop, why: str, shown, started) -> WorkloadResult:
        status = "cancelled" if stop.is_set() else "failed"
        return WorkloadResult(status=status, error="stopped by user" if stop.is_set() else why, command=shown,
                              duration_seconds=round(self.clock() - started, 3))


# owner, 2026-11-19: Fedora's Chromium 157 was 30% behind Google Chrome 158 on Speedometer on the same PC
CHROMIUM_NOTE = "Chromium, not Google Chrome: not comparable with Google Chrome results"


def is_chromium(exe: str) -> bool:
    return "chromium" in ntpath.basename(exe).lower()


def _name(exe: str) -> str:
    return {"chrome.exe": "Chrome", "msedge.exe": "Edge"}.get(ntpath.basename(exe).lower(), ntpath.basename(exe))


def _no_port(exe: str, proc, profile: Path) -> str:
    """Why a browser gave no DevTools port, in words the report shows."""
    code = proc.poll() if hasattr(proc, "poll") else None
    try:
        filled = any(Path(profile).iterdir())
    except OSError:
        filled = False
    return (f"{_name(exe)} opened no DevTools port within 60 s ("
            + (f"it closed by itself with exit code {code}" if code is not None else "it was still running")
            + ("" if filled else "; it wrote nothing in its new profile folder") + ")")


def web_workloads() -> list:
    return [WebBenchmarkWorkload(SPEEDOMETER), WebBenchmarkWorkload(JETSTREAM)]
