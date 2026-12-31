"""Battery test (plan 3.3, owner 2026-12-08): how long a laptop lasts on its battery.

Method (researched 2026-12-03, vault "Review - status and ideas (2026-12-03)"):
- Microsoft's battery-life rules: start at 95 % or more on the battery (a quick run unplugged above 95 % works
  the same, its count starts when the battery reaches 95 %), run a fixed workload, stop at 75 % and
  work out the full time from the energy used; at least 3 runs with a spread (CV) under 5 % to trust the number.
  The full run until the laptop shuts down is done once (as reviewers do) and says so.
- The work (MobileMark / the "developer day" idea): a fixed round of work every ROUND_SECONDS, idle in between, so
  a faster laptop finishes its round sooner and is not punished for it; the round's own time is kept too
  (performance on battery).
- The battery is read every SAMPLE_SECONDS (charge in mWh, drain in mW, %) and each line is written to the log
  and flushed to disk at once: a full run's result survives the shutdown and is read after the restart.
- Conditions: on the battery, 95 % or more at the start; the screen brightness is recorded (no meter: in % only);
  the screen and the PC are kept awake by the app (app/automation/awake.py), never by changing a setting.
"""

import json
import os
import statistics
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Callable, List, Optional

from app.telemetry import battery

QUICK, FULL = "quick", "full"
START_AT = 95.0
QUICK_END = 75.0
ROUND_SECONDS = 600
SAMPLE_SECONDS = 5               # owner 2026-12-12: the drain changes within a round; a battery read costs ~1 ms
EVERYDAY = "everyday"
TRUSTED_RUNS = 3
TRUSTED_CV = 5.0
SAME = ("brightness", "power_mode", "power_plan")       # what the 3 runs must share
FOLDER = "battery"
REACHED = "reached 75 %"


def folder(data_dir) -> Path:
    return Path(data_dir) / FOLDER


def brightness(platform: str = sys.platform, run=subprocess.run, root: str = "/sys/class/backlight") -> Optional[int]:
    """The built-in screen's brightness in %, None when it cannot be read."""
    try:
        if platform == "win32":
            out = run(["powershell", "-NoProfile", "-Command",
                       "(Get-CimInstance -Namespace root/wmi -ClassName WmiMonitorBrightness).CurrentBrightness"],
                      capture_output=True, text=True, timeout=15)
            return int(out.stdout.split()[0])
        for dev in sorted(Path(root).glob("*")):
            now = int((dev / "actual_brightness").read_text().strip())
            top = int((dev / "max_brightness").read_text().strip())
            if top:
                return round(100 * now / top)
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None
    return None


def adaptive_brightness(platform: str = sys.platform, run=subprocess.run,
                        sensors: str = "/sys/bus/iio/devices") -> Optional[bool]:
    """Automatic brightness on (owner 2026-12-12: the screen must stay at one brightness): read only.
    Windows: the power plan's "adaptive brightness" on battery (powercfg, Microsoft's tool; AC then DC index).
    Linux: GNOME's ambient brightness, only when the laptop has a light sensor (iio in_illuminance); KDE has none.
    None when it cannot be told (macOS: the user's own setting, said in the window's text)."""
    try:
        if platform == "win32":
            out = run(["powercfg", "/q", "SCHEME_CURRENT", "SUB_VIDEO", "ADAPTBRIGHT"],
                      capture_output=True, text=True, timeout=15).stdout
            found = [int(w, 16) for w in out.split() if w.startswith("0x") and len(w) == 10]
            return bool(found[-1]) if len(found) >= 2 else None
        if platform.startswith("linux"):
            if not any(Path(sensors).glob("*/in_illuminance*")):
                return False
            out = run(["gsettings", "get", "org.gnome.settings-daemon.plugins.power", "ambient-enabled"],
                      capture_output=True, text=True, timeout=10).stdout.strip()
            return out == "true" if out in ("true", "false") else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return None


