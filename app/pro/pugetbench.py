"""PugetBench for Creators (Puget Systems): a benchmark for each of five applications, run by hand, the score
typed in.

Puget's user guide and their December 2025 release post (read through search results on 2026-10-19; the site is
behind a bot check): the benchmarks are free for personal use, but command-line (CLI) runs, turning off the upload
of results and local result logging are features of a paid license. So the free version is not automated here:
pressing its buttons for the owner would go around that license (owner's choice, 2026-10-19: typed score).
The free version may upload its results to Puget's site; that is PugetBench's own behaviour, not the app's.

The five applications, their benchmarks' own versions and the presets are the ones PugetBench 1.4.50 itself lists (its
"benchmarks" folder, read 2026-12-31). Each application's benchmark has a version of its own beside the program's, and
only scores of the same one can be compared: Premiere Pro's and DaVinci Resolve's 2.0 multiply the Overall Score by 1000,
their 1.x by 100.

The owner starts PugetBench from the Tests screen, runs one application in it, then types the Overall Score. It is stored as a MANUAL result under one test per application (each its own tile in the report). A test that
waits for a typed score only runs alone, never inside a run of several tests (app/catalog.py).
"""

import re
from typing import Optional

LIBRARY_ID = "pugetbench_creators"          # the scanned program (data/benchmark_definitions.py)
# test id, application shown, unit
TESTS = (("pugetbench_photoshop", "Photoshop", "points"), ("pugetbench_premiere_pro", "Premiere Pro", "points"),
         ("pugetbench_after_effects", "After Effects", "points"),
         ("pugetbench_lightroom_classic", "Lightroom Classic", "points"),
         ("pugetbench_davinci_resolve", "DaVinci Resolve", "points"))
PRESETS = ("Standard", "Extended", "Basic")


def test_for(application: str) -> Optional[str]:
    return next((tid for tid, app, _ in TESTS if app == application), None)


def name_of(test_id: str) -> Optional[str]:
    return next((f"PugetBench {app}" for tid, app, _ in TESTS if tid == test_id), None)


def name_test(db, session_id: int, test_id: str, version: Optional[str] = None) -> None:
    """The session's record gets the application's benchmark under its own name and version."""
    from app.manifest import name_test as add
    if name_of(test_id):
        add(db, session_id, LIBRARY_ID, test_id, name_of(test_id), version)


def version_in(text: str) -> Optional[str]:
    """1.0.7 of "Puget Bench for Photoshop Version 1.0.7"."""
    found = re.search(r"\d+(?:\.\d+)+", text or "")
    return found[0] if found else None


KEYS = ("Entered by", "PugetBench version", "Benchmark version", "Application version", "Preset", "Note")


def from_note(note) -> dict:
    """{key: value} of what note_text wrote."""
    parts = (p.partition(": ") for p in str(note or "").split("; "))
    return {k: v for k, sep, v in parts if sep and k in KEYS}


def group_settings(note) -> dict:
    """What makes it another test in the library: a preset other than Standard, a benchmark from 2.0 on (another score
    scale). Standard and 1.x are not named: the results before 2026-12-31 did not say them."""
    said = from_note(note)
    preset, major = said.get("Preset"), str(said.get("Benchmark version") or "1").split(".")[0]
    return {**({"puget_preset": preset} if preset and preset.lower() != "standard" else {}),
            **({"puget_major": major} if major != "1" else {})}


def note_text(puget_version: Optional[str], app_version: str = "", preset: str = "", note: str = "",
              benchmark_version: str = "") -> str:
    """"Key: value" parts joined by "; " (the report's details table reads them)."""
    parts = ["Entered by: you (typed from PugetBench's results screen)",
             f"PugetBench version: {puget_version or 'unknown'}"]
    if benchmark_version:
        parts.append(f"Benchmark version: {benchmark_version}")
    if app_version.strip():
        parts.append(f"Application version: {app_version.strip()}")
    if preset.strip():
        parts.append(f"Preset: {preset.strip()}")
    if note.strip():
        parts.append(f"Note: {note.strip()}")
    return "; ".join(p.replace(";", ",") for p in parts)
