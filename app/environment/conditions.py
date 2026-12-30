"""What the PC is doing right before a run: things that make scores lower or noisier (the "noise check" idea from
ReBench, owner 2026-10-18/19). Read only: nothing is changed, the owner decides. Never blocks a run.

- Power: on battery (psutil.sensors_battery; None on a desktop).
- Power plan: Windows "powercfg /getactivescheme" (Microsoft's documented, read-only command; it prints the active
  scheme's GUID and name). Power saver is a warning. Linux: /sys/firmware/acpi/platform_profile (kernel ACPI
  platform profile; "low-power" is a warning) and the CPU frequency governor of cpu0.
- Background CPU load: the whole CPU over one second, and the busiest programs (names only) when it is high.
- Start temperature: the hottest CPU sensor and each NVIDIA GPU, read once from the app's telemetry sources
  (LibreHardwareMonitor / psutil on Linux for the CPU, nvidia-smi for the GPU). A PC still warm from an earlier run
  boosts less at the start, so its first scores come out lower. Missing sensors are left out.
"""

import logging
import re
import statistics
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

BUSY_PERCENT = 10.0             # whole-CPU load before a run above this is called busy
SAMPLE_SECONDS = 1.0
IDLE_READS = 30                 # one-second reads of the other programs at rest; their middle is kept (owner
                                # 2026-12-02: 30 s, so a program that wakes every few seconds is seen)
# owner 2026-12-02: other programs above this share of the whole CPU at rest are shown before the run. A program
# using X % of the whole CPU takes up to X % from a test that loads every core (the OS shares the CPU's time); 2 % is
# the runs' own spread (report_set.ABOVE_RUNS), so less is not told apart from noise
REST_LIMIT = 2.0
STUCK_WMI = "WmiPrvSE.exe"
# a busy WmiPrvSE works for a program that asks it, often about each program that starts (2026-12-02: one asked 100
# times a minute, 4.1% of the CPU): who starts programs at rest is named. No program is named by the app as the
# asker (owner 2026-12-02: one PC's case must not be told to every user)
STARTS_NAMED = 0.2          # new programs a second at rest worth naming (owner's PC: 0.7-1.7 a second)


class Starts:
    """Programs that start while the PC is measured at rest, by the program that starts them. Short-lived ones
    (git, conhost) are caught by looking 20 times a second; one gone before it is named counts as unknown."""

    def __init__(self, pids=None, process=None):
        import psutil
        self.pids, self.process = pids or psutil.pids, process or psutil.Process
        self.seen = set(self.pids())
        self.by: Dict[str, int] = {}

    def scan(self) -> None:
        for pid in set(self.pids()) - self.seen:
            self.seen.add(pid)
            try:
                parent = self.process(self.process(pid).ppid()).name()
            except Exception:
                parent = "?"
            self.by[parent] = self.by.get(parent, 0) + 1

    def summary(self, seconds: float) -> dict:
        total = sum(self.by.values())
        top = max((n for n in self.by if n != "?"), key=self.by.get, default=None)
        return {"per_s": round(total / seconds, 2) if seconds else 0.0, "top": top,
                "top_per_s": round(self.by[top] / seconds, 2) if top and seconds else 0.0}
POWER_SAVER_GUID = "a1841308-3541-4fab-bc81-f71556f20b4a"      # Windows' built-in Power saver scheme
SCHEME = re.compile(r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})\s*\(([^)]*)\)")
IDLE_NAMES = {"system idle process", "idle"}
# a CPU above this before a run is called still warm: the cooling wait's limits (trust fix 3c, owner 2026-11-12: at
# 60 / 55 it showed on nearly every test, and starts up to 97 C did not lower a score on this PC)
WARM_CPU_C = 90.0
WARM_GPU_C = 80.0
# trust fix 3b (owner, 2026-11-12): before each test, wait while the PC is this hot, at most COOL_MAX_SECONDS. An
# estimate: no start temperature seen on this PC (up to 97 C) lowered a score; it is a safety net
HOT_CPU_C = WARM_CPU_C
HOT_GPU_C = WARM_GPU_C
COOL_MAX_SECONDS = 180.0
COOL_READS = 3          # at rest the CPU reads 54-58 C but single readings jump to 60-83 C: the lowest of a few
COOL_EVERY = 2.0


def _item(name: str, value: str, ok: bool, advice: str = "") -> dict:
    return {"name": name, "value": value, "ok": ok, "advice": advice}


def battery_item(read=None) -> Optional[dict]:
    on_mains = lambda b: b.power_plugged
    if read is None:
        import psutil
        from app.telemetry.sources import plugged as on_mains       # a charger under any sysfs name (2026-12-14)
        read = getattr(psutil, "sensors_battery", lambda: None)
    try:
        b = read()
    except Exception:
        return None
    if b is None:
        return None                 # no battery: a desktop
    if on_mains(b) is False:
        return _item("Power", f"on battery ({b.percent:.0f}%)", False,
                     "plug the charger in: many laptops slow down on battery")
    return _item("Power", "plugged in", True)


