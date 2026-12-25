"""How much of the test's graphics card other programs used while a test ran (owner, 2026-11-27; plan "GPU per
program", step 1). Windows only, from the GPU Engine performance counters (the numbers Task Manager shows per
program), on the adapter with the most dedicated memory:
  gpu_other              other programs' share of the card, in %: per program, its engines summed per engine type,
                         its busiest type taken (as Task Manager does); the programs added up, at most 100
  gpu_other_<program>    each such program using at least NAMED_PERCENT
  gpu_windows            Windows' own share (dwm.exe, System, csrss.exe), recorded apart and never flagged: System's
                         copy engine does the paging the test itself asks for, and dwm composes the screen (2026-11-16:
                         System 0.4-1.8%, dwm 0-0.1% during games; nothing else)
  npu_load               the NPU's load, all programs together, where the PC has one (see npu_load)
"The test" is the same as for the CPU share (other_programs.py): the window in front and what it started, this app
and what it started, PresentMon and the sensor readers.
"""

import glob
import re
import sys
import time
from typing import Callable, Dict, Optional, Tuple

from app.telemetry.other_programs import NAMED_PERCENT, OURS

ENGINE = {"engine": r"\GPU Engine(*)\Utilization Percentage"}
INSTANCE = re.compile(r"pid_(\d+)_luid_0x([0-9a-f]+)_0x([0-9a-f]+)_.*engtype_(.+)$", re.I)
WINDOWS_GPU = ("dwm.exe", "system", "csrss.exe")
# Linux (step 4): the desktop's own compositor, kept apart under the same key as Windows' share (gpu_windows)
# (labwc: Raspberry Pi OS since late 2024, 11 % of the Pi 5's GPU under vkmark, 2026-12-24; wayfire: before that)
LINUX_DESKTOP = ("kwin_wayland", "kwin_x11", "gnome-shell", "xwayland", "xorg", "gamescope", "gamescope-wl", "labwc",
                 "wayfire")


def per_program(values: Dict[str, float], luid: Tuple[int, int]) -> Dict[int, float]:
    """{instance: %} -> {pid: % of the card}: engines summed per type, the busiest type kept."""
    by_type: Dict[Tuple[int, str], float] = {}
    for instance, value in values.items():
        m = INSTANCE.match(instance.split("#")[0])
        if not m or (int(m.group(2), 16), int(m.group(3), 16)) != luid:
            continue
        key = (int(m.group(1)), m.group(4).lower())
        by_type[key] = by_type.get(key, 0.0) + max(0.0, value)
    out: Dict[int, float] = {}
    for (pid, _), share in by_type.items():
        out[pid] = max(out.get(pid, 0.0), share)
    return out


def npu_load(values: Dict[str, float], cards) -> Optional[float]:
    """The NPU's load in %, or None without one. Windows counts an NPU among the GPU engines, but DXGI does not list
    it: the adapter that is none of `cards` and has a Neural or Compute engine (Task Manager's two names for it).
    Olares One's Intel AI Boost, 2026-12-25: one Neural engine; Windows' own software adapter has 3D engines only."""
    npus = set()
    for instance in values:
        m = INSTANCE.match(instance.split("#")[0])
        if m and m.group(4).lower().startswith(("neural", "compute")):
            npus.add((int(m.group(2), 16), int(m.group(3), 16)))
    loads = [min(100.0, sum(per_program(values, luid).values())) for luid in npus - set(cards)]
    return round(max(loads), 1) if loads else None


class IntelNpuSource:
    """Linux: Intel's NPU driver counts the time the NPU was busy (npu_busy_time_us, kernel ABI sysfs-driver-ivpu,
    which asks for one read a second at most). Written from the kernel's documentation, not tried on a PC yet."""
    name = "Intel NPU"

    def __init__(self, pattern: str = "/sys/bus/pci/drivers/intel_vpu/*/npu_busy_time_us", clock=time.monotonic):
        self.pattern, self._clock, self.path, self._last = pattern, clock, None, None

    def _busy(self) -> Tuple[float, int]:
        with open(self.path, encoding="ascii") as f:
            return self._clock(), int(f.read())

    def available(self):
        self.path = next(iter(sorted(glob.glob(self.pattern))), None)
        if not self.path:
            return False, "no Intel NPU driver that counts its busy time"
        try:
            self._last = self._busy()
        except (OSError, ValueError) as e:
            return False, f"the NPU's busy time could not be read: {e}"
        return True, "the Intel NPU's load"

    def read(self):
        last, self._last = self._last, self._busy()
        seconds = self._last[0] - last[0]
        if seconds <= 0:
            return {}
        return {"npu_load": (round(min(100.0, (self._last[1] - last[1]) / seconds / 1e4), 1), "%")}


