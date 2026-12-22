"""Owner, 2026-11-12: games in the library. A group is the game + build + resolution + preset level; ray tracing,
the upscaler and frame generation are shown next to each result, with filters."""

from app.library import compare, games
from tests.test_library_store import export, run

CP = ("Measured: the game's whole benchmark; Settings used: Resolution: 1920x1080, Preset: Custom, Upscaler: Off, "
      "Frame generation: Off, Ray tracing: Off, Game version: 2.5; Forced: upscaler {up}, ray_tracing {rt}, preset Ultra, "
      "frame_gen Off")
BL3 = ("Measured: the game's whole benchmark (110 s); Settings used: Resolution: 1920x1080, Quality preset: Ultra, "
       "Upscaler: not in the game's file, Ray tracing: not in the game's file; Forced: preset Ultra")


def test_group_and_options_from_the_run_note():
    g = games.game_settings("Cyberpunk 2077 built-in benchmark", CP.format(up="Off", rt="Off"), True)
    assert g == {"game": "cyberpunk 2077", "resolution": "1920x1080", "preset": "Ultra", "level": "Max",
                 "build": "2.5", "upscaler": "Off", "frame_gen": "Off", "ray_tracing": "Off"}
    bl3 = games.game_settings("Borderlands 3", BL3, True)
    assert bl3["level"] == "Max-1" and bl3["ray_tracing"] == "Off" and bl3["upscaler"] == "Off"
    assert games.game_settings("Borderlands 3", BL3, False) is None          # not its built-in benchmark
    assert games.game_settings("Some other game", BL3, True) is None


def _pkgs(up, rt, when="2026-11-12T16:54:14"):
    runs = [run("cyberpunk2077_builtin_benchmark", "game", s, note=CP.format(up=up, rt=rt), warm=w)
            for s, w in ((80.0, True), (90.0, False), (92.0, False))]
    from tests.test_library_store import pk
    e = export(runs=runs)
    e["session"]["created_at"] = when
    return pk.build_packages(e, now="2026-11-12T18:00:00")[0]


def test_games_measured_before_the_checked_line_stay_out():
    assert _pkgs("Off", "Off", when="2026-11-12T14:05:20") == []


def test_upscaling_and_rt_are_columns_not_other_tests():
    native, = _pkgs("Off", "Off")
    dlss, = _pkgs("DLSS Quality", "On")
    assert native["test"]["name"] == "Cyberpunk 2077 built-in benchmark - 1920x1080, Max (Ultra), build 2.5" or \
        native["test"]["name"].endswith("1920x1080, Max (Ultra), build 2.5")
    assert native["test"]["fingerprint"] == dlss["test"]["fingerprint"]       # one group
    assert compare._test_key(native) == compare._test_key(dlss)
    assert games.options_text(dlss).startswith("RT on, upscaler DLSS Quality, frame gen Off")
    both = [native, dlss]
    assert compare.filtered(both, upscaling="off") == [native] and compare.filtered(both, rt="on") == [dlss]


def test_a_game_result_is_shown_under_its_cpu_too():
    """Owner, 2026-11-13: a game compares processors as well as graphics cards."""
    from app.library import view
    gpu, = _pkgs("Off", "Off")
    shown = games.with_cpu([gpu])
    cpu = shown[1]["attribution"]
    assert len(shown) == 2 and cpu["part"] == "cpu" and cpu["part_key"] == gpu["attribution"]["linked"][0]["part_key"]
    assert shown[1]["package_id"] == gpu["package_id"] and gpu["attribution"]["part"] == "gpu"   # original untouched
    assert f"with {gpu['attribution']['linked'][0]['part_name']}" in games.options_text(gpu)
    assert f"with {gpu['attribution']['part_name']}" in games.options_text(shown[1])
    assert [p["key"] for p in view.parts(shown, {})["cpu"]] == [cpu["part_key"]]
    assert len(view.rows(shown, cpu["part_key"])) == 1
    labels = [label for _, label in compare.tests(shown)]
    assert any("- processors" in x for x in labels) and any("- graphics cards" in x for x in labels)
    assert compare.ranking(shown, compare._test_key(shown[1]))["parts"][0]["key"] == cpu["part_key"]


