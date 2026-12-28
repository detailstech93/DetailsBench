"""PassMark PerformanceTest 12 (Windows) as Workloads: its seven marks, each a test of its own.

Beside PerformanceTest 11 (app/pro/passmark.py), never compared with it: other tests, another scale. Version 12 installs
into version 11's folder as PerformanceTest.exe (11 is PerformanceTest64.exe). The app starts

    PerformanceTest.exe --script <script>

with a script of PassMark's second format (its help, "Scripting", read 2026-12-28): RUN <group>, EXPORT, EXIT. EXPORT
takes no file name: it writes PT_Baseline_<time>.json into Documents\\PassMark\\PerformanceTest12. Tried on the Olares One on
2026-12-28 (12.0.17696): CPU_ALL and MEM_ALL ran, the file was written and the program closed by itself in 2 min 10 s.

Its manifest asks for no rights, but the program starts itself again with "runas --elevated", so it runs through the
app's administrator helper as version 11 does: one question for a whole run of tests instead of one for each run.

The results file also holds the drives' serial numbers and the lists of running and installed programs. Only the marks,
the version and the names of the tested parts are taken from it (read_marks); the file stays where PassMark wrote it.
The free version sends its results and the PC's information to PassMark; the owner accepted that on 2026-12-28 on the
condition that every run says so first (WARNING below).
"""

import json
import os
import sys
from pathlib import Path
from typing import Optional, Tuple

from app.automation.workload import RunContext, Workload, WorkloadResult
from app.storage import disk_tools

# test id: (the mark's id in the results file, its name, the script's group, benchmark type)
MODES = {
    "passmark12_cpu_single": (265, "CPU Single Threaded Mark", "CPU_SINGLE_ALL", "cpu"),
    "passmark12_cpu": (252, "CPU Multi Threaded Mark", "CPU_ALL", "cpu"),
    "passmark12_2d": (278, "2D Web Mark", "2D_ALL", "gpu"),
    "passmark12_3d": (286, "3D Mark", "3D_ALL", "gpu"),
    "passmark12_memory": (290, "Memory Mark", "MEM_ALL", "cpu"),
    "passmark12_disk": (297, "Disk Mark", "DISK_ALL", "storage"),
    "passmark12_npu": (302, "NPU Mark", "NPU_ALL", "cpu"),         # the NPU sits in the processor
}
GROUPS = tuple(m[2] for m in MODES.values())
UNIT = "points"
EXE_NAME = "PerformanceTest.exe"
NO_NPU = "PassMark PerformanceTest 12 found no NPU"     # not one it lists: no driver for it, or none in this PC
MAX_FILE = 16 * 1024 * 1024
ALREADY_OPEN = "PassMark PerformanceTest 12 is already open: close it, then run the test again"
WARNING = ("PassMark PerformanceTest 12's free version sends the results and this PC's system information to PassMark "
           "after each run (turning that off needs a PassMark license). Windows asks once for administrator permission "
           "when the run starts; PassMark's window opens meanwhile: do not use the computer.")
DISK_WARNING = " Disk Mark writes test files to the drive."


def program_path(platform: str = sys.platform, env=os.environ) -> Optional[Path]:
    if platform != "win32":
        return None
    for root in sorted({env.get("ProgramFiles"), env.get("ProgramW6432")} - {None}):
        exe = Path(root) / "PerformanceTest" / EXE_NAME
        if exe.is_file() and (exe.parent / "BenchmarkSets").is_dir():      # a folder only version 12 has
            return exe
    return None


def script_text(group: str) -> str:
    return "\r\n".join(["#PT_SCRIPT_V2", "# written by DetailsBench for one run", f"RUN {group}", "EXPORT", "EXIT", ""])


def results_folder() -> Optional[Path]:
    from app.games.settings_file import documents_dir
    documents = documents_dir(os.environ)
    return documents / "PassMark" / "PerformanceTest12" if documents else None


def running() -> bool:
    import psutil
    return any((p.info["name"] or "").lower() == EXE_NAME.lower() for p in psutil.process_iter(["name"]))


