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
