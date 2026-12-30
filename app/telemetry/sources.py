"""Telemetry sources (Phase 7). Each one says honestly when it is not available.

- nvidia-smi: NVIDIA GPU temperature, SM and memory clocks, power and load (no admin rights;
  ships with the NVIDIA driver on Windows and Linux).
- LibreHardwareMonitor: CPU temperature, package power and core clocks, read from ITS OWN local
  web server (http://127.0.0.1:8085/data.json). The app can download it and turn its web server
  on with a random password (app/telemetry/lhm_provision.py); it never installs a kernel driver
  itself (LibreHardwareMonitor 0.9.5+ installs PawnIO with its own prompt; the older WinRing0 is
  flagged as vulnerable, CVE-2020-14979). For the copy this app set up, the port and the password
  are read from its settings file on every request, because that file always holds the password
  the running server expects. Only a loopback address is ever read.
- GPU memory (app/telemetry/gpu_memory.py): dedicated and shared memory in use of every GPU, any vendor,
  integrated ones too (Windows performance counters; amdgpu on Linux).
- psutil: CPU load and memory use everywhere; on Linux also CPU temperature (hwmon) and the
  live CPU clock. On Windows psutil.cpu_freq() is the static base clock, so it is not used.
- RAPL (Linux): CPU package power from the kernel's energy counters
  (/sys/class/powercap/intel-rapl:N, also used for AMD). Since kernel 5.10 only root may read
  them (CVE-2020-8694); then the source says so and the reading is absent, never 0.
- amdgpu (Linux): AMD graphics load, clock, temperature and power, no root; on an APU its chip power is the
  CPU package power. On Windows LibreHardwareMonitor gives the same AMD GPU readings.
"""

import base64
import json
import errno
import glob
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from typing import Callable, Dict, Optional, Tuple
from pathlib import Path
from urllib.parse import urlparse

from app.telemetry import gpu_sleep
from app.telemetry.gpu_memory import GpuMemorySource
from app.telemetry.lhm import parse_lhm_data, pick
from app.telemetry.nvidia_smi import parse_query_output, query_args

Reading = Dict[str, Tuple[float, str]]
_CPU_HW_PREFIXES = ("/amdcpu", "/intelcpu", "/cpu")
_LINUX_CPU_CHIPS = ("coretemp", "k10temp", "zenpower", "cpu_thermal", "cpu-thermal")


def _nvidia_smi_path() -> Optional[str]:
    found = shutil.which("nvidia-smi")
    if found:
        return found
    if sys.platform == "win32":
        candidate = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "nvidia-smi.exe")
        return candidate if os.path.isfile(candidate) else None
    return None


class NvidiaSmiSource:
    name = "nvidia-smi"

    def __init__(self, executable: Optional[str] = None, runner: Callable = subprocess.run,
                 sleeping: Optional[Callable[[], int]] = None):
        self.executable = executable if executable is not None else _nvidia_smi_path()
        # a sleeping card is left asleep: nvidia-smi would wake it at each reading (app/telemetry/gpu_sleep.py)
        self.sleeping = sleeping or (gpu_sleep.sleeping if runner is subprocess.run else lambda: 0)
        self.runner = runner

    def _query(self):
        res = self.runner([self.executable] + query_args(), capture_output=True, text=True, timeout=10,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return parse_query_output(res.stdout if res.returncode == 0 else (res.stdout or res.stderr or ""))

    def available(self) -> Tuple[bool, str]:
        if not self.executable:
            return False, "nvidia-smi not found (no NVIDIA driver)"
        asleep = self.sleeping()
        if asleep:
            return True, f"{asleep} NVIDIA GPU(s)"
        try:
            parsed = self._query()
        except Exception as e:
            return False, f"nvidia-smi failed: {e}"
        return (False, parsed.error) if parsed.error else (True, f"{len(parsed.gpus)} NVIDIA GPU(s)")

    def read(self) -> Reading:
        asleep = self.sleeping()
        if asleep:
            return {key: value for n in range(asleep) for key, value in gpu_sleep.reading(n).items()}
        parsed = self._query()
        if parsed.error:
            raise RuntimeError(parsed.error)
        out: Reading = {}
        for i, gpu in enumerate(parsed.gpus):
            n = gpu.index if gpu.index is not None else i
            for key, value, unit in (("temperature", gpu.temperature_c, "C"), ("sm_clock", gpu.sm_clock_mhz, "MHz"),
                                     ("mem_clock", gpu.mem_clock_mhz, "MHz"), ("power", gpu.power_w, "W"),
                                     ("load", gpu.utilization_pct, "%")):
                if value is not None:
                    out[f"gpu{n}_{key}"] = (value, unit)
            if gpu.power_limit_w is not None:
                out[f"gpu{n}_power_limit"] = (gpu.power_limit_w, "W")
            for key, active in (("limit_power", gpu.limit_power), ("limit_heat", gpu.limit_heat)):
                if active is not None:
                    out[f"gpu{n}_{key}"] = (1.0 if active else 0.0, "share")     # its average: share of the time
            if gpu.vram_used_mib is not None:
                out[f"gpu{n}_vram_used"] = (round(gpu.vram_used_mib / 1024, 2), "GiB")
                if gpu.vram_total_mib:
                    out[f"gpu{n}_vram_used_pct"] = (round(100 * gpu.vram_used_mib / gpu.vram_total_mib, 1), "%")
                    out[f"gpu{n}_vram_total"] = (round(gpu.vram_total_mib / 1024, 2), "GiB")
        return out


def is_loopback_url(url: str) -> bool:
    parsed = urlparse(url)
    return parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "localhost", "::1")


HEAT_LIMIT_MARGIN_C = 1
POWER_LIMIT_SHARE = 0.95            # at 95 % of its set power limit or more: held by it


def lhm_cpu_reading(sensors) -> Reading:
    """Hottest CPU temperature sensor, CPU package power, average of the per-core clocks.

    Intel's "... Distance to TjMax" sensors are typed Temperature but are a headroom, not a
    temperature (57 at idle), so they are left out of the hottest.
    """
    out: Reading = {}
    temps = [s.value for p in _CPU_HW_PREFIXES for s in pick(sensors, "Temperature", p)
             if "distance" not in s.name.lower() and "tjmax" not in s.name.lower()
             and s.value > 0]       # Ryzen 7 6800H, 2026-12-30: now and then 0 C in a loaded run, a failed read
    # Intel: a core 0-1 C from TjMax is at its heat limit and slows itself (owner 2026-12-02: what held it back)
    headroom = [s.value for p in _CPU_HW_PREFIXES for s in pick(sensors, "Temperature", p)
                if "distance to tjmax" in s.name.lower()]
    if headroom:
        out["cpu_tjmax_distance"] = (min(headroom), "C")
        out["cpu_at_heat_limit"] = (1.0 if min(headroom) <= HEAT_LIMIT_MARGIN_C else 0.0, "share")
    if temps:
        out["cpu_temperature_hottest"] = (max(temps), "C")
    power = [s.value for p in _CPU_HW_PREFIXES for s in pick(sensors, "Power", p, "package")]
    if power:
        out["cpu_package_power"] = (power[0], "W")
    clocks = [s.value for p in _CPU_HW_PREFIXES for s in pick(sensors, "Clock", p, "core")
              if "bus" not in s.name.lower() and s.value > 0]
    if clocks:
        out["cpu_core_clock_avg"] = (sum(clocks) / len(clocks), "MHz")
    return out


