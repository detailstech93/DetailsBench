import json
import sys
import threading
from pathlib import Path

from app.ai import llama_benchy
from app.ai.llama_benchy import book_missing as real_book_missing, fetch_book as real_fetch_book   # before conftest's
from app.automation.workload import RunContext

M = lambda v: {"mean": v, "std": 0.0, "values": [v]}
RESULT = {"version": "0.4.0", "latency_mode": "api", "latency_ms": 7.06, "model": "google/gemma-4-12b-qat",
          "benchmarks": [
              {"context_size": 4096, "is_context_prefill_phase": True, "pp_throughput": M(999.0)},
              {"context_size": 0, "prompt_size": 512, "response_size": 32, "is_context_prefill_phase": False,
               "pp_throughput": M(339.153), "tg_throughput": M(14.0984), "ttfr": M(1395.8), "e2e_ttft": M(1395.8)},
              {"context_size": 4096, "is_context_prefill_phase": False,
               "pp_throughput": M(300.0), "tg_throughput": M(12.5), "ttfr": M(0.0)}]}
MODELS = [{"id": "google/gemma-4-12b-qat", "compatibility_type": "gguf", "quantization": "Q4_0",
           "loaded_context_length": 4096}]


def test_build_command():
    assert llama_benchy.build_command("b.exe", "http://localhost:1234/", "m", 512, 32, [0, 4096], 1, "r.json") == [
        "b.exe", "--base-url", "http://localhost:1234/v1", "--model", "m", "--pp", "512", "--tg", "32",
        "--depth", "0", "4096", "--concurrency", "1", "--runs", "1", "--extra-body", "temperature=0,seed=42",
        "--format", "json", "--save-result", "r.json"]
    cmd = llama_benchy.build_command("b", "u", "m", 1, 1, [0], 1, "r", concurrency=[1, 2], prefix_caching=True)
    assert cmd[cmd.index("--concurrency"):cmd.index("--runs")] == ["--concurrency", "1", "2", "--enable-prefix-caching"]


# shape of a real 0.4.0 run with depths 0 2048, concurrency 1 2 and prefix caching (2026-10-18), values trimmed
MATRIX = {"version": "0.4.0", "latency_mode": "api", "latency_ms": 3.545, "prefix_caching_enabled": True,
          "max_concurrency": 2, "benchmarks": [
              {"concurrency": 1, "context_size": 0, "is_context_prefill_phase": False, "pp_throughput": M(1276.6),
               "tg_throughput": M(93.1), "tg_req_throughput": M(93.1), "ttfr": M(188.4), "e2e_ttft": M(188.4)},
              {"concurrency": 2, "context_size": 0, "is_context_prefill_phase": False, "pp_throughput": M(1142.8),
               "tg_throughput": M(169.0), "tg_req_throughput": M(84.7), "ttfr": M(419.0), "e2e_ttft": M(419.0)},
              {"concurrency": 1, "context_size": 2048, "is_context_prefill_phase": True, "pp_throughput": M(1891.5),
               "tg_throughput": M(78.6), "ttfr": M(943.5)},
              {"concurrency": 1, "context_size": 2048, "is_context_prefill_phase": False, "pp_throughput": M(922.4),
               "tg_throughput": M(86.7), "ttfr": M(281.1)}]}


def test_parse_result_scores_first_measured_depth_and_skips_missing_values():
    score, metrics, error = llama_benchy.parse_result(json.dumps(RESULT))
    assert error is None and score == 14.098
    assert metrics["pp_tok_s@d0_c1"] == (339.153, "tok/s") and metrics["tg_tok_s@d4096_c1"] == (12.5, "tok/s")
    assert "ttfr_ms@d4096_c1" not in metrics            # 0 is not a reading
    assert metrics["ctx_pp_tok_s@d4096_c1"] == (999.0, "tok/s")
    assert metrics["api_latency_ms"] == (7.06, "ms") and metrics["llama_benchy_version"] == "0.4.0"
    assert llama_benchy.parse_result('{"benchmarks": []}')[0] is None
    assert llama_benchy.parse_result("oops")[2].startswith("not JSON")


