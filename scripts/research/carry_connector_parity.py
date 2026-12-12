"""CARRY-PORTFOLIO v1 data check, part 3 (approved scope: "parity of connector prices against the recorder exports"):
does the connector 1!/2! -> back-adjusted monthly record conversion reproduce the TREND recorder's records?

Compares, per market and month present in both (to 2022-10): roll count, the month's change in execution price
(ex[m+1] - ex[m], the quantity the engine's P&L uses) and the volatility estimate. Prints agreement shares only: no
price, return or carry value. Needed before connector-built records can be used for the 2022-11..2026-10 validation.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/carry_connector_parity.py
"""
from __future__ import annotations

import json
from collections import Counter
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.research import carry_portfolio as C  # noqa: E402
from src.research import trend_portfolio as T  # noqa: E402
from src.research.mnq_qqqflow_analysis import read_rows  # noqa: E402

EXPORTS = ROOT / "reports/research/trend_portfolio_v1/exports"
RAW = ROOT / "reports/research/carry_portfolio_v1/data_check/raw"
OUT = ROOT / "reports/research/carry_portfolio_v1/data_check/parity_v1.json"


def recorder() -> dict:
    d: dict = {}
    for w in ("discovery", "confirmation"):
        for g in "AB":
            for s, v in T.parse_markers(read_rows(EXPORTS / w / f"{g}_{w}.csv")).items():
                d.setdefault(s, {}).update(v)
    return d


def main() -> int:
    rec = recorder()
    pairs = C.load_raw_dir(RAW)
    vols = C.load_raw_dir(RAW, field="v")
    report = {}
    for root, p in sorted(pairs.items()):
        if 2 not in p:
            continue
        sym = f"{root}1!"
        _, pv, tick, _, _ = T.CONTRACTS[sym]
        how = Counter()
        rolls = C.detect_rolls(p[1], p[2], vols[root][1], vols[root][2], root, detail=how)
        con = C.monthly_records(p[1], p[2], rolls)
        r = rec[sym]
        months = sorted(ym for ym in set(con) & set(r) if ym <= 202210)
        roll_eq = dex_eq = dex_n = sd_ok = sd_n = 0
        for ym in months:
            roll_eq += con[ym]["rl"] == r[ym]["rl"]
            nxt = T._shift(ym, -1)
            if nxt in con and nxt in r and None not in (con[ym]["ex"], con[nxt]["ex"], r[ym]["ex"], r[nxt]["ex"]):
                a = con[nxt]["ex"] - con[ym]["ex"]
                b = r[nxt]["ex"] - r[ym]["ex"]
                dex_n += 1
                dex_eq += abs(a - b) <= tick / 2 + 1e-9
            if con[ym]["sd"] and r[ym]["sd"]:
                sd_n += 1
                sd_ok += abs(con[ym]["sd"] / r[ym]["sd"] - 1) <= 0.05
        report[sym] = {"months_compared": len(months), "roll_count_equal": roll_eq / len(months) if months else None,
                       "ex_change_equal_within_half_tick": dex_eq / dex_n if dex_n else None,
                       "vol_within_5pct": sd_ok / sd_n if sd_n else None,
                       "first_month": months[0] if months else None, "rolls_detected": len(rolls), "signature": dict(how),
                       "recorder_rolls": sum(r[ym]["rl"] for ym in months)}
    OUT.write_text(json.dumps(report, indent=1))
    print(json.dumps(report, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