def drive_reading(drives) -> Reading:
    """The busiest drive's readings (owner 2026-12-02: what held a storage test back). drives: [(activity %,
    temperature C, warning C)] for every drive; the busiest is the one a storage test is on, so no drive letter has
    to be matched. At or over its warning temperature a drive slows itself (NVMe thermal throttling)."""
    known = [d for d in drives if d[0] is not None and d[1] is not None]
    if not known:
        return {}
    activity, temp, warning = max(known, key=lambda d: d[0])
    out: Reading = {"drive_activity": (activity, "%"), "drive_temperature": (temp, "C")}
    if warning:
        out["drive_warning_temperature"] = (warning, "C")
        out["drive_at_heat_limit"] = (1.0 if temp >= warning else 0.0, "share")
    return out


def lhm_drive_reading(sensors) -> Reading:
    """LibreHardwareMonitor's drives (/nvme/N, /hdd/N, /ssd/N): Composite Temperature, Warning Temperature and
    Total Activity, as read on the laptop's two NVMe drives 2026-12-02 (FORESEE warning 85 C, Kingston 74 C)."""
    drives = {}
    for s in sensors or []:
        hw = str(getattr(s, "hardware_id", "") or "")
        if not hw.startswith(("/nvme/", "/hdd/", "/ssd/")):
            continue
        d = drives.setdefault(hw, {})
        name = s.name.lower()
        if s.sensor_type == "Load" and name == "total activity":
            d["activity"] = s.value
        elif s.sensor_type == "Temperature" and name == "warning temperature":
            d["warning"] = s.value
        elif s.sensor_type == "Temperature" and "critical" not in name and "limit" not in name:
            if name == "composite temperature" or "temp" not in d:
                d["temp"] = s.value
    return drive_reading([(d.get("activity"), d.get("temp"), d.get("warning")) for d in drives.values()])


def lhm_amd_gpu_reading(sensors) -> Reading:
    """AMD graphics (integrated too) from LibreHardwareMonitor's /gpu-amd hardware: its "GPU Core" load, clock and
    temperature, and its package power (else core). The first AMD GPU only."""
    gpu = [s for s in sensors if isinstance(getattr(s, "hardware_id", None), str) and s.hardware_id.startswith("/gpu-amd")]
    if not gpu:
        return {}
    first = gpu[0].hardware_id.split("/")[:3]
    gpu = [s for s in gpu if s.hardware_id.split("/")[:3] == first]
    out: Reading = {}
    for kind, key, unit in (("Load", "load", "%"), ("Clock", "sm_clock", "MHz"), ("Temperature", "temperature", "C")):
        core = [s.value for s in pick(gpu, kind) if s.name.lower() == "gpu core"]
        if core:
            out[f"gpu0_{key}"] = (core[0], unit)
    power = [s.value for s in pick(gpu, "Power", None, "package")] or [s.value for s in pick(gpu, "Power", None, "core")]
    if power:
        out["gpu0_power"] = (power[0], "W")
    return out


class LhmDataError(RuntimeError):
    """The web server answered, but not with sensors we can read."""


class LhmAuthError(RuntimeError):
    """The web server wants a password that is not the one in the settings file we know."""


LHM_NO_CPU = "no CPU sensors"


class LhmSource:
    name = "LibreHardwareMonitor"

    def __init__(self, url: Optional[str] = None, opener: Callable = urllib.request.urlopen,
                 settings: Callable[[], dict] = dict):
        """settings() -> the LibreHardwareMonitor.config values of the copy this app set up ({} when none):
        its port is used when no url is given, and its password when authentication is on."""
        self._url = url
        self.opener = opener
        self.settings = settings
        self.gives: set = set()                 # the readings it gave when last asked (available)

    @property
    def url(self) -> str:
        if self._url is not None:
            return self._url
        from app.telemetry.lhm_files import web_port
        return f"http://127.0.0.1:{web_port(self._settings())}/data.json"

    def _settings(self) -> dict:
        try:
            return self.settings() or {}
        except Exception:
            return {}

    def _request(self, url: str):
        from app.telemetry.lhm_files import web_auth
        req = urllib.request.Request(url, headers={"User-Agent": "PC-Benchmark-Manager"})
        auth = web_auth(self._settings())
        if auth is not None:
            token = base64.b64encode(f"{auth[0]}:{auth[1]}".encode("utf-8")).decode("ascii")
            req.add_header("Authorization", f"Basic {token}")
        return req

    def _sensors(self):
        url = self.url
        if not is_loopback_url(url):
            raise ValueError(f"only a local LibreHardwareMonitor address is read, not {url}")
        try:
            with self.opener(self._request(url), timeout=3) as resp:
                body = resp.read()
        except urllib.error.HTTPError as e:
            if e.code == 401:
                raise LhmAuthError("it asks for a password that is not the one in the settings of the copy this "
                                   "app set up (another copy may be running); close it (tray icon > Exit) and the next "
                                   "run with Record telemetry starts this app's copy")
            raise
        try:
            data = json.loads(body.decode("utf-8-sig"))
        except ValueError as e:
            raise LhmDataError(f"data.json is not valid JSON: {e}")
        parsed = parse_lhm_data(data)
        if not parsed.sensors:
            raise LhmDataError(parsed.error or "no sensors")
        return parsed.sensors

    def available(self) -> Tuple[bool, str]:
        self.gives = set()
        try:
            sensors = self._sensors()
            reading = lhm_cpu_reading(sensors)
            other = {**lhm_drive_reading(sensors), **lhm_amd_gpu_reading(sensors)}
        except LhmDataError as e:
            return False, f"LibreHardwareMonitor answered at {self.url} but its data could not be read: {e}"
        except LhmAuthError as e:
            return False, f"LibreHardwareMonitor at {self.url}: {e}"
        except Exception as e:
            return False, (f"LibreHardwareMonitor web server not reachable at {self.url} ({e}); run "
                           "LibreHardwareMonitor and enable Options > Remote Web Server")
        self.gives = {*reading, *other}
        why = f"LibreHardwareMonitor shows {LHM_NO_CPU} (its driver may be missing)"
        if not self.gives:
            return False, why
        # without its driver, and on Windows on ARM, it still reads the drives (Dragon Q8B, 2026-12-28)
        return True, ", ".join(sorted(reading) + sorted(other)) + ("" if reading else f"; {why}")

    def read(self) -> Reading:
        sensors = self._sensors()
        return {**lhm_drive_reading(sensors), **lhm_amd_gpu_reading(sensors), **lhm_cpu_reading(sensors)}


