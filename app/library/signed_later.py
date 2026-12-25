"""The results written before the PCs signed theirs (385de6b), signed afterwards by one of the owner's PCs: one list
of each result's hash, with that PC's signature of the list, as Debian signs one list of its packages' checksums.

  <library>/signed/<time>__<unit>.json (and .json.sig)

It says "these results are unchanged since that day, by that PC", and is shown so: not that the PC that measured
signed them. A result in a list that has another hash is refused, unless its own PC signed it since (more runs)."""

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Mapping, Optional

from app.library import signing
from app.library.package import check, content_hash, safe_name

logger = logging.getLogger(__name__)
FORMAT = "detailsbench.library.signed"
FOLDER = "signed"


def wrong(data) -> Optional[str]:
    """Why this is not a list to use; None when it is one (its signature is checked apart)."""
    if not isinstance(data, dict) or data.get("format") != FORMAT or not isinstance(data.get("results"), dict) \
            or not isinstance(data.get("pc"), dict) or not data["pc"].get("unit_id"):
        return "not a list of signed results"
    return None if data.get("hash") == content_hash(data) else "changed after it was written"


def said(pc_name: str, day: str, code: str, unit_id: str, own: str, approved: Mapping) -> str:
    if code == own:
        return f"Signed later ({day}) by this PC"
    if code in approved.get(unit_id, []):
        return f"Signed later ({day}) by {pc_name}, which you approved"
    return f"Signed later ({day}) by a PC you have not approved yet"


def sign_older(library: Path, data_dir: Path, unit_id: str, write: bool = False) -> dict:
    """Lists the library's results that nobody signed, each compared with what this PC read first; with write=True the
    list goes to the library. Nothing is written when one result is not right. {"results", "problems", "file"}."""
    from app.library.index import LibraryIndex
    from app.library.store import _write_once, open_library
    from app.library.sync import INDEX
    library = open_library(library)
    index = LibraryIndex(Path(data_dir) / INDEX)
    problems = index.refresh(library)["skipped"]
    held = index.hashes()
    results, pc = {}, None
    for f in sorted(library.glob("packages/*/*/*.json")):
        rel = f.relative_to(library).as_posix()
        try:
            pkg = json.loads(f.read_text(encoding="utf-8"))
            why = check(pkg)
        except (OSError, ValueError):
            pkg, why = None, "cannot be read"
        if not why and held.get(rel) != pkg["hash"]:
            why = "not as this PC read it first"
        if why:
            problems.append(f"{rel}: {why}")
            continue
        if pkg["pc"]["unit_id"] == unit_id and (pc is None or pkg["created_at"] > pc[0]):
            pc = (pkg["created_at"], pkg["pc"])
        if not signing.signature_path(f).exists() and rel not in index.listed():
            results[rel] = pkg["hash"]
    if pc is None:
        problems.append("this PC has no result in the library: its name is not known")
    out = {"results": len(results), "problems": problems, "file": None}
    if problems or not results or not write:
        return out
    at = datetime.now().isoformat(timespec="seconds")
    data = {"format": FORMAT, "at": at, "pc": pc[1], "results": results}
    data["hash"] = content_hash(data)
    signature = signing.sign(data_dir, data["hash"])
    if not signature:
        problems.append("ssh-keygen did not sign")
        return out
    dest = library / FOLDER / f"{at.replace(':', '')}__{safe_name(unit_id)}.json"
    signing.write(dest, signature)
    _write_once(dest, data)
    out["file"] = str(dest)
    return out
