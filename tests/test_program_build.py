"""Which build of 7-Zip ran (owner 2027-01-02): each Linux system builds its own, so its number is said with it."""

import threading

from app.automation import program_build as pb
from app.automation.cli_workload import CliWorkload
from app.automation.tool_spec import validate_spec
from app.automation.workload import RunContext

HEAD = "\n7-Zip {} : Copyright (c) 1999-2026 Igor Pavlov : 2026-06-25\n"
CACHY = "7-Zip 26.06 (x64), package 7zip 26.06-1.1 from CachyOS Linux"
FEDORA = "7-Zip 26.06 (x64), package 7zip 26.06-1.fc45 from Fedora Linux"


def test_the_version_is_the_one_the_run_printed():
    for head, said in (("26.06 (x64)", "26.06 (x64)"), ("(a) 26.04 (x64)", "26.04 (x64)"),
                       ("(z) 25.01 (arm64)", "25.01 (arm64)"), ("[64] 16.02", "16.02")):
        assert pb.sevenzip_note("7z", HEAD.format(head), system="win32") == f"7-Zip: {said}"
    assert pb.sevenzip_note("7z", "Tot: 1 2 3", system="win32") is None


def test_the_linux_package_it_came_from():
    def note(package, name=lambda: "CachyOS Linux"):
        return pb.sevenzip_note("/usr/bin/7z", HEAD.format("26.06 (x64)"), "linux", lambda path: package, name)

    def no_file():
        raise OSError
    assert pb.build_in(note("7zip 26.06-1.1") + "; Other: 1") == CACHY
    assert note(None) == "7-Zip: 26.06 (x64)"                       # unpacked by hand: no package is claimed
    assert note("7zip 26.06-1.1", no_file) == "7-Zip: 26.06 (x64), package 7zip 26.06-1.1"
    answers = {"pacman": {"-Qoq": "7zip", "-Q": "7zip 26.06-1.1"}, "rpm": {"-qf": "7zip 26.06-1.fc45"},
               "dpkg-query": {"-S": "diversion by x from: /usr/bin/7z\n7zip:amd64: /usr/bin/7z", "-W": "7zip 26.01+dfsg-1"}}
    for tool, found in (("pacman", "7zip 26.06-1.1"), ("rpm", "7zip 26.06-1.fc45"), ("dpkg-query", "7zip 26.01+dfsg-1")):
        assert pb.linux_package("/usr/bin/7z", lambda c: answers[tool].get(c[1], "") if c[0] == tool else "") == found
    assert pb.linux_package("/opt/7zz", lambda c: "") is None


def test_a_7zip_run_keeps_it_in_its_note(tmp_path, monkeypatch):
    real = pb.sevenzip_note
    monkeypatch.setattr(pb, "sevenzip_note", lambda path, text: real(path, text, system="win32"))
    for test_id, said in (("sevenzip_benchmark", "7-Zip: 26.06 (x64)"), ("selftest_other", None)):
        spec, errors = validate_spec({
            "id": test_id, "display_name": "T", "executable": {"python": True}, "timeout_seconds": 60,
            "args": ["-c", "print('7-Zip 26.06 (x64) : Copyright'); print('SCORE=5')"], "success_exit_codes": [0],
            "parser": {"type": "regex", "pattern": r"^SCORE=(?P<score>\d+)", "unit": "MIPS", "higher_is_better": True},
            "verified": True, "license": "x", "notes": "x"})
        assert not errors
        result = CliWorkload(spec).run(RunContext(output_dir=tmp_path, timeout_seconds=60,
                                                  stop_event=threading.Event()))
        assert (result.status, result.score, result.note) == ("completed", 5, said)


def test_the_library_says_it_and_a_compare_of_two_builds_too():
    from app.library import compare, view
    from app.library.package import run_context
    run = run_context({}, {}, None, CACHY.replace("7-Zip ", "7-Zip: ", 1))
    assert run["program_build"] == CACHY and run_context({}, {}, None, None)["program_build"] is None

    def pkg(build):
        return {"test": {"group": "cpu"}, "attribution": {"part": "cpu"}, "run": {"program_build": build}}
    assert view.ran_with(pkg(CACHY)) == [CACHY]
    assert compare.run_notes([pkg(CACHY), pkg(FEDORA)]) == [f"another build of the program: {CACHY} / {FEDORA}"]
    assert compare.run_notes([pkg(CACHY), pkg(CACHY)]) == []
    assert compare.run_notes([pkg(CACHY), pkg(None)]) == ["build of the program not recorded for some (older results)"]
