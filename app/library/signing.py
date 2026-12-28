"""Who wrote a library result (owner 2026-12-26). A result's own hash shows an edit, not an edit by someone who made the
hash again. So each PC signs the hash of its results with a key of its own (Ed25519, NIST FIPS 186-5), made and used by
OpenSSH's ssh-keygen, which Windows and Linux have. The signature is a small file beside the result, <test>.json.sig;
the result itself is untouched.

The private key stays in this PC's data folder: never in the library, a report or GitHub. The PCs the owner approved
are kept on each PC, not in the library, where whoever changes a result could change the list too.
A signature says which PC wrote the result and that nothing changed since. It does not say the measuring was right.
"""

import base64
import hashlib
import logging
import os
import re
import shutil
import subprocess
import threading
from pathlib import Path
from typing import List, Mapping, Optional

from app.library.files import put

logger = logging.getLogger(__name__)

KEY = "library_signing_key"         # in the data folder, with its .pub beside it
KNOWN = "library_known_pcs"         # settings.json: {unit id: [the codes of its keys the owner approved]}
SPACE = "detailsbench"              # a signature made for something else is refused
UNCHECKED = "unchecked"             # signed, but this PC could not check it (no ssh-keygen)
WRONG = "its signature is wrong"
_making = threading.Lock()


def tool() -> Optional[str]:
    return shutil.which("ssh-keygen")


def _run(args: List[str], text: str = "") -> Optional[subprocess.CompletedProcess]:
    program = tool()
    if not program:
        return None
    try:
        return subprocess.run([program, *args], input=text.encode("ascii"), capture_output=True, timeout=20,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError) as e:
        logger.warning("Results library: ssh-keygen did not run: %s", e)
        return None


def own_code(data_dir: Path) -> str:
    """The code of this PC's key, as ssh-keygen writes it (SHA256:...); "" when it has none yet."""
    try:
        blob = base64.b64decode((Path(data_dir) / f"{KEY}.pub").read_text(encoding="ascii").split()[1])
    except (OSError, ValueError, IndexError):
        return ""
    return "SHA256:" + base64.b64encode(hashlib.sha256(blob).digest()).decode().rstrip("=")


def sign(data_dir: Path, text: str) -> Optional[str]:
    """The signature of `text` by this PC's key, which is made the first time; None when it cannot be signed: the
    result then goes to the library unsigned, never held back."""
    key = Path(data_dir) / KEY
    with _making:
        if not key.exists():
            _run(["-q", "-t", "ed25519", "-N", "", "-C", SPACE, "-f", str(key)])
    done = _run(["-Y", "sign", "-f", str(key), "-n", SPACE], text) if key.exists() else None
    signature = done.stdout.decode("ascii", "replace") if done and done.returncode == 0 else ""
    if "BEGIN SSH SIGNATURE" not in signature:
        logger.warning("Results library: not signed: %s", done.stderr.decode("utf-8", "replace").strip() if done
                       else "no ssh-keygen or no key")
        return None
    return signature


def signature_path(result: Path) -> Path:
    return result.with_name(result.name + ".sig")


def write(result: Path, signature: str) -> None:
    result.parent.mkdir(parents=True, exist_ok=True)
    tmp = result.with_name(f".{result.name}.sig.{os.getpid()}.part")
    tmp.write_text(signature, encoding="ascii", newline="\n")
    put(tmp, signature_path(result))


def signer(result: Path, text: str) -> str:
    """The code of the key that signed `text` for this library file; "" not signed, UNCHECKED, or WRONG."""
    path = signature_path(result)
    if not path.exists():
        return ""
    done = _run(["-Y", "check-novalidate", "-n", SPACE, "-s", str(path)], text)
    said = (done.stdout + done.stderr).decode("utf-8", "replace") if done else ""
    good = re.search(r'^Good "' + SPACE + r'" signature with \S+ key (SHA256:\S+)', said, re.M)
    if done and done.returncode == 0 and good:
        return good[1]
    if "Could not verify signature" in said and "read signature file" not in said:
        return WRONG
    return UNCHECKED


def known(data_dir: Path) -> dict:
    from app.paths import load_settings
    value = load_settings(Path(data_dir))[0].get(KNOWN)
    return value if isinstance(value, dict) else {}


def approve(data_dir: Path, unit_id: str, code: str) -> None:
    from app.paths import save_setting
    pcs = known(data_dir)
    save_setting(Path(data_dir), KNOWN, {**pcs, unit_id: sorted({*pcs.get(unit_id, []), code})})


def said(code: str, unit_id: str, own: str, approved: Mapping) -> str:
    """Who signed a result, for its window."""
    if not code:
        return "Not signed"
    if code == UNCHECKED:
        return "Signed, but this PC could not check the signature"
    if code == own:
        return "Signed by this PC"
    if code in approved.get(unit_id, []):
        return "Signed by its own PC, which you approved"
    return "Signed by a PC you have not approved yet"


def waiting(results: List[Mapping], own: str, approved: Mapping) -> List[dict]:
    """The PCs whose signatures wait for the owner's yes: {unit, code, pc, results, first, last}."""
    out = {}
    for p in results:
        pc = p.get("signed_by") or p["pc"]              # signed later: by another PC than the one that measured
        code, unit = p.get("signed_code"), pc.get("unit_id") or ""
        if code and code not in (UNCHECKED, own) and code not in approved.get(unit, []):
            at = p.get("created_at") or ""
            row = out.setdefault((unit, code), {"unit": unit, "code": code, "pc": pc, "results": 0, "first": at,
                                                "last": at})
            # an imported result has no date
            row.update(results=row["results"] + 1, first=min(filter(None, (row["first"], at)), default=""),
                       last=max(row["last"], at))
    return list(out.values())
