"""Owner, 2026-11-12: games in the library. A group is the game + build + resolution + preset level; ray tracing,
the upscaler and frame generation are shown next to each result, with filters."""

import copy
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
    assert not any("usually differ" in t for t in texts(3))                     # one result: too little to say
    library.results += [dict(app_run, package_id=f"s{n}", pc=dict(app_run["pc"], unit_id=f"pc{n % 3}"),
                             result=dict(app_run["result"], runs=3, scores=[98, 100, 102])) for n in range(6)]
    app_run["result"]["power_mode"] = "Balanced"
    page.fill_rank()
    assert "· runs usually differ 2.0%, a noisy test" in texts(3)
    assert "Power mode: Balanced" in texts(3)                                   # owner 2026-12-24
    del library.results[4:]
    page.rank_by(compare._test_key(native))
    sets = [page.set_box.itemText(n) for n in range(page.set_box.count())]      # one set of options at a time
    assert page.rank_rows[0][1].startswith("144") and len(sets) == 2 and sets[0].endswith("native")
    page.set_box.setCurrentIndex(1)
    assert page.rank_rows[0][1].startswith("429") and any("upscaler DLSS Quality" in t for t in texts(3))
    page.rank_by(compare._test_key(dlss), games.option_set(dlss))       # a result's Rank link opens on its options
    assert page.set_box.currentIndex() == 1
    # Compare with one device: its game on each set of options, against native
    page.chosen = [native["attribution"]["part_key"]]
    page.show_view(2)
    assert any(t.startswith("+198% vs ") for t in texts(2)) and any("upscaler DLSS Quality" in t for t in texts(2))
    page.kind_pills[0].click()                  # its apps ran on one system: said why nothing is compared
    assert results_page.ONE_DEVICE_APPS in texts(2)
    page.kind_pills[1].click()
    # Compare: a device with nothing of the chosen kind is said, not compared as if the other were alone
    other = dict(app_run, package_id="other", attribution=dict(app_run["attribution"], part_key="gpu:b", part_name="B"))
    library.results.append(other)
    page.chosen = [native["attribution"]["part_key"], "gpu:b"]
    page.games, page.rt = True, ""
    page.show_view(2)
    assert "No result of this kind: B" in texts(2) and not any("ran on the same system" in t for t in texts(2))
    page.kind_pills[0].click()
    assert "Blender" in texts(2) and not any("No result" in t for t in texts(2))
    assert not any("not the same test" in t for t in texts(2))
    other["test"], app_run["test"] = dict(other["test"], version="9.9"), dict(app_run["test"], version="9.8")
    page.fill_compare()
    assert "another benchmark version: not the same test" in texts(2)


def _game(key, mean, rt="Off", up="Off", fg="Off", when="2026-12-01T10:00:00"):
    p, = _pkgs("Off", "Off", when=when)
    p = copy.deepcopy(p)
    p["package_id"] = f"{key}{rt}{up}{fg}{when}"
    p["attribution"].update(part_key=key, part_name=key.upper())
    p["test"]["settings"]["game"].update(ray_tracing=rt, upscaler=up, frame_gen=fg)
    p["result"]["mean"] = mean
    return p


