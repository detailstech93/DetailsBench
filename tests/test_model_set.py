"""Fixed LM Studio models through llama-benchy: installed check, lms get / load / unload, a faked run, install plan
and the report (no LM Studio, no download)."""

import json
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.ai import llama_benchy, model_set as ms
from app.automation.workload import RunContext
from app.install import plans

M = lambda v: {"mean": v, "std": 0.0, "values": [v]}
RESULT = {"version": "0.4.0", "latency_mode": "api", "latency_ms": 5.0, "benchmarks": [
    {"concurrency": 1, "context_size": 0, "is_context_prefill_phase": False, "pp_throughput": M(2400.5),
     "tg_throughput": M(61.25), "ttfr": M(220.0)}]}
# shape of `lms ls --json` on this computer (2026-10-19), trimmed
LS = [{"type": "llm", "modelKey": "google/gemma-4-12b-qat", "variants": ["google/gemma-4-12b-qat@q4_0"],
       "selectedVariant": "google/gemma-4-12b-qat@q4_0"},
      {"type": "llm", "modelKey": "qwen/qwen3.8-27b", "variants": ["qwen/qwen3.8-27b@q4_k_m", "qwen/qwen3.8-27b@q8_0"],
       "selectedVariant": "qwen/qwen3.8-27b@q8_0"}]


class FakeLms:
    def __init__(self, ls=LS, load_code=0):
        self.calls, self.ls, self.load_code = [], ls, load_code

    def __call__(self, argv, timeout):
        self.calls.append(argv[1:])
        if argv[1] == "ls":
            return 0, json.dumps(self.ls)
        if argv[1] == "load":
            return self.load_code, "" if self.load_code == 0 else "Error: not enough GPU memory"
        return 0, ""


def setup_function(_):
    ms._LS.clear()


def test_installed_needs_the_fixed_quantization_selected():
    assert ms.installed(LS, "google/gemma-4-12b-qat", "Q4_0") == (True, "")
    ok, why = ms.installed(LS, "qwen/qwen3.5-4b", "Q4_K_M")
    assert not ok and "not installed" in why
    ok, why = ms.installed(LS, "qwen/qwen3.8-27b", "Q4_K_M")
    assert not ok and "qwen/qwen3.8-27b@q8_0 selected" in why
    ok, why = ms.installed(LS, "google/gemma-4-12b-qat", "Q8_0")
    assert not ok and "not installed" in why


def test_without_llama_benchy_there_is_no_misleading_install_button(tmp_path):
    w = ms.FixedModelWorkload("llama_benchy_gemma4_12b", exe=None, lms=tmp_path / "lms.exe", run=FakeLms())
    w.exe = None
    ok, why = w.availability()
    assert not ok and "requirements.txt" in why and "not installed" not in why and "not found" not in why


def test_the_lms_commands():
    assert ms.get_command("lms", "qwen/qwen3.5-4b", "Q4_K_M") == ["lms", "get", "qwen/qwen3.5-4b@q4_k_m", "--gguf", "-y"]
    assert ms.load_command("lms", "qwen/qwen3.5-4b", "pcbm-x") == [
        "lms", "load", "qwen/qwen3.5-4b", "--identifier", "pcbm-x", "-c", "4096", "--gpu", "max", "--parallel", "1",
        "--no-speculative-draft-mtp", "-y"]
    assert ms.unload_command("lms", "pcbm-x") == ["lms", "unload", "pcbm-x"]
    assert "lms get google/gemma-4-12b-qat@q4_0 --gguf -y" in ms.install_text("llama_benchy_gemma4_12b")


def test_install_runs_lms_get_then_checks_the_list(tmp_path):
    fake = FakeLms(ls=[])
    out = ms.install("llama_benchy_qwen35_4b", lms=tmp_path / "lms.exe", run=fake)
    assert not out.ok and "not installed" in out.message and fake.calls[0] == ["get", "qwen/qwen3.5-4b@q4_k_m", "--gguf", "-y"]
    ms._LS.clear()
    out = ms.install("llama_benchy_gemma4_12b", lms=tmp_path / "lms.exe", run=FakeLms())
    assert out.ok and "Gemma 4 12B QAT Q4_0 is ready" in out.message


