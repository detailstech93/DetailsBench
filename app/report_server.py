"""Reports shown to this PC's own browser by the app (Linux; owner 2026-12-15, BC-250).

A browser in a Flatpak (Bazzite, SteamOS) or a Snap (Ubuntu's Firefox) is given only the one file it opens, so a run's
Summary opened from a file:// address could not open the reports beside it (each test's own). The app serves the
report's folder over http on 127.0.0.1 instead: only this PC can reach it, the address carries a random code, only
.html files of that folder are sent, read only, with the same no-script policy as the phone's report page.
"""

import http.server
import logging
import secrets
import threading
import urllib.parse
from pathlib import Path
from typing import Dict, Optional

logger = logging.getLogger(__name__)

POLICY = ("default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:; base-uri 'none'; "
          "form-action 'none'")

_lock = threading.Lock()
_server: Optional[http.server.ThreadingHTTPServer] = None
_folders: Dict[str, Path] = {}          # code -> the report folder it opens


def page_for(code: str, name: str) -> Optional[bytes]:
    """The .html file `name` of the folder behind `code`, or None (unknown code, another file, outside the folder)."""
    folder = _folders.get(code)
    if folder is None or "/" in name or "\\" in name or not name.endswith(".html") or name.startswith("."):
        return None
    path = folder / name
    try:
        if path.resolve().parent != folder.resolve() or not path.is_file():
            return None
        return path.read_bytes()
    except OSError:
        return None


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        parts = urllib.parse.urlsplit(self.path).path.split("/")
        body = page_for(parts[1], urllib.parse.unquote(parts[2])) if len(parts) == 3 else None
        status = 200 if body is not None else 404
        body = body if body is not None else b"<!doctype html><meta charset=utf-8><p>No such report.</p>"
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Security-Policy", POLICY)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):        # no request lines in the app's log
        pass


def address(report: Path) -> Optional[str]:
    """http://127.0.0.1:<port>/<code>/<file> for this report (its folder served from now on), or None."""
    global _server
    report = Path(report)
    folder = report.parent.resolve()
    with _lock:
        try:
            if _server is None:
                _server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
                threading.Thread(target=_server.serve_forever, name="report-server", daemon=True).start()
        except OSError:
            logger.exception("Could not start the report server")
            return None
        code = next((c for c, f in _folders.items() if f == folder), None) or secrets.token_urlsafe(16)
        _folders[code] = folder
        port = _server.server_address[1]
    return f"http://127.0.0.1:{port}/{code}/{urllib.parse.quote(report.name)}"
