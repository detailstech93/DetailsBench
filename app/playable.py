"""Is a game playable at the tested settings, from its frame times (vault "Plan - playable verdict in game reports").

Every limit is from a study with players, none from us:
  30 FPS average    under it players rate the game under 3 of 5 (44 people, 7 to 500 FPS: Tokey, NOSSDAV 2025), and it
                    is Valve's own line for a playable game on Steam Deck and Steam Machine
  60 FPS average    rated about 4 of 5 (same study; Xu and Claypool, MMSys 2024, 11 games)
  the slow parts    the speed 95% of the frames reach or beat: from 50 FPS always acceptable, from 25 almost always
                    (Liu, Claypool, Kuwahara, Scovell, CHI 2023, 33 people)
  the unevenness    the standard deviation of the frame times: 10.7 ms is rated 4 of 5, 28.6 ms 3 of 5 (MMSys 2024)
The 1% low is not used: of the floors tried in CHI 2023 the 99% one says the least about how a game feels.
"""

from math import ceil, inf, sqrt
from typing import Mapping, Optional

PLAYABLE_FPS, SMOOTH_FPS = 30.0, 60.0
PLAYABLE_FLOOR, SMOOTH_FLOOR = 25.0, 50.0
PLAYABLE_SD, SMOOTH_SD = 28.6, 10.7

SMOOTH, PLAYABLE, UNEVEN, NOT = "Smooth", "Playable", "Playable, not steady", "Not playable"
COLOUR = {SMOOTH: "ok", PLAYABLE: "ok", UNEVEN: "care", NOT: "bad"}
# a result from before 2026-12-23: the speed 95% of its frames reach was not kept, so two words can be possible
MAYBE_SMOOTH, UNKNOWN = "Playable, maybe smooth", "Playable, steadiness not known"
SCENE_SECONDS = 120     # longer than Cyberpunk's benchmark (64 s; 100 s with a long hold), whose frame count is not kept


def level(fps: float, floor: float, sd: float) -> str:
    if fps < PLAYABLE_FPS:
        return NOT
    if floor < PLAYABLE_FLOOR or sd > PLAYABLE_SD:
        return UNEVEN
    return SMOOTH if fps >= SMOOTH_FPS and floor >= SMOOTH_FLOOR and sd <= SMOOTH_SD else PLAYABLE


def _numbers(run: Mapping) -> Optional[dict]:
    """The run's numbers, of the frames the game itself makes: a generated frame does not answer the player's hand."""
    m = {k: v.get("value") for k, v in (run.get("metrics") or {}).items() if isinstance(v, Mapping)}
    out = {"fps": m.get("rendered_fps") or m.get("avg_fps") or run.get("score"), "floor": m.get("floor_95_fps"),
           "sd": m.get("stdev_frametime_ms")}
    if any(v is None for v in out.values()):
        return None                    # a run from before 2026-12-23
    return {**out, "long": m.get("stutters_long") or 0, "longest": m.get("max_frametime_ms"),
            "made": "rendered_fps" in m}


def generated(settings) -> bool:
    """Frame generation is on in the (name, value) pairs."""
    return any("frame gen" in k.lower() and v.strip().lower() not in ("off", "0", "no", "false", "", "the game has none")
               for k, v in settings)


def _said(fps, floor, sd, long, made, holds=()) -> tuple:
    word = level(fps, floor, sd)
    why = [f"{fps:.0f} FPS" + (" before frame generation" if made else " on average"),
           f"95% of frames at {floor:.0f} FPS or faster"]
    if sd > (SMOOTH_SD if word == PLAYABLE else PLAYABLE_SD):
        why.append(f"frame times uneven ({sd:.0f} ms)")
    if long:
        why.append(f"{long:.1f} long stutters per run" + (f" ({', '.join(holds)})" if holds else ""))
    return word, why


