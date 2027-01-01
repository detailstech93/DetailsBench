"""This PC's index of the results library: a SQLite file next to the database, built from the library's files.

Fast to search and compare, and still there when the NAS or cloud folder is offline. It is only a copy: it can be
rebuilt from the folder at any time. Each file's size and change time are kept, so a refresh reads only new or
changed files; "Refresh" reads every file again, as an edit or a damaged disk can leave the size and time as they were.

A result is written once. One that was edited, cut or lost afterwards is not taken: the numbers this PC read first
stay, and it is listed until its file is right again. Its own hash shows an edit or damage, not an edit by someone
who also made the hash again: that one is seen on each PC that had read the result before, by the hash it kept, and
on every PC by the result's signature (app/library/signing.py), when it has one.
"""

import json
import re
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

from app.library import signed_later, signing
from app.library.package import check, completes
from app.pro import pugetbench, threedmark
from app.units import canonical
from app.library.store import open_library
from app.trust import verdict_today
from data.test_catalog import TEST_PARTS

_reading = threading.Lock()       # one reading of the library at a time: the app's start has two that may meet
IMPORTED = "system:imported:"     # the devices of results imported from the videos' sheets (2026-11-13)

SCHEMA = """
CREATE TABLE IF NOT EXISTS packages (
    package_id TEXT PRIMARY KEY, path TEXT NOT NULL, unit_id TEXT, session_id INTEGER, test_id TEXT,
    part TEXT, part_key TEXT, part_name TEXT, variant TEXT, ranked INTEGER, mean REAL, runs INTEGER,
    created_at TEXT, json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS events (path TEXT PRIMARY KEY, package_id TEXT NOT NULL, action TEXT NOT NULL,
    at TEXT, reason TEXT, by TEXT);
CREATE TABLE IF NOT EXISTS names (path TEXT PRIMARY KEY, part_key TEXT NOT NULL, name TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS same (path TEXT PRIMARY KEY, part_key TEXT NOT NULL, same_as TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS signed (path TEXT PRIMARY KEY, code TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS listed (list TEXT NOT NULL, path TEXT NOT NULL, hash TEXT NOT NULL, code TEXT NOT NULL,
    at TEXT, pc TEXT NOT NULL, PRIMARY KEY (list, path));
CREATE TABLE IF NOT EXISTS seen (path TEXT PRIMARY KEY, size INTEGER, mtime REAL);
CREATE TABLE IF NOT EXISTS trouble (path TEXT PRIMARY KEY, why TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS info (key TEXT PRIMARY KEY, value TEXT);
"""


NO_NAME = {"default string", "to be filled by o.e.m.", "system product name", "system manufacturer", "o.e.m."}


def device_name(pc: dict) -> str:
    """The device a result ran on, by its firmware's maker and model, leaving out placeholder words ("Default string"
    on the BC-250); else its unit id."""
    from app.device_name import maker_in
    d = pc.get("device") or {}
    words = [x for x in (d.get("maker"), d.get("model")) if x and x.strip().lower() not in NO_NAME]
    if len(words) == 2 and maker_in(*words):
        words = words[1:]
    return " ".join(words) or pc.get("unit_id") or ""


def file_as_today(pkg: dict) -> None:
    """A 3DMark score that counts the processor too, stored under the graphics card before 2026-12-31, belongs to the
    whole PC. Done at each reading: the file stays as it was written."""
    a, key = pkg["attribution"], pkg["pc"].get("system_key")
    test = pkg["test"]["id"]
    if test.startswith("d3dmark_") and a.get("part") == "gpu" and key and TEST_PARTS.get(test, {}).get("part") == "system":
        card = {k: a.get(k) for k in ("part", "part_key", "part_name", "variant", "context")}
        os_name = (a.get("context") or {}).get("os")
        pkg["attribution"] = dict(a, part="system", part_key=key, part_name=device_name(pkg["pc"]), variant=None,
                                  context={"bios": (pkg["pc"].get("device") or {}).get("bios"), "os": os_name},
                                  linked=[card] + list(a.get("linked") or []))


