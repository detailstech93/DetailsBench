"""Whole-device power from a smart plug (owner, 2026-10-27) and the room's temperature (lab step 3 item 2,
2026-12-23), read through Home Assistant.

Any plug or thermometer Home Assistant shows works, whatever its brand (Shelly, Tuya, TP-Link, Zigbee...).
Sensors are only read: GET /api/states with a long-lived access token the owner pastes in. Settings (settings.json,
on this PC only, never in the library; app/notify.py uses the address and token too): plug_url, plug_token, plug_entity, room_entity. The token never goes into a
message. Scores are never corrected by the room: it is a condition of the test, shown next to it.
"""

import json
import time
import urllib.request
from urllib.parse import urlsplit
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, List, Optional, Tuple

URL_KEY, TOKEN_KEY, ENTITY_KEY, ROOM_KEY = "plug_url", "plug_token", "plug_entity", "room_entity"
TIMEOUT = 3
WATTS = {"W": 1.0, "kW": 1000.0}
DEGREES = ("°C", "°F")
ROOM_EVERY = 60         # seconds: a room changes slowly, one request a minute is enough
ROOM_OLD = 24 * 3600    # many battery thermometers report only a change: 9 hours of silence in a steady room (owner's,
                        # 2026-12-23). A lost one Home Assistant itself calls "unavailable"; this is for those it does not


class _SameHost(urllib.request.HTTPRedirectHandler):
    """urllib sends the token along to wherever an answer redirects; to another host it stays here (2026-12-27)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and urlsplit(newurl).hostname != urlsplit(req.full_url).hostname:
            new.remove_header("Authorization")
        return new


def open_url(req, timeout):
    """urlopen for a request that carries a token."""
    return urllib.request.build_opener(_SameHost).open(req, timeout=timeout)


def _get(url: str, token: str, path: str, opener: Callable = open_url):
    if not url.lower().startswith(("http://", "https://")):
        raise ValueError("the address must start with http:// or https://")
    req = urllib.request.Request(url.rstrip("/") + path, headers={"Authorization": f"Bearer {token}"})
    with opener(req, timeout=TIMEOUT) as res:
        return json.loads(res.read().decode("utf-8"))


def _watts(state: dict) -> Optional[float]:
    factor = WATTS.get((state.get("attributes") or {}).get("unit_of_measurement"))
    try:
        return float(state.get("state")) * factor if factor else None
    except (TypeError, ValueError):
        return None                     # "unavailable", "unknown"


def _celsius(state: dict) -> Optional[float]:
    unit = (state.get("attributes") or {}).get("unit_of_measurement")
    try:
        value = float(state.get("state")) if unit in DEGREES else None
    except (TypeError, ValueError):
        return None
    return (value - 32) * 5 / 9 if unit == "°F" and value is not None else value


Sensor = Tuple[str, str, Optional[float]]


def sensors(url: str, token: str, opener: Callable = open_url) -> Tuple[List[Sensor], List[Sensor]]:
    """([(entity id, name, watts now)] of every power sensor, the same in °C of every temperature sensor), by name."""
    power, heat = [], []
    for state in _get(url, token, "/api/states", opener):
        attrs = state.get("attributes") or {}
        unit = attrs.get("unit_of_measurement")
        if not state.get("entity_id", "").startswith("sensor.") or unit not in (*WATTS, *DEGREES):
            continue
        out, value = (power, _watts) if unit in WATTS else (heat, _celsius)
        out.append((state["entity_id"], attrs.get("friendly_name") or state["entity_id"], value(state)))
    return tuple(sorted(out, key=lambda s: s[1].lower()) for out in (power, heat))


def settings(data_dir: Path, entity: str = ENTITY_KEY) -> Tuple[str, str, str]:
    from app.paths import load_settings
    data = load_settings(data_dir)[0]
    return tuple(str(data.get(k) or "").strip() for k in (URL_KEY, TOKEN_KEY, entity))


class PlugSource:
    name = "smart plug (Home Assistant)"

    def __init__(self, url: str, token: str, entity: str, opener: Callable = open_url):
        self.url, self.token, self.entity, self.opener = url, token, entity, opener

    def _read(self) -> float:
        value = _watts(_get(self.url, self.token, f"/api/states/{self.entity}", self.opener))
        if value is None:
            raise RuntimeError(f"{self.entity} has no power value now")
        return value

    def available(self) -> Tuple[bool, str]:
        try:
            self._read()
        except Exception as e:
            return False, f"Home Assistant plug {self.entity} not read: {e}"
        return True, f"whole device power from {self.entity}"

    def read(self):
        return {"plug_power": (self._read(), "W")}


class RoomSource:
    """The room's temperature, asked for once a minute and repeated in between. A thermometer that has reported
    nothing for ROOM_OLD is not read (its last value would look measured); a failed read waits for the next minute."""
    name = "room temperature (Home Assistant)"

    def __init__(self, url: str, token: str, entity: str, opener: Callable = open_url,
                 clock: Callable[[], float] = time.monotonic,
                 now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)):
        self.url, self.token, self.entity, self.opener, self.clock, self.now = url, token, entity, opener, clock, now
        self._asked: Optional[float] = None
        self._value: Optional[float] = None
        self._age = 0.0

    def _read(self) -> float:
        state = _get(self.url, self.token, f"/api/states/{self.entity}", self.opener)
        value = _celsius(state)
        if value is None:
            raise RuntimeError(f"{self.entity} has no temperature now")
        reported = state.get("last_reported")       # moves with every report, also of the same value (from HA 2024.3)
        self._age = (self.now() - datetime.fromisoformat(reported)).total_seconds() if reported else 0.0
        if self._age > ROOM_OLD:
            raise RuntimeError(f"{self.entity} has reported nothing for {self._age / 3600:.0f} hours")
        return value

    def available(self) -> Tuple[bool, str]:
        try:
            self._value, self._asked = self._read(), self.clock()
        except Exception as e:
            return False, f"Home Assistant thermometer {self.entity} not read: {e}"
        return True, f"room temperature from {self.entity}, its last report {self._age / 3600:.1f} hours before"

    def read(self):
        if self._asked is None or self.clock() - self._asked >= ROOM_EVERY:
            self._asked, self._value = self.clock(), None
            self._value = self._read()
        return {} if self._value is None else {"room_temperature": (self._value, "°C")}
