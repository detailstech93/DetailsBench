import json
import sys
from pathlib import Path

from app.ai import mlperf_client
from app.install.plans import Host
from app.automation.workload import RunContext

# trimmed from a real MLPerf Client 2.0.1 results.json (phi4mini, llama.cpp CUDA, 2026-10-18)
REAL = {"BuildVer": "2.0.1.f0dbab3 MLCommons Standard Build", "Config": "Configuration tested by MLCommons",
        "ConfigFile": "NVIDIA_llamacpp-CUDA_GPU.json", "Scenario Name": "phi4mini",
        "Model Name": "Phi-4-mini-instruct-Q4_0", "Execution Provider Name": "llama-cpp",
        "EP Configuration": {"backend": "CUDA", "device_id": 0, "device_name": "NVIDIA GeForce RTX 5090 Laptop GPU",
                             "device_type": "GPU"},
        "Iterations": 3, "WarmUp": 1, "Benchmark Success": True, "Results Verified": False, "Error Message": "",
        "Device Type": "GPU",
        "overall_results": {"Avg Generated Tokens": 195, "Avg Input Tokens": 1292,
                            "Geomean 2nd+ Token Generation Rate": 219.876, "Geomean Time to First Token": 0.069},
        "category_results": {"Summarization, Intermediate": {"Avg 2nd+ Token Generation Rate": 196.876,
                                                             "Avg Time to First Token": 0.269, "Is Agentic": False},
                             "Code Analysis": {"Avg 2nd+ Token Generation Rate": 213.498,
                                               "Avg Time to First Token": 0}}}


def test_build_command():
    assert mlperf_client.build_command("m.exe", "llm/x.json", "D", "O", "r.csv") == [
        "m.exe", "-c", "llm/x.json", "-d", "D", "-p", "false", "-o", "O", "-x", "r.csv"]


def test_parse_real_results():
    score, metrics, record, error = mlperf_client.parse_results(json.dumps(REAL))
    assert error is None and score == 219.876
    assert metrics["ttft_s"] == (0.069, "s") and metrics["tps@summarization_intermediate"] == (196.876, "tok/s")
    assert "ttft_s@code_analysis" not in metrics          # 0 is not a reading
    assert record["quantization"] == "Q4_0" and record["backend"] == "llama-cpp CUDA"
    assert record["results_verified"] is False and record["tested_by_mlcommons"] is True
    assert metrics["results_verified"] == "False" and metrics["model"] == "Phi-4-mini-instruct-Q4_0"
    assert mlperf_client.parse_results(json.dumps([REAL]))[0] == 219.876


def test_parse_failures_never_score():
    failed = dict(REAL, **{"Benchmark Success": False, "Error Message": "model load failed"})
    score, _, record, error = mlperf_client.parse_results(json.dumps(failed))
    assert score is None and "model load failed" in error and record["model"]
    assert mlperf_client.parse_results(json.dumps(dict(REAL, overall_results={})))[0] is None
    assert mlperf_client.parse_results("x")[3].startswith("not JSON")


def test_mlperf_path(tmp_path):
    data = tmp_path / "appdata"
    assert mlperf_client.mlperf_path({"USERPROFILE": str(tmp_path)}, data) is None
    installed = data / "tools" / "mlperf-client-2.0.1-x64" / "mlperf-windows.exe"     # where Install puts it
    installed.parent.mkdir(parents=True)
    installed.write_bytes(b"")
    assert mlperf_client.mlperf_path({"USERPROFILE": str(tmp_path)}, data) == installed
    exe = tmp_path / "Tools" / "MLPerfClient" / "mlperf-windows.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    assert mlperf_client.mlperf_path({"USERPROFILE": str(tmp_path)}) == exe
    other = tmp_path / "m.exe"
    other.write_bytes(b"")
    assert mlperf_client.mlperf_path({"USERPROFILE": str(tmp_path), "PCBM_MLPERF_CLIENT": str(other)}) == other


