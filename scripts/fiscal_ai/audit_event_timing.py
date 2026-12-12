"""Audit Fiscal.ai earnings dates and Zacks consensus history against SEC EDGAR (original Arca code).

1. Earnings timestamp: each Fiscal.ai earningsDate is matched to the nearest SEC 8-K Item 2.02
   acceptance time (data/sec_edgar/fundamentals_pack_v1/events.csv). A Fiscal date later than the
   8-K means a "pre-announcement" consensus snapshot could include post-release revisions (look-ahead).
2. Split basis: forward splits are inferred from EDGAR itself, where an EPS figure's first-filed value
   differs from its latest value by a clean integer ratio. Consensus snapshots dated before the split
   are divided by that ratio before a surprise is computed.

Inputs are the temporary Fiscal.ai cache and public EDGAR files; output stays in the cache class.
"""
from __future__ import annotations

import csv
import json
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

CACHE = Path("data/fiscal_ai_cache/pilot_v1")
PACK = Path("data/sec_edgar/fundamentals_pack_v1")
ET = ZoneInfo("America/New_York")


def splits_from_edgar() -> dict[str, list[tuple[str, float]]]:
    """(effective-by date, ratio): latest filing date of the first post-split restatement is not
    needed; we use the first filing date at which a restated value appears as the knowable date."""
    out: dict[str, list[tuple[str, float]]] = {}
    for r in csv.DictReader(open(PACK / "quarterly.csv")):
        if r["metric"] != "eps_diluted" or r["revised"] != "1":
            continue
        f, l = float(r["value_first_filed"]), float(r["value_latest"])
        if l and f / l > 1.5 and abs(f / l - round(f / l)) < 0.05:
            out.setdefault(r["ticker"], []).append((r["first_filed_date"], r["latest_filed_date"], round(f / l)))
    res = {}
    for tk, rows in out.items():
        for ratio in sorted(set(x[2] for x in rows)):
            grp = [x for x in rows if x[2] == ratio]
            # Split happened after the last pre-split first filing and on or before the earliest restated filing.
            res.setdefault(tk, []).append((max(x[0] for x in grp), min(x[1] for x in grp), ratio))
    return res


def main() -> None:
    splits = splits_from_edgar()
    er = {}
    for e in csv.DictReader(open(PACK / "events.csv")):
        if e["earnings_release"] == "1":
            t = datetime.fromisoformat(e["acceptance_datetime"].replace("Z", "+00:00")).astimezone(ET)
            er.setdefault(e["ticker"], []).append(t)
    rows = []
    for r in csv.DictReader(open(CACHE / "zacks_eps_surprise_raw.csv")):
        tk = r["ticker"]
        ft = datetime.fromisoformat(f'{r["earningsDate"]}T{r["earningsTime"].rstrip("Z")}+00:00').astimezone(ET)
        cands = [t for t in er.get(tk, []) if abs((t - ft).days) <= 45]
        sec = min(cands, key=lambda t: abs(t - ft)) if cands else None
        lag_h = round((ft - sec).total_seconds() / 3600, 1) if sec else ""
        timing = "NO_8K_IN_WINDOW" if sec is None else ("MATCH" if abs(lag_h) <= 6 else "FISCAL_LATER" if lag_h > 0 else "FISCAL_EARLIER")
        pre, asof = float(r["consensus_pre"]), r["consensus_pre_asOf"]
        act = float(r["actual_eps_adj"])

        def divisor(d: str, val: float) -> float:
            k = 1.0
            for last_pre, first_post, ratio in splits.get(tk, []):
                if d <= last_pre or (d < first_post and abs(act) > 0 and val / act > ratio / 2):
                    k *= ratio
            return k
        adj = divisor(asof, pre)
        c90 = r["consensus_90d_before"]
        c90_adj = float(c90) / divisor(r["earningsDate"], float(c90)) if c90 else None
        if c90 and float(c90) / max(abs(act), 1e-9) > 3 and divisor(r["earningsDate"], float(c90)) == 1.0:
            # 90-day-earlier snapshot predates a split that the release date does not.
            for last_pre, first_post, ratio in splits.get(tk, []):
                if float(c90) / max(abs(act), 1e-9) > ratio / 2:
                    c90_adj = float(c90) / ratio
        pre_adj = pre / adj
        # A snapshot is clean only if dated strictly before the SEC release date.
        clean = sec is not None and asof < sec.date().isoformat()
        rows.append({**r, "sec_8k_release_et": sec.isoformat() if sec else "", "fiscal_minus_sec_hours": lag_h,
                     "timing_check": timing, "split_divisor": adj, "consensus_pre_split_adj": round(pre_adj, 5),
                     "surprise_pct_adj": round((act - pre_adj) / abs(pre_adj), 4) if pre_adj else "",
                     "snapshot_before_sec_release": int(clean),
                     "revision_90d_pct_adj": round((pre_adj - c90_adj) / abs(c90_adj), 4) if c90_adj else ""})
    with open(CACHE / "eps_surprise_audited.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    summary = {"rows": len(rows), "splits_inferred": splits,
               "timing": {k: sum(r["timing_check"] == k for r in rows) for k in ("MATCH", "FISCAL_LATER", "FISCAL_EARLIER", "NO_8K_IN_WINDOW")},
               "split_adjusted_rows": sum(r["split_divisor"] != 1.0 for r in rows),
               "clean_snapshots": sum(r["snapshot_before_sec_release"] for r in rows)}
    print(json.dumps(summary, default=str))
    for r in rows:
        if r["timing_check"] != "MATCH":
            print(r["ticker"], r["reportDate"], r["earningsDate"], r["timing_check"], r["fiscal_minus_sec_hours"], r["sec_8k_release_et"])


if __name__ == "__main__":
    main()
