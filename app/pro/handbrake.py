"""HandBrake video encoding as Workloads: one standard clip encoded with two of HandBrake's own presets (H.264 x264
and H.265 x265, 1080p30), on the CPU. The score is HandBrake's own average encoding speed in frames per second.

What is downloaded, all by the same Install button (data/installers.py), after the owner saw it:
- the clip: Big Buck Bunny "sunflower" 1080p 30 fps (bbb_sunflower_1080p_30fps_normal.mp4, 10:34 min, H.264;
  Blender Foundation, CC BY 3.0) from Blender's own server, download.blender.org/demo/movies/BBB/. Blender
  publishes no checksum: size and SHA-256 were read from a download here on 2026-10-19 and pinned. Phoronix Test
  Suite's video encoding tests use the same file.
- HandBrakeCLI (GPL, handbrake.fr): on Windows the zip from HandBrake's own GitHub release (x64 and ARM64; size and
  SHA-256 as GitHub lists them, checked on a download here), on Linux the distribution's package through pkexec
  (Debian/Ubuntu and Arch have one). Fedora and openSUSE have it only in third-party repositories, which the app does
  not add: there it is HandBrake's own Flatpak from Flathub (fr.handbrake.ghb, which carries HandBrakeCLI), installed
  as root through pkexec and run with "flatpak run --command=HandBrakeCLI" (owner, 2026-10-22: on Fedora the clip
  came but HandBrakeCLI never did). The Linux version can differ from Windows' (the run notes it). Since 2026-11-19
  (owner) Linux x86-64 on every distribution gets HandBrake per user with no password; ARM keeps the ways above.
  Since 2026-12-16 (owner: the latest HandBrake, updates add support for new hardware) that is HandBrake's Flathub
  Flatpak, not its pinned GitHub file, so system updates keep it current; and its runtime is installed for the user
  too. On the BC-250 a per-user HandBrake had borrowed the system's GNOME 49 runtime, and Bazzite's update (which
  removes unused runtimes as root, blind to per-user apps) took it away: every encode failed with "runtime ... not
  installed". A missing runtime now makes HandBrake not installed (Install puts it back) instead of failed runs.

Command (HandBrakeCLI --help): HandBrakeCLI -i <clip> -o <run folder>/<file> --preset "<preset>". At the end
HandBrake prints "average encoding speed for job is <fps> fps" (its libhb work loop): that is the score, higher is
faster. The encoded file is the app's own and is deleted after its size is noted (a full encode is hundreds of MB).
Not checked on a real run here yet, so the tests are not marked verified. Nothing is uploaded.
"""

import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Callable, Optional, Tuple

from app.automation.process import run_process
from app.automation.workload import RunContext, Workload, WorkloadResult

# test id: (title, HandBrake preset, output file)
MODES = {
    "handbrake_x264_1080p": ("H.264 (x264), 1080p", "Fast 1080p30", "encode_x264.mp4"),
    "handbrake_x265_1080p": ("H.265 (x265), 1080p", "H.265 MKV 1080p30", "encode_x265.mkv"),
}
UNIT = "FPS"
SPEED = re.compile(r"average encoding speed for job is\s+([0-9]+(?:\.[0-9]+)?)\s*fps", re.I)
VERSION = re.compile(r"\bHandBrake\s+(\d+\.\d+\.\d+)")
CLIP = "Big Buck Bunny 1080p 30 fps (10:34)"
FLATPAK_ID = "fr.handbrake.ghb"
# where a system / per-user Flatpak puts the app's files; HandBrakeCLI is in its bin folder
FLATPAK_ROOTS = (Path("/var/lib/flatpak"), Path.home() / ".local/share/flatpak")


def _os_key() -> str:
    return "windows" if sys.platform == "win32" else "linux" if sys.platform.startswith("linux") else sys.platform


def clip_plan() -> Optional[dict]:
    from app.install.plans import plan_for
    plan = plan_for("handbrake_x264_1080p")
    return plan if plan and plan.get("kind") == "zip" else None


def clip_path(data_dir: Optional[Path] = None) -> Optional[Path]:
    from app.install import direct
    plan = clip_plan()
    if not plan:
        return None
    path = direct.target_folder(plan, data_dir) / plan["exe"]
    return path if path.is_file() else None


FLATHUB_REPO = "https://dl.flathub.org/repo/flathub.flatpakrepo"


def user_flathub(arch: Optional[str] = None) -> bool:
    """Linux: HandBrake from Flathub for this user (x86-64 only: Flathub has no ARM HandBrake; ARM keeps the
    package / system Flathub)."""
    if _os_key() != "linux":
        return False
    if arch is None:
        from app.frames.provision import native_arch
        arch = native_arch()
    return arch == "x64"


