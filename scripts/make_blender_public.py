"""Make data/blender_public.json from Blender Open Data's daily file (CC0; owner's yes 2026-12-24).

    python scripts/make_blender_public.py opendata-latest.zip

The file: https://opendata.blender.org/snapshots/opendata-latest.zip. The app never downloads it.
One setup (same system, chips and threads) counts once a day, by its middle result: the file has no PC id, and one
setup's results of one day are nearly the same number (vault "Plan - sanity band from public results (2026-12-24)")."""

import json
import statistics
import sys
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.blender_public import FILE, MIN_RESULTS, has_model  # noqa: E402
from app.pro.blender_benchmark import BLENDER_VERSION, SCENES  # noqa: E402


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
        found[key][setup, data[0]["timestamp"][:10]].append(sum(d["stats"]["samples_per_minute"] for d in data))
    out = []
    for key, days in sorted(found.items()):
        values = [statistics.median(v) for v in days.values()]
        most = Counter(setup for setup, _ in days).most_common(1)[0][1]
        row = [*key, len(values)]
        if len(values) >= MIN_RESULTS and most * 2 <= len(values):
            row += [round(quantile(values, 0.1), 1), round(quantile(values, 0.9), 1)]
        out.append(row)
    return out


if __name__ == "__main__":
    with zipfile.ZipFile(sys.argv[1]) as z:
        name = next(n for n in z.namelist() if n.endswith(".jsonl"))
        with z.open(name) as lines:
            rows = groups(lines)
    head = {"source": "Blender Open Data (opendata.blender.org), CC0", "date": name[len("opendata-"):][:10],
            "blender": BLENDER_VERSION}
    FILE.write_text(json.dumps(head)[:-1] + ', "groups": [\n' + ",\n".join(json.dumps(r) for r in rows) + "\n]}\n",
                    encoding="utf-8", newline="\n")
    print(len(rows), "chips,", sum(len(r) == 7 for r in rows), "with a range")
