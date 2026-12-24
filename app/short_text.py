"""Questions in two parts (owner 2026-12-24: every window that asks for an approval showed a wall of text): what
matters for the answer first, everything else behind "Show details". Nothing is left out of the whole text; what
costs, risks or uploads something belongs in the first part. The PC's windows (app/ui/long_question.py) and the phone
page show the same two parts."""

import re
from typing import Iterable, List, Tuple

MORE = "\n\nDetails:\n\n"


def with_details(short: str, details: str) -> str:
    return short + MORE + details


def split(text: str) -> Tuple[str, str]:
    """(what is seen first, the details); a text written in one part is seen whole."""
    short, _, details = text.partition(MORE)
    return short, details


def add_note(text: str, note: str) -> str:
    """`note` at the end of what is seen first."""
    short, details = split(text)
    return with_details(short + note, details) if details else short + note


def first_sentences(warnings: Iterable[str]) -> List[str]:
    """The first sentence of each test's warning without its brackets, each once: tests of one program share it."""
    out = []
    for w in warnings:
        s = re.split(r"(?<=\.)\s", re.sub(r"\s*\([^()]*\)", "", w).strip(), maxsplit=1)[0]
        if s and s not in out:
            out.append(s)
    return out
