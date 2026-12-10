from __future__ import annotations

import re
import numpy as np
from dataclasses import dataclass, field

from .config import (
    DEFAULT_WPM, WPM_STD, AVG_WORD_LENGTH, ERROR_WEIGHTS,
    PROB_AUTOCOMPLETE, AUTOCOMPLETE_MIN_LEN, AUTOCOMPLETE_PREFIX, TIME_COMPLETION_PAUSE, TIME_TAB,
    PROB_MISSED_SHIFT, PROB_SHIFT_HELD,
    SPEED_BOOST_COMMON_WORD, SPEED_PENALTY_COMPLEX_WORD,
    SPEED_BOOST_REPETITION, SPEED_BOOST_CLOSE_KEYS, SPEED_BOOST_BIGRAM,
    KEYSTROKE_LOG_SIGMA, TIME_BACKSPACE_MEAN, TIME_BACKSPACE_STD,
    TIME_REACTION_MEAN, TIME_REACTION_STD, TIME_ARROW_MEAN, TIME_ARROW_STD,
    TIME_DIRECT_ACCENT_PENALTY, TIME_COMPOSED_ACCENT_PENALTY,
    TIME_UPPERCASE_PENALTY,
    FATIGUE_BURST_LEN, FATIGUE_BURST_FACTOR, FATIGUE_BURST_MAX,
    REFERENCE_WPM, PAUSE_WPM_EXPONENT,
    DRIFT_CORRECTION_PROB, COMPLEX_WORD_ERROR_MULT,
    COMMON_WORD_ERROR_MULT, COMPOSED_ACCENT_ERROR_MULT, PUNCTUATION_ERROR_MULT,
    FAR_KEY_PENALTY, FAR_KEY_THRESHOLD, CLOSE_KEY_THRESHOLD,
    MIN_KEYSTROKE_TIME, MIN_REACTION_TIME, MIN_BACKSPACE_TIME, MIN_ARROW_TIME,
    MIN_SPEED_MULTIPLIER,
    RHYTHM_PRESETS, DEFAULT_RHYTHM, FLUENCY_BURST_LEN,
    TIME_BULK_BACKSPACE,
)
from .keyboard import KeyboardLayout
from .language import get_word_difficulty, is_common_bigram


@dataclass
class TypingState:
    current_text: str = ""
    target_text: str = ""
    total_time: float = 0.0
    history: list[tuple[float, str, int]] = field(default_factory=list)
    last_char_typed: str | None = None
    fatigue_multiplier: float = 1.0
    mental_cursor_pos: int = 0
    caret_pos: int = 0
    word_fix_pos: int | None = None
    word_fix_phase: str = "seek"
    fluency_chars: int = 0
    burst_chars: int = 0
    divergence_ptr: int = 0
    seen_words: set = field(default_factory=set)


