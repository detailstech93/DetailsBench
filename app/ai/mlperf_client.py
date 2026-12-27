"""MLPerf Client 2.0.1 (MLCommons, Apache-2.0) as a Workload.

One run: `mlperf-windows.exe -c <config> -d <data folder> -p false -o <run folder>/mlperf_out
-x <run folder>/mlperf_results.csv`, started in the tool's folder (configs are relative to it). The first run
of a config downloads its model and files into the data folder (phi4mini, llama.cpp CUDA: a 2.33 GB model).

Score = overall geomean 2nd+ token generation rate (tok/s) from mlperf_out/results.json; time to first token
and per-category rates are metrics. Shape read from a real run on this computer (2026-10-18). "Benchmark
Success" false or an "Error Message" is a failed run, never a score. "Results Verified" is recorded as MLPerf
Client reports it. ai_run.json records the model, quantization, execution provider, device and tool version.

Scenarios (one test each, the LLM folders shipped with 2.0.1): Phi-4 mini (llm/phi4mini, the first test),
Llama 3.1 8B (llm/Llama3.1), Phi-4 reasoning 14B (llm/extended/phi4reason) and Qwen3 8B (llm/extended/qwen3), all
Q4_0. The config is picked by the graphics card's maker: NVIDIA llama.cpp CUDA, AMD Windows ML DirectML, Intel
OpenVINO GPU (a maker with no config for a scenario is named, never run on another device). NPU configs, the agentic
scenarios (they run Python code the model writes) and the experimental image generation are not offered. The
four scenarios have real scores on NVIDIA (results library, read 2026-12-27); the other makers are not marked verified.
"""

import json
import math
import os
import re
import subprocess
from pathlib import Path
from typing import Callable, Dict, List, Mapping, Optional, Tuple

from app.automation.process import run_process
from app.automation.workload import RunContext, Workload, WorkloadResult, run_ended

VERSION = "2.0.1"
DEFAULT_CONFIG = "llm/phi4mini/NVIDIA_llamacpp-CUDA_GPU.json"
QUANT = re.compile(r"-(Q\d\w*|INT\d+|FP\d+)$", re.IGNORECASE)
# test id: (title, scenario folder)
SCENARIOS = {
    "mlperf_client": ("Phi-4 mini", "llm/phi4mini"),
    "mlperf_client_llama31": ("Llama 3.1 8B", "llm/Llama3.1"),
    "mlperf_client_phi4reason": ("Phi-4 reasoning", "llm/extended/phi4reason"),
    "mlperf_client_qwen3": ("Qwen3 8B", "llm/extended/qwen3"),
}
# graphics card maker -> config file names to try, in order (as shipped in each scenario folder)
VENDOR_CONFIGS = (("nvidia", ("NVIDIA_llamacpp-CUDA_GPU.json",)),
                  ("amd", ("AMD_WindowsML-DML_GPU.json",)),
                  ("intel", ("Intel_NativeOpenVINO_GPU_Default.json", "Intel_WindowsML-OpenVINO_GPU.json")))
VENDOR_NAMES = {"nvidia": "NVIDIA", "amd": "AMD", "intel": "Intel"}
_GPUS: List[Optional[List[str]]] = []
WARNING = ("The first run of a config downloads its model (several GB) into the data folder. Do not use the GPU "
           "for anything else during the run (for example LM Studio or a local coding agent).")


def mlperf_path(env: Optional[Mapping[str, str]] = None, data_dir: Optional[Path] = None) -> Optional[Path]:
    """PCBM_MLPERF_CLIENT (the exe), else ~/Tools/MLPerfClient/mlperf-windows.exe, else the one Install put in the
    app's tools folder (data/installers.py)."""
    env = os.environ if env is None else env
    home = env.get("USERPROFILE") or env.get("HOME")
    for p in (env.get("PCBM_MLPERF_CLIENT"), home and str(Path(home) / "Tools" / "MLPerfClient" / "mlperf-windows.exe")):
        if p and Path(p).is_file():
            return Path(p)
    from app.install import direct
    from data.installers import INSTALLERS
    plan = INSTALLERS["mlperf_client"]["windows"]["zip"]
    exe = direct.target_folder(plan, data_dir) / plan["exe"]
    return exe if exe.is_file() else None


