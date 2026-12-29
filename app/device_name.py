"""The device's name on its reports (owner 2026-12-24: the reports of two devices could not be told apart; vault "Plan -
device name on reports"). It is put in the hardware kept with each session, so a report made again says the same.

Which name, first one found: the one the owner gave on this device, the owner's name for it in the results library
(read from this PC's index of it, so the NAS can be off), the firmware's maker and model, the processor and graphics
card. Another unit of the same name in the library with the same kind of system: 4 characters of this unit's id follow.
Reads and writes only this PC's settings, never the library."""

import json
import logging
import re
import sqlite3
from contextlib import closing
from html import escape
from pathlib import Path
from typing import Mapping, Optional

logger = logging.getLogger(__name__)

SETTING = "device_name"         # settings.json: the owner's name; "" = asked, and the found name is used
KEY = "report_name"             # in the session's hardware
MAX = 40                        # a file name holds it, a test's name and the date (the phone reads up to 200)
REVISION = re.compile(r"\s+Rev\s*[\d.]+$", re.I)


def tidy(name: str) -> str:
    return re.sub(r"\s+", " ", str(name or "")).strip()[:MAX].strip()


def maker_in(maker: str, model: str) -> bool:
    """The model already starts with the maker: "Raspberry Pi" "Raspberry Pi 5", or its first word: "Radxa Computer Co.,
    Ltd." "Radxa Dragon Q8B" (owner 2026-12-28: a narrow column showed only the company). Not "Star Labs" "StarLite"."""
    maker, model = maker.lower(), model.lower()
    return model.startswith(maker) or model.split()[:1] == maker.split()[:1]


def firmware_name(hw: Mapping) -> str:
    """"GMKtec NucBox K10", the maker once ("Raspberry Pi 5 Model B"), or "" when the firmware names no model
    ("Default string", or "CWL" "CWL")."""
    from app.environment.hardware import is_placeholder
    d = hw.get("device") or {}
    maker, model = ("" if is_placeholder(d.get(k)) else str(d[k]).strip() for k in ("maker", "model"))
    if not model or maker.lower() == model.lower():
        return ""
    return tidy(REVISION.sub("", model if maker_in(maker, model) else f"{maker} {model}"))


def _chips(hw: Mapping) -> list:
    from app.library.attribution import clean_name, pick_gpu
    gpu = pick_gpu(hw)[0] or {}
    names = (clean_name((hw.get("cpu") or {}).get("name")), clean_name(gpu.get("name")))
    return list(dict.fromkeys(n for n in names if n))


def _system(hw_or_pc: Mapping) -> str:
    name = str((hw_or_pc.get("os") or {}).get("name") or "")
    return "windows" if "windows" in name.lower() else "other"


def _library(hw: Mapping, index: Optional[Path]) -> tuple:
    """(the owner's name for this device in the library or "", [(unit id, name, system)] of the other devices)."""
    if index is None or not Path(index).is_file():
        return "", []
    from app.library.attribution import system_part
    from app.library.index import SAME_UNIT, one_build, same_records
    try:
        with closing(sqlite3.connect(index)) as db:
            names = {one_build(k): n for k, n in db.execute("SELECT part_key, name FROM names ORDER BY path")}
            same = same_records(db)
            rows = db.execute("SELECT unit_id, json FROM packages WHERE unit_id NOT LIKE 'imported-%' "
                              "GROUP BY unit_id").fetchall()
        # the same device before its system was installed again is no second unit of its name (same_device.py)
        first = lambda unit: same.get(f"{SAME_UNIT}{unit}") or f"{SAME_UNIT}{unit}"
        of_key = lambda key: names.get(same.get(one_build(key)) or one_build(key))
        others = []
        for unit, text in rows:
            pc = json.loads(text)["pc"]
            if first(unit) != first(hw.get("unit_id")):
                others.append((unit, tidy(of_key(pc.get("system_key")) or firmware_name(pc)), _system(pc)))
        return tidy(of_key((system_part(hw) or {}).get("part_key"))), others
    except (sqlite3.Error, ValueError, KeyError, TypeError):
        logger.exception("Device names not read from the library's index")
        return "", []


def found(hw: Mapping, index: Optional[Path] = None) -> str:
    """The name without the owner's own one on this device."""
    return _library(hw, index)[0] or firmware_name(hw) or tidy(" + ".join(_chips(hw)))


def resolve(hw: Mapping, own: str = "", index: Optional[Path] = None) -> str:
    """The name the reports of this device carry."""
    named, others = _library(hw, index)
    name = tidy(own) or named or firmware_name(hw) or tidy(" + ".join(_chips(hw)))
    twin = any(n.lower() == name.lower() and s == _system(hw) for _, n, s in others)
    return f"{name} ({hw['unit_id'][:4]})" if name and twin and hw.get("unit_id") else name


def of(environment: Optional[Mapping]) -> str:
    """A session's device: the name kept with it, else (before 2026-12-24) the firmware's."""
    hw = (environment or {}).get("hardware")
    if not isinstance(hw, Mapping):
        return ""
    return str(hw.get(KEY) or "") or firmware_name(hw) or tidy(" + ".join(_chips(hw)))


def of_export(export: Mapping) -> str:
    return of((export.get("manifest") or {}).get("environment"))


def for_files(export: Mapping) -> str:
    """Only a name kept with the session: the reports of older ones keep their file names."""
    from app.report_set import safe_name
    hw = ((export.get("manifest") or {}).get("environment") or {}).get("hardware")
    name = hw.get(KEY) if isinstance(hw, Mapping) else None
    return safe_name(name) if name else ""


def titled(environment: Optional[Mapping], title: str) -> str:
    """The browser tab's title, not escaped."""
    name = of(environment)
    return f"{name} - {title}" if name else title


CSS = (".dev{border-left:4px solid #FFA51F;padding:2px 0 2px 14px;margin:0 0 14px}"
       ".devname{font-size:26px;font-weight:700;line-height:1.3;margin:0}"
       ".devline{color:#9BA1A9;font-size:13px;margin:2px 0 0}")


def header(environment: Optional[Mapping]) -> str:
    """The top of every report: the device's name, then its processor, graphics card, RAM and system."""
    name = of(environment)
    if not name:
        return ""
    env = {k: (v.get("value") if isinstance(v, Mapping) else v) for k, v in environment.items() if k != "hardware"}
    chips = _chips(environment["hardware"])
    ram = env.get("ram_gb")
    # the Raspberry Pi's processor is named as the board
    parts = [c for c in chips if not c.lower().startswith(name.lower())]
    parts += [f"{ram:.0f} GB RAM"] if isinstance(ram, (int, float)) else []
    parts += [str(env["os_name"])] if env.get("os_name") else []
    return (f'<div class="dev"><p class="devname">{escape(name)}</p>'
            f'<p class="devline">{escape(" · ".join(parts))}</p></div>')
