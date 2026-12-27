"""Make data/blender_public.json from Blender Open Data's daily file (CC0; owner's yes 2026-12-24).

    python scripts/make_blender_public.py opendata-latest.zip      (downloaded there when it is not)
    python scripts/make_blender_public.py --check                  (before a release: is the table too old?)

Only from Blender's own address, over https; the app never downloads it. Blender publishes no checksum: the zip's own
is checked while it is read, and the file's SHA-256 is kept in the table. The file is only read as text.
The new table is compared with the one there. When it does not look like the same results some weeks later, nothing is
written and what moved is named; --reviewed writes it after a person looked. The limits are from the file itself (vault
"Plan - updating the Blender table (2026-12-24)").
One setup (same system, chips and threads) counts once a day, by its middle result: the file has no PC id, and one
setup's results of one day are nearly the same number (vault "Plan - sanity band from public results (2026-12-24)")."""

import argparse
import hashlib
import json
import math
import re
import shutil
import statistics
import sys
import urllib.request
import zipfile
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.blender_public import FILE, MIN_RESULTS, has_model  # noqa: E402
from app.pro.blender_benchmark import BLENDER_VERSION, SCENES  # noqa: E402

URL = "https://opendata.blender.org/snapshots/opendata-latest.zip"
NAME = re.compile(r"opendata-(\d{4}-\d\d-\d\d)[^/\\]*\.jsonl")
MOST_BYTES = 20 * 1000 ** 3     # unpacked; 1.9 GB on 2026-12-24
MOVED = 5.0         # % an end of a range may move: in any 30 days it moved 2.5 % at most (0.9 % in 95 of 100)
OLD_DAYS = 30       # a release with an older table is stopped


def quantile(values, share):
    values = sorted(values)
    at = (len(values) - 1) * share
    low = int(at)
    return values[low] + (at - low) * (values[min(low + 1, len(values) - 1)] - values[low])


def groups(lines, version=BLENDER_VERSION):
    """[[chip, type, system, CPU threads or 0, count, lowest 10 %, highest 10 %]]; no range (two values fewer) under
    MIN_RESULTS or when one setup gave more than half of them: it may be one PC."""
    found = defaultdict(lambda: defaultdict(list))
    for line in lines:
        if version.encode() not in line:
            continue
        data = json.loads(line)["data"]
        if sorted(d["scene"]["label"] for d in data) != sorted(SCENES) or any(
                d["blender_version"]["version"].split()[0] != version for d in data):
            continue
        system, device = data[0]["system_info"], data[0]["device_info"]
        chips = device["compute_devices"]
        if system["system"] not in ("Windows", "Linux") or len(chips) != 1 or not has_model(chips[0]["name"]):
            continue
        setup = (system["dist_name"], system["dist_version"], system["num_cpu_cores"], system["num_cpu_threads"],
                 system["num_cpu_sockets"], tuple(sorted((d["name"], d["type"]) for d in system["devices"])))
        kind = device["device_type"]
        key = (chips[0]["name"], kind, system["system"], system["num_cpu_threads"] if kind == "CPU" else 0)
        score = sum(d["stats"]["samples_per_minute"] for d in data)
        if math.isfinite(score) and score > 0:
            found[key][setup, data[0]["timestamp"][:10]].append(score)
    out = []
    for key, days in sorted(found.items()):
        values = [statistics.median(v) for v in days.values()]
        most = Counter(setup for setup, _ in days).most_common(1)[0][1]
        row = [*key, len(values)]
        if len(values) >= MIN_RESULTS and most * 2 <= len(values):
            row += [round(quantile(values, 0.1), 1), round(quantile(values, 0.9), 1)]
        out.append(row)
    return out


