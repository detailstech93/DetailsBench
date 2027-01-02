"""Geekbench 7 (Primate Labs) as Workloads: the CPU benchmark and the GPU benchmark (OpenCL, Vulkan, CUDA), from its
command line.

The free Geekbench 7 command line (7.1.0, `geekbench7 --help`, read on the owner's PC 2026-10-20) has --cpu,
--gpu [API] (CUDA, OpenCL (default), Vulkan), --gpu-list, --gpu-platform-id, --gpu-device-id, --sysinfo and --unlock;
no option keeps a result offline: "Geekbench 7 requires an active internet connection and automatically uploads
benchmark results to the Geekbench Browser" (its own words). The owner allowed the uploads on 2026-10-20 ("yes, I
allow it to upload, no problem, if it runs automated"); every run says so in its warning and its note.

It prints its scores in the console at the end (real runs on the owner's PC, 2026-10-20, no admin, no window):
    --cpu (about 6 min):        "Single-Core Score             2545" / "Multi-Core Score             22129"
    --gpu OpenCL (about 2 min): "GPU Score                   248425"
    --gpu Vulkan, through this workload: 200121 points in 142 s, device picked: the RTX 5090 (0, 0)
and the result's page "https://browser.geekbench.com/v7/cpu/675555" (kept in the note; the "claim" link with its key
stays only in the run folder's output). A run with no score line (no internet: the upload is part of the run) is
invalid, never a number.

--gpu-list prints one table per API ("| Platform ID | Device ID | Description |"). The app picks the GPU with the most
dedicated memory (app/telemetry/gpu_memory.py, any vendor) when it is in the API's table, else Geekbench's default
(0, 0), and names the device in the note. The numbers of that list are not always the numbers of the run (ASUS TUF
A15, 2026-12-30, Vulkan: 0 and 1 swapped), so the name the run itself prints is checked: opened_another().
Scores compare only with the same Geekbench major version, test and API.

Geekbench 6 (owner, 2026-10-20: "yes, I allow it", its uploads too) runs the same way: geekbench6(.exe) from Program
Files/Geekbench 6 with --cpu / --gpu OpenCL|Vulkan (Geekbench 6 has no CUDA test).
"""

import mmap
import ntpath
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from app.install import compat_pack
from app.pro import opencl

from app.automation.process import run_process
from app.automation.workload import RunContext, Workload, WorkloadResult, run_ended
from app.pro import software_gpu

