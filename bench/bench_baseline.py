"""Baseline measurements of the CURRENT engine, for before/after comparison.

Run: .venv/bin/python bench/bench_baseline.py
Writes: bench/results_baseline.json
"""
import json
import os
import statistics
import sys
import time
import tracemalloc

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from humantyping.typer import MarkovTyper, build_history

SENTENCE = "the quick brown fox jumps over the lazy dog near the river bank every morning. "
TEXTS = {"2k": SENTENCE * 25, "20k": SENTENCE * 250}


def measure(text, wpm, rhythm, repeats=3):
    n = len(text)
    runs = []
    for _ in range(repeats):
        t0 = time.perf_counter()
        total, hist = MarkovTyper(text, target_wpm=wpm, rhythm=rhythm).run()
        cpu = time.perf_counter() - t0
        eff = n / 5 / (total / 60)
        runs.append((cpu, total, eff))
    cpu = statistics.median(r[0] for r in runs)
    total = statistics.median(r[1] for r in runs)
    eff = statistics.median(r[2] for r in runs)
    return {"chars": n, "build_cpu_s": round(cpu, 3), "typing_s": round(total, 1),
            "effective_wpm": round(eff, 1)}


def main():
    out = {}
    for label, text in TEXTS.items():
        for rhythm in ("messaging", "writing"):
            if label == "20k" and rhythm == "writing":
                continue  # too slow to build in the baseline
            out[f"{label}_{rhythm}"] = measure(text, 70, rhythm)
    out["short_174ch_messaging"] = measure(SENTENCE * 3, 70, "messaging")

    tracemalloc.start()
    t0 = time.perf_counter()
    total, hist = MarkovTyper(TEXTS["20k"], target_wpm=70, rhythm="messaging").run()
    out["20k_memory"] = {"build_cpu_s": round(time.perf_counter() - t0, 2),
                         "peak_mb": round(tracemalloc.get_traced_memory()[1] / 1e6)}
    tracemalloc.stop()

    # behavior that a perf fix must NOT change: the typing stream still contains
    # typed characters, backspaces and errors, and still ends on the target.
    out["sanity_events"] = {}
    for rhythm in ("messaging", "writing", "coding"):
        total, hist = MarkovTyper(TEXTS["2k"], target_wpm=70, rhythm=rhythm).run()
        kinds = {}
        for _, a, _ in hist:
            kinds[a.split(" ")[0]] = kinds.get(a.split(" ")[0], 0) + 1
        out["sanity_events"][rhythm] = kinds

    with open(os.path.join(os.path.dirname(__file__), "results_baseline.json"), "w") as f:
        json.dump(out, f, indent=2)
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
