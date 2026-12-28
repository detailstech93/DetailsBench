"""llama-benchy 0.4.0 (MIT) against LM Studio's OpenAI-compatible server, as a Workload.

One run: `llama-benchy --base-url <server>/v1 --model <id> --pp N --tg N --depth D... --concurrency C...
[--enable-prefix-caching] --runs R --format json --save-result <run folder>/llama_benchy.json`.
JSON shape read from real 0.4.0 runs on this computer (2026-10-18), including several depths and
concurrency levels with prefix caching.

The result has one row per concurrency level and context depth: prompt processing (pp, tok/s), token
generation (tg, tok/s; total and per request), time to first response (TTFR, ms) and end-to-end time to
first token (E2E TTFT, ms). With prefix caching, each depth above 0 also has a "context prefill" row: the
first request that loads the context, measured separately from the follow-up that reuses the cache.
Score = tg (total tok/s) of the lowest concurrency at the lowest depth, measured phase. Every row is a
metric (pp_tok_s@d2048_c2, ctx_pp_tok_s@d2048_c1, ...) and llama_benchy_report.md is written to the
run folder.

Recorded with every run (ai_run.json in the run folder): LM Studio's model record (model, quantization,
arch, format, backend, context), the llama-benchy version, the tokenizer it used, depths, concurrency
levels, prefix caching and latency mode. When the model's Hugging Face tokenizer cannot be loaded,
llama-benchy falls back to the gpt2 tokenizer: token counts are then an approximation, and that is
recorded, never hidden.

Do not run while LM Studio is used for something else on this computer (for example a local coding
agent): the numbers would measure both. Status mapping is the same as CliWorkload.
"""

import hashlib
import json
import os
import math
import re
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from app.ai import lmstudio
from app.automation.process import run_process
from app.automation.workload import RunContext, Workload, WorkloadResult, run_ended
from app.windows_block import exit_text, import_problem, smart_app_control_on

VERSION = "0.4.0"
RESULT_FILE = "llama_benchy.json"
REPORT_FILE = "llama_benchy_report.md"
FALLBACK = "Falling back to 'gpt2' tokenizer"
WARNING = ("Do not use LM Studio for anything else during this run (for example a local coding agent on this "
           "computer): the numbers would measure both.")
# (JSON key, metric name, unit, report column)
COLUMNS = (("pp_throughput", "pp_tok_s", "tok/s", "pp (tok/s)"),
           ("tg_throughput", "tg_tok_s", "tok/s", "tg total (tok/s)"),
           ("tg_req_throughput", "tg_req_tok_s", "tok/s", "tg per request (tok/s)"),
           ("peak_throughput", "peak_tok_s", "tok/s", "tg peak (tok/s)"),
           ("ttfr", "ttfr_ms", "ms", "TTFR (ms)"),
           ("e2e_ttft", "e2e_ttft_ms", "ms", "E2E TTFT (ms)"))

# llama-benchy takes its prompts from a book it downloads once into ~/.cache/llama-benchy/<md5 of the URL>.txt and
# keeps for good (its corpus.py, 0.4.0). The owner's GEEKOM, 2026-11-17: gutenberg.org answered 503 on its first
# run, so all 21 runs failed; now the Install button downloads it with the model and the tests wait for it.
BOOK_URL = "https://www.gutenberg.org/files/1661/1661-0.txt"     # its default --book-url (Sherlock Holmes)
# Project Gutenberg's own mirror (PGLAF, the foundation behind it), tried when gutenberg.org fails: it served exactly
# the pinned text on 2026-11-17 while gutenberg.org answered 503 (the cache file keeps BOOK_URL's name)
BOOK_MIRROR = "https://gutenberg.pglaf.org/1/6/6/1661/1661-0.txt"
BOOK_MARK = "*** START OF THE PROJECT GUTENBERG EBOOK"             # it keeps the text from here
# that text as served (CRLF lines), from the laptop's own copy of 2026-10-18; a newer version is used too, marked
BOOK_SHA256 = "8a2f79a2f4601cfe6e25830c29c1a25c7a3d906285a989948117568f8077ab2c"
BOOK_MISSING = ("llama-benchy's prompt text (a public-domain book from gutenberg.org) is not installed yet: "
                "press Install")     # "not installed": the state with Install
