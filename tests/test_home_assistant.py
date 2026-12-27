"""Whole-device power from a smart plug (owner, 2026-10-27) and the room's temperature (lab step 3 item 2,
2026-12-23) through Home Assistant."""

import io
import json
import urllib.error
from datetime import datetime, timedelta, timezone

import pytest

from app.library import view
from app.paths import load_settings
from app.telemetry import home_assistant as ha
from app.telemetry.sources import default_sources        # the real one: conftest replaces it in the module

STATES = [
    {"entity_id": "sensor.desk_plug_power", "state": "87.4", "attributes": {"unit_of_measurement": "W",
                                                                            "friendly_name": "Desk plug Power"}},
    {"entity_id": "sensor.heater_power", "state": "1.2", "attributes": {"unit_of_measurement": "kW",
                                                                        "friendly_name": "Air heater"}},
    {"entity_id": "sensor.nas_power", "state": "unavailable", "attributes": {"unit_of_measurement": "W"}},
    {"entity_id": "sensor.desk_plug_energy", "state": "12", "attributes": {"unit_of_measurement": "kWh"}},
    {"entity_id": "switch.desk_plug", "state": "on", "attributes": {}},
    {"entity_id": "sensor.office_temperature", "state": "24.1", "last_reported": "2026-12-23T12:00:00.123456+00:00",
     "attributes": {"unit_of_measurement": "°C", "friendly_name": "Office"}},
    {"entity_id": "sensor.attic", "state": "68", "attributes": {"unit_of_measurement": "°F", "friendly_name": "Attic"}},
]


def opener(seen):
    def open_(req, timeout):
        seen.append((req.full_url, req.get_header("Authorization"), timeout))
        if req.full_url.endswith("/api/states"):
            body = STATES
        else:
            body = next((s for s in STATES if req.full_url.endswith("/" + s["entity_id"])), None)
            if body is None:
                raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, None)
        return io.BytesIO(json.dumps(body).encode())
    return open_


def test_every_power_and_temperature_sensor_is_listed_by_name():
    seen = []
    plugs, rooms = ha.sensors("http://ha.local:8123/", "secret", opener(seen))
    assert rooms == [("sensor.attic", "Attic", 20.0), ("sensor.office_temperature", "Office", 24.1)]
    assert plugs == [("sensor.heater_power", "Air heater", 1200.0),
                       ("sensor.desk_plug_power", "Desk plug Power", 87.4),
                       ("sensor.nas_power", "sensor.nas_power", None)]
    assert seen == [("http://ha.local:8123/api/states", "Bearer secret", ha.TIMEOUT)]
    with pytest.raises(ValueError):
        ha.sensors("ha.local:8123", "secret", opener([]))


def test_the_plug_is_read_and_a_missing_one_is_said_without_the_token():
    src = ha.PlugSource("http://ha.local:8123", "secret", "sensor.desk_plug_power", opener([]))
    assert src.available()[0] and src.read() == {"plug_power": (87.4, "W")}
    ok, why = ha.PlugSource("http://ha.local:8123", "secret", "sensor.gone", opener([])).available()
    assert not ok and "sensor.gone" in why and "secret" not in why
    ok, why = ha.PlugSource("http://ha.local:8123", "secret", "sensor.nas_power", opener([])).available()
    assert not ok and "no power value" in why


NOON = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)


def test_the_room_is_asked_for_once_a_minute_also_after_a_failed_read():
    seen, clock, down = [], [0.0], []

    def open_(req, timeout):
        if down:
            seen.append("failed")
            raise OSError("network is down")
        return opener(seen)(req, timeout)
    src = ha.RoomSource("http://ha.local:8123", "secret", "sensor.office_temperature", open_, lambda: clock[0],
                        lambda: NOON)
    assert src.available()[0]
    assert [src.read() for _ in range(3)] == [{"room_temperature": (24.1, "°C")}] * 3 and len(seen) == 1
    clock[0], down[:] = 60.0, [1]
    with pytest.raises(OSError):
        src.read()
    clock[0] = 61.0
    assert src.read() == {} and len(seen) == 2          # neither the old value nor a wait every second
    clock[0], down[:] = 120.0, []
    assert src.read() == {"room_temperature": (24.1, "°C")}