def was_test(pkg: dict, test_id: str) -> Optional[str]:
    """The day ("2026-12-31") this result's test was corrected from that one (app/ui/run_tests.py enter_scores), or None."""
    name = pugetbench.name_of(test_id) or dict(threedmark.TESTS).get(test_id) or (
        "not named" if test_id == threedmark.LIBRARY_ID else None)
    said = "; ".join(pkg["result"].get("corrected") or ()) if name else ""
    days = re.findall(rf"Corrected ([\d-]+): (?:[^;]*, )?the test was {re.escape(name)}(?:,| \(replaces)", said) if name else []
    return days[-1] if days else None


def renamed(results: List[dict]) -> Dict[str, dict]:
    """{package id: a delete event} for the results whose test was corrected: the same runs are in the library under
    the right test (3DMark's Solar Bay, owner 2026-12-31). Nothing is written: the old file stays as it was."""
    by_session: Dict[tuple, list] = {}
    for p in results:
        by_session.setdefault((p["pc"].get("unit_id"), (p.get("session") or {}).get("id")), []).append(p)
    out = {}
    for group in by_session.values():
        for new in (p for p in group if p["result"].get("corrected")):
            for old in group:
                day = old is not new and was_test(new, old["test"]["id"])
                back = day and was_test(old, new["test"]["id"])      # corrected there and back: the one that says more
                if day and not (back and len(old["result"]["corrected"]) > len(new["result"]["corrected"])):
                    out[old["package_id"]] = {"action": "delete", "at": day, "by": new["pc"].get("unit_id"),
                                              "reason": f"The test was corrected to {new['test']['name']}"}
    return out


def _plain(name: Optional[str]) -> str:
    """Letters and digits only: the sheets' "AMD Bc -250" is the BC-250's "AMD BC-250"."""
    return "".join(ch for ch in (name or "").lower() if ch.isalnum())


def one_build(key: Optional[str]) -> Optional[str]:
    """A build's key without its card's memory size: the BC-250's is a BIOS setting (512 MB, then 6 GB), and the same
    board was listed as two devices (owner, 2026-12-23). The unit and the card itself stay in the key."""
    m = re.match(r"(system:build:.+:gpu:[^:]+:[^:]+:[^:]+):[^:]+$", key or "")
    return m.group(1) if m else key


SAME_UNIT = "unit:"         # a same-device record between two unit ids: a system installed again (same_device.py)


def same_records(db) -> Dict[str, str]:
    """{device key, or "unit:" and a unit id: the one it is}, the newest record of each; "" takes it back."""
    out = {}
    for key, same_as in db.execute("SELECT part_key, same_as FROM same ORDER BY path"):
        out[one_build(key)] = one_build(same_as)
    return out


def name_memory(pkg: dict, names: Dict[str, str]) -> None:
    """Say it is RAM ("15 GB" alone in a list said nothing, owner 2026-12-23). Where the modules could not be read
    (Linux) the size is what the system can use, and it is no part to know again: the StarLite's and the BC-250's
    were listed as one, so there it is that device's RAM."""
    a, device = pkg["attribution"], pkg["pc"].get("system_key") or pkg["pc"].get("unit_id")
    size = a.get("part_name") or ""
    if (a.get("part_key") or "").endswith(":?:?"):
        a["part_key"] += f":{device}"
        size = f"{size} usable ({names.get(device) or device_name(pkg['pc'])})"
    a["part_name"] = f"RAM {size}"


def same_devices(systems) -> Dict[str, str]:
    """{imported device's key: the measured device's key} when an imported device has the name of exactly one measured
    device, so both are one device in the library (owner, 2026-11-15: the K10 was listed twice, once with the video
    imports). Nothing in the library's files changes."""
    measured: Dict[str, set] = {}
    imported = []
    for key, name in systems:
        if key.startswith(IMPORTED):
            imported.append((key, name))
        else:
            measured.setdefault(_plain(name), set()).add(key)
    return {key: next(iter(measured[n])) for key, name in imported
            for n in [_plain(name)] if n and len(measured.get(n, ())) == 1}