# lms load with MTP on a model without it (2026-12-03, qwen/qwen3.6-27b): "MTP speculative decoding requires a GGUF
# model with a bundled supported MTP head". Trying again cannot change it (app/automation/runner.NO_RETRY_ERRORS)
NO_MTP_HEAD = re.compile(r"MTP .*requires .*MTP head", re.I)
NO_MTP_HEAD_ERROR = "The model has no MTP head"


def book_path(home: Optional[Path] = None) -> Path:
    return (Path(home) if home else Path.home()) / ".cache" / "llama-benchy" / (
        hashlib.md5(BOOK_URL.encode()).hexdigest() + ".txt")


def book_missing(home: Optional[Path] = None) -> Optional[str]:
    """Why llama-benchy cannot run yet (its book is not in its cache), or None."""
    return None if book_path(home).is_file() else BOOK_MISSING


def fetch_book(home: Optional[Path] = None, opener: Callable = urllib.request.urlopen) -> Optional[str]:
    """Put the book into llama-benchy's cache as it would itself; None when it is there, else why not."""
    path = book_path(home)
    if path.is_file():
        return None
    failed = []
    for url in (BOOK_URL, BOOK_MIRROR):
        try:
            with opener(url, timeout=60) as response:
                data = response.read(5_000_000)
            break
        except (OSError, ValueError) as e:
            failed.append(f"{url.split('/')[2]}: {e}")
    else:
        return f"Project Gutenberg did not send llama-benchy's prompt text ({'; '.join(failed)}); try Install again later"
    text = data.decode("utf-8", errors="replace")
    start = text.find(BOOK_MARK)
    text = text[start:] if start != -1 else text
    if not text.strip():
        return "gutenberg.org sent an empty text"
    # another version than the pinned one is kept and used: its runs say so (book_changed) (owner, 2026-11-17)
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(".part")
    with open(part, "w", encoding="utf-8") as f:          # as llama-benchy writes it (text mode)
        f.write(text)
    os.replace(part, path)
    return None


def book_changed(home: Optional[Path] = None) -> Optional[str]:
    """The first 16 hex of the book's SHA-256 when it is another version than the pinned one, else None. llama-benchy
    writes it in text mode (Windows: CRLF lines come back as CR CR LF), so that is undone first."""
    try:
        data = book_path(home).read_bytes().replace(b"\r\r\n", b"\r\n")
    except OSError:
        return None
    digest = hashlib.sha256(data).hexdigest()
    return None if digest == BOOK_SHA256 else digest[:16]


def benchy_path(python: str = sys.executable, env=None, frozen: Optional[bool] = None) -> Optional[Path]:
    """llama-benchy's script: PCBM_LLAMA_BENCHY, else next to the app's Python (installed into .venv with pip).
    The packaged app has no Python folder, so there only PCBM_LLAMA_BENCHY is used."""
    env = os.environ if env is None else env
    override = env.get("PCBM_LLAMA_BENCHY")
    if override and Path(override).is_file():
        return Path(override)
    if getattr(sys, "frozen", False) if frozen is None else frozen:
        return None
    folder = Path(python).parent
    for name in ("llama-benchy.exe", "llama-benchy"):
        if (folder / name).is_file():
            return folder / name
    return None


# the same text every request: llama-benchy sends no sampling settings, so the server picked words at random and the
# speed of one request varied (owner's laptop 2026-11-27, Qwen3.8 27B in LM Studio, 128 tokens: 29.6-32.3 tok/s at
# the server's default, 31.2-31.5 with these; s162 gave 30.6-38.3 inside one run)
SAMPLING = "temperature=0,seed=42"


def build_command(exe: str, base_url: str, model: str, pp: int, tg: int, depths: Sequence[int],
                  runs: int, result_path: str, concurrency: Sequence[int] = (1,),
                  prefix_caching: bool = False) -> List[str]:
    return [exe, "--base-url", base_url.rstrip("/") + "/v1", "--model", model,
            "--pp", str(pp), "--tg", str(tg), "--depth", *[str(d) for d in depths],
            "--concurrency", *[str(c) for c in concurrency],
            *(["--enable-prefix-caching"] if prefix_caching else []),
            "--runs", str(runs), "--extra-body", SAMPLING, "--format", "json", "--save-result", result_path]


