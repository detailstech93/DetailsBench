"""3DMark (UL), run by the owner: which of its tests ran and its score, from the name of the result file it saves.

3DMark is a set of tests whose scores have nothing to do with each other (Steel Nomad, Solar Bay...), so each is a test
of its own here (owner 2026-12-31: two of them were one "3DMark" in the report and the library).

Seen on the owner's PC with the Steam Demo, 2026-10-21 (3DMark.log says "Wrote result to ..."): each run leaves
Documents\\3DMark\\3DMark-SteelNomad-<score>-<YYYYMMDDhhmmss, its end>.3dmark-result, with FAILED for the score of a run
that did not finish. Only the file's name is read. The file is never opened: exporting a result as XML is a feature of
the Professional edition (UL, "3DMark features by edition", read 2026-12-31). No such file: the test is chosen and the
score typed.
"""

import re
from datetime import datetime
from pathlib import Path
from typing import List, Optional

LIBRARY_ID = "d3dmark"          # the program (data/benchmark_definitions.py); alone: which test it was is not known
# every graphics test in UL's list of editions (2026-12-31), the ones of the free Demo first; the CPU Profile, storage,
# stress and feature tests have no single graphics score
TESTS = tuple(("d3dmark_" + name.lower().replace(" ", "_"), name) for name in (
    "Steel Nomad", "Steel Nomad Light", "Solar Bay", "Solar Bay Extreme", "Time Spy", "Night Raid", "Fire Strike",
    "Speed Way", "Port Royal", "Time Spy Extreme", "Fire Strike Extreme", "Fire Strike Ultra", "Wild Life",
    "Wild Life Extreme"))
SAVED = re.compile(r"3DMark-([A-Za-z0-9]+)-(\d+)-(\d{14})\.3dmark-result", re.I)
FROM_FILE = "score read from 3DMark's result file"      # in a run's note: nobody typed it


def is_one(test_id: str) -> bool:
    return test_id == LIBRARY_ID or test_id in dict(TESTS)


def folder() -> Path:
    from PySide6.QtCore import QStandardPaths       # Documents may be moved (OneDrive)
    return Path(QStandardPaths.writableLocation(QStandardPaths.DocumentsLocation)) / "3DMark"


def saved_since(since: datetime, where: Optional[Path] = None) -> List[dict]:
    """The finished runs 3DMark saved from `since` on, oldest first: {test, name, score, file}. A test not in TESTS is
    left out."""
    ids, out = {name.replace(" ", "").lower(): (tid, name) for tid, name in TESTS}, []
    try:
        names = [p.name for p in (where or folder()).iterdir()]
    except OSError:
        return []
    for name in names:
        m = SAVED.fullmatch(name)
        test = m and ids.get(m[1].lower())
        try:
            if not test or not int(m[2]) or datetime.strptime(m[3], "%Y%m%d%H%M%S") < since.replace(microsecond=0):
                continue
        except ValueError:
            continue
        out.append((m[3], {"test": test[0], "name": test[1], "score": float(m[2]), "file": name}))
    return [run for _, run in sorted(out, key=lambda x: x[0])]


def name_test(db, session_id: int, test_id: str) -> None:
    """The session's record gets the test under its own name, with the program's version (once)."""
    used = (db.get_session_manifest(session_id) or {}).get("benchmarks") or []
    program = next((b for b in used if b.get("name") == LIBRARY_ID), None)
    if program and test_id in dict(TESTS) and not any(b.get("name") == test_id for b in used):
        db.add_manifest_benchmarks(session_id, [dict(program, name=test_id, display_name=f"3DMark {dict(TESTS)[test_id]}")])