MAJOR = 7
UNIT = "points"
# test id: Geekbench major version (every id not here is Geekbench 7)
MAJORS = {"geekbench6_cpu": 6, "geekbench6_gpu_opencl": 6, "geekbench6_gpu_vulkan": 6}
# test id: (title, command-line options without the device, expected seconds for the progress bar)
MODES = {
    "geekbench7_cpu": ("CPU", ["--cpu"], 360),
    "geekbench7_gpu_opencl": ("GPU, OpenCL", ["--gpu", "OpenCL"], 150),
    "geekbench7_gpu_vulkan": ("GPU, Vulkan", ["--gpu", "Vulkan"], 150),
    "geekbench7_gpu_cuda": ("GPU, CUDA", ["--gpu", "CUDA"], 150),
    "geekbench6_cpu": ("CPU", ["--cpu"], 360),
    "geekbench6_gpu_opencl": ("GPU, OpenCL", ["--gpu", "OpenCL"], 150),
    "geekbench6_gpu_vulkan": ("GPU, Vulkan", ["--gpu", "Vulkan"], 150),
}
SINGLE = re.compile(r"^\s*Single-Core Score\s+(\d+)\s*$", re.M)
MULTI = re.compile(r"^\s*Multi-Core Score\s+(\d+)\s*$", re.M)
GPU = re.compile(r"^\s*GPU Score\s+(\d+)\s*$", re.M)
# ROCm: "HW Exception by GPU node-1 ... GPU Hang"; Mesa (BC-250, Rusticl, 2026-12-15): "The CS has cancelled because
# the context is lost. This context is guilty of a hard recovery." (the kernel reset the card)
CARD_HANG = ("GPU Hang", "GPU hang", "context is lost", "hard recovery")
WORKLOAD_ERROR = re.compile(r"ERROR:workload_driver\.cpp\(\d+\)\] (.+)")      # a GPU workload that did not run
# GEEKOM A5, Mesa Rusticl (2027-01-02): Feature Matching ended with a wrong result; Geekbench's page shows 0 for it and
# the GPU Score, a mean of all workloads, was less than half of what the others gave
WRONG_RESULT = re.compile(r"ERROR:gpu_workload\.cpp\(\d+\)\] workload (\d+) failed validation")
# Raspberry Pi 5, Mesa Rusticl (2026-12-23): Face Tracking wrote this 34 s after the start in 4 of 4 runs, then Geekbench
# 7 stood still until its 1200 s were over. -54 is CL_INVALID_WORK_GROUP_SIZE: the same in every run
STEP_ERROR = re.compile(r"ERROR:gpu_workload\.cpp\(\d+\)\] (cl\w+)\(.* returned (-\d+)")
STEP_ERROR_WAIT = 60.0          # seconds Geekbench gets to end by itself after it
# Raspberry Pi 5 (owner, 2026-12-26): Geekbench 6 OpenCL needs 12 min for its first two parts there, the card busy all
# the time, and a limit of 20 minutes ended every run. So a GPU run ends when no new part starts for an hour
PART_WAIT = 3600.0
# Raspberry Pi 5, Vulkan (owner, 2026-12-26): "failed to find suitable memory type" in Background Blur, 3 of 3 runs. Mesa's
# driver there has one memory type and it is not HOST_CACHED (vulkaninfo; the same gap broke VulkanMemoryAllocator, its
# issue 362). The library said "no GPU Score line ... it needs the internet"
INTERNAL_ERROR = re.compile(r"^\s*Internal error message:\s*(.+?)[.\s]*$", re.M)
RUNNING = re.compile(r"^\s*Running (.+?)\s*$", re.M)
RESULT_URL = re.compile(r"https://browser\.geekbench\.com/v\d+/(?:cpu|gpu|compute)/\d+(?![\w/?])")
PLATFORM = re.compile(r"^\s*Platform Name\s+(.+?)\s*$", re.M)
DRIVER_VERSION = re.compile(r"^\s*Device Driver Version\s+(.+?)\s*$", re.M)
DEVICE = re.compile(r"^\s*Device Name\s+(.+?)\s*$", re.M)
# "| 0 | 0 | name |"; Geekbench 6.4.0 prints "0 0 name" (owner's Olares One, 2026-12-26: "lists no OpenCL device")
ROW = re.compile(r"^\|?\s*(\d+)[\s|]+(\d+)[\s|]+(.+?)\s*\|?$")
WARNING = ("Geekbench 7's free version uploads every result to the Geekbench Browser (browser.geekbench.com) and needs "
           "the internet.")


def windows_arm() -> bool:
    if sys.platform != "win32":
        return False
    from app.frames.provision import native_arch
    return native_arch() == "arm64"


def pack_missing(test_id: str, run: Callable = subprocess.run) -> bool:
    """Windows ARM: Geekbench lists no card for Vulkan, and Microsoft's compatibility pack is not here (OpenCL: NO_OPENCL)."""
    if not windows_arm() or compat_pack.present():
        return False
    major = MAJORS.get(test_id, MAJOR)
    exe = program_path(major=major)
    return bool(exe) and lists_none(exe, "Vulkan", run)


# Primate Labs' release notes, 6.3.0 (2024-04-11): "Disable OpenCLOn12 on Windows", and no later one brings it back; on the
# Radxa Dragon Q8B 6.4.0 and 7.1.2 read that platform's name and ask it for no device (2026-12-28)
NO_OPENCL = ("the graphics driver has no OpenCL of its own, and Geekbench does not use Microsoft's in its place "
             "(OpenCLOn12, turned off by Primate Labs since Geekbench 6.3.0)")


_LISTS: dict = {}       # shortcut: asked once per app start; another graphics driver put in meanwhile needs a restart