def _mean(entry) -> Optional[float]:
    value = entry.get("mean") if isinstance(entry, dict) else entry
    ok = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value > 0
    return float(value) if ok else None


def result_rows(data: Mapping) -> List[Dict[str, object]]:
    """One row per benchmark entry: concurrency, depth, phase and the COLUMNS means (missing ones left out)."""
    rows = []
    for b in data.get("benchmarks") or []:
        if not isinstance(b, dict):
            continue
        row = {"concurrency": b.get("concurrency", 1), "depth": b.get("context_size", 0),
               "phase": "context prefill" if b.get("is_context_prefill_phase") else "measured"}
        for key, name, _unit, _col in COLUMNS:
            value = _mean(b.get(key))
            if value is not None:
                row[name] = round(value, 3)
        rows.append(row)
    return rows


def parse_result(text: str) -> Tuple[Optional[float], Dict[str, object], Optional[str]]:
    """(score tok/s, metrics, error). A missing value is left out, never 0."""
    try:
        data = json.loads(text)
    except ValueError as e:
        return None, {}, f"not JSON: {e}"
    if not isinstance(data, dict):
        return None, {}, "not a result object"
    rows = result_rows(data)
    metrics: Dict[str, object] = {}
    for row in rows:
        prefix = "ctx_" if row["phase"] == "context prefill" else ""
        for _key, name, unit, _col in COLUMNS:
            if name in row:
                metrics[f"{prefix}{name}@d{row['depth']}_c{row['concurrency']}"] = (row[name], unit)
    measured = sorted((r for r in rows if r["phase"] == "measured" and "tg_tok_s" in r),
                      key=lambda r: (r["concurrency"], r["depth"]))
    if not measured:
        return None, metrics, "no token generation throughput in the result"
    latency = _mean(data.get("latency_ms"))
    if latency is not None:
        metrics["api_latency_ms"] = (round(latency, 3), "ms")
    metrics["llama_benchy_version"] = str(data.get("version", ""))
    metrics["prefix_caching"] = str(bool(data.get("prefix_caching_enabled")))
    metrics["latency_mode"] = str(data.get("latency_mode", ""))
    return measured[0]["tg_tok_s"], metrics, None


def report_markdown(data: Mapping, ai_run: Mapping) -> str:
    """The run as a readable report: settings, then one table row per concurrency level and depth."""
    def fmt(v):
        return "-" if v is None else (f"{v:,.1f}" if isinstance(v, float) else str(v))
    lines = [f"# llama-benchy report: {ai_run.get('model', data.get('model', '?'))}", ""]
    for label, key in (("Server", "server"), ("Quantization", "quantization"), ("Architecture", "arch"),
                       ("Backend", "backend"), ("Loaded context", "context_length"), ("Tokenizer", "tokenizer"),
                       ("llama-benchy", "tool_version")):
        if ai_run.get(key) is not None:
            lines.append(f"- {label}: {ai_run[key]}")
    lines += [f"- Prompt / generated tokens: {ai_run.get('pp')} / {ai_run.get('tg')}",
              f"- Sampling: {ai_run.get('sampling') or 'the server default (before 2026-11-27)'}",
              *([f"- Speculative decoding: {ai_run['speculative']}"] if ai_run.get("speculative") else []),
              f"- Context depths: {', '.join(str(d) for d in ai_run.get('depths', []))}",
              f"- Concurrency levels: {', '.join(str(c) for c in ai_run.get('concurrency', []))}",
              f"- Prefix caching: {'on' if data.get('prefix_caching_enabled') else 'off'}",
              f"- Runs per test: {ai_run.get('runs')}",
              f"- Latency mode: {data.get('latency_mode', '-')}, API latency: {fmt(_mean(data.get('latency_ms')))} ms",
              "", "| Concurrency | Depth | Phase | " + " | ".join(c[3] for c in COLUMNS) + " |",
              "|" + "---|" * (3 + len(COLUMNS))]
    for row in sorted(result_rows(data), key=lambda r: (r["concurrency"], r["depth"], r["phase"] == "measured")):
        lines.append(f"| {row['concurrency']} | {row['depth']} | {row['phase']} | "
                     + " | ".join(fmt(row.get(c[1])) for c in COLUMNS) + " |")
    lines += ["", "pp = prompt processing, tg = token generation, TTFR = time to first response, "
              "E2E TTFT = end-to-end time to first token. A context prefill row is the request that loads the "
              "context (prefix caching on); the measured row after it reuses the cache. '-' = not reported."]
    if str(ai_run.get("tokenizer", "")).startswith("gpt2"):
        lines.append("Token counts use the gpt2 tokenizer (the model's own was not available): approximate.")
    if ai_run.get("prompt_book"):
        lines.append(f"Prompts from another version of the book than the app's ({ai_run['prompt_book']}): compared "
                     "only with runs on the same text.")
    return "\n".join(lines) + "\n"