def download(path):
    part = path.with_name(path.name + ".part")
    # the site answers 403 to Python's own client name (2026-12-27); this script says what it is
    ask = urllib.request.Request(URL, headers={"User-Agent": "DetailsBench"})
    with urllib.request.urlopen(ask, timeout=60) as answer, part.open("wb") as out:
        shutil.copyfileobj(answer, out)
        size = answer.headers.get("Content-Length")
    if size and int(size) != part.stat().st_size:
        sys.exit(f"The download was cut: {part.stat().st_size} of {size} bytes")
    part.replace(path)


def read(path):
    """The new table; an error when the file is damaged or not the one expected."""
    with path.open("rb") as f:
        digest = hashlib.sha256()
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    with zipfile.ZipFile(path) as z:
        files = [i for i in z.infolist() if not i.is_dir() and i.filename.endswith(".jsonl")]
        name = NAME.fullmatch(files[0].filename) if len(files) == 1 else None
        if not name or files[0].file_size > MOST_BYTES:
            sys.exit("Not the file expected: one opendata-<date>.jsonl")
        with z.open(files[0]) as lines:         # read to its end: a damaged one fails its checksum
            rows = groups(lines)
    return {"source": "Blender Open Data (opendata.blender.org), CC0", "date": name[1], "blender": BLENDER_VERSION,
            "sha256": digest.hexdigest(), "groups": rows}


def differences(old, new):
    """What must not happen between two tables of the same results some weeks apart."""
    if old["blender"] != new["blender"]:
        return [f"another Blender: {old['blender']} -> {new['blender']}, nothing to compare with"]
    out = [f"the date goes back: {old['date']} -> {new['date']}"] if new["date"] < old["date"] else []
    now = {tuple(g[:4]): g for g in new["groups"]}
    for was in old["groups"]:
        name, row = " ".join(str(x) for x in was[:4]), now.get(tuple(was[:4]))
        if row is None or row[4] < was[4]:
            out.append(f"{name}: {was[4]} -> {row[4] if row else 0} results")
        elif len(was) == 7 and len(row) == 5:
            out.append(f"{name}: its range is gone")
        elif len(was) == 7:
            out += [f"{name}: {end} {a} -> {b} ({(b / a - 1) * 100:+.1f} %)"
                    for end, a, b in (("low end", was[5], row[5]), ("high end", was[6], row[6]))
                    if abs(b / a - 1) * 100 > MOVED]
    return out


def too_old(data, today):
    days = (today - date.fromisoformat(data["date"])).days
    return (f"The Blender table is {days} days old: make it again before the release" if days > OLD_DAYS else
            f"The Blender table is for {data['blender']}, the app runs {BLENDER_VERSION}"
            if data["blender"] != BLENDER_VERSION else "")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("file", nargs="?", type=Path)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--reviewed", action="store_true")
    args = parser.parse_args()
    old = json.loads(FILE.read_text(encoding="utf-8")) if FILE.exists() else None
    if args.check:
        why = too_old(old, date.today())
        print(why or f"The Blender table is of {old['date']}: fine")
        return 1 if why else 0
    if not args.file:
        parser.error("where is the file, or where to download it?")
    if not args.file.exists():
        download(args.file)
    new = read(args.file)
    ranges = {tuple(g[:4]): g for g in new["groups"] if len(g) == 7}
    print(new["date"], len(new["groups"]), "chips,", len(ranges), "with a range, sha256", new["sha256"])
    if old:
        had = {tuple(g[:4]) for g in old["groups"] if len(g) == 7}
        for key in sorted(set(ranges) - had):
            print("new range:", *ranges[key])
        wrong = differences(old, new)
        if wrong:
            print(*wrong, sep="\n")
            if not args.reviewed:
                print("NOT written. Look at these first; --reviewed writes it.")
                return 1
    head = {k: v for k, v in new.items() if k != "groups"}
    FILE.write_text(json.dumps(head)[:-1] + ', "groups": [\n' + ",\n".join(json.dumps(r) for r in new["groups"])
                    + "\n]}\n", encoding="utf-8", newline="\n")
    print("written:", FILE)
    return 0


if __name__ == "__main__":
    sys.exit(main())
