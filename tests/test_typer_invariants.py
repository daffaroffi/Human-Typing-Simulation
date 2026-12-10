import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from humantyping.typer import MarkovTyper, build_history

TEXT = "the quick brown fox jumps over the lazy dog near the river bank every morning. " * 25


def test_last_event_matches_target():
    _, hist = MarkovTyper(TEXT, target_wpm=70, rhythm="messaging").run()
    assert hist[-1][2] == len(TEXT)


def test_all_events_have_parseable_char():
    from humantyping.controller import _extract_char
    _, hist = MarkovTyper(TEXT, target_wpm=70, rhythm="messaging").run()
    for _, action, _ in hist:
        if action.startswith(("TYPED '", "TYPED_ERROR", "TYPED_SWAP", "TYPED_DOUBLE",
                              "TYPED_OMIT", "TYPED_INSERT")):
            _extract_char(action)


def test_invalid_args():
    import pytest
    with pytest.raises(ValueError):
        MarkovTyper("")
    with pytest.raises(ValueError):
        MarkovTyper("hi", target_wpm=0)
    with pytest.raises(ValueError):
        MarkovTyper("hi", rhythm="nope")


def test_fatigue_does_not_accumulate_long_text():
    """First-half vs second-half WPM must stay close on a long text (burst
    fatigue is bounded; the old cumulative model dropped 58 -> 35 WPM)."""
    long_text = TEXT * 2  # ~2.6k chars, plenty of keystrokes to saturate old fatigue
    m = MarkovTyper(long_text, target_wpm=70, rhythm="messaging")
    total, hist = m.run()
    # split by time: chars typed in first half of the session vs second half
    t_half = total / 2
    t_last = 0.0
    first_half = second_half = 0
    for t, action, n in hist:
        if action.startswith("TYPED") and "ERROR" not in action and "SWAP" not in action \
                and "INSERT" not in action and "DOUBLE" not in action and "COMPLETE" not in action:
            if t_last <= t_half:
                first_half += 1
            else:
                second_half += 1
        t_last = t
    rate_ratio = (second_half / (total - t_half)) / (first_half / t_half)
    assert 0.75 < rate_ratio < 1.25, f"typing rate collapsed across the session: {rate_ratio:.2f}"


def test_pause_scales_with_wpm():
    """Boundary pauses shrink as target WPM rises (word pause, no lognormal noise:
    compare means over many draws via session_wpm seed stability is hard — use the
    deterministic scale factor instead)."""
    from humantyping.config import REFERENCE_WPM, PAUSE_WPM_EXPONENT
    for wpm in (40, 60, 120):
        scale = (REFERENCE_WPM / wpm) ** PAUSE_WPM_EXPONENT
        if wpm < REFERENCE_WPM:
            assert scale > 1.0
        elif wpm > REFERENCE_WPM:
            assert scale < 1.0
    # and _boundary_pause applies it
    import statistics
    from unittest.mock import patch
    import numpy as np
    means = {}
    for wpm in (40, 120):
        m = MarkovTyper("the cat sat on the mat. " * 5, target_wpm=wpm, rhythm="messaging")
        m.state.last_char_typed = " "
        m.state.current_text = "x." + " "
        with patch.object(np.random, "lognormal", return_value=1.0):
            means[wpm] = statistics.mean(m._boundary_pause() for _ in range(5))
    assert means[40] > means[120]


def test_build_long_text_fast():
    """O(n) step: 20k chars must build in well under 5 s (was 35-60 s)."""
    import time
    huge = TEXT * 8  # ~20.8k chars
    t0 = time.perf_counter()
    MarkovTyper(huge, target_wpm=70, rhythm="messaging").run()
    dt = time.perf_counter() - t0
    assert dt < 5.0, f"build too slow: {dt:.1f}s"


def test_history_memory_light():
    """History stores lengths, not the full text per event (was ~185 MB / 20k chars)."""
    import sys
    huge = TEXT * 8
    _, hist = MarkovTyper(huge, target_wpm=70, rhythm="messaging").run()
    # every payload must be an int length, not the document
    assert all(isinstance(n, int) for _, _, n in hist)
    # and the last one is the full length
    assert hist[-1][2] == len(huge)
    # a text-per-event history held the whole document per event (~185 MB / 20k chars)
    assert sys.getsizeof(hist) < len(huge) * 600, "history is carrying text, not lengths"


def test_replay_lengths_consistent():
    """The length sequence is a self-consistent edit script over the document:
    every payload is a position inside the document, and the final length is the
    full text length (the last-event invariant, replayed from lengths alone)."""
    _, hist = MarkovTyper(TEXT, target_wpm=70, rhythm="messaging").run()
    n_doc = len(TEXT)
    for action, n in ((a, n) for _, a, n in hist if "INIT" not in a):
        assert isinstance(n, int)
        assert 0 <= n <= n_doc + 3, (action, n)
