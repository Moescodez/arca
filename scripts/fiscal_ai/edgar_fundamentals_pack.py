"""Build a point-in-time fundamentals pack from SEC EDGAR only (no Fiscal.ai data).

Inputs: data/sec_edgar/companyfacts/CIK*.json and data/sec_edgar/submissions/CIK*.json,
downloaded from data.sec.gov (public). Outputs under data/sec_edgar/fundamentals_pack_v1/:
  quarterly.csv  one row per company, metric and period: value as first filed (with filing date and
                 accession, the earliest date the figure was public in a periodic report) and as latest filed
  events.csv     earnings-release 8-Ks (Item 2.02) and periodic reports with SEC acceptance timestamps
  derived.csv    margins, FCF and year-over-year growth computed from first-filed values only
  MANIFEST.json  input hashes, row counts, build time

Quarterly flows that are only filed year to date (cash flows, Q4) are derived as differences of
same-start YTD facts. Foreign private issuers (TSM, ASML) file annual 20-F XBRL only.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from datetime import date, datetime, timezone
from pathlib import Path

COMPANIES = {
    "NVDA": "0001045810", "AMD": "0000002488", "AVGO": "0001730168", "TSM": "0001046179",
    "MU": "0000723125", "QCOM": "0000804328", "ASML": "0000937966", "PLTR": "0001321655",
    "JPM": "0000019617",
}
TAGS = {
    "revenue": ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "Revenue", "SalesRevenueNet", "RevenuesNetOfInterestExpense"],
    "gross_profit": ["GrossProfit"],
    "operating_income": ["OperatingIncomeLoss", "ProfitLossFromOperatingActivities"],
    "net_income": ["NetIncomeLoss", "ProfitLossAttributableToOwnersOfParent", "ProfitLoss"],
    "cfo": ["NetCashProvidedByUsedInOperatingActivities", "CashFlowsFromUsedInOperatingActivities"],
    "capex": ["PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets",
              "PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities"],
    "eps_diluted": ["EarningsPerShareDiluted", "DilutedEarningsLossPerShare"],
    "assets": ["Assets"],
    "equity": ["StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest", "EquityAttributableToOwnersOfParent", "Equity"],
}
INSTANT = {"assets", "equity"}
NON_ADDITIVE = {"eps_diluted"}
PERIODIC = ("10-Q", "10-K", "20-F", "40-F", "6-K")
SINCE = "2019-01-01"


def days(a: str, b: str) -> int:
    return (date.fromisoformat(b) - date.fromisoformat(a)).days


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def facts_for(cf: dict, tag: str) -> list[dict]:
    for tax in ("us-gaap", "ifrs-full"):
        g = cf["facts"].get(tax, {})
        if tag in g:
            units = g[tag]["units"]
            # Prefer the reporting currency: the unit with the most periodic facts.
            unit = max(units, key=lambda u: sum(1 for r in units[u] if r.get("form", "").startswith(PERIODIC)))
            return [dict(r, tag=tag, unit=unit) for r in units[unit] if r.get("form", "").startswith(PERIODIC)]
    return []


def first_latest(c: list[dict]):
    if not c:
        return None
    c = sorted(c, key=lambda r: (r["filed"], r["accn"]))
    return c[0], c[-1]


def flow(rows: list[dict], end: str, lo: int, hi: int, start: str | None = None):
    c = [r for r in rows if r["end"] == end and "start" in r and lo <= days(r["start"], r["end"]) <= hi
         and (start is None or r["start"] == start)]
    return first_latest(c)


def quarter_value(rows: list[dict], metric: str, end: str):
    if metric in INSTANT:
        p = first_latest([r for r in rows if r["end"] == end and "start" not in r])
        return ("instant", p[0]["val"], p[1]["val"], p[0], p[1]) if p else None
    p = flow(rows, end, 80, 100)
    if p:
        return ("direct_3m", p[0]["val"], p[1]["val"], p[0], p[1])
    if metric in NON_ADDITIVE:
        return None
    for r in sorted({r["start"] for r in rows if r["end"] == end and "start" in r
                     and 150 <= days(r["start"], r["end"]) <= 372}):
        cur = flow(rows, end, 150, 372, r)
        dur = days(r, end)
        prev_ends = [x["end"] for x in rows if x.get("start") == r and 80 <= days(r, x["end"]) <= dur - 80
                     and dur - days(r, x["end"]) <= 100]
        if not prev_ends:
            continue
        prev = flow(rows, max(prev_ends), 80, 372, r)
        if cur and prev:
            return ("ytd_difference", cur[0]["val"] - prev[0]["val"], cur[1]["val"] - prev[1]["val"],
                    max(cur[0], prev[0], key=lambda x: x["filed"]), cur[1])
    return None


def annual_value(rows: list[dict], metric: str, end: str):
    if metric in INSTANT:
        return quarter_value(rows, metric, end)
    p = flow(rows, end, 350, 372)
    return ("direct_fy", p[0]["val"], p[1]["val"], p[0], p[1]) if p else None


def build(edgar: Path, out: Path) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    qrows, erows, inputs = [], [], {}
    for tk, cik in COMPANIES.items():
        fp, sp = edgar / "companyfacts" / f"CIK{cik}.json", edgar / "submissions" / f"CIK{cik}.json"
        inputs["companyfacts/" + fp.name] = sha(fp)
        cf = json.loads(fp.read_text())
        by_metric = {}
        for m, tags in TAGS.items():
            by_metric[m] = [(t, facts_for(cf, t)) for t in tags]
        # Period ends: balance-sheet instants since SINCE (one per quarter or year).
        ends = sorted({r["end"] for _, rows in by_metric["assets"] for r in rows
                       if "start" not in r and r["end"] >= SINCE})
        foreign = not any(r["form"].startswith("10-") for _, rows in by_metric["assets"] for r in rows)
        fy_ends = {r["end"] for _, rows in by_metric["revenue"] + by_metric["net_income"] for r in rows
                   if "start" in r and 350 <= days(r["start"], r["end"]) <= 372}
        for end in ends:
            for m in TAGS:
                for basis, fn in (("Q", quarter_value), ("FY", annual_value)):
                    if basis == "Q" and foreign and m not in INSTANT:
                        continue
                    if basis == "FY" and end not in fy_ends:
                        continue
                    res, tag = None, ""
                    for t, rows in by_metric[m]:
                        res = fn(rows, m, end)
                        if res:
                            tag = t
                            unit = rows[0]["unit"]
                            break
                    if not res or (basis == "FY" and m in INSTANT):
                        continue
                    method, vf, vl, mf, ml = res
                    qrows.append({"ticker": tk, "cik": cik, "basis": basis, "period_end": end, "metric": m,
                                  "tag": tag, "unit": unit, "method": method,
                                  "value_first_filed": vf, "first_filed_date": mf["filed"],
                                  "first_accn": mf["accn"], "first_form": mf["form"],
                                  "value_latest": vl, "latest_filed_date": ml["filed"], "latest_accn": ml["accn"],
                                  "revised": int(abs(vf - vl) > 1e-9)})
        inputs["submissions/" + sp.name] = sha(sp)
        sub = json.loads(sp.read_text())["filings"]["recent"]
        for i, form in enumerate(sub["form"]):
            items = sub.get("items", [""] * len(sub["form"]))[i] or ""
            is_er = form in ("8-K", "8-K/A") and "2.02" in items
            if not (is_er or form in ("10-Q", "10-K", "20-F", "6-K", "10-Q/A", "10-K/A", "20-F/A")):
                continue
            if sub["filingDate"][i] < SINCE:
                continue
            erows.append({"ticker": tk, "cik": cik, "form": form, "items": items,
                          "earnings_release": int(is_er), "filing_date": sub["filingDate"][i],
                          "acceptance_datetime": sub["acceptanceDateTime"][i],
                          "report_date": sub["reportDate"][i], "accession": sub["accessionNumber"][i],
                          "primary_document": sub["primaryDocument"][i]})
        erows_tk = [e for e in erows if e["ticker"] == tk]
        if erows_tk:
            oldest = min(e["filing_date"] for e in erows_tk)
            if oldest > SINCE and sub.get("filingDate") and min(sub["filingDate"]) > SINCE:
                erows.append({"ticker": tk, "cik": cik, "form": "NOTE", "items": "recent-window truncated",
                              "earnings_release": 0, "filing_date": min(sub["filingDate"]),
                              "acceptance_datetime": "", "report_date": "", "accession": "", "primary_document": ""})

    # Derived ratios from first-filed values only (point-in-time).
    idx = {(r["ticker"], r["basis"], r["period_end"], r["metric"]): r for r in qrows}
    drows = []
    for (tk, basis, end, m), r in idx.items():
        if m != "revenue":
            continue
        v = lambda mm: (idx.get((tk, basis, end, mm)) or {}).get("value_first_filed")
        rev = r["value_first_filed"]
        d = {"ticker": tk, "basis": basis, "period_end": end, "known_from": r["first_filed_date"],
             "revenue": rev}
        for mm, name in (("gross_profit", "gross_margin"), ("operating_income", "operating_margin"),
                         ("net_income", "net_margin")):
            x = v(mm)
            d[name] = round(x / rev, 4) if x is not None and rev else ""
        cfo, capex = v("cfo"), v("capex")
        d["fcf"] = cfo - capex if cfo is not None and capex is not None else ""
        d["fcf_margin"] = round(d["fcf"] / rev, 4) if d["fcf"] != "" and rev else ""
        prior = [k for k in idx if k[0] == tk and k[1] == basis and k[3] == "revenue"
                 and 350 <= days(k[2], end) <= 380]
        d["revenue_yoy"] = round(rev / idx[prior[0]]["value_first_filed"] - 1, 4) if prior and idx[prior[0]]["value_first_filed"] else ""
        drows.append(d)

    def write(name, rows):
        if not rows:
            return
        with open(out / name, "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(sorted(rows, key=lambda r: tuple(str(r[k]) for k in list(rows[0].keys())[:4])))
    write("quarterly.csv", qrows)
    write("events.csv", erows)
    write("derived.csv", drows)
    manifest = {"built_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "source": "SEC EDGAR data.sec.gov (public)",
                "licence_class": "independently sourced public data; retainable", "since": SINCE,
                "inputs_sha256": inputs, "rows": {"quarterly": len(qrows), "events": len(erows), "derived": len(drows)},
                "outputs_sha256": {n: sha(out / n) for n in ("quarterly.csv", "events.csv", "derived.csv") if (out / n).exists()}}
    (out / "MANIFEST.json").write_text(json.dumps(manifest, indent=2))
    return manifest


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--edgar", default="data/sec_edgar")
    ap.add_argument("--out", default="data/sec_edgar/fundamentals_pack_v1")
    a = ap.parse_args()
    print(json.dumps(build(Path(a.edgar), Path(a.out))["rows"]))