def lists_none(exe: str, api: str, run: Callable = subprocess.run) -> bool:
    """Geekbench's own --gpu-list names no real card for this API. False when it did not answer."""
    if exe not in _LISTS:
        try:
            done = run([exe, "--gpu-list"], capture_output=True, text=True, timeout=60,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.SubprocessError):
            return False
        if done.returncode != 0:
            return False
        _LISTS[exe] = parse_gpu_list(done.stdout or "")
    return not [r for r in _LISTS[exe].get(api, []) if not software_gpu.software_renderer(r[2])]


def warning_for(major: int) -> str:
    return WARNING.replace("Geekbench 7", f"Geekbench {major}")


def installed_path(major: int, isfile=os.path.isfile, data_dir=None, arch: Optional[str] = None) -> Optional[str]:
    """geekbench<major> in the app's tools folder, where the Install button unpacks the Linux tar.gz (one per
    machine architecture: x64 or arm64)."""
    from app.install import direct
    from app.install.plans import INSTALLERS
    if arch is None:
        from app.frames.provision import native_arch
        arch = native_arch()
    entry = (((INSTALLERS.get(f"geekbench_{major}") or {}).get("linux") or {}).get("zip_by_arch") or {}).get(arch)
    if not entry:
        return None
    exe = direct.target_folder(entry, data_dir) / entry["exe"]
    return str(exe) if isfile(str(exe)) else None


def program_path(platform: Optional[str] = None, env=None, isfile=os.path.isfile, which=shutil.which,
                 home: Optional[str] = None, major: int = MAJOR) -> Optional[str]:
    """geekbench7(.exe): Primate Labs' Windows installer puts it in Program Files\\Geekbench 7; the Linux download is
    a folder Geekbench-7.x.y-Linux(Arm) unpacked anywhere (the PATH, the home folder or /opt). Geekbench 6 the same
    with 6."""
    platform = platform or sys.platform
    env = os.environ if env is None else env
    if platform == "win32":
        for base in (env.get("ProgramFiles"), env.get("ProgramW6432"), env.get("ProgramFiles(x86)")):
            if base:
                exe = ntpath.join(base, f"Geekbench {major}", f"geekbench{major}.exe")
                if isfile(exe):
                    return exe
        return None
    found = which(f"geekbench{major}")
    if found:
        return found
    installed = installed_path(major, isfile)          # unpacked by the Install button (data/installers.py)
    if installed:
        return installed
    for root in (home or os.path.expanduser("~"), "/opt"):
        try:
            names = sorted(os.listdir(root), reverse=True)
        except OSError:
            continue
        for name in names:
            if name.startswith(f"Geekbench-{major}"):
                exe = os.path.join(root, name, f"geekbench{major}")
                if isfile(exe):
                    return exe
    return None


def parse_gpu_list(text: str) -> dict:
    """{"CUDA": [(platform, device, name)], "OpenCL": [...], ...} from --gpu-list."""
    out, api = {}, None
    for line in text.splitlines():
        stripped = line.strip()
        if stripped in ("CUDA", "OpenCL", "Vulkan", "Metal"):
            api = stripped
            out.setdefault(api, [])
            continue
        m = ROW.match(stripped)
        if m and api:
            out[api].append((int(m.group(1)), int(m.group(2)), m.group(3)))
    return out


def pick_device(devices: List[tuple], preferred: Optional[str]) -> Optional[tuple]:
    """The row of the preferred GPU (its name), else the first row (Geekbench's default); None for an empty table."""
    if not devices:
        return None
    if preferred:
        for row in devices:
            if row[2].strip().lower() == preferred.strip().lower():
                return row
    return devices[0]


def opened_another(text: str, row: tuple, rows: List[tuple]) -> str:
    """The name of the other listed card this run opened instead of `row`'s; "" when it is the right one, not printed
    yet, or a name the list does not have (OpenCL calls the AMD card "gfx1035", the list "AMD Radeon(TM) Graphics")."""
    names = DEVICE.findall(text)
    same = lambda a, b: a.strip().lower() == b.strip().lower()
    return names[-1] if names and not same(names[-1], row[2]) and any(same(names[-1], r[2]) for r in rows) else ""


def biggest_gpu_name() -> Optional[str]:
    """The name of the GPU with the most dedicated memory (Windows, DXGI), or None."""
    if sys.platform != "win32":
        return None
    try:
        from app.telemetry.gpu_memory import MICROSOFT_VENDOR, dxgi_adapters
        adapters = [a for a in dxgi_adapters() if a.vendor_id != MICROSOFT_VENDOR]
    except Exception:
        return None
    return max(adapters, key=lambda a: a.dedicated_total).name if adapters else None