def idle_items(items: list, threads: Optional[int]) -> list:
    """The rows as idle power needs them. It measures the battery's drain: "on battery" is what it needs, not a thing
    to fix (owner 2026-12-27, StarLite s17: "plug the charger in", after which it could not measure).
    REST_LIMIT is about the scores of tests that load every core; idle power has no such score. Its other programs are
    held to the limit its own readings are judged by (trust.idle_limit), so that the check does not stop a PC whose
    result would be fine (TUF A15, 2026-12-30: 1.6-2.4% at rest with nothing to close, 16 threads, limit 3.1)."""
    from app.trust import idle_limit
    out = []
    for i in items:
        value = str(i.get("value"))
        if i.get("name") == "Power" and value.startswith("on battery"):
            i = {**i, "ok": True, "advice": ""}
        elif i.get("name") == "Other programs at rest" and not i.get("ok"):
            share = re.match(r"[\d.]+(?=% of the CPU)", value)
            quiet = bool(share) and float(share.group()) <= idle_limit(threads)
            i = {**i, "ok": quiet, "advice": "" if quiet else "Close the other programs: this test measures the PC at rest"}
        out.append(i)
    return out


def windows_plan_item(run=None) -> Optional[dict]:
    try:
        if run is None:
            out = subprocess.run(["powercfg", "/getactivescheme"], capture_output=True, text=True, timeout=10,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        else:
            out = run()
    except Exception:
        return None
    m = SCHEME.search(out or "")
    if not m:
        return None
    guid, name = m.group(1).lower(), m.group(2).strip()
    if guid == POWER_SAVER_GUID:
        return _item("Power plan", name, False, "Power saver lowers the CPU's speed: pick Balanced or higher")
    return _item("Power plan", name, True)


# KDE's / GNOME's power profile, asked of the system's power-profiles service (power-profiles-daemon, or Fedora's
# tuned-ppd, which has no powerprofilesctl: GEEKOM 2026-11-20). busctl prints: s "performance"
PROFILE_COMMAND = ["busctl", "get-property", "net.hadess.PowerProfiles", "/net/hadess/PowerProfiles",
                   "net.hadess.PowerProfiles", "ActiveProfile"]


def _power_profile(run=None) -> str:
    """power-saver, balanced or performance; raises when no such service answers."""
    import subprocess
    out = (run or subprocess.run)(PROFILE_COMMAND, capture_output=True, text=True, timeout=5)
    value = out.stdout.strip().removeprefix("s ").strip('"') if out.returncode == 0 else ""
    if not value:
        raise OSError("no power profile")
    return value


def linux_plan_item(read=None, profile_of=None) -> Optional[dict]:
    def default(path):
        return Path(path).read_text(encoding="utf-8").strip()
    read = read or default
    parts, ok = [], True
    try:
        # Fedora 2026-11-20 (GEEKOM, amd-pstate-epp): "governor powersave" alone said nothing; the profile decides
        profile = (profile_of or _power_profile)()
        parts.append(f"power profile {profile}")
        ok = profile != "power-saver"
    except Exception:
        pass
    try:
        profile = read("/sys/firmware/acpi/platform_profile")
        parts.append(f"platform profile {profile}")
        ok = ok and profile != "low-power"
    except Exception:
        pass
    try:
        parts.append(f"CPU energy preference {read('/sys/devices/system/cpu/cpu0/cpufreq/energy_performance_preference')}")
    except Exception:
        pass
    try:
        parts.append(f"CPU governor {read('/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor')}")
    except Exception:
        pass
    if not parts:
        return None
    return _item("Power plan", ", ".join(parts), ok,
                 "" if ok else "the power-saver profile lowers the CPU's speed: pick balanced or performance")


def load_item(sample=None) -> Optional[dict]:
    """(whole-CPU percent, [busiest program names]) from `sample`, or psutil over SAMPLE_SECONDS."""
    try:
        percent, busiest = (sample or _sample)()
    except Exception:
        return None
    value = f"{percent:.0f}% CPU in use"
    if percent <= BUSY_PERCENT:
        return _item("Background load", value, True)
    return _item("Background load", value + (f" (busiest: {', '.join(busiest)})" if busiest else ""), False,
                 "close programs that work in the background, or wait until they finish")


def _sample(seconds: float = SAMPLE_SECONDS):
    import psutil
    procs = []
    for p in psutil.process_iter(["name"]):
        try:
            p.cpu_percent(None)
            procs.append(p)
        except Exception:
            pass
    whole = psutil.cpu_percent(interval=seconds)
    loads = []
    for p in procs:
        try:
            name = p.info.get("name") or ""
            if name.lower() not in IDLE_NAMES and not name.lower().startswith("python"):
                loads.append((p.cpu_percent(None), name))
        except Exception:
            pass
    busiest = [name for load, name in sorted(loads, reverse=True)[:3] if load >= 5.0]
    return whole, busiest


def _read_temperatures() -> dict:
    from app.telemetry import sources
    out = {}
    for source in sources.default_sources():
        try:
            if source.available()[0]:
                out.update(source.read())
        except Exception:
            pass                    # a sensor that cannot be read is left out
    return {key: value for key, value in out.items() if value[0] is not None}       # None: a sleeping card's


def _hot_parts(reading: dict) -> dict:
    out = {}
    cpu = reading.get("cpu_temperature_hottest")
    if cpu:
        out["CPU"] = float(cpu[0])
    gpus = [v[0] for k, v in reading.items() if k.startswith("gpu") and k.endswith("_temperature") and v]
    if gpus:
        out["GPU"] = float(max(gpus))
    return out


def cool_down(stop, say: Callable[[str], object] = lambda text: None, read=None, clock=time.monotonic,
              into: Optional[dict] = None) -> str:
    """Before a test: while the CPU is above HOT_CPU_C or the GPU above HOT_GPU_C, wait (at most COOL_MAX_SECONDS),
    saying so through say. stop: an Event (wait/is_set; the Stop and Skip buttons end the wait). Nothing is changed
    in Windows. Returns what happened, "" when there was no wait (no reading: no wait); into: a timed_check() dict,
    whose items get a "Cooling wait" row for the report."""
    read = read or _read_temperatures

    def lowest(first: dict) -> Optional[dict]:
        low = dict(first)
        for _ in range(COOL_READS - 1):
            if stop.wait(COOL_EVERY):
                return None
            try:
                now = _hot_parts(read())
            except Exception:
                now = {}
            low = {k: min(v, now.get(k, v)) for k, v in low.items()}
        return low

    def hot(temps: dict) -> dict:
        return {k: v for k, v in temps.items() if v > (HOT_CPU_C if k == "CPU" else HOT_GPU_C)}

    try:
        temps = _hot_parts(read())
    except Exception:
        return ""
    if not hot(temps):              # one reading under the limits is enough: a jump only reads hotter
        return ""
    start, began = clock(), None
    while True:
        temps = lowest(temps)
        if temps is None:
            return ""               # stopped or skipped
        began = began or temps
        waited = clock() - start
        if not hot(temps) and waited < COOL_EVERY * COOL_READS + 1:
            if into is not None:    # 2026-11-12: the report said 98 C and "waits" with no wait shown
                into.setdefault("items", []).append(_item("Cooling wait", "not needed: the lowest of "
                    f"{COOL_READS} readings was " + ", ".join(f"{k} {v:.0f} C" for k, v in temps.items()), True))
            return ""               # it was one hot reading, not a hot PC
        shown = ", ".join(f"{k} {v:.0f} C" for k, v in temps.items())
        if not hot(temps) or waited >= COOL_MAX_SECONDS:
            from app.report_set import duration_text
            cooled = not hot(temps)
            text = (f"waited {duration_text(waited)} for the PC to cool: "
                    + ", ".join(f"{k} {began[k]:.0f} -> {v:.0f} C" for k, v in temps.items() if k in began)
                    + ("" if cooled else f"; still above {HOT_CPU_C:g} C CPU / {HOT_GPU_C:g} C GPU, went on"))
            say(text[0].upper() + text[1:])
            if into is not None:
                into.setdefault("items", []).append(_item("Cooling wait", text, cooled,
                                                          "the PC was still hot when the test started"))
            return text
        say(f"Cooling: {shown}, waiting until under {HOT_CPU_C:g} C CPU / {HOT_GPU_C:g} C GPU "
            f"({COOL_MAX_SECONDS - waited:.0f} s left at most)")
        try:
            temps = _hot_parts(read())
        except Exception:
            temps = {}
        if not temps:
            return ""


def temperature_item(read=None) -> Optional[dict]:
    """From a telemetry reading {key: (value, unit)}: cpu_temperature_hottest and gpu<N>_temperature."""
    try:
        reading = (read or _read_temperatures)()
    except Exception:
        return None
    parts, warm = [], []
    cpu = reading.get("cpu_temperature_hottest")
    if cpu:
        parts.append(f"CPU {cpu[0]:.0f} C")
        if cpu[0] > WARM_CPU_C:
            warm.append("CPU")
    for key in sorted(k for k in reading if k.startswith("gpu") and k.endswith("_temperature")):
        value = reading[key][0]
        label = "GPU" if key == "gpu0_temperature" and "gpu1_temperature" not in reading else \
            f"GPU {key[3:-len('_temperature')]}"
        parts.append(f"{label} {value:.0f} C")
        if value > WARM_GPU_C:
            warm.append(label)
    if not parts:
        return None
    if warm:
        return _item("Start temperature", ", ".join(parts), False,
                     f"{' and '.join(warm)} read warm (above {WARM_CPU_C:g} C CPU / {WARM_GPU_C:g} C GPU) once: before each test "
                     f"the app reads it {COOL_READS} times and waits, at most {COOL_MAX_SECONDS / 60:g} minutes, "
                     "while the lowest is still above (one reading can jump 25 C)")
    return _item("Start temperature", ", ".join(parts), True)


def kwin_allowed(rc: Path) -> List[str]:
    """The programs KDE lets send keys and clicks without asking ('Always allow': kwinrc [Xwayland]
    XwaylandEisNoPromptApps, comma separated; Fedora 2026-11-20 had "XwaylandEisNoPromptApps=python")."""
    try:
        lines = rc.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    section = ""
    for line in lines:
        line = line.strip()
        if line.startswith("["):
            section = line
        elif section == "[Xwayland]" and line.startswith("XwaylandEisNoPromptApps="):
            return [x.strip() for x in line.split("=", 1)[1].split(",") if x.strip()]
    return []


def _ask_input() -> None:
    """One XTest call that moves nothing: KDE asks its question on a program's first one."""
    from app.simulation.x11_desktop import X11Desktop
    desktop = X11Desktop.open()
    if desktop is not None:
        desktop.mouse_move(0, 0)


def kde_input_state(env=None, rc: Optional[Path] = None, name: Optional[str] = None) -> Optional[Tuple[str, bool]]:
    """(the app's program name, always allowed?) on KDE Wayland; None elsewhere. Read only (kwinrc)."""
    import os
    env = os.environ if env is None else env
    from app.simulation.x11_desktop import is_wayland
    if "KDE" not in (env.get("XDG_CURRENT_DESKTOP") or "").upper() or not is_wayland(env):
        return None
    if rc is None:
        rc = Path(env.get("XDG_CONFIG_HOME") or Path(env.get("HOME") or Path.home()) / ".config") / "kwinrc"
    if name is None:
        import psutil
        name = psutil.Process().name()
    return name, name in kwin_allowed(rc)


def kde_input_item(env=None, rc: Optional[Path] = None, name: Optional[str] = None, ask=_ask_input) -> Optional[dict]:
    """KDE on Wayland asks once whether the app may send keys and clicks ("python is asking to control input
    devices"). Asked mid run, the game waits for someone at the PC (Fedora 2026-11-19); so it is asked here, at the
    run's question, while the owner is there."""
    found = kde_input_state(env, rc, name)
    if found is None:
        return None
    name, allowed = found
    if allowed:
        return _item("KDE input permission", f"{name} is always allowed", True)
    try:
        ask()
    except Exception:
        pass
    return _item("KDE input permission", f"{name} is not always allowed yet", False,
                 f"KDE asks now whether {name} may control input devices: tick 'Always allow' and press Allow before "
                 "you start; asked during a game it would wait for someone at the PC")


BC250_DEVICE = "0x13fe"           # AMD BC-250 (Cyan Skillfish) graphics, PCI 1002:13fe
BC250_SERVICES = ("cyan-skillfish-governor-smu", "cyan-skillfish-governor", "oberon-governor")


def governor_method(service: str, etc: str = "/etc") -> Optional[str]:
    """How the governor reads the GPU's load (its config's `method`: process / busy-flag / kernel), recorded because
    it changes what the governor costs (owner 2026-12-15: "process" took a whole thread in a game); None unread."""
    try:
        for line in (Path(etc) / service / "config.toml").read_text(encoding="utf-8").splitlines():
            key, _, value = line.split("#")[0].partition("=")
            if key.strip() == "method" and value.strip():
                return value.strip().strip('"')
    except OSError:
        pass
    return None


def bc250_item(root: str = "/sys/class/drm", run=subprocess.run) -> Optional[dict]:
    """AMD BC-250 only (owner 2026-12-11): without a GPU governor its graphics stay at 1500 MHz, with one they follow
    the load up to 2000 MHz (stock limits). The governor is a community program (filippor's COPR / AUR / .deb,
    elektricm.github.io/amd-bc250-docs): the app checks it and says how, it does not install it (third-party, root,
    a reboot on Bazzite)."""
    found = False
    for dev in Path(root).glob("card*/device"):
        try:
            if (dev / "vendor").read_text().strip() == "0x1002" and (dev / "device").read_text().strip() == BC250_DEVICE:
                found = True
                break
        except OSError:
            continue
    if not found:
        return None
    for service in BC250_SERVICES:
        try:
            if run(["systemctl", "is-active", "--quiet", service], timeout=10).returncode == 0:
                method = governor_method(service)
                return _item("BC-250 GPU governor", f"{service} running"
                             + (f" (method {method})" if method else "") + ": the GPU clock follows the load", True)
        except (OSError, subprocess.SubprocessError):
            break
    return _item("BC-250 GPU governor", "not running: the graphics stay at 1500 MHz", False,
                 "graphics and game scores are lower than this board gives: install cyan-skillfish-governor-smu "
                 "(Bazzite: the filippor/bazzite COPR, rpm-ostree install, reboot, then systemctl enable --now "
                 "cyan-skillfish-governor-smu), or run as it is if you test it at 1500 MHz on purpose")


def check(platform: str = sys.platform, battery=None, plan=None, sample=None, temps=None,
          kde=kde_input_item, bc250=bc250_item) -> List[dict]:
    """The items that could be read, in order: power, power plan, background load, start temperature, KDE's input
    permission (Linux)."""
    items = [battery_item(battery),
             windows_plan_item(plan) if platform == "win32" else
             linux_plan_item(plan) if platform.startswith("linux") else None,
             load_item(sample), temperature_item(temps),
             kde() if platform.startswith("linux") else None,
             bc250() if platform.startswith("linux") else None]
    return [i for i in items if i]


def text(items: List[dict]) -> str:
    """For the run's confirmation: one line each, problems with what to do."""
    if not items:
        return ""
    lines = []
    for i in items:
        lines.append(f"  {'OK' if i['ok'] else 'CHECK'}  {i['name']}: {i['value']}"
                     + (f" -> {i['advice']}" if not i["ok"] and i["advice"] else ""))
    head = "PC right now:" if all(i["ok"] for i in items) else \
        "PC right now (scores may come out lower or uneven; you can still run):"
    return head + "\n" + "\n".join(lines)


def wait(seconds: float) -> None:
    """time.sleep, but on the app's window thread the window keeps drawing and answering (the rest check is 30 s)."""
    try:
        from PySide6.QtCore import QCoreApplication, QThread
        app = QCoreApplication.instance()
        if app is not None and QThread.currentThread() is app.thread():
            end = time.monotonic() + seconds
            while time.monotonic() < end:
                app.processEvents()
                time.sleep(0.05)
            return
    except Exception:
        pass
    time.sleep(seconds)


def other_rest(source=None, reads: int = IDLE_READS, sleep=wait,
               tick: Optional[Callable[[int], object]] = None,
               starts: Optional[Starts] = None, driver: Optional[dict] = None,
               services: Optional[dict] = None) -> Optional[Tuple[float, Dict[str, float]]]:
    """driver: filled with the drivers' middle shares at rest, {"whole": % of the CPU, "core": % of the busiest core}.
    services: filled with each system service's middle share ({"cyan-skillfish-governor-smu": 1.8}), not counted as
    another program (telemetry/other_programs.SYSTEM_SERVICES).
    The middle of one-second reads of the CPU share used by programs that are not this app (the same measure as
    each run's other programs), at rest before the run, and each program's middle (those of at least 1 %; over the
    limit at least the three biggest, owner 2026-12-29: "2.5%" named none, Claude's many small processes); None when it
    cannot be read."""
    try:
        if source is None:
            from app.telemetry.other_programs import OtherProgramsSource
            source = OtherProgramsSource()
        source.available()
        values, reads_by, whole, core, by_service = [], [], [], [], []
        for n in range(reads):
            if tick is not None:
                tick(reads - n)             # seconds left, shown while it measures (owner 2026-12-02)
            if starts is None:
                sleep(1.0)
            else:
                for _ in range(20):         # shortcut: a program that lives under 50 ms can be missed;
                    sleep(0.05)             # Windows' process-start events need administrator rights
                    starts.scan()
            reading = source.read()
            if reading.get("cpu_driver"):
                whole.append(reading["cpu_driver"][0])
                core.append(reading["cpu_driver_core"][0])
            by_service.append(dict(getattr(source, "services", None) or {}))
            value = reading.get("cpu_other")
            if value:
                values.append(value[0])
                reads_by.append(dict(getattr(source, "shares", None) or
                                     {k[len("cpu_other_"):]: v[0] for k, v in reading.items()
                                      if k.startswith("cpu_other_")}))
        if services is not None:
            for name in {n for r in by_service for n in r}:
                services[name] = round(statistics.median([r.get(name, 0.0) for r in by_service]), 1)
        if driver is not None and whole:
            driver.update(whole=round(statistics.median(whole), 2), core=round(statistics.median(core), 1))
        if not values:
            return None
        names = {n for r in reads_by for n in r}
        middles = {n: statistics.median([r.get(n, 0.0) for r in reads_by]) for n in names}
        rest = statistics.median(values)
        big = sorted(middles.items(), key=lambda x: -x[1])
        return rest, {n: round(v, 1) for i, (n, v) in enumerate(big)
                      if v >= 1.0 or (rest > REST_LIMIT and i < 3 and v >= 0.1)}
    except Exception:
        return None


DRIVER_LIMIT = 1.0         # % of the whole CPU in drivers: a third of CV_LIMIT_PERCENT, half of REST_LIMIT (2026-12-03)
DRIVER_CORE_LIMIT = 10.0   # % of the busiest core: a one-thread test there loses about that share (= BUSY_LIMIT)


def driver_item(driver: dict) -> dict:
    """The "Drivers at rest" row. Windows interrupts + DPCs, Linux irq + softirq, read without administrator rights on
    any CPU. Limits: our own, from the app's accuracy limits; Microsoft's 15% DPC / 50% interrupt (Performance Monitor
    troubleshooting) say a PC is faulty, far over what moves a benchmark score (vault Log 2026-12-03)."""
    ok = driver["whole"] <= DRIVER_LIMIT and driver["core"] <= DRIVER_CORE_LIMIT
    advice = "" if ok else ("Drivers keep the CPU busy at rest (a device, a network card, a sound or USB driver): "
                            "scores can be lower. Update or unplug what you can and run again.")
    return _item("Drivers at rest", f"{driver['whole']:.2f}% of the CPU, busiest core {driver['core']:.1f}%",
                 ok, advice)


# plan 3.1 (owner 2026-12-08): the power the PC uses at rest, read in the same seconds as the rest check, recorded only
POWER_PARTS = (("plug_power", "whole PC"), ("battery_power", "battery"), ("cpu_package_power", "CPU"),
               ("gpu0_power", "GPU"))


def power_sources(platform: str = sys.platform) -> list:
    """The readers that give watts: the smart plug, the battery while on it, CPU package and GPU power."""
    from app.telemetry import sources as ts
    from app.telemetry.battery import BatterySource
    found = ts._plug_sources() + [BatterySource(platform)]
    if platform == "win32":
        found.append(ts.LhmSource(settings=ts._provisioned_lhm_settings))
    elif platform.startswith("linux"):
        found += [ts.RaplSource(), ts.AmdGpuSource()]
    found.append(ts.NvidiaSmiSource())
    return found


class PowerWatch:
    """Reads the power sources once a second in its own thread while the rest check measures; `stop()` gives the
    middle watts of each part read at least 3 times: {"plug_power": 18.2, "cpu_package_power": 4.1, ...}."""

    def __init__(self, sources: list, interval: float = 1.0):
        import threading
        self.sources, self.interval, self.reads = [], interval, {}
        for source in sources:
            try:
                if source.available()[0]:
                    self.sources.append(source)
            except Exception:
                pass
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="power-at-rest", daemon=True)

    def _run(self) -> None:
        while not self._stop.is_set():
            for source in self.sources:
                try:
                    reading = source.read()
                except Exception:
                    continue
                for key, _label in POWER_PARTS:
                    if key in reading and reading[key][0] is not None:
                        self.reads.setdefault(key, []).append(float(reading[key][0]))
            self._stop.wait(self.interval)

    def start(self) -> "PowerWatch":
        if self.sources:
            self._thread.start()
        return self

    def stop(self) -> Dict[str, float]:
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(timeout=5)
        return {k: round(statistics.median(v), 1) for k, v in self.reads.items() if len(v) >= 3}


