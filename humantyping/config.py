# --- UI (gui.py) ---
WPM_MIN = 30
WPM_MAX = 150
RENDER_FPS = 10          # caret re-render cap (frames per second)
SEE_EVERY_CHARS = 20     # scroll the caret into view at most this often
# Rough share of total runtime spent in boundary pauses per rhythm, used only
# for the instant duration estimate on the WPM slider (not the engine).
UI_ESTIMATE_PAUSE_RATIO = {"messaging": 0.15, "writing": 0.45, "coding": 0.4}

# Typing model configuration.
# User-facing settings live in config.json; the research-derived model constants
# stay here. See README for the config.json field specification.

import json
import os
import sys

SETTINGS_DEFAULTS = {
    "wpm": 60,
    "layout": "qwerty",
    "rhythm": "messaging",
    "start_delay": 3.0,
    "hotkey": "ctrl+alt+t",
    "graph_chars": 120,
    "coding_indent": "tab",
    "paraphrase_model_path": "",
    "text": "",
    "sound": True,
}


def config_path():
    if getattr(sys, "frozen", False):
        base = os.path.dirname(sys.executable)
    else:
        base = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base, "config.json")


def load_settings():
    settings = dict(SETTINGS_DEFAULTS)
    try:
        with open(config_path(), encoding="utf-8") as f:
            settings.update(json.load(f))
    except (OSError, ValueError):
        pass
    return settings


def save_settings(settings):
    with open(config_path(), "w", encoding="utf-8") as f:
        json.dump(settings, f, indent=2)


_settings = load_settings()

# --- user-facing (config.json) ---
DEFAULT_WPM = _settings["wpm"]
DEFAULT_LAYOUT = _settings["layout"]
DEFAULT_RHYTHM = _settings["rhythm"]
START_DELAY = _settings["start_delay"]
HOTKEY = _settings["hotkey"]
CODING_INDENT = _settings["coding_indent"]
PARAPHRASE_MODEL_PATH = _settings["paraphrase_model_path"]

# Average speed spread and word length
WPM_STD = 10
AVG_WORD_LENGTH = 5


def estimate_duration(n_chars: int, wpm: float, rhythm: str = "messaging") -> float:
    """Instant duration estimate (seconds) for the UI slider/countdown label.

    Pure arithmetic on the target WPM, not the engine: keystroke time from
    AVG_WORD_LENGTH, padded by a per-rhythm pause ratio. wpm<=0 falls back to
    DEFAULT_WPM; an unknown rhythm falls back to the messaging ratio.
    """
    target_wpm = float(wpm) if wpm and float(wpm) > 0 else float(DEFAULT_WPM)
    ratio = UI_ESTIMATE_PAUSE_RATIO.get(rhythm, UI_ESTIMATE_PAUSE_RATIO["messaging"])
    base_keystroke_time = 60.0 / (target_wpm * AVG_WORD_LENGTH)
    return n_chars * base_keystroke_time * (1.0 + ratio)

# Structural error-type mix (universal), from Dhakal et al. (CHI 2018, 136M
# keystrokes): substitution (1.65%) > omission (0.8%) > insertion (0.67%);
# transposition rarest. A rhythm's base_error_rate is split by these weights.
ERROR_WEIGHTS = {"error": 1.00, "omission": 0.48, "insertion": 0.25, "doubling": 0.15, "swap": 0.10}

# Case errors (Shift mistakes on letters) — correct letter, wrong case.
PROB_MISSED_SHIFT = 0.02   # uppercase intended, typed lowercase ("The" -> "the")
PROB_SHIFT_HELD = 0.01     # Shift released late after an uppercase key ("The" -> "THe")

# Correction behaviour.
DRIFT_CORRECTION_PROB = 0.7  # Probability to notice error at distance >= 2

# Error multipliers by context. Letters and digits are low; punctuation and
# other peripheral / shifted keys are struck less accurately.
COMPLEX_WORD_ERROR_MULT = 1.5
COMMON_WORD_ERROR_MULT = 0.1
COMPOSED_ACCENT_ERROR_MULT = 2.0
PUNCTUATION_ERROR_MULT = 2.5

# Speed factors (multipliers on keystroke time, < 1.0 = faster). Bigram/hand
# spread follows Dhakal et al.: repetition < alternation < same-hand < awkward.
SPEED_BOOST_COMMON_WORD = 0.6
SPEED_PENALTY_COMPLEX_WORD = 1.3
SPEED_BOOST_REPETITION = 0.74   # same letter twice (fastest)
SPEED_BOOST_BIGRAM = 0.83       # common hand-alternating bigram
SPEED_BOOST_CLOSE_KEYS = 0.9    # adjacent same-hand keys

# Key distance thresholds
CLOSE_KEY_THRESHOLD = 2.0
FAR_KEY_THRESHOLD = 4.0
FAR_KEY_PENALTY = 1.15