def test_concurrency_levels_and_prefix_caching_are_kept_apart():
    score, metrics, error = llama_benchy.parse_result(json.dumps(MATRIX))
    assert error is None and score == 93.1                         # concurrency 1, depth 0
    assert metrics["tg_tok_s@d0_c2"] == (169.0, "tok/s") and metrics["tg_req_tok_s@d0_c2"] == (84.7, "tok/s")
    assert metrics["ctx_ttfr_ms@d2048_c1"] == (943.5, "ms") and metrics["ttfr_ms@d2048_c1"] == (281.1, "ms")
    assert metrics["prefix_caching"] == "True"
    report = llama_benchy.report_markdown(MATRIX, {"model": "m", "pp": 256, "tg": 32, "depths": [0, 2048],
                                                   "concurrency": [1, 2], "runs": 1, "tokenizer": "gpt2 (fallback)"})
    assert "- Prefix caching: on" in report and "- Concurrency levels: 1, 2" in report
    assert "| 1 | 2048 | context prefill | 1,891.5 | 78.6 | - |" in report
    assert "| 2 | 0 | measured | 1,142.8 | 169.0 | 84.7 |" in report and "gpt2 tokenizer" in report
    assert report.index("context prefill") < report.index("| 1 | 2048 | measured")


def test_parse_ints():
    assert llama_benchy.parse_ints("4096, 0 4096", 0) == [0, 4096]
    assert llama_benchy.parse_ints("0", 1) is None and llama_benchy.parse_ints("a", 0) is None
    assert llama_benchy.parse_ints("", 0) is None


def test_tokenizer_fallback_is_recorded():
    assert llama_benchy.tokenizer_used("Falling back to 'gpt2' tokenizer as approximation.", "m").startswith("gpt2")
    assert llama_benchy.tokenizer_used("", "m") == "m"


def _fake(tmp_path: Path, body: str) -> Path:
    script = tmp_path / "fake_benchy.py"
    script.write_text("import sys, json\nargs = sys.argv[1:]\nout = args[args.index('--save-result') + 1]\n"
                      + body, encoding="utf-8")
    return script


class PyBenchy(llama_benchy.LlamaBenchyWorkload):
    def __init__(self, script, **kw):
        kw.setdefault("unload", lambda model: None)          # never LM Studio on the computer running the tests
        kw.setdefault("unload_all", lambda: None)
        kw.setdefault("start_server", lambda: None)
        super().__init__("google/gemma-4-12b-qat", exe=Path(sys.executable), read_models=lambda url: MODELS,
                         read_runtimes=lambda: {"GGUF": "llama.cpp-cuda@2.60.0"}, **kw)
        self.script = script
        self._sizes = lambda lms: {"google/gemma-4-12b-qat": 7.151067268}

    def _command(self, result_path):
        return [sys.executable, str(self.script)] + super()._command(result_path)[1:]


def test_workload_completed_records_model_and_tokenizer(tmp_path):
    script = _fake(tmp_path, f"open(out, 'w').write({json.dumps(json.dumps(RESULT))})\n"
                             "print(\"Falling back to 'gpt2' tokenizer as approximation.\", file=sys.stderr)\n")
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    result = PyBenchy(script).run(RunContext(output_dir=run_dir, timeout_seconds=60))
    assert result.status == "completed" and result.score == 14.098 and result.unit == "tok/s"
    ai_run = json.loads((run_dir / "ai_run.json").read_text(encoding="utf-8"))
    assert ai_run["quantization"] == "Q4_0" and ai_run["backend"] == "llama.cpp-cuda@2.60.0"
    assert ai_run["context_length"] == 4096 and ai_run["tokenizer"].startswith("gpt2")
    assert ai_run["concurrency"] == [1] and ai_run["prefix_caching"] is False
    assert "| 1 | 0 | measured | 339.2 | 14.1 |" in (run_dir / llama_benchy.REPORT_FILE).read_text(encoding="utf-8")
    assert result.metrics["tokenizer"].startswith("gpt2") and result.metrics["quantization"] == "Q4_0"