class PyMlperf(mlperf_client.MlperfClientWorkload):
    """The fake tool is a Python script; the tool folder holds the config like the real one."""
    def __init__(self, tool_dir: Path, body: str):
        (tool_dir / "llm" / "phi4mini").mkdir(parents=True, exist_ok=True)
        (tool_dir / mlperf_client.DEFAULT_CONFIG).write_text("{}", encoding="utf-8")
        exe = tool_dir / "mlperf-windows.exe"
        exe.write_bytes(b"")
        super().__init__(config=mlperf_client.DEFAULT_CONFIG, exe=exe)
        self.script = tool_dir / "fake.py"
        self.script.write_text("import sys, os\nargs = sys.argv[1:]\nout = args[args.index('-o') + 1]\n" + body,
                               encoding="utf-8")

    def _command(self, folder):
        return [sys.executable, str(self.script)] + super()._command(folder)[1:]


def test_workload_completed_and_failures(tmp_path):
    ok = PyMlperf(tmp_path / "tool", f"open(os.path.join(out, 'results.json'), 'w').write({json.dumps(json.dumps(REAL))})\n")
    run = tmp_path / "run"
    run.mkdir()
    result = ok.run(RunContext(output_dir=run, timeout_seconds=60))
    assert result.status == "completed" and result.score == 219.876 and result.unit == "tok/s"
    assert json.loads((run / "ai_run.json").read_text(encoding="utf-8"))["device"].startswith("NVIDIA")
    assert (tmp_path / "tool" / "data").is_dir()
    failed = json.dumps(json.dumps(dict(REAL, **{"Benchmark Success": False})))
    for name, body, status in (("none", "pass\n", "invalid"),       # exit 0 without results (seen for real)
                               ("bad", f"open(os.path.join(out, 'results.json'), 'w').write({failed})\n", "failed"),
                               ("exit", "sys.exit(3)\n", "failed")):
        run = tmp_path / name
        run.mkdir()
        result = PyMlperf(tmp_path / ("tool_" + name), body).run(RunContext(output_dir=run, timeout_seconds=60))
        assert result.status == status and result.score is None
    missing = mlperf_client.MlperfClientWorkload(exe=None)
    missing.exe = None
    assert missing.availability()[0] is False
    assert missing.run(RunContext(output_dir=tmp_path)).status == "skipped"


def _tool(tmp_path, files):
    for f in files:
        (tmp_path / f).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / f).write_text("{}", encoding="utf-8")
    exe = tmp_path / "mlperf-windows.exe"
    exe.write_bytes(b"")
    return exe


def test_each_scenario_picks_the_config_of_this_pcs_graphics_card(tmp_path):
    exe = _tool(tmp_path, ["llm/Llama3.1/NVIDIA_llamacpp-CUDA_GPU.json", "llm/Llama3.1/AMD_WindowsML-DML_GPU.json",
                           "llm/extended/phi4reason/Intel_NativeOpenVINO_GPU_Default.json",
                           "llm/phi4mini/NVIDIA_llamacpp-CUDA_GPU.json"])
    both = lambda: ["AMD Radeon(TM) Graphics", "NVIDIA GeForce RTX 5090 Laptop GPU"]
    w = mlperf_client.MlperfClientWorkload(exe=exe, test_id="mlperf_client_llama31", gpus=both)
    assert w.config == "llm/Llama3.1/NVIDIA_llamacpp-CUDA_GPU.json" and w.availability()[0] and w.verified
    assert w.display_name == "MLPerf Client (Llama 3.1 8B)"
    amd = mlperf_client.MlperfClientWorkload(exe=exe, test_id="mlperf_client_llama31", gpus=lambda: ["AMD Radeon RX 9070"])
    assert amd.config == "llm/Llama3.1/AMD_WindowsML-DML_GPU.json" and not amd.verified
    reason = mlperf_client.MlperfClientWorkload(exe=exe, test_id="mlperf_client_phi4reason", gpus=both)
    ok, why = reason.availability()
    assert not ok and why == "MLPerf Client has no GPU config for NVIDIA, AMD in llm/extended/phi4reason"
    assert reason.describe_command() is None       # the tests table showed no test at all (GEEKOM, 2026-11-17)
    # hidden like another OS's test: no config for this graphics card (owner, 2026-11-17)
    assert reason.system_blocks(host=Host("windows", "x64")) == why and w.system_blocks(host=Host("windows", "x64")) is None
    assert mlperf_client.MlperfClientWorkload(exe=None, test_id="mlperf_client_phi4reason", gpus=both).system_blocks(host=Host("windows", "x64")) is None
    assert reason.timeout_seconds == amd.timeout_seconds == 7200
    none = mlperf_client.MlperfClientWorkload(exe=exe, test_id="mlperf_client_qwen3", gpus=lambda: [])
    assert none.availability() == (False, "no NVIDIA, AMD or Intel graphics card found")
    first = mlperf_client.MlperfClientWorkload(exe=exe, gpus=both)
    assert first.id == "mlperf_client" and first.config == mlperf_client.DEFAULT_CONFIG and first.verified
    assert [w.id for w in mlperf_client.mlperf_workloads()] == list(mlperf_client.SCENARIOS)


