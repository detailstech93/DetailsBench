"""A PC whose Windows or Linux was installed again is the same device (owner 2026-12-29). The unit id comes from the
system (app/environment/hardware.py), so it is new then: a device whose firmware names no model (Olares One, the
BC-250) became a second one in the library, and the reports of any other got 4 characters after the name.

The app asks once, on that PC; nothing is joined by itself: two units of one model look the same from here. The answer
is a record in the library (store.write_same), so every PC joins them. No result file changes. The new key still needs
its own approval (app/library/approvals.py): this says which device it is, not that its results are to be trusted."""

from pathlib import Path
from typing import List, Mapping, Optional

from app.library import store
from app.library.attribution import system_part
from app.library.index import SAME_UNIT, LibraryIndex, one_build

OTHER = "library_other_units"       # settings.json: the units the owner said are another device


def _windows(pc: Mapping) -> bool:
    return "windows" in str((pc.get("os") or {}).get("name") or "").lower()


def _parts(key: Optional[str], pc: Mapping, unit: str) -> tuple:
    """What stays when the system is installed again: the device's key without the unit id, and its board."""
    d = pc.get("device") or {}
    return ((one_build(key) or "").replace(unit, ""), *(d.get(k) for k in ("maker", "model", "board_maker", "board")))


def alike(hw: Mapping, index: LibraryIndex, other: List[str] = ()) -> List[dict]:
    """The devices of the library this PC could be: {unit, key, pc, results, first, last}, the newest first. Nothing
    when it was joined already. A device with a model name on Windows and on Linux is one already, and not asked about."""
    unit, key = hw.get("unit_id"), (system_part(hw) or {}).get("part_key")
    if not unit or not key or index.same().get(f"{SAME_UNIT}{unit}"):
        return []
    found = {}
    for p in index.results():
        pc = p["pc"]
        old = pc.get("same_unit") or pc["unit_id"]
        if pc["unit_id"] == unit:
            continue
        # raw_key: as written, an old unit joined to an older one still has its own id in it
        mine = pc.get("raw_key") or pc.get("system_key")
        if (old.startswith("imported-") or old in other or not mine
                or _parts(mine, pc, pc["unit_id"]) != _parts(key, hw, unit)
                or unit not in key and _windows(pc) != _windows(hw)):
            continue
        at = p["session"].get("created_at") or p.get("created_at") or ""
        row = found.setdefault(old, {"unit": old, "key": pc["system_key"], "pc": pc, "results": 0, "first": at, "last": at})
        row.update(results=row["results"] + 1, first=min(row["first"], at))
        if at >= row["last"]:
            row.update(pc=pc, last=at)
    return sorted(found.values(), key=lambda r: r["last"], reverse=True)


def take_back(library: Path, hw: Mapping, same: Mapping) -> None:
    """The owner answers again (from Advanced): what join() wrote no longer counts. The unit's record last, as there."""
    unit = hw["unit_id"]
    for key in (one_build((system_part(hw) or {}).get("part_key")), f"{SAME_UNIT}{unit}"):
        if key and same.get(key):
            store.write_same(library, key, "", unit)


def join(library: Path, hw: Mapping, device: Mapping) -> None:
    """The owner said yes. The unit's record last: until it is there the question comes again."""
    unit, key = hw["unit_id"], one_build(system_part(hw)["part_key"])
    if key != device["key"]:
        store.write_same(library, key, device["key"], unit)
    store.write_same(library, SAME_UNIT + unit, SAME_UNIT + device["unit"], unit)