class GpuProgramsSource:
    name = "GPU other programs"

    def __init__(self, other, platform_name: str = sys.platform, adapters: Optional[Callable] = None,
                 counters: Optional[Callable] = None, clients: Optional[Callable] = None, clock=time.monotonic):
        self.other = other                     # the OtherProgramsSource: its test programs and program names
        self.platform_name = platform_name
        self._adapters_fn, self._counters_fn = adapters, counters
        self._counters, self.luid, self._cards = None, None, []
        self._clients, self._clock, self._last = clients, clock, None      # Linux: fdinfo reads

    def _linux_available(self):
        from app.telemetry import gpu_linux
        self._clients = self._clients or gpu_linux.read_clients
        found = self._clients()
        if not any(c["engines"] or c["cycles"] for _, c in found.values()):
            return False, "the graphics driver gives no per-program numbers (fdinfo); NVIDIA's driver gives none"
        self._last = (self._clock(), found)
        return True, "other programs' share of the graphics card (fdinfo)"

    def _linux_shares(self) -> Dict[int, float]:
        from app.telemetry import gpu_linux
        now, found = self._clock(), self._clients()
        cards = gpu_linux.busy(self._last[1], found, now - self._last[0]) if self._last else {}
        self._last = (now, found)
        return max(cards.values(), key=lambda c: sum(c.values())) if cards else {}     # the busiest card: the test's

    def available(self):
        if self.platform_name.startswith("linux"):
            return self._linux_available()
        if self.platform_name != "win32":
            return False, "per-program GPU use is read on Windows and Linux only"
        try:
            from app.telemetry import gpu_memory as gm
            adapters = (self._adapters_fn or gm.dxgi_adapters)()
            cards = [a for a in adapters if a.vendor_id != gm.MICROSOFT_VENDOR]
            if not cards:
                return False, "no graphics adapter listed by DXGI"
            card = max(cards, key=lambda a: a.dedicated_total)
            self.luid, self._cards = card.luid, [a.luid for a in adapters]
            self._counters = (self._counters_fn or (lambda: gm.PdhCounters(ENGINE)))()
            self._counters.read()                # a rate: the first read only starts it
        except Exception as e:
            return False, f"GPU Engine counters could not be read: {e}"
        return True, f"other programs' share of {card.name}"

    def _names(self) -> Dict[int, str]:
        last = getattr(self.other, "_last", None)          # read just before this one in the same sample
        times = last[1] if last else self.other.times()
        return {pid: name for pid, (name, _) in times.items()}

    def read(self):
        npu = {}
        if self.platform_name.startswith("linux"):
            shares = self._linux_shares()
        else:
            engines = self._counters.read().get("engine") or {}
            shares, load = per_program(engines, self.luid), npu_load(engines, self._cards)
            npu = {} if load is None else {"npu_load": (load, "%")}
        if not shares:
            return {"gpu_other": (0.0, "%"), "gpu_windows": (0.0, "%"), **npu}
        test, names = getattr(self.other, "_test", None) or self.other._test_pids(), self._names()
        other = windows = 0.0
        named: Dict[str, float] = {}
        for pid, share in shares.items():
            name = names.get(pid, "")
            low = name.lower()
            if pid in test or low.startswith(OURS):
                continue
            if low in WINDOWS_GPU or low in LINUX_DESKTOP:
                windows += share
                continue
            other += share
            if name and share >= NAMED_PERCENT:
                named[name] = named.get(name, 0.0) + share
        reading = {"gpu_other": (round(min(other, 100.0), 1), "%"), "gpu_windows": (round(min(windows, 100.0), 1), "%"),
                   **npu}
        reading.update({f"gpu_other_{n}": (round(v, 1), "%") for n, v in named.items()})
        return reading


# ---- plan step 3: the AI model program's own memory -----------------------------------------------------------
PROCESS_MEMORY = {"dedicated": r"\GPU Process Memory(*)\Dedicated Usage",
                  "shared": r"\GPU Process Memory(*)\Shared Usage"}