def test_workload_failures_never_score(tmp_path):
    for body, status in (("sys.exit(2)\n", "failed"), ("pass\n", "invalid"),
                         ("open(out, 'w').write('{}')\n", "invalid")):
        run_dir = tmp_path / status / str(len(body))
        run_dir.mkdir(parents=True)
        result = PyBenchy(_fake(tmp_path, body)).run(RunContext(output_dir=run_dir, timeout_seconds=60))
        assert result.status == status and result.score is None
    stop = threading.Event()
    stop.set()
    run_dir = tmp_path / "stopped"
    run_dir.mkdir()
    slow = _fake(tmp_path, "import time; time.sleep(30)\n")
    assert PyBenchy(slow).run(RunContext(output_dir=run_dir, stop_event=stop)).status == "cancelled"
    missing = llama_benchy.LlamaBenchyWorkload("m", exe=None)
    missing.exe = None
    assert missing.run(RunContext(output_dir=tmp_path)).status == "skipped"
    assert missing.availability()[0] is False


def test_benchy_path_override_and_packaged_app(tmp_path):
    from app.ai.llama_benchy import benchy_path
    exe = tmp_path / "llama-benchy.exe"
    exe.write_bytes(b"")
    assert benchy_path("C:/nowhere/python.exe", env={"PCBM_LLAMA_BENCHY": str(exe)}) == exe
    assert benchy_path(str(tmp_path / "python.exe"), env={}, frozen=False) == exe
    assert benchy_path(str(tmp_path / "python.exe"), env={}, frozen=True) is None    # packaged: no Python folder


def test_lm_studio_refusing_the_model_says_why(tmp_path):
    # Radxa Dragon Q8B, 2026-10-22: the report said only "exit code 1"
    log = ('Warming up...\nWarmup failed: HTTP 400: {\n    "error": {\n        "message": "Failed to load model '
           '\\"qwen/qwen3.8-27b\\". Error: Model loading was stopped due to insufficient system resources. Under the '
           'current settings, this model requires approximately 19.24 GB of memory, and continuing to load it would '
           'likely overload your system and cause it to freeze.",\n        "type": "invalid_request_error"\n    }\n}\n')
    why = llama_benchy.server_error(log, "qwen/qwen3.8-27b")
    assert why == ("not enough memory: LM Studio would not load qwen/qwen3.8-27b (it needs about 19.24 GB) so the "
                   "computer does not freeze; choose a smaller model")
    assert llama_benchy.server_error('{"error": {"message": "Model \\"x\\" not found"}}', "x") == \
        'LM Studio: Model "x" not found'
    assert llama_benchy.server_error("Traceback ...", "x") is None
    run_dir = tmp_path / "refused"
    run_dir.mkdir()
    body = f"print({log!r})\nsys.exit(1)\n"
    result = PyBenchy(_fake(tmp_path, body)).run(RunContext(output_dir=run_dir, timeout_seconds=60))
    assert result.status == "failed" and result.error.startswith("not enough memory") and result.score is None


def test_every_model_is_unloaded_before_the_run_and_its_own_after_it(tmp_path):
    """Owner, 2026-10-23: nothing else in memory while a model is measured, on every system (Fedora: the free
    test's model stayed loaded and the next AI test ran the computer out of memory)."""
    script = _fake(tmp_path, f"open(out, 'w').write({json.dumps(json.dumps(RESULT))})\n")
    calls = []
    w = PyBenchy(script, unload=lambda m: calls.append(("unload", m)), unload_all=lambda: calls.append(("all",)))
    assert w.run(RunContext(output_dir=tmp_path, timeout_seconds=60)).status == "completed"
    assert calls == [("all",), ("unload", "google/gemma-4-12b-qat")]