def _workload(tmp_path, fake, test_id="llama_benchy_gemma4_12b"):
    exe = tmp_path / "llama-benchy.exe"
    exe.write_bytes(b"")
    return ms.FixedModelWorkload(test_id, exe=exe, lms=tmp_path / "lms.exe", run=fake,
                                 read_models=lambda url: [], read_runtimes=lambda: {},
                                 free_gb=lambda: 64.0, card_gb=lambda: None)


def test_a_run_loads_its_own_copy_and_always_unloads_it(tmp_path, monkeypatch):
    seen = {}

    def run_process(command, out, err, timeout, stop, cwd=None, **k):
        seen["command"] = command
        Path(out).write_text("", encoding="utf-8")
        Path(err).write_text("", encoding="utf-8")
        Path(command[command.index("--save-result") + 1]).write_text(json.dumps(RESULT), encoding="utf-8")
        return SimpleNamespace(exit_code=0, timed_out=False, cancelled=False, duration_seconds=40.0, start_error=None)
    monkeypatch.setattr(llama_benchy, "run_process", run_process)
    fake = FakeLms()
    w = _workload(tmp_path, fake)
    assert w.availability() == (True, "") and w.verified and not w.asks_settings
    r = w.run(RunContext(output_dir=tmp_path / "run", timeout_seconds=60, stop_event=threading.Event()))
    assert r.status == "completed" and r.score == 61.25 and r.unit == "tok/s"
    assert seen["command"][seen["command"].index("--model") + 1] == "pcbm-llama_benchy_gemma4_12b"
    assert ["--runs", "3"] == seen["command"][seen["command"].index("--runs"):][:2]
    assert [c for c in fake.calls if c[0] != "ls"] == [
        ["unload", "--all"], ["load", "google/gemma-4-12b-qat", "--identifier", "pcbm-llama_benchy_gemma4_12b", "-c",
                              "4096", "--gpu", "max", "--parallel", "1", "--no-speculative-draft-mtp", "-y"],
        ["unload", "pcbm-llama_benchy_gemma4_12b"]]
    assert "Context: 4096" in r.note and "google/gemma-4-12b-qat Q4_0" in r.note
    assert (tmp_path / "run" / "lms_load.txt").is_file() and seen["command"][-2:] == ["--tokenizer", "gpt2"]
    assert json.loads((tmp_path / "run" / "ai_run.json").read_text(encoding="utf-8"))["tokenizer"] == "gpt2"


def test_a_model_that_does_not_fit_stores_no_score_and_is_unloaded(tmp_path):
    fake = FakeLms(load_code=1)
    r = _workload(tmp_path, fake).run(RunContext(output_dir=tmp_path / "run", timeout_seconds=60))
    assert r.status == "failed" and r.score is None and "not enough GPU memory" in r.error
    assert fake.calls[-1] == ["unload", "pcbm-llama_benchy_gemma4_12b"]
    w = _workload(tmp_path, FakeLms(), "llama_benchy_qwen38_27b")
    assert w.run(RunContext(output_dir=tmp_path / "b")).status == "skipped"


def test_a_load_that_crashed_is_said_without_terminal_codes(tmp_path):
    """GEEKOM on CachyOS, 2027-01-02: the report showed "[K[?25hError: Engine protocol runtime ...". """
    said = "\x1b[K\x1b[?25hError: Engine protocol runtime llama-server for X exited before becoming healthy."
    w = _workload(tmp_path, FakeLms())
    run = w._lms_run
    w._lms_run = lambda argv, timeout: (1, said) if "load" in argv else run(argv, timeout)
    result = w.run(RunContext(output_dir=str(tmp_path / "o"), timeout_seconds=60))
    assert result.status == "failed" and "context 4096: Error: Engine protocol runtime" in result.error
    assert "\x1b" not in result.error and "[K" not in result.error