def test_results_screen_filters_games_and_shows_their_options(monkeypatch):
    """Owner 2026-12-22: Results had lost the ray tracing and upscaling filters, and Cyberpunk's 429 FPS with DLSS
    and frame generation x4 read as the plain "Max (Ultra)". Devices, Compare and Rank say it and filter by it."""
    from types import SimpleNamespace
    from PySide6.QtCore import QEvent
    from PySide6.QtWidgets import QApplication, QFrame, QLabel
    app = QApplication.instance() or QApplication([])      # kept: the page needs it
    from app.ui import results_page
    monkeypatch.setattr(results_page, "my_runs", lambda db: [])
    native, = _pkgs("Off", "Off", when="2026-11-13T10:00:00")
    dlss, = _pkgs("DLSS Quality", "Off", when="2026-11-14T10:00:00")
    native["package_id"], dlss["package_id"] = "native", "dlss"
    native["result"]["mean"], dlss["result"]["mean"] = 144.0, 429.0
    app_run = dict(native, package_id="app", test={"id": "blender", "name": "Blender", "unit": "points", "group": "gpu"})
    noted = dict(native, package_id="noted", test={"id": "doom", "name": "Doom Eternal", "unit": "FPS", "group": "game"})
    library = SimpleNamespace(results=[native, dlss, app_run, noted], names={}, load=lambda: None, _unit=lambda: "none")
    page = results_page.ResultsPage(library, lambda: None)
    page.kind = "gpu"
    assert not hasattr(page, "rt_filter")       # My runs: none
    def texts(n):
        QApplication.sendPostedEvents(None, QEvent.DeferredDelete)      # what was cleared is gone
        return [w.text() for w in page.stack.widget(n).widget().findChildren(QLabel)]
    page.show_view(1)                           # Apps or Games first (owner 2026-12-22); the filters are the games'
    assert [p.text() for p in page.kind_pills if p.isChecked()] == ["Apps"] and not hasattr(page, "rt_filter")
    assert "Blender" in texts(1) and not any("Cyberpunk" in t for t in texts(1))
    page.kind_pills[1].click()
    assert "Blender" not in texts(1) and "Doom Eternal" in texts(1)
    assert any("upscaler DLSS Quality" in t for t in texts(1))
    order = [page.views[1].itemAt(n) for n in range(page.views[1].count())]     # under the devices (owner 2026-12-22)
    cards, row = (next(n for n, i in enumerate(order) if i.layout() and i.layout().indexOf(w) >= 0)
                  for w in (page.device_cards[0], page.rt_filter))
    assert cards < row and isinstance(order[row + 1].widget(), QFrame)          # right above the results
    page.rt_filter.setCurrentIndex(page.rt_filter.findData("on"))               # the devices stay, whatever is left
    assert len(page.device_cards) == 1 and page.rt_filter.currentData() == "on"
    assert any("No result with the filters" in t for t in texts(1))
    page.rt_filter.setCurrentIndex(page.rt_filter.findData("off"))
    assert "Doom Eternal" not in texts(1)       # its options were not recorded: it passes no filter
    page.rt_filter.setCurrentIndex(page.rt_filter.findData(""))
    page.rank_by(compare._test_key(app_run))    # an app's Rank link shows the apps
    assert page.games is False and page.rank_rows and page.rank_key == compare._test_key(app_run)
    page.rank_by(compare._test_key(native))
    assert page.rank_rows[0][1].startswith("429") and any("upscaler DLSS Quality" in t for t in texts(3))
    page.up_filter.setCurrentIndex(page.up_filter.findData("off"))
    assert page.rank_rows[0][1].startswith("144")
    page.rt_filter.setCurrentIndex(page.rt_filter.findData("on"))       # none: said, no other test shown instead
    assert page.rank_key == compare._test_key(native) and any("No result of this game" in t for t in texts(3))
    # Compare: a device with nothing of the chosen kind is said, not compared as if the other were alone
    other = dict(app_run, package_id="other", attribution=dict(app_run["attribution"], part_key="gpu:b", part_name="B"))
    library.results.append(other)
    page.chosen = [native["attribution"]["part_key"], "gpu:b"]
    page.games, page.rt = True, ""
    page.show_view(2)
    assert "No result of this kind: B" in texts(2) and not any("ran on the same system" in t for t in texts(2))
    page.kind_pills[0].click()
    assert "Blender" in texts(2) and not any("No result" in t for t in texts(2))
