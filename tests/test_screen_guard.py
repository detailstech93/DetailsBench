"""A game run is valid only at the chosen resolution: the screen's mode during the benchmark must be it (owner
2026-12-03: Shadow of the Tomb Raider drew at 1920x1080 while 2560x1440 was chosen, and was stored as 1440p)."""

from types import SimpleNamespace

import pytest

from app.games import borderlands3, cyberpunk2077, far_cry6, red_dead_redemption2, shadow_tomb_raider
from app.ui.frame_capture_panel import wrong_screen


@pytest.mark.parametrize("module", [shadow_tomb_raider, cyberpunk2077, red_dead_redemption2, far_cry6, borderlands3])
def test_every_game_run_at_another_screen_mode_than_the_chosen_resolution_does_not_count(module):
    forced = SimpleNamespace(requested={"resolution": "2560x1440"}, adapter=SimpleNamespace(module=module),
                             record=SimpleNamespace(refused={}))
    assert "1920x1080 at 60 Hz" in wrong_screen(forced, SimpleNamespace(display_mode="1920x1080 at 60 Hz"))
    assert wrong_screen(forced, SimpleNamespace(display_mode="2560x1440 at 60 Hz")) is None
    assert wrong_screen(forced, SimpleNamespace(display_mode=None)) is None          # unknown: not judged
    refused = SimpleNamespace(requested=forced.requested, adapter=forced.adapter,
                              record=SimpleNamespace(refused={"resolution": "not seen"}))
    assert wrong_screen(refused, SimpleNamespace(display_mode="1920x1080 at 60 Hz")) is None


def test_runs_at_the_wrong_screen_mode_are_stored_without_a_score():
    from app.ui.frame_capture_panel import mark_unverified
    from app.automation.workload import WorkloadResult
    win = SimpleNamespace(result=WorkloadResult(status="completed", score=177.0))
    capture = SimpleNamespace(windows=[win], message="4 of 4 runs")
    mark_unverified(capture, SimpleNamespace(unchecked=None, mismatch_after_run=None),
                    screen="the screen was 1920x1080 at 60 Hz during the benchmark, not the chosen 2560x1440")
    assert win.result.status == "invalid" and win.result.score is None and "not the chosen 2560x1440" in capture.message