def test_the_other_tests_have_their_own_report_sections():
    from app.report import _free_llama_section, _sevenzip_section, _storage_section
    runs = [{"benchmark_name": n, "status": "completed", "is_warmup": False, "unit": u, "note": note}
            for n, u, note in (("sevenzip_benchmark", "MIPS", ""), ("fio", "MiB/s", ""),
                               ("llama_benchy", "tok/s", "Model: qwen/qwen3-8b; Quantization: Q4_K_M"))]
    export = {"session": {}, "runs": runs, "summaries": {"sevenzip_benchmark": {"stats": {"mean": 150123.4}},
                                                       "fio": {"stats": {"mean": 6890.25}},
                                                       "llama_benchy": {"stats": {"mean": 55.55}}}}
    assert "<h2>7-Zip</h2>" in _sevenzip_section(export) and "150,123 <span>MIPS</span>" in _sevenzip_section(export)
    assert "6,890.2 <span>MiB/s</span>" in _storage_section(export) and "DiskSpd" not in _storage_section(export)[:200]
    html = _free_llama_section(export)
    assert "55.5 <span>tok/s</span>" in html or "55.6 <span>tok/s</span>" in html
    assert "qwen/qwen3-8b" in html
    assert _sevenzip_section({"runs": []}) == ""


def test_install_plan_and_report_sections():
    plan = plans.plan_for("llama_benchy_qwen35_4b", host=plans.Host("linux", "arm64", "arch"))
    assert plan == {"kind": "lmstudio", "test_id": "llama_benchy_qwen35_4b"}
    assert plans.plan_for("llama_benchy_qwen35_4b", host=plans.Host("darwin", "arm64")) is None
    from app.report import _model_sections
    export = {"session": {}, "runs": [
        {"benchmark_name": "llama_benchy_qwen38_27b", "status": "completed", "is_warmup": False, "unit": "tok/s",
         "note": "Model: qwen/qwen3.8-27b Q4_K_M"}],
        "summaries": {"llama_benchy_qwen38_27b": {"stats": {"mean": 41.27}}}}
    html = _model_sections(export)
    assert "<h2>Qwen3.8 27B (llama-benchy)</h2>" in html and "41.3 <span>tok/s</span>" in html
    assert "Gemma" not in html and _model_sections({"runs": []}) == ""