def tokenizer_used(log_text: str, model: str) -> str:
    return "gpt2 (fallback; token counts are approximate)" if FALLBACK in log_text else model


NOT_ENOUGH_MEMORY = "not enough memory"
TERMINATED = re.compile(r'"error"\s*:\s*"terminated"')
SERVER_ERROR = re.compile(r'"message"\s*:\s*"((?:[^"\\]|\\.)*)"')
NEEDS_GB = re.compile(r"requires approximately ([0-9.]+ ?[GM]B)")


def server_error(log: str, model: str) -> Optional[str]:
    """Why LM Studio answered with an error (llama-benchy prints its JSON), or None. Radxa Dragon Q8B, 2026-10-22: the
    27B model needs about 19.24 GB on a 15 GB board; LM Studio refused to load it and the report said "exit code 1"."""
    if TERMINATED.search(log or ""):       # Windows ARM board, 2026-10-23: the engine died at "Prompt processing 0%"
        from app.automation.runner import CRASH_ERRORS
        return (f"{CRASH_ERRORS[0]} while running {model} (its server answered \"terminated\"); LM Studio's engine "
                "does not work with this model on this computer, so it is not run again")
    found = SERVER_ERROR.search(log or "")
    if not found:
        return None
    message = found.group(1).replace('\\"', '"')
    if "failed to allocate" in message or "out of memory" in message.lower():
        return (f"{NOT_ENOUGH_MEMORY}: the graphics memory was too small to load {model} ({message[:160]}); "
                "choose a smaller model")
    if "insufficient system resources" in message:
        needs = NEEDS_GB.search(message)
        return (f"{NOT_ENOUGH_MEMORY}: LM Studio would not load {model}"
                + (f" (it needs about {needs.group(1)})" if needs else "")
                + " so the computer does not freeze; choose a smaller model")
    return "LM Studio: " + message[:300]


def parse_ints(text: str, minimum: int) -> Optional[List[int]]:
    """'0 4096, 8192' -> [0, 4096, 8192] (sorted, no duplicates); None when any value is not a whole number."""
    try:
        values = sorted({int(v) for v in text.replace(",", " ").split()})
    except ValueError:
        return None
    return values if values and values[0] >= minimum else None


PAGE_LIMITS = {"pp": (1, 262144), "tg": (1, 65536)}         # as the PC's settings window
PAGE_LISTS = {"depths": (0, 2_000_000), "concurrency": (1, 256)}
MAX_LEVELS = 10


