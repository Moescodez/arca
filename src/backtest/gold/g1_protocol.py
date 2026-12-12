"""Preregistered follow-up protocol for G1 (Asia range, London breakout). Status: awaiting owner approval.

Nothing here runs a test. G1's rules, engine and development results stay frozen exactly as registered
(GOLD-SESSION-HYPOTHESES-v1, sha 20e63fb5..., TF-GOLD-SESSION-G1-v1). Each stage below needs its own
registration and the owner's explicit approval before it starts. Any change needs a new version.
"""

from __future__ import annotations

from src.backtest.gold.registry_events import digest

NAME = "GOLD-G1-VALIDATION-PROTOCOL-v1"

PROTOCOL = {
    "name": NAME, "status": "PREREGISTERED_AWAITING_OWNER_APPROVAL", "strategy": "TF-GOLD-SESSION-G1-v1", "label": "PROMISING_BUT_UNVALIDATED",
    "market": "MGC (research instrument). Not XAUUSD; no MGC result is reported as spot gold",
    "frozen": {"spec": "GOLD-SESSION-HYPOTHESES-v1 sha256 20e63fb53d30c911bf001a8fd3a90e0a02b22a92bf8de4b09612d797acd50749",
               "engine": "replay_session_anchor_v1 (src/backtest/gold/session_engine.py at the protocol commit)",
               "rules": "src/backtest/gold/session_hypotheses.py G1 at the protocol commit", "roll_rule": "GOLD-MGC-ROLL-RULE-v2",
               "no_changes": "No parameter, filter, window, stop, target or exit changes. Robustness variants are reported only and never replace G1"},
    "development_facts": {"trades": 83, "sessions": 244, "trade_rate_per_session": 0.34, "net_usd": 805.24, "mean_per_trade_usd": 9.70,
                          "sd_per_trade_usd": 179.6, "sign_flip_p": 0.62, "max_closed_drawdown_usd": 1597.84},
    "sample_size": {
        "power_note": "At the development effect (9.70 per trade, sd 179.6) a one-sided test at alpha 0.05 needs about 2,120 trades for 80% power; at half the effect about 8,480. At 0.34 trades a session that is roughly 25 years. No feasible MGC window can establish G1's development-sized edge as statistically significant",
        "consequence": "Validation and holdout can falsify G1 or show consistency. They cannot prove an edge. Significance is assessed only on pooled post-development evidence and is not expected",
        "validation_expected_trades": "About 40 (0.34 x about 120 sessions)", "minimum_trades_validation": 25, "minimum_trades_holdout": 20},
    "costs": {"base": "Owner-confirmed MGC round turn when supplied (costs v2); until then GOLD-MGC-COSTS-v1 at $1.92 marked PROVISIONAL",
              "also_reported": "$1.92 published rate, so results stay comparable with development",
              "stress": "Same fills, +1 tick a side and +$0.58 round turn", "slippage": "1 adverse tick on market entries, stops and time exits",
              "gate": "Validation does not start until the owner has confirmed or explicitly waived the account fee"},
    "stage_A_random_entry_benchmark": {
        "data": "Development 2025 only (already consumed). Diagnostic, not validation",
        "null": "Same 83 sessions, same direction, same stop distance in price, same quantity, 2R target, 08:15 ET exit, same costs; entry time drawn uniformly from the 5-minute bar ends in G1's window (after 08:05 to 10:00 London)",
        "replications": 10000, "seed": 20261104, "statistic": "Total net USD", "p": "Share of replications with total net >= G1's",
        "gate": "Proceed to stage B only if p < 0.10. Otherwise G1 is closed as NO_TIMING_EDGE"},
    "stage_B_validation": {
        "window": "Session dates 2026-01-02 to 2026-06-30 (partition plan GOLD-MGC-PARTITION-PLAN-v1)",
        "data": "A new registered acquisition of MGC outrights for that window only; admission with the identical full-session rules (roll rule v2, gap rule, exclusions). Holdout dates refused by the downloader guard",
        "runs": "Exactly one run of frozen G1. No reruns; a defect fix needs a new version and is reported as such",
        "criteria_all_required_for_VALIDATION_CONSISTENT": [
            "At least 25 trades (else INCONCLUSIVE_SAMPLE, not a pass)",
            "Net > 0 at base cost and at stress cost",
            "Net > 0 with the best trade removed",
            "Max closed drawdown <= $1,000 and the frozen research account not breached",
            "No single month contributes more than 60% of net",
            "At least 2 of 3 timing variants net > 0 at base cost: entry 1 minute later; time exit 08:00 ET; time exit 08:30 ET"],
        "reported_not_gating": ["One-sided sign-flip p on session net", "Bootstrap 95% CI of mean trade (seed 20261104)", "Long and short apart",
                                "By month and pre-known regime", "Fill, skip, cap and gap-rule counts", "Comparison with development per-trade mean"],
        "outcomes": ["VALIDATION_CONSISTENT", "INCONCLUSIVE_SAMPLE", "VALIDATION_FAILED"]},
    "stage_C_holdout": {
        "window": "Session dates 2026-07-01 to 2026-10-30, sealed and not downloaded",
        "precondition": "Stage B VALIDATION_CONSISTENT, costs confirmed, this protocol re-frozen with no changes, and explicit owner approval for opening it",
        "runs": "One run; same criteria as stage B with at least 20 trades",
        "after": "Report pooled validation plus holdout net, CI and p. Still not proof of an edge"},
    "stage_D_forward": "Prospective MGC collection and paper-only replay if C passes. No broker execution",
    "stage_E_xauusd": "Only after C: re-specify G1 for spot gold with a licensed bid/ask source, a named broker's spread, commission and swap, a bid/ask fill engine and its own partitions",
    "multiplicity": "Registry trials at protocol time are reported with every result; Bonferroni across all registered trials is reported, Holm within each stage",
    "untouched_check_2026_11_04": {
        "bars": "No MGC, GC or XAUUSD bars dated after 2025-12-31 exist anywhere in the project; the only acquisition registered ends 2025-12-31",
        "metadata_seen": "Session calendar (open, close, pre-open times) and contract listings for 2026 were fetched; they hold no prices",
        "analyst_knowledge": "Claude's training data extends to June 2026, so general knowledge of gold in 2026-H1 cannot be ruled out. G1 is frozen, so no design choice can use it. The holdout (from 2026-07-01) is after that cutoff",
        "owner_exposure": "Unknown: any TradingView gold charts the owner has viewed for 2026"},
}


def protocol_sha256() -> str:
    return digest(PROTOCOL)
