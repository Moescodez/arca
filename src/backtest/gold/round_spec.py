"""Frozen specification GOLD-ROUND-NUMBER-SPEC-v1: R1, round-number rejection on MGC (exploratory).

Written and hashed before any MGC price is read for this hypothesis. Any change needs a new version name.
"""

from __future__ import annotations

import random

from src.backtest.gold.registry_events import digest

NAME = "GOLD-ROUND-NUMBER-SPEC-v1"
HID = "R1"
MODEL = "gold_round_r1_v1"            # GoldReplayEngine (gold_batch_compat_v1 fills) with the R1 strategy swapped in
TRIALS = {"2R": "TF-GOLD-ROUND-R1-2R-v1", "1.5R": "TF-GOLD-ROUND-R1-1P5R-v1", "2.5R": "TF-GOLD-ROUND-R1-2P5R-v1"}
TARGETS = {"2R": 2.0, "1.5R": 1.5, "2.5R": 2.5}
PRIMARY = "2R"

SPACING_USD = 50.0
WINDOW_START_ET, WINDOW_END_ET = "03:00", "12:00"   # signal bars ending in (03:00, 12:00] ET
SHALLOW_ATR = 0.10                                  # the bar may probe at most this far beyond the level
REJECT_ATR = 0.05                                   # and must close at least this far back on the near side
STOP_ATR = 0.15                                     # stop this far beyond the level
HOLD_MINUTES = 120
RISK_CAP_USD = 250.0
PLACEBO_SEED, PLACEBO_COUNT = 20261111, 99
BOOT_SEED, RESAMPLES = 20261112, 10_000


def placebo_offsets() -> list[float]:
    """99 offsets in [0, 50), each at least $1.00 from any multiple of $5, on the $0.10 tick. Drawn once, frozen here."""
    rng, out = random.Random(PLACEBO_SEED), []
    while len(out) < PLACEBO_COUNT:
        x = round(round(rng.uniform(0, 50) * 10) / 10, 1)
        if min(x % 5, 5 - x % 5) >= 1.0 - 1e-9 and x not in out:
            out.append(x)
    return out


