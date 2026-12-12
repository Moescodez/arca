"""GOLD-GC-HIST-PARTITION-PLAN-v1: GC (COMEX gold) 2018-2024 from Databento, for a STRUCTURAL feasibility audit only.

Owner approval 2026-11-05 ("CONDITIONAL APPROVAL FOR GC DATA"): Option A as a structural investigation. The G3-QUIET
validation stays on hold; GOLD-G3-QUIET-SPEC-v1 and its NO-GO (GOLD-G3-QUIET-READINESS-1) are preserved unchanged.
Up to $12.83 of existing Databento credit. GC bars are inputs (signals and F1 features) only; MGC remains the execution
market, and GC fills are never treated as MGC executions.

Same partitions, roll rule and calendar safeguards as GOLD-MGC-HIST-PARTITION-PLAN-v1. hist_specs.py and the MGC scripts
are fingerprinted in the G3-QUIET v1 plan, so they are reused by import, never edited.
"""

from __future__ import annotations

from datetime import date

from src.backtest.gold import hist_specs as hs, registry_events as events

NAME = "GOLD-GC-HIST-PARTITION-PLAN-v1"
PROPOSAL = "GOLD-G3-QUIET-GC-INPUT-PROPOSAL-1"
DATASET = hs.DATASET
SCHEMAS = hs.SCHEMAS
PARTITIONS = {"warm_up": hs.PARTITIONS["warm_up"], "validation": hs.PARTITIONS["validation"]}
HISTORY_CONTRACTS = [s.replace("MGC", "GC", 1) for s in hs.HISTORY_CONTRACTS]   # GCQ8 .. GCZ4, liquid months G J M Q Z
COST_LIMIT_USD = 12.83


class GCPartitionError(RuntimeError):
    pass


def assert_request_allowed(start: str, end: str) -> None:
    d0, d1 = date.fromisoformat(start), date.fromisoformat(end)
    if d1 < d0 or d0.year >= 2026 or d1.year >= 2026:
        raise GCPartitionError("bad range or 2026")
    a, b = PARTITIONS["warm_up"][0], PARTITIONS["validation"][1]
    if not (a <= start and end <= b):
        raise GCPartitionError(f"GC requests must lie in {a}..{b}")
    try:
        events.require("research_decision", PROPOSAL)
        events.require("research_decision", NAME)
    except RuntimeError as exc:
        raise GCPartitionError(f"{PROPOSAL} and {NAME} must be registered before any GC bar is requested") from exc


PROPOSAL_PAYLOAD = {
    "instrument": "GC inputs, MGC execution", "status": "STRUCTURAL_FEASIBILITY_ONLY",
    "approved": "owner, 2026-11-05: Option A for a structural feasibility investigation only; validation on hold",
    "preserves": ["GOLD-G3-QUIET-SPEC-v1 and TF-GOLD-G3-QUIET-VALIDATION-v1 unchanged and unrun", "GOLD-G3-QUIET-READINESS-1 (NO-GO as registered)",
                  "all earlier results, registry records and the sealed 2026 holdout"],
    "methodological_change_proposed": "Signals and F1 features would be computed from GC front-contract minutes (denser) instead of MGC; trades would be "
                                      "executed and costed as MGC. Rules, F1 coefficients, quiet threshold, window, sample minimum and costs unchanged. "
                                      "If adopted, it becomes GOLD-G3-QUIET-SPEC-v2 with its own registration; nothing is adopted by this record",
    "allowed_now": ["GC cost query and fetch within $12.83 of credit", "structural admission with the existing calendar, roll and quality safeguards",
                    "counts of eligible sessions and F1 forecast availability", "GC vs MGC compatibility of F1 inputs and forecasts, in aggregate",
                    "MGC execution coverage (minutes and volume) on the sessions that matter"],
    "not_allowed": ["G3 signals, filter decisions per day, trades, returns or any strategy outcome", "retraining F1 or changing the quiet threshold",
                    "any parameter change or new variant", "the profitability run"],
    "execution": "GC signals and MGC execution stay distinct; a GC fill is never an MGC execution. If MGC execution cannot be reconstructed, a GC-based "
                 "MGC proxy is described with its limits and cannot establish executable MGC profitability",
}

PLAN = {"name": NAME, "vendor": "Databento", "dataset": DATASET, "schemas": list(SCHEMAS), "partitions": PARTITIONS,
        "history_contracts": HISTORY_CONTRACTS, "cost_limit_usd": COST_LIMIT_USD, "purpose": "structural feasibility (GOLD-G3-QUIET-GC-INPUT-PROPOSAL-1)",
        "rules": ["Same yearly request windows as the MGC plan, bounded at 22:00Z session edges", "Never 2026; holdout untouched; never merged with Massive",
                  "Licence as the MGC plan: internal use while the account is in good standing; private on this Mac"]}


def plan_sha256() -> str:
    return events.digest(PLAN)
