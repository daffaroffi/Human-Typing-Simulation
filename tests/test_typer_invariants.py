import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from humantyping.typer import MarkovTyper, build_history

TEXT = "the quick brown fox jumps over the lazy dog near the river bank every morning. " * 25


def test_last_event_matches_target():
    _, hist = MarkovTyper(TEXT, target_wpm=70, rhythm="messaging").run()
    assert hist[-1][2] == TEXT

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
