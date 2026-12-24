"""Geekbench AI (Primate Labs) as Workloads, from its free command line (owner, 2026-12-24: on the same footing as
Geekbench 6 and 7, whose uploads were allowed).

Read from version 1.8.0 on the owner's PC, 2026-12-24 (banff --help and --ai-list, no benchmark run):
- options: --ai, --ai-framework ID, --ai-backend ID, --ai-device ID, --ai-list; none keeps a result offline: "Geekbench
  AI requires an active internet connection and automatically uploads benchmark results to the Geekbench Browser"
- --ai-list prints one table (Framework | ID | Backend | ID | Device | ID) and ends with exit code -1 although it
  worked, so its exit code is not read. The IDs are taken from the table by name, never written here.
- its text file holds "Single Precision Score", "Half Precision Score" and "Quantized Score".
Not seen yet: the output of a whole run. If the scores are not in it the run is invalid and says so, never a number.

Three scores, each a geometric mean of its own workloads, and no overall one. The app stores one score per run: the
Quantized one; the other two are the run's metrics, shown next to it, and the results library files each of the three
by itself (app/library/package.py).
"""

import ntpath
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable, List, NamedTuple, Optional, Tuple

from app.automation.process import run_process
from app.automation.workload import RunContext, Workload, WorkloadResult, run_ended
from app.pro import software_gpu
from app.pro.geekbench import biggest_gpu_name

UNIT = "points"
EXPECTED_SECONDS = 300          # "several minutes" by its own text; no run measured yet
# test id: (title, framework, backend) as --ai-list names them; TensorFlow Lite is in the Linux build (not listed yet)
MODES = {
    "geekbench_ai_cpu_onnx": ("CPU, ONNX", "ONNX", "CPU"),
    "geekbench_ai_gpu_directml": ("GPU, DirectML", "ONNX", "DirectML"),
    "geekbench_ai_cpu_openvino": ("CPU, OpenVINO", "OpenVINO", "CPU"),
    "geekbench_ai_gpu_openvino": ("Intel GPU, OpenVINO", "OpenVINO", "GPU"),
    "geekbench_ai_npu_openvino": ("Intel NPU, OpenVINO", "OpenVINO", "NPU"),
    "geekbench_ai_cpu_tflite": ("CPU, TensorFlow Lite", "TensorFlow Lite", "CPU"),
}
# metric: (suffix of its result in the library, label); the first one is the score the app stores
SCORES = {"quantized_score": ("quantized", "Quantized"), "single_precision_score": ("single", "Single Precision"),
          "half_precision_score": ("half", "Half Precision")}
MAIN = "quantized_score"
LINES = {key: re.compile(rf"^\s*{label} Score\s+(\d+)\s*$", re.M) for key, (_, label) in SCORES.items()}
VERSION = re.compile(r"Geekbench AI (\d+\.\d+)")
RESULT_URL = re.compile(r"https://browser\.geekbench\.com/ai/v\d+/\d+(?![\w/?])")
WARNING = ("Geekbench AI's free version uploads every result to the Geekbench Browser (browser.geekbench.com) and "
           "needs the internet.")


class Row(NamedTuple):
    framework: str
    framework_id: int
    backend: str
    backend_id: int
    device: str
    device_id: int


def installed_path(isfile=os.path.isfile, data_dir=None) -> Optional[str]:
    """banff in the app's tools folder, where the Install button unpacks the Linux tar.gz (x64)."""
    from app.install import direct
    from data.installers import INSTALLERS
    entry = INSTALLERS["geekbench_ai_cpu_onnx"]["linux"]["zip_by_arch"]["x64"]
    exe = direct.target_folder(entry, data_dir) / entry["exe"]
    return str(exe) if isfile(str(exe)) else None