def test_two_devices_compare_only_on_the_same_options():
    """Owner 2026-12-22: ray tracing on against off read "666% faster". The same options only, also when that
    result is the older one; DLSS against FSR of the same quality is compared, to see AMD against NVIDIA."""
    a = [_game("a", 100), _game("a", 50, rt="On", when="2026-12-09T10:00:00"),
         _game("a", 150, up="DLSS Quality"), _game("a", 300, up="DLSS Quality", fg="DLSS x2")]
    b = [_game("b", 80), _game("b", 120, up="FSR 1.0 Quality"), _game("b", 130, up="FSR Performance"),
         _game("b", 240, up="FSR Quality", fg="FSR x2")]
    rows = [r for r in compare.compare(a + b, ["a", "b"])["rows"] if r["all"]]
    assert [(games.set_name(r["options"]), [c["mean"] for c in r["cells"]]) for r in rows] == [
        ("RT off, native", [100, 80]), ("RT off, upscaler Quality", [150, 120]),
        ("RT off, upscaler Quality, frame gen x2", [300, 240])]
    assert "DLSS Quality" in rows[1]["cells"][0]["options"] and "FSR 1.0 Quality" in rows[1]["cells"][1]["options"]
    # nothing shared, or not recorded: no row of both
    unknown = _game("b", 80)
    unknown["test"]["settings"]["game"]["ray_tracing"] = None
    assert not any(r["all"] for r in compare.compare([a[1], b[0]], ["a", "b"])["rows"])
    assert not any(r["all"] for r in compare.compare([a[0], unknown], ["a", "b"])["rows"])
    # a ranking is one set of options, native without ray tracing first
    first = compare.ranking(a + b, compare._test_key(a[0]))
    assert [c["mean"] for c in first["rows"][0]["cells"]] == [100, 80] and len(first["sets"]) == 5
    fg = compare.ranking(a + b, compare._test_key(a[0]), options=games.option_set(a[3]))
    assert [c["mean"] for c in fg["rows"][0]["cells"]] == [300, 240]


def test_one_device_shows_its_options_side_by_side():
    mine = [_game("a", 100), _game("a", 150, up="DLSS Quality"), _game("a", 40, rt="On"),
            _game("a", 80, rt="On", up="DLSS Quality")]
    card, = compare.options_compare(mine)
    assert [(x["name"], x["against"], x["diff"] and round(x["diff"])) for x in card["lines"]] == [
        ("RT off, native", "", None), ("RT off, upscaler DLSS Quality", "RT off, native", 50),
        ("RT on, native", "RT off, native", -60), ("RT on, upscaler DLSS Quality", "RT on, native", 100)]
    assert compare.options_compare(mine[:1]) == []


def test_results_screen_says_when_the_options_differ(monkeypatch):
    from types import SimpleNamespace
    from PySide6.QtWidgets import QApplication, QLabel
    app = QApplication.instance() or QApplication([])      # kept: the page needs it
    from app.ui import results_page
    monkeypatch.setattr(results_page, "my_runs", lambda db: [])
    library = SimpleNamespace(results=[_game("a", 100, rt="On"), _game("b", 80)], names={}, load=lambda: None,
                              _unit=lambda: "none")
    page = results_page.ResultsPage(library, lambda: None)
    page.chosen, page.games = ["a", "b"], True
    page.show_view(2)
    said = [w.text() for w in page.stack.widget(2).widget().findChildren(QLabel)]
    assert any("the options differ" in t and "A: RT on, native" in t and "B: RT off, native" in t for t in said)
    assert not any("faster</b>" in t for t in said)
    row = {"cells": [{"mean": 39.0}, {"mean": 36.0}], "lower_is_better": False, "no_best": True}
    assert results_page.faster_text(row, ["A", "B"]) == "A <b>8% more</b>"      # power drawn: not faster