def _kde_low_battery_saver(home: Optional[Path] = None) -> Optional[int]:
    """KDE Plasma 6 (PowerDevil): ~/.config/powerdevilrc, [LowBattery][Performance] PowerProfile=power-saver, at
    [BatteryManagement] BatteryLowLevel (10 % when not set). None when the file does not say (its default unknown)."""
    import configparser
    rc = (home or Path.home()) / ".config" / "powerdevilrc"
    if not rc.is_file():
        return None
    cp = configparser.ConfigParser(interpolation=None, strict=False)
    cp.optionxform = str
    try:
        cp.read_string(rc.read_text(encoding="utf-8", errors="ignore"))
    except configparser.Error:
        return None
    profile = cp.get("LowBattery][Performance", "PowerProfile", fallback=None)
    if profile is None:
        return None
    try:
        level = int(cp.get("BatteryManagement", "BatteryLowLevel", fallback="10"))
    except ValueError:
        level = 10
    return level if profile == "power-saver" else 0


def power_saver_now(platform: str = sys.platform, run=subprocess.run) -> Optional[bool]:
    """Is the power saver on right now, on any desktop (read with each sample, so a switch during the run is seen).
    Windows: GetSystemPowerStatus SystemStatusFlag 1 = battery / energy saver on.
    Linux: power-profiles-daemon's or tuned-ppd's ActiveProfile over D-Bus (busctl): GNOME, KDE, XFCE and others all
    switch through it. None when it cannot be read."""
    try:
        if platform == "win32":
            import ctypes

            class Status(ctypes.Structure):
                _fields_ = [("ac", ctypes.c_ubyte), ("flag", ctypes.c_ubyte), ("percent", ctypes.c_ubyte),
                            ("saver", ctypes.c_ubyte), ("life", ctypes.c_ulong), ("full", ctypes.c_ulong)]
            got = Status()
            if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(got)):
                return None
            return got.saver == 1
        if platform.startswith("linux"):
            for name, path in (("org.freedesktop.UPower.PowerProfiles", "/org/freedesktop/UPower/PowerProfiles"),
                               ("net.hadess.PowerProfiles", "/net/hadess/PowerProfiles")):
                out = run(["busctl", "--system", "get-property", name, path, name, "ActiveProfile"],
                          capture_output=True, text=True, timeout=5).stdout.split()
                if len(out) == 2 and out[0] == "s":
                    return out[1].strip('"') == "power-saver"
    except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
        return None
    return None


def low_battery_saver(platform: str = sys.platform, run=subprocess.run) -> Optional[int]:
    """The battery % at which the system turns its power saver on by itself (owner 2026-12-12: Microsoft's battery test
    setup says off, or never engaging in the test; it would change the last part of a full run). Read only.
    Windows: Energy saver's "battery threshold" (powercfg, sub group de830923..., setting e69653ca...; 0 = never).
    Linux: GNOME's "Automatic Power Saver" (power-saver at UPower's PercentageLow, 20 %); KDE's On Low Battery power
    profile (powerdevilrc). 0 when off; None when it cannot be told (XFCE and others, macOS): power_saver_now() read
    with each sample still sees a switch during the run. Untried on a Windows laptop and on KDE."""
    try:
        if platform == "win32":
            out = run(["powercfg", "/q", "SCHEME_CURRENT", "de830923-a562-41af-a086-e3a2c6bad2da",
                       "e69653ca-cf7f-4f05-aa73-cb833fa90ad4"], capture_output=True, text=True, timeout=15).stdout
            found = [int(w, 16) for w in out.split() if w.startswith("0x") and len(w) == 10]
            return found[-1] if len(found) >= 2 else None              # AC then DC index: the DC one
        if platform.startswith("linux"):
            out = run(["gsettings", "get", "org.gnome.settings-daemon.plugins.power",
                       "power-saver-profile-on-low-battery"], capture_output=True, text=True, timeout=10).stdout.strip()
            gnome = {"true": 20, "false": 0}.get(out)
            return gnome if gnome is not None else _kde_low_battery_saver()
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return None


def power_mode_now() -> Optional[str]:
    """The system's power mode for running on the battery, by name; None when it cannot be read."""
    from app.telemetry.sources import POWER_MODES, power_mode
    return POWER_MODES.get(power_mode(True))


