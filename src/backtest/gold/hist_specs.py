"""GOLD-MGC-HIST-PARTITION-PLAN-v1: MGC 2018-2024 from Databento (GLBX.MDP3), frozen before any bar is requested.

Owner approved the Databento route on 2026-11-05 ("Approve Databento"), drawing on the new-account credit.
This dataset is separate from the Massive dataset (specs.py); the two are never merged. Partitions:

- warm_up        2018-07-02 to 2018-12-31: indicator, ATR and F1-history warm-up only; no evaluation.
- validation     2019-01-02 to 2024-10-31: sealed. Bars may be requested only after the confirmatory spec
                 (GOLD-G3-QUIET-SPEC-v1) is registered; structural admission checks may read them; no strategy,
                 statistic or chart is computed on them until the owner authorizes the single registered run.
- reconciliation 2025-03-17 to 2025-04-30: already-used Massive development dates, to compare the two vendors.
- everything else is refused. 2024-11-01 onward overlaps Massive data already seen (warm-up and development),
  so validation stops at 2024-10-31; 2026 (validation, holdout, forward) is never requested from this vendor.
"""

from __future__ import annotations

from datetime import date

from src.backtest.gold import registry_events as events

NAME = "GOLD-MGC-HIST-PARTITION-PLAN-v1"
DATASET = "GLBX.MDP3"
SCHEMAS = ("definition", "ohlcv-1m")
CONFIRMATORY_SPEC = "GOLD-G3-QUIET-SPEC-v1"
PARTITIONS = {"warm_up": ("2018-07-02", "2018-12-31"), "validation": ("2019-01-02", "2024-10-31"),
              "reconciliation": ("2025-03-17", "2025-04-30")}
LIQUID_MONTHS = "GJMQZ"   # roll rule v2
MONTH_NUM = {"F": 1, "G": 2, "H": 3, "J": 4, "K": 5, "M": 6, "N": 7, "Q": 8, "U": 9, "V": 10, "X": 11, "Z": 12}


class HistPartitionError(RuntimeError):
    pass


def contracts(first=("Q", 2018), last=("Z", 2024)) -> list[str]:
    """MGC liquid-month outrights from `first` to `last` inclusive, as Databento raw symbols (one-digit year)."""
    out = []
    for y in range(first[1], last[1] + 1):
        for mth in LIQUID_MONTHS:
            if (y, MONTH_NUM[mth]) < (first[1], MONTH_NUM[first[0]]) or (y, MONTH_NUM[mth]) > (last[1], MONTH_NUM[last[0]]):
                continue
            out.append(f"MGC{mth}{y % 10}")
    return out


HISTORY_CONTRACTS = contracts()                                 # MGCQ8 .. MGCZ4, 32 contracts
RECONCILIATION_CONTRACTS = ["MGCJ5", "MGCM5"]                     # the Massive front months for 2025-03-17 to 04-30


def partition_of(day: str) -> str | None:
    for name, (a, b) in PARTITIONS.items():
        if a <= day <= b:
            return name
    return None


def assert_request_allowed(start: str, end: str, purpose: str, registered=None) -> None:
    """Refuse any bar request outside its partition. `end` is inclusive (a session date).

    purpose "reconciliation": inside the reconciliation window only.
    purpose "history": inside warm_up + validation only, and only once the confirmatory spec is registered.
    """
    d0, d1 = date.fromisoformat(start), date.fromisoformat(end)
    if d1 < d0:
        raise HistPartitionError("end before start")
    if d0.year >= 2026 or d1.year >= 2026:
        raise HistPartitionError("2026 is never requested from this vendor")
    if purpose == "reconciliation":
        a, b = PARTITIONS["reconciliation"]
        if not (a <= start and end <= b):
            raise HistPartitionError(f"reconciliation requests must lie in {a}..{b}")
        return
    if purpose == "history":
        a, b = PARTITIONS["warm_up"][0], PARTITIONS["validation"][1]
        if not (a <= start and end <= b):
            raise HistPartitionError(f"history requests must lie in {a}..{b}")
        check = registered if registered is not None else (lambda: events.require("research_decision", CONFIRMATORY_SPEC))
        try:
            check()
        except RuntimeError as exc:
            raise HistPartitionError(f"{CONFIRMATORY_SPEC} must be registered before any 2018-2024 bar is requested") from exc
        return
    raise HistPartitionError("purpose must be 'reconciliation' or 'history'")


PLAN = {
    "name": NAME, "instrument": "MGC (COMEX micro gold) outrights, liquid months G J M Q Z; not XAUUSD",
    "vendor": "Databento", "dataset": DATASET, "schemas": list(SCHEMAS), "stype_in": "raw_symbol",
    "partitions": PARTITIONS, "history_contracts": HISTORY_CONTRACTS, "reconciliation_contracts": RECONCILIATION_CONTRACTS,
    "rules": ["Bars for 2018-07-02..2024-10-31 are requested only after GOLD-G3-QUIET-SPEC-v1 is registered (enforced in code)",
              "Validation bars: structural admission only (ordering, geometry, coverage, roll rule v2) until the owner authorizes the registered run",
              "Reconciliation 2025-03-17..04-30 against Massive development bars already used; no strategy is run on it",
              "Cost queries (metadata only, no bars) precede every acquisition and are recorded",
              "Never merged with the Massive dataset; never 2026; the sealed holdout is not touched"],
    "licence": {"read": "2026-11-05, Databento User Agreement effective 2024-01-31",
                "grant": "Section 1.1: non-exclusive licence 'solely for its internal business purposes ... for so long as Customer has a Customer Account ... in good standing'",
                "termination": "Section 9.3: on termination 'Customer may no longer download, access, or use any Third-Party Data'",
                "redistribution": "Internal Customer purposes only; no Redistribution of Third-Party Data",
                "cme_historical": "Databento catalog: a licence isn't required to access CME historical data",
                "storage": "Private, on this Mac only; not in Git or public cloud"},
    "approval": {"owner": "2026-11-05 'Approve Databento' (paid usage drawn from the new-account credit)", "cash_spend_usd": 0},
    "account": "Created by the owner; the API key lives in .env as DATABENTO_API_KEY and is never printed or logged",
}


def plan_sha256() -> str:
    return events.digest(PLAN)