def test_windows_against_linux_only_on_one_device(monkeypatch):
    """Owner 2026-12-22: between two devices each OS on its own; Windows against Linux on the same device."""
    from types import SimpleNamespace
    from PySide6.QtWidgets import QApplication, QLabel
    app = QApplication.instance() or QApplication([])      # kept: the page needs it
    from app.ui import results_page
    def on(p, os, device, unit):
        p["attribution"]["context"] = dict(p["attribution"].get("context") or {}, os=os)
        p["pc"].update(system_key=device, unit_id=unit)
        p["package_id"] += os + device
        return p
    win, lin = on(_game("a", 40), "Windows 11", "system:geekom", "u1"), on(_game("a", 30), "Fedora", "system:geekom", "u2")
    far = on(_game("b", 80), "Bazzite", "system:bc250", "u3")
    assert not any(r["all"] for r in compare.compare([win, far], ["a", "b"])["rows"])
    row, = compare.device_systems([win, lin, far])
    assert [c["mean"] for c in row["cells"]] == [40, 30] and games.set_name(row["options"]) == "RT off, native"
    # the same part in another device, or other options: not the same device or test
    assert compare.device_systems([win, on(_game("a", 30), "Fedora", "system:other", "u4")]) == []
    assert compare.device_systems([win, on(_game("a", 30, rt="On"), "Fedora", "system:geekom", "u2")]) == []
    monkeypatch.setattr(results_page, "my_runs", lambda db: [])
    library = SimpleNamespace(results=games.with_cpu([win, lin]), names={}, load=lambda: None, _unit=lambda: "none")
    page = results_page.ResultsPage(library, lambda: None)
    page.chosen, page.games = ["a"], True
    page.show_view(2)
    said = [w.text() for w in page.stack.widget(2).widget().findChildren(QLabel)]
    assert said.count("Windows") == said.count("Linux") == 1 and any("<b>33% faster</b>" in t for t in said)


def test_two_devices_compare_on_everything_they_ran():
    """Owner 2026-12-23: Olares One against GEEKOM A5 showed four stress readings, not their processors' and cards'
    tests, which are kept under those parts."""
    def ran(device, part, test_id, mean):
        p = _game(f"{part}:{device}", mean)
        p["test"].update(id=test_id, name=test_id, group="cpu")
        p["test"]["settings"].pop("game")
        p["attribution"].update(part=part, test_id=test_id)
        p["pc"].update(system_key=f"system:{device}", unit_id=device)
        p["package_id"] = f"{device}{part}{test_id}"
        return p
    results = [ran("one", "cpu", "blender", 100), ran("one", "gpu", "gravity", 50),
               ran("two", "cpu", "blender", 80), ran("two", "gpu", "gravity", 60), ran("two", "cpu", "zip", 9)]
    results.append(dict(results[1], attribution=dict(results[1]["attribution"], part="cpu", paired="GPU"),
                        result=dict(results[1]["result"], mean=1)))         # a copy under the CPU is not counted
    found = compare.compare(results, ["system:one", "system:two"], {"system:one": "One", "system:two": "Two"})
    assert [p["name"] for p in found["parts"]] == ["One", "Two"]
    assert [(r["test"], [c["mean"] for c in r["cells"]]) for r in found["rows"] if r["all"]] == [
        ("blender", [100, 80]), ("gravity", [50, 60])]
    # one part alone still holds only its own
    assert [r["test"] for r in compare.compare(results, ["cpu:one", "cpu:two"])["rows"] if r["all"]] == ["blender"]


def test_psycho_and_overdrive_are_not_on():
    """Path tracing takes far more than Ultra: a result with it never lines up with one of the other levels."""
    from app.library import games
    def of(rt, used="Ray tracing: True, Path tracing: False"):
        note = f"Settings used: Resolution: 1920x1080, Preset: Ultra, {used}, Game version: 2.51; Forced: preset Ultra" + (
            f", ray_tracing {rt}" if rt else "")
        return games.game_settings("Cyberpunk 2077 built-in benchmark", note, True)["ray_tracing"]
    assert [of(x) for x in ("Low", "Ultra", "Psycho")] == ["On", "On", "Psycho"]
    drawn = "Ray tracing: False, Path tracing: True"            # what the game reports with path tracing
    assert of("Overdrive", drawn) == of("", drawn) == "Overdrive"
    assert of("Off", "Ray tracing: False, Path tracing: False") == "Off"
    sets = {games.option_set({"test": {"settings": {"game": {"ray_tracing": x, "upscaler": "Off", "frame_gen": "Off"}}}})
            for x in ("On", "Psycho", "Overdrive")}
    assert len(sets) == 3
    pkg = {"test": {"settings": {"game": {"ray_tracing": "Overdrive"}}}}
    assert games.passes(pkg, rt="on") and not games.passes(pkg, rt="off")