def program_path(platform: Optional[str] = None, env=None, isfile=os.path.isfile, which=shutil.which,
                 home: Optional[str] = None) -> Optional[str]:
    """Its command line is named banff: Program Files\\Geekbench AI on Windows; on Linux the PATH, the app's tools
    folder, or a folder GeekbenchAI-1.x.y-Linux unpacked in the home folder or /opt."""
    platform = platform or sys.platform
    env = os.environ if env is None else env
    if platform == "win32":
        for base in (env.get("ProgramFiles"), env.get("ProgramW6432"), env.get("ProgramFiles(x86)")):
            exe = ntpath.join(base, "Geekbench AI", "banff.exe") if base else None
            if exe and isfile(exe):
                return exe
        return None
    found = which("banff") or installed_path(isfile)
    if found:
        return found
    for root in (home or os.path.expanduser("~"), "/opt"):
        try:
            names = sorted(os.listdir(root), reverse=True)
        except OSError:
            continue
        for name in names:
            exe = os.path.join(root, name, "banff")
            if name.startswith("GeekbenchAI-") and isfile(exe):
                return exe
    return None


def parse_list(text: str) -> List[Row]:
    rows = []
    for line in text.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 6 and all(cells[i].isdigit() for i in (1, 3, 5)):
            rows.append(Row(cells[0], int(cells[1]), cells[2], int(cells[3]), cells[4], int(cells[5])))
    return rows


def pick_row(rows: List[Row], framework: str, backend: str, gpu_name: Optional[str] = None) -> Optional[Row]:
    """The device to test: the PC's biggest graphics card for DirectML, Intel's own card before the built-in graphics
    for OpenVINO, else the first one listed."""
    found = [r for r in rows if (r.framework.lower(), r.backend.lower()) == (framework.lower(), backend.lower())]
    named = [r for r in found if gpu_name and r.device.strip().lower() == gpu_name.strip().lower()]
    cards = [r for r in found if "(dgpu)" in r.device.lower()]
    return (named or cards or found or [None])[0]


def parse_scores(text: str) -> dict:
    """{metric: (score, unit)} of the scores printed; a 0 is no score."""
    found = {key: pattern.findall(text) for key, pattern in LINES.items()}
    return {key: (float(v[-1]), UNIT) for key, v in found.items() if v and float(v[-1]) > 0}


def _why(text: str) -> str:
    """Why there is no score; the "claim" link with its key stays in the run folder's output."""
    url = RESULT_URL.findall(text)
    if url and "Upload succeeded" in text:
        return f"Geekbench AI finished and uploaded, but printed no scores, only its result page: {url[-1]}"
    lines = [l.strip() for l in text.splitlines() if l.strip() and "claim?key=" not in l]
    return ("no scores in Geekbench AI's output (it needs the internet: the free version uploads every result)"
            + (f"; it ended with: {lines[-1][:200]}" if lines else ""))


