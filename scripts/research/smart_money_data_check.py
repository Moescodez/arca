"""SMART-MONEY v1 outcome-blind data check, part 1: SEC insider purchases (Form 4, code P), 2006-2025.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/smart_money_data_check.py insider

Downloads the SEC "Insider Transactions Data Sets" one quarter at a time to a temp folder, keeps only open-market purchases
(code P, acquired) from original Form 4 filings, and deletes each zip. No price series and no return is opened.
Writes reports/research/smart_money_v1/data_check/{form4_purchases.csv.gz, insider_counts.json}.
Identity for SEC requests: SEC_EDGAR_USER_AGENT from .env (SEC fair-access policy); never printed.
"""
from __future__ import annotations

import csv
import gzip
import io
import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
import zipfile
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "reports/research/smart_money_v1/data_check"
URL = "https://www.sec.gov/files/structureddata/data/insider-transactions-data-sets/{q}_form345.zip"
QUARTERS = [f"{y}q{k}" for y in range(2006, 2026) for k in range(1, 5)]
MIN_VALUE = 10_000
CLUSTER_DAYS = 30


def user_agent() -> str:
    for line in (ROOT / ".env").read_text().splitlines():
        if line.startswith("SEC_EDGAR_USER_AGENT="):
            return line.split("=", 1)[1].strip().strip('"').strip("'")
    raise SystemExit("SEC_EDGAR_USER_AGENT missing in .env")


def d(s: str) -> date | None:
    try:
        return datetime.strptime(s.strip(), "%d-%b-%Y").date()
    except ValueError:
        return None


def table(z: zipfile.ZipFile, name: str):
    with z.open(f"{name}.tsv") as fh:
        yield from csv.DictReader(io.TextIOWrapper(fh, encoding="utf-8", errors="replace"), delimiter="\t")


def quarter(q: str, ua: str, tmp: Path) -> tuple[list[dict], Counter]:
    path = tmp / f"{q}.zip"
    for attempt in range(6):
        subprocess.run(["curl", "-s", "-o", str(path), "-A", ua, URL.format(q=q)], check=False, timeout=600)
        if path.exists() and path.read_bytes()[:2] == b"PK":
            break
        head = path.read_bytes()[:300].decode(errors="replace") if path.exists() else "no file"
        print(f"{q}: not a zip (attempt {attempt + 1}): {' '.join(head.split())[:120]}", flush=True)
        time.sleep(30 * (attempt + 1))
    else:
        raise SystemExit(f"{q}: download failed")
    c = Counter()
    try:
        with zipfile.ZipFile(path) as z:
            sub = {}
            for r in table(z, "SUBMISSION"):
                c["filings"] += 1
                c[f"doc_{r['DOCUMENT_TYPE']}"] += 1
                sub[r["ACCESSION_NUMBER"]] = r
            owners = defaultdict(list)
            for r in table(z, "REPORTINGOWNER"):
                owners[r["ACCESSION_NUMBER"]].append(r)
            rows = []
            for r in table(z, "NONDERIV_TRANS"):
                if r["TRANS_CODE"] != "P" or r["TRANS_ACQUIRED_DISP_CD"] != "A":
                    continue
                s = sub.get(r["ACCESSION_NUMBER"])
                if not s or s["DOCUMENT_TYPE"] != "4":
                    c["p_amend_or_other"] += 1
                    continue
                c["p_rows"] += 1
                od = [o for o in owners[r["ACCESSION_NUMBER"]]
                      if any(k in o["RPTOWNER_RELATIONSHIP"] for k in ("Director", "Officer"))]
                try:
                    val = float(r["TRANS_SHARES"]) * float(r["TRANS_PRICEPERSHARE"])
                except ValueError:
                    val = None
                    c["p_no_value"] += 1
                fd, td = d(s["FILING_DATE"]), d(r["TRANS_DATE"])
                if fd is None:
                    c["p_no_filing_date"] += 1
                sym = s["ISSUERTRADINGSYMBOL"].strip().upper()
                if not sym or sym in ("NONE", "N/A", "NA"):
                    c["p_no_symbol"] += 1
                rows.append({"acc": r["ACCESSION_NUMBER"], "filed": fd.isoformat() if fd else "", "trans": td.isoformat() if td else "",
                             "issuer_cik": s["ISSUERCIK"], "symbol": sym, "owner_cik": min(o["RPTOWNERCIK"] for o in od) if od else "",
                             "role": "|".join(sorted({o["RPTOWNER_RELATIONSHIP"] for o in owners[r["ACCESSION_NUMBER"]]})),
                             "officer_director": int(bool(od)), "value": "" if val is None else round(val, 2),
                             "title": r["SECURITY_TITLE"][:60]})
    finally:
        path.unlink(missing_ok=True)
    return rows, c


