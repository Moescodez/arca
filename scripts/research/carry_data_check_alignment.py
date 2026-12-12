"""CARRY-PORTFOLIO v1 data check, part 2 (outcome-blind): 1!/2! alignment and measurement-rule coverage, with bars dated
by TRADE date (the connector's bar time is the session open, the evening before for futures).

Reads only bar dates and whether the 1! and 2! closes are equal. Computes no carry value, no return and no price
statistic, and prints no price. Bars after 2022-10-31 are counted, then dropped.

    python3 scripts/research/carry_data_check_alignment.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.research import carry_portfolio as C  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "reports/research/carry_portfolio_v1/data_check/raw"
OUT = ROOT / "reports/research/carry_portfolio_v1/data_check/alignment_v2.json"


def main() -> int:
    late = {}
    for f in sorted(RAW.glob("*.json")):
        allbars = C.load_page(f, cutoff=99999999)
        kept = C.load_page(f)
        late[f.stem] = sorted(d for d in allbars if d not in kept)
    pairs = C.load_raw_dir(RAW)
    report = {"cutoff": C.DATA_CUTOFF, "bars_after_cutoff_dropped": {k: v for k, v in late.items() if v}, "markets": {}}
    for root, p in sorted(pairs.items()):
        f1 = p.get(1, {})
        months = sorted({d // 100 for d in f1})
        row = {"first_1": min(f1) if f1 else None, "last_1": max(f1) if f1 else None, "bars_1": len(f1)}
        if 2 in p:
            f2 = p[2]
            full = months[1:-1] if len(months) > 2 else months
            last_day = {ym: C.month_days(f1, ym)[-1] for ym in full}
            row.update({
                "bars_2": len(f2), "first_2": min(f2), "days_1_without_2": sum(d not in f2 for d in f1),
                "month_ends": len(full),
                "month_end_identical": sum(d in f2 and f1[d] == f2[d] for d in last_day.values()),
                "month_end_missing_2": sum(d not in f2 for d in last_day.values()),
            })
            for w in (3, 5, 10):
                ok = [ym for ym in full if C.measurement_day(f1, f2, ym, w) is not None]
                row[f"valid_months_w{w}"] = len(ok)
                row[f"first_valid_w{w}"] = ok[0] if ok else None
            row["months_without_valid_w5_from_1991_03"] = sum(
                1 for ym in full if ym >= 199103 and C.measurement_day(f1, f2, ym, 5) is None)
        report["markets"][root] = row
    OUT.write_text(json.dumps(report, indent=1))
    print(json.dumps(report, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