def kept(metrics: Mapping, fps: Optional[float], frame_gen: bool = False) -> Optional[tuple]:
    """(word, colour, why) from a result's kept numbers ({name: {mean, min, max}}), as the library has them. Without
    the 95% speed: the word when every value it can have gives the same one, else that it is playable and what is not
    known. It is never under the 99% speed, and that one never under the 1% low."""
    def get(name, which="mean"):
        v = (metrics.get(name) or {}).get(which)
        return v if isinstance(v, (int, float)) else None
    made = get("rendered_fps")
    fps = made or get("avg_fps") or fps
    if not fps or frame_gen and not made:
        return None
    floor, sd = get("floor_95_fps"), get("stdev_frametime_ms")
    if floor and sd is not None:
        longest = get("max_frametime_ms", "max")
        word, why = _said(fps, floor, sd, get("stutters_long") or 0, bool(made),
                          [f"longest {longest:.0f} ms"] if longest else ())
        return word, COLOUR[word], ", ".join(why)
    low = None if made else get("p99_fps") or get("low_1pct_fps")       # older ones counted generated frames
    most = sd if sd is not None and not made else inf if made else _most_uneven(
        fps, get("low_1pct_fps", "min"), get("low_01pct_fps", "min"))
    least = most if sd is not None and not made else 0
    words = {level(fps, f, s) for f in (low or 0, inf) for s in (least, most)}
    word = words.pop() if len(words) == 1 else UNKNOWN if UNEVEN in words else MAYBE_SMOOTH
    why = f"{fps:.0f} FPS" + (" before frame generation" if made else " on average")
    if word in (UNKNOWN, MAYBE_SMOOTH):
        why += ", measured before the speed of 95% of the frames was kept"
    return word, COLOUR.get(word, "ok"), why


def _most_uneven(fps: float, low: Optional[float], lowest: Optional[float]) -> float:
    """The largest standard deviation (ms) frame times can have with this average, 1% low and 0.1% low."""
    if not low or not lowest:
        return inf
    mean, slow, slowest = 1000 / fps, 1000 / low, 1000 / lowest
    longest = slowest * ceil(fps * SCENE_SECONDS / 1000)        # one frame holding all the time of the slowest 0.1%
    return sqrt(max(slow * mean - mean ** 2 + 0.01 * slow * longest, 0))


def verdict(runs, settings=()) -> Optional[tuple]:
    """(word, colour, why) of a game's counted runs, or None when it can't be said. settings: (name, value) pairs."""
    each = [_numbers(r) for r in runs]
    if not each or None in each:
        return None
    made = all(n["made"] for n in each)
    if not made and generated(settings):
        return None                    # generated frames were counted, and how many the game made is not known
    fps, floor, sd, long = (sum(n[k] for n in each) / len(each) for k in ("fps", "floor", "sd", "long"))
    held = [n for n in each if n["long"]]
    holds = [f"in {len(held)} of {len(each)} runs"] if len(each) > 1 else []
    if held and all(n["longest"] for n in held):
        holds.append(f"longest {max(n['longest'] for n in held):.0f} ms")
    word, why = _said(fps, floor, sd, long, made, holds)
    own = [level(n["fps"], n["floor"], n["sd"]) for n in each]
    other = [(r.get("run_index"), w) for r, w in zip(runs, own) if w != word]
    if len(other) == 1:
        why.append(f"run {other[0][0]} alone: {other[0][1].lower()}")
    elif other:
        why.append("the runs differ: " + "; ".join(f"{own.count(w)} {w.lower()}" for w in COLOUR if w in own))
    return word, COLOUR[word], ", ".join(why)


def rows() -> list:
    """For "How it was measured"."""
    return [("Playable means", f"{PLAYABLE_FPS:.0f} FPS or more on average"),
            ("Smooth means", f"{SMOOTH_FPS:.0f} FPS or more, 95% of frames at {SMOOTH_FLOOR:.0f} FPS or faster, "
                             f"frame times within {SMOOTH_SD:g} ms (standard deviation)"),
            ("Not steady means", f"95% of frames do not reach {PLAYABLE_FLOOR:.0f} FPS, or frame times differ over "
                                 f"{PLAYABLE_SD:g} ms"),
            ("Long stutters", "named with the longest one, they do not change the word: no study tried only one or two "
                              "in a minute"),
            ("These limits", "from studies with players (WPI 2023 to 2025) and Valve's 30 FPS; they hold for the tested "
                             "scene, other places in the game can differ")]