# the engine that holds the model, though LM Studio started it, not this app (owner's laptop 2026-11-27: LM Studio's
# llama-server.exe held 17.08 GiB on the RTX 5090 and 1.55 GiB shared; nothing else over 0.6 GiB)
MODEL_RUNNERS = ("llama-server",)
PID_LUID = re.compile(r"pid_(\d+)_luid_0x([0-9a-f]+)_0x([0-9a-f]+)", re.I)


def model_memory(values: Dict[str, Dict[str, float]], luid: Tuple[int, int], candidates) -> Dict[str, float]:
    """{"dedicated"|"shared": {instance: bytes}} -> the candidate program with the most dedicated memory on the
    card: {"dedicated": GiB, "shared": GiB}; {} when no candidate holds any."""
    per: Dict[int, Dict[str, float]] = {}
    for kind in ("dedicated", "shared"):
        for instance, value in (values.get(kind) or {}).items():
            m = PID_LUID.match(instance)
            if m and (int(m.group(2), 16), int(m.group(3), 16)) == luid and int(m.group(1)) in candidates:
                per.setdefault(int(m.group(1)), {"dedicated": 0.0, "shared": 0.0})[kind] += max(0.0, value)
    if not per:
        return {}
    best = max(per.values(), key=lambda d: d["dedicated"])
    return {k: round(v / 2 ** 30, 2) for k, v in best.items()} if best["dedicated"] > 0 else {}


class ModelMemorySource:
    """gpu_model_dedicated / gpu_model_shared (GiB): the memory of the program holding an AI test's model, on the
    test's card and in the PC's memory. The program is this app's own children (a runner it started) or a known model
    engine (MODEL_RUNNERS), whichever holds the most dedicated memory. Windows only."""
    name = "AI model program memory"

    def __init__(self, platform_name: str = sys.platform, adapters: Optional[Callable] = None,
                 counters: Optional[Callable] = None, psutil_module=None, own_pid: Optional[int] = None,
                 clients: Optional[Callable] = None):
        self.platform_name = platform_name
        self._adapters_fn, self._counters_fn = adapters, counters
        self.ps, self.own_pid = psutil_module, own_pid
        self._counters, self.luid = None, None
        self._clients = clients                 # Linux: fdinfo reads (step 4); only the card's share, no "shared"

    def available(self):
        if self.platform_name.startswith("linux"):
            from app.telemetry import gpu_linux
            self._clients = self._clients or gpu_linux.read_clients
            if not any(c["memory"] for _, c in self._clients().values()):
                return False, "the graphics driver gives no per-program memory (fdinfo)"
            if self.ps is None:
                import psutil as ps
                self.ps = ps
            return True, "the AI model program's memory on the graphics card (fdinfo)"
        if self.platform_name != "win32":
            return False, "the model program's memory is read on Windows and Linux only"
        try:
            from app.telemetry import gpu_memory as gm
            cards = [a for a in (self._adapters_fn or gm.dxgi_adapters)() if a.vendor_id != gm.MICROSOFT_VENDOR]
            if not cards:
                return False, "no graphics adapter listed by DXGI"
            card = max(cards, key=lambda a: a.dedicated_total)
            self.luid = card.luid
            self._counters = (self._counters_fn or (lambda: gm.PdhCounters(PROCESS_MEMORY)))()
            if self.ps is None:
                import psutil as ps
                self.ps = ps
        except Exception as e:
            return False, f"GPU Process Memory counters could not be read: {e}"
        return True, f"the AI model program's memory on {card.name}"

    def _candidates(self, pids) -> set:
        import os
        own = self.own_pid or os.getpid()
        out = set()
        try:
            out |= {c.pid for c in self.ps.Process(own).children(recursive=True)}
        except Exception:
            pass
        for pid in pids:
            try:
                if self.ps.Process(pid).name().lower().startswith(MODEL_RUNNERS):
                    out.add(pid)
            except Exception:
                pass
        return out

    def read(self):
        if self.platform_name.startswith("linux"):
            from app.telemetry import gpu_linux
            per = gpu_linux.memory_by_program(self._clients())
            held = {pid: b for pid, b in per.items() if pid in self._candidates(set(per)) and b > 0}
            return {"gpu_model_dedicated": (round(max(held.values()) / 2 ** 30, 2), "GiB")} if held else {}
        values = self._counters.read()
        pids = {int(m.group(1)) for kind in values.values() for inst in kind for m in [PID_LUID.match(inst)] if m}
        found = model_memory(values, self.luid, self._candidates(pids))
        return {f"gpu_model_{k}": (v, "GiB") for k, v in found.items()}
