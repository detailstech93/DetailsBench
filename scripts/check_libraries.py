"""Known vulnerabilities in the library versions the app installs, from OSV (osv.dev, the open vulnerability database).

    python scripts/check_libraries.py [requirements file ...]

Sends only the public names and versions in the file. Ends with 1 when there is any, or when OSV does not answer.
"""

import json
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
URL = "https://api.osv.dev/v1/querybatch"


def versions(text: str) -> list:
    return sorted(set(re.findall(r"^([A-Za-z0-9_.-]+)==([^\s;\\]+)", text, re.M)))


def advisories(wanted: list, opener=urllib.request.urlopen) -> list:
    """(library, version, advisory id) for each one known."""
    query = {"queries": [{"package": {"name": name, "ecosystem": "PyPI"}, "version": v} for name, v in wanted]}
    request = urllib.request.Request(URL, json.dumps(query).encode(), {"Content-Type": "application/json"})
    with opener(request, timeout=60) as answer:
        results = json.load(answer)["results"]
    if len(results) != len(wanted):
        raise ValueError(f"OSV answered for {len(results)} of {len(wanted)} versions")
    return [(name, v, a["id"]) for (name, v), r in zip(wanted, results) for a in r.get("vulns") or []]


def main(files: list) -> int:
    wanted = sorted({v for f in files or [ROOT / "requirements.txt", ROOT / "requirements-dev.txt"]
                     for v in versions(Path(f).read_text(encoding="utf-8"))})
    if not wanted:
        print("No library versions found in the file")
        return 1
    try:
        found = advisories(wanted)
    except (OSError, ValueError, KeyError) as e:
        print(f"Not checked: {e}")
        return 1
    print("\n".join(f"{name} {v}: https://osv.dev/vulnerability/{a}" for name, v, a in found)
          or f"No known vulnerability in {len(wanted)} library versions")
    print("OSV does not hold Qt's own list: read https://www.qt.io/security-advisories for the PySide6 versions")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