def gpu_names() -> List[str]:
    """This PC's display adapters, read once (Windows; Linux: nvidia-smi / lspci; BC-250 2026-12-15: none were read
    there, so V-Ray GPU stayed offered on an AMD-only PC and skipped)."""
    if not _GPUS:
        import sys
        from app.system_info import _linux_gpus, get_gpu_names
        _GPUS.append(_linux_gpus() if sys.platform.startswith("linux") else get_gpu_names())
    return list(_GPUS[0] or [])


def vendors(names: List[str]) -> List[str]:
    """Makers in the order VENDOR_CONFIGS tries them (an NVIDIA card before an integrated AMD or Intel one)."""
    text = " ".join(names).lower()
    marks = {"nvidia": ("nvidia", "geforce", "quadro"), "amd": ("amd", "radeon"), "intel": ("intel",)}
    return [v for v, _ in VENDOR_CONFIGS if any(m in text for m in marks[v])]


# what MLCommons asks for on mlcommons.org/benchmarks/client (read 2026-12-23; the page names no version), in GB: a
# graphics card's own memory; the PC's memory when the graphics share it. Not a multiple of the model file: on the
# GEEKOM (Vega 8, 16 GB) Phi-4 mini, a 3.2 GB file, ran out of the 8 GB its graphics may use
CARD_NEEDS_GB = {"nvidia": 8, "amd": 8, "intel": 10}
SHARED_NEEDS_GB = {"amd": 48, "intel": 16}
EXTENDED_CARD_GB, EXTENDED_SHARED_GB = 16, 32       # llm/extended/phi4reason (14B): it held 9 GB on an RTX 5090
SHORT_OF = 0.9              # a "16 GB" PC shows less (15.4 on the GEEKOM: the graphics keep some)


def fit_warning(test_id: str, names: Optional[List[str]] = None, ram=..., card=...) -> str:
    """'' or why this MLPerf test most likely does not fit here (owner 2026-12-23: 54 min on the GEEKOM, then out of
    graphics memory). Unknown memory or maker: no warning."""
    from app.ai import model_fit
    found = vendors(gpu_names() if names is None else names)
    if test_id not in SCENARIOS or not found:
        return ""
    maker, big = found[0], test_id == "mlperf_client_phi4reason"
    card = model_fit.card_gb() if card is ... else card
    if card is not None:
        have, need, what = card, CARD_NEEDS_GB[maker], "graphics card"
        need = max(need, EXTENDED_CARD_GB) if big else need
    else:
        have, need, what = model_fit.ram_gb() if ram is ... else ram, SHARED_NEEDS_GB.get(maker), "PC"
        need = max(need, EXTENDED_SHARED_GB) if big and need else need
    if have is None or need is None or have >= need * SHORT_OF:
        return ""
    return (f"Warning: this test most likely does not fit. MLCommons asks for {need} GB of memory or more "
            + ("on the graphics card" if what == "graphics card" else f"with {VENDOR_NAMES[maker]} graphics that share "
               "the PC's memory") + f"; this {what} has {have:.0f} GB. It can run for an hour, then stop "
            "with no score.")


def pick_config(tool_dir: Path, folder: str, names: List[str]) -> Tuple[Optional[str], str]:
    """(config path relative to the tool, "") for the first maker with a config here, else (None, why)."""
    found = vendors(names)
    if not found:
        return None, "no NVIDIA, AMD or Intel graphics card found"
    for vendor in found:
        for name in dict(VENDOR_CONFIGS)[vendor]:
            if (tool_dir / folder / name).is_file():
                return f"{folder}/{name}", ""
    return None, (f"MLPerf Client has no GPU config for {', '.join(VENDOR_NAMES[v] for v in found)} "
                  f"in {folder}")


def build_command(exe: str, config: str, data_dir: str, out_dir: str, csv_path: str) -> List[str]:
    return [exe, "-c", config, "-d", data_dir, "-p", "false", "-o", out_dir, "-x", csv_path]


