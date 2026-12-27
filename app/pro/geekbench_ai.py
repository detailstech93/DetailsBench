"""Geekbench AI (Primate Labs) as Workloads, from its free command line (owner, 2026-12-24: on the same footing as
Geekbench 6 and 7, whose uploads were allowed).

Read from version 1.8.0 on the owner's PC, 2026-12-24 (banff --help and --ai-list, no benchmark run):
- options: --ai, --ai-framework ID, --ai-backend ID, --ai-device ID, --ai-list; none keeps a result offline: "Geekbench
  AI requires an active internet connection and automatically uploads benchmark results to the Geekbench Browser"
- --ai-list prints one table (Framework | ID | Backend | ID | Device | ID) and ends with exit code -1 although it
  worked, so its exit code is not read. The IDs are taken from the table by name, never written here.
- a run (owner's PC, 2026-12-24, six runs): about 90 seconds, 30 "Running ..." lines, then only the link of its result
  page; no score is printed. So, like Geekbench 6, it runs alone, the page opens and the owner types the scores
  (app/ui/run_tests.py, typed_followup).

Three scores, each a geometric mean of its own workloads, and no overall one. The app stores one score per run: the
Quantized one; the other two are the run's metrics, shown next to it, and the results library files each of the three
by itself (app/library/package.py).
"""

import hashlib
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
from app.pro import opencl, software_gpu
from app.pro.geekbench import biggest_gpu_name

UNIT = "points"
EXPECTED_SECONDS = 100          # 80 to 100 s on the Core Ultra 9 275HX; slower PCs take longer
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
VERSION = re.compile(r"Geekbench AI (\d+\.\d+)")
RESULT_URL = re.compile(r"https://browser\.geekbench\.com/ai/v\d+/\d+(?![\w/?])")      # not the "claim" link
WARNING = ("Geekbench AI's free version uploads every result to the Geekbench Browser (browser.geekbench.com) and "
           "needs the internet. It shows the scores only on the result's page: the page opens and you type them.")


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


def setup_text() -> str:
    """What the Install button does after the download on Windows (shown before the owner says Yes)."""
    from app.pro import ycruncher
    text = ("Then Primate Labs' own installer runs without its windows: Windows shows an administrator prompt on the PC, "
            "someone must press Yes there.")
    return text + (" " + ycruncher.runtime_install_text(program="Geekbench AI") if ycruncher.runtime_old() else "")