def test_an_engine_that_dies_is_a_crash_and_not_run_again():
    """Windows ARM board, 2026-10-23: LM Studio's engine died at the first prompt every time."""
    from app.automation.runner import crashed, should_retry
    from app.automation.workload import WorkloadResult
    why = llama_benchy.server_error('Warmup failed: HTTP 400: {"error":"terminated"}', "qwen/qwen3.5-4b")
    assert why.startswith("LM Studio's engine crashed while running qwen/qwen3.5-4b")
    r = WorkloadResult(status="failed", error=why, exit_code=1)
    assert crashed(r) and not should_retry(r)
    assert not crashed(WorkloadResult(status="failed", error="exit code 1", exit_code=1))


def test_the_server_is_started_when_it_does_not_answer(tmp_path):
    """Fedora, 2026-10-23: a run without the settings window found LM Studio's server stopped ("Cannot connect")."""
    script = _fake(tmp_path, f"open(out, 'w').write({json.dumps(json.dumps(RESULT))})\n")
    started = []

    def models(url):
        if not started:
            raise OSError("connection refused")
        return MODELS
    w = PyBenchy(script, start_server=lambda: started.append(1))
    w._read_models = models
    assert w.run(RunContext(output_dir=tmp_path, timeout_seconds=60)).status == "completed" and started == [1]
    w = PyBenchy(script, start_server=lambda: "lms not found")
    w._read_models = lambda url: (_ for _ in ()).throw(OSError("refused"))
    r = w.run(RunContext(output_dir=tmp_path, timeout_seconds=60))
    assert r.status == "failed" and "does not answer" in r.error and "lms not found" in r.error


def test_the_owners_model_is_checked_against_the_free_memory(tmp_path, monkeypatch):
    """NucBox K10, 2026-11-14: Qwen3.8 27B (about 21 GB) chosen with 12 GB free; LM Studio answered "Loading model"
    until it failed, 7 times. A model the model set knows is checked first; graphics memory errors are named."""
    from app.ai import model_set, model_fit
    monkeypatch.setattr(model_set, "free_memory_gb", lambda: 12.0)
    monkeypatch.setattr(model_fit, "card_gb", lambda platform=None: None)
    w = llama_benchy.LlamaBenchyWorkload("qwen/qwen3.8-27b", exe=tmp_path / "llama-benchy.exe")
    r = w.run(RunContext(output_dir=tmp_path))
    assert r.status == "skipped" and r.error.startswith("not enough memory: Qwen3.8 27B needs about 21.2 GB")
    why = llama_benchy.server_error('{"error": {"message": "Failed to initialize the context: failed to allocate '
                                    'compute pp buffers"}}', "google/gemma-4-12b")
    assert why.startswith("not enough memory: the graphics memory was too small to load google/gemma-4-12b")