def power_plan_now() -> Optional[str]:
    """Windows' power plan: a maker's own program can switch it by itself (TUF A15, 2026-12-30)."""
    if sys.platform != "win32":
        return None
    from app.environment.conditions import windows_plan_item
    return (windows_plan_item() or {}).get("value")


SAVER = ("Turn off the automatic power saver, so the whole run is at one power mode (Windows: Settings > System > "
         "Power & battery > Energy saver > Turn energy saver on automatically: Never; GNOME: Settings > Power > "
         "Automatic Power Saver). Turn it back on after the test.")


ADAPTIVE = ("Turn off automatic brightness, so the screen stays at one brightness (Windows: Settings > System > "
            "Display > Brightness; GNOME: Settings > Power > Automatic Screen Brightness).")


class BatteryTest:
    """One run; run() in a thread, stop() from the screen; status is what the screen shows."""

    def __init__(self, data_dir, mode: str, read: Callable[[], Optional[dict]] = battery.state,
                 work: Optional[Callable[[], object]] = None, clock: Callable[[], float] = time.monotonic,
                 now: Callable[[], datetime] = datetime.now, awake=None, light: Callable[[], Optional[int]] = brightness,
                 wait: Optional[Callable[[float], object]] = None,
                 adaptive: Callable[[], Optional[bool]] = adaptive_brightness, kind: str = EVERYDAY,
                 saver: Callable[[], Optional[int]] = low_battery_saver,
                 saver_now: Callable[[], Optional[bool]] = power_saver_now,
                 power: Callable[[], Optional[str]] = power_mode_now,
                 plan: Callable[[], Optional[str]] = power_plan_now):
        self.data_dir, self.mode, self.read, self.work, self.clock, self.now = data_dir, mode, read, work, clock, now
        self.light = light
        self.adaptive = adaptive
        self.saver, self.saver_now = saver, saver_now
        self.power, self.plan = power, plan
        self.kind = kind                # everyday (writing, web, video, build: app/battery_everyday.py)
        self.about: Callable[[], dict] = dict      # the PC and its conditions, kept in the log (plan 3.4)
        self.awake = awake
        self.stopping = threading.Event()
        self.wait = wait or self.stopping.wait
        self.path: Optional[Path] = None
        self.status = {"percent": None, "seconds": 0, "rounds": 0, "watts": None, "ended": None}

    def problems(self) -> List[str]:
        s = self.read()
        if s is None:
            return ["No battery found: this test is for laptops and tablets."]
        out = []
        if not s.get("discharging"):
            out.append("Unplug the charger: the test runs on the battery.")
        if s.get("percent") is None:
            out.append("The battery's charge cannot be read.")
        elif round(s["percent"]) < START_AT:   # owner 2026-12-13: 94.99 % reads "95 %" and must start
            out.append(f"Charge to {START_AT:.0f} % or more first (now {s['percent']:.0f} %), then unplug.")
        if self.adaptive() is True:
            out.append(ADAPTIVE)
        at = self.saver()
        # a quick run stops at 75 %: only a saver that starts above that touches it; a full run goes to the end
        if self.saver_now() is True:
            out.append("The power saver is on now: switch to the normal power mode first.")
        elif at and (self.mode == FULL or at > 75):
            out.append(SAVER)
        return out

    def _write(self, f, line: dict):
        f.write(json.dumps(line) + "\n")
        f.flush()
        os.fsync(f.fileno())                # the line is on disk before the PC can shut down

    def stop(self):
        self.stopping.set()

    def _about(self) -> dict:
        try:
            got = self.about()
            return {k: got[k] for k in ("environment", "items") if k in got}
        except Exception:           # never stop a battery run over its description
            return {}

    def run(self):
        from app.automation.awake import keep_awake
        out = folder(self.data_dir)
        out.mkdir(parents=True, exist_ok=True)
        self.path = out / f"battery_{self.now().strftime('%Y%m%d_%H%M%S')}.jsonl"
        first = self.read() or {}
        with (self.awake or keep_awake)(), open(self.path, "a", encoding="utf-8") as f:
            self._write(f, {"kind": "start", "mode": self.mode, "started": self.now().isoformat(timespec="seconds"),
                            "brightness": self.light(), "full_mwh": first.get("full_mwh"),
                            "design_mwh": first.get("design_mwh"), "round_seconds": ROUND_SECONDS,
                            "work": self.kind, "sample_seconds": SAMPLE_SECONDS,
                            **self._about()})
            t0 = self.clock()
            next_sample = next_round = 0.0
            reason = None
            reached = False                 # quick: 75 % seen; the run ends when that round's 10 minutes are over
            busy = None                     # the round now working (its own thread), so the battery keeps being read
            while reason is None:
                t = self.clock() - t0
                if self.stopping.is_set():
                    reason = "stopped"
                    break
                if busy is not None and not busy["thread"].is_alive():
                    took = busy["out"][0] if busy["out"] else 0.0
                    parts = took if isinstance(took, dict) else {"seconds": took}
                    self._write(f, {"kind": "round", "t": busy["t"], "seconds": round(parts.get("seconds", 0.0), 3),
                                    "parts": {k: round(v, 3) for k, v in parts.items() if k != "seconds"},
                                    "brightness": self.light(), "plan": self.plan()})
                    self.status["rounds"] += 1
                    busy = None
                if t >= next_sample:
                    s = self.read() or {}
                    self._write(f, {"kind": "sample", "t": round(t, 1), "percent": s.get("percent"),
                                    "mwh": s.get("mwh"), "rate_mw": s.get("rate_mw"), "volts": s.get("volts"),
                                    "saver": self.saver_now(), "power": self.power(),
                                    "brightness": None if sys.platform == "win32" else self.light()})
                    self.status.update(percent=s.get("percent"), seconds=t,
                                       watts=s["rate_mw"] / 1000.0 if s.get("rate_mw") else None)
                    next_sample += SAMPLE_SECONDS
                    if not s.get("discharging"):
                        reason = "the charger was plugged in"
                        break
                    if self.mode == QUICK and s.get("percent") is not None and s["percent"] <= QUICK_END:
                        reached = True
                if t >= next_round and busy is None:
                    if reached:
                        reason = REACHED    # whole rounds only: the count ends on a round's edge
                        break
                    out: list = []
                    th = threading.Thread(target=lambda out=out: out.append(self.work()), name="battery-round",
                                          daemon=True)
                    busy = {"thread": th, "out": out, "t": round(t, 1)}
                    th.start()
                    next_round += ROUND_SECONDS
                    while next_round <= t:          # a round that ran past 10 minutes: the next starts after it
                        next_round += ROUND_SECONDS
                self.wait(max(0.0, min(next_sample, next_round) - (self.clock() - t0)))
            if busy is not None:
                busy["thread"].join(5)
            self._write(f, {"kind": "end", "t": round(self.clock() - t0, 1), "reason": reason})
        self.status["ended"] = reason


