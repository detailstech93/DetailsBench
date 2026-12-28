"""The PCs the owner approved, passed on to the owner's other PCs (owner 2026-12-28: a new PC asked about every older one).

  <library>/approved/<that PC's short code>__<number>.json (and .json.sig)

Each PC writes its own list, signed with its key (app/library/signing.py), once the owner approved PCs in the window. A
list counts on another PC only when its writer was approved there, by its code: whoever can write to the share can add a
list of their own, and it stays without effect. A PC ticked without its code is on the list as such, and its own list
does not count. What a PC approved stays in its settings; the lists only set the window's ticks beforehand."""

import base64
import json
import logging
import re
from pathlib import Path
from typing import Iterable, List, Mapping, Optional

from app.library import signing
from app.library.package import content_hash

logger = logging.getLogger(__name__)
FORMAT = "detailsbench.library.approved"
FOLDER = "approved"
HAND = "library_known_by_hand"      # settings.json: the codes ticked without typing one
LEFT = "library_pcs_left"           # the codes left without a tick: not asked about again at the start
SHARE = "library_share_approved"    # the owner used the window here: this PC's list goes to the library


def short(code: str) -> str:
    """The code to type: the first 80 bits of the key's SHA-256, 16 letters and digits (no 0 or 1)."""
    try:
        raw = base64.b64decode(code.removeprefix("SHA256:") + "=")
    except ValueError:
        return ""
    text = base64.b32encode(raw[:10]).decode()
    return "-".join(text[i:i + 4] for i in range(0, 16, 4)) if len(raw) == 32 else ""


def typed(text: str) -> str:
    """A code as typed, written as short() writes it."""
    text = re.sub(r"[^A-Z0-9]", "", text.upper()).replace("0", "O").replace("1", "I")
    return "-".join(text[i:i + 4] for i in range(0, len(text), 4))


def _settings(data_dir: Path) -> dict:
    from app.paths import load_settings
    return load_settings(Path(data_dir))[0]


def _codes(data_dir: Path, key: str) -> List[str]:
    value = _settings(data_dir).get(key)
    return [c for c in value if isinstance(c, str)] if isinstance(value, list) else []


def by_hand(data_dir: Path) -> List[str]:
    return _codes(data_dir, HAND)


def left(data_dir: Path) -> List[str]:
    return _codes(data_dir, LEFT)


def _right(data) -> bool:
    return (isinstance(data, dict) and data.get("format") == FORMAT and isinstance(data.get("number"), int)
            and isinstance(data.get("pcs"), dict) and isinstance(data.get("by_hand"), list)
            and all(isinstance(v, list) for v in data["pcs"].values()) and data.get("hash") == content_hash(data))


def read(library: Path) -> dict:
    """{the code of the key that signed it: its newest list}; one that is not right or not signed is left out."""
    out = {}
    for f in sorted(Path(library).glob(f"{FOLDER}/*.json")):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        code = signing.signer(f, data["hash"]) if _right(data) else ""
        if not code.startswith("SHA256:"):
            logger.warning("Results library: %s/%s is not used: changed or not signed", FOLDER, f.name)
        elif data["number"] > out.get(code, {"number": 0})["number"]:
            out[code] = data
    return out


def voucher(pc: Mapping, lists: Mapping, trusted: Iterable[str]) -> Optional[tuple]:
    """(the code of the approved PC that has this one on its list, whether it was ticked there without a code); a list
    that has it by its code goes first."""
    found = [(code, pc["code"] in lists[code]["by_hand"]) for code in sorted(trusted)
             if code in lists and pc["code"] in lists[code]["pcs"].get(pc["unit"], [])]
    return min(found, key=lambda f: f[1], default=None)


def approve(data_dir: Path, pcs: List[Mapping], hand: Iterable[str], untouched: Iterable[str] = ()) -> None:
    """The owner's ticks, kept on this PC."""
    from app.paths import save_setting
    codes, hand = {p["code"] for p in pcs}, set(hand)
    for pc in pcs:
        signing.approve(data_dir, pc["unit"], pc["code"])
    save_setting(Path(data_dir), HAND, sorted((set(by_hand(data_dir)) - codes) | hand))
    save_setting(Path(data_dir), LEFT, sorted((set(left(data_dir)) | set(untouched)) - codes))
    save_setting(Path(data_dir), SHARE, True)


def proven(data_dir: Path, code: str) -> None:
    """The owner typed the code of a PC ticked here before without it."""
    from app.paths import save_setting
    save_setting(Path(data_dir), HAND, [c for c in by_hand(data_dir) if c != code])


def publish(library: Path, data_dir: Path) -> Optional[Path]:
    """This PC's list to the library when it is not there as it is now; nothing before the owner used the window here."""
    from app.library.store import _write_once
    if _settings(data_dir).get(SHARE) is not True:
        return None
    data = {"format": FORMAT, "pcs": signing.known(data_dir), "by_hand": sorted(by_hand(data_dir))}
    last = read(library).get(signing.own_code(data_dir), {"number": 0})
    if all(last.get(k) == v for k, v in data.items()):
        return None
    data["number"] = last["number"] + 1
    data["hash"] = content_hash(data)
    signature = signing.sign(data_dir, data["hash"])        # makes this PC's key when it has none yet
    if not signature:
        return None
    dest = Path(library) / FOLDER / f"{short(signing.own_code(data_dir))}__{data['number']:04d}.json"
    signing.write(dest, signature)
    _write_once(dest, data)
    return dest
