"""The warning before a game while the NVIDIA App changes game settings by itself (owner 2026-12-30)."""
import pytest

from app.environment import nvidia_app
from tests.test_game_cannot_run import line, qapp       # noqa: F401 (fixtures)

real = nvidia_app.optimizes_games


@pytest.fixture
def pc(tmp_path):
    exe = tmp_path / "pf" / "NVIDIA Corporation" / "NVIDIA App" / "CEF" / "NVIDIA App.exe"
    config = tmp_path / "local" / "NVIDIA Corporation" / "NVIDIA App" / "NvBackend" / "config.xml"
    for f in (exe, config):
        f.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    return {"LOCALAPPDATA": str(tmp_path / "local"), "ProgramFiles": str(tmp_path / "pf")}, config, exe


def test_the_switch_is_read_from_the_apps_own_file(pc):
    env, config, exe = pc
    text = ("<BackendConfiguration version='1.0'>\n  <Setting name='EnableUpdateTypeOPS' value='1' />\n"
            "  <Setting name='EnableAutomaticApplyOPS' value='%s' />\n</BackendConfiguration>\n")
    assert not real(env, "win32")                       # no file
    config.write_text(text % 1)
    assert real(env, "win32") and not real(env, "linux") and not real({}, "win32")
    config.write_text(text % 0)
    assert not real(env, "win32")
    for broken in ("", "<Backend", "<BackendConfiguration/>"):
        config.write_text(broken)
        assert not real(env, "win32")
    config.write_text(text % 1)
    exe.unlink()                                        # the NVIDIA App was taken off, its file stayed
    assert not real(env, "win32")


def answers(monkeypatch, *given):
    from app.ui import long_question
    shown, given = [], list(given)
    monkeypatch.setattr(long_question, "ask_buttons", lambda w, title, text, buttons, *a: shown.append(text) or given.pop(0))
    return shown


def test_a_game_asks_first_and_reads_again_once_it_is_off(line, monkeypatch):       # noqa: F811
    warned, p = line.rt.warned, line.prepared("high")
    now = [True]
    monkeypatch.setattr(nvidia_app, "optimizes_games", lambda: now[0])
    shown = answers(monkeypatch, None, "anyway", "again", None)
    assert warned(line.window, p) is None                                           # Cancel
    assert "NVIDIA App > Settings > Features" in shown[0] and "still on" not in shown[0]
    assert warned(line.window, p) is p                                              # Run anyway
    assert warned(line.window, p) is None and "still on" in shown[3]                # said off, and it was not
    from app.ui import long_question
    monkeypatch.setattr(long_question, "ask_buttons", lambda *a: now.clear() or now.append(False) or "again")
    assert warned(line.window, p) is p                                              # switched off: it goes on


def test_tests_that_are_not_games_never_ask(line, monkeypatch):                     # noqa: F811
    monkeypatch.setattr(nvidia_app, "optimizes_games", lambda: True)
    shown = answers(monkeypatch)
    p = line.rt.Prepared([], [], line.rt.RunChoice(1, 0, 0))
    assert line.rt.warned(line.window, p) is p and not shown


def test_the_phone_is_told_too(line, monkeypatch):                                  # noqa: F811
    from types import SimpleNamespace
    from app.remote.page import PAGE
    from app.ui import remote_control as rc
    monkeypatch.setattr(rc, "remote_entries", lambda entries: entries)
    line.window.tests_page = SimpleNamespace(entries=[line.game])
    ask = lambda: rc.cannot_run(line.window, [line.game.id], {line.game.id: {"resolution": "1920x1080", "quality": "high"}})
    assert ask() == {"texts": [], "others": False, "nvidia": ""}
    monkeypatch.setattr(nvidia_app, "optimizes_games", lambda: True)
    assert "NVIDIA App > Settings > Features" in ask()["nvidia"] and "d.ask.nvidia" in PAGE