# owner 2026-12-13: the power mode is a test condition like battery/charger (Laptop Mag ranks plugged in, battery at
# best performance and battery balanced apart). One number per reading, so a run's min = max says it never changed.
POWER_MODES = {1.0: "Power saving", 2.0: "Balanced", 2.5: "Balanced performance", 3.0: "Best performance"}
# Windows 11's power mode GUIDs (Microsoft, PowerGetUserConfiguredACPowerMode: fixed for the three default modes)
WINDOWS_MODES = {"961cc777-2547-4f9d-8174-7d86181b8a7a": 1.0, "00000000-0000-0000-0000-000000000000": 2.0,
                 "ded574b5-45a0-4f42-8737-46345c09c238": 3.0}
# Linux: the kernel's platform_profile names (sysfs-platform_profile ABI) and power-profiles-daemon's
LINUX_MODES = {"low-power": 1.0, "quiet": 1.0, "cool": 1.0, "power-saver": 1.0, "balanced": 2.0,
               "balanced-performance": 2.5, "performance": 3.0}


def power_mode(on_battery: bool, platform_name: str = sys.platform, windows=None, read=None,
               profile_of=None) -> Optional[float]:
    """The power mode now (POWER_MODES), None where unknown. Windows 11: the mode set for the current power source
    (documented powrprof calls, no admin). Linux: the firmware platform profile, else power-profiles-daemon."""
    try:
        if platform_name == "win32":
            if windows is None:
                import ctypes
                import uuid
                raw = (ctypes.c_ubyte * 16)()
                call = getattr(ctypes.WinDLL("powrprof"), "PowerGetUserConfiguredDCPowerMode" if on_battery
                               else "PowerGetUserConfiguredACPowerMode")       # Windows 10 has none: unknown
                if call(ctypes.byref(raw)) != 0:
                    return None
                windows = str(uuid.UUID(bytes_le=bytes(raw)))
            return WINDOWS_MODES.get(windows.lower())
        if platform_name.startswith("linux"):
            try:
                name = (read or (lambda p: Path(p).read_text(encoding="utf-8")))(
                    "/sys/firmware/acpi/platform_profile").strip()
            except OSError:
                from app.environment.conditions import _power_profile
                name = (profile_of or _power_profile)()
            return LINUX_MODES.get(name)
    except Exception:
        return None
    return None


def plugged(battery, platform_name: str = sys.platform, root: str = "/sys/class/power_supply") -> Optional[bool]:
    """Charger connected? Linux: any mains / USB supply online in sysfs, whatever its name. psutil looks only at
    "AC0" / "AC" and else trusts the battery's status, and a full battery the firmware lets run down to ~95 % on the
    charger says "Discharging" (StarLite ADP1, owner 2026-12-14: "battery" in runs while plugged in)."""
    if battery is None:
        return None
    if platform_name.startswith("linux"):
        try:
            found = []
            for d in Path(root).iterdir():
                kind = (d / "type").read_text(encoding="utf-8").strip()
                if kind == "Mains" or kind.startswith("USB"):
                    try:
                        found.append((d / "online").read_text(encoding="utf-8").strip() == "1")
                    except OSError:
                        pass
            if found:
                return any(found)
        except OSError:
            pass
    return battery.power_plugged


_NOW = {"at": None, "text": ""}
# owner 2026-12-14: battery red, charger green; Balanced blue, Best performance purple (its own color), Power saving
# amber (it slows the PC)
POWER_COLORS = {"On battery": "#dc2626", "On charger": "#16a34a", "Balanced": "#2563eb",
                "Balanced performance": "#2563eb", "Best performance": "#7c3aed", "Power saving": "#d97706",
                # Windows' Control Panel plans, the same colors (owner 2026-12-14)
                "Balanced plan": "#2563eb", "High performance plan": "#7c3aed", "Ultimate Performance plan": "#7c3aed",
                "Power saver plan": "#d97706"}


def power_parts(text: str) -> list:
    """[[part, color], ...] of a power_now() line ("" color where none is set)."""
    return [[part, POWER_COLORS.get(part, "")] for part in text.split(" · ") if part]




def power_now(psutil_module=None, mode_of=None, clock: Callable = time.monotonic, every: float = 10.0,
              plan_of: Optional[Callable] = None) -> str:
    """The power source and mode right now, shown all through a run on the PC and the phone (owner 2026-12-14):
    "On charger · Balanced"; a desktop says only its mode; "" where neither is known. Read at most every `every` s
    (Linux may ask a service)."""
    now = clock()
    if _NOW["at"] is not None and now - _NOW["at"] < every:
        return _NOW["text"]
    bits = []
    real = psutil_module is None
    try:
        if real:
            import psutil as psutil_module
        battery = psutil_module.sensors_battery()
    except Exception:
        battery = None
    on = plugged(battery) if real else (battery.power_plugged if battery is not None else None)
    if on is not None:
        bits.append("On charger" if on else "On battery")
    mode = (mode_of or power_mode)(on is False)
    if plan_of is None and real and sys.platform == "win32":
        from app.environment.conditions import windows_plan_item
        plan_of = lambda: (windows_plan_item() or {}).get("value")
    plan = plan_of() if plan_of else None
    if plan:                    # Windows: the Control Panel plan beside the mode; a non-Balanced plan locks the mode
        bits.append(plan if plan.lower().endswith("plan") else plan + " plan")     # (owner 2026-12-14)
    if mode in POWER_MODES:
        bits.append(POWER_MODES[mode])
    _NOW.update(at=now, text=" · ".join(bits))
    return _NOW["text"]


