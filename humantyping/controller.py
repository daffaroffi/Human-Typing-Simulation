from __future__ import annotations

import threading
import time
import unicodedata
from typing import Callable

from .typer import build_history
from .config import estimate_duration

_ASCII_MAP = {
    "—": "-", "–": "-", "‒": "-", "―": "-",
    "‘": "'", "’": "'", "‚": "'", "‛": "'",
    "“": '"', "”": '"', "„": '"',
    "…": "...", " ": " ", "•": "*", "→": "->", "·": "-",
}

BREAK_THRESHOLD = 0.6  # seconds; a pause longer than this counts as a break


def to_ascii(text: str) -> str:
    out = []
    for ch in text:
        if ch in _ASCII_MAP:
            out.append(_ASCII_MAP[ch])
        elif ord(ch) < 128:
            out.append(ch)
        else:
            norm = unicodedata.normalize("NFKD", ch)
            out.append("".join(c for c in norm if ord(c) < 128 and unicodedata.category(c) != "Mn"))
    return "".join(out)


def _extract_char(action: str) -> str:
    first_quote = action.index("'")
    last_quote = action.rindex("'")
    return action[first_quote + 1:last_quote]


def _is_error(action: str) -> bool:
    return any(k in action for k in ("ERROR", "SWAP", "OMIT", "INSERT", "DOUBLE"))


