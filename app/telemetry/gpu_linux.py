"""Per-program GPU use on Linux (plan "GPU per program", step 4; owner 2026-12-11, plan B9). The kernel's DRM fdinfo:
every program that opened a graphics card has, per open file, /proc/<pid>/fdinfo/<fd> with
  drm-pdev / drm-client-id      the card and the client (one client may be seen through several files: counted once)
  drm-engine-<name>: <n> ns     busy time per engine (AMD amdgpu, Intel i915); drm-engine-capacity-<name> engines
  drm-cycles-<name> / drm-total-cycles-<name>   the same as cycles (Intel xe)
  drm-resident-<region> (or the older drm-memory-<region>)   memory per region; vram*/local* = on the card
Load = the change of busy time between two reads over the time between them, busiest engine taken (as on Windows).
NVIDIA's own driver writes no such lines: there it is "not available". Programs of other users cannot be read and are
left out. No "shared" memory figure on Linux (left out, never 0).
"""

import os
from pathlib import Path
from typing import Callable, Dict, Optional, Tuple

UNITS = {"": 1, "B": 1, "KiB": 2 ** 10, "MiB": 2 ** 20, "GiB": 2 ** 30}
ON_CARD = ("vram", "local")


def _number(value: str) -> int:
    parts = value.split()
    return int(parts[0]) * UNITS.get(parts[1] if len(parts) > 1 else "", 1)


def parse_fdinfo(text: str) -> Optional[dict]:
    """One fdinfo file -> {"id", "pdev", "engines" {name: ns}, "capacity", "cycles" {name: (busy, total)},
    "memory" bytes on the card}; None for a file that is not a graphics client."""
    lines = {}
    for line in text.splitlines():
        key, sep, value = line.partition(":")
        if sep:
            lines[key.strip()] = value.strip()
    if "drm-client-id" not in lines:
        return None
    pdev = lines.get("drm-pdev", "")
    engines, capacity, cycles, resident, legacy = {}, {}, {}, 0, 0
    try:
        for key, value in lines.items():
            if key.startswith("drm-engine-capacity-"):
                capacity[key[len("drm-engine-capacity-"):]] = max(1, _number(value))
            elif key.startswith("drm-engine-"):
                engines[key[len("drm-engine-"):]] = _number(value)
            elif key.startswith("drm-cycles-"):
                name = key[len("drm-cycles-"):]
                cycles[name] = (_number(value), _number(lines.get("drm-total-cycles-" + name, "0")))
            elif key.startswith("drm-resident-") and key[len("drm-resident-"):].startswith(ON_CARD):
                resident += _number(value)
            elif key.startswith("drm-memory-") and key[len("drm-memory-"):].startswith(ON_CARD):
                legacy += _number(value)
    except (ValueError, IndexError):
        return None
    return {"id": (pdev, lines["drm-client-id"]), "pdev": pdev, "engines": engines, "capacity": capacity,
            "cycles": cycles, "memory": resident or legacy}


def _is_gpu(fd: Path) -> bool:
    return os.readlink(fd).startswith("/dev/dri/")


def read_clients(proc: Path = Path("/proc"), is_gpu: Callable[[Path], bool] = _is_gpu) -> Dict[tuple, Tuple[int, dict]]:
    """{client id: (pid, parsed)} for every graphics client this user can read; a client counted once."""
    out: Dict[tuple, Tuple[int, dict]] = {}
    try:
        pids = [p for p in proc.iterdir() if p.name.isdigit()]
    except OSError:
        return out
    for pdir in pids:
        try:
            fds = list((pdir / "fd").iterdir())
        except OSError:
            continue                            # another user's program, or it ended
        for fd in fds:
            try:
                if not is_gpu(fd):
                    continue
                found = parse_fdinfo((pdir / "fdinfo" / fd.name).read_text(encoding="utf-8", errors="replace"))
            except OSError:
                continue
            if found and found["id"] not in out:
                out[found["id"]] = (int(pdir.name), found)
    return out


def busy(before: Dict[tuple, Tuple[int, dict]], after: Dict[tuple, Tuple[int, dict]],
         seconds: float) -> Dict[str, Dict[int, float]]:
    """{card: {pid: % of that card}} between two reads: per program its engines summed by name, the busiest kept."""
    per: Dict[Tuple[str, int, str], float] = {}
    if seconds <= 0:
        return {}
    for cid, (pid, now) in after.items():
        was = before.get(cid)
        if not was:
            continue                            # a new client: no earlier time to count from
        old = was[1]
        for name, ns in now["engines"].items():
            share = (ns - old["engines"].get(name, ns)) / (seconds * 1e9) * 100 / now["capacity"].get(name, 1)
            per[(now["pdev"], pid, name)] = per.get((now["pdev"], pid, name), 0.0) + max(0.0, share)
        for name, (cycles, total) in now["cycles"].items():
            spent, span = cycles - old["cycles"].get(name, (cycles, total))[0], total - old["cycles"].get(name, (0, total))[1]
            if span > 0:
                per[(now["pdev"], pid, name)] = per.get((now["pdev"], pid, name), 0.0) + max(0.0, spent / span * 100)
    out: Dict[str, Dict[int, float]] = {}
    for (pdev, pid, _), share in per.items():
        card = out.setdefault(pdev, {})
        card[pid] = max(card.get(pid, 0.0), min(share, 100.0))
    return out


def card_load(before: Dict[tuple, Tuple[int, dict]], after: Dict[tuple, Tuple[int, dict]],
              seconds: float) -> Dict[str, float]:
    """{card: % busy} between two reads: every client's time added per engine, the busiest engine kept (the whole
    card's load, as Windows' GPU engine counters; programs of other users are not readable and are left out)."""
    per: Dict[Tuple[str, str], float] = {}
    if seconds <= 0:
        return {}
    for cid, (_, now) in after.items():
        was = before.get(cid)
        if not was:
            continue
        old = was[1]
        for name, ns in now["engines"].items():
            share = (ns - old["engines"].get(name, ns)) / (seconds * 1e9) * 100 / now["capacity"].get(name, 1)
            per[(now["pdev"], name)] = per.get((now["pdev"], name), 0.0) + max(0.0, share)
        for name, (cycles, total) in now["cycles"].items():
            spent, span = cycles - old["cycles"].get(name, (cycles, total))[0], total - old["cycles"].get(name, (0, total))[1]
            if span > 0:
                per[(now["pdev"], name)] = per.get((now["pdev"], name), 0.0) + max(0.0, spent / span * 100)
    out: Dict[str, float] = {}
    for (pdev, _), share in per.items():
        out[pdev] = max(out.get(pdev, 0.0), min(share, 100.0))
    return out


def memory_by_program(clients: Dict[tuple, Tuple[int, dict]]) -> Dict[int, int]:
    """{pid: bytes on the card}, all cards added."""
    out: Dict[int, int] = {}
    for pid, found in clients.values():
        out[pid] = out.get(pid, 0) + found["memory"]
    return out