def test_the_prompt_book_comes_with_install_pinned_and_the_test_waits_for_it(tmp_path, monkeypatch):
    # owner's GEEKOM, 2026-11-17: gutenberg.org answered 503 on the first run, so all 21 llama-benchy runs failed
    import hashlib
    import io
    from app.catalog import MISSING, _workload_state
    crlf = chr(13) + chr(10)
    book = "The Project Gutenberg eBook header" + crlf + llama_benchy.BOOK_MARK + " SHERLOCK HOLMES ***" + crlf + "Text" + crlf
    kept = book[book.find(llama_benchy.BOOK_MARK):]
    monkeypatch.setattr(llama_benchy, "BOOK_SHA256", hashlib.sha256(kept.encode()).hexdigest())
    path = llama_benchy.book_path(tmp_path)
    assert path.name == hashlib.md5(llama_benchy.BOOK_URL.encode()).hexdigest() + ".txt"     # llama-benchy's own name
    assert real_book_missing(tmp_path) == llama_benchy.BOOK_MISSING
    assert _workload_state(False, llama_benchy.BOOK_MISSING)[0] == MISSING                  # shows the Install button

    def down(url, timeout):
        raise OSError("HTTP Error 503: Service Unavailable")
    why = real_fetch_book(tmp_path, opener=down)
    assert "www.gutenberg.org: HTTP Error 503" in why and "gutenberg.pglaf.org" in why and not path.exists()
    empty = lambda url, timeout: io.BytesIO(b"  ")
    assert "empty" in real_fetch_book(tmp_path, opener=empty) and not path.exists()
    asked = []

    def served(url, timeout):
        asked.append(url)
        return io.BytesIO(book.encode())
    assert real_fetch_book(tmp_path, opener=served) is None and asked == [llama_benchy.BOOK_URL]
    path.unlink()
    asked.clear()

    def mirror_only(url, timeout):                # gutenberg.org down (503, 2026-11-17): its own mirror answers
        if url == llama_benchy.BOOK_URL:
            raise OSError("HTTP Error 503: Service Unavailable")
        return served(url, timeout)
    assert real_fetch_book(tmp_path, opener=mirror_only) is None and asked == [llama_benchy.BOOK_MIRROR]
    assert path.is_file() and llama_benchy.book_changed(tmp_path) is None
    with open(path, encoding="utf-8") as f:                              # read back as llama-benchy reads it
        assert f.read().startswith(llama_benchy.BOOK_MARK)
    assert real_book_missing(tmp_path) is None and real_fetch_book(tmp_path, opener=down) is None   # kept: not asked
    assert llama_benchy.book_changed(tmp_path) is None                  # the pinned text (CR CR LF on Windows undone)
    # a newer version from gutenberg.org is used too, and its runs say so (owner, 2026-11-17)
    newer = tmp_path / "newer"
    assert real_fetch_book(newer, opener=lambda url, timeout: io.BytesIO(b"A newer edition")) is None
    changed = llama_benchy.book_changed(newer)
    assert changed == hashlib.sha256(b"A newer edition").hexdigest()[:16]
    assert "another version of the book" in llama_benchy.report_markdown({}, {"prompt_book": changed})
    from app.library.package import fingerprint_of
    assert fingerprint_of("llama_benchy", {"prompt_book": changed}) != fingerprint_of("llama_benchy", {})
    monkeypatch.setattr(llama_benchy, "book_missing", lambda home=None: llama_benchy.BOOK_MISSING)
    w = llama_benchy.LlamaBenchyWorkload("m", exe=tmp_path / "llama-benchy.exe")
    assert w.availability() == (False, llama_benchy.BOOK_MISSING)
    r = w.run(RunContext(output_dir=tmp_path))
    assert r.status == "skipped" and r.error == llama_benchy.BOOK_MISSING          # not 7 failed tries


def test_fixed_sampling_is_kept_and_a_comparison_says_when_one_result_had_none():
    # owner 2026-11-27: the server's random word picking made one request's tg vary (s162: 30.6-38.3 tok/s)
    from app.library.compare import run_notes
    from app.library.package import run_context
    assert run_context({}, {}, {"model": "m", "sampling": llama_benchy.SAMPLING})["ai"]["sampling"] == "temperature=0,seed=42"
    new = {"test": {"group": "ai"}, "run": {"ai": {"backend": "cuda", "sampling": llama_benchy.SAMPLING}}}
    old = {"test": {"group": "ai"}, "run": {"ai": {"backend": "cuda"}}}
    assert run_notes([new, old]) == ["AI sampling not recorded for some (older results)"]
    assert run_notes([new, new]) == []


def test_mtp_is_kept_and_a_comparison_says_when_it_differs():
    from app.library.compare import run_notes
    from app.library.package import run_context
    assert run_context({}, {}, {"model": "m", "speculative": "MTP off"})["ai"]["speculative"] == "MTP off"
    off = {"test": {"group": "ai"}, "run": {"ai": {"sampling": "s", "speculative": "MTP off"}}}
    on = {"test": {"group": "ai"}, "run": {"ai": {"sampling": "s", "speculative": "MTP on"}}}
    old = {"test": {"group": "ai"}, "run": {"ai": {"sampling": "s"}}}
    assert run_notes([off, on]) == ["another speculative decoding: MTP off / MTP on"]
    assert run_notes([off, old]) == ["speculative decoding not recorded for some (older results)"]
    text = llama_benchy.report_markdown({}, {"speculative": "MTP off"})
    assert "- Speculative decoding: MTP off" in text and "Speculative" not in llama_benchy.report_markdown({}, {})


