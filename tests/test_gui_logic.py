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


# --- Task 7: controller progress schema ---

def test_progress_schema_consistent():
    from humantyping.controller import TypingController
    events = []
    c = TypingController(on_progress=lambda d: events.append(dict(d)))
    # call internal progress directly (unit, no thread)
    c._on_progress({"state": "typing", "pct": 12.5, "done": 25, "total": 200, "remaining_s": 95.0})
    assert events[0] == {"state": "typing", "pct": 12.5, "done": 25, "total": 200, "remaining_s": 95.0}


def test_cancel_during_countdown_types_nothing(monkeypatch):
    """Smoke: start with start_delay=2, cancel at ~0.5s -> no TYPED events."""
    import types
    from humantyping import controller as ctrl

    sent = []

    class FakeKey:
        backspace = "bs"
        left = "lf"
        right = "rt"
        enter = "en"
        tab = "tb"

    class FakeKB:
        def tap(self, k):
            sent.append(("tap", k))

        def press(self, k):
            sent.append(("press", k))

        def release(self, k):
            sent.append(("release", k))

        def type(self, s):
            sent.append(("type", s))

    fake_pynput = types.ModuleType("pynput")
    fake_pynput.keyboard = types.SimpleNamespace(Controller=FakeKB, Key=FakeKey)
    monkeypatch.setitem(sys.modules, "pynput", fake_pynput)

    fake_winutil = types.SimpleNamespace(send_char=lambda ch: sent.append(("ch", ch)),
                                         send_key=lambda *a, **k: sent.append(("key", a, k)))
    monkeypatch.setattr(ctrl, "winutil", fake_winutil, raising=False)

    events = []
    c = ctrl.TypingController(on_progress=lambda d: events.append(dict(d)))
    c.start(text="hello world", wpm=300, rhythm="messaging", layout="qwerty",
            start_delay=2.0, start_pos=0.0)
    import time as _t
    _t.sleep(0.5)
    c.cancel()
    c._thread.join(timeout=5)
    typed = [s for s in sent if s[0] in ("ch", "type") and (len(s) < 2 or s[1])]
    assert not typed, typed[:10]