def read_log(path) -> List[dict]:
    lines = []
    try:
        for raw in Path(path).read_text(encoding="utf-8").splitlines():
            try:
                lines.append(json.loads(raw))
            except ValueError:
                continue                    # a line cut by the shutdown
    except OSError:
        return []
    return lines


def summarize(lines: List[dict]) -> Optional[dict]:
    """A run's result; done is False when it did not end the way its mode needs (stopped, charger in)."""
    start = next((x for x in lines if x.get("kind") == "start"), None)
    samples = [x for x in lines if x.get("kind") == "sample" and isinstance(x.get("percent"), (int, float))]
    if start is None or len(samples) < 2:
        return None
    end = next((x for x in lines if x.get("kind") == "end"), None)
    mode = start.get("mode")
    if mode == QUICK:
        # owner 2026-12-08: unplugged at 100 %, the count starts at 95 %, so every quick run spans 95 -> 75
        samples = [x for x in samples if x["percent"] <= START_AT]
        if len(samples) < 2:
            return None
    work = start.get("work", "idle")
    round_starts = [x["t"] for x in lines if x.get("kind") == "round"]
    if mode == QUICK and work == EVERYDAY:
        # owner 2026-12-12: whole rounds only, from the first round started at 95 % or less to the end (a round's
        # edge), so a run never ends in the middle of the busy part or the idle part
        begin = next((t for t in round_starts if t >= samples[0]["t"]), None)
        stop_t = end["t"] if end else samples[-1]["t"]
        if begin is not None:
            samples = [x for x in samples if begin <= x["t"] <= stop_t]
        elif not end or end.get("reason") == REACHED:
            return None                 # still going: no round counted yet
        if len(samples) < 2:
            return None
    first, last = samples[0], samples[-1]
    hours = (last["t"] - first["t"]) / 3600.0
    used_pct = first["percent"] - last["percent"]
    if hours <= 0 or used_pct <= 0:
        return None
    if mode == QUICK:
        done = bool(end) and end.get("reason") == REACHED
        why = end.get("reason") if end else "the app or the PC stopped before 75 %"
    else:
        done = end is None or end.get("reason") not in ("stopped", "the charger was plugged in")
        why = "ran until the laptop shut down" if end is None else end.get("reason")
        # owner 2026-12-12 (a run hard to do again): the system closing the app as it powers off at the last few %
        # (UPower's action at 2 %) is the end of the battery, not the owner's stop
        if end is not None and end.get("reason") == "stopped" and last["percent"] <= 5:
            done, why = True, f"ran until the laptop shut down (the app was closed at {last['percent']:.0f} %)"
    # the screen dimmed or brightened by itself (owner 2026-12-12): not the same test; runs before this have none
    # a full run: below 20 % a system's battery saver may dim the screen on its own (Windows' default)
    floor = 20.0 if mode != QUICK else 0.0
    seen = {x["brightness"] for x in samples
            if isinstance(x.get("brightness"), (int, float)) and x["percent"] > floor}
    above = max((x["t"] for x in samples if x["percent"] > floor), default=first["t"])
    seen |= {x["brightness"] for x in lines if x.get("kind") == "round" and first["t"] <= x.get("t", 0) <= above
             and isinstance(x.get("brightness"), (int, float))}
    # owner 2026-12-31: the power mode is a condition like the brightness, and so is Windows' plan
    modes = sorted({x["power"] for x in samples if x.get("power") and x["percent"] > floor})
    plans = sorted({x["plan"] for x in lines if x.get("kind") == "round" and x.get("plan")
                    and first["t"] <= x.get("t", 0) <= above})
    taken_out = next((x for x in lines if x.get("kind") == "excluded"), None)
    if taken_out:                       # owner 2026-12-12: a run kept on disk but out of the count
        done, why = False, f"taken out of the count: {taken_out.get('why') or ''}"
    elif done and seen and seen != {start.get("brightness")}:
        every = seen | {start.get("brightness")} - {None}
        done, why = False, f"the screen brightness changed during the run ({min(every)}-{max(every)} %)"
    elif done and len(modes) > 1:
        done, why = False, f"the power mode changed during the run ({', '.join(modes)})"
    elif done and len(plans) > 1:
        done, why = False, f"the power plan changed during the run ({', '.join(plans)})"
    used_wh = ((first["mwh"] - last["mwh"]) / 1000.0
               if isinstance(first.get("mwh"), (int, float)) and isinstance(last.get("mwh"), (int, float)) else None)
    rates = [x["rate_mw"] for x in samples if x.get("rate_mw")]
    volts = [x["volts"] for x in samples if isinstance(x.get("volts"), (int, float))]
    watts = used_wh / hours if used_wh else (statistics.median(rates) / 1000.0 if rates else None)
    gauge_wh = used_wh
    if work == EVERYDAY and len(rates) == len(samples):
        # the drain read every 5 s, added up over the time: finer than the charge, which moves in 1 % steps
        joules = sum((a["rate_mw"] + b["rate_mw"]) / 2000.0 * (b["t"] - a["t"]) for a, b in zip(samples, samples[1:]))
        watts = joules / (hours * 3600.0)
        used_wh = joules / 3600.0
    full_wh = start["full_mwh"] / 1000.0 if start.get("full_mwh") else None
    if mode == QUICK:
        # the whole battery at the same drain: its energy over the watts, else the % used scaled to 100 %
        life = full_wh / watts if full_wh and watts else hours * 100.0 / used_pct
    else:
        life = hours
    in_run = [x for x in lines if x.get("kind") == "round" and first["t"] <= x.get("t", 0) <= last["t"]]
    rounds = [x["seconds"] for x in in_run]
    parts = {}
    for x in in_run:
        for k, v in (x.get("parts") or {}).items():
            parts.setdefault(k, []).append(v)
    design = start.get("design_mwh")
    return {"mode": mode, "started": start.get("started"), "done": done, "why": why, "hours": life,
            "measured_hours": hours, "used_percent": used_pct, "start_percent": first["percent"], "used_wh": used_wh, "watts": watts,
            "drain_per_hour": used_pct / hours, "rounds": len(rounds),
            "round_seconds": statistics.median(rounds) if rounds else None,
            "wear_percent": 100.0 * (1 - start["full_mwh"] / design) if design and start.get("full_mwh") else None,
            "power_mode": modes[0] if len(modes) == 1 else None, "power_plan": plans[0] if len(plans) == 1 else None,
            "brightness": start.get("brightness"), "work": work, "gauge_wh": gauge_wh,
            # owner 2026-12-12: the voltage explains the two energies (a charge-only gauge counts at the rated volts)
            "volts": statistics.mean(volts) if volts else None,
            "volts_range": (volts[0], volts[-1]) if volts else None,
            # owner 2026-12-12: the system's power saver switching on during the run (any desktop), at that %
            "saver_at": next((x["percent"] for x in samples if x.get("saver") is True), None),
            "saver_read": any(x.get("saver") is not None for x in samples),
            "parts": {k: statistics.median(v) for k, v in parts.items()},
            "slower_percent": 100.0 * (rounds[-1] / rounds[0] - 1) if len(rounds) >= 2 and rounds[0] else None}