def test_the_free_test_loads_its_model_with_mtp_as_chosen(tmp_path):
    """Owner 2026-11-27: the free test too, MTP off or on, said in the report and its note."""
    script = _fake(tmp_path, f"open(out, 'w').write({json.dumps(json.dumps(RESULT))})\n")
    for mtp, flag, said in ((False, "--no-speculative-draft-mtp", "MTP off"), (True, "--speculative-draft-mtp", "MTP on")):
        calls = []
        w = PyBenchy(script)
        w._lms_load = lambda argv, timeout: (calls.append(argv), (0, ""))[1]
        w.configure({"mtp": mtp})
        run_dir = tmp_path / said
        run_dir.mkdir()
        r = w.run(RunContext(output_dir=run_dir, timeout_seconds=60))
        assert r.status == "completed" and calls == [["lms", "load", "google/gemma-4-12b-qat", flag, "-y"]]
        assert f"Speculative: {said}" in r.note and r.metrics["model_file"] == (6.66, "GiB")
        assert json.loads((run_dir / "ai_run.json").read_text(encoding="utf-8"))["speculative"] == said
        assert f"- Speculative decoding: {said}" in (run_dir / llama_benchy.REPORT_FILE).read_text(encoding="utf-8")
    old = PyBenchy(script)
    old._lms_load = lambda argv, timeout: (1, "error: unknown option '--no-speculative-draft-mtp'")
    (tmp_path / "old").mkdir()
    r = old.run(RunContext(output_dir=tmp_path / "old", timeout_seconds=60))
    assert r.status == "completed" and "no MTP option" in r.note
    old.configure({"mtp": True})
    r = old.run(RunContext(output_dir=tmp_path / "old", timeout_seconds=60))
    assert r.status == "skipped" and r.score is None and "update LM Studio" in r.error
    bad = PyBenchy(script)
    bad._lms_load = lambda argv, timeout: (1, "Error: not enough GPU memory")
    r = bad.run(RunContext(output_dir=tmp_path / "old", timeout_seconds=60))
    assert r.status == "failed" and r.score is None and "not enough GPU memory" in r.error
    no_head = PyBenchy(script)          # 2026-12-03: MTP on, a model without it; said plainly, not tried again
    no_head._lms_load = lambda argv, timeout: (1, "[2KError: MTP speculative decoding requires a GGUF model "
                                                  "with a bundled supported MTP head")
    no_head.configure({"mtp": True})
    r = no_head.run(RunContext(output_dir=tmp_path / "old", timeout_seconds=60))
    assert r.status == "failed" and r.score is None and "turn MTP off" in r.error
    from app.automation.runner import should_retry
    assert not should_retry(r) and should_retry(bad.run(RunContext(output_dir=tmp_path / "old", timeout_seconds=60)))


def test_the_report_names_mtp_in_the_settings():
    from app.report import _ai_settings
    assert _ai_settings({"Speculative": "MTP off"}, {}) == {"Speculative decoding (MTP)": "MTP off"}


def test_an_mtp_on_test_is_marked_at_the_top_of_the_report():
    """Owner 2026-11-27: a test with MTP on is told apart at once, at the top of the report."""
    from app.report import _header_section, _mtp_badges
    run = lambda name, note: {"benchmark_name": name, "status": "completed", "is_warmup": False, "note": note}
    export = {"session": {"id": 1}, "runs": [run("llama_benchy", "Model: qwen/qwen3.8-27b; Speculative: MTP on"),
                                            run("llama_benchy_gemma4_12b", "Model: google/gemma-4-12b-qat Q4_0")]}
    badges = _mtp_badges(export)
    assert badges.count('class="badge mtp"') == 1 and "MTP ON" in badges and "qwen/qwen3.8-27b" in badges
    assert badges in _header_section(export)
    export["runs"][0]["note"] = "Model: qwen/qwen3.8-27b; Speculative: MTP off"
    assert _mtp_badges(export) == ""