class PsutilSource:
    name = "psutil"
    MODE_EVERY = 10.0                            # seconds between power mode reads (Linux may ask a service)

    MIN_LOAD_WINDOW = 0.5                        # seconds; a shorter window is noise

    def __init__(self, psutil_module=None, platform_name: str = sys.platform, clock: Callable = time.monotonic,
                 mode_of: Optional[Callable] = None):
        # the power mode is read from the system: only with the real psutil (a stand-in one in tests reads none)
        self.mode_of = mode_of or (power_mode if psutil_module is None else (lambda *a: None))
        self.plugged_of = plugged if psutil_module is None else (lambda b, *a: b.power_plugged)
        if psutil_module is None:
            import psutil as psutil_module
        self.ps = psutil_module
        self.platform_name = platform_name
        self.clock = clock
        self._load_since: Optional[float] = None
        self._times = None
        self._mode_at: Optional[float] = None
        self._mode: Optional[float] = None

    def _cpu_busy_since_last(self) -> Optional[float]:
        """CPU load from OUR OWN cpu_times() deltas. psutil.cpu_percent(None) keeps one window for the
        whole process, so any other caller (e.g. the diagnostic snapshot) would reset it and give a 0."""
        times = self.ps.cpu_times()
        before, self._times = self._times, times
        if before is None:
            return None
        total = sum(times) - sum(before)
        if total <= 0:
            return None
        idle = times.idle - before.idle
        return max(0.0, min(100.0, 100.0 * (1.0 - idle / total)))

    def available(self) -> Tuple[bool, str]:
        self._cpu_busy_since_last()              # the first call only starts the measurement
        self._load_since = self.clock()
        return True, "CPU load and memory" + (", CPU temperature and clock" if self._linux() else "")

    def _linux(self) -> bool:
        return self.platform_name.startswith("linux")

    def read(self) -> Reading:
        mem = self.ps.virtual_memory()
        out: Reading = {"ram_used": (float(mem.percent), "%")}
        used = getattr(mem, "total", 0) - getattr(mem, "available", 0)
        if getattr(mem, "total", 0) and used >= 0:
            out["ram_used_gib"] = (round(used / 2**30, 2), "GiB")
            out["ram_total_gib"] = (round(mem.total / 2**30, 2), "GiB")
        now = self.clock()
        if self._load_since is None or now - self._load_since >= self.MIN_LOAD_WINDOW:
            load = self._cpu_busy_since_last()   # load since the previous call
            if load is not None:
                out["cpu_load"] = (round(load, 1), "%")
            self._load_since = now
        # owner 2026-12-13: battery or charger is a test condition (laptops often lower power limits on battery),
        # recorded in every reading so each run says which it had; average = share of the run on battery
        battery = getattr(self.ps, "sensors_battery", lambda: None)()
        on = self.plugged_of(battery, self.platform_name) if battery is not None else None
        if on is not None:
            out["on_battery"] = (0.0 if on else 100.0, "%")
        if self._mode_at is None or now - self._mode_at >= self.MODE_EVERY:
            self._mode_at = now
            self._mode = self.mode_of(on is False, self.platform_name)
        if self._mode is not None:
            out["power_mode"] = (self._mode, "")
        if self._linux():
            temps = []
            for chip, entries in (getattr(self.ps, "sensors_temperatures", lambda: {})() or {}).items():
                if chip in _LINUX_CPU_CHIPS:
                    temps += [e.current for e in entries if e.current is not None and e.current > 0]
            if temps:
                out["cpu_temperature_hottest"] = (float(max(temps)), "C")
            freq = self.ps.cpu_freq()
            if freq is not None and freq.current and freq.current > 0:
                out["cpu_clock_avg"] = (float(freq.current), "MHz")
        return out


def new_sampler(interval_seconds: float = 1.0):
    """A fresh, not started sampler over the default sources (one per run)."""
    from app.telemetry.sampler import TelemetrySampler
    return TelemetrySampler(default_sources(), interval_seconds)


def new_memory_sampler(interval_seconds: float = 1.0):
    """RAM and GPU memory only: an AI test records them even with Record telemetry off (owner, 2026-10-20: the
    memory is an important reading of an AI test, on a graphics card, an integrated GPU or the CPU alone)."""
    from app.telemetry.sampler import TelemetrySampler
    return TelemetrySampler([PsutilSource(), GpuMemorySource()], interval_seconds)


RAPL_ROOT = "/sys/class/powercap"