def _number(value) -> Optional[float]:
    ok = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value > 0
    return float(value) if ok else None


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def parse_results(text: str) -> Tuple[Optional[float], Dict[str, object], Dict[str, object], Optional[str]]:
    """(score tok/s, metrics, model record, error) from results.json (one object, or a list: the first)."""
    try:
        data = json.loads(text)
    except ValueError as e:
        return None, {}, {}, f"not JSON: {e}"
    if isinstance(data, list):
        data = data[0] if data and isinstance(data[0], dict) else {}
    if not isinstance(data, dict):
        return None, {}, {}, "not a results object"
    ep = data.get("EP Configuration") if isinstance(data.get("EP Configuration"), dict) else {}
    model = str(data.get("Model Name") or "")
    quant = QUANT.search(model)
    record = {"tool": "MLPerf Client", "tool_version": str(data.get("BuildVer") or VERSION),
              "config": data.get("ConfigFile"), "scenario": data.get("Scenario Name"), "model": model or None,
              "quantization": quant.group(1) if quant else None,
              "backend": " ".join(str(x) for x in (data.get("Execution Provider Name"), ep.get("backend")) if x) or None,
              "device": ep.get("device_name"), "device_type": data.get("Device Type"),
              "iterations": data.get("Iterations"), "warmup": data.get("WarmUp"),
              "results_verified": data.get("Results Verified"), "tested_by_mlcommons":
                  data.get("Config") == "Configuration tested by MLCommons"}
    record = {k: v for k, v in record.items() if v is not None}
    message = str(data.get("Error Message") or "")
    # NucBox K10 (Intel UHD), 2026-11-14: Phi-4 Reasoning, "[GPU] clFlush, error code: -5 CL_OUT_OF_RESOURCES";
    # GEEKOM (Vega 8, DirectML), 2026-11-17: Phi-4 mini, "8007000E Not enough memory resources are available"
    for mark in ("CL_OUT_OF_RESOURCES", "8007000E"):
        if mark in message:
            return None, {}, record, (f"not enough memory: the graphics ran out of memory for this model ({mark}); "
                                      "it does not fit this computer's graphics")
    if data.get("Benchmark Success") is not True or data.get("Error Message"):
        return None, {}, record, f"benchmark not successful: {data.get('Error Message') or 'Benchmark Success is not true'}"
    overall = data.get("overall_results") if isinstance(data.get("overall_results"), dict) else {}
    score = _number(overall.get("Geomean 2nd+ Token Generation Rate"))
    if score is None:
        return None, {}, record, "no token generation rate in the results"
    metrics: Dict[str, object] = {}
    ttft = _number(overall.get("Geomean Time to First Token"))
    if ttft is not None:
        metrics["ttft_s"] = (ttft, "s")
    for key, name in (("Avg Input Tokens", "input_tokens"), ("Avg Generated Tokens", "generated_tokens")):
        if _number(overall.get(key)) is not None:
            metrics[name] = (_number(overall.get(key)), "tokens")
    for category, values in (data.get("category_results") or {}).items():
        if not isinstance(values, dict):
            continue
        for key, short, unit in (("Avg 2nd+ Token Generation Rate", "tps", "tok/s"),
                                 ("Avg Time to First Token", "ttft_s", "s")):
            value = _number(values.get(key))
            if value is not None:
                metrics[f"{short}@{_slug(category)}"] = (value, unit)
    metrics.update({k: v for k, v in record.items() if isinstance(v, str)})
    metrics["results_verified"] = str(record.get("results_verified"))
    return round(score, 3), metrics, record, None