def results(data_dir, skip: Optional[Path] = None) -> List[dict]:
    """Every run's result, newest first (a run still going is skipped)."""
    out = []
    for path in sorted(folder(data_dir).glob("battery_*.jsonl"), reverse=True):
        if skip is not None and path == skip:
            continue
        r = summarize(read_log(path))
        if r and not r["why"].startswith("taken out"):     # owner 2026-12-12: out of the count = out of the list
            out.append(dict(r, file=path.name))
    return out


def exclude(path, why: str) -> None:
    """Take a run out of the count without deleting its readings (one line added to its log)."""
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps({"kind": "excluded", "why": why}) + "\n")


def trusted_runs(found: List[dict]) -> List[dict]:
    """The runs trust() judges: the last 3 finished quick runs at the newest one's brightness, power mode and plan
    (fewer when not yet 3)."""
    quick = [r for r in found if r["mode"] == QUICK and r["done"] and r.get("work") == EVERYDAY]
    return [r for r in quick if all(r.get(k) == quick[0].get(k) for k in SAME)][:TRUSTED_RUNS] if quick else []


def trust(found: List[dict]) -> Optional[str]:
    """The last 3 finished quick runs at one brightness: 'trusted' when their times are within 5 % (CV)."""
    same = trusted_runs(found)
    if not same:
        return None
    if len(same) < TRUSTED_RUNS:
        return (f"{len(same)} of {TRUSTED_RUNS} quick runs at the same brightness and power mode: "
                f"run it {TRUSTED_RUNS - len(same)} more to trust it")
    hours = [r["hours"] for r in same]
    cv = 100.0 * statistics.stdev(hours) / statistics.mean(hours)
    average = statistics.mean(hours)
    if cv <= TRUSTED_CV:
        return f"Trusted: {average:.1f} h, the last 3 quick runs within {cv:.1f} %"
    return f"Not trusted yet: the last 3 quick runs vary {cv:.1f} % (5 % or less needed); run it again"


def hours_text(h: float) -> str:
    minutes = round(h * 60)
    return f"{minutes // 60} h {minutes % 60:02d} min"