# Minimum speed multiplier to prevent unrealistic stacking of boosts
MIN_SPEED_MULTIPLIER = 0.15

# Time (in seconds)
KEYSTROKE_LOG_SIGMA = 0.35  # log-normal spread → right-skewed IKI (scales with speed)
TIME_BACKSPACE_MEAN = 0.12
TIME_BACKSPACE_STD = 0.02
TIME_REACTION_MEAN = 0.35
TIME_REACTION_STD = 0.1
TIME_ARROW_MEAN = 0.09
TIME_ARROW_STD = 0.02

# Floor values for time samples
MIN_KEYSTROKE_TIME = 0.06  # ~human physiological lower bound
MIN_REACTION_TIME = 0.1
MIN_BACKSPACE_TIME = 0.03
MIN_ARROW_TIME = 0.03

# Specific penalties
TIME_DIRECT_ACCENT_PENALTY = 0.15
TIME_COMPOSED_ACCENT_PENALTY = 0.4
TIME_UPPERCASE_PENALTY = 0.2

# Pauses scale with the requested speed: a 120-WPM typist does not keep a
# 60-WPM typist's 0.22 s word pause. Exponent < 1 keeps pauses visible at speed.
REFERENCE_WPM = 60.0
PAUSE_WPM_EXPONENT = 0.6

# Burst fatigue: a typist drifts slightly slower across a long uninterrupted
# burst and recovers at a planning pause. Bounded (never a permanent slow-down).
FATIGUE_BURST_LEN = 80        # keystrokes in a burst before drift starts
FATIGUE_BURST_FACTOR = 1.001  # drift per keystroke past the burst length
FATIGUE_BURST_MAX = 1.15      # hard cap on the drift multiplier

# Typing rhythm. Each preset carries the research-derived metrics for that
# context, so switching rhythm switches the whole model — no manual tuning:
#   pauses (median seconds, log sigma) follow a mixture of log-normal components
#     tied to text location (Baaijen et al. 2012).
#   planning_fluency — how much a planning pause lowers the error rate after it.
#   base_error_rate — split across error types by ERROR_WEIGHTS.
#   prob_notice_error / prob_word_level_correction — correction style. Messaging
#     is real-time and lightly edited (more immediate fixes, less reformulation);
#     writing is planned and revised (more deferred, word-level revision).
#   prob_paraphrase — chance a sentence is drafted then revised to the target
#     (composition reformulates more than instant messaging; code not at all).
RHYTHM_PRESETS = {
    "messaging": {
        "word_pause": (0.10, 0.4),
        "sentence_pause": (0.30, 0.5),
        "paragraph_pause": (0.5, 0.5),
        "planning_fluency": 0.9,
        "base_error_rate": 0.03,
        "prob_notice_error": 0.6,
        "prob_word_level_correction": 0.4,
        "prob_paraphrase": 0.10,
    },
    "writing": {
        "word_pause": (0.22, 0.5),
        "sentence_pause": (1.1, 0.6),
        "paragraph_pause": (2.4, 0.6),
        "planning_fluency": 0.5,
        "base_error_rate": 0.03,
        "prob_notice_error": 0.4,
        "prob_word_level_correction": 0.7,
        "prob_paraphrase": 0.25,
    },
    "coding": {
        "word_pause": (0.30, 0.6),
        "sentence_pause": (0.9, 0.6),
        "paragraph_pause": (2.6, 0.7),   # longer thinking breaks between lines
        "planning_fluency": 0.6,
        "base_error_rate": 0.035,
        "prob_notice_error": 0.5,
        "prob_word_level_correction": 0.6,
        "prob_paraphrase": 0.0,
    },
}
FLUENCY_BURST_LEN = 6  # chars after a planning pause that stay cleaner

# Coding autocomplete: a repeated identifier is finished from a prefix + accept
# key rather than fully typed. Accept-per-show is ~27-30% in real IDEs
# (Copilot 27.5%, JetBrains ~30%). Only applies in the coding rhythm.
PROB_AUTOCOMPLETE = 0.3
AUTOCOMPLETE_MIN_LEN = 5     # only autocomplete identifiers at least this long
AUTOCOMPLETE_PREFIX = 3      # chars typed before accepting the completion
TIME_COMPLETION_PAUSE = 0.25  # glance at the popup before accepting
TIME_TAB = 0.12             # per Tab press when indenting a line (coding)

# Writing/messaging reformulation: draft a paraphrase of a sentence, then revise
# it to the target — deleting only from the divergence point (immediate,
# leading-edge revision; Thorson 2000), keeping the shared leading words. Needs a
# local T5 paraphrase model; per-rhythm rate in RHYTHM_PRESETS["prob_paraphrase"].
TIME_BULK_BACKSPACE = 0.045  # per-char delete time when revising a draft (held key)