def flatpak_runtime(roots=FLATPAK_ROOTS) -> Tuple[Optional[str], bool]:
    """(the installed HandBrake Flatpak's runtime, e.g. "org.gnome.Platform/x86_64/49", whether it is installed),
    read from Flatpak's own files (nothing is run). (None, True) when there is no HandBrake Flatpak."""
    for root in roots:
        meta = Path(root) / "app" / FLATPAK_ID / "current" / "active" / "metadata"
        try:
            found = re.search(r"^runtime=(\S+)", meta.read_text(encoding="utf-8", errors="replace"), re.M)
        except OSError:
            continue
        if not found:
            return None, True
        runtime = found.group(1)
        return runtime, any((Path(r) / "runtime" / runtime / "active").is_dir() for r in roots)
    return None, True


def user_commands(flatpak: str) -> list:
    """Per user, no password: Flathub, then HandBrake from it (--reinstall: also replaces an earlier copy from
    HandBrake's own file, which updates never reach)."""
    return [[flatpak, "remote-add", "--user", "--if-not-exists", "flathub", FLATHUB_REPO],
            [flatpak, "install", "--user", "-y", "--noninteractive", "--reinstall", "flathub", FLATPAK_ID]]


def runtime_commands(flatpak: str, runtime: str) -> list:
    """HandBrake's runtime for this user too: a system copy can be removed by a system update that does not see
    per-user apps (BC-250, 2026-12-16)."""
    return [[flatpak, "install", "--user", "-y", "--noninteractive", "flathub", "runtime/" + runtime]]


def _install_user(progress, run, which):
    from app.install import winget
    flatpak = which("flatpak")
    if not flatpak:
        return winget.Outcome(False, "The test clip was downloaded; HandBrake was not installed: flatpak is not "
                                     "installed (install the flatpak package, then press Install again).")
    progress("Installing HandBrake from Flathub for this user...")
    text = run(user_commands(flatpak))
    if text != "done":
        return winget.Outcome(False, f"The test clip was downloaded; HandBrake's Flatpak was not installed: {text}")
    runtime = flatpak_runtime()[0]
    if not runtime:
        return winget.Outcome(False, "The test clip was downloaded and HandBrake installed, but its runtime could "
                                     "not be read: press Install again.")
    progress(f"Installing HandBrake's runtime ({runtime}) for this user...")
    text = run(runtime_commands(flatpak, runtime))
    if text != "done":
        return winget.Outcome(False, f"The test clip was downloaded; HandBrake's runtime was not installed: {text}")
    return winget.Outcome(True, "The test clip and HandBrake (Flathub, this user) are ready.")


def cli_plan(arch: Optional[str] = None) -> Optional[dict]:
    """Windows: HandBrake's CLI zip for this architecture."""
    from data.installers import HANDBRAKE_CLI
    if _os_key() != "windows":
        return None
    if arch is None:
        from app.frames.provision import native_arch
        arch = native_arch()
    return HANDBRAKE_CLI["windows"].get(arch)


def flatpak_cli(roots=FLATPAK_ROOTS) -> Optional[Path]:
    """HandBrakeCLI inside an installed HandBrake Flatpak (never run here: only the file is looked for)."""
    for root in roots:
        exe = Path(root) / "app" / FLATPAK_ID / "current" / "active" / "files" / "bin" / "HandBrakeCLI"
        if exe.is_file():
            return exe if flatpak_runtime(roots)[1] else None     # without its runtime it cannot start
    return None


def is_flatpak(cli) -> bool:
    return f"/app/{FLATPAK_ID}/" in Path(cli).as_posix()


def cli_path(data_dir: Optional[Path] = None, which: Callable = shutil.which,
             flatpak: Callable = flatpak_cli) -> Optional[Path]:
    """Windows: the CLI in the app's tools folder. Linux: HandBrakeCLI from the distribution's package, else from
    HandBrake's Flatpak."""
    if _os_key() == "linux":
        found = which("HandBrakeCLI")
        return Path(found) if found else flatpak()
    plan = cli_plan()
    if not plan:
        return None
    from app.install import direct
    exe = direct.target_folder(plan, data_dir) / plan["exe"]
    return exe if exe.is_file() else None