def original_back(new: dict, held: dict) -> bool:
    """`held` is one of the six results whose verdict was changed in the library for one evening (e2cccc8), `new` its
    original, put back on 2026-12-26: the same but for the verdict."""
    def rest(p):
        return {**p, "hash": None, "result": {k: v for k, v in p["result"].items()
                                              if k not in ("trust", "trust_reasons", "rejudged")}}
    return bool(held["result"].get("rejudged")) and "rejudged" not in new["result"] and rest(new) == rest(held)


class LibraryIndex:
    def __init__(self, path: Path):
        self.path = Path(path)
        with self._db() as db:
            db.executescript(SCHEMA)

    @contextmanager
    def _db(self):
        """One connection per use, committed and closed after it."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path)
        # many new files outgrew SQLite's 2 MB of memory, and it shut out every reader until the reading of the NAS
        # ended: the window stood still on Approve (Olares, 2026-12-29). Kept in memory, only the end locks, briefly
        conn.execute("PRAGMA cache_spill = OFF")
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def refresh(self, library: Path, every: bool = False) -> dict:
        """Reads the library's new and changed files, or every file. {"added", "events", "skipped": [why]}."""
        library = open_library(library)
        added, events, trouble = 0, 0, {}
        with _reading, self._db() as db:
            seen = {} if every else {p: (s, m) for p, s, m in db.execute("SELECT path, size, mtime FROM seen")}
            for (path,) in db.execute("SELECT path FROM trouble"):
                seen.pop(path, None)                # read again until it is right
            held = {pid: (path, text) for pid, path, text in db.execute("SELECT package_id, path, json FROM packages")}
            codes = dict(db.execute("SELECT path, code FROM signed"))
            self._read_lists(db, library, seen, trouble)
            listed = {}
            for path, hash_ in db.execute("SELECT path, hash FROM listed"):
                listed.setdefault(path, set()).add(hash_)
            files = (sorted(library.glob("packages/*/*/*.json")) + sorted(library.glob("events/*.json"))
                     + sorted(library.glob("names/*.json")) + sorted(library.glob("same/*.json")))
            for f in files:
                rel = f.relative_to(library).as_posix()
                try:
                    st = f.stat()
                except OSError:
                    continue
                if seen.get(rel) == (st.st_size, st.st_mtime):
                    continue
                try:
                    data = json.loads(f.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    trouble[rel] = "cannot be read"
                    continue
                if rel.startswith("names/"):
                    if not isinstance(data, dict) or not data.get("part_key"):
                        trouble[rel] = "not a name"
                        continue
                    db.execute("INSERT OR REPLACE INTO names VALUES (?, ?, ?, ?)",
                               (rel, data["part_key"], data.get("name"), data.get("at")))
                elif rel.startswith("same/"):
                    if not isinstance(data, dict) or not data.get("part_key"):
                        trouble[rel] = "not a same-device record"
                        continue
                    db.execute("INSERT OR REPLACE INTO same VALUES (?, ?, ?, ?)",
                               (rel, data["part_key"], data.get("same_as"), data.get("at")))
                elif rel.startswith("events/"):
                    if not isinstance(data, dict) or data.get("action") not in ("delete", "restore", "use"):
                        trouble[rel] = "not a delete, restore or use"
                        continue
                    db.execute("INSERT OR REPLACE INTO events VALUES (?, ?, ?, ?, ?, ?)",
                               (rel, data.get("package_id"), data["action"], data.get("at"), data.get("reason"),
                                data.get("by")))
                    events += 1
                else:
                    why = check(data) if isinstance(data, dict) else "not a package"
                    first = json.loads(held[data["package_id"]][1]) if not why and data["package_id"] in held else None
                    if first and first["hash"] != data["hash"] and not completes(data, first) \
                            and not original_back(data, first):
                        why = "changed after this PC first read it"
                    code = "" if why else signing.signer(f, data["hash"])
                    if code == signing.WRONG:
                        why = signing.WRONG
                    elif not why and code in ("", signing.UNCHECKED) and listed.get(rel, {data["hash"]}) != {data["hash"]}:
                        why = "changed after it was signed"
                    elif not why and first and first["hash"] != data["hash"] and code != signing.UNCHECKED \
                            and codes.get(held[data["package_id"]][0], "") not in ("", signing.UNCHECKED, code):
                        why = "changed without the signature of the PC that wrote it"
                    if why:
                        trouble[rel] = why
                        continue
                    a, r = data["attribution"], data["result"]
                    db.execute("INSERT OR REPLACE INTO signed VALUES (?, ?)", (rel, code))
                    db.execute("INSERT OR REPLACE INTO packages VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                               (data["package_id"], rel, data["pc"]["unit_id"], data["session"]["id"],
                                data["test"]["id"], a.get("part"), a.get("part_key"), a.get("part_name"),
                                a.get("variant"), int(bool(a.get("ranked"))), r.get("mean"), r.get("runs"),
                                data.get("created_at"), json.dumps(data, ensure_ascii=False)))
                    added += not first or first["hash"] != data["hash"]
                db.execute("INSERT OR REPLACE INTO seen VALUES (?, ?, ?)", (rel, st.st_size, st.st_mtime))
            there = {f.relative_to(library).as_posix() for f in files}
            gone = [(path,) for path, _ in held.values() if path not in there]
            lost = [(path,) for (path,) in db.execute("SELECT DISTINCT list FROM listed") if not (library / path).exists()]
            if db.execute("SELECT 1 FROM info WHERE key = 'library' AND value != ?", (str(library),)).fetchone():
                db.executemany("DELETE FROM packages WHERE path = ?", gone)     # another folder was chosen
                db.executemany("DELETE FROM seen WHERE path = ?", gone)
                db.executemany("DELETE FROM listed WHERE list = ?", lost)
                db.executemany("DELETE FROM seen WHERE path = ?", lost)
            else:
                trouble.update((path, "its file is gone from the library") for (path,) in lost)
                trouble.update((path, "its file is gone from the library") for (path,) in gone)
            db.execute("DELETE FROM trouble")
            db.executemany("INSERT INTO trouble VALUES (?, ?)", sorted(trouble.items()))
            db.execute("INSERT OR REPLACE INTO info VALUES ('library', ?)", (str(library),))
            db.execute("INSERT OR REPLACE INTO info VALUES ('refreshed_at', ?)",
                       (datetime.now().isoformat(timespec="seconds"),))
        return {"added": added, "events": events, "checked": sum(p.startswith("packages/") for p in there), "skipped": [f"{p}: {why}" for p, why in sorted(trouble.items())]}

    def _read_lists(self, db, library: Path, seen: dict, trouble: dict) -> None:
        """The lists of results signed later, before the results: a result this PC holds with another hash than a new
        list's is read again."""
        for f in sorted(library.glob(f"{signed_later.FOLDER}/*.json")):
            rel = f.relative_to(library).as_posix()
            try:
                st = f.stat()
                if seen.get(rel) == (st.st_size, st.st_mtime):
                    continue
                data = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                trouble[rel] = "cannot be read"
                continue
            why = signed_later.wrong(data)
            code = "" if why else signing.signer(f, data["hash"])
            before = dict(db.execute("SELECT path, hash FROM listed WHERE list = ?", (rel,)))
            if code in ("", signing.UNCHECKED, signing.WRONG):
                why = why or {"": "not signed", signing.WRONG: signing.WRONG}.get(
                    code, "this PC could not check its signature")
            elif before and before != data["results"]:
                why = "changed after this PC first read it"
            if why:
                trouble[rel] = why
                continue
            db.executemany("INSERT OR REPLACE INTO listed VALUES (?, ?, ?, ?, ?, ?)",
                           [(rel, path, hash_, code, data.get("at"), json.dumps(data["pc"], ensure_ascii=False))
                            for path, hash_ in data["results"].items()])
            db.execute("INSERT OR REPLACE INTO seen VALUES (?, ?, ?)", (rel, st.st_size, st.st_mtime))
            for path, text in db.execute("SELECT path, json FROM packages").fetchall():
                if data["results"].get(path, json.loads(text)["hash"]) != json.loads(text)["hash"]:
                    seen.pop(path, None)

    def hashes(self) -> dict:
        """{path: the hash of the result this PC holds}."""
        with self._db() as db:
            return {path: json.loads(text)["hash"] for path, text in db.execute("SELECT path, json FROM packages")}

    def listed(self) -> dict:
        """{path: (hash, code, time, pc)} of the results signed later; the first list that has it."""
        with self._db() as db:
            return {path: (hash_, code, at or "", json.loads(pc)) for path, hash_, code, at, pc in db.execute(
                "SELECT path, hash, code, at, pc FROM listed ORDER BY list DESC")}

    def trouble(self) -> List[str]:
        """The library's files that are not as they were written, one line each."""
        with self._db() as db:
            rows = db.execute("SELECT t.path, t.why, p.json FROM trouble t LEFT JOIN packages p ON p.path = t.path "
                              "ORDER BY t.path").fetchall()
        out = []
        for path, why, text in rows:
            pkg = json.loads(text) if text else None
            out.append(f"{pkg['test']['name']}, session {pkg['session']['id']}, {device_name(pkg['pc'])}: {why}. "
                       "The numbers this PC read first are shown." if pkg else f"{path}: {why}. Not shown.")
        return out

    def rebuild(self, library: Path) -> dict:
        """Forgets what was read and reads the whole folder again (the folder is the source)."""
        with self._db() as db:
            for table in ("packages", "events", "names", "same", "signed", "listed", "seen", "trouble"):
                db.execute(f"DELETE FROM {table}")
        return self.refresh(library)

    def ids(self) -> set:
        """Every package in the library, the hidden ones too."""
        with self._db() as db:
            return {row[0] for row in db.execute("SELECT package_id FROM packages")}

    def deleted(self) -> dict:
        """{package id: the delete event} for each package whose newest event is a delete."""
        out = {}
        with self._db() as db:
            for pid, action, at, reason, by, path in db.execute(
                    "SELECT package_id, action, at, reason, by, path FROM events WHERE action IN ('delete', "
                    "'restore') ORDER BY path"):
                out[pid] = {"action": action, "at": at, "reason": reason, "by": by}
        return {pid: e for pid, e in out.items() if e["action"] == "delete"}

    def used(self) -> dict:
        """{package id: when it was last chosen as its PC's result to compare with other PCs}."""
        with self._db() as db:
            return dict(db.execute("SELECT package_id, MAX(at) FROM events WHERE action = 'use' GROUP BY package_id"))

    def names(self) -> dict:
        """{part key: the owner's newest name} (an empty newest name takes it back)."""
        out = {}
        with self._db() as db:
            for key, name in db.execute("SELECT part_key, name FROM names ORDER BY path"):
                out[one_build(key)] = name
        return {k: v for k, v in out.items() if v}

    def same(self) -> dict:
        """The same-device records (same_records)."""
        with self._db() as db:
            return same_records(db)

    def results(self, include_deleted: bool = False, part: Optional[str] = None) -> List[dict]:
        gone, used, names = self.deleted(), self.used(), self.names()
        query, args = "SELECT json, COALESCE(code, ''), path FROM packages LEFT JOIN signed USING (path)", []
        listed = self.listed()
        own, approved = signing.own_code(self.path.parent), signing.known(self.path.parent)
        if part:
            query, args = query + " WHERE part = ?", [part]
        out = []
        with self._db() as db:
            systems = [(one_build(key), name) for key, name in
                       db.execute("SELECT DISTINCT part_key, part_name FROM packages WHERE part = 'system'")]
            # a device with only processor or card results (the BC-250, 2026-12-15) is still the device its
            # imported results name: matched by its firmware name
            for (text,) in db.execute("SELECT json FROM packages WHERE part != 'system'"):
                pc = json.loads(text).get("pc") or {}
                if pc.get("system_key"):
                    systems.append((one_build(pc["system_key"]), device_name(pc)))
            records = same_records(db)
            # a device installed again has two keys, and is one device for its imported results too
            systems = [(k if k.startswith(IMPORTED) else records.get(k) or k, name) for k, name in systems]
            same = {**same_devices(systems), **records}       # a record in the library wins over the name
            same = {k: v for k, v in same.items() if v}
            for text, code, path in db.execute(query + " ORDER BY created_at", args):
                pkg = json.loads(text)
                file_as_today(pkg)
                pkg["signed_code"] = code
                pkg["signed"] = signing.said(code, pkg["pc"].get("unit_id") or "", own, approved)
                charts = listed.get(path.replace("packages/", "readings/", 1))
                if charts and not pkg.get("readings"):          # its readings' hash (app/library/readings.py)
                    pkg["readings"] = charts[0]
                later = listed.get(path) if code in ("", signing.UNCHECKED) else None
                if later and later[0] == pkg["hash"]:
                    _, pkg["signed_code"], at, pkg["signed_by"] = later
                    pkg["signed"] = signed_later.said(names.get(pkg["signed_by"].get("system_key"))
                                                      or device_name(pkg["signed_by"]), at[:10], pkg["signed_code"],
                                                      pkg["signed_by"]["unit_id"], own, approved)
                if pkg["pc"].get("system_key"):
                    raw = pkg["pc"]["raw_key"] = pkg["pc"]["system_key"] = one_build(pkg["pc"]["system_key"])
                    if not raw.startswith(IMPORTED):
                        pkg["pc"]["system_key"] = records.get(raw) or raw
                unit = records.get(SAME_UNIT + str(pkg["pc"].get("unit_id")))
                if unit:
                    pkg["pc"]["same_unit"] = unit.removeprefix(SAME_UNIT)
                if pkg["attribution"].get("part") == "system":
                    pkg["attribution"]["part_key"] = one_build(pkg["attribution"].get("part_key"))
                key = same.get(pkg["attribution"].get("part_key"))
                if key:
                    pkg["attribution"]["joined_from"] = pkg["attribution"].get("part_key")    # its name stays
                    pkg["attribution"]["part_key"] = pkg["pc"]["system_key"] = key
                if pkg["attribution"].get("part") == "memory":
                    name_memory(pkg, names)
                pkg["deleted"] = gone.get(pkg["package_id"])
                pkg["used"] = used.get(pkg["package_id"])
                pkg["test"]["unit"] = canonical(pkg["test"].get("unit"))     # "pts" written before 2026-10-25
                now = verdict_today(pkg)
                if now:
                    pkg["result"].update(trust=now, trust_reasons=now.partition(": ")[2].split("; ") if ": " in now else [], trust_then=pkg["result"]["trust"])
                out.append(pkg)
            decided = {pid for (pid,) in db.execute("SELECT package_id FROM events WHERE action IN ('delete', 'restore')")}
        for pid, event in renamed(out).items():
            if pid not in decided:                  # Restore brings it back
                next(p for p in out if p["package_id"] == pid)["deleted"] = event
        if not include_deleted:
            out = [p for p in out if not p["deleted"]]
        # results from before 2026-12-29 call a mini PC with mobile firmware a laptop: one that knows better counts
        # for all of its device (the files stay as they are)
        mini = {p["pc"].get("system_key") for p in out if (p["pc"].get("device") or {}).get("kind") == "mini PC"} - {None}
        for pkg in out:
            if pkg["pc"].get("system_key") in mini:
                pkg["pc"]["device"] = {**(pkg["pc"].get("device") or {}), "kind": "mini PC"}
        return out

    def stamp(self) -> Optional[tuple]:
        """The same as long as results() and names() would give the same: SQLite's own count of changes (bytes 24-27
        of the file), and which PCs' signatures are this PC's or approved. None when it cannot be told."""
        try:
            with open(self.path, "rb") as f:
                count = f.read(28)[24:]
            st = self.path.stat()
            return (str(self.path), st.st_mtime_ns, st.st_size, count, signing.own_code(self.path.parent),
                    json.dumps(signing.known(self.path.parent), sort_keys=True))
        except OSError:
            return None

    def info(self) -> dict:
        with self._db() as db:
            return dict(db.execute("SELECT key, value FROM info"))