def power_item(power: Dict[str, float]) -> dict:
    """The "Power at rest" row: what the PC used while it rested, recorded only (every PC uses its own)."""
    return _item("Power at rest", " · ".join(f"{label} {power[key]:.1f} W" for key, label in POWER_PARTS
                                             if key in power), True)


def service_item(services: Dict[str, float]) -> dict:
    """The "System services at rest" row: always-on parts of this PC (its GPU governor), recorded, never a problem."""
    return _item("System services at rest", ", ".join(f"{n} {v:.1f}% of the CPU" for n, v in sorted(services.items()))
                 + " (part of this PC, not another program)", True)


def rest_item(rest: float, programs: Dict[str, float], starts: Optional[dict] = None) -> dict:
    """The "Other programs at rest" row: a problem above REST_LIMIT, with the programs and what to do. A busy
    WmiPrvSE is named with who starts programs (`starts`, Starts.summary)."""
    named = ", ".join(f"{n} {v:.1f}%" for n, v in programs.items())
    value = f"{rest:.1f}% of the CPU" + (f" ({named})" if named else "")
    advice = ""
    if programs.get(STUCK_WMI, 0) >= 1.0:
        advice = f"{STUCK_WMI} is Windows' WMI host: another program keeps asking it. "
        if starts and starts.get("per_s", 0) >= STARTS_NAMED:
            advice += f"{starts['per_s']:g} programs a second started at rest" + (
                f", most by {starts['top']} ({starts['top_per_s']:g} a second)" if starts.get("top") else "") + ". "
    advice += "Close the other programs, or the scores of tests that use every core come out up to that much lower"
    return _item("Other programs at rest", value, rest <= REST_LIMIT, advice)