ICD_DIRS = ("/etc/OpenCL/vendors", "/usr/share/OpenCL/vendors")
# v3d: the Raspberry Pi's (owner's Pi 5, 2026-12-23: "lists no OpenCL device"; with it, "V3D 7.1.10.2")
RUSTICL_DRIVERS = "radeonsi,iris,nouveau,panfrost,asahi,freedreno,v3d"


def opencl_driver_present(dirs=ICD_DIRS) -> bool:
    """An OpenCL driver registered with the ICD loader (any vendor's .icd file)."""
    return any(Path(d).is_dir() and any(Path(d).glob("*.icd")) for d in dirs)


def _family() -> Optional[str]:
    from app.install.plans import this_host
    return this_host().family


def opencl_env(env=None) -> dict:
    """Linux: the environment with Rusticl turned on for the usual GPU drivers, unless the owner set it already."""
    env = dict(os.environ if env is None else env)
    env.setdefault("RUSTICL_ENABLE", RUSTICL_DRIVERS)
    return env


def opencl_ready() -> bool:
    """An OpenCL driver the tests can use here: on an AMD card ROCm does not support, only Rusticl counts."""
    return opencl.ready()


def _boxed() -> bool:
    from app.install import distrobox
    return _family() == "fedora" and distrobox.immutable()


def opencl_install_text(present=opencl_ready, family=_family, boxed=_boxed, packages=opencl.packages) -> str:
    """What the Install button does after unpacking Geekbench on Linux (shown before the owner says Yes)."""
    if present():
        return "An OpenCL driver is already installed."
    package = " and ".join(packages(family()))
    if package and boxed():
        return (f"Its OpenCL test needs Mesa's OpenCL (Rusticl): the app installs {package} in its distrobox "
                "(no password, nothing changed on the system) and runs the OpenCL test there.")
    if package:
        return (f"Its OpenCL test needs an OpenCL driver: the app installs {package} with your "
                "distribution's package manager, and the system asks for your password once.")
    return "Its OpenCL test needs an OpenCL driver, which the app cannot install on this distribution."


def install_opencl(progress=lambda text: None, present=opencl_ready, family=_family, commands=None,
                   run=None, packages=opencl.packages):
    """After the zip: install the OpenCL driver of this PC's card when it is not there (winget.Outcome)."""
    from app.install import winget
    if present():
        return winget.Outcome(True, "Geekbench installed; an OpenCL driver is already there.")
    names = packages(family())
    package = " and ".join(names)
    if not names:
        return winget.Outcome(False, "Geekbench was unpacked, but its OpenCL test needs an OpenCL driver, which the "
                                     "app cannot install here")
    if commands is None:
        from app.install.plans import linux_commands as commands
    if run is None:
        from app.ui.frame_capture_panel import run_commands as run
    argv, problem = commands(family(), names)
    if problem:
        return winget.Outcome(False, f"Geekbench was unpacked; {package} was not installed: {problem}")
    progress(f"Installing {package}...")
    text = run(argv)
    if text != "done":
        return winget.Outcome(False, f"Geekbench was unpacked; {package} was not installed: {text}")
    return winget.Outcome(True, f"Geekbench and {package} installed.")


def parse_scores(text: str, gpu: bool) -> Tuple[Optional[float], dict, Optional[str]]:
    """(score, metrics, why): the CPU test's score is Multi-Core (Single-Core is a metric); the GPU test's GPU Score."""
    if gpu:
        found = GPU.findall(text)
        if not found:
            return None, {}, _why(text, "GPU Score")
        score = float(found[-1])
        metrics = {"gpu_score": (score, UNIT)}
    else:
        single, multi = SINGLE.findall(text), MULTI.findall(text)
        if not multi:
            return None, {}, _why(text, "Multi-Core Score")
        score = float(multi[-1])
        metrics = {"multi_core_score": (score, UNIT)}
        if single:
            metrics["single_core_score"] = (float(single[-1]), UNIT)
    if score <= 0:
        return None, {}, f"the score {score:g} is not a result"
    return score, metrics, None