class MlperfClientWorkload(Workload):
    benchmark_type = "ai"
    timeout_seconds = 3600
    warning = WARNING

    def __init__(self, config: Optional[str] = None, exe: Optional[Path] = None, data_dir: Optional[Path] = None,
                 test_id: str = "mlperf_client", gpus: Optional[Callable[[], List[str]]] = None):
        self.id = test_id
        self.title, self.folder = SCENARIOS[test_id]
        self._config, self._gpus = config, gpus or gpu_names
        self.exe = exe if exe is not None else mlperf_path()
        self.data_dir = data_dir or (self.exe.parent / "data" if self.exe else None)
        self.display_name = f"MLPerf Client ({self.title})"
        if test_id != "mlperf_client":
            # a reasoning model writes long answers; Llama 3.1 8B needs over an hour on a Vega 8 (GEEKOM, 2026-12-23:
            # four of its five parts in 53 min, so the hour ended its warm-up before the "too long" question)
            self.timeout_seconds = 2 * 3600

    def system_blocks(self, host=None) -> Optional[str]:
        """Windows ARM (owner, 2026-10-22: hide it there): MLPerf Client's ARM64 build has Qualcomm NPU configs only
        (for Snapdragon X), and NPU configs are not run by the app."""
        from app.install.plans import this_host
        host = host or this_host()
        if host.os == "windows" and host.arch == "arm64":
            return "MLPerf Client on Windows ARM has Qualcomm NPU configs only, which the app does not run"
        # a scenario with no config for this PC's graphics card is hidden like another OS's test (owner's GEEKOM,
        # 2026-11-17: Phi-4 reasoning ships Intel and NVIDIA configs only); from the start (owner, 2026-12-26), since the
        # pinned 2.0.1 has a graphics config of every maker for the other three
        if not self.exe and self.id == "mlperf_client_phi4reason" and vendors(self._gpus()) == ["amd"]:
            return "MLPerf Client has no GPU config for AMD in " + self.folder
        if self.exe and not self.config:
            return pick_config(self.exe.parent, self.folder, self._gpus())[1]
        return None

    @property
    def config(self) -> Optional[str]:
        """The config given, else the one for this PC's graphics card (picked when first needed)."""
        if self._config is None and self.exe:
            self._config = pick_config(self.exe.parent, self.folder, self._gpus())[0] or ""
        return self._config or None

    @property
    def verified(self) -> bool:
        return bool(self.config) and self.config.endswith(dict(VENDOR_CONFIGS)["nvidia"][0])     # real scores there

    def availability(self) -> Tuple[bool, str]:
        if not self.exe:
            return False, "not found (~/Tools/MLPerfClient or PCBM_MLPERF_CLIENT)"
        if not self.config:
            return False, pick_config(self.exe.parent, self.folder, self._gpus())[1]
        if not (self.exe.parent / self.config).is_file():
            return False, f"config not found: {self.config}"
        return True, str(self.exe)

    def executable(self) -> Tuple[Optional[str], str]:
        return (str(self.exe) if self.exe else None), "~/Tools/MLPerfClient or PCBM_MLPERF_CLIENT"

    def version(self) -> Optional[str]:
        return VERSION

    def _command(self, folder: str) -> List[str]:
        return build_command(str(self.exe), self.config, str(self.data_dir), str(Path(folder) / "mlperf_out"),
                             str(Path(folder) / "mlperf_results.csv"))

    def describe_command(self) -> Optional[str]:
        # no config for this graphics card (GEEKOM AMD, 2026-11-17): no command, not a crash of the tests table
        return subprocess.list2cmdline(self._command("<run folder>")) if self.exe and self.config else None

    def run(self, ctx: RunContext) -> WorkloadResult:
        available, why = self.availability()
        if not available:
            return WorkloadResult(status="skipped", error=f"MLPerf Client: {why}")
        folder = Path(ctx.output_dir)
        (folder / "mlperf_out").mkdir(parents=True, exist_ok=True)     # the tool refuses missing folders
        Path(self.data_dir).mkdir(parents=True, exist_ok=True)
        command = self._command(str(folder))
        out, err = folder / "stdout.txt", folder / "stderr.txt"
        outcome = run_process(command, out, err, ctx.timeout_seconds, ctx.stop_event, cwd=str(self.exe.parent))
        common, ended = run_ended(outcome, command, out, err, ctx.timeout_seconds)
        if ended:
            return ended
        if outcome.exit_code != 0:
            return WorkloadResult(status="failed", error=f"exit code {outcome.exit_code}", **common)
        try:
            text = (folder / "mlperf_out" / "results.json").read_text(encoding="utf-8")
        except OSError as e:
            return WorkloadResult(status="invalid", error=f"no results.json: {e}", **common)
        score, metrics, record, error = parse_results(text)
        if record:
            (folder / "ai_run.json").write_text(json.dumps(record, indent=2), encoding="utf-8")
        if error:
            status = "failed" if error.startswith(("benchmark not successful", "not enough memory")) else "invalid"
            return WorkloadResult(status=status, error=error, **common)
        parts = [("Model", record.get("model")), ("Backend", record.get("backend")), ("Device", record.get("device")),
                 ("Config", self.config)]
        note = "; ".join(f"{k}: {v}" for k, v in parts if v)
        return WorkloadResult(status="completed", score=score, unit="tok/s", metrics=metrics, note=note, **common)


def mlperf_workloads() -> list:
    return [MlperfClientWorkload(test_id=t) for t in SCENARIOS]
