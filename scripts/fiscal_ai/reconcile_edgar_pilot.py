"""Reconcile cached Fiscal.ai quarterly figures against SEC EDGAR XBRL company facts.

Original Arca code. Inputs:
  data/fiscal_ai_cache/<run>/fiscal_standardized_quarterly.csv  (Fiscal.ai Provider Data, temporary cache)
  data/sec_edgar/companyfacts/CIK##########.json                 (SEC EDGAR, public)
Output: one CSV row per (company, metric, period) with the EDGAR value as first filed
(the point-in-time value) and as latest filed, accession numbers and filed dates, and match flags.

The EDGAR side is the reference. Fiscal.ai values are compared, never copied into the output
except for the comparison column, so the output stays in the temporary-cache class.
"""
from __future__ import annotations

import argparse
import csv
import json
from datetime import date
from pathlib import Path

CIKS = {"NVDA": "CIK0001045810", "AMD": "CIK0000002488"}
TAGS = {
    "total_revenues": ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax"],
    "gross_profit": ["GrossProfit"],
    "operating_profit": ["OperatingIncomeLoss"],
    "consolidated_net_income": ["NetIncomeLoss", "ProfitLoss"],
    "diluted_eps": ["EarningsPerShareDiluted"],
    "diluted_weighted_average_shares_outstanding": ["WeightedAverageNumberOfDilutedSharesOutstanding"],
    "total_assets": ["Assets"],
    "total_shareholders_equity": ["StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"],
    "cash_from_operating_activities": ["NetCashProvidedByUsedInOperatingActivities"],
}
INSTANT = {"total_assets", "total_shareholders_equity"}
NON_ADDITIVE = {"diluted_eps", "diluted_weighted_average_shares_outstanding"}


def days(a: str, b: str) -> int:
    return (date.fromisoformat(b) - date.fromisoformat(a)).days


def load_facts(path: Path, tags: list[str]) -> list[dict]:
    g = json.loads(path.read_text())["facts"]["us-gaap"]
    for t in tags:
        if t in g:
            rows = [dict(r, tag=t) for unit in g[t]["units"].values() for r in unit]
            rows = [r for r in rows if r.get("form", "").startswith(("10-Q", "10-K"))]
            if rows:
                yield t, rows


def pick(rows: list[dict], end: str, lo: int | None, hi: int | None, start: str | None = None):
    """Return (first_filed, latest_filed) facts for this end date and duration band."""
    c = [r for r in rows if r["end"] == end]
    if lo is None:
        c = [r for r in c if "start" not in r]
    else:
        c = [r for r in c if "start" in r and lo <= days(r["start"], r["end"]) <= hi]
        if start:
            c = [r for r in c if r["start"] == start]
    if not c:
        return None
    c.sort(key=lambda r: (r["filed"], r["accn"]))
    return c[0], c[-1]


def edgar_value(rows: list[dict], metric: str, end: str):
    """Value as first filed and as latest filed, with method and provenance."""
    if metric in INSTANT:
        p = pick(rows, end, None, None)
        return ("instant", p) if p else None
    p = pick(rows, end, 80, 100)
    if p:
        return ("direct_3m", p)
    if metric in NON_ADDITIVE:
        return None
    # Derive the quarter as YTD(end) minus YTD(previous quarter end) with the same start.
    ytd = [r for r in rows if r["end"] == end and "start" in r and 150 <= days(r["start"], r["end"]) <= 372]
    for start in sorted({r["start"] for r in ytd}):
        cur = pick(rows, end, 150, 372, start)
        dur = days(start, end)
        prev_cands = [r for r in rows if r.get("start") == start and 80 <= days(start, r["end"]) <= dur - 80
                      and dur - days(start, r["end"]) <= 100]
        if not prev_cands:
            continue
        prev_end = max(r["end"] for r in prev_cands)
        prev = pick(rows, prev_end, 80, 372, start)
        if cur and prev:
            return ("ytd_difference", (cur, prev))
    return None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fiscal", default="data/fiscal_ai_cache/pilot_v1/fiscal_standardized_quarterly.csv")
    ap.add_argument("--edgar-dir", default="data/sec_edgar/companyfacts")
    ap.add_argument("--out", default="data/fiscal_ai_cache/pilot_v1/reconciliation.csv")
    a = ap.parse_args()

    fiscal = list(csv.DictReader(open(a.fiscal)))
    cache: dict = {}
    out = []
    for f in fiscal:
        co, m, end = f["company"], f["metric"], f["reportDate"]
        key = (co, m)
        if key not in cache:
            cache[key] = list(load_facts(Path(a.edgar_dir) / f"{CIKS[co]}.json", TAGS[m]))
        res, tag = None, ""
        for t, rows in cache[key]:
            res = edgar_value(rows, m, end)
            if res:
                tag = t
                break
        row = {"company": co, "metric": m, "reportDate": end, "fiscal_value": f["value"],
               "fiscal_isRestated": f["isRestated"], "fiscal_isCalculated": f["isCalculated"],
               "fiscal_earningsDate": f["earningsDate"], "edgar_tag": tag}
        if not res:
            row.update(method="not_derivable", status="NO_EDGAR_VALUE")
            out.append(row)
            continue
        method, p = res
        if method == "ytd_difference":
            (cf, cl), (pf, pl) = p
            first, latest = cf["val"] - pf["val"], cl["val"] - pl["val"]
            first_meta, latest_meta = cf, cl
        else:
            first, latest = p[0]["val"], p[1]["val"]
            first_meta, latest_meta = p
        fv = float(f["value"])
        tol = 0.011 if m == "diluted_eps" else max(abs(latest) * 0.005, 1.0)
        match_latest = abs(fv - latest) <= tol
        match_first = abs(fv - first) <= (0.011 if m == "diluted_eps" else max(abs(first) * 0.005, 1.0))
        row.update(method=method, edgar_first_filed=first, edgar_first_accn=first_meta["accn"],
                   edgar_first_filed_date=first_meta["filed"], edgar_first_form=first_meta["form"],
                   edgar_latest=latest, edgar_latest_accn=latest_meta["accn"],
                   edgar_latest_filed_date=latest_meta["filed"], edgar_latest_form=latest_meta["form"],
                   match_latest=int(match_latest), match_first_filed=int(match_first),
                   edgar_revised=int(abs(first - latest) > 1e-9),
                   status="MATCH" if match_latest else "MISMATCH")
        out.append(row)

    cols = ["company", "metric", "reportDate", "fiscal_value", "fiscal_isRestated", "fiscal_isCalculated",
            "fiscal_earningsDate", "edgar_tag", "method", "edgar_first_filed", "edgar_first_accn",
            "edgar_first_filed_date", "edgar_first_form", "edgar_latest", "edgar_latest_accn",
            "edgar_latest_filed_date", "edgar_latest_form", "match_latest", "match_first_filed",
            "edgar_revised", "status"]
    with open(a.out, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        w.writerows(out)
    n = len(out)
    st = {s: sum(r["status"] == s for r in out) for s in ("MATCH", "MISMATCH", "NO_EDGAR_VALUE")}
    rev = sum(int(r.get("edgar_revised", 0) or 0) for r in out)
    ff = sum(int(r.get("match_first_filed", 0) or 0) for r in out)
    print(json.dumps({"rows": n, **st, "edgar_revised_after_first_filing": rev, "fiscal_equals_first_filed": ff}))


if __name__ == "__main__":
    main()