def test_a_silent_thermometer_is_not_read():
    def source(after, entity="sensor.office_temperature"):
        return ha.RoomSource("http://ha.local:8123", "secret", entity, opener([]), now=lambda: NOON + after)
    ok, why = source(timedelta(hours=9)).available()        # reports only a change: steady, not silent
    assert ok and "its last report 9." in why
    ok, why = source(timedelta(hours=30)).available()
    assert not ok and "nothing for 30 hours" in why and "secret" not in why
    assert source(timedelta(days=9), "sensor.attic").available()[0]         # older Home Assistant: no last_reported


def test_the_picked_thermometer_joins_the_readings(tmp_path, monkeypatch):
    from app import paths
    from app.telemetry import sources
    assert sources._room_sources() == []
    for key, value in ((ha.URL_KEY, "http://ha.local:8123"), (ha.TOKEN_KEY, "secret"), (ha.ROOM_KEY, "sensor.attic")):
        paths.save_setting(paths.get_data_dir(), key, value)
    assert [s.entity for s in sources._room_sources()] == ["sensor.attic"]      # without a plug
    for system in ("win32", "linux"):
        assert any(isinstance(s, ha.RoomSource) for s in default_sources(system))


def test_reports_say_the_room_or_not_measured():
    from types import SimpleNamespace
    from app.run_report import _pc

    def run(avg, low, high):
        return {"metrics": {f"tel_room_temperature_{k}": {"value": v} for k, v in
                            (("avg", avg), ("min", low), ("max", high))}}

    def test(*runs):
        return SimpleNamespace(items=[{"name": "Power", "value": "plugged in", "ok": True}], env={}, kind="cpu",
                               done=list(runs))
    warm = test(run(24.0, 23.4, 24.5), run(25.0, 24.5, 25.2))
    assert '<td>Room temperature</td><td colspan="2">24.5 °C (23.4 to 25.2)</td>' in _pc(warm)
    assert "24.0 °C</td>" in _pc(test(run(24.0, 23.9, 24.1)))
    assert '<td colspan="2">not measured</td>' in _pc(test({"metrics": {}}))
    assert "22.0 °C (20.0 to 24.0)" in _pc(test({"metrics": {}}), [test(run(20.0, 20.0, 20.0)), test(run(24.0, 24.0, 24.0))])
    battery = SimpleNamespace(items=warm.items, env={}, kind="battery")
    assert "Room" not in _pc(battery)


def test_earlier_sessions_show_their_room_only_when_one_was_read():
    from types import SimpleNamespace
    from app.test_report import _before

    def page(now, then):
        done = [{"metrics": {"tel_room_temperature_avg": {"value": now}} if now else {}}]
        return _before(SimpleNamespace(
            mean=100.0, unit="points", lower=False, words=("faster", "slower"), done=done, cv=0.1, name="x", scores=[], export={"session": {}},
            verdict={"level": "trusted", "reasons": []},
            earlier={"earlier": [{"mean": 101.0, "created_at": "2026-12-01 10:00:00", "room": then}], "compare": {}}))
    assert '<th class="n">Room</th>' in page(24.1, 28.0) and "24.1 °C" in page(24.1, 28.0) and "28.0 °C" in page(24.1, 28.0)
    assert "24.1 °C" in page(24.1, None) and "Room" not in page(None, None)