SPEC = {
    "name": NAME, "status": "EXPLORATORY", "hypothesis_id": HID, "instrument": "MGC (COMEX micro gold, 10 oz); not XAUUSD",
    "hypothesis": ("On MGC, the first approach in a session to a round $50 gold price that is rejected on a closed 5-minute bar is "
                   "followed by a reversal large enough that fading it earns a positive mean net R after costs, and more than the "
                   "identical rule earns at non-round placebo levels."),
    "economic_rationale": [
        "Osler (2003, Journal of Finance 58(5)), from a dealing bank's order book: take-profit orders cluster at round numbers, so "
        "trends tend to reverse there; stop-loss orders cluster just beyond round numbers, so moves accelerate once a level is crossed.",
        "Aggarwal and Lucey (2007, Review of Financial Economics 16(2)): psychological barriers at round gold prices change the "
        "conditional mean and variance of gold returns near those levels.",
        "Mechanism tested: resting liquidity at a round level absorbs the session's first approach. Fading a confirmed rejection joins "
        "that liquidity. The stop sits beyond the shallow-probe zone; if the level breaks, the stop cascade is the risk, and the trade exits.",
        "Costs: with the stop 0.15 ATR20 beyond the level, R is about 0.20 to 0.25 ATR20, so base costs are a few percent of R. The "
        "question is whether the reversal exists, not whether it clears a fee wall (contrast TF-GOLD-IMOM-SETTLE-v1)."],
    "distinct_from": {
        "G2 London sweep and reclaim": "G2 needs a sweep of at least 0.10 ATR20 beyond the Asia range; R1 refuses any probe deeper "
                                       "than 0.10 ATR20 and uses fixed numeric levels, not session extremes",
        "STRUCTURE_RECLAIM transfers and MNQ-C1": "keyed to prior structure or prior-session extremes, then a reclaim after penetration",
        "G1, G3, G5 breakouts; G6": "R1 fades an approach; it never trades a break",
        "G4 overnight displacement reversion": "fixed 08:20 time, reverting toward a prior close; R1 is level-triggered",
        "IMOM, desk candidates A, B, C": "time-of-day momentum, session split, event continuation, trend; all closed"},
    "data": {
        "admission": "GOLD-MGC-ADMISSION-FULL-SESSION-v3 (Massive MGC, front contract, roll rule v2)",
        "warm_up": "2024-11-07..2024-12-31, for ATR20 only", "evaluation": "2025 development sessions, excluding roll sessions, early "
        "closes and windows not fully open (the G1-G6 evaluation set)",
        "not_read": ["validation 2026-01-02..2026-06-30 (consumed by F1)", "sealed holdout 2026-07-01..2026-10-30",
                     "forward stream from 2026-11-02", "Databento GC/MGC 2018-07..2024-10 (designated validation, consumed by G3-QUIET v2)",
                     "XAUUSD spot (indicative quote bars without bid/ask or volume; sparse quotes before 2025-08-18; its dates overlap)"],
        "prior_use": "The 2025 development sessions were used by 12 transfer tests, G1-G6, G1 Stage A and F1S Stage D. This is "
                     "re-use of development data: the result is exploratory only."},
    "rules": {
        "clock": "America/New_York; only minutes that have closed",
        "bars": "5-minute bars aligned to the clock, built from the minutes present (as G1-G6)",
        "atr20": "Mean true range of the prior 20 sessions (as G1-G6); a session without it is skipped",
        "grid": "Levels L = 50*k USD/oz. Placebo grids: L = 50*k + offset",
        "window": f"Signal bars ending in ({WINDOW_START_ET}, {WINDOW_END_ET}] ET, in order. One trade per session: the first qualifying bar",
        "coverage": "For each bar considered, minutes from 18:00 ET of the prior day to the bar's end must hold >= 98% of minutes and "
                    "no gap over 5 minutes; the first failure ends the session's search (GAP_RULE)",
        "short_setup": "H0 = highest high of the session's minutes before the bar starts. L = lowest grid level with L - 1 tick > H0. "
                       f"The bar opens below L, its high reaches L - 1 tick or more, its high is <= L + {SHALLOW_ATR} * ATR20, and it closes "
                       f"<= L - {REJECT_ATR} * ATR20",
        "long_setup": "Mirror: Lo0 = lowest low before the bar; L = highest grid level with L + 1 tick < Lo0; the bar opens above L, its "
                      f"low reaches L + 1 tick or less, its low is >= L - {SHALLOW_ATR} * ATR20, and it closes >= L + {REJECT_ATR} * ATR20",
        "both_sides": "A bar meeting both setups gives no signal; the search continues",
        "entry": "Market at the open of the first minute after the minute in which the signal bar became known (normally the minute "
                 "starting at the bar's end), 1 adverse tick (gold_batch_compat_v1)",
        "stop": f"L + {STOP_ATR} * ATR20 for shorts, L - {STOP_ATR} * ATR20 for longs, rounded away from the entry to the tick",
        "targets": "Primary 2R; secondary 1.5R and 2.5R; R = |actual entry - stop|; rounded toward the entry",
        "time_exit": f"{HOLD_MINUTES} minutes after the signal bar's end: close of the last minute starting before it, 1 adverse tick",
        "stops_targets_gaps": "gold_batch_compat_v1: stop first if a minute touches both; on the entry minute only the stop is checked; a "
                              "later minute opening beyond the stop fills at its open; targets need 1 tick through",
        "max_holding": f"{HOLD_MINUTES} minutes; flat by 16:55 ET (never binding)"},
    "sizing_and_risk": {
        "ledger": f"fixed_risk_ledger_v1: every signal sized fresh: qty = min(10, floor({RISK_CAP_USD:.0f} / ((|plan entry - stop| + 3 ticks) * 10 + fee))); "
                  "plan entry = signal close + 1 adverse tick",
        "liquidity": "qty <= 1% of the signal bar's volume, else LIQUIDITY_CAP_REJECTED",
        "frequency": "at most one trade per session",
        "frozen_account": "$250 cap, 0.5% of equity, $500 daily lock, $2,000 trailing floor: observed and reported, not enforced"},
    "costs": {
        "model": "GOLD-MGC-COSTS-v1 (published Topstep rate; unconfirmed for the account)",
        "base": "$1.92 round turn; 1 adverse tick on entry, stops and time exits; targets fill at the target",
        "stress": "same fills + 1 tick a side + $0.58 round turn",
        "sensitivity": "same fills at +0, +1, +2, +3 ticks a side, at $1.92 and $2.50 round turn"},
    "benchmark": {
        "placebo_grids": f"{PLACEBO_COUNT} offsets (seed {PLACEBO_SEED}), each >= $1 from any $5 multiple. The 2R rule runs on each grid "
                         "with identical sessions, mechanics, sizing and costs",
        "placebo_p": "(1 + number of placebo grids whose mean net R >= the round grid's) / 100",
        "offsets": placebo_offsets(),
        "implementation": "Placebo grids run in the independent implementation, used only after it reproduces the engine's round-grid "
                          "ledgers for all three targets and the engine's ledgers on the first three placebo grids; otherwise the "
                          "benchmark is reported as not computed"},
    "statistics": {
        "unit": "net R per trade, base costs, fixed-risk ledger",
        "test": f"one-sided sign-flip test of mean net R > 0 ({RESAMPLES} flips, seed {BOOT_SEED}); 95% bootstrap interval ({RESAMPLES} "
                "resamples, same seed)",
        "multiplicity": "Holm across the three targets; Bonferroni across every registered trial reported",
        "reported": ["eligible sessions", "signals", "rejections by reason", "trades", "win rate", "net USD", "mean net R", "profit factor",
                     "maximum closed drawdown (USD and R)", "longest losing streak", "exit reasons", "cost ladder", "monthly net",
                     "frozen account status"],
        "regimes": ["prior-session volatility and 20-session trend (as G1-G6)", "time block: London 03:00-08:20 ET or New York 08:20-12:00 ET",
                    "level type: $100 multiple or $50 only", "direction"],
        "power": "At an SD of about 1.3R, 200 trades detect about 0.23R (one-sided 5%, 80% power); smaller effects can be missed"},
    "decision_rule": {
        "PROMISING EXPLORATORY RESULT": "2R primary only: >= 100 trades; Holm-adjusted p < 0.05; placebo p < 0.05; stress-cost mean net R > 0; "
                                        "net without the best trade > 0; trades in >= 6 months",
        "NO SUPPORTED EDGE": ">= 50 trades and base-cost mean net R <= 0; or >= 150 trades and not PROMISING",
        "INSUFFICIENT EVIDENCE": "otherwise (under 50 trades, or 50-149 trades with a positive mean that misses a criterion)",
        "secondary": "1.5R and 2.5R are reported with Holm p and cannot by themselves produce PROMISING",
        "after": "No rule, parameter or threshold changes after results. PROMISING permits only a written independent-validation "
                 "proposal, not a run. This authorization covers one exploratory experiment and no confirmatory or holdout test"},
    "execution_model_note": ("CLAUDE.md names replay_resting_limit_v2 for new research. That is the index-futures limit-order model; R1 "
                             "enters by market order after a closed-bar signal, so the verified gold model gold_batch_compat_v1 applies, "
                             "as for G1-G6 and IMOM. A resting order at the level is a different hypothesis, not tested here."),
    "verification": ["The engine run is repeated and its evidence chain must match", "An independent implementation reading the raw "
                     "snapshot, importing no engine or rule code, must reproduce every trade", "One completed session is replayed on the "
                     "Trading Desk from the engine's own events"],
}


def spec() -> dict:
    return SPEC


def spec_sha256() -> str:
    return digest(SPEC)