class MarkovTyper:
    def __init__(self, target_text: str, target_wpm: float = DEFAULT_WPM, layout: str = "qwerty",
                 rhythm: str = DEFAULT_RHYTHM):
        if not isinstance(target_text, str) or len(target_text) == 0:
            raise ValueError("target_text must be a non-empty string")
        if not isinstance(target_wpm, (int, float)) or target_wpm <= 0:
            raise ValueError("target_wpm must be a positive number")
        if rhythm not in RHYTHM_PRESETS:
            raise ValueError(f"rhythm must be one of {sorted(RHYTHM_PRESETS)}")

        self.target_text = target_text
        self.keyboard = KeyboardLayout(layout)
        self.rhythm = RHYTHM_PRESETS[rhythm]
        self.rhythm_name = rhythm
        self.indent_unit = self._detect_indent_unit() if rhythm == "coding" else 4

        base = self.rhythm["base_error_rate"]
        self.prob_error = base * ERROR_WEIGHTS["error"]
        self.prob_omission = base * ERROR_WEIGHTS["omission"]
        self.prob_insertion = base * ERROR_WEIGHTS["insertion"]
        self.prob_doubling = base * ERROR_WEIGHTS["doubling"]
        self.prob_swap = base * ERROR_WEIGHTS["swap"]
        self.prob_notice = self.rhythm["prob_notice_error"]
        self.prob_word_level = self.rhythm["prob_word_level_correction"]
        self.state = TypingState(target_text=target_text)

        self.session_wpm = np.random.normal(target_wpm, WPM_STD)
        self.session_wpm = max(10, self.session_wpm)
        self.base_keystroke_time = 60 / (self.session_wpm * AVG_WORD_LENGTH)

        self.state.history.append((0.0, f"INIT (WPM: {self.session_wpm:.1f})", 0))

    def _get_current_word_context(self) -> str | None:
        idx = self.state.mental_cursor_pos
        if idx >= len(self.target_text):
            return None
        start = idx
        while start > 0 and self.target_text[start - 1] != ' ':
            start -= 1
        end = idx
        while end < len(self.target_text) and self.target_text[end] != ' ':
            end += 1
        return self.target_text[start:end]

    def _detect_indent_unit(self) -> int:
        units = [n for n in (len(ln) - len(ln.lstrip(' ')) for ln in self.target_text.split('\n'))
                 if n]
        return min(units) if units else 4

    def _at_word_start(self) -> bool:
        i = self.state.mental_cursor_pos
        ch = self.target_text[i]
        if not (ch.isalpha() or ch == '_'):
            return False
        return i == 0 or not (self.target_text[i - 1].isalnum() or self.target_text[i - 1] == '_')

    def _upcoming_word(self) -> str:
        i = j = self.state.mental_cursor_pos
        while j < len(self.target_text) and (self.target_text[j].isalnum() or self.target_text[j] == '_'):
            j += 1
        return self.target_text[i:j]

    def _word_seen_before(self, word: str) -> bool:
        return word in self.state.seen_words

    def _transition_kind(self) -> str:
        """Classify the boundary being crossed, from the previous typed char."""
        prev = self.state.last_char_typed
        if prev is None:
            return "start"
        if prev == '\n':
            return "paragraph"
        if prev == ' ':
            before = self.state.current_text[-2] if len(self.state.current_text) >= 2 else ''
            return "sentence" if before in '.!?' else "word"
        return "within"

    def _boundary_pause(self) -> float:
        """Mixture pause drawn from the log-normal component for this boundary."""
        kind = self._transition_kind()
        if kind in ("word", "sentence", "paragraph"):
            median, sigma = self.rhythm[f"{kind}_pause"]
            scale = (REFERENCE_WPM / self.session_wpm) ** PAUSE_WPM_EXPONENT
            return median * scale * np.random.lognormal(0.0, sigma)
        return 0.0

    def _update_fatigue(self) -> None:
        """Bounded burst fatigue: drift builds only past the burst length and is
        wiped by a planning pause — never the permanent 1.5x slow-down."""
        burst = self.state.burst_chars
        if burst <= FATIGUE_BURST_LEN:
            self.state.fatigue_multiplier = 1.0
        else:
            self.state.fatigue_multiplier = min(
                FATIGUE_BURST_MAX,
                self.state.fatigue_multiplier * FATIGUE_BURST_FACTOR)

    def _calculate_keystroke_time(self, char_to_type: str) -> float:
        keystroke_time = self.base_keystroke_time * self.state.fatigue_multiplier

        current_word = self._get_current_word_context()
        if current_word:
            difficulty = get_word_difficulty(current_word)
            if difficulty == "common":
                keystroke_time *= SPEED_BOOST_COMMON_WORD
            elif difficulty == "complex":
                keystroke_time *= SPEED_PENALTY_COMPLEX_WORD

        if self.state.last_char_typed:
            if self.state.last_char_typed.lower() == char_to_type.lower():
                keystroke_time *= SPEED_BOOST_REPETITION  # letter repetition
            elif is_common_bigram(self.state.last_char_typed, char_to_type):
                keystroke_time *= SPEED_BOOST_BIGRAM
            else:
                dist = self.keyboard.get_distance(self.state.last_char_typed, char_to_type)
                if 0 < dist < CLOSE_KEY_THRESHOLD:
                    keystroke_time *= SPEED_BOOST_CLOSE_KEYS
                elif dist > FAR_KEY_THRESHOLD:
                    keystroke_time *= FAR_KEY_PENALTY

        if self.keyboard.is_composed_accent(char_to_type):
            keystroke_time += TIME_COMPOSED_ACCENT_PENALTY
        elif self.keyboard.is_direct_accent(char_to_type):
            keystroke_time += TIME_DIRECT_ACCENT_PENALTY
        elif char_to_type.isupper():
            keystroke_time += TIME_UPPERCASE_PENALTY

        # Apply floor to prevent unrealistic stacking of boosts
        keystroke_time = max(MIN_SPEED_MULTIPLIER * self.base_keystroke_time, keystroke_time)

        # Mean-preserving log-normal jitter (right-skewed, like real IKI)
        dt = keystroke_time * np.random.lognormal(-0.5 * KEYSTROKE_LOG_SIGMA ** 2, KEYSTROKE_LOG_SIGMA)
        dt += self._boundary_pause()  # mixture pause at word/sentence/paragraph boundary
        return max(MIN_KEYSTROKE_TIME, dt)

    def step(self) -> tuple[float, str, str] | None:
        # Continue an in-progress word-level (arrow-key) correction, if any.
        if self.state.word_fix_pos is not None:
            return self._word_correction_step()

        # 1. Check for completion
        if self.state.current_text == self.target_text:
            return None

        # --- MONITORING & CORRECTION PHASE ---

        # Calculate divergence point
        first_error_pos = len(self.target_text)
        ct = self.state.current_text
        min_len = min(len(ct), len(self.target_text))
        i = self.state.divergence_ptr
        if i > min_len:
            i = 0
        while i < min_len:
            if ct[i] != self.target_text[i]:
                break
            i += 1
        first_error_pos = i if i < min_len else len(self.target_text)
        self.state.divergence_ptr = min(i, len(ct))

        # Also consider over-typing as an error
        if len(self.state.current_text) > len(self.target_text) and first_error_pos == len(self.target_text):
            first_error_pos = len(self.target_text)

        # Do we have an error?
        if first_error_pos < len(self.state.current_text):
            should_correct = False

            last_action = self.state.history[-1][1] if self.state.history else ""

            # Case 0: CONTINUED BACKSPACING (Critical)
            if "BACKSPACE" in last_action:
                should_correct = True

            # Case A: End of text (Always correct)
            elif self.state.mental_cursor_pos >= len(self.target_text):
                should_correct = True

            # Case B: End of Word / Context Check
            elif len(self.state.current_text) > 0:
                last_char = self.state.current_text[-1]
                distance = len(self.state.current_text) - first_error_pos

                # Check at word boundaries (Strict)
                if last_char in ' \n\t.,;!?:()[]{}<>"\'':
                    should_correct = True

                # Drift Check (Don't let errors linger)
                elif distance >= 2:
                    if np.random.random() < DRIFT_CORRECTION_PROB:
                        should_correct = True

                # Immediate reaction (1 char past error)
                elif distance == 1:
                    if np.random.random() < self.prob_notice:
                        should_correct = True

            if should_correct:
                # Reaction time (only if we weren't already backspacing)
                if "BACKSPACE" not in last_action:
                    dt = np.random.normal(TIME_REACTION_MEAN, TIME_REACTION_STD)
                    self.state.total_time += max(MIN_REACTION_TIME, dt)

                # Deferred (word-level) correction: if correct characters were
                # typed past the error and it is a lone substitution, navigate
                # back to it with arrow keys and fix it in place.
                distance = len(self.state.current_text) - first_error_pos
                if ("BACKSPACE" not in last_action and distance >= 2
                        and self._is_clean_substitution(first_error_pos)
                        and np.random.random() < self.prob_word_level):
                    self.state.word_fix_pos = first_error_pos
                    self.state.word_fix_phase = "seek"
                    self.state.caret_pos = len(self.state.current_text)
                    return self._word_correction_step()

                # Immediate (character-level) correction: backspace from the end.
                dt = max(MIN_BACKSPACE_TIME, np.random.normal(TIME_BACKSPACE_MEAN, TIME_BACKSPACE_STD))
                self.state.total_time += dt
                self.state.current_text = self.state.current_text[:-1]

                event = (self.state.total_time, "BACKSPACE", len(self.state.current_text))
                self.state.history.append(event)

                # Sync mental cursor immediately
                self.state.mental_cursor_pos = len(self.state.current_text)
                return event

        # --- TYPING PHASE ---

        # Sync mental cursor if we backspaced (redundant safety)
        if self.state.mental_cursor_pos > len(self.state.current_text):
            self.state.mental_cursor_pos = len(self.state.current_text)

        if self.state.mental_cursor_pos >= len(self.target_text):
            return None

        char_intended = self.target_text[self.state.mental_cursor_pos]

        # Coding indentation: press Tab per indent level instead of typing the
        # leading spaces (the IDE handles indentation).
        if (self.rhythm_name == "coding" and char_intended in ' \t'
                and self.state.current_text == self.target_text[:self.state.mental_cursor_pos]
                and (self.state.mental_cursor_pos == 0
                     or self.target_text[self.state.mental_cursor_pos - 1] == '\n')):
            j = self.state.mental_cursor_pos
            while j < len(self.target_text) and self.target_text[j] in ' \t':
                j += 1
            ws = self.target_text[self.state.mental_cursor_pos:j]
            tabs = ws.count('\t') + round(ws.count(' ') / self.indent_unit)
            self.state.total_time += tabs * TIME_TAB
            self.state.current_text += ws
            self.state.last_char_typed = ws[-1]
            event = (self.state.total_time, f"TAB_INDENT '{tabs}|{ws}'", len(self.state.current_text))
            self.state.history.append(event)
            self.state.mental_cursor_pos += len(ws)
            return event

        # Coding autocomplete: finish a repeated identifier from a prefix + accept
        # key instead of typing it in full (IDE completion, ~30% accept rate).
        if (self.rhythm_name == "coding"
                and self.state.current_text == self.target_text[:self.state.mental_cursor_pos]
                and self._at_word_start()):
            word = self._upcoming_word()
            if (len(word) >= AUTOCOMPLETE_MIN_LEN and self._word_seen_before(word)
                    and np.random.random() < PROB_AUTOCOMPLETE):
                prefix = word[:AUTOCOMPLETE_PREFIX]
                dt = sum(self._calculate_keystroke_time(ch) for ch in prefix) + TIME_COMPLETION_PAUSE
                self.state.total_time += dt
                self.state.current_text += word
                self.state.last_char_typed = word[-1]
                event = (self.state.total_time, f"TYPED_COMPLETE '{prefix}|{word}'", len(self.state.current_text))
                self.state.history.append(event)
                self.state.mental_cursor_pos += len(word)
                return event

        # If the character is not on our keyboard, type it literally (no error modeling)
        if not self.keyboard.has_key(char_intended) and char_intended != ' ':
            self._update_fatigue()
            self.state.burst_chars += 1
            dt = self.base_keystroke_time * self.state.fatigue_multiplier
            dt = max(MIN_KEYSTROKE_TIME, dt * np.random.lognormal(-0.5 * KEYSTROKE_LOG_SIGMA ** 2, KEYSTROKE_LOG_SIGMA))
            self.state.total_time += dt
            self.state.current_text += char_intended
            self.state.last_char_typed = char_intended
            event = (self.state.total_time, f"TYPED '{char_intended}'", len(self.state.current_text))
            self.state.history.append(event)
            self.state.mental_cursor_pos += 1
            return event

        self._update_fatigue()
        self.state.burst_chars += 1
        if self._at_word_start():
            self.state.seen_words.add(self._upcoming_word())

        # Thinking-then-fluent: a planning pause precedes a cleaner burst.
        if self._transition_kind() in ("sentence", "paragraph"):
            self.state.fluency_chars = FLUENCY_BURST_LEN
            self.state.burst_chars = 0
            self._update_fatigue()
        error_scale = 1.0
        if self.state.fluency_chars > 0:
            error_scale = self.rhythm["planning_fluency"]
            self.state.fluency_chars -= 1

        # Swap Error (Anticipation)
        # Example: "the" -> "hte". We type char_after first, then char_intended.
        if len(self.target_text) > self.state.mental_cursor_pos + 1:
            char_after = self.target_text[self.state.mental_cursor_pos + 1]
            if char_after != ' ' and char_after != char_intended:
                if np.random.random() < self.prob_swap * error_scale:
                    # Type the anticipated character first
                    dt1 = self._calculate_keystroke_time(char_after)
                    self.state.total_time += dt1
                    self.state.current_text += char_after

                    # Then type the intended character (producing a real swap)
                    dt2 = self._calculate_keystroke_time(char_intended)
                    self.state.total_time += dt2
                    self.state.current_text += char_intended

                    self.state.last_char_typed = char_intended
                    event = (self.state.total_time, f"TYPED_SWAP '{char_after}{char_intended}'", len(self.state.current_text))
                    self.state.history.append(event)
                    self.state.mental_cursor_pos += 2
                    return event

        # Omission (OX): skip a letter, typing the next one in its place ("major" -> "maor")
        if char_intended.isalpha() and self.state.mental_cursor_pos + 1 < len(self.target_text):
            char_after = self.target_text[self.state.mental_cursor_pos + 1]
            if char_after != ' ' and np.random.random() < self.prob_omission * error_scale:
                dt = self._calculate_keystroke_time(char_after)
                self.state.total_time += dt
                self.state.current_text += char_after
                self.state.last_char_typed = char_after
                event = (self.state.total_time, f"TYPED_OMIT '{char_after}'", len(self.state.current_text))
                self.state.history.append(event)
                self.state.mental_cursor_pos += 2  # both the skipped and placed char are consumed
                return event

        # Insertion (XO): an extra neighbouring key before the intended letter ("this" -> "thjis")
        if char_intended != ' ' and np.random.random() < self.prob_insertion * error_scale:
            extra = self.keyboard.get_random_neighbor(char_intended)
            dt = self._calculate_keystroke_time(extra)
            self.state.total_time += dt
            self.state.current_text += extra
            self.state.last_char_typed = extra
            event = (self.state.total_time, f"TYPED_INSERT '{extra}'", len(self.state.current_text))
            self.state.history.append(event)
            return event

        # Doubling (DOUB12): type a single letter twice ("operation" -> "opperation")
        if char_intended.isalpha() and np.random.random() < self.prob_doubling * error_scale:
            dt1 = self._calculate_keystroke_time(char_intended)
            self.state.total_time += dt1
            self.state.current_text += char_intended
            dt2 = self._calculate_keystroke_time(char_intended)
            self.state.total_time += dt2
            self.state.current_text += char_intended
            self.state.last_char_typed = char_intended
            event = (self.state.total_time, f"TYPED_DOUBLE '{char_intended}{char_intended}'", len(self.state.current_text))
            self.state.history.append(event)
            self.state.mental_cursor_pos += 1  # only the first copy is the intended letter
            return event

        # Normal Typing (Success or Error)
        current_prob_error = self.prob_error
        word_diff = get_word_difficulty(self._get_current_word_context() or "")
        if word_diff == "complex":
            current_prob_error *= COMPLEX_WORD_ERROR_MULT
        elif word_diff == "common":
            current_prob_error *= COMMON_WORD_ERROR_MULT
        if self.keyboard.is_composed_accent(char_intended):
            current_prob_error *= COMPOSED_ACCENT_ERROR_MULT
        elif not char_intended.isalnum() and char_intended != ' ':
            current_prob_error *= PUNCTUATION_ERROR_MULT
        current_prob_error *= error_scale

        # Case errors (Shift mistakes): the correct letter with the wrong case.
        case_error_prob = 0.0
        if char_intended.isalpha() and char_intended.swapcase() != char_intended:
            if char_intended.isupper():
                # Forgot to press Shift ("The" -> "the").
                case_error_prob = PROB_MISSED_SHIFT
            else:
                # Shift held too long after an uppercase key ("The" -> "THe").
                prev = self.state.last_char_typed
                if prev is not None and prev.isalpha() and prev.isupper():
                    case_error_prob = PROB_SHIFT_HELD
        case_error_prob *= error_scale

        wrong_char = None
        if case_error_prob and np.random.random() < case_error_prob:
            wrong_char = char_intended.swapcase()
        elif np.random.random() < current_prob_error:
            wrong_char = self.keyboard.get_random_neighbor(char_intended)

        if wrong_char is not None:
            # Generate Error
            dt = self._calculate_keystroke_time(wrong_char)
            self.state.total_time += dt
            self.state.current_text += wrong_char
            self.state.last_char_typed = wrong_char
            event = (self.state.total_time, f"TYPED_ERROR '{wrong_char}'", len(self.state.current_text))
            self.state.history.append(event)
            self.state.mental_cursor_pos += 1
        else:
            # Success
            dt = self._calculate_keystroke_time(char_intended)
            self.state.total_time += dt
            self.state.current_text += char_intended
            self.state.last_char_typed = char_intended
            event = (self.state.total_time, f"TYPED '{char_intended}'", len(self.state.current_text))
            self.state.history.append(event)
            self.state.mental_cursor_pos += 1

        return event

    def _is_clean_substitution(self, err: int) -> bool:
        """True if the divergence is a single wrong character with the rest of
        the typed text still aligned to the target (fixable in place)."""
        ct, tt = self.state.current_text, self.target_text
        return len(ct) <= len(tt) and ct[err + 1:] == tt[err + 1:len(ct)]

    def _word_correction_step(self) -> tuple[float, str, str]:
        """Emit one keystroke of a word-level correction: arrow-left to the
        error, replace the wrong character, then arrow-right back to resume."""
        e = self.state.word_fix_pos
        ct = self.state.current_text

        if self.state.word_fix_phase == "seek":
            # Navigate left until the caret sits just past the wrong character.
            if self.state.caret_pos > e + 1:
                self.state.caret_pos -= 1
                self.state.total_time += max(MIN_ARROW_TIME, np.random.normal(TIME_ARROW_MEAN, TIME_ARROW_STD))
                event = (self.state.total_time, "ARROW_LEFT", len(ct))
            else:
                self.state.total_time += max(MIN_BACKSPACE_TIME, np.random.normal(TIME_BACKSPACE_MEAN, TIME_BACKSPACE_STD))
                self.state.current_text = ct[:e] + ct[e + 1:]
                self.state.caret_pos = e
                self.state.word_fix_phase = "type"
                event = (self.state.total_time, "BACKSPACE", len(self.state.current_text))
            self.state.history.append(event)
            return event

        if self.state.word_fix_phase == "type":
            correct = self.target_text[e]
            self.state.total_time += self._calculate_keystroke_time(correct)
            self.state.current_text = ct[:e] + correct + ct[e:]
            self.state.caret_pos = e + 1
            self.state.last_char_typed = correct
            self.state.word_fix_phase = "return"
            event = (self.state.total_time, f"TYPED '{correct}'", len(self.state.current_text))
            self.state.history.append(event)
            return event

        # phase == "return": navigate right back to the end, then resume typing.
        if self.state.caret_pos < len(ct):
            self.state.caret_pos += 1
            self.state.total_time += max(MIN_ARROW_TIME, np.random.normal(TIME_ARROW_MEAN, TIME_ARROW_STD))
            event = (self.state.total_time, "ARROW_RIGHT", len(ct))
            self.state.history.append(event)
            return event

        self.state.word_fix_pos = None
        self.state.word_fix_phase = "seek"
        self.state.mental_cursor_pos = len(ct)
        return self.step()

    def run(self) -> tuple[float, list[tuple[float, str, str]]]:
        steps = 0
        max_steps = len(self.target_text) * 10
        while self.step() is not None:
            steps += 1
            if steps > max_steps:
                break
        return self.state.total_time, self.state.history