def without_vulkan(exe: str) -> bool:
    """Linux: the installed program never opens a Vulkan library. Read from the program itself, as it differs by
    version (owner's Pi 5, 2026-12-23): 7.1.0 for ARM has OpenCL and CUDA only, 6.7.1 for ARM lists the Pi's Vulkan."""
    found = set()
    try:
        for part in Path(exe).parent.glob("geekbench_*"):
            with open(part, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as data:
                found |= {name for name in (b"libOpenCL", b"libvulkan") if data.find(name) >= 0}
    except (OSError, ValueError):
        return False
    return found == {b"libOpenCL"}          # OpenCL's name seen: names can be read in this build


def _why(text: str, wanted: str) -> str:
    """Why there is no score. The "claim" link's key is never put in the note (it stays in the run folder)."""
    url = RESULT_URL.findall(text)
    if url and "Upload succeeded" in text:
        # Geekbench 6.7.1 on Linux (full run, WSL, 2026-10-21): the run finished and uploaded, but the console shows
        # only the result's link, no score lines; its page sits behind a browser check the app does not get past
        return (f"Geekbench finished and uploaded, but printed no '{wanted}' line (this version shows the score only "
                f"on its result page): {url[-1]}")
    lines = [l.strip() for l in text.splitlines() if l.strip() and not l.strip().startswith("Running ")
             and "claim?key=" not in l]
    hint = " (it needs the internet: the free version uploads every result)" if "upload" in text.lower() else ""
    return f"no '{wanted}' line in Geekbench's output{hint}" + (f"; it ended with: {lines[-1][:200]}" if lines else "")


class GeekbenchWorkload(Workload):
    benchmark_type = "cpu"
    # the runs chosen for the plan, no warm-up (owner, 2026-10-20): one run is not enough, the same PC gave 22129 then
    # 19963 (CPU) and 200121 then 235746 (Vulkan) on one day; every run is one more upload (allowed)
    no_warmup = True

    def __init__(self, test_id: str = "geekbench7_cpu", exe: Optional[str] = None,
                 finder: Optional[Callable[[], Optional[str]]] = None,
                 gpu_name: Callable[[], Optional[str]] = biggest_gpu_name, runner: Callable = subprocess.run):
        self.id = test_id
        self.major = MAJORS.get(test_id, MAJOR)
        self.title, self.options, self.expected = MODES[test_id]
        self.gpu = self.options[0] == "--gpu"
        self.benchmark_type = "gpu" if self.gpu else "cpu"
        self.timeout_seconds = 6 * 3600 if self.gpu else 1800
        self.display_name = f"Geekbench {self.major} ({self.title})"
        self.warning = warning_for(self.major)
        self.verified = True        # real scores in the results library (read 2026-12-27)
        # Geekbench 6.7.1 on Linux prints no score, even in a terminal, and its result page sits behind a browser
        # check (owner, 2026-10-21): it runs alone, once, the app opens the result's page and the owner types the
        # score there (app/ui/run_tests.py, typed_followup). The same on Windows: 6.4.0 on the Windows ARM board printed
        # only the result link too (owner, 2026-10-22). Geekbench 7.0.0 did the same there (2026-10-23), 7.1.2 prints
        # its scores (2026-12-28)
        self.typed_score = self.major == 6
        # its page shows two scores: Multi-Core is the score, Single-Core is typed beside it as a metric (owner)
        self.typed_metric = ("single_core_score", "Single-Core") if self.typed_score and not self.gpu else None
        if exe is None:
            exe = finder() if finder is not None else program_path(major=self.major)
        self.exe = exe
        self._gpu_name, self._run = gpu_name, runner
        self._rows: List[tuple] = []
        self._started: Optional[float] = None
        self._opencl_linux = self.options[1:] == ["OpenCL"] and sys.platform.startswith("linux")
        self._opencl_present = opencl_driver_present
        self._opencl_plan, self._plan = opencl.plan, None
        self._env = opencl_env() if self._opencl_linux else None

    @property
    def progress(self):
        if self._started is None:
            return None
        gone = time.monotonic() - self._started
        return min(0.97, gone / self.expected), max(0.0, self.expected - gone)

    def system_blocks(self, which=shutil.which, exists=os.path.exists) -> Optional[str]:
        """CUDA needs an NVIDIA GPU and its driver: hidden where neither is found (the Radxa Dragon Q8B's Adreno
        listed it, 2026-10-21). nvidia-smi comes with the driver on Windows and Linux; WSL has libcuda instead."""
        if self.options[1:] != ["CUDA"]:
            return None
        if which("nvidia-smi") or exists("/proc/driver/nvidia") or exists("/usr/lib/wsl/lib/libcuda.so.1"):
            return None
        return "CUDA needs an NVIDIA GPU and its driver (none found)"

    def availability(self) -> Tuple[bool, str]:
        blocked = self.system_blocks()
        if blocked:
            return False, blocked
        if not self.exe:
            return False, f"Geekbench {self.major} is not installed (geekbench{self.major} not found)"
        if (self.options[1:] == ["Vulkan"] and windows_arm() and not compat_pack.present()
                and lists_none(self.exe, "Vulkan", self._run)):
            return False, (f"the graphics driver has no Vulkan, and {compat_pack.NAME}, which brings it, is "
                           "not installed: press Install")
        if self._opencl_linux and not self._opencl_present() and not self._opencl_plan().prefix:
            package = " and ".join(opencl.packages(_family()))
            if not package:
                return False, self._opencl_plan().blocked or "it needs an OpenCL driver, which is not installed"
            return False, f"it needs an OpenCL driver, which is not installed: the Install button installs {package}"
        if self._opencl_linux:
            self._plan = self._opencl_plan()
            if self._plan.blocked:
                return False, self._plan.blocked
            self._env = {**opencl_env(), **self._plan.env}
        return True, self.exe

    def executable(self) -> Tuple[Optional[str], str]:
        return self.exe, f"Geekbench {self.major}'s folder"

    def version(self) -> Optional[str]:
        return str(self.major) + (self._plan.version_tag if self._plan else "")      # Rusticl: not ROCm's scores

    def _prefix(self) -> List[str]:
        return self._plan.prefix if self._plan else []

    def describe_command(self) -> Optional[str]:
        return " ".join([f'"{self.exe}"', *self.options]) if self.exe else None

    def _listed(self) -> List[tuple]:
        res = self._run([*self._prefix(), self.exe, "--gpu-list"], capture_output=True, text=True, timeout=120,
                        env=self._env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return parse_gpu_list(res.stdout or "").get(self.options[1], [])

    def _device(self) -> Tuple[Optional[tuple], str]:
        """(platform, device, name) for this API, or (None, why)."""
        try:
            listed = self._listed()
            if not listed and self._plan and self._plan.driver in ("intel", "rocm"):   # a card it does not cover
                other = self._opencl_plan(unseen=True)
                if not other.blocked:
                    self._plan, self._env = other, {**opencl_env(), **other.env}
                    listed = self._listed()
        except (OSError, subprocess.SubprocessError) as e:
            return None, f"--gpu-list failed: {e}"
        rows = self._rows = [r for r in listed if not software_gpu.software_renderer(r[2])]
        row = pick_device(rows, self._gpu_name())
        if row:
            return row, ""
        if listed:      # WSL, 2026-10-21: Vulkan listed only llvmpipe, and the "GPU" score was the CPU's
            return None, "Geekbench: " + software_gpu.why(software_gpu.software_renderer(listed[0][2]), self.options[1])
        if self.options[1] == "Vulkan" and without_vulkan(self.exe):
            return None, f"this build of Geekbench {self.major} has no Vulkan test in it (another version may have one)"
        if self.options[1] == "OpenCL" and windows_arm():
            return None, NO_OPENCL
        if self.options[1] == "Vulkan" and windows_arm() and compat_pack.present():
            # Radxa Dragon Q8B, 2026-12-28, one desktop session: Geekbench 7.1.2 opens Microsoft's Vulkan devices and
            # lists none of them; 6.4.0 lists them
            return None, (f"Geekbench {self.major} does not list the card through Microsoft's Vulkan (over Direct3D 12), "
                          "and the graphics driver has no Vulkan of its own")
        return None, f"Geekbench lists no {self.options[1]} device on this PC"

    @staticmethod
    def _stuck(out: Path, err: Path) -> Callable[[], bool]:
        """True once Geekbench wrote an OpenCL error and did not end within STEP_ERROR_WAIT, or wrote nothing new for
        PART_WAIT."""
        seen, news = [], [0, time.monotonic()]

        def check() -> bool:
            size = out.stat().st_size if out.is_file() else 0
            if size != news[0]:
                news[:] = size, time.monotonic()
            if time.monotonic() - news[1] >= PART_WAIT:
                return True
            if not seen:
                try:
                    if STEP_ERROR.search(err.read_text(encoding="utf-8", errors="replace")):
                        seen.append(time.monotonic())
                except OSError:
                    pass
            return bool(seen) and time.monotonic() - seen[0] >= STEP_ERROR_WAIT
        return check

    def run(self, ctx: RunContext) -> WorkloadResult:
        available, why = self.availability()
        if not available:
            return WorkloadResult(status="skipped", error=why)
        folder = Path(ctx.output_dir)
        folder.mkdir(parents=True, exist_ok=True)
        command, device = [self.exe, *self.options], None
        if not self.gpu:
            return self._run_once(ctx, folder, command, None)
        device, why = self._device()
        if device is None:
            return WorkloadResult(status="skipped", error=why)
        other = ""
        for number in [device, *(r for r in self._rows if r[:2] != device[:2])]:
            result = self._run_once(ctx, folder, [*command, "--gpu-platform-id", str(number[0]),
                                                  "--gpu-device-id", str(number[1])], device)
            if result is not None:
                return result
            out = folder / "stdout_geekbench.txt"
            other = opened_another(out.read_text(encoding="utf-8", errors="replace"), device, self._rows)
        return WorkloadResult(status="invalid", error=f"Geekbench opened {other}, not {device[2]}: not run on another card")

    def _run_once(self, ctx: RunContext, folder: Path, command: List[str],
                  device: Optional[tuple]) -> Optional[WorkloadResult]:
        """One start of Geekbench; None when it opened another card than `device` (it is closed at once)."""
        out, err = folder / "stdout_geekbench.txt", folder / "stderr_geekbench.txt"
        stuck = self._stuck(out, err)

        def wrong_card() -> bool:
            return bool(device and out.is_file() and opened_another(
                out.read_text(encoding="utf-8", errors="replace"), device, self._rows))
        self._started = time.monotonic()
        try:
            outcome = run_process([*self._prefix(), *command], out, err, ctx.timeout_seconds or self.timeout_seconds, ctx.stop_event,
                                  cwd=str(Path(self.exe).parent), env=self._env,
                                  give_up=(lambda: wrong_card() or stuck()) if self.gpu else None)
        finally:
            self._started = None
            if self._prefix():
                opencl.stop_in_box(self._prefix(), "geekbench")     # nothing left running in the box
        common, ended = run_ended(outcome, [*self._prefix(), *command], out, err, ctx.timeout_seconds or self.timeout_seconds)
        if ended:
            return ended
        if wrong_card():
            return None
        text = out.read_text(encoding="utf-8", errors="replace")
        hang = err.read_text(encoding="utf-8", errors="replace") if err.is_file() else ""
        if any(mark in hang for mark in CARD_HANG):
            rocm = bool(self._plan and self._plan.driver == "rocm")
            if rocm:
                opencl.remember_hang()          # this card never gets ROCm's OpenCL again here
            # the test stays out of runs of several tests from now on (library/failures.py hung_here)
            on = " with ROCm's OpenCL" if rocm else ""
            return WorkloadResult(status="failed", error=f"the graphics card hung{on} (its driver reported a GPU hang)",
                                  **common)
        step = STEP_ERROR.search(hang)
        if step:
            at = RUNNING.findall(text)
            where = f" in {at[-1]}" if outcome.gave_up and at else ""
            code = "error -54, a work group size it does not allow" if step[2] == "-54" else f"error {step[2]}"
            return WorkloadResult(status="invalid", error=("the graphics driver refused" if step[2] == "-54" else
                                  "the graphics driver failed") + f" a step of Geekbench{where} ({step[1]}: {code})"
                                  + ("; Geekbench did not go on and was closed" if outcome.gave_up else ""), **common)
        if outcome.gave_up:
            at = RUNNING.findall(text)
            return WorkloadResult(status="timed_out", error="Geekbench stood still or is too slow here: no new part for "
                                  f"{PART_WAIT / 60:g} min" + (f" after {at[-1]} began" if at else ""), **common)
        broken = WORKLOAD_ERROR.findall(hang)
        if broken:
            # BC-250, Rusticl in the Fedora 45 box (2026-12-15): 3 workloads "clBuildProgram() failed: Internal
            # compilation error" and Geekbench still printed a GPU Score (3238): a score without them is no result
            return WorkloadResult(status="invalid", error=f"{len(broken)} of Geekbench's GPU workloads failed in the "
                                  f"driver ({broken[0][:120]}); the score leaves them out", **common)
        wrong = WRONG_RESULT.findall(hang + "\n" + text)
        if wrong:
            return WorkloadResult(status="invalid", error="the graphics card's result was wrong in "
                                  f"{len(set(wrong))} of Geekbench's GPU workloads (its own check); it counts as 0 in "
                                  "the score", **common)
        internal = INTERNAL_ERROR.search(hang + "\n" + text)
        if internal:
            # "No local sizes": Radxa Dragon Q8B, Microsoft's Vulkan, 2026-12-28, 2 of 2 runs (vkCreateComputePipelines -1)
            why = (" (the graphics driver does not offer the kind of memory it asks for)"
                   if "suitable memory type" in internal[1] else
                   " (the graphics driver could not run this step at any size)"
                   if "No local sizes available" in internal[1] else "")
            return WorkloadResult(status="invalid", error=f"Geekbench stopped with an internal error: {internal[1]}{why}",
                                  **common)
        platform = (PLATFORM.findall(text) or [""])[-1]
        if self._plan and self._plan.driver in ("intel", "nvidia", "rocm") and "rusticl" in platform.lower():
            return WorkloadResult(status="invalid", error=f"Geekbench ran on Mesa's OpenCL, not on "
                                  f"{opencl.NAMES[self._plan.driver]} driver", **common)
        renderer = software_gpu.software_renderer(" ".join(DEVICE.findall(text))) if self.gpu else None
        if renderer:
            return WorkloadResult(status="invalid", error="Geekbench: " + software_gpu.why(renderer, self.options[1]),
                                  **common)
        score, metrics, why = parse_scores(text, self.gpu)
        if score is None:
            return WorkloadResult(status="invalid", error=why + (f"; exit code {outcome.exit_code}"
                                                                 if outcome.exit_code else ""), **common)
        if outcome.exit_code != 0:
            return WorkloadResult(status="failed", error=f"exit code {outcome.exit_code}", **common)
        parts = [f"Geekbench {self.major}; test: {self.title}"]
        if self.gpu:
            names = DEVICE.findall(text)
            parts.append(f"Device: {names[-1] if names else device[2]}")
        else:
            single = metrics.get("single_core_score")
            parts.append(f"Single-Core Score: {single[0]:g}" if single else "Single-Core Score: not printed")
            parts.append(f"Multi-Core Score: {score:g}")
        ran = (" ".join([platform, *DRIVER_VERSION.findall(text)[-1:]]) if platform else   # read from the run itself
               opencl.NAMES.get(self._plan.driver) if self._plan else None)
        if ran:
            chosen = f" ({self._plan.why})" if self._plan and self._plan.why else ""
            parts.append(f"OpenCL driver: {ran}{chosen}")
        if self.options[1:] == ["Vulkan"] and windows_arm() and compat_pack.present():
            parts.append(f"{compat_pack.NAME} is on this PC: Vulkan may run through Direct3D 12")
        url = RESULT_URL.findall(text)
        parts.append(f"Result online: {url[-1]}" if url else "Result online: no link printed")
        parts.append("uploaded to the Geekbench Browser (the free version always uploads; allowed by the owner)")
        return WorkloadResult(status="completed", score=score, unit=UNIT, metrics=metrics, note="; ".join(parts),
                              **common)


def geekbench_workloads() -> list:
    return [GeekbenchWorkload(t) for t in MODES]