def read_marks(path: Path) -> str:
    """The marks of PassMark's results file as a small JSON text, without the rest of the file ("" when unreadable)."""
    try:
        with open(path, "rb") as f:
            data = json.loads(f.read(MAX_FILE).decode("utf-8-sig"))
        version, results = data["Version"], data["Results"]
        system = data.get("SystemInformation") or {}
        drives = (system.get("DriveInfo") or {}).get("PhysicalInfo")

        def tested(parts, key: str) -> Optional[str]:
            index = results.get(key)
            known = isinstance(parts, list) and isinstance(index, int) and 0 <= index < len(parts)
            return parts[index].get("Model") if known else None
        return json.dumps({
            "version": f"{version['Major']}.{version['Minor']}.{version['Build']}",
            "gpu": tested(system.get("GPUInfo"), "GPUTestedIndex"), "drive": tested(drives, "DriveTestedIndex"),
            "npu": tested(system.get("NPUInfo"), "NPUTestedIndex"), "no_npu": system.get("NPUInfo") == [],
            "marks": [{"id": b["BenchmarkId"], "name": b["BenchmarkName"], "value": b["Primary"],
                       "error": b.get("Error") or ""} for b in results["Benchmarks"]]}, indent=1)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return ""


def parse_mark(mark_id: int, name: str, text: str) -> Tuple[Optional[float], Optional[str]]:
    """(the mark, None) or (None, why) from read_marks' text. A test that did not run has 0 there: never a score."""
    if not text.strip():
        return None, "PerformanceTest wrote no results file"
    marks = json.loads(text)["marks"]
    own = next((m for m in marks if m["id"] == mark_id and m["name"] == name), None)
    try:
        value = float(own["value"]) if own else 0.0
    except (TypeError, ValueError):
        value = 0.0
    if 0 < value < float("inf") and not own["error"]:
        return value, None
    if name == "NPU Mark" and json.loads(text).get("no_npu"):
        return None, NO_NPU
    errors = [f"{m['name']}: {m['error']}" for m in marks if m["error"]]
    return None, f"no {name!r} in PerformanceTest's results" + (f" ({'; '.join(errors)[:300]})" if errors else "")


def has_npu() -> Optional[bool]:
    """Has this Windows PC an NPU? None: not known (only Intel's are recognized without their driver)."""
    from app.pro.geekbench_ai import COMPUTE_CLASS, intel_npu
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            "SYSTEM\\CurrentControlSet\\Control\\Class\\" + COMPUTE_CLASS) as key:
            if any(winreg.EnumKey(key, i).isdigit() for i in range(winreg.QueryInfoKey(key)[0])):
                return True
    except (ImportError, OSError):
        pass
    intel = "GenuineIntel" in os.environ.get("PROCESSOR_IDENTIFIER", "")
    return intel_npu() if intel else None