_SENTENCE_RE = re.compile(r'[^.!?\n]*[.!?\n]?[ \t]*')


def _split_sentences(text: str) -> list[str]:
    parts = [m.group() for m in _SENTENCE_RE.finditer(text) if m.group()]
    return parts if "".join(parts) == text else [text]


def _emit_segment(history, seg, prefix, t_off, wpm, layout, rhythm):
    total, sub = MarkovTyper(seg, target_wpm=wpm, layout=layout, rhythm=rhythm).run()
    plen = len(prefix)
    for st, action, cur in sub:
        if "INIT" not in action:
            history.append((t_off + st, action, plen + len(cur)))
    return t_off + total


def _revision_keep(draft, target):
    """Longest shared leading run of draft and target, trimmed back to a word
    boundary — the point a writer backspaces to (leading-edge revision)."""
    n = 0
    while n < len(draft) and n < len(target) and draft[n] == target[n]:
        n += 1
    cut = draft.rfind(' ', 0, n)
    return cut + 1 if cut != -1 else 0


def _emit_delete_to(history, draft, keep, prefix, t_off):
    t = t_off
    plen = len(prefix)
    for k in range(len(draft) - 1, keep - 1, -1):
        t += TIME_BULK_BACKSPACE
        history.append((t, "BACKSPACE", plen + k))
    return t


