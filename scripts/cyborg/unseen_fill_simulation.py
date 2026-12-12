#!/usr/bin/env python3
"""A design check for the forward trial's unseen-trades rule. Random numbers only: no market data, no trade, no trial.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/cyborg/unseen_fill_simulation.py [--runs 600]

Question: 50 trades with no true difference between the two exits, the k lowest hidden. How often does the frozen
test (src/cyborg/exit_trial.evaluate, 25 entry weeks) call the owner's exits better
- with the hidden trades simply left out,
- with each hidden trade filled in as the worst trade seen, in one extra week?

Three shapes of d, all with mean zero: normal; Student t with 3 degrees of freedom; and "expiries", where one trade in
ten is a large loss and the rest are a little positive. The figures are quoted in the spec's unseen-trades rule and
in docs/cyborg/RED_TEAM_PRE_REG_CYBORG_EXIT_TRIAL_v1.md. They are why the label in the owner's favour allows no unseen
trade that was in the owner's control: the fill is the worst trade seen, not a worst case.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.cyborg import exit_trial  # noqa: E402

MANUAL = exit_trial.LABELS[0]
N, WEEKS, DRAWS = 50, 25, 2000
HIDDEN = (0, 1, 2, 3, 5)
SHAPES = ("normal", "t3", "expiries")


def draw(rng: np.random.Generator, shape: str) -> np.ndarray:
    if shape == "normal":
        return rng.standard_normal(N)
    if shape == "t3":
        return rng.standard_t(3, N)
    lump = rng.random(N) < 0.10                        # one trade in ten a large loss; mean zero overall
    return np.where(lump, -3.6 + 0.5 * rng.standard_normal(N), 0.4 + 0.6 * rng.standard_normal(N))


def run(runs: int) -> dict[str, dict[str, dict[str, float]]]:
    weeks = [i % WEEKS for i in range(N)]
    out: dict[str, dict[str, dict[str, float]]] = {}
    for shape in SHAPES:
        out[shape] = {}
        for k in HIDDEN:
            left_out = filled = 0
            for seed in range(runs):
                d = draw(np.random.default_rng(seed), shape)
                keep = np.argsort(d)[k:]
                dd, ww = [float(d[i]) for i in keep], [weeks[i] for i in keep]
                if exit_trial.evaluate(dd, ww, draws=DRAWS)["label"] != MANUAL:
                    continue
                left_out += 1
                if k == 0 or exit_trial.evaluate(dd + [min(dd)] * k, ww + ["unseen"] * k, draws=DRAWS)["label"] == MANUAL:
                    filled += 1
            out[shape][str(k)] = {"hidden_left_out": round(left_out / runs, 3), "hidden_filled_as_worst_seen": round(filled / runs, 3)}
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=600)
    a = ap.parse_args(argv)
    print(json.dumps({"what": "share of runs labelled owner's-exits-better when there is no true difference; random numbers only",
                      "trades": N, "entry_weeks": WEEKS, "runs": a.runs, "sign_flip_draws": DRAWS, "nominal_one_sided": exit_trial.ALPHA / 2,
                      "by_shape_and_number_hidden": run(a.runs)}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
