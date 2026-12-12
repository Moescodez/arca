"""MGC product, partition plan, cost model and the sealed-holdout guard.

The partition plan is frozen by ``scripts/gold/freeze_mgc_partition.py``, which writes
its hash to the registry. Any change to the values below needs a new version name.
"""

from __future__ import annotations

from datetime import date

from src.backtest.gold.registry_events import digest

INSTRUMENT = "MGC"
VENUE = "XCEC"  # COMEX, per Massive /futures/v1/products
PRODUCT = {"tick": 0.10, "point": 10.0, "contract_oz": 10.0, "max_qty": 10,
           "source": "Massive /futures/v1/products: XCEC, 10 troy oz; CME contract spec tick 0.10 USD/oz"}
# Liquid delivery months, as for GC. MGC also lists other months, which are thin and never selected.
LIQUID_MONTHS = {"G": 2, "J": 4, "M": 6, "Q": 8, "Z": 12}  # roll rule v2: October (V) dropped, see GOLD-MGC-ROLL-RULE-v2
MONTH_CODES = {"F": 1, "G": 2, "H": 3, "J": 4, "K": 5, "M": 6, "N": 7, "Q": 8, "U": 9, "V": 10, "X": 11, "Z": 12}

PARTITION_PLAN_NAME = "GOLD-MGC-PARTITION-PLAN-v1"
PARTITIONS = {
    # Session dates (Globex trade date, the session_end_date). Boundaries inclusive.
    "warmup":         ("2024-11-07", "2024-12-31"),
    "development":    ("2025-01-02", "2025-12-31"),
    "validation":     ("2026-01-02", "2026-06-30"),
    "sealed_holdout": ("2026-07-01", "2026-10-30"),
    "forward":        ("2026-11-02", None),
}
SEALED = ("sealed_holdout",)
COVERAGE_EVIDENCE = ("Probe GOLD-MGC-COVERAGE-PROBE-v1 on 2026-11-03: Massive served MGC minute bars on 2024-11-06 "
                     "and not on 2024-10-30, consistent with a rolling two-year limit. Warm-up starts 2024-11-07, "
                     "the first full session inside reach with a margin.")

# Round-turn costs per contract. Base is Topstep's published page, not the owner's statement.
COSTS = {
    "version": "GOLD-MGC-COSTS-v1",
    "status": "PUBLISHED_RATE_UNCONFIRMED_FOR_ACCOUNT",
    "round_turn_usd": {"base": 1.92, "stress": 2.50},
    "components_base": {"commission": 0.50, "exchange": 1.40, "nfa": 0.02},
    "source": "help.topstep.com/en/articles/8284213-topstepx-commissions-and-fees, page dated 2026-09-30, read 2026-11-03. "
              "Same page lists MES at 1.22, matching Arca's frozen MES fee. Older pages showed 1.04 and 1.24; superseded",
    "slippage_ticks_per_side": {"base": 1, "stress": 2},
    "confirm": "Owner to confirm from an account statement or the platform's fee display before any result is called economic",
}

# Spot XAUUSD is a separate market. It is never merged with MGC; it gets its own data, costs and lane.
XAUUSD_LANE = {"status": "NOT_BUILT", "requires": ["licensed bid/ask source", "named spot broker with spread, commission and swap terms",
                                                    "bid/ask fill engine version", "own partition plan"],
               "role": "Later test of whether an MGC edge survives spot execution conditions. Not a substitute market"}


def partition_plan() -> dict:
    return {"name": PARTITION_PLAN_NAME, "instrument": INSTRUMENT, "venue": VENUE, "partitions": PARTITIONS,
            "sealed": list(SEALED), "coverage_evidence": COVERAGE_EVIDENCE,
            "rules": ["Development work reads warmup and development only",
                      "Validation is acquired and read only by a registered validation run of a frozen preset",
                      "The sealed holdout is not downloaded until the research design, cost model and evaluation criteria are frozen and registered",
                      "Roll sessions are excluded from evaluation, as in the index futures studies",
                      "MGC results are never reported as XAUUSD results"],
            "known_limits": ["About 12 months of development data",
                             "Holdout calendar dates coincide with the M2K holdout; different market, not seen"]}


def plan_sha256() -> str:
    return digest(partition_plan())


def partition_of(day: str) -> str | None:
    for name, (start, end) in PARTITIONS.items():
        if day >= start and (end is None or day <= end):
            return name
    return None


class SealedPartitionError(RuntimeError):
    pass


def assert_permitted(start: date | str, end: date | str, permitted: tuple[str, ...]) -> None:
    """Refuse any date range touching a partition outside ``permitted``, sealed ones above all."""
    s, e = str(start)[:10], str(end)[:10]
    for name, (ps, pe) in PARTITIONS.items():
        overlaps = s <= (pe or "9999-12-31") and e >= ps
        if overlaps and name not in permitted:
            kind = "sealed" if name in SEALED else "unpermitted"
            raise SealedPartitionError(f"{s}..{e} touches {kind} partition {name}")