class TypingController:
    def __init__(self, on_progress: Callable | None = None,
                 on_sample: Callable | None = None,
                 on_state: Callable | None = None) -> None:
        self.on_progress = on_progress
        self.on_sample = on_sample
        self.on_state = on_state
        self.state = "idle"
        self.target_text = ""
        self._is_focused = None
        self._coding_indent = "tab"
        self._thread: threading.Thread | None = None
        self._pause = threading.Event()
        self._cancel = threading.Event()

    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def is_paused(self) -> bool:
        return self._pause.is_set()

    def start(self, text, wpm, rhythm, layout, start_delay, focus_once=None, is_focused=None,
              make_paraphraser=None, coding_indent="tab", start_pos=0.0) -> None:
        if self.is_running():
            return
        self._pause.clear()
        self._cancel.clear()
        self.target_text = text
        self._is_focused = is_focused
        self._coding_indent = coding_indent
        self._thread = threading.Thread(
            target=self._run,
            args=(text, wpm, rhythm, layout, start_delay, focus_once, make_paraphraser, start_pos),
            daemon=True)
        self._thread.start()

    def pause(self) -> None:
        if self.is_running() and not self._pause.is_set():
            self._pause.set()
            self._set_state("paused")

    def resume(self) -> None:
        if self.is_running() and self._pause.is_set():
            self._pause.clear()
            self._set_state("typing")

    def toggle(self) -> None:
        if self._pause.is_set():
            self.resume()
        else:
            self.pause()

    def cancel(self) -> None:
        self._cancel.set()
        self._pause.clear()

    def _set_state(self, state: str) -> None:
        self.state = state
        if self.on_state:
            self.on_state(state)

    def _on_progress(self, d: dict) -> None:
        """Forward a progress dict to on_progress (schema: state, pct, done, total, remaining_s)."""
        if self.on_progress:
            self.on_progress(d)

    def _blocked(self) -> bool:
        return self._pause.is_set() or (self._is_focused is not None and not self._is_focused())

    def _sleep(self, seconds: float) -> None:
        end = time.time() + seconds
        while True:
            if self._cancel.is_set():
                return
            if self._blocked():
                pstart = time.time()
                while self._blocked() and not self._cancel.is_set():
                    time.sleep(0.03)
                end += time.time() - pstart
                continue
            remaining = end - time.time()
            if remaining <= 0:
                return
            time.sleep(min(remaining, 0.02))

    def _run(self, text, wpm, rhythm, layout, start_delay, focus_once, make_paraphraser, start_pos) -> None:
        try:
            from pynput.keyboard import Controller, Key
        except ImportError:  # headless Linux: nothing to type into
            self._set_state("idle")
            return
        try:
            from . import winutil
        except Exception:
            winutil = None

        text = to_ascii(text)
        total = len(text)
        offset = min(int(max(0.0, min(1.0, start_pos)) * total), total)  # start position in the text
        effective = text[offset:]
        if not effective:
            self._on_progress({"state": "idle", "pct": 0.0, "done": 0, "total": total,
                               "remaining_s": 0.0})
            self._set_state("idle")
            return

        paraphraser = None
        if make_paraphraser:
            self._set_state("loading")
            paraphraser = make_paraphraser()
        try:
            _, history = build_history(effective, target_wpm=wpm, layout=layout, rhythm=rhythm,
                                       paraphraser=paraphraser)
        except ValueError:
            self._on_progress({"state": "idle", "pct": 0.0, "done": 0, "total": total,
                               "remaining_s": 0.0})
            self._set_state("idle")
            return

        total_time = history[-1][0] if history else 0.0
        keyboard = Controller()
        newline_shift = rhythm == "messaging"  # Shift+Enter avoids sending the message

        self._set_state("counting")
        # countdown: one progress event per second, cancelable between ticks
        remaining = max(0.0, float(start_delay))
        while remaining > 0 and not self._cancel.is_set():
            self._on_progress({"state": "counting", "countdown": max(1, int(round(remaining))),
                               "pct": 0.0, "done": 0, "total": total,
                               "remaining_s": estimate_duration(total, wpm, rhythm)})
            tick = min(1.0, remaining)
            time.sleep(tick)
            remaining -= tick
        if self._cancel.is_set():
            self._on_progress({"state": "idle", "pct": 0.0, "done": 0, "total": total,
                               "remaining_s": 0.0})
            self._set_state("idle")
            return
        if focus_once:
            focus_once()
            time.sleep(0.15)

        self._set_state("typing")
        self._on_progress({"state": "typing", "pct": 100.0 * offset / total if total else 0.0,
                           "done": offset, "total": total, "remaining_s": total_time,
                           "caret": offset})

        last_t = 0.0
        for t, action, _len_or_text in history:
            if "INIT" in action:
                continue
            if self._cancel.is_set():
                break
            delay = t - last_t
            self._sleep(delay)
            while self._blocked() and not self._cancel.is_set():
                time.sleep(0.03)  # target lost focus: wait, do not steal it
            if self._cancel.is_set():
                break
            last_t = t

            if "BACKSPACE" in action:
                keyboard.tap(Key.backspace)
            elif "ARROW_LEFT" in action:
                keyboard.tap(Key.left)
            elif "ARROW_RIGHT" in action:
                keyboard.tap(Key.right)
            elif "TAB_INDENT" in action:
                if self._coding_indent != "none":
                    n = int(_extract_char(action).split("|", 1)[0])
                    for _ in range(n):
                        keyboard.tap(Key.tab)
            elif "TYPED_COMPLETE" in action:
                prefix = _extract_char(action).split("|", 1)[0]
                for ch in to_ascii(prefix):
                    winutil.send_char(ch)
                keyboard.tap(Key.enter)
            elif "TYPED" in action:
                for ch in to_ascii(_extract_char(action)):
                    if ch == "\n":
                        winutil.send_key(0x0D, shift=newline_shift)
                    elif ch == "\t":
                        winutil.send_key(0x09)
                    else:
                        winutil.send_char(ch)

            typed = offset + len(current)
            self._on_progress({
                "state": "typing",
                "pct": 100.0 * typed / total if total else 100.0,
                "done": typed,
                "total": total,
                "remaining_s": max(0.0, total_time - t),
                "caret": min(typed, total),
            })
            if self.on_sample and "TYPED" in action:
                self.on_sample({"iki": delay, "error": _is_error(action),
                                "typed": typed, "break": delay >= BREAK_THRESHOLD})

        cancelled = self._cancel.is_set()
        done = not cancelled
        self._on_progress({"state": "done" if done else "idle",
                           "pct": 100.0 if done else (100.0 * offset / total if total else 0.0),
                           "done": offset + len(history[-1][2]) if history and done else offset,
                           "total": total,
                           "remaining_s": 0.0,
                           "caret": min(offset + len(history[-1][2]), total) if history and done else offset})
        self._set_state("done" if not cancelled else "idle")