def test_the_owner_adds_and_removes_own_models(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    test_id = ms.add_model("qwen/qwen3.5-9b", "q4_k_m", "Qwen3.5 9B", "7.0 GB")
    assert test_id == "llama_benchy_my_qwen_qwen3_5_9b_q4_k_m"
    assert ms.all_models()[test_id] == ("Qwen3.5 9B", "qwen/qwen3.5-9b", "Q4_K_M", "7.0 GB")
    assert len(ms.all_models()) == 4 and [w.id for w in ms.model_workloads()][-1] == test_id
    assert plans.plan_for(test_id, host=plans.Host("windows", "x64")) == {"kind": "lmstudio", "test_id": test_id}
    assert "lms get qwen/qwen3.5-9b@q4_k_m" in ms.install_text(test_id)
    for key, quant in (("not a key", "Q4_0"), ("a/b", "Q4 0; rm"), ("google/gemma-4-12b-qat", "Q4_0")):
        try:
            ms.add_model(key, quant)
            assert False, key
        except ValueError:
            pass
    assert not ms.remove_model("llama_benchy_gemma4_12b") and ms.remove_model(test_id)
    assert len(ms.all_models()) == 3


def test_models_on_disk_for_the_choice():
    assert ms.on_disk(LS + [{"type": "embedding", "modelKey": "x/y"}]) == [
        ("google/gemma-4-12b-qat", "Q4_0", "google/gemma-4-12b-qat", ""),
        ("qwen/qwen3.8-27b", "Q4_K_M", "qwen/qwen3.8-27b", ""), ("qwen/qwen3.8-27b", "Q8_0", "qwen/qwen3.8-27b", "")]


def test_a_removed_models_results_keep_their_section():
    from app.report import _model_sections
    export = {"session": {}, "runs": [
        {"benchmark_name": "llama_benchy_my_old_model_q4_0", "status": "completed", "is_warmup": False,
         "unit": "tok/s", "note": "Model: old/model Q4_0"}],
        "summaries": {"llama_benchy_my_old_model_q4_0": {"stats": {"mean": 20.0}}}}
    html = _model_sections(export)
    assert "llama_benchy_my_old_model_q4_0 (llama-benchy)" in html and "20.0 <span>tok/s</span>" in html


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication(sys.argv)


def test_ai_models_dialog(tmp_path, qapp):
    from app.ui.ai_models_dialog import AiModelsDialog
    told = []
    d = AiModelsDialog(data_dir=tmp_path, on_disk=lambda: [("qwen/qwen3.8-27b", "Q8_0", "Qwen3.8 27B", "28.6 GB")],
                       tell=told.append)
    assert d.list.count() == 3 and not d.remove() and "built-in" in told[-1]
    d.choice.setCurrentIndex(0)
    assert d.add() and d.changed and d.list.count() == 4
    d.choice.setEditText("mistral/ministral-8b@Q4_K_M")
    assert d.add() and d.list.count() == 5
    d.list.setCurrentRow(4)
    assert d.remove() and d.list.count() == 4
    assert "Qwen3.8 27B" in ms.custom_models(tmp_path)[ms.custom_id("qwen/qwen3.8-27b", "Q8_0")][0]


def test_run_all_lists_a_model_with_its_size():
    from app.ui.run_all import Item
    item = Item(SimpleNamespace(id="llama_benchy_qwen35_4b", name="llama-benchy: Qwen3.5 4B (Q4_K_M)"),
                {"kind": "lmstudio", "test_id": "llama_benchy_qwen35_4b"})
    assert item.line() == ("- llama-benchy: Qwen3.5 4B (Q4_K_M): Download Qwen3.5 4B (Q4_K_M, about 3.75 GB as "
                           "LM Studio lists it)")


def test_without_lm_studio_a_model_is_not_offered_for_install():
    """Owner, 2026-10-20 (WSL): "Install selected" ticked three models and then said LM Studio is not installed."""
    from app.catalog import MISSING, TestEntry
    from app.ui.tests_page import installable, needs_lmstudio
    host = plans.Host("linux", "x64", "debian")
    e = TestEntry(id="llama_benchy_qwen35_4b", name="Qwen3.5 4B", group="ai", mode="automatic", state=MISSING,
                  state_reason="", compatible=True, compatibility_reason="", verified=False, source="workload")
    assert needs_lmstudio(e, host, lms=lambda: None) and not installable(e, host, lms=lambda: None)
    assert installable(e, host, lms=lambda: Path("/home/u/.lmstudio/bin/lms"))
    other = TestEntry(id="sevenzip_benchmark", name="7-Zip", group="cpu", mode="automatic", state=MISSING,
                      state_reason="", compatible=True, compatibility_reason="", verified=True, source="workload")
    assert not needs_lmstudio(other, host, lms=lambda: None)


DROPPED = ("\x1b[?25l⠋ [██████████          ] 57.17% |  10.14 GB / 17.74 GB | 49.82 MB/s | ETA 02:33\r"
           "\x1b[2K\x1b[1G\x1b[?25hError: Download failed: Timed-out. Please try to resume.\n"
           " - You can try to resume the download\n")


def test_a_dropped_model_download_is_resumed_and_its_error_is_readable(tmp_path):
    class Dropping(FakeLms):
        def __init__(self, drops):
            super().__init__(ls=[])
            self.drops = drops

        def __call__(self, argv, timeout):
            if argv[1] == "get":
                self.calls.append(argv[1:])
                if self.drops:
                    self.drops -= 1
                    return 1, DROPPED
                self.ls = LS
                return 0, ""
            return super().__call__(argv, timeout)
    fake = Dropping(drops=2)
    shown = []
    out = ms.install("llama_benchy_gemma4_12b", shown.append, lms=tmp_path / "lms", run=fake)
    assert out.ok and [c[0] for c in fake.calls].count("get") == 3 and "Resuming" in shown[-2] and "prompt text" in shown[-1]
    ms._LS.clear()
    fake = Dropping(drops=99)
    out = ms.install("llama_benchy_gemma4_12b", lms=tmp_path / "lms", run=fake)
    assert not out.ok and [c[0] for c in fake.calls].count("get") == ms.GET_ATTEMPTS
    assert "lms said: Error: Download failed: Timed-out. Please try to resume." in out.message
    assert "█" not in out.message and "\x1b" not in out.message


def test_lm_studio_not_running_is_started_once_and_never_called_not_installed(tmp_path):
    """Owner, 2026-10-21 (Linux): all AI tests ticked, the run had only the free llama-benchy test; the three fixed
    models were on disk, but LM Studio (llmster) was not running when the Tests screen asked `lms ls`."""
    class Asleep(FakeLms):
        def __init__(self, wakes):
            super().__init__()
            self.wakes, self.started = wakes, False

        def __call__(self, argv, timeout):
            if argv[1] == "server":
                self.calls.append(argv[1:])
                self.started = self.wakes
                return 0, ""
            if argv[1] == "ls" and not self.started:
                self.calls.append(argv[1:])
                return 1, "Error: connect ECONNREFUSED 127.0.0.1:41343\n"
            return super().__call__(argv, timeout)
    fake = Asleep(wakes=True)
    assert ms.list_models(tmp_path / "lms", run=fake) == LS and ms.list_error() is None
    assert [c[0] for c in fake.calls] == ["ls", "server", "ls"]
    ms._LS.clear()
    fake = Asleep(wakes=False)
    w = ms.FixedModelWorkload("llama_benchy_gemma4_12b", exe="llama-benchy", lms=tmp_path / "lms", run=fake)
    ok, why = w.availability()
    assert not ok and "did not list its models" in why and "ECONNREFUSED" in why and "not installed" not in why
    assert [c[0] for c in fake.calls] == ["ls", "server", "ls"]


def test_a_model_that_does_not_fit_the_free_shared_memory_is_skipped_with_why(tmp_path):
    """Fedora, 2026-10-23: Gemma 4 12B on 16 GB of memory shared with the graphics ran the computer out of memory."""
    fake = FakeLms()
    w = _workload(tmp_path, fake)
    w._free_gb = lambda: 6.0
    r = w.run(RunContext(output_dir=tmp_path / "run", timeout_seconds=60))
    assert r.status == "skipped" and r.score is None
    assert r.error.startswith("not enough memory: Gemma 4 12B QAT needs about 8.6 GB") and "6.0 GB" in r.error
    assert "load" not in [c[0] for c in fake.calls]
    w._card_gb = lambda: 24.0           # a card with its own memory: LM Studio decides there
    assert w.memory_short() is None
    w._card_gb, w._free_gb = (lambda: None), (lambda: 12.0)
    assert w.memory_short() is None


def test_the_free_llama_benchy_test_has_its_own_install_for_the_book(monkeypatch):
    """Owner, 2026-11-17 (GEEKOM): "llama-benchy (LM Studio)" said not installed with only the download page."""
    from app.ai import llama_benchy
    assert plans.plan_for("llama_benchy", host=plans.Host("windows", "x64")) == {"kind": "lmstudio",
                                                                                 "test_id": "llama_benchy"}
    assert "Project Gutenberg" in ms.install_text("llama_benchy")
    shown = []
    monkeypatch.setattr(llama_benchy, "fetch_book", lambda: None)
    assert ms.install("llama_benchy", shown.append, lms=Path("lms")).ok and "prompt text" in shown[0]
    monkeypatch.setattr(llama_benchy, "fetch_book", lambda: "Project Gutenberg did not send it")
    assert "did not send" in ms.install("llama_benchy", shown.append, lms=Path("lms")).message


def test_mtp_is_off_for_every_fixed_test(tmp_path, monkeypatch):
    """Owner 2026-11-27: Qwen3.8 27B with MTP (LM Studio's own choice) varied 5.5%, without it 0.5%."""
    def run_process(command, out, err, timeout, stop, cwd=None, **k):
        for f in (out, err):
            Path(f).write_text("", encoding="utf-8")
        Path(command[command.index("--save-result") + 1]).write_text(json.dumps(RESULT), encoding="utf-8")
        return SimpleNamespace(exit_code=0, timed_out=False, cancelled=False, duration_seconds=40.0, start_error=None)
    monkeypatch.setattr(llama_benchy, "run_process", run_process)
    ls = [dict(LS[1], selectedVariant="qwen/qwen3.8-27b@q4_k_m")]
    assert all(not t.endswith("_mtp") for t in ms.MODELS)    # MTP on is only the free test's choice (owner)
    for test_id, flag, said in (("llama_benchy_qwen38_27b", "--no-speculative-draft-mtp", "MTP off"),):
        ms._LS.clear()
        fake = FakeLms(ls=ls)
        w = _workload(tmp_path, fake, test_id)
        w._card_gb = lambda: 24.0
        r = w.run(RunContext(output_dir=tmp_path / test_id, timeout_seconds=60))
        assert r.status == "completed" and f"Speculative: {said}" in r.note
        assert flag in next(c for c in fake.calls if c[0] == "load")
        assert json.loads((tmp_path / test_id / "ai_run.json").read_text(encoding="utf-8"))["speculative"] == said

    class OldLms(FakeLms):                  # an LM Studio before the MTP options
        def __call__(self, argv, timeout):
            if argv[1] == "load" and any("speculative" in a for a in argv):
                self.calls.append(argv[1:])
                return 1, "error: unknown option '--no-speculative-draft-mtp'"
            return super().__call__(argv, timeout)
    ms._LS.clear()
    old = OldLms(ls=ls)
    w = _workload(tmp_path, old, "llama_benchy_qwen38_27b")
    w._card_gb = lambda: 24.0
    r = w.run(RunContext(output_dir=tmp_path / "old", timeout_seconds=60))
    loads = [c for c in old.calls if c[0] == "load"]
    assert r.status == "completed" and len(loads) == 2 and not any("speculative" in a for a in loads[1])
    assert "no MTP option" in json.loads((tmp_path / "old" / "ai_run.json").read_text(encoding="utf-8"))["speculative"]


def test_a_click_in_the_empty_model_box_opens_the_list_of_models_on_this_pc(qapp, tmp_path):
    """Owner 2026-12-14: the models LM Studio has show as a list; nobody has to type a key."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from app.ui import look
    from app.ui.ai_models_dialog import AiModelsDialog
    d = AiModelsDialog(data_dir=tmp_path, on_disk=lambda: [("qwen/qwen3-8b", "Q4_K_M", "Qwen3 8B", "5.0 GB")])
    d.show()
    opened = []
    d.choice.showPopup = lambda: opened.append(1)
    QTest.mouseClick(d.choice.lineEdit(), Qt.LeftButton)
    QTest.qWait(30)
    assert opened == [1] and d.choice.itemText(0) == "Qwen3 8B · Q4_K_M · 5.0 GB"
    assert "down-arrow" in look.sheet() and look.Path(look.ARROW).exists()     # every list box shows its arrow
    d.close()


KERNEL_REFUSED = ms.kernel_refused_memory           # the real one: conftest puts a stand-in in its place


def test_a_load_the_kernel_refused_memory_is_not_enough_memory(tmp_path, monkeypatch):
    """GEEKOM A5 on CachyOS, 2027-01-02: LM Studio said only SIGABRT, the kernel said why; the app then asked the
    owner for a problem report although there is nothing to fix in it."""
    from types import SimpleNamespace
    from app.ui.automation_panel import failed_tests
    for refused in (True, False):
        monkeypatch.setattr(ms, "kernel_refused_memory", lambda since: refused)
        w = _workload(tmp_path, FakeLms())
        run = w._lms_run
        w._lms_run = lambda argv, timeout: (1, "Error: llama-server exited, signal=SIGABRT") if "load" in argv else run(
            argv, timeout)
        result = w.run(RunContext(output_dir=str(tmp_path / "o"), timeout_seconds=60))
        assert result.status == "failed" and result.error.startswith("not enough memory") is refused
        assert bool(failed_tests([SimpleNamespace(workload_id="x", result=result)])) is not refused


def test_the_kernel_log_is_read_from_the_start_of_the_load(monkeypatch):
    from types import SimpleNamespace
    asked = []

    def run(argv, **kw):
        asked.append(argv)
        return SimpleNamespace(stdout="amdgpu 0000:05:00.0: [drm] *ERROR* Not enough memory for command submission!")
    monkeypatch.setattr(ms.sys, "platform", "linux")
    assert KERNEL_REFUSED(1000.9, run) and asked[0][-2:] == ["--since", "@1000"]
    assert not KERNEL_REFUSED(1, lambda *a, **k: SimpleNamespace(stdout="usb 1-1: new device"))

    def missing(*a, **k):
        raise FileNotFoundError("journalctl")
    assert not KERNEL_REFUSED(1, missing)
    monkeypatch.setattr(ms.sys, "platform", "win32")
    assert not KERNEL_REFUSED(1, run) and len(asked) == 1
