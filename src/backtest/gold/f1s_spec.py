"""GOLD-F1S-EXITS-SPEC-v1: F1-scaled stops and targets on G3 entries. Frozen specification (owner approved 2026-11-05).

Human-readable version: docs/xauusd/F1S_EXITS_PREREGISTRATION_DRAFT.md. Any change is a new versioned spec and trial.
"""

from __future__ import annotations

from src.backtest.gold.registry_events import digest

NAME = "GOLD-F1S-EXITS-SPEC-v1"
TRIAL_D = "TF-GOLD-F1S-EXITS-STAGE-D-v1"
TRIAL_C = "TF-GOLD-F1S-EXITS-STAGE-C-v1"   # registered only if Stage D returns PROCEED_TO_CONFIRMATION

# k, fixed by the median-matching rule from G3's 2025 signal geometry and causal F1 forecasts; no outcome was read.
K = 0.226
K_RULE = "median over 2025 G3 signals with a causal F1 forecast of (planned entry - planned original stop) / F_hat, to 3 significant figures"
K_INPUTS = {"signals": 233, "with_forecast": 227, "raw_median": 0.2256450980306094,
            "inputs_sha256": "457bf234fe7dac1bcce8940ee0c9af50e7abedcd65beb074ab63f026c09eea56",
            "median_original_stop_distance": 7.6, "median_scaled_stop_distance": 7.7184}

SPEC = {
    "name": NAME, "instrument": "MGC front contract (roll rule v2); research instrument, not XAUUSD", "approved": "owner, 2026-11-05 ('Approve both')",
    "question": "Do F1-scaled stops and targets give a higher net R per trade than G3's own exits on the same entries, at the same average risk, with drawdown no worse?",
    "entries": "G3 frozen (GOLD-SESSION-HYPOTHESES-v1): 08:20-08:50 ET range; first 5m close >= 1 tick beyond it on a bar ending after 08:55 and by 10:30; market at the next minute, 1 adverse tick; time exit 11:30 ET. Causal coverage and completed bars only",
    "arm_O": "G3's stop at the range midpoint (rounded away from entry); target 2R from the actual entry and stop",
    "arm_V": f"stop = entry - d * k * F_hat rounded away from entry to 0.10; target 2R from the actual entry and stop; k = {K}",
    "f_hat": "exp(F1 magnitude prediction) * P0: the frozen F1 model (coefficients sha 448f2b36...) on f1_features.build_row at 08:20 ET, via f1_provider.F1CausalProvider (no outcome-window filter; nothing before 08:20)",
    "k": {"value": K, "rule": K_RULE, **K_INPUTS},
    "no_forecast": "Session excluded from the primary comparison in both arms and counted; arm V falls back to G3's rule in the account simulation",
    "sizing": "Engine rule from the planned stop: per-contract risk = stop distance + 3 ticks, plus fee; 10-contract cap; 1% of prior 5-minute volume",
    "accounting": {"primary": "fixed_risk_ledger_v1: fresh $250 cap per signal; no daily lock, floor or closure",
                   "secondary": "frozen_research_v1: $250 cap, $500 daily lock, $2,000 trailing floor, path-dependent"},
    "costs": "GOLD-MGC-COSTS-v1 base $1.92 round turn and stress (+$0.58 fee and 1 tick a side), 1 adverse tick slippage; costs provisional",
    "primary_endpoint": "Mean paired net R difference V - O, base costs, over sessions with a forecast where both arms filled; one-sided sign-flip test (exact up to 20, else 100,000 draws, seed 20261104); 95% bootstrap CI (10,000, same seed)",
    "secondary_endpoint": "Arm V mean net R under stress costs vs 0; one-sided sign-flip test",
    "reported": ["each arm's mean net R, base and stress; win rate; profit factor; Sharpe per trade; ledger drawdown in R",
                 "frozen-account drawdown, survival and breach date", "exit reasons; unpaired sessions with reasons; sessions without forecast; trades across missing minutes",
                 "by release day and by F_hat tercile (descriptive)"],
    "stage_d": {"data": "development 2025 (admission v3); F1 in-sample, so exploratory only",
                "gate": "PROCEED_TO_CONFIRMATION if mean paired dR > 0 under base and stress costs and V's ledger drawdown in R <= O's; else CLOSED_NO_IMPROVEMENT"},
    "stage_c": {"data": "forward delayed-replay MGC sessions from the first with a forecast (about 2026-12-01); the sealed holdout is not used (owner, 2026-11-04)",
                "release_calendar": "GOLD-RELEASE-CALENDAR-v2 (BLS schedules read 2026-11-04)",
                "analysis": "Once, at 80 paired sessions; no interim look at the comparison; INCONCLUSIVE_SAMPLE if under 80 by 2027-12-31",
                "verdicts": "IMPROVEMENT_CONFIRMED: primary p < 0.05 and V drawdown in R <= O's. EDGE_CONFIRMED: that, and secondary p < 0.05, and V survives the frozen account. Otherwise NOT_CONFIRMED"},
    "fixed": "No result changes k, the formulas, G3's entries or the costs",
    "multiplicity": "One variant vs one control; Stage D and Stage C are one registered trial each; family history reported",
    "limitations": ["Stage D is in-sample for F1", "G3 is a failed base strategy", "N = 80 detects only a large difference", "data arrives about 8 hours late",
                    "costs provisional; Topstep flat-by unconfirmed", "1-minute bars: stop first when both touched", "ledger is a research measure"],
    "broker_execution_enabled": False,
}


def spec_sha256() -> str:
    return digest(SPEC)
