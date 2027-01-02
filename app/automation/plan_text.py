"""Confirmation text shown before an automated benchmark plan starts.

Drafted by the local agent, reviewed.
"""

from typing import Any, Dict, List, Optional

Item = Dict[str, Any]
Command = Optional[str]


def format_duration(seconds: int) -> str:
    """Format a non-negative number of seconds using the required style."""
    if seconds <= 0:
        return "0 s"

    if seconds < 60:
        return f"{seconds} s"

    if seconds < 3600:
        minutes = seconds // 60
        remaining_seconds = seconds % 60
        if remaining_seconds == 0:
            return f"{minutes} min"
        return f"{minutes} min {remaining_seconds} s"

    hours = seconds // 3600
    minutes = (seconds % 3600) // 60
    if minutes == 0:
        return f"{hours} h"
    return f"{hours} h {minutes} min"


def expected_total(parts: List[tuple], cooldown_seconds: int, rest_seconds: int = 0,
                   between_seconds: int = 0) -> Dict[str, Any]:
    """parts: (seconds of one run or None, runs, "this PC" | "rough" | ""). The expected time of the whole plan: each
    test's runs at its usual time, the pauses between runs and, when it is still to come, the rest check before the
    first run (rest_seconds), and the rests before the processor tests (between_seconds). Not counted: cooling waits (they depend on the heat then) and extra runs."""
    seconds = (sum(t * n for t, n, _ in parts if t) + cooldown_seconds * max(sum(n for _, n, _ in parts) - 1, 0)
               + rest_seconds + between_seconds)
    return {"seconds": int(seconds), "unknown": sum(1 for t, n, _ in parts if not t and n),
            "rough": any(t and src == "rough" for t, _, src in parts),
            "this_pc": any(t and src == "this PC" for t, _, src in parts), "known": any(t for t, _, _ in parts),
            "rest": rest_seconds, "between": between_seconds}


def short_time(total: Dict[str, Any]) -> str:
    """'about 5 h 46 min, plus 5 tests with no known time': what a run's windows show first (owner 2026-12-24)."""
    if not total["known"]:
        return "time not known yet"
    n = total["unknown"]
    more = f", plus {n} test{'' if n == 1 else 's'} with no known time" if n else ""
    return f"about {format_duration(total['seconds'])}{more}"


def expected_text(total: Dict[str, Any]) -> str:
    """'Expected: about 25 min (this PC's past runs; ...)'."""
    if not total["known"]:
        return "Expected: unknown (no past runs of these tests on this PC)"
    notes = ["this PC's past runs"] if total["this_pc"] else []
    if total["rough"]:
        notes.append("some rough: no past runs here yet")
    if total.get("rest"):
        notes.append(f"with the {format_duration(total['rest'])} rest check")
    if total.get("between"):
        notes.append(f"with {format_duration(total['between'])} of rest before the processor tests")
    if total["unknown"]:
        notes.append(f"{total['unknown']} test(s) without a time not counted")
    notes.append("cooling waits and extra runs for uneven scores not counted")
    return f"Expected: about {format_duration(total['seconds'])} ({'; '.join(notes)})"


def plan_overview(items: List[Item], cooldown_seconds: int, between_seconds: int = 0) -> Dict[str, Any]:
    """Build the confirmation dialog data for a benchmark plan."""
    lines: List[str] = []
    skipped: List[str] = []
    total_runs = 0
    max_seconds = 0

    for item in items:
        command: Command = item.get("command")

        if command is None:
            skipped.append(str(item.get("display_name", "")))
            continue

        display_name = str(item.get("display_name", ""))
        warmup_runs = int(item.get("warmup_runs", 0))
        repetitions = int(item.get("repetitions", 0))
        timeout_seconds = int(item.get("timeout_seconds", 0))
        verified = bool(item.get("verified", False))
        is_test = bool(item.get("is_test", False))

        runs = warmup_runs + repetitions
        total_runs += runs
        max_seconds += runs * timeout_seconds

        timeout_text = format_duration(timeout_seconds)
        lines.append(
            f"{display_name}: {warmup_runs} warmup + {repetitions} measured runs, "
            f"timeout {timeout_text} each"
        )
        lines.append(f"  command: {command}")

        if not verified:
            lines.append("  WARNING: this tool spec is not verified on a real machine")

        if is_test:
            lines.append("  stored as test data (not a hardware result)")

    for display_name in skipped:
        lines.append(f"{display_name}: skipped (not found)")

    max_seconds += cooldown_seconds * max(total_runs - 1, 0) + between_seconds
    expected = expected_total([(item.get("expected_seconds"),
                                int(item.get("warmup_runs", 0)) + int(item.get("repetitions", 0)),
                                item.get("time_source", "")) for item in items if item.get("command") is not None],
                              cooldown_seconds, between_seconds=between_seconds)

    lines.append(f"Cooldown between runs: {format_duration(cooldown_seconds)}")
    lines.append(f"Total: {total_runs} runs, at most {format_duration(max_seconds)}")
    if any("expected_seconds" in item for item in items):      # the caller gave each test's time
        lines.append(expected_text(expected))

    return {
        "total_runs": total_runs,
        "max_seconds": max_seconds,
        "expected_seconds": expected["seconds"],
        "short_time": short_time(expected),
        "skipped": skipped,
        "text": "\n".join(lines),
    }
