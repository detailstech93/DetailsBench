"""Signs the library's results that were written before the PCs signed theirs (app/library/signed_later.py).

  python scripts/sign_older_results.py            compares and counts, writes nothing to the library
  python scripts/sign_older_results.py --write    writes the signed list too (ask the owner first)
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.library import signed_later, signing, sync                  # noqa: E402
from app.environment.hardware import capture                         # noqa: E402
from app.paths import get_data_dir                                   # noqa: E402

if __name__ == "__main__":
    data_dir = get_data_dir()
    library = sync.folder_setting(data_dir)
    if library is None:
        sys.exit("No results library folder is chosen.")
    done = signed_later.sign_older(library, data_dir, capture(data_dir)["unit_id"], "--write" in sys.argv)
    print(f"{library}: {done['results']} result(s) and {done['readings']} readings not signed, {len(done['problems'])} problem(s)")
    for line in done["problems"][:20]:
        print("  " + line)
    print(f"Written: {done['file']}" if done["file"] else "Nothing written to the library.")
    print(f"This PC's code: {signing.own_code(data_dir) or 'no key yet'}")
