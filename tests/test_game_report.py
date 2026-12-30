"""A Steam game run from the Tests screen writes and opens its report (owner, 2026-10-23: Shadow of the Tomb Raider
ran, the game closed and no report came)."""

import sqlite3
from pathlib import Path
from types import SimpleNamespace

from app.automation.runner import RunSummary
from app.ui import reports_folder, run_tests


def _window(tmp_path, offered):
    return SimpleNamespace(db="db", status_label=SimpleNamespace(setText=lambda t: offered.append(t)),
                           tests_page=SimpleNamespace(offer_report=lambda fn: offered.append("offer")))


def test_a_stored_game_run_gets_its_report(tmp_path, monkeypatch):
    offered, opened, written = [], [], []
    monkeypatch.setattr(reports_folder, "folder", lambda window: tmp_path)
    monkeypatch.setattr(run_tests, "write_report",
                        lambda db, sid, folder: written.append((sid, folder)) or Path(folder) / "SOTTR.html")
    w = _window(tmp_path, offered)
    done = RunSummary(records=["one run"])
    assert run_tests.game_report(w, 37, done, opener=opened.append) == tmp_path / "SOTTR.html"
    assert written == [(37, tmp_path)] and opened == [tmp_path / "SOTTR.html"] and "offer" in offered
    assert w.last_report_path == tmp_path / "SOTTR.html"


def test_no_report_when_nothing_was_stored(tmp_path, monkeypatch):
    opened = []
    monkeypatch.setattr(reports_folder, "folder", lambda window: tmp_path)
    monkeypatch.setattr(run_tests, "write_report", lambda *a: (_ for _ in ()).throw(AssertionError("written")))
    w = _window(tmp_path, [])
    assert run_tests.game_report(w, None, RunSummary(records=["x"]), opener=opened.append) is None
    assert run_tests.game_report(w, 37, "failed: the game did not start", opener=opened.append) is None
    assert run_tests.game_report(w, 37, RunSummary(), opener=opened.append) is None and opened == []


def test_a_game_in_a_line_saves_its_report_but_only_the_general_one_opens(tmp_path, monkeypatch):
    """Owner 2026-12-21: each game's report is written and offered; it opens only for a game run alone."""
    opened, offered = [], []
    monkeypatch.setattr(reports_folder, "folder", lambda window: tmp_path)
    monkeypatch.setattr(run_tests, "write_report", lambda db, sid, folder: Path(folder) / "BL3.html")
    w = _window(tmp_path, offered)
    w.line_sessions = []
    monkeypatch.setattr(run_tests, "_report_root", lambda window, sid, folder: folder)
    assert run_tests.game_report(w, 41, RunSummary(records=["one run"]), opener=opened.append) == tmp_path / "BL3.html"
    assert opened == [] and "offer" in offered


def test_a_line_of_games_has_its_folder_from_its_first_game_on(tmp_path, monkeypatch):
    """Owner 2026-12-30 (TUF A15): the reports of a day-long line lay loose; the folder came only at its end."""
    from app.database import Database
    db, root, opened = Database(str(tmp_path / "r.db")), tmp_path / "reports", []
    monkeypatch.setattr(reports_folder, "folder", lambda window: root)
    w = _window(tmp_path, [])
    w.db, w.line_sessions = db, [{"title": "Far Cry 6", "passed": False}]       # one that stored no run came first
    sids = []
    for minute, name in enumerate(("cyberpunk2077_builtin_benchmark", "steam_397540")):
        sids.append(db.create_session(name))
        db.create_result(sids[-1], name, "game", 60 + minute, unit="fps", status="completed", run_index=1,
                         duration_seconds=90)
        with sqlite3.connect(str(tmp_path / "r.db")) as con:
            con.execute("UPDATE sessions SET created_at = ? WHERE id = ?", (f"2026-12-30 15:3{minute}:00", sids[-1]))
        run_tests.game_report(w, sids[-1], RunSummary(records=["one run"]), opener=opened.append)
        run_tests._line_session(w, sids[-1])
    assert [p.name for p in root.iterdir()] == ["2026-12-30_15-30-00_games"]
    folder = root / "2026-12-30_15-30-00_games"
    games = {"cyberpunk2077_builtin_benchmark_2026-12-30_15-30-00.html", "steam_397540_2026-12-30_15-31-00.html"}
    assert {p.name for p in folder.iterdir()} == games and opened == []
    w.status_label.text = lambda: ""
    summary = run_tests.line_summary(w, opener=opened.append)
    assert summary.parent == folder and opened == [summary]
    assert {p.name for p in folder.iterdir()} == games | {summary.name}         # the same files, not copies of them