def test_mlperf_has_its_own_report_section():
    from app.report import _mlperf_section
    export = {"session": {}, "runs": [
        {"benchmark_name": "mlperf_client_llama31", "status": "completed", "is_warmup": False, "unit": "tok/s",
         "note": "Model: Llama 3.1 8B gguf-Q4_0; Backend: llama-cpp CUDA"}],
        "summaries": {"mlperf_client_llama31": {"stats": {"mean": 151.234}}}}
    html = _mlperf_section(export)
    assert "<h2>MLPerf Client</h2>" in html and "151.2 <span>tok/s</span>" in html and "llama-cpp CUDA" in html
    assert _mlperf_section({"runs": []}) == ""


def test_windows_arm_hides_mlperf_client(monkeypatch):
    # owner, 2026-10-22: its ARM64 build has Qualcomm NPU configs only
    from app.install.plans import Host
    monkeypatch.setattr(mlperf_client, "mlperf_path", lambda: None)     # not this PC's install or graphics card
    w = mlperf_client.MlperfClientWorkload(exe=None)
    assert "Qualcomm NPU" in w.system_blocks(Host("windows", "arm64"))
    assert w.system_blocks(Host("windows", "x64")) is None


def test_graphics_out_of_memory_is_named_and_not_retried():
    """NucBox K10 (Intel UHD), 2026-11-14: Phi-4 Reasoning failed with CL_OUT_OF_RESOURCES, the reason buried."""
    from app.automation.runner import should_retry
    from app.automation.workload import WorkloadResult
    failed = dict(REAL, **{"Benchmark Success": False, "Error Message": "Failed to run inference for IHV\n"
                           "[GPU] clFlush, error code: -5 CL_OUT_OF_RESOURCES"})
    score, _, _, error = mlperf_client.parse_results(json.dumps(failed))
    assert score is None and error.startswith("not enough memory: the graphics ran out of memory")
    assert not should_retry(WorkloadResult(status="failed", error=error))


def test_directml_out_of_memory_is_named_and_the_test_is_not_run_again(tmp_path):
    """GEEKOM (Vega 8, DirectML), 2026-11-17: Phi-4 mini ran out of graphics memory in its warm-up after 30 min,
    then its first run started anyway (owner: stop it and fix it)."""
    from app.automation.runner import AutomationRunner, PlanItem
    from app.automation.workload import Workload, WorkloadResult
    from app.database import Database
    failed = dict(REAL, **{"Benchmark Success": False, "Error Message": "Failed to run inference for IHV, WindowsML "
                           "Run returned zero tokens! ... 8007000E Not enough memory resources are available"})
    error = mlperf_client.parse_results(json.dumps(failed))[3]
    assert error.startswith("not enough memory") and "8007000E" in error

    class Once(Workload):
        id = display_name = "mlperf_client"
        runs = 0

        def version(self):
            return "2.0.1"

        def run(self, ctx):
            Once.runs += 1
            return WorkloadResult(status="failed", error=error)
    db = Database(str(tmp_path / "r.db"))
    AutomationRunner(db, db.create_session("auto"), [PlanItem(Once(), 3, 1, retries=1)], tmp_path / "o").run()
    assert Once.runs == 1                       # the warm-up only


def test_phi4_reasoning_is_not_listed_on_an_amd_pc_even_before_the_install():
    from app.install.plans import Host
    host = Host("windows", "x64")
    wl = mlperf_client.MlperfClientWorkload(test_id="mlperf_client_phi4reason", gpus=lambda: ["AMD Radeon 780M"])
    wl.exe = None
    assert "no GPU config for AMD" in wl.system_blocks(host=host)
    wl.id = "mlperf_client_qwen3"
    assert wl.system_blocks(host=host) is None