def build_history(text, target_wpm=DEFAULT_WPM, layout="qwerty", rhythm=DEFAULT_RHYTHM, paraphraser=None):
    """Full keystroke history for the text. When the rhythm reformulates and a
    paraphraser is set, some sentences are drafted as a paraphrase, then revised
    to the target by deleting only from the divergence point (keeping the shared
    leading words) — an immediate, leading-edge revision (Thorson 2000)."""
    prob_paraphrase = RHYTHM_PRESETS[rhythm].get("prob_paraphrase", 0.0)
    if paraphraser is None or prob_paraphrase <= 0:
        return MarkovTyper(text, target_wpm=target_wpm, layout=layout, rhythm=rhythm).run()

    history = [(0.0, "INIT", "")]
    t_off = 0.0
    committed = ""
    for sent in _split_sentences(text):
        core = sent.strip()
        if len(core) >= 12 and np.random.random() < prob_paraphrase:
            draft = paraphraser.paraphrase(core)
            if draft and draft.strip() and draft.strip().lower() != core.lower():
                lead = sent[:len(sent) - len(sent.lstrip())]
                draft_typed = lead + draft
                t_off = _emit_segment(history, draft_typed, committed, t_off, target_wpm, layout, rhythm)
                keep = _revision_keep(draft_typed, sent)
                t_off = _emit_delete_to(history, draft_typed, keep, committed, t_off)
                t_off = _emit_segment(history, sent[keep:], committed + sent[:keep],
                                      t_off, target_wpm, layout, rhythm)
                committed += sent
                continue
        t_off = _emit_segment(history, sent, committed, t_off, target_wpm, layout, rhythm)
        committed += sent
    return t_off, history
