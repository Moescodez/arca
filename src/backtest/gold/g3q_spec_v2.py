"""GOLD-G3-QUIET-SPEC-v2: G3 on F1-quiet days with GC inputs; a GC proxy test, with MGC execution reported alongside.

STATUS: APPROVED by the owner on 2026-11-05 ("Approve v2"); SPEC content unchanged from the draft (sha 0524bc8f...).
Binding once registered (scripts/gold/g3q_v2.py --register) before any G3 signal, trade or return on 2018-2024 exists. v1 (GOLD-G3-QUIET-SPEC-v1, TF-GOLD-G3-QUIET-VALIDATION-v1) stays registered and unrun; on v2's
registration it is recorded as withdrawn unrun (NO-GO: too few forecast days, GOLD-G3-QUIET-READINESS-1). Human-readable
version: docs/xauusd/G3_QUIET_V2_PREREGISTRATION_DRAFT.md.
"""

from __future__ import annotations

from src.backtest.gold.registry_events import digest

NAME = "GOLD-G3-QUIET-SPEC-v2"
TRIAL = "TF-GOLD-G3-QUIET-GC-PROXY-v1"
STATUS = "APPROVED"
SUPERSEDES = "GOLD-G3-QUIET-SPEC-v1 (withdrawn unrun on registration of v2)"

SPEC = {
    "name": NAME, "trial": TRIAL, "supersedes": SUPERSEDES,
    "classification": "CONFIRMATORY for a GOLD-BEHAVIOUR edge (GC proxy). NOT evidence of executable MGC profitability",
    "why_v2": "v1's MGC inputs give F1 forecasts on 820 of 1,539 eligible sessions, so about 256 quiet-day trades at most (GOLD-G3-QUIET-READINESS-1). "
              "GC inputs give forecasts on 1,515 and 501 quiet days (GOLD-G3-QUIET-GC-FEASIBILITY-1). Decided from structure and counts only, "
              "before any signal, trade or return existed",
    "unchanged_from_v1": ["G3 entries, stop, target, time exit", "F1 frozen coefficients (448f2b36...) and the causal provider", "quiet filter: bottom third of the "
                          "previous 120 eligible sessions' forecasts", "holiday rule, release calendar v3, roll rule v2, causal coverage, completed bars",
                          "costs GOLD-MGC-COSTS-v1 and MGC point value $10", "fixed-risk ledger primary, frozen account secondary", "300-trade minimum, "
                          "seed 20261105, test design and thresholds", "validation period 2019-01-02..2024-10-31, warm-up 2018-07-02..12-31"],
    "changed_from_v1": "Only the input data: signals, F1 features, the quiet filter and coverage use GC front-contract minutes "
                       "(GOLD-GC-HIST-ADMISSION-v1-history) instead of MGC",
    "origin": {"discovery": "Post hoc on 2025 (in-sample for F1): G3 ledger trades in F1's lowest forecast-range third averaged +0.35R under stress (74 trades)",
               "selection_history": "26 earlier MGC registrations (incl. v1, unrun); reported beside the result"},
    "part_A_primary_gc_proxy": {
        "data": "GC front contract, Databento GLBX.MDP3, admission GOLD-GC-HIST-ADMISSION-v1-history (2019-12-31 cut at 13:54Z; immaterial, "
                "0 of 501 quiet labels change)",
        "engine": "GoldReplayEngine (gold_batch_compat_v1, causal coverage, completed bars), fills and exits on GC minutes, MGC point value, fees and slippage",
        "liquidity": "The frozen 1%-of-signal-bar-volume cap uses GC volume, so it rarely binds: this is part of why A is a proxy",
        "label": "Every Part A figure is labelled GC PROXY: a gold-behaviour result with MGC economics, not an MGC execution",
        "endpoints": "As v1: primary mean net R per quiet-day trade under stress costs > 0, one-sided sign-flip (100,000 draws), 95% bootstrap CI; "
                     "random-day benchmark (10,000 draws); separation benchmark; all seed 20261105",
        "verdicts": {"PROXY_EDGE_CONFIRMED": "primary p < 0.05, random-day p < 0.05, base-cost mean R > 0, frozen account survives",
                     "PROXY_EDGE_SUPPORTED_ACCOUNT_RISK": "the first three hold but the frozen account breaches",
                     "PROXY_NOT_CONFIRMED": "otherwise, with 300 or more quiet-day trades",
                     "PROXY_INCONCLUSIVE_SAMPLE": "fewer than 300 quiet-day trades"}},
    "part_B_reported_mgc_execution": {
        "engine": "New engine version gold_dual_stream_v1 (to be built and tested before registration): the same GC signals, filter and stop prices; "
                  "orders filled and managed on MGC minutes (entry at the first MGC minute at or after the signal with 1 adverse tick; stop, target "
                  "and time exit judged on MGC bars as in gold_batch_compat_v1); the liquidity cap on MGC's volume over the signal bar's 5 minutes",
        "rejections": "No MGC minute before the time exit: ENTRY_MINUTE_MISSING; MGC volume too small: LIQUIDITY_CAP_REJECTED; both counted by year",
        "reported": ["executed trades and rejections by reason and year", "mean net R base and stress, drawdown and frozen-account survival",
                     "paired proxy-minus-execution difference in R on sessions both filled (the cost of executing on MGC)"],
        "classification": {"EXECUTION_CONSISTENT": "at least 300 executed trades, mean stress R > 0 with one-sided p < 0.05",
                           "EXECUTION_NOT_ESTABLISHED": "otherwise"},
        "status": "Descriptive and supporting only; never a substitute for Part A's verdict, and never proof of executable MGC profitability "
                  "(historical MGC liquidity in 2019 and 2022 was thin; fills remain simulated)"},
    "power": {"expected_part_A_trades": "about 461 (0.92 per quiet day x 501)", "detectable": "mean / SD of about 0.12 with 80% power at 461; "
              "power about 87% at the planning value 0.13", "part_B_expected": "about 245-430 executed trades (structural estimate)"},
    "after": {"PROXY_EDGE_CONFIRMED": "Permits only a separately registered MGC executability test on liquid data (forward MGC, or a pre-registered "
                                      "recent window), then an XAUUSD transfer proposal; broker execution stays disabled",
              "otherwise": "G3-QUIET closes as specified; no rule, window, cut or cost is changed on the result"},
    "multiplicity": "One confirmatory trial (Part A). Part B is reported, not tested for confirmation. Registry trial count and selection history reported",
    "limitations": ["Found post hoc on one year; the true effect is likely smaller", "Part A fills on GC, so its liquidity is unrealistic for MGC",
                    "28% of GC sessions have h20 outside F1's 2025 training range (the filter ranks within the last 120, which limits but does not remove this)",
                    "F1 coefficients and the quiet cut come from 2025, later than the test period: a test of a 2026-frozen rule on earlier unseen data",
                    "Costs provisional (2026 fee for all years); one-minute bars hide intrabar order; Databento licence ends with the account",
                    "MGC only, not XAUUSD"],
    "broker_execution_enabled": False,
}


def spec_sha256() -> str:
    return digest(SPEC)