def settings_from_page(given: object) -> Tuple[Optional[dict], str]:
    """The phone page's llama-benchy settings (app/remote), every value checked: (settings, "") or (None, why).
    That the model is one LM Studio has is checked where its list is known (app/ui/remote_control.py)."""
    def whole(v, low, high):
        return isinstance(v, int) and not isinstance(v, bool) and low <= v <= high

    if not isinstance(given, dict):
        return None, "llama-benchy's settings are not valid"
    out: dict = {"model": given.get("model")}
    if not isinstance(out["model"], str) or not 0 < len(out["model"]) <= 300:
        return None, "choose a model"
    for key, (low, high) in PAGE_LIMITS.items():
        if not whole(given.get(key), low, high):
            return None, f"{key} must be a whole number from {low} to {high}"
        out[key] = given[key]
    for key, (low, high) in PAGE_LISTS.items():
        values = given.get(key)
        if not isinstance(values, list) or not 0 < len(values) <= MAX_LEVELS or \
                not all(whole(v, low, high) for v in values):
            return None, f"{key} must be 1 to {MAX_LEVELS} whole numbers from {low} to {high}"
        out[key] = sorted(set(values))
    for key in ("prefix_caching", "mtp"):
        if not isinstance(given.get(key), bool):
            return None, f"{key} must be true or false"
        out[key] = given[key]
    return out, ""