def clusters(rows: list[dict]) -> list[dict]:
    """I1/I2 signal dates: the filing that completes >= 2 distinct officer/director buyers (each purchase >= $10k) in one
    issuer within 30 days of transaction dates. Counting only; no prices."""
    q = [r for r in rows if r["officer_director"] and r["value"] != "" and float(r["value"]) >= MIN_VALUE and r["filed"] and r["trans"]]
    by = defaultdict(list)
    for r in q:
        by[r["issuer_cik"]].append(r)
    events = []
    for cik, rs in by.items():
        rs.sort(key=lambda r: (r["filed"], r["trans"]))
        last_event = None
        for i, r in enumerate(rs):
            t = date.fromisoformat(r["trans"])
            buyers = {x["owner_cik"] for x in rs[: i + 1] if abs((date.fromisoformat(x["trans"]) - t).days) <= CLUSTER_DAYS}
            if len(buyers) >= 2 and (last_event is None or (date.fromisoformat(r["filed"]) - last_event).days > CLUSTER_DAYS):
                last_event = date.fromisoformat(r["filed"])
                events.append({"issuer_cik": cik, "symbol": r["symbol"], "filed": r["filed"], "buyers": len(buyers)})
    return events


def insider() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    ua, rows, per_q = user_agent(), [], {}
    with tempfile.TemporaryDirectory() as tmp:
        for q in QUARTERS:
            r, c = quarter(q, ua, Path(tmp))
            rows += r
            per_q[q] = dict(c)
            print(q, c["filings"], c["p_rows"], flush=True)
            time.sleep(2)
    with gzip.open(OUT / "form4_purchases.csv.gz", "wt", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    by_year = defaultdict(Counter)
    lags = defaultdict(list)
    for r in rows:
        y = r["filed"][:4] or "none"
        by_year[y]["p_rows"] += 1
        if r["officer_director"]:
            by_year[y]["officer_director"] += 1
            if r["value"] != "" and float(r["value"]) >= MIN_VALUE:
                by_year[y]["od_ge_10k"] += 1
        if r["filed"] and r["trans"]:
            lags[y].append((date.fromisoformat(r["filed"]) - date.fromisoformat(r["trans"])).days)
    ev = clusters(rows)
    ev_year = Counter(e["filed"][:4] for e in ev)
    out = {
        "source": "SEC Insider Transactions Data Sets, 2006q1..2025q4 (original Form 4 only for purchases)",
        "per_quarter": per_q,
        "by_filing_year": {y: {**by_year[y], "cluster_events": ev_year.get(y, 0),
                               "lag_days_median": statistics.median(lags[y]) if lags[y] else None,
                               "lag_gt_2bd_share": sum(v > 4 for v in lags[y]) / len(lags[y]) if lags[y] else None}
                           for y in sorted(by_year)},
        "cluster_events_total": len(ev),
        "cluster_symbols_distinct": len({e["symbol"] for e in ev}),
        "cluster_events_missing_symbol": sum(1 for e in ev if not e["symbol"]),
    }
    (OUT / "insider_counts.json").write_text(json.dumps(out, indent=1) + "\n")
    with gzip.open(OUT / "cluster_events.csv.gz", "wt", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["issuer_cik", "symbol", "filed", "buyers"])
        w.writeheader()
        w.writerows(ev)
    print(json.dumps({k: v for k, v in out.items() if k != "per_quarter"}, indent=1))
    return 0


if __name__ == "__main__":
    if sys.argv[1:] == ["insider"]:
        raise SystemExit(insider())
    raise SystemExit(__doc__)
