"""Owner 2026-12-15 (BC-250): a Summary's links to each test's report open in a Flatpak / Snap browser."""
import urllib.error
import urllib.request

from app import report_server


def _get(url):
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            return r.status, r.read(), r.headers
    except urllib.error.HTTPError as e:
        return e.code, b"", e.headers


def test_a_summary_and_the_reports_beside_it_are_served_and_nothing_else(tmp_path):
    run = tmp_path / "2026-12-15_12-15-37"
    run.mkdir()
    (run / "Summary_x.html").write_text('<a href="glmark2 (GPU)_x.html">glmark2</a>', encoding="utf-8")
    (run / "glmark2 (GPU)_x.html").write_text("<h1>glmark2</h1>", encoding="utf-8")
    (run / "notes.txt").write_text("secret", encoding="utf-8")
    (tmp_path / "other.html").write_text("outside", encoding="utf-8")
    url = report_server.address(run / "Summary_x.html")
    assert url.startswith("http://127.0.0.1:") and url.endswith("/Summary_x.html")
    status, body, headers = _get(url)
    assert status == 200 and b"glmark2" in body and "script-src" not in headers["Content-Security-Policy"]
    base = url.rsplit("/", 1)[0]
    assert _get(base + "/glmark2%20%28GPU%29_x.html")[:2] == (200, b"<h1>glmark2</h1>")    # the link beside it
    assert _get(base + "/notes.txt")[0] == 404
    assert _get(base + "/..%2Fother.html")[0] == 404
    assert _get(url.split("127.0.0.1:")[0] + "127.0.0.1:" + url.split(":")[2].split("/")[0] + "/wrongcode/Summary_x.html")[0] == 404
    assert report_server.address(run / "glmark2 (GPU)_x.html").rsplit("/", 1)[0] == base   # one code per folder