class PassMark12Workload(Workload):
    needs_admin = True              # one UAC prompt for the whole run: app/frames/admin_helper.py

    def __init__(self, test_id: str = "passmark12_cpu", exe: Optional[Path] = None, helper=None):
        self.id = test_id
        self.mark_id, self.mark, self.group, self.benchmark_type = MODES[test_id]
        self.verified = True        # all seven read from real runs (x64 and ARM64, 2026-12-29)
        self.exe = exe if exe is not None else program_path()
        self.display_name = f"PassMark PerformanceTest 12 ({self.mark})"
        self.timeout_seconds = 900 if test_id == "passmark12_3d" else 600
        self.needs_desktop = test_id in ("passmark12_2d", "passmark12_3d")
        self.warning = WARNING + (DISK_WARNING if test_id == "passmark12_disk" else "")
        self._helper = helper

    def system_blocks(self, npu=has_npu) -> Optional[str]:
        if self.id == "passmark12_npu" and npu() is False:
            return "it needs an NPU; this PC has none"
        return None

    def availability(self) -> Tuple[bool, str]:
        if sys.platform != "win32":
            return False, "the app runs PassMark PerformanceTest 12 on Windows only"
        if not self.exe:
            return False, "PassMark PerformanceTest 12 is not installed (Install button)"
        return True, str(self.exe)

    def open_item(self) -> Optional[dict]:
        """A thing to fix before the run (the window after the rest check), or None."""
        if sys.platform != "win32" or not running():
            return None
        return {"name": "PassMark PerformanceTest 12", "value": "its window is open", "ok": False,
                "advice": "Close it, or every PassMark 12 test fails"}

    def executable(self) -> Tuple[Optional[str], str]:
        return (str(self.exe) if self.exe else None), "Program Files\\PerformanceTest"

    def version(self) -> Optional[str]:
        from app.benchmark_manager import get_pe_version
        return get_pe_version(str(self.exe)) if self.exe else None

    def describe_command(self) -> Optional[str]:
        return (f'"{self.exe}" --script <script: RUN {self.group}> (through the administrator helper)'
                if self.exe else None)

    def run(self, ctx: RunContext) -> WorkloadResult:
        from app.pro.passmark import through_helper
        available, why = self.availability()
        if not available:
            return WorkloadResult(status="skipped", error=why)
        folder = Path(ctx.output_dir).resolve()
        folder.mkdir(parents=True, exist_ok=True)
        command = [str(self.exe), "--script", f"<script: RUN {self.group}>"]
        disk, rest = self.id == "passmark12_disk", 0.0
        if disk:        # back to back, its write test fell to an eighth in 4 of 6 runs (2026-12-29)
            rest = disk_tools.rest_drive(ctx.stop_event)
            if rest is None:
                return WorkloadResult(status="cancelled", error="stopped by user")
        answer, ended = through_helper(self._helper, command, lambda helper: helper.passmark12(
            self.group, ctx.timeout_seconds, ctx.stop_event))
        if disk:
            disk_tools.disk_run_ended()
        if ended:
            return ended
        marks, text = folder / "passmark12_marks.json", str(answer.get("marks") or "")
        seen = answer.get("front") or []
        behind = sum(1 for _s, who in seen if who)
        try:
            marks.write_text(text, encoding="utf-8")
            (folder / "passmark12_window.txt").write_text(
                "".join(f"{s} s: {who + ' in front' if who else 'PassMark in front'}\n" for s, who in seen),
                encoding="utf-8")
        except OSError:
            pass
        exit_code, status = answer.get("exit_code"), answer.get("status")
        common = {"command": command, "exit_code": exit_code, "stdout_path": str(marks),
                  "duration_seconds": round(float(answer.get("duration_seconds") or 0.0), 3)}
        if status in ("start_failed", "refused"):
            return WorkloadResult(status="failed", error=str(answer.get("error") or "could not start"), **common)
        if status == "stopped":
            return WorkloadResult(status="cancelled", error="stopped by user", **common)
        if status == "timed_out":
            return WorkloadResult(status="timed_out", error=f"timeout after {ctx.timeout_seconds:g} s (a PassMark "
                                  "message waiting for an answer?)", **common)
        score, why = parse_mark(self.mark_id, self.mark, text)
        if score is None:
            return WorkloadResult(status="invalid", error=why + (f"; exit code {exit_code}" if exit_code else ""),
                                  **common)
        part = json.loads(text).get({"passmark12_3d": "gpu", "passmark12_disk": "drive",
                                     "passmark12_npu": "npu"}.get(self.id, ""))
        note = (f"PassMark PerformanceTest 12; test: {self.mark} ({self.group}); PassMark's default test length"
                + (f"; tested: {part}" if part else "")
                + (f"; its window was behind another program's in {behind} of {len(seen)} looks, one a second"
                   if behind > 2 else "")
                + (f"; {disk_tools.rest_note(rest)}" if rest >= 1 else ""))
        return WorkloadResult(status="completed", score=round(score, 1), unit=UNIT, metrics={}, note=note, **common)


def passmark12_workloads() -> list:
    return [PassMark12Workload(t) for t in MODES]
