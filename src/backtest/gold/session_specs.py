"""Frozen specs for gold session hypotheses G1 to G6 (owner-approved 2026-11-03).

Source text: docs/xauusd/GOLD_SESSION_HYPOTHESES_DRAFT.md. Where the draft left a detail open, the
precise reading is fixed in DEFINITIONS below, before any bar outside 09:30-15:59 ET is read.
Any change needs a new version name; GOLD-SESSION-HYPOTHESES-v1 is registered with this hash.
"""

from __future__ import annotations

from src.backtest.gold.registry_events import digest

NAME = "GOLD-SESSION-HYPOTHESES-v1"
ENGINE_MODEL = "replay_session_anchor_v1"

COMMON = {
    "instrument": "MGC", "data": "Front contract (roll rule v2), full session from 18:00 ET of the prior calendar day to 17:00 ET",
    "partition": "development (2025) only; warm-up feeds ATR20 and prior-session inputs",
    "flat_by_et": "16:55", "one_trade_per_session": True,
    "entry": "Market at the open of the first minute starting at or after the signal bar's end, 1 adverse tick",
    "stop": "Resting. Fills at stop - 1 tick (adverse), or at the minute open if the open is already beyond the stop",
    "target": "Resting limit. Fills at the target only if a later minute trades through it by at least 1 tick",
    "ambiguity": "If one minute touches stop and target, the stop is taken. On the entry minute only the stop is checked",
    "time_exit": "Close of the last minute starting before the exit time, 1 adverse tick",
    "sizing": "Frozen research account: cap = min(250, 0.005*(50000+pnl), 500+(pnl-day_start), pnl-floor-1); per contract = (|plan entry - stop| + 3 ticks)*10 + fee; qty = min(10, floor(cap/per)); qty <= 1% of the signal 5m bar's volume; plan entry = signal close + 1 tick",
    "account": "EODLossLimit: floor -2000 trailing end-of-day high, breach on intraday equity at minute extremes",
    "costs": "GOLD-MGC-COSTS-v1: base 1 tick a side, $1.92 round turn; stress same fills +1 tick a side and +$0.58 round turn",
    "atr20": "Mean true range of the prior 20 sessions in the snapshot; true range uses the prior session's last close only when both sessions share a contract, else high - low",
    "bars": "5-minute bars aligned to the clock (minute floor 5), built from the minutes present; a bar ends 5 minutes after its start",
    "gap_rule": "A session counts for a hypothesis only if every input and trading window it uses has >= 98% of minutes present and no gap > 5 minutes",
    "excluded": "Roll sessions; calendar early closes and halts (window_not_fully_open or early_close); sessions failing the gap rule",
    "owner_defaults": "Owner did not change fee, flat time or cap on 2026-11-03: $1.92 (unconfirmed), 16:55 ET, $250 kept",
}

HYPOTHESES = {
    "G1": {"theme": "session breakout", "name": "Asia range, London breakout",
           "asia_range": "18:00 ET (prior day) to 07:00 Europe/London", "skip_if_asia_range_gt": "1.5 * ATR20 * asia_hours / 23",
           "signal_window": "first 5m bar ending in (08:05, 10:00] Europe/London that closes >= 1 tick beyond Asia high (long) or low (short)",
           "stop": "Asia range midpoint, rounded away from entry to the tick", "target": "2R from actual entry", "time_exit": "08:15 America/New_York"},
    "G2": {"theme": "liquidity sweep", "name": "London sweep and reclaim",
           "asia_range": "as G1", "sweep": "from 07:00 to 10:00 Europe/London, a minute trades >= 0.10 * ATR20 beyond Asia high (low)",
           "signal": "within 60 minutes after the first sweep minute, a 5m bar closes back inside the Asia range; direction opposite the sweep",
           "stop": "sweep extreme (most extreme price from the sweep start to the signal bar end) + 1 tick",
           "target": "nearer of Asia range midpoint and 2R", "time_exit": "08:15 America/New_York",
           "notes": "Only the first sweep of the session is used; if both sides are swept before a reclaim, the first sweep decides"},
    "G3": {"theme": "momentum", "name": "COMEX opening range breakout",
           "opening_range": "08:20 to 08:50 America/New_York", "signal_window": "first 5m bar ending in (08:55, 10:30] ET closing >= 1 tick beyond the range",
           "stop": "opening range midpoint", "target": "2R", "time_exit": "11:30 America/New_York"},
    "G4": {"theme": "mean reversion", "name": "Overnight displacement reversion",
           "reference": "prior session's close of the minute starting 13:29 ET (same contract required)",
           "signal": "close of the minute starting 08:20 ET is >= 0.50 * ATR20 from the reference; direction toward it",
           "entry": "market at the open of the minute starting 08:21 ET, 1 adverse tick",
           "stop": "0.50 * ATR20 beyond the actual entry", "target": "entry + 50% of (reference - entry)", "time_exit": "11:00 America/New_York",
           "prior_evidence": "VWAP-stretch reversion closed NO_SUPPORTED_EDGE on index futures and stocks"},
    "G5": {"theme": "volatility expansion", "name": "NR7 compression then expansion",
           "condition": "prior session's 08:20-13:30 ET range (high - low) is <= the minimum of the 7 sessions ending with it; all 7 same contract",
           "signal_window": "first 5m bar ending in (08:25, 13:00] ET closing >= 1 tick beyond the prior session's 08:20-13:30 high (long) or low (short)",
           "stop": "midpoint of that prior range", "target": "2R", "time_exit": "15:45 America/New_York"},
    "G6": {"theme": "London-NY liquidity pattern", "name": "London direction carried into New York",
           "london_move": "from the open of the minute at 08:00 Europe/London to the close of the minute starting 08:14 ET",
           "condition": "|move| >= 0.40 * ATR20; direction = sign of move",
           "pullback": "a 5m bar ending in (08:25, 10:30] ET trades to or beyond the move's midpoint against the direction",
           "signal": "the first later 5m bar ending by 10:30 ET that closes in the direction (close > open for long)",
           "stop": "most adverse price from the pullback bar to the signal bar, - 1 tick (long) / + 1 tick (short)", "target": "2R",
           "time_exit": "13:30 America/New_York"},
}

DECISION_RULE = ("Per hypothesis: INSUFFICIENT_SAMPLE under 30 trades; FAILED_ECONOMIC_HYPOTHESIS for non-positive net or non-positive net without "
                 "the best trade; FURTHER_TESTING_JUSTIFIED for at least 50 trades, positive net under the same-fill stress, and at least 3 active "
                 "months; otherwise EXPLORATORY_CANDIDATE. Holm across the 6; Bonferroni across every registered trial reported. Fill, skip and "
                 "exclusion counts reported. FURTHER_TESTING_JUSTIFIED permits only a random-entry benchmark on development data and a validation "
                 "proposal for owner approval. No rule, parameter or threshold changes on results.")


def spec() -> dict:
    return {"name": NAME, "engine_model": ENGINE_MODEL, "common": COMMON, "hypotheses": HYPOTHESES, "decision_rule": DECISION_RULE,
            "source": "docs/xauusd/GOLD_SESSION_HYPOTHESES_DRAFT.md"}


def spec_sha256() -> str:
    return digest(spec())
