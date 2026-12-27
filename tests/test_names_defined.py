"""Owner 2026-12-26: a line that runs only in the real app used a name its file never imports (NameError at each start,
and the question about a new PC never came). Every name read in the app is one its file, or Python, has."""

import builtins
import symtable
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
KNOWN = set(dir(builtins)) | {"__file__", "__path__", "__annotations__",
                               "__conditional_annotations__"}      # the compiler's own, Python 3.14


def missing(source: str, name: str = "x.py") -> list:
    top_table = symtable.symtable(source, name, "exec")
    tables = [top_table]
    for t in tables:
        tables.extend(t.get_children())
    top = {s.get_name() for s in top_table.get_symbols() if s.is_assigned() or s.is_imported() or s.is_namespace()}
    top |= {s.get_name() for t in tables for s in t.get_symbols() if s.is_declared_global() and s.is_assigned()}
    return [f"{name}:{t.get_lineno()} {s.get_name()}" for t in tables for s in t.get_symbols()
            if s.is_referenced() and (s.is_global() or t is top_table) and s.get_name() not in top | KNOWN]


def test_every_name_the_app_reads_is_defined():
    assert missing("def f():\n    from pathlib import Path\ndef g():\n    return Path()\n") == ["x.py:3 Path"]
    files = [f for folder in ("app", "scripts", "data") for f in (APP / folder).rglob("*.py")]
    assert len(files) > 100
    assert [m for f in files for m in missing(f.read_text(encoding="utf-8"), f.relative_to(APP).as_posix())] == []
