import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from humantyping.gui import estimate_duration, format_progress


def test_estimate_duration():
    # 200 chars, wpm 70, messaging: must land between 30 and 120 seconds
    est = estimate_duration(200, 70, "messaging")
    assert 30 < est < 120, est


def test_estimate_duration_scales_with_wpm():
    slow = estimate_duration(200, 40, "messaging")
    fast = estimate_duration(200, 120, "messaging")
    assert fast < slow, (slow, fast)


def test_estimate_duration_rhythm_ordering():
    # writing pauses far more than messaging at the same speed
    assert (estimate_duration(200, 70, "writing")
            > estimate_duration(200, 70, "messaging"))


def test_estimate_duration_invalid_rhythm_falls_back():
    est = estimate_duration(200, 70, "nope")
    assert 30 < est < 120, est


def test_format_progress_consistent():
    s = format_progress(23.1, 34, 150, 72.0)
    assert s == "23.1% · 34/150 char · sisa 1:12"


def test_format_progress_under_a_minute():
    s = format_progress(80.0, 120, 150, 9.4)
    assert s == "80.0% · 120/150 char · sisa 0:09"


def test_format_progress_done():
    s = format_progress(100.0, 150, 150, 0.0)
    assert s == "100.0% · 150/150 char · sisa 0:00"


def test_format_progress_hours():
    s = format_progress(10.0, 200, 2000, 3 * 3600 + 5 * 60 + 7)
    assert s == "10.0% · 200/2000 char · sisa 3:05:07"