def run_setup(setup, progress=lambda text: None, elevate=None, find=program_path, runtime=None, sha256: str = ""):
    """Windows: the downloaded installer (NSIS: /S is silent), behind Windows' own administrator prompt, then Microsoft's
    Visual C++ runtime when it is too old (its onnxruntime.dll and openvino.dll load it). winget.Outcome."""
    from app.frames.elevated import run_elevated
    from app.install.winget import Outcome
    from app.pro import ycruncher
    from data.installers import INSTALLERS
    setup = Path(setup)
    wanted = sha256 or INSTALLERS["geekbench_ai_cpu_onnx"]["windows"]["zip"]["sha256"]
    # read again right before it gets administrator rights: it may lie here since an earlier try
    digest = hashlib.sha256()
    with open(setup, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    if digest.hexdigest() != wanted:
        shutil.rmtree(setup.parent, ignore_errors=True)
        return Outcome(False, "Geekbench AI was not installed: its installer is not the checked file any more and was "
                              "deleted. Press Install again.")
    progress("Installing Geekbench AI (press Yes in Windows' administrator prompt)...")
    done = (elevate or run_elevated)(str(setup), ["/S"], None, 900)
    if done.status == "uac_declined":
        return Outcome(False, "Geekbench AI was not installed: Windows' administrator prompt was not accepted. The "
                              "download is kept for the next try.")
    if not find():
        return Outcome(False, f"Geekbench AI was not installed: its installer ended ({done.error or done.exit_code}) but "
                              "the program is not there.")
    shutil.rmtree(setup.parent, ignore_errors=True)
    return (runtime or ycruncher.install_runtime)(setup, progress, program="Geekbench AI")


INTEL_NPUS = {"7D1D", "AD1D", "643E", "B03E", "FD3E", "D71D"}     # Linux's ivpu driver: ivpu_drv.h, read 2026-12-26
COMPUTE_CLASS = "{f01a9d53-3ff6-48d2-9f97-c8a7004be10c}"          # Windows' device class of NPUs


def intel_npu(pci: Optional[List[Tuple[str, str]]] = None) -> Optional[bool]:
    """Has this Windows PC an Intel NPU? From its PCI devices, so one whose driver is missing counts too; a newer one
    by its device class. None: could not be read."""
    if pci is None:
        try:
            pci = _pci_devices()
        except (ImportError, OSError):
            return None
    return any(m and (m.group(1) in INTEL_NPUS or cls.lower() == COMPUTE_CLASS) for name, cls in pci
               for m in [re.match(r"VEN_8086&DEV_([0-9A-F]{4})", name.upper())])


def _pci_devices() -> List[Tuple[str, str]]:
    """(hardware id, device class) of every PCI device Windows knows."""
    import winreg
    out = []
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Enum\PCI") as root:
        for i in range(winreg.QueryInfoKey(root)[0]):
            name = winreg.EnumKey(root, i)
            with winreg.OpenKey(root, name) as device:
                for k in range(winreg.QueryInfoKey(device)[0]):
                    with winreg.OpenKey(device, winreg.EnumKey(device, k)) as one:
                        try:
                            cls = str(winreg.QueryValueEx(one, "ClassGUID")[0])
                        except OSError:
                            cls = ""
                    out.append((name, cls))
    return out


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


def _why(text: str) -> str:
    """Why there is no score: its result page, or how it ended. The "claim" link's key stays in the run folder."""
    url = RESULT_URL.findall(text)
    if url:
        return f"Geekbench AI finished and uploaded; it shows the scores only on its result page: {url[-1]}"
    lines = [l.strip() for l in text.splitlines() if l.strip() and "claim?key=" not in l]
    return ("no result page from Geekbench AI (it needs the internet: the free version uploads every result)"
            + (f"; it ended with: {lines[-1][:200]}" if lines else ""))


class GeekbenchAIWorkload(Workload):
    no_warmup = True            # like Geekbench 6 and 7: every run is one more upload
    verified = True             # real scores in the results library (read 2026-12-27)
    typed_score = True
    typed_main = (MAIN, SCORES[MAIN][1])
    typed_metric = tuple((key, label) for key, (_, label) in SCORES.items() if key != MAIN)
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
        # OpenVINO moves to the CPU what a device has no data type for
        self.typed_note = "Single Precision may have run on the CPU" if self.backend == "NPU" else None
        self.exe = exe or program_path()
        self._gpu_name, self._run = gpu_name, runner
        self._started: Optional[float] = None
        self._version: Optional[str] = None
        # OpenVINO's graphics part runs through Intel's own OpenCL driver ("you must install OpenCL runtime packages",
        # docs.openvino.ai, Intel GPU); on Windows the graphics driver brings it
        self._opencl_plan = opencl.plan if (self.framework, self.backend) == ("OpenVINO", "GPU") \
            and sys.platform.startswith("linux") else None
        self._env: Optional[dict] = None

    @property
    def progress(self):
        if self._started is None:
            return None
        gone = time.monotonic() - self._started
        return min(0.97, gone / EXPECTED_SECONDS), max(0.0, EXPECTED_SECONDS - gone)

    def system_blocks(self, gpus: Optional[Callable] = None, npu: Callable = intel_npu) -> Optional[str]:
        """OpenVINO's graphics part runs on Intel graphics only and its NPU part on Intel's NPU: hidden from the start on a
        PC without them (owner, 2026-12-26). What could not be read hides nothing."""
        if (self.framework, self.backend) == ("OpenVINO", "GPU"):
            from app.ai.mlperf_client import gpu_names
            names = [n for n in (gpus or gpu_names)() if n]
            if names and not any("intel" in n.lower() for n in names):
                return "OpenVINO runs on Intel graphics only; this PC has " + ", ".join(names)
        if self.backend == "NPU" and npu() is False:
            return "it needs an Intel NPU; this PC has none"
        return None

    def availability(self) -> Tuple[bool, str]:
        if not self.exe:
            return False, "Geekbench AI is not installed (banff not found)"
        if self._opencl_plan:
            plan = self._opencl_plan()
            if plan.driver != "intel" or plan.blocked:
                return False, plan.blocked or "OpenVINO needs Intel graphics with Intel's own OpenCL driver"
            self._env = {**os.environ, **plan.env}
        return True, self.exe

    def executable(self) -> Tuple[Optional[str], str]:
        return self.exe, "Geekbench AI's folder"

    def _ask(self, option: str) -> str:
        # from its own folder: on Linux it finds its libraries nowhere else
        res = self._run([self.exe, option], capture_output=True, text=True, encoding="utf-8", errors="replace",
                        timeout=120, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                        cwd=str(Path(self.exe).parent), env=self._env)
        if not res.stdout and res.stderr:
            raise OSError(res.stderr.strip().splitlines()[-1][-200:])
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
            outcome = run_process(command, out, err, limit, ctx.stop_event, cwd=str(Path(self.exe).parent),
                                  env=self._env)
        finally:
            self._started = None
        common, ended = run_ended(outcome, command, out, err, limit)
        if ended:
            return ended
        why = _why(out.read_text(encoding="utf-8", errors="replace"))
        if outcome.exit_code:
            why += f"; exit code {outcome.exit_code}"
        return WorkloadResult(status="invalid", error=why, **common)


def geekbench_ai_workloads() -> list:
    exe = program_path()
    return [GeekbenchAIWorkload(t, exe=exe) for t in MODES]