def unload_model(model: Optional[str]) -> None:
    """`lms unload <model>`, or `lms unload --all` for None (LM Studio's own command); nothing happens when lms is
    missing or it fails."""
    lms = lmstudio.lms_path()
    if lms is None:
        return
    lmstudio.wake(lms)
    try:
        subprocess.run([str(lms), "unload"] + ([model] if model else ["--all"]), capture_output=True, timeout=60,
                       stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        pass


def unload_all_models() -> None:
    unload_model(None)


class LlamaBenchyWorkload(Workload):
    SETTINGS = ("model", "pp", "tg", "depths", "concurrency", "prefix_caching", "mtp")
    id = "llama_benchy"
    display_name = "llama-benchy (LM Studio)"
    benchmark_type = "ai"
    timeout_seconds = 1800
    verified = True                   # checked with real runs on this computer (2026-10-18)
    warning = WARNING
    checks_memory = True              # the owner's model is checked against the free memory (model_set does its own)
    unload_jit = True                 # a model LM Studio loaded for this run is unloaded after it
    unload_all_first = True           # `lms unload --all` before the run
    speculative = None                # what the run loaded with: "MTP off", "MTP on", or why it is not known
    mtp = False                       # the owner's choice in the dialog; off: the steady score (owner 2026-11-27)
    loads_model = True                # loads the chosen model itself (so MTP is set), not LM Studio's JIT load
    _lms_load: Optional[Callable] = None   # (argv, timeout) -> (code, text); model_set._run when None
    _sizes: Callable = staticmethod(lmstudio.model_sizes)
    model_gib = None                  # the chosen model's file, to tell later how much of it the graphics held
    _lms_path: Optional[Callable] = None   # () -> lms; lmstudio.lms_path when None

    def __init__(self, model: Optional[str], base_url: str = lmstudio.DEFAULT_URL, pp: int = 512, tg: int = 128,
                 depths: Sequence[int] = (0,), runs: int = 1, exe: Optional[Path] = None,
                 read_models: Callable = lmstudio.read_models,
                 read_runtimes: Callable[[], Dict[str, str]] = lambda: lmstudio.read_runtimes(lmstudio.lms_path()),
                 concurrency: Sequence[int] = (1,), prefix_caching: bool = False, unload: Callable = None,
                 unload_all: Callable = None, start_server: Callable[[], Optional[str]] = None):
        self.model, self.base_url, self.pp, self.tg = model, base_url, pp, tg
        self.depths, self.runs = list(depths), runs
        self.concurrency, self.prefix_caching = list(concurrency), prefix_caching
        self.exe = exe if exe is not None else benchy_path()
        self._read_models, self._read_runtimes = read_models, read_runtimes
        self._unload = unload or unload_model
        self._unload_all = unload_all or unload_all_models
        self._start_server = start_server or lmstudio.start_server

    def configure(self, settings: Mapping):
        """Settings from the panel's dialog: model, pp, tg, depths, concurrency, prefix_caching, mtp."""
        for key in self.SETTINGS:
            if key in settings:
                setattr(self, key, settings[key])

    def settings_now(self) -> dict:
        return {key: getattr(self, key) for key in self.SETTINGS}

    def availability(self) -> Tuple[bool, str]:
        if not self.exe:
            return False, "llama-benchy not installed in the app's Python (or set PCBM_LLAMA_BENCHY)"
        if smart_app_control_on():              # it runs in the app's own Python and needs numpy
            try:
                import numpy  # noqa: F401
            except ImportError as e:
                return False, import_problem("numpy", e)
        missing = book_missing()
        return (False, missing) if missing else (True, str(self.exe))

    def executable(self) -> Tuple[Optional[str], str]:
        return (str(self.exe) if self.exe else None), "app Python scripts folder"

    def version(self) -> Optional[str]:
        return VERSION

    def describe_command(self) -> Optional[str]:
        if not self.exe:
            return None
        return subprocess.list2cmdline(self._command("<run folder>/" + RESULT_FILE))

    def _command(self, result_path: str) -> List[str]:
        return build_command(str(self.exe), self.base_url, self.model or "<model>", self.pp, self.tg, self.depths,
                             self.runs, result_path, self.concurrency, self.prefix_caching)

    def _ensure_server(self) -> Optional[str]:
        """None when LM Studio's server answers (started here if needed, like the fixed models'), else why not. The
        settings window starts it too, but a resumed or command-line run has no window (Fedora, 2026-10-23: "Cannot
        connect to host localhost:1234")."""
        try:
            self._read_models(self.base_url)
            return None
        except (OSError, ValueError):
            pass
        why = self._start_server()
        try:
            self._read_models(self.base_url)
            return None
        except (OSError, ValueError):
            return f"LM Studio's server does not answer on {self.base_url} (lms server start: {why or 'no answer'})"

    def _model_record(self) -> Dict[str, object]:
        try:
            models = self._read_models(self.base_url)
        except (OSError, ValueError):
            return {"server": "LM Studio", "model": self.model}
        found = next((m for m in models if m.get("id") == self.model), {"id": self.model})
        return lmstudio.run_record(found, self._read_runtimes())

    def _memory_short(self) -> Optional[str]:
        """NucBox K10, 2026-11-14: the owner's chosen Qwen3.8 27B (about 21 GB) on 12 GB free, graphics sharing the
        memory: LM Studio answered "Loading model" until it failed, 7 times. The model set's check, for its models.
        shortcut: a model not in the model set is not checked; upgrade with LM Studio's own size of it."""
        from app.ai import model_set
        known = next((m for m in model_set.all_models().values() if m[1] == self.model), None)
        return model_set.memory_short(known[0], known[3]) if known else None

    def _load_chosen(self) -> Optional[str]:
        """`lms load <model> --[no-]speculative-draft-mtp -y`: LM Studio's JIT load would turn MTP on by itself for a
        model that has it, and the speed then follows each prompt's text (owner 2026-11-27). Its other load settings
        stay LM Studio's own for the model, as with the JIT load. None when loaded (or left to JIT), else why not."""
        from app.ai import model_set
        lms = (self._lms_path or lmstudio.lms_path)()
        if lms is None:
            self.speculative = "not known (LM Studio's CLI lms not found: LM Studio loaded it as it chooses)"
            return None
        run = self._lms_load or model_set._run
        code, text = run([str(lms), "load", self.model,
                          "--speculative-draft-mtp" if self.mtp else "--no-speculative-draft-mtp", "-y"],
                         model_set.LOAD_SECONDS)
        if code != 0 and model_set.NO_MTP_OPTION.search(text or ""):
            if self.mtp:
                return "this LM Studio cannot turn MTP on (lms load has no --speculative-draft-mtp): update LM Studio"
            self.speculative = "LM Studio's choice (this LM Studio has no MTP option)"
            return None
        if code != 0 and self.mtp and NO_MTP_HEAD.search(text or ""):
            return (f"{NO_MTP_HEAD_ERROR}: {self.model} cannot run with MTP on; turn MTP off in this test's "
                    "choices, or choose a model with MTP")
        if code != 0:
            last = (text or "").splitlines()[-1] if text else f"exit code {code}"
            return f"LM Studio could not load {self.model}: {model_set.lms_error(last)[:300]}"
        self.speculative = "MTP on" if self.mtp else "MTP off"
        size = self._sizes(lms).get(self.model)
        self.model_gib = round(size * 1e9 / 2 ** 30, 2) if size else None
        return None

    def run(self, ctx: RunContext) -> WorkloadResult:
        if not self.exe:
            return WorkloadResult(status="skipped", error="llama-benchy not installed in the app's Python")
        if not self.model:
            return WorkloadResult(status="skipped", error="no model chosen")
        if book_missing():
            return WorkloadResult(status="skipped", error=book_missing())
        short = self.checks_memory and self._memory_short()
        if short:
            return WorkloadResult(status="skipped", error=short)
        folder = Path(ctx.output_dir)
        result_path = folder / RESULT_FILE
        command = self._command(str(result_path))
        # every loaded model is unloaded first, on every system: nothing else shares the memory with the measured
        # model (owner, 2026-10-23; Fedora: Qwen3.5 4B stayed loaded, Gemma 4 12B came on top, out of memory)
        problem = self._ensure_server()
        if problem:
            return WorkloadResult(status="failed", error=problem)
        if self.unload_all_first:
            self._unload_all()
        if self.loads_model:
            problem = self._load_chosen()
            if problem:
                return WorkloadResult(status="skipped" if problem.startswith("this LM Studio") else "failed",
                                      error=problem)
        record = self._model_record()     # before the run: a JIT model may only be loaded by it
        out, err = folder / "stdout.txt", folder / "stderr.txt"
        try:
            outcome = run_process(command, out, err, ctx.timeout_seconds, ctx.stop_event, cwd=str(folder))
        finally:
            if self.unload_jit:           # LM Studio loaded it for this run (JIT): unloaded again after it
                self._unload(self.model)
        common, ended = run_ended(outcome, command, out, err, ctx.timeout_seconds)
        if ended:
            return ended
        if outcome.exit_code != 0:
            log = "".join(p.read_text(encoding="utf-8", errors="replace") for p in (out, err) if p.is_file())
            why = server_error(log, self.model)
            return WorkloadResult(status="failed", error=why or exit_text(outcome.exit_code), **common)
        log = "".join(p.read_text(encoding="utf-8", errors="replace") for p in (out, err))
        if "context_length" not in record:           # loaded by the run itself: read it again
            after = self._model_record()
            record = after if "context_length" in after else record
        ai_run = {**record, "tool": "llama-benchy", "tool_version": VERSION,
                  "tokenizer": tokenizer_used(log, getattr(self, "tokenizer", None) or self.model), "pp": self.pp, "tg": self.tg,
                  "sampling": SAMPLING, **({"speculative": self.speculative} if self.speculative else {}),
                  **({"lmstudio_saved": self.lmstudio_saved} if getattr(self, "lmstudio_saved", None) else {}),
                  "depths": self.depths, "concurrency": self.concurrency, "prefix_caching": self.prefix_caching,
                  "runs": self.runs}
        changed = book_changed()
        if changed:                     # the library compares it only with runs on the same text
            ai_run["prompt_book"] = changed
        (folder / "ai_run.json").write_text(json.dumps(ai_run, indent=2), encoding="utf-8")
        try:
            text = result_path.read_text(encoding="utf-8")
        except OSError as e:
            return WorkloadResult(status="invalid", error=f"no result file: {e}", **common)
        score, metrics, error = parse_result(text)
        if error:
            return WorkloadResult(status="invalid", error=f"output not usable: {error}", metrics=metrics, **common)
        (folder / REPORT_FILE).write_text(report_markdown(json.loads(text), ai_run), encoding="utf-8")
        metrics.update({k: v for k, v in ai_run.items() if isinstance(v, str)})
        if self.model_gib:
            metrics["model_file"] = (self.model_gib, "GiB")
        parts = (("Model", ai_run.get("model")), ("Quantization", ai_run.get("quantization")),
                 ("Backend", ai_run.get("backend")), ("Context", ai_run.get("context_length")),
                 ("pp/tg", f"{self.pp}/{self.tg}"), ("Speculative", ai_run.get("speculative")))
        note = "; ".join(f"{k}: {v}" for k, v in parts if v)       # the report's tile names what was measured
        return WorkloadResult(status="completed", score=score, unit="tok/s", metrics=metrics, note=note, **common)