def cli_install_text() -> str:
    """What the Install button does after the clip (shown before the owner says Yes)."""
    if cli_path():
        return "HandBrakeCLI is already installed."
    if _os_key() == "windows":
        from app.install import direct
        from app.install.winget import size_text
        plan = cli_plan()
        if not plan:
            return "HandBrake publishes no HandBrakeCLI for this processor."
        return (f"Then HandBrakeCLI {plan['version']} from HandBrake's own GitHub release: {plan['url']} "
                f"({size_text(plan['size'])}, {direct.checksum_text(plan)}), extracted to "
                f"{direct.target_folder(plan)}.")
    if user_flathub():
        return (f"Then HandBrake's own Flatpak from Flathub ({FLATPAK_ID}, its latest version, it carries "
                "HandBrakeCLI) and its runtime, both for this user with no password (Flathub is added for this user)."
                + ("" if shutil.which("flatpak") else " flatpak itself is installed first (your password, once)."))
    from app.install.plans import this_host
    from data.installers import HANDBRAKE_CLI
    package = HANDBRAKE_CLI["linux"].get(this_host().family or "")
    if package:
        return (f"Then the {package} package with your distribution's package manager; the system asks for your "
                "password (pkexec).")
    if shutil.which("flatpak"):
        return (f"Then HandBrake's own Flatpak from Flathub ({FLATPAK_ID}, about 45 MB, it carries HandBrakeCLI): "
                "the system asks for your password (pkexec).")
    return ("HandBrakeCLI is not in this distribution's own repositories: install it yourself (HandBrake's site "
            "lists the ways), then press 'I installed something: check again'.")


def flatpak_commands(which: Callable = shutil.which) -> Tuple[list, Optional[str]]:
    """([argv], None) or ([], why not): HandBrake's Flatpak from the system's Flathub remote, as root (pkexec)."""
    flatpak = which("flatpak")
    if not flatpak:
        return [], "flatpak is not installed"
    from app.install.linux_admin import admin_prefix
    root, why = admin_prefix(which)
    if why:
        return [], why
    return [root + [flatpak, "install", "-y", "--noninteractive", "flathub", FLATPAK_ID]], None


def _install_flatpak(progress, run, which):
    from app.install import winget
    argv, problem = flatpak_commands(which)
    if problem:
        return winget.Outcome(False, "The test clip was downloaded, but HandBrakeCLI is not in this distribution's "
                                     f"own repositories and HandBrake's Flatpak could not be installed ({problem}): "
                                     "install it yourself.")
    progress("Installing HandBrake's Flatpak from Flathub (enter your password in the system prompt)...")
    text = run(argv)
    if text != "done":
        return winget.Outcome(False, f"The test clip was downloaded; HandBrake's Flatpak was not installed: {text}")
    return winget.Outcome(True, "The test clip and HandBrake (Flatpak) are ready.")


def install_cli(clip, progress=lambda text: None, commands=None, run=None, family=None, which=shutil.which):
    """After the clip: HandBrakeCLI (winget.Outcome). Windows: HandBrake's zip; Linux: the package via pkexec."""
    from app.install import winget
    if cli_path():
        return winget.Outcome(True, "The test clip and HandBrakeCLI are ready.")
    if _os_key() == "windows":
        from app.install import direct
        plan = cli_plan()
        if not plan:
            return winget.Outcome(False, "The test clip was downloaded, but HandBrake has no HandBrakeCLI for "
                                         "this processor.")
        progress(f"Downloading HandBrakeCLI {plan['version']}...")
        outcome = direct.install("HandBrakeCLI", plan)
        return winget.Outcome(outcome.ok, ("The test clip and HandBrakeCLI are ready." if outcome.ok else
                                           "The test clip was downloaded; " + outcome.message))
    if run is None:
        from app.ui.frame_capture_panel import run_commands as run
    if user_flathub():
        return _install_user(progress, run, which)
    from app.install.plans import this_host
    from data.installers import HANDBRAKE_CLI
    family = family or this_host().family or ""
    package = HANDBRAKE_CLI["linux"].get(family)
    if run is None:
        from app.ui.frame_capture_panel import run_commands as run
    if not package:
        return _install_flatpak(progress, run, which)
    if commands is None:
        from app.install.plans import linux_commands as commands
    argv, problem = commands(family, package)
    if problem:
        return winget.Outcome(False, f"The test clip was downloaded; {package} was not installed: {problem}")
    progress(f"Installing {package} (enter your password in the system prompt)...")
    text = run(argv)
    if text != "done":
        return winget.Outcome(False, f"The test clip was downloaded; {package} was not installed: {text}")
    return winget.Outcome(True, f"The test clip and {package} are ready.")


def build_command(cli: str, clip: str, output: str, preset: str) -> list:
    """The Flatpak's HandBrakeCLI runs through "flatpak run", which is let read the clip's folder and write the
    run folder."""
    args = ["-i", clip, "-o", output, "--preset", preset]
    if is_flatpak(cli):
        return (["flatpak", "run", f"--filesystem={Path(clip).parent.as_posix()}:ro",
                 f"--filesystem={Path(output).parent.as_posix()}", "--command=HandBrakeCLI", FLATPAK_ID] + args)
    return [cli] + args