def screen_now() -> Optional[dict]:
    """The main screen as the run starts: its size in pixels (not scaled), refresh rate and name, from the app's own
    Qt window system (owner 2026-11-19: a package must say what resolution it ran at); None without a Qt app."""
    try:
        from PySide6.QtGui import QGuiApplication
        if QGuiApplication.instance() is None:
            return None
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return None
        size, ratio = screen.size(), screen.devicePixelRatio() or 1.0
        return {"width": round(size.width() * ratio), "height": round(size.height() * ratio),
                "refresh_hz": round(screen.refreshRate(), 2), "name": screen.name() or None}
    except Exception:
        return None


HEX = re.compile(r"0x([0-9a-fA-F]+)")
RAPL = "/sys/class/powercap/intel-rapl:0"


def cpu_power_limit(platform: str = sys.platform, run=None, read=None) -> Optional[dict]:
    """What caps the CPU besides the power plan (owner, 2026-11-19). Linux: the RAPL package limits (constraint 0 long,
    1 short term), readable without root unlike its energy counter. Windows: the plan's maximum processor state, AC and
    battery, from powercfg; PL1/PL2 themselves need admin rights (MSR) there and are not read. None where unknown."""
    try:
        if platform.startswith("linux"):
            read = read or (lambda p: Path(p).read_text(encoding="utf-8").strip())
            out = {}
            for i, key in ((0, "long_w"), (1, "short_w")):
                try:
                    out[key] = round(int(read(f"{RAPL}/constraint_{i}_power_limit_uw")) / 1e6, 1)
                except (OSError, ValueError):
                    pass
            return out or None
        if platform == "win32":
            text = run() if run else subprocess.run(
                ["powercfg", "/query", "SCHEME_CURRENT", "SUB_PROCESSOR", "PROCTHROTTLEMAX"], capture_output=True,
                text=True, timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
            values = [int(h, 16) for h in HEX.findall(text or "")]
            # its last two numbers are the AC and battery indexes (the GUIDs hold no 0x)
            return {"max_state_ac": values[-2], "max_state_dc": values[-1]} if len(values) >= 2 else None
    except Exception:
        return None
    return None


# programs from the graphics card's maker that can change scores (overlays, forced driver settings); names as Windows
# lists them (Intel Graphics Software, NVIDIA app's container, AMD Software)
GPU_SOFTWARE = {"intelgraphicssoftware": "Intel Graphics Software", "igcc": "Intel Graphics Command Center",
                "nvcontainer": "NVIDIA app / control panel", "nvidia app": "NVIDIA app", "nvidia overlay": "NVIDIA overlay",
                "radeonsoftware": "AMD Software", "amdrsserv": "AMD Software", "amdow": "AMD Software overlay"}


def _reg(root_name: str, path: str, name: str):
    import winreg
    try:
        with winreg.OpenKey(getattr(winreg, root_name), path) as key:
            return winreg.QueryValueEx(key, name)[0]
    except OSError:
        return None


def _memory_integrity() -> Optional[bool]:
    """Running, not only set: NtQuerySystemInformation(SystemCodeIntegrityInformation), HVCI_KMCI_ENABLED 0x400."""
    import ctypes

    class Info(ctypes.Structure):
        _fields_ = [("Length", ctypes.c_ulong), ("Options", ctypes.c_ulong)]
    info = Info(8, 0)
    if ctypes.WinDLL("ntdll").NtQuerySystemInformation(103, ctypes.byref(info), 8, None) != 0:
        return None
    return bool(info.Options & 0x400)


def windows_features(platform: str = sys.platform, reg=_reg, integrity=_memory_integrity, names=None) -> Optional[dict]:
    """Windows settings that change scores, read only, no admin (owner's plan, phase 2, 2026-12-03): Game Mode
    (missing = on, Windows' default), hardware-accelerated GPU scheduling as set (HwSchMode 2 on, 1 off; it takes
    effect after a restart; missing = the driver's default), memory integrity (VBS) running, and the graphics makers'
    programs running. Linux: Feral GameMode running. None where nothing could be read."""
    try:
        if names is None:
            import psutil
            names = {(p.info.get("name") or "").lower() for p in psutil.process_iter(["name"])}
        running = sorted({label for n in names for key, label in GPU_SOFTWARE.items() if n.startswith(key)})
        if platform.startswith("linux"):
            return {"gamemode_running": any(n.startswith("gamemoded") for n in names)}
        if platform != "win32":
            return None
        game = reg("HKEY_CURRENT_USER", r"Software\Microsoft\GameBar", "AutoGameModeEnabled")
        hags = reg("HKEY_LOCAL_MACHINE", r"SYSTEM\CurrentControlSet\Control\GraphicsDrivers", "HwSchMode")
        try:
            vbs = integrity()
        except Exception:
            vbs = None
        return {"game_mode": game != 0, "gpu_scheduling": {2: True, 1: False}.get(hags),
                "memory_integrity": vbs, "gpu_software": running}
    except Exception:
        return None


def features_item(f: dict) -> dict:
    """The "Windows features" (or Linux GameMode) row: what was found, never a problem by itself; results run with
    different features are told apart when compared."""
    def word(v):
        return "unknown" if v is None else "on" if v else "off"
    if "gamemode_running" in f:
        return _item("GameMode", "running" if f["gamemode_running"] else "not running", True)
    parts = [f"Game Mode {word(f.get('game_mode'))}", f"GPU scheduling {word(f.get('gpu_scheduling'))}"
             + (" (driver default)" if f.get("gpu_scheduling") is None else ""),
             f"memory integrity {word(f.get('memory_integrity'))}"]
    soft = f.get("gpu_software") or []
    parts.append("graphics software running: " + (", ".join(soft) if soft else "none"))
    return _item("Windows features", "; ".join(parts), True)


def file_system(path: Optional[Path] = None, partitions=None) -> Optional[str]:
    """The file system of the drive a disk test writes to (the app's data folder): "NTFS", "ext4"... None if unknown."""
    try:
        if path is None:
            from app.paths import resolve_database_path
            path = Path(resolve_database_path()[0]).resolve().parent
        if partitions is None:
            import psutil
            partitions = psutil.disk_partitions(all=False)
        here = str(path).lower()
        found = [p for p in partitions if here.startswith(str(p.mountpoint).lower())]
        return max(found, key=lambda p: len(p.mountpoint)).fstype or None if found else None
    except Exception:
        return None


MESA = re.compile(r"Mesa (\d+\.\d+(?:\.\d+)?)")


# the package that holds Mesa's drivers: Fedora, openSUSE, Debian/Ubuntu, Arch
MESA_PACKAGE = (["rpm", "-q", "--qf", "%{version}", "mesa-dri-drivers"], ["rpm", "-q", "--qf", "%{version}", "Mesa-dri"],
                ["dpkg-query", "-W", "-f", "${Version}", "libgl1-mesa-dri"], ["pacman", "-Q", "mesa"])


def mesa_version(platform: str = sys.platform, run=None, maker=None) -> Optional[str]:
    """Linux graphics driver version: "Mesa 24.2.8" from glxinfo -B, else vulkaninfo --summary, else the installed
    package (Ubuntu 26.04 and Fedora 45 had neither tool: results without their Mesa, 2026-12-27; not with NVIDIA's
    own driver, where Mesa is installed but not used). None elsewhere or when it cannot be read."""
    if not platform.startswith("linux"):
        return None
    for command in (["glxinfo", "-B"], ["vulkaninfo", "--summary"]):
        try:
            text = run(command) if run else subprocess.run(command, capture_output=True, text=True,
                                                           timeout=10).stdout
        except Exception:
            continue
        m = MESA.search(text or "")
        if m:
            return m.group(1)
    if maker is None:
        from app.pro.opencl import card_maker as maker
    if maker() == "nvidia":
        return None
    for command in MESA_PACKAGE:
        try:
            text = run(command) if run else subprocess.run(command, capture_output=True, text=True, timeout=10).stdout
        except Exception:
            continue
        m = re.match(r"(?:mesa )?(?:\d+:)?(\d+\.\d+(?:\.\d+)?)", (text or "").strip())
        if m:
            return m.group(1)
    return None


def timed_check(idle=other_rest, screen=screen_now, power_limit=cpu_power_limit, fs=file_system, mesa=mesa_version,
                tick=None, features=windows_features, driver_settings=None, **kw) -> dict:
    """The items with the time they were read (stored in the session's manifest), and the other programs' CPU at rest
    as `other_cpu_idle` (app/report_set.busy_runs measures each run's other programs against it), and the screen."""
    out = {"read_at": time.strftime("%Y-%m-%d %H:%M:%S"), "items": check(**kw)}
    shown = screen()
    if shown:
        out["screen"] = shown
    for key, reader in (("cpu_power_limit", power_limit), ("data_file_system", fs), ("mesa", mesa)):
        value = reader()
        if value:
            out[key] = value
    found = features() if features else None
    if found:
        out["features"] = found
        out["items"].append(features_item(found))
    from app.environment import driver_settings as drs
    try:
        forced = (driver_settings or drs.changed)()
    except Exception:
        forced = None
    if forced:
        out["driver_settings"] = forced
        out["items"].append(drs.item(forced))
    started = None
    if idle is other_rest:                  # the real check: also who starts programs while it measures
        try:
            started = Starts()
        except Exception:
            logging.getLogger(__name__).exception("Could not watch programs starting")
    watch = None
    if idle is other_rest:                  # the real check only: tests give their own idle and read no hardware
        try:
            watch = PowerWatch(power_sources()).start()
        except Exception:
            logging.getLogger(__name__).exception("Could not read power at rest")
    seconds = time.monotonic()
    driver: dict = {}
    services: dict = {}
    if idle is other_rest:
        rest, programs = idle(tick=tick, starts=started, driver=driver, services=services), {}
    else:
        rest, programs = (idle(tick=tick) if tick else idle()), {}
    starts = started.summary(time.monotonic() - seconds) if started else None
    if isinstance(rest, tuple):
        rest, programs = rest
    if rest is not None:
        out["other_cpu_idle"] = rest
        if programs:
            out["other_cpu_idle_programs"] = programs
        if starts:
            out["process_starts_at_rest"] = starts
        out["items"].append(rest_item(rest, programs, starts))
    if services:
        out["service_cpu_idle"] = services
        out["items"].append(service_item(services))
    if driver:
        out["driver_cpu_idle"], out["driver_core_idle"] = driver["whole"], driver["core"]
        out["items"].append(driver_item(driver))
    power = watch.stop() if watch else {}
    if power:
        out["power_at_rest"] = power
        out["items"].append(power_item(power))
    return out