def _read_text(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        return f.read()


class RaplSource:
    """CPU package power (Linux) from the RAPL energy counters: the change in energy_uj over time."""
    name = "RAPL"

    def __init__(self, root: str = RAPL_ROOT, clock: Callable = time.monotonic,
                 listdir: Callable[[str], list] = os.listdir, read_text: Optional[Callable[[str], str]] = None,
                 use_helper: bool = True):
        self.root = root
        self.use_helper = use_helper            # the run's root reader when the counters are root-only (rapl_helper)
        self.clock = clock
        self.listdir = listdir
        self.read_text = read_text or _read_text
        self._last = None                       # (time, {zone: energy_uj})

    def _zones(self) -> list:
        """intel-rapl:N package zones (not their intel-rapl:N:M sub-zones)."""
        zones = []
        try:
            names = sorted(self.listdir(self.root))
        except OSError:
            return zones
        for entry in names:
            parts = entry.split(":")
            if len(parts) != 2 or parts[0] != "intel-rapl" or not parts[1].isdigit():
                continue
            try:
                if self.read_text(f"{self.root}/{entry}/name").strip().startswith("package"):
                    zones.append(entry)
            except OSError:
                continue
        return zones

    def _counter(self, zone: str, item: str) -> int:
        return int(self.read_text(f"{self.root}/{zone}/{item}").strip())

    def available(self) -> Tuple[bool, str]:
        zones = self._zones()
        if not zones:
            return False, f"no RAPL package energy counters under {self.root}"
        try:
            for zone in zones:
                self._counter(zone, "energy_uj")
        except PermissionError:
            from app.telemetry import rapl_helper
            helper = rapl_helper.current() if self.use_helper else None
            if helper is not None:
                self.read_text = helper.read_text   # the password given once for this run
                return self.available()
            return False, ("RAPL energy counters are readable by root only on this kernel (CVE-2020-8694 fix); "
                           "CPU package power is not recorded")
        except (OSError, ValueError) as e:
            return False, f"RAPL energy counters could not be read: {e}"
        return True, f"CPU package power ({len(zones)} package(s))"

    def read(self) -> Reading:
        now = self.clock()
        energy = {zone: self._counter(zone, "energy_uj") for zone in self._zones()}
        last, self._last = self._last, (now, energy)
        if last is None or now - last[0] <= 0 or set(last[1]) != set(energy):
            return {}                                # the first reading only starts the window
        joules = 0
        for zone, value in energy.items():
            delta = value - last[1][zone]
            if delta < 0:                            # the counter wrapped around
                try:
                    delta += self._counter(zone, "max_energy_range_uj")
                except (OSError, ValueError):
                    return {}
            joules += delta / 1e6
        out = {"cpu_package_power": (joules / (now - last[0]), "W")}
        try:                                         # the long-term limit (PL1), readable without root
            limit = sum(self._counter(zone, "constraint_0_power_limit_uw") for zone in energy) / 1e6
        except (OSError, ValueError):
            limit = 0
        if limit > 0:
            out["cpu_power_limit"] = (limit, "W")
            out["cpu_at_power_limit"] = (1.0 if out["cpu_package_power"][0] >= POWER_LIMIT_SHARE * limit else 0.0,
                                         "share")
        return out


DRM_ROOT = "/sys/class/drm"


class AmdGpuSource:
    """AMD graphics on Linux (integrated too), no root, from the amdgpu driver's files: gpu_busy_percent (load), and in
    its hwmon freq1_input (shader clock, Hz), temp1_input (edge, m°C) and power1_average or power1_input (µW).
    On an APU (gpu_metrics format 2 or later, the kernel's APU tables) that power is the whole chip's, CPU and
    graphics: it is the CPU package power, as LibreHardwareMonitor's Package on Windows (owner 2026-11-25: Linux had
    no CPU power, RAPL being root only); RaplSource, listed later, wins where it can be read. Listed before
    nvidia-smi, so an NVIDIA card is gpu0 where there is one."""
    name = "amdgpu"

    def __init__(self, root: str = DRM_ROOT, listdir: Callable[[str], list] = os.listdir,
                 read_text: Optional[Callable[[str], str]] = None, read_bytes: Optional[Callable[[str], bytes]] = None,
                 clients: Optional[Callable] = None, clock: Callable = time.monotonic,
                 pdev_of: Optional[Callable[[str], str]] = None):
        self.root = root
        self.listdir = listdir
        self.read_text = read_text or _read_text
        self.read_bytes = read_bytes or (lambda path: open(path, "rb").read(4))
        self._found: Optional[list] = None          # [(device dir, hwmon dir or None, is_apu)], read once
        # load from fdinfo where the driver refuses gpu_busy_percent (owner 2026-12-14: AMD BC-250, "Operation not
        # supported": the board was taken for no AMD graphics, so no GPU readings at all)
        self.clients, self.clock = clients, clock
        self.pdev_of = pdev_of or (lambda device: os.path.basename(os.path.realpath(device)))
        self._busy_file: dict = {}
        self._last = None

    def _apu(self, device: str) -> bool:
        try:
            head = self.read_bytes(f"{device}/gpu_metrics")
        except OSError:
            return False
        return len(head) >= 3 and head[2] >= 2       # format_revision: 1 = graphics card, 2 and 3 = APU

    def _find(self) -> list:
        if self._found is not None:
            return self._found
        self._found = []
        try:
            cards = sorted(n for n in self.listdir(self.root) if n.startswith("card") and n[4:].isdigit())
        except OSError:
            cards = []
        for card in cards:
            device = f"{self.root}/{card}/device"
            try:
                # a sleeping card: older kernels wake it for a reading, newer ones refuse it (EPERM), and the
                # processor's own graphics were then taken for the only one
                if not (gpu_sleep.device_asleep(device, self.read_text)
                        and int(self.read_text(f"{device}/vendor"), 16) == gpu_sleep.AMD):
                    self.read_text(f"{device}/gpu_busy_percent")
                self._busy_file[device] = True
            except OSError as e:
                if e.errno != errno.EOPNOTSUPP:
                    continue                         # not an amdgpu device
                self._busy_file[device] = False      # amdgpu without a load file: load from fdinfo
            try:
                hw = sorted(n for n in self.listdir(f"{device}/hwmon") if n.startswith("hwmon"))
            except OSError:
                hw = []
            self._found.append((device, f"{device}/hwmon/{hw[0]}" if hw else None,
                                not gpu_sleep.device_asleep(device, self.read_text) and self._apu(device)))
        # shortcut: one AMD GPU is read, a graphics card before an APU; read more when a report shows gpu1
        self._found.sort(key=lambda f: f[2])
        self._found = self._found[:1]
        return self._found

    def _number(self, path: str) -> Optional[float]:
        try:
            return float(self.read_text(path).strip())
        except (OSError, ValueError):
            return None

    def available(self) -> Tuple[bool, str]:
        found = self._find()
        if not found:
            return False, "no amdgpu graphics"
        if not self._busy_file.get(found[0][0], True) and self.clients is None:
            from app.telemetry import gpu_linux
            self.clients = gpu_linux.read_clients
        return True, "AMD " + ("integrated graphics; chip power as CPU package power" if found[0][2]
                               else "graphics card") + ": load, clock, temperature, power"

    def _fdinfo_load(self, device: str) -> Optional[float]:
        if self.clients is None:
            return None
        from app.telemetry import gpu_linux
        now, found = self.clock(), self.clients()
        last, self._last = self._last, (now, found)
        if last is None or now - last[0] <= 0:
            return None
        return round(gpu_linux.card_load(last[1], found, now - last[0]).get(self.pdev_of(device), 0.0), 1)

    def read(self) -> Reading:
        out: Reading = {}
        for device, hwmon, apu in self._find():
            if not apu and gpu_sleep.device_asleep(device, self.read_text):
                out.update(gpu_sleep.reading())
                continue
            load = self._number(f"{device}/gpu_busy_percent") if self._busy_file.get(device, True) else self._fdinfo_load(device)
            if load is not None:
                out["gpu0_load"] = (load, "%")
            if hwmon is None:
                continue
            clock, temp = self._number(f"{hwmon}/freq1_input"), self._number(f"{hwmon}/temp1_input")
            if clock is not None and clock > 0:
                out["gpu0_sm_clock"] = (clock / 1e6, "MHz")
            if temp is not None and 0 < temp / 1000.0 < 150:
                out["gpu0_temperature"] = (temp / 1000.0, "C")
            power = self._number(f"{hwmon}/power1_average")
            if power is None:
                power = self._number(f"{hwmon}/power1_input")
            if power is not None and power > 0:
                out["cpu_package_power" if apu else "gpu0_power"] = (power / 1e6, "W")
        return out


class IntelGpuSource:
    """Intel integrated graphics on Linux (owner 2026-12-13: glmark2 on the StarLite had no graphics readings), drivers
    i915 and xe: load from the kernel's DRM fdinfo (every client's engine time, busiest engine), clock from the
    driver's actual frequency file (no root), power from RAPL's "uncore" plane (PP1, the graphics power plane on
    Intel client chips; root-only counters through the Remote/run reader). No separate graphics temperature: it
    shares the CPU package's. Listed before amdgpu and nvidia-smi, so a graphics card is gpu0 where there is one."""
    name = "Intel graphics"
    CLOCKS = ("gt_act_freq_mhz", "device/tile0/gt0/freq0/act_freq")     # i915, xe
    # why the driver holds the clock down now (owner 2026-12-14: the StarLite's GPU stress fell to 79 % and the report
    # said "nothing held it back"): i915 gt/gt0/throttle_reason_*, xe .../freq0/throttle/reason_*; 1 = active
    THROTTLE = ("gt/gt0/throttle_reason_", "device/tile0/gt0/freq0/throttle/reason_")
    LIMITS = (("limit_power", ("pl1", "pl2", "pl4", "vr_tdc")),
              ("limit_heat", ("thermal", "prochot", "ratl", "vr_thermalert")))

    def __init__(self, root: str = DRM_ROOT, rapl_root: str = RAPL_ROOT, clock: Callable = time.monotonic,
                 listdir: Callable[[str], list] = os.listdir, read_text: Optional[Callable[[str], str]] = None,
                 driver_of: Optional[Callable[[str], str]] = None, clients: Optional[Callable] = None):
        self.root, self.rapl_root, self.clock, self.listdir = root, rapl_root, clock, listdir
        self.read_text = read_text or _read_text
        self.read_energy = self.read_text
        self.driver_of = driver_of or (lambda card: os.path.basename(os.path.realpath(f"{root}/{card}/device/driver")))
        self.pdev_of = lambda card: os.path.basename(os.path.realpath(f"{root}/{card}/device"))
        self.clients = clients
        self._card: Optional[Tuple[str, str]] = None
        self._uncore: Optional[str] = None
        self._last = None                       # (time, clients, uncore energy)

    def _find(self) -> Optional[Tuple[str, str]]:
        try:
            cards = sorted(n for n in self.listdir(self.root) if n.startswith("card") and n[4:].isdigit())
        except OSError:
            return None
        for card in cards:
            try:
                if self.driver_of(card) in ("i915", "xe"):
                    return card, self.pdev_of(card)
            except OSError:
                continue
        return None

    def _find_uncore(self) -> Optional[str]:
        try:
            names = sorted(self.listdir(self.rapl_root))
        except OSError:
            return None
        for entry in names:
            parts = entry.split(":")
            if len(parts) == 3 and parts[0] == "intel-rapl":
                try:
                    if self.read_text(f"{self.rapl_root}/{entry}/name").strip() == "uncore":
                        return entry
                except OSError:
                    continue
        return None

    def available(self) -> Tuple[bool, str]:
        self._card = self._find()
        if self._card is None:
            return False, "no Intel graphics (i915 / xe)"
        if self.clients is None:
            from app.telemetry import gpu_linux
            self.clients = gpu_linux.read_clients
        self._uncore = self._find_uncore()
        power = ""
        if self._uncore:
            try:
                self._energy()
                power = ", power"
            except PermissionError:
                from app.telemetry import rapl_helper
                helper = rapl_helper.current()
                if helper is not None:
                    self.read_energy = helper.read_text
                    power = ", power"
                else:
                    self._uncore = None         # root-only and no reader: graphics power not recorded
                    power = ", power needs the password"
            except (OSError, ValueError):
                self._uncore = None
        # Intel's graphics inside the processor sit on the first bus, a graphics card behind a bridge on another
        inside = ", in the processor" if self._card[1].startswith("0000:00:") else ""
        return True, f"Intel graphics: load, clock{power}{inside}"

    def _energy(self) -> int:
        return int(self.read_energy(f"{self.rapl_root}/{self._uncore}/energy_uj").strip())

    def read(self) -> Reading:
        out: Reading = {}
        if self._card is None:
            return out
        card, pdev = self._card
        if not pdev.startswith("0000:00:") and gpu_sleep.device_asleep(f"{self.root}/{card}/device", self.read_text):
            self._last = None
            return gpu_sleep.reading()          # a graphics card, not the processor's own graphics
        for name in self.CLOCKS:
            try:
                mhz = float(self.read_text(f"{self.root}/{card}/{name}").strip())
            except (OSError, ValueError):
                continue
            if mhz >= 0:
                out["gpu0_sm_clock"] = (mhz, "MHz")
            break
        for base in self.THROTTLE:
            got = {}
            for key, reasons in self.LIMITS:
                for reason in reasons:
                    try:
                        got[key] = got.get(key, False) or self.read_text(f"{self.root}/{card}/{base}{reason}").strip() == "1"
                    except OSError:
                        continue
            if got:
                for key, active in got.items():
                    out[f"gpu0_{key}"] = (1.0 if active else 0.0, "share")    # its average: share of the time
                break
        now = self.clock()
        # shortcut: reads every program's fdinfo again (GpuProgramsSource does too); share one read if it shows in load
        found = self.clients()
        try:
            energy = self._energy() if self._uncore else None
        except (OSError, ValueError):
            energy = None
        last, self._last = self._last, (now, found, energy)
        if last is None or now - last[0] <= 0:
            return out
        from app.telemetry import gpu_linux
        load = gpu_linux.card_load(last[1], found, now - last[0]).get(pdev)
        out["gpu0_load"] = (round(load if load is not None else 0.0, 1), "%")    # no busy client: idle
        if energy is not None and last[2] is not None and energy >= last[2]:
            out["gpu0_power"] = ((energy - last[2]) / 1e6 / (now - last[0]), "W")
        return out


HWMON_ROOT = "/sys/class/hwmon"
BLOCK_ROOT = "/sys/block"


class NvmeDriveSource:
    """Linux NVMe drives, no root: the kernel's nvme hwmon chip (temp1_input; temp1_max, the drive's warning
    threshold) and the busy time of its namespaces (/sys/block/nvmeXnY/stat, io_ticks in ms). The Linux side of
    lhm_drive_reading; written from the kernel's documented files, not yet tried on a Linux PC with NVMe."""
    name = "NVMe drives"

    def __init__(self, hwmon_root: str = HWMON_ROOT, block_root: str = BLOCK_ROOT, clock: Callable = time.monotonic,
                 listdir: Callable[[str], list] = os.listdir, read_text: Optional[Callable[[str], str]] = None,
                 realpath: Callable[[str], str] = os.path.realpath):
        self.hwmon_root, self.block_root = hwmon_root, block_root
        self.clock, self.listdir, self.realpath = clock, listdir, realpath
        self.read_text = read_text or _read_text
        self._last = {}                               # controller -> (time, io_ticks ms)

    def _drives(self) -> list:
        """[(controller name like nvme0, hwmon path)]."""
        found = []
        try:
            names = sorted(self.listdir(self.hwmon_root))
        except OSError:
            return found
        for n in names:
            path = f"{self.hwmon_root}/{n}"
            try:
                if self.read_text(f"{path}/name").strip() != "nvme":
                    continue
            except OSError:
                continue
            controller = self.realpath(f"{path}/device").rstrip("/").split("/")[-1]
            if controller.startswith("nvme"):
                found.append((controller, path))
        return found

    def _number(self, path: str) -> Optional[float]:
        try:
            return float(self.read_text(path).strip())
        except (OSError, ValueError):
            return None

    def _io_ticks(self, controller: str) -> Optional[float]:
        try:
            spaces = [b for b in self.listdir(self.block_root) if b.startswith(controller + "n")]
        except OSError:
            return None
        ticks = None
        for b in spaces:
            try:
                fields = self.read_text(f"{self.block_root}/{b}/stat").split()
                ticks = (ticks or 0) + float(fields[9])
            except (OSError, ValueError, IndexError):
                continue
        return ticks

    def available(self) -> Tuple[bool, str]:
        drives = self._drives()
        return (True, f"{len(drives)} NVMe drive(s)") if drives else (False, "no NVMe hwmon chip under " +
                                                                            self.hwmon_root)

    def read(self) -> Reading:
        drives, now = [], self.clock()
        for controller, path in self._drives():
            temp, warning = self._number(f"{path}/temp1_input"), self._number(f"{path}/temp1_max")
            ticks = self._io_ticks(controller)
            last = self._last.get(controller)
            if ticks is not None:
                self._last[controller] = (now, ticks)
            activity = None
            if ticks is not None and last and now > last[0]:
                activity = max(0.0, min(100.0, (ticks - last[1]) / ((now - last[0]) * 1000.0) * 100.0))
            drives.append((activity, temp / 1000.0 if temp is not None else None,
                           warning / 1000.0 if warning else None))
        return drive_reading(drives)


THERMAL_ROOT = "/sys/class/thermal"
DEVFREQ_ROOT = "/sys/class/devfreq"


class ThermalZoneSource:
    """Linux boards (ARM SBCs, Qualcomm): CPU and GPU temperature from the kernel's thermal zones and the GPU clock
    from devfreq, no root (owner, 2026-10-22: the Radxa Dragon Q8B's stress report had no GPU chart; psutil's hwmon
    chips did not name its CPU either). Zones "cpu..."/"cluster..." are the CPU, zones with "gpu" the GPU (gpuss-N on
    Qualcomm, gpu_thermal on Rockchip); a devfreq device with "gpu" in its name is the GPU's clock. Listed first, so
    psutil (hwmon CPU chips) and nvidia-smi win where they read the same thing."""
    name = "thermal zones"

    def __init__(self, thermal_root: str = THERMAL_ROOT, devfreq_root: str = DEVFREQ_ROOT,
                 listdir: Callable[[str], list] = os.listdir, read_text: Optional[Callable[[str], str]] = None):
        self.thermal_root, self.devfreq_root = thermal_root, devfreq_root
        self.listdir = listdir
        self.read_text = read_text or _read_text
        self._zones: Optional[list] = None          # [(path, "cpu" | "gpu")], read once
        self._gpu_freq: Optional[str] = None

    def _find(self):
        if self._zones is not None:
            return
        self._zones = []
        try:
            names = sorted(n for n in self.listdir(self.thermal_root) if n.startswith("thermal_zone"))
        except OSError:
            names = []
        for n in names:
            try:
                kind = self.read_text(f"{self.thermal_root}/{n}/type").strip().lower()
            except OSError:
                continue
            part = "gpu" if "gpu" in kind else "cpu" if kind.startswith(("cpu", "cluster")) else None
            if part:
                self._zones.append((f"{self.thermal_root}/{n}/temp", part))
        try:
            gpus = sorted(n for n in self.listdir(self.devfreq_root) if "gpu" in n.lower())
        except OSError:
            gpus = []
        self._gpu_freq = f"{self.devfreq_root}/{gpus[0]}/cur_freq" if gpus else None

    def available(self) -> Tuple[bool, str]:
        self._find()
        parts = sorted({part for _, part in self._zones})
        if not parts and not self._gpu_freq:
            return False, "no CPU or GPU thermal zone and no GPU devfreq clock"
        return True, ", ".join([f"{p.upper()} temperature" for p in parts] + (["GPU clock"] if self._gpu_freq
                                                                             else []))

    def read(self) -> Reading:
        self._find()
        temps = {"cpu": [], "gpu": []}
        for path, part in self._zones:
            try:
                value = int(self.read_text(path).strip()) / 1000.0
            except (OSError, ValueError):
                continue
            if 0 < value < 150:                 # -40.96 and the like: a zone with no sensor behind it
                temps[part].append(value)
        out: Reading = {}
        if temps["cpu"]:
            out["cpu_temperature_hottest"] = (max(temps["cpu"]), "C")
        if temps["gpu"]:
            out["gpu0_temperature"] = (max(temps["gpu"]), "C")
        if self._gpu_freq:
            try:
                out["gpu0_sm_clock"] = (int(self.read_text(self._gpu_freq).strip()) / 1e6, "MHz")
            except (OSError, ValueError):
                pass
        return out


def _provisioned_lhm_settings() -> dict:
    """LibreHardwareMonitor.config of the copy this app set up; {} when there is none."""
    from app.paths import get_data_dir
    from app.telemetry import lhm_provision
    exe = lhm_provision.find_local(get_data_dir())
    return lhm_provision.read_settings(exe).settings if exe else {}


def _plug_sources() -> list:
    """The smart plug picked on this PC (app/telemetry/home_assistant.py); none when not set up."""
    from app.paths import get_data_dir
    from app.telemetry.home_assistant import PlugSource, settings
    url, token, entity = settings(get_data_dir())
    return [PlugSource(url, token, entity)] if url and token and entity else []


def _room_sources() -> list:
    """The room's thermometer picked on this PC (app/telemetry/home_assistant.py); none when not set up."""
    from app.paths import get_data_dir
    from app.telemetry.home_assistant import ROOM_KEY, RoomSource, settings
    url, token, entity = settings(get_data_dir(), ROOM_KEY)
    return [RoomSource(url, token, entity)] if url and token and entity else []


class RaspberryPiSource:
    """Raspberry Pi, no root (owner 2026-12-23, read on a Raspberry Pi 5 with Debian 13):
    - GPU load from the v3d driver's gpu_stats: each queue's busy time so far (runtime, ns) at a time (timestamp, ns).
      The queues work side by side, so the busiest one is the load, as Intel's busiest engine.
    - Raspberry Pi 5: the current and voltage of the chip's core supply (VDD_CORE) from its power chip, through
      Raspberry Pi's vcgencmd. The chip has no separate CPU and GPU reading, so it is the CPU package power, as an
      AMD APU's. A moment each second, not the energy in between; the RAM and the rest of the board are not in it."""
    name = "Raspberry Pi"
    POWER = re.compile(r"VDD_CORE_([AV])\s+\w+\(\d+\)=([\d.]+)")

    def __init__(self, root: str = DRM_ROOT, listdir: Callable[[str], list] = os.listdir,
                 read_text: Optional[Callable[[str], str]] = None, run: Callable = subprocess.run,
                 which: Callable[[str], Optional[str]] = shutil.which):
        self.root, self.listdir, self.run, self.which = root, listdir, run, which
        self.read_text = read_text or _read_text
        self._stats: Optional[str] = None
        self._tool: Optional[str] = None
        self._last: dict = {}

    def _queues(self) -> dict:
        """{queue: (timestamp ns, busy ns)}"""
        lines = self.read_text(self._stats).splitlines()
        if not lines or lines[0].split() != ["queue", "timestamp", "jobs", "runtime"]:
            raise ValueError("gpu_stats has another layout")
        return {f[0]: (int(f[1]), int(f[3])) for f in map(str.split, lines[1:]) if len(f) == 4}

    def _watts(self) -> Optional[float]:
        done = self.run([self._tool, "pmic_read_adc", "VDD_CORE_A", "VDD_CORE_V"], capture_output=True, text=True,
                        timeout=5)
        found = {k: float(v) for k, v in self.POWER.findall(done.stdout or "")}
        return found["A"] * found["V"] if len(found) == 2 else None

    def available(self) -> Tuple[bool, str]:
        self._stats = self._tool = None
        try:
            cards = sorted(n for n in self.listdir(self.root) if n.startswith("card") and n[4:].isdigit())
        except OSError:
            cards = []
        for card in cards:
            self._stats = f"{self.root}/{card}/device/gpu_stats"
            try:
                self._queues()
                break
            except (OSError, ValueError):
                self._stats = None
        self._tool = self.which("vcgencmd")
        if self._tool:
            try:
                if self._watts() is None:               # before the Raspberry Pi 5: no such power chip
                    self._tool = None
            except (OSError, ValueError, subprocess.SubprocessError):
                self._tool = None
        what = ["GPU load"] * bool(self._stats) + ["the whole chip's power as CPU package power"] * bool(self._tool)
        return (True, ", ".join(what)) if what else (False, "no Raspberry Pi graphics or power chip")

    def read(self) -> Reading:
        out: Reading = {}
        if self._stats:
            now, last = self._queues(), self._last
            self._last = now
            shares = [(busy - last[q][1]) / (at - last[q][0]) for q, (at, busy) in now.items()
                      if q in last and at > last[q][0]]
            if shares:
                out["gpu0_load"] = (round(100 * min(1.0, max(0.0, *shares)), 1), "%")
        watts = self._watts() if self._tool else None
        if watts is not None:
            out["cpu_package_power"] = (watts, "W")
        return out


class CpuHeatSource:
    """Is the processor slowing itself for heat (Linux, no root)? Measured on an Intel N150 (GMKtec G2 Plus, owner
    2026-12-24): under full load it stood at 93-94 C, its clock fell from 2800 to 2500 MHz at 11 of its 15 W, and its
    counter rose 73-114 times every second; its TjMax is 105 C, so the temperature alone says nothing.
    - Intel: the kernel's thermal_throttle counts (docs.kernel.org, intel_thermal_throttle): each one is a moment the
      processor lowered its power because it was at its trip temperature. The kernel's own time beside them leaves out
      anything more than 10 C under TjMax (therm_throt.c), so it stayed at 0 there and is not used. At the limit: the
      count rose in this reading and in the one before (one lone spike is not a slow processor; our own choice).
    - AMD: k10temp's critical temperature, where the board switched its hardware control on (kernel, k10temp).
    - ARM and others: the kernel's own processor cooling (thermal class, cpufreq cooling: cur_state over 0).
    Nothing of these here: no reading, and the reports say so."""
    name = "CPU heat limit"

    def __init__(self, cpu_root: str = "/sys/devices/system/cpu", thermal_root: str = "/sys/class/thermal",
                 psutil_module=None):
        self.cpu_root, self.thermal_root = cpu_root, thermal_root
        if psutil_module is None:
            import psutil as psutil_module
        self.ps = psutil_module
        self._last: Optional[dict] = None
        self._rose = False

    def _numbers(self, pattern: str) -> dict:
        found = {}
        for path in glob.glob(pattern):
            try:
                found[path] = int(_read_text(path).strip())
            except (OSError, ValueError):
                continue
        return found

    def _counts(self) -> dict:
        return self._numbers(f"{glob.escape(self.cpu_root)}/cpu[0-9]*/thermal_throttle/*_throttle_count")

    def _cooling(self) -> list:
        """The states of the kernel's processor cooling (0: not limited)."""
        states = []
        for path in glob.glob(f"{glob.escape(self.thermal_root)}/cooling_device*/type"):
            try:
                if "cpufreq" in _read_text(path):
                    states.append(int(_read_text(os.path.join(os.path.dirname(path), "cur_state")).strip()))
            except (OSError, ValueError):
                continue
        return states

    def _amd(self) -> list:
        """[(temperature, critical)] of an AMD processor whose hardware control is on."""
        chips = getattr(self.ps, "sensors_temperatures", lambda: {})() or {}
        return [(e.current, e.critical) for e in chips.get("k10temp", []) if e.current and e.critical
                and 50 <= e.critical <= 130]

    def available(self) -> Tuple[bool, str]:
        self._last, self._rose = self._counts(), False
        if self._last or self._amd() or self._cooling():
            return True, "whether the CPU is at its heat limit"
        return False, "this kernel does not say when the CPU is at its heat limit"

    def read(self) -> Reading:
        signs = [now >= critical for now, critical in self._amd()] + [state > 0 for state in self._cooling()]
        counts = self._counts()
        if counts:
            last, self._last = self._last or {}, counts
            rose = any(value > last.get(path, value) for path, value in counts.items())
            signs.append(rose and self._rose)
            self._rose = rose
        return {"cpu_at_heat_limit": (1.0 if any(signs) else 0.0, "share")} if signs else {}


def default_sources(platform_name: str = sys.platform, arch: Optional[str] = None) -> list:
    sources = [PsutilSource(platform_name=platform_name), NvidiaSmiSource(), GpuMemorySource(platform_name)]
    sources += _plug_sources() + _room_sources()
    from app.telemetry.other_programs import OtherProgramsSource
    other = OtherProgramsSource()
    sources.append(other)                           # trust fix 3a: other programs using the CPU during a run
    from app.telemetry.gpu_programs import GpuProgramsSource
    sources.append(GpuProgramsSource(other, platform_name))     # after it: its program names are reused (Linux: fdinfo)
    if platform_name == "win32":
        # before nvidia-smi: its AMD GPU readings give way to an NVIDIA card's
        lhm = LhmSource(settings=_provisioned_lhm_settings)
        sources.insert(1, lhm)
        from app.frames.provision import native_arch
        if (arch or native_arch()) == "arm64":
            from app.telemetry.windows_arm import WindowsArmSource
            sources.insert(2, WindowsArmSource(lhm))    # after it: only what it does not give
    elif platform_name.startswith("linux"):
        sources.insert(1, AmdGpuSource())           # after psutil, before nvidia-smi
        sources.insert(1, IntelGpuSource())         # before amdgpu: a graphics card wins gpu0
        sources.insert(0, ThermalZoneSource())
        sources.insert(1, RaspberryPiSource())
        sources.append(RaplSource())
        sources.append(CpuHeatSource())
        sources.append(NvmeDriveSource())
        from app.telemetry.gpu_programs import IntelNpuSource
        sources.append(IntelNpuSource())
    return sources
