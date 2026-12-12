"""GOLD-G3-QUIET-SPEC-v1: G3 on F1-quiet days, confirmatory validation on Databento MGC 2019-01-02..2024-10-31.

STATUS: APPROVED by the owner on 2026-11-05 ("Approve the spec"). Binding once recorded as a research decision with a
registered trial (scripts/gold/g3_quiet.py --register), before any 2018-2024 bar is requested (hist_specs enforces
that order). The SPEC content is unchanged from the approved draft (sha 5cea0be3...). Human-readable version: docs/xauusd/G3_QUIET_PREREGISTRATION_DRAFT.md.
"""

from __future__ import annotations

from src.backtest.gold.registry_events import digest

NAME = "GOLD-G3-QUIET-SPEC-v1"
TRIAL = "TF-GOLD-G3-QUIET-VALIDATION-v1"
STATUS = "APPROVED"

SPEC = {
    "name": NAME, "trial": TRIAL, "instrument": "MGC front contract (roll rule v2), research instrument; not XAUUSD",
    "classification": "CONFIRMATORY: one test on data never used by Arca (Databento MGC 2019-01-02..2024-10-31)",
    "origin": {
        "discovery": "Post hoc, 2025 development data (in-sample for F1): G3 fixed-risk-ledger trades split by F1 forecast-range tercile; "
                     "low third +0.35R per trade under stress (74 trades), middle -0.16R, high -0.09R",
        "selection_history": "25 registered MGC trials before this one (12 Phase 1 presets, G1-G6, Stage A, F1 x2, F1 forward x2, causal audit, "
                             "F1-scaled exits); the tercile cut was chosen after seeing 2025. Reported beside the result; not used to adjust the gate",
        "planning_effect": "Half the in-sample effect: mean / SD of 0.13 per trade"},
    "data": {
        "vendor": "Databento GLBX.MDP3 ohlcv-1m and definition, per GOLD-MGC-HIST-PARTITION-PLAN-v1 and GOLD-MGC-HIST-ACQUISITION-v1",
        "warm_up": "2018-07-02..2018-12-31 (ATR20, F1 history, quiet-filter history; no evaluation)",
        "validation": "2019-01-02..2024-10-31, read once for this run",
        "never_used": "Massive data, 2024-11-01 onward, all of 2026",
        "admission": "GOLD-MGC-HIST-ADMISSION-v1 (built before the run, structure only): bars validated as quality.validate_bars; front contract "
                     "by roll rule v2 (liquid months G J M Q Z; forced roll 3 business days before first notice day, the last business "
                     "day of the month before delivery); roll sessions excluded; full session 18:00 ET prior day to before 17:00 ET; minutes never filled",
        "calendar": "Rule-based and known in advance: a session is excluded if its date is a US federal holiday as observed, Good Friday, "
                    "the day after Thanksgiving, 24 December or 31 December. Cross-checked against CME's published holiday notices for "
                    "2018-2024 before the run; any difference is resolved and recorded before the run, never after",
        "release_days": "GOLD-RELEASE-CALENDAR-v3: Employment Situation and CPI release dates 2018-07..2024-10 from the BLS archives, "
                        "recorded before the run (F1's ann feature)"},
    "rules": {
        "entries_and_exits": "G3 exactly (GOLD-SESSION-HYPOTHESES-v1): 08:20-08:50 ET range; first 5m close >= 1 tick beyond it on a bar "
                             "ending after 08:55 and by 10:30 ET; market entry at the next minute with 1 adverse tick; stop at the range "
                             "midpoint (rounded away from entry); target 2R; time exit 11:30 ET",
        "engine": "GoldReplayEngine, gold_batch_compat_v1, causal coverage, completed 5-minute bars only, flat by 16:55 ET",
        "forecast": "F1 frozen (coefficients sha 448f2b36...), f1_provider.F1CausalProvider on the admitted Databento sessions, "
                    "calendar-eligible sessions only, no outcome-window filter, nothing before 08:20 ET",
        "quiet_filter": "entry_filters.F1QuietDayFilter(window=120, percentile=33.333...): take a G3 signal only if today's F1 log-range "
                        "forecast is at or below the 33.3rd percentile of the previous 120 eligible sessions' forecasts; skip with "
                        "NO_FORECAST or HISTORY otherwise",
        "sizing": "Engine rule: per-contract risk = stop distance + 3 ticks, plus fee; $250 cap; 10 contracts; 1% of prior 5-minute volume",
        "accounting": {"primary": "fixed_risk_ledger_v1 (fresh $250 cap per signal; no lock, floor or closure)",
                       "secondary": "frozen_research_v1 starting fresh on 2019-01-02 ($500 daily lock, $2,000 trailing floor)"},
        "costs": "GOLD-MGC-COSTS-v1: base $1.92 round turn; stress +$0.58 and 1 tick a side; 1 adverse tick slippage. The 2026 fee is "
                 "applied to all years (stated, not adjusted). The base fee is to be confirmed by the owner for the Topstep account",
        "no_parameters": "No other parameter, variant or tuning. Window 120 and the one-third cut are fixed by this spec"},
    "endpoints": {
        "unit": "One G3 trade per session at most, in the ledger, on validation sessions",
        "primary": "Mean net R per trade under stress costs on quiet-day trades > 0: one-sided sign-flip permutation (100,000 draws, "
                   "seed 20261105), with a 95% bootstrap CI (10,000 draws, same seed)",
        "benchmark_random_days": "Mean stress R of quiet-day trades against the means of 10,000 random subsets of the same size drawn from all "
                                 "validation G3 trades (same seed): one-sided p",
        "benchmark_separation": "Quiet minus not-quiet mean stress R > 0: one-sided permutation of the quiet label (10,000 draws, same seed)",
        "reported": ["net profit, expectancy in $ and R, base and stress", "profit factor, win rate, average win vs average loss, R distribution and tails",
                     "max drawdown in R (ledger) and in $ (frozen account), account survival and breach date",
                     "holding time and exposure; MFE, MAE and profit capture; exit-reason mix",
                     "yearly and monthly results; fills, refusals and skips by reason; trades across missing minutes",
                     "the same figures for unfiltered G3 and for not-quiet days, descriptive"]},
    "sample": {"minimum": "300 quiet-day trades; fewer gives INCONCLUSIVE_SAMPLE",
               "expected": "about 450 (0.30 per session over about 1,500 sessions, less early-2019 HISTORY skips)",
               "power": "80% power for a true mean / SD of about 0.12 at 450 trades (0.14 at 300); about 16% if it is only 0.03, unfiltered G3's level"},
    "decision": {
        "EDGE_CONFIRMED": "primary p < 0.05, and random-day benchmark p < 0.05, and base-cost mean R > 0, and the frozen account survives",
        "EDGE_SUPPORTED_ACCOUNT_RISK": "the first three hold but the frozen account breaches: positive expectancy with unacceptable path risk",
        "NOT_CONFIRMED": "otherwise, with 300 or more quiet-day trades",
        "INCONCLUSIVE_SAMPLE": "fewer than 300 quiet-day trades",
        "after": "No rule, window, cut or cost changes on the result. A confirmed edge permits only an XAUUSD transfer proposal and a "
                 "paper-trading proposal for owner approval; broker execution stays disabled"},
    "run": {"order": "approve spec -> build prerequisites -> register spec and trial -> fetch 2018-2024 -> structural admission -> owner "
                     "go-ahead -> one run -> independent verification -> disposition",
            "verification": "trades rechecked against the minutes by the independent checker; look-ahead prefix audit; determinism; "
                            "filter decisions recomputed from the provider table; figures recomputed from the saved trade file"},
    "multiplicity": "One confirmatory test on fresh data at 5%. Selection history reported; registry trial count reported",
    "limitations": ["Discovered post hoc on one year; the true effect is likely smaller than in-sample", "Databento closes differ from "
                    "Massive's on about 6% of minutes by 1-8 ticks (last-trade convention); G3 signals use 5-minute closes",
                    "Costs provisional and from 2026; one-minute bars hide intrabar order", "Licence ends with the Databento account (section 9.3)",
                    "MGC only; XAUUSD needs its own test"],
    "broker_execution_enabled": False,
}


def spec_sha256() -> str:
    return digest(SPEC)