class GeekbenchAIWorkload(Workload):
    no_warmup = True            # like Geekbench 6 and 7: every run is one more upload
    verified = False            # until the owner's first real run
    warning = WARNING
    timeout_seconds = 3600

    def __init__(self, test_id: str, exe: Optional[str] = None,
                 gpu_name: Callable[[], Optional[str]] = biggest_gpu_name, runner: Callable = subprocess.run):
        self.id = test_id
        self.title, self.framework, self.backend = MODES[test_id]
        # "gpu" / "cpu", not "ai": that kind is the language models' (tokens, model memory). The NPU sits in the
        # processor and its power is in the processor's
        self.benchmark_type = "gpu" if self.backend in ("GPU", "DirectML") else "cpu"
        self.display_name = f"Geekbench AI ({self.title})"
        self.exe = exe or program_path()
        self._gpu_name, self._run = gpu_name, runner
        self._started: Optional[float] = None
        self._version: Optional[str] = None

    @property
    def progress(self):
        if self._started is None:
            return None
        gone = time.monotonic() - self._started
        return min(0.97, gone / EXPECTED_SECONDS), max(0.0, EXPECTED_SECONDS - gone)

    def availability(self) -> Tuple[bool, str]:
        return (True, self.exe) if self.exe else (False, "Geekbench AI is not installed (banff not found)")

    def executable(self) -> Tuple[Optional[str], str]:
        return self.exe, "Geekbench AI's folder"

    def _ask(self, option: str) -> str:
        res = self._run([self.exe, option], capture_output=True, text=True, encoding="utf-8", errors="replace",
                        timeout=120, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return res.stdout or ""

    def version(self) -> Optional[str]:
        """"1.8", from the program's first line (its file carries no version)."""
        if self._version is None and self.exe:
            try:
                found = VERSION.search(self._ask("--help"))
            except (OSError, subprocess.SubprocessError):
                found = None
            self._version = found.group(1) if found else None
        return self._version

    def describe_command(self) -> Optional[str]:
        return f'"{self.exe}" --ai ({self.framework}, {self.backend})' if self.exe else None

    def _device(self) -> Tuple[Optional[Row], str]:
        try:
            rows = parse_list(self._ask("--ai-list"))
        except (OSError, subprocess.SubprocessError) as e:
            return None, f"--ai-list failed: {e}"
        if not rows:
            return None, "Geekbench AI listed no device"
        real = [r for r in rows if not software_gpu.software_renderer(r.device)]
        row = pick_row(real, self.framework, self.backend, self._gpu_name() if self.backend == "DirectML" else None)
        if row:
            return row, ""
        listed = ", ".join(sorted({f"{r.framework} {r.backend}" for r in real}))
        return None, f"Geekbench AI does not offer {self.framework} {self.backend} on this PC (it lists {listed})"

    def run(self, ctx: RunContext) -> WorkloadResult:
        available, why = self.availability()
        if not available:
            return WorkloadResult(status="skipped", error=why)
        folder = Path(ctx.output_dir)
        folder.mkdir(parents=True, exist_ok=True)
        row, why = self._device()
        if row is None:
            return WorkloadResult(status="skipped", error=why)
        command = [self.exe, "--ai", "--ai-framework", str(row.framework_id), "--ai-backend", str(row.backend_id),
                   "--ai-device", str(row.device_id)]
        out, err = folder / "stdout_geekbench_ai.txt", folder / "stderr_geekbench_ai.txt"
        limit = ctx.timeout_seconds or self.timeout_seconds
        self._started = time.monotonic()
        try:
            outcome = run_process(command, out, err, limit, ctx.stop_event, cwd=str(Path(self.exe).parent))
        finally:
            self._started = None
        common, ended = run_ended(outcome, command, out, err, limit)
        if ended:
            return ended
        text = out.read_text(encoding="utf-8", errors="replace")
        metrics = parse_scores(text)
        if MAIN not in metrics:
            why = _why(text) if not metrics else "Geekbench AI printed no Quantized Score"
            return WorkloadResult(status="invalid", error=why + (f"; exit code {outcome.exit_code}"
                                                                 if outcome.exit_code else ""), **common)
        # its list ends with -1 although it worked, so a run is judged by its three scores (printed last) and a wrong
        # exit code is said; with a score missing too, it is a failure
        if outcome.exit_code != 0 and len(metrics) < len(SCORES):
            return WorkloadResult(status="failed", error=f"exit code {outcome.exit_code}", **common)
        parts = [f"Geekbench AI {self.version() or ''}".strip() + f"; test: {self.title}",
                 f"Framework: {row.framework}", f"Backend: {row.backend}", f"Device: {row.device}"]
        parts += [f"{label} Score: " + (f"{metrics[key][0]:g}" if key in metrics else "not printed")
                  for key, (_, label) in SCORES.items()]
        if row.backend == "NPU":        # OpenVINO moves to the CPU what a device has no data type for
            parts = [p + " (may have run on the CPU)" if p.startswith("Single Precision Score: ") else p for p in parts]
        if outcome.exit_code:
            parts.append(f"Exit code: {outcome.exit_code} (all scores were printed)")
        url = RESULT_URL.findall(text)
        parts.append(f"Result online: {url[-1]}" if url else "Result online: no link printed")
        parts.append("uploaded to the Geekbench Browser (the free version always uploads; allowed by the owner)")
        return WorkloadResult(status="completed", score=metrics[MAIN][0], unit=UNIT, metrics=metrics,
                              note="; ".join(parts), **common)


def geekbench_ai_workloads() -> list:
    exe = program_path()
    return [GeekbenchAIWorkload(t, exe=exe) for t in MODES]