def test_the_library_shows_the_room_and_says_when_it_differs():
    from app.library.compare import run_notes

    def pkg(room):
        return {"test": {"group": "cpu"}, "attribution": {}, "run": {},
                "result": {"metrics": {"tel_room_temperature_avg": {"mean": room}} if room else {}}}
    assert view.ran_with(pkg(24.12)) == ["room 24.1 °C"] and view.ran_with(pkg(None)) == []
    assert run_notes([pkg(21.0), pkg(27.2)]) == ["another room temperature: 21 to 27 °C"]
    assert run_notes([pkg(21.0), pkg(23.5)]) == run_notes([pkg(21.0), pkg(None)]) == []


def test_dialog_lists_the_sensors_and_saves_the_choice(tmp_path):
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from app.ui.plug_dialog import PlugDialog
    dialog = PlugDialog(tmp_path, fetch=lambda url, token: ha.sensors(url, token, opener([])))
    dialog.url.setText("http://ha.local:8123")
    dialog.token.setText("secret")
    dialog.load()
    assert dialog.plug.count() == 4 and "Desk plug Power: 87 W" in dialog.plug.itemText(2)
    assert "Office: 24.1 °C" in dialog.room.itemText(2) and dialog.room.currentData() == ""
    dialog.plug.setCurrentIndex(2)
    dialog.room.setCurrentIndex(2)
    dialog.load()                                       # a refresh keeps both choices
    dialog.save()
    assert ha.settings(tmp_path) == ("http://ha.local:8123", "secret", "sensor.desk_plug_power")
    assert ha.settings(tmp_path, ha.ROOM_KEY)[2] == "sensor.office_temperature"
    PlugDialog(tmp_path).turn_off()
    data = load_settings(tmp_path)[0]
    assert data[ha.ENTITY_KEY] == data[ha.ROOM_KEY] == ""


def test_part_results_show_the_whole_device_power():
    pkg = {"attribution": {"part": "system"}, "test": {},
           "result": {"metrics": {"cpu_stability": {"mean": 99.0}, "tel_plug_power_avg": {"mean": 310.2},
                                  "tel_plug_power_max": {"mean": 355.0}}}}
    assert view.stress_text(pkg) == "CPU steadiness 99.0%; whole device 310 W avg / 355 W max"


def test_report_table_has_the_plug_row_only_when_read():
    from app.report import _readings_rows
    with_plug = "".join(_readings_rows({"tel_plug_power_avg": {"mean": 310.4}, "tel_plug_power_max": {"max": 355.0}}))
    assert "Whole device power (smart plug)</td><td>310 W</td><td>355 W" in with_plug
    assert "smart plug" not in "".join(_readings_rows({}))


def test_reports_name_the_graphics_driver():
    """Owner 2026-12-27. Two cards: both named, which one the program used is not guessed."""
    from types import SimpleNamespace
    from app.run_report import _pc

    def page(gpus, mesa=None, kind="gpu", idle=False):
        manifest = {"environment": {"hardware": {"gpus": gpus, "os": {"kernel": "7.3.8"}}}, "conditions": {"mesa": mesa}}
        return _pc(SimpleNamespace(items=[], env={"cpu": "CPU"}, kind=kind, done=[], idle=lambda part: idle,
                                   export={"manifest": manifest}))
    row = '<td>Graphics driver</td><td colspan="2">'
    nvidia = {"name": "NVIDIA RTX", "driver": "621.47"}
    assert row + "621.47</td>" in page([nvidia])
    assert row + "621.47</td>" in page([nvidia, {"name": "Microsoft Remote Display Adapter", "driver": "10.0"}])
    assert row + "Intel 32.0 · NVIDIA RTX 621.47</td>" in page([{"name": "Intel", "driver": "32.0"}, nvidia])
    assert row + "amdgpu (kernel 7.3.8) · Mesa 26.3.2</td>" in page([{"name": "AMD", "driver_name": "amdgpu"}], "26.3.2")
    assert row + "not recorded</td>" in page([])
    assert row in page([nvidia], idle=True)                 # the test ran on the other card (Olares s251)
    assert "Graphics driver" not in page([nvidia], kind="cpu") and "Graphics driver" not in page([nvidia], kind="ai", idle=True)
