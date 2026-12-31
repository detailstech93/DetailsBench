"""The power a test ran on when its program is run by hand (3DMark, PugetBench...): the app does not watch such a run,
so it reads the charger, the power mode and Windows' power plan when it starts the program and again when the scores are
entered (owner 2026-12-31). Stored as the watched runs store them, so the report and the library say it the same way."""

import sys
from typing import Optional

PLAN = "Power plan"             # in a run's note
READ_AT = "Power read: when the program was started and when the scores were entered"


def read_power() -> dict:
    """{on_battery, mode, plan} now; None for what this PC does not tell (a desktop has no battery)."""
    from app.telemetry.sources import plugged, power_mode
    battery = None
    try:
        import psutil
        battery = psutil.sensors_battery()
    except Exception:
        pass
    on_charger = plugged(battery)
    plan = None
    if sys.platform == "win32":
        from app.environment.conditions import windows_plan_item
        plan = (windows_plan_item() or {}).get("value")
    return {"on_battery": None if on_charger is None else not on_charger, "mode": power_mode(on_charger is False),
            "plan": plan}


def metrics(start: dict, end: dict) -> dict:
    """The two readings as a watched run's metrics: {name: (value, unit)}."""
    from app.history import MODE_KEY, POWER_KEY
    out = {}
    if None not in (start["on_battery"], end["on_battery"]):
        out[POWER_KEY] = (50.0 * (start["on_battery"] + end["on_battery"]), "%")
    if None not in (start["mode"], end["mode"]):
        both = [start["mode"], end["mode"]]
        out.update({MODE_KEY.replace("_avg", "_min"): (min(both), ""), MODE_KEY.replace("_avg", "_max"): (max(both), ""),
                    MODE_KEY: (sum(both) / 2, "")})
    return out


def with_power(note: Optional[str], start: dict, end: dict) -> Optional[str]:
    """The run's note with the power plan and when the power was read."""
    plans = list(dict.fromkeys(p for p in (start["plan"], end["plan"]) if p))
    parts = [note, f"{PLAN}: {', then '.join(plans).replace(';', ',')}" if plans else None,
             READ_AT if plans or metrics(start, end) else None]
    return "; ".join(p for p in parts if p) or None


def plan_of(note) -> Optional[str]:
    return next((p[len(PLAN) + 2:] for p in str(note or "").split("; ") if p.startswith(PLAN + ": ")), None)
