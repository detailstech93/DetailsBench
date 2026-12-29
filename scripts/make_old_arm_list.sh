#!/usr/bin/env bash
# Makes requirements-old-arm.txt (what it is for: requirements.in). On any 64-bit Linux with curl, zstd and python3:
#   bash scripts/make_old_arm_list.sh 2026-12-13      only files older than this date (two weeks back)
# The PySide6 version is the one in requirements.txt.
set -euo pipefail
date="${1:?give a date, two weeks back}"
root="$(cd "$(dirname "$0")/.." && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
qt="$(sed -nE 's/^pyside6-essentials==([0-9.]+).*/\1/p' "$root/requirements.txt" | tail -1)"
case "$(uname -m)" in aarch64) arch=aarch64 ;; *) arch=64 ;; esac
curl -fsSL -o "$tmp/mm" "https://github.com/mamba-org/micromamba-releases/releases/latest/download/micromamba-linux-$arch"
chmod +x "$tmp/mm"
for part in linux-aarch64 noarch; do
    mkdir -p "$tmp/channel/$part"
    curl -fsSL "https://conda.anaconda.org/conda-forge/$part/repodata.json.zst" | zstd -dq > "$tmp/$part.json"
done
python3 - "$tmp" "$date" <<'PY'
import datetime, json, sys
tmp, date = sys.argv[1:]
cut = datetime.datetime.fromisoformat(date).replace(tzinfo=datetime.timezone.utc).timestamp()
for part in ("linux-aarch64", "noarch"):
    data = json.load(open(f"{tmp}/{part}.json"))
    for kind in ("packages", "packages.conda"):
        for name, about in list(data[kind].items()):
            made = about.get("timestamp", 0)            # milliseconds, seconds in old ones
            if (made / 1000 if made > 1e11 else made) >= cut:
                del data[kind][name]
    json.dump(data, open(f"{tmp}/channel/{part}/repodata.json", "w"))
PY
# glibc 2.35: Ubuntu 22.04, the oldest one tried
CONDA_OVERRIDE_GLIBC=2.35 "$tmp/mm" create -y --no-rc --dry-run --json --platform linux-aarch64 -r "$tmp/root" -p "$tmp/env" \
    --override-channels -c "file://$tmp/channel" python=3.11 "pyside6=$qt" pip > "$tmp/out.json"
python3 - "$tmp/out.json" "$root/requirements-old-arm.txt" <<'PY'
import json, sys
actions = json.load(open(sys.argv[1]))["actions"]
files = sorted(actions.get("LINK") or actions["FETCH"], key=lambda f: f["name"])
old = open(sys.argv[2]).read()
with open(sys.argv[2], "w") as out:
    out.write(old[:old.index("@EXPLICIT")] + "@EXPLICIT\n")
    for f in files:
        out.write("https://conda.anaconda.org/conda-forge/%s#sha256:%s\n" % ("/".join(f["url"].split("/")[-2:]), f["sha256"]))
print(len(files), "files,", round(sum(f["size"] for f in files) / 1e6), "MB to download")
PY