def parse_speed(text: str) -> Tuple[Optional[float], Optional[str]]:
    """(fps, None) from HandBrake's last "average encoding speed for job is <fps> fps", or (None, why)."""
    found = SPEED.findall(text)
    if not found:
        lines = [l.strip() for l in text.splitlines() if l.strip()]
        return None, ("no 'average encoding speed' line in HandBrake's output"
                      + (f" (it ended with: {lines[-1][:200]})" if lines else " (it printed nothing)"))
    fps = float(found[-1])
    if fps <= 0:
        return None, f"the speed {found[-1]} fps is not a result"
    return fps, None


class HandBrakeWorkload(Workload):
    timeout_seconds = 3 * 3600      # x265 on a slow CPU: the clip has 19,000 frames

    def __init__(self, test_id: str = "handbrake_x264_1080p", cli: Optional[Path] = None, clip: Optional[Path] = None):
        self.id = test_id
        self.verified = False       # HandBrake's output has not been seen on a real run here yet
        self.title, self.preset, self.output = MODES[test_id]
        self.cli = cli if cli is not None else cli_path()
        self.clip = clip if clip is not None else clip_path()
        self.display_name = f"HandBrake ({self.title})"
        self.benchmark_type = "cpu"

    def availability(self) -> Tuple[bool, str]:
        if _os_key() not in ("windows", "linux"):
            return False, "HandBrake runs here on Windows and Linux only"
        if not self.clip:
            return False, "the test clip is not installed (Install button)"
        if not self.cli:
            runtime, there = flatpak_runtime() if _os_key() == "linux" else (None, True)
            if not there:
                return False, f"HandBrake's runtime {runtime} is missing (a system update can remove it): Install puts it back"
            return False, "HandBrakeCLI is not installed (Install button)"
        return True, str(self.cli)

    def executable(self) -> Tuple[Optional[str], str]:
        where = ("the app's tools folder" if _os_key() == "windows" else
                 "HandBrake's Flatpak (Flathub)" if self.cli and is_flatpak(self.cli) else "the distribution's package")
        return (str(self.cli) if self.cli else None), where

    def version(self) -> Optional[str]:
        plan = cli_plan()
        return plan["version"] if plan and self.cli else None

    def describe_command(self) -> Optional[str]:
        if not (self.cli and self.clip):
            return None
        return subprocess.list2cmdline(build_command(str(self.cli), str(self.clip), "<run folder>/" + self.output,
                                                     self.preset))

    def run(self, ctx: RunContext) -> WorkloadResult:
        available, why = self.availability()
        if not available:
            return WorkloadResult(status="skipped", error=f"HandBrake: {why}")
        folder = Path(ctx.output_dir).resolve()
        folder.mkdir(parents=True, exist_ok=True)
        output = folder / self.output
        command = build_command(str(self.cli), str(self.clip), str(output), self.preset)
        out, err = folder / "stdout_handbrake.txt", folder / "stderr_handbrake.txt"
        outcome = run_process(command, out, err, ctx.timeout_seconds, ctx.stop_event, cwd=str(folder))
        common = {"command": command, "exit_code": outcome.exit_code,
                  "duration_seconds": round(outcome.duration_seconds, 3), "stdout_path": str(out),
                  "stderr_path": str(err)}
        encoded = None
        try:
            if output.is_file():
                encoded = output.stat().st_size
                output.unlink()             # the app's own encode: only its size is kept
        except OSError:
            pass
        if outcome.start_error:
            return WorkloadResult(status="failed", error=f"could not start: {outcome.start_error}", **common)
        if outcome.cancelled:
            return WorkloadResult(status="cancelled", error="stopped by user", **common)
        if outcome.timed_out:
            return WorkloadResult(status="timed_out", error=f"timeout after {ctx.timeout_seconds:g} s", **common)
        text = (err.read_text(encoding="utf-8", errors="replace") + "\n"
                + out.read_text(encoding="utf-8", errors="replace"))
        fps, why = parse_speed(text)
        if fps is None:
            return WorkloadResult(status="invalid", error=why + (f"; exit code {outcome.exit_code}"
                                                                 if outcome.exit_code else ""), **common)
        if outcome.exit_code != 0:
            return WorkloadResult(status="failed", error=f"exit code {outcome.exit_code}", **common)
        if not encoded:
            return WorkloadResult(status="invalid", error="HandBrake reported a speed but wrote no video file",
                                  **common)
        version = VERSION.search(text)
        parts = [("HandBrake", version.group(1) if version else self.version()), ("Preset", self.preset),
                 ("Clip", CLIP), ("Encoded file", f"{encoded / 1024 ** 2:.1f} MB (deleted after the run)")]
        note = "; ".join(f"{k}: {v}" for k, v in parts if v)
        return WorkloadResult(status="completed", score=round(fps, 2), unit=UNIT, metrics={}, note=note, **common)


def handbrake_workloads() -> list:
    return [HandBrakeWorkload(t) for t in MODES]
