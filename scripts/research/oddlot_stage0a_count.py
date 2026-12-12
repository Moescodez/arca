"""ODDLOT-TENDER-v1 stage 0a: outcome-blind EDGAR metadata count (owner-approved 2026-12-10).

    .venv/bin/python scripts/research/oddlot_stage0a_count.py

It counts eligible issuer cash tenders with odd-lot priority whose original SC TO-I was filed 2018-05-01..2026-04-30,
and how many of them were later withdrawn or terminated. It reads EDGAR filings only (full-text search hits,
submissions metadata, and the text of the original offer documents and their SC TO-I/A amendments).

No prices are read: no bars are opened, and no offer price, proration factor or payout is extracted or stored. Only
boolean term flags and a termination flag per deal are saved. The User-Agent comes from .env and is never printed.

Raw filing text is cached under data/research/oddlot_tender_v1/edgar_raw/ (gitignored), so a rerun makes no new
requests. Outputs go to reports/research/oddlot_tender_v1/stage0a/.
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import re
import sys
import time
import urllib.parse
import subprocess
from datetime import date, timedelta
from html import unescape
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.desk.sec_events import user_agent  # noqa: E402

START, END = "2018-05-01", "2026-04-30"
RAW = ROOT / "data/research/oddlot_tender_v1/edgar_raw"
OUT = ROOT / "reports/research/oddlot_tender_v1/stage0a"
FTS = "https://efts.sec.gov/LATEST/search-index"
AMEND_DAYS = 200            # amendments of the same file number within this many days of the original
BREAKEVEN = 0.03 / (0.03 + 0.25)   # g 3%, L 25% (repaired spec, stage 0a)

TERMINATED = [re.compile(p, re.I) for p in (
    r"\b(?:has|have|had|hereby)\s+(?:terminated|withdrawn|withdrew)\s+(?:its|the|our)\s+(?:modified\s+dutch\s+auction\s+)?"
    r"(?:issuer\s+)?(?:tender\s+|cash\s+)?offer",
    r"\b(?:announc\w*|elected\s+to|decided\s+to|determined\s+to)\s+(?:the\s+)?(?:terminat\w*|withdraw\w*)\s+(?:of\s+)?(?:its|the|our)\s+"
    r"(?:modified\s+dutch\s+auction\s+)?(?:issuer\s+)?(?:tender\s+|cash\s+)?offer",
    r"\b(?:the\s+)?(?:tender\s+)?offer\s+(?:was|has\s+been)\s+(?:terminated|withdrawn)\b",
)]


def _get(url: str, ua: str, cache: Path | None = None) -> bytes:
    if cache and cache.exists():
        return cache.read_bytes()
    # curl, not urllib: through the sandbox proxy urllib's chunked reads broke on EDGAR full-text search pages.
    r = subprocess.run(["curl", "-s", "--fail", "--retry", "4", "--retry-delay", "2", "--max-time", "90",
                        "-A", ua, "-H", "Accept-Encoding: identity", url], capture_output=True, timeout=400)
    if r.returncode:
        raise RuntimeError(f"fetch failed ({r.returncode}): {url}")
    body = r.stdout
    time.sleep(0.15)                             # stays well under SEC's 10 requests a second
    if cache:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_bytes(body)
    return body


def text_of(body: bytes, limit: int = 200_000) -> str:
    t = body[:limit * 3].decode("utf-8", errors="ignore")
    t = re.sub(r"(?is)<(script|style).*?</\1>", " ", t)
    t = unescape(re.sub(r"<[^>]+>", " ", t))
    return re.sub(r"\s+", " ", t)[:limit]


def fts_hits(ua: str) -> list[dict]:
    hits, frm = [], 0
    while True:
        q = {"q": '"odd lot"', "forms": "SC TO-I", "dateRange": "custom", "startdt": START, "enddt": END, "from": frm}
        cache = RAW / "fts" / f"oddlot_{frm:05d}.json"
        d = json.loads(_get(FTS + "?" + urllib.parse.urlencode(q), ua, cache))
        page = d["hits"]["hits"]
        hits += page
        frm += len(page)
        if not page or frm >= d["hits"]["total"]["value"]:
            return hits


def _affirmed(pattern: str, text: str) -> bool:
    """True if some mention is not negated within the 80 characters before it ("is not subject to a financing condition")."""
    for m in re.finditer(pattern, text):
        before = text[max(0, m.start() - 80):m.start()]
        if not re.search(r"\b(?:not|no|nor|without)\b", before):
            return True
    return False


def classify(t: str) -> dict:
    head = t[:8000].lower()
    body = t.lower()
    return {
        "cash": bool(re.search(r"offer\s+to\s+purchase\s+for\s+cash|for\s+cash\b|purchase\s+for\s+cash", head)),
        "exchange_offer": bool(re.search(r"offer\s+to\s+exchange|exchange\s+offer|split-?off", head)),
        "common": bool(re.search(r"common\s+stock|common\s+shares|ordinary\s+shares|class\s+[ab]\s+common", head)),
        "non_common_class": bool(re.search(r"\b(?:notes|debentures|preferred\s+stock|warrants|convertible\s+senior)\b", head[:3000])),
        "listed": bool(re.search(r"nasdaq|new york stock exchange|nyse american|\bnyse\b", body[:120000])),
        "nav_priced": bool(re.search(r"net asset value|\bnav\b per|closed-end|interval fund|business development company",
                                     body[:60000])),
        "spac_trust": bool(re.search(r"trust account", body[:60000])),
        "dutch": bool(re.search(r"modified\s+dutch\s+auction|not\s+greater\s+than\s+\$[\d.]+\s+nor\s+less\s+than", body[:60000])),
        "financing_condition": _affirmed(r"financing\s+condition", body),
        "minimum_condition": _affirmed(r"minimum\s+(?:tender\s+)?condition", body),
        "odd_lot_text": bool(re.search(r"odd[\s-]+lot", body)),
    }


def submissions(cik: str, ua: str) -> list[dict]:
    base = f"https://data.sec.gov/submissions/CIK{int(cik):010d}.json"
    d = json.loads(_get(base, ua, RAW / "submissions" / f"{int(cik):010d}.json"))
    blocks = [d["filings"]["recent"]]
    for f in d["filings"].get("files", []):
        blocks.append(json.loads(_get("https://data.sec.gov/submissions/" + f["name"], ua, RAW / "submissions" / f["name"])))
    rows = []
    for b in blocks:
        for i, form in enumerate(b["form"]):
            rows.append({"form": form, "date": b["filingDate"][i], "acc": b["accessionNumber"][i],
                         "file_num": b.get("fileNumber", [""] * len(b["form"]))[i], "doc": b["primaryDocument"][i]})
    return rows


def clopper_pearson_upper(k: int, n: int, alpha: float = 0.05) -> float:
    """One-sided 95% upper bound by bisection on the binomial CDF (no SciPy needed)."""
    if n == 0:
        return 1.0
    if k >= n:
        return 1.0

    def cdf(p: float) -> float:
        return sum(math.comb(n, i) * p**i * (1 - p) ** (n - i) for i in range(k + 1))
    lo, hi = k / n, 1.0
    for _ in range(80):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if cdf(mid) > alpha else (lo, mid)
    return hi


def main() -> None:
    ua = user_agent()
    if not ua:
        raise SystemExit("refused: SEC_EDGAR_USER_AGENT is not set in .env")
    OUT.mkdir(parents=True, exist_ok=True)
    hits = fts_hits(ua)
    filings: dict[str, dict] = {}
    for h in hits:
        s = h["_source"]
        f = filings.setdefault(s["adsh"], {"adsh": s["adsh"], "form": s["form"], "cik": s["ciks"][0],
                                           "name": (s.get("display_names") or [""])[0], "sic": (s.get("sics") or [""])[0],
                                           "filed": s["file_date"], "file_num": (s.get("file_num") or [""])[0], "docs": []})
        f["docs"].append({"file": h["_id"].split(":", 1)[1], "type": s.get("file_type") or ""})
    originals = [f for f in filings.values() if f["form"] == "SC TO-I" and START <= f["filed"] <= END]

    rows, manifest, failed = [], {}, []

    def fetch(url: str, cache: Path) -> bytes | None:
        try:
            return _get(url, ua, cache)
        except RuntimeError:
            failed.append(url)               # listed in the result; a rerun retries it (nothing cached)
            return None
    for f in sorted(originals, key=lambda x: x["filed"]):
        cik_plain = str(int(f["cik"]))
        folder = f["adsh"].replace("-", "")
        flags_any: dict[str, bool] = dict.fromkeys(classify(""), False)
        for doc in f["docs"]:
            url = f"https://www.sec.gov/Archives/edgar/data/{cik_plain}/{folder}/{doc['file']}"
            body = fetch(url, RAW / "docs" / folder / doc["file"])
            if body is None:
                continue
            manifest[url] = hashlib.sha256(body).hexdigest()
            for k, v in classify(text_of(body)).items():
                flags_any[k] = flags_any.get(k, False) or v
        eligible = (flags_any["cash"] and not flags_any["exchange_offer"] and flags_any["common"]
                    and not flags_any["non_common_class"] and flags_any["listed"] and not flags_any["nav_priced"]
                    and not flags_any["spac_trust"] and flags_any["odd_lot_text"])
        rows.append({**{k: f[k] for k in ("adsh", "cik", "name", "sic", "filed", "file_num")}, **flags_any,
                     "docs_read": sum(1 for d in f["docs"] if (RAW / "docs" / folder / d["file"]).exists()),
                     "eligible_0a": eligible, "conditioned": flags_any["financing_condition"] or flags_any["minimum_condition"]})

    # Terminations: SC TO-I/A amendments of the same file number within AMEND_DAYS of an eligible original.
    for r in rows:
        r["amendments"], r["terminated"], r["termination_evidence"], r["amendment_fetch_failed"] = 0, False, "", False
        if not r["eligible_0a"]:
            continue
        until = (date.fromisoformat(r["filed"]) + timedelta(days=AMEND_DAYS)).isoformat()
        for a in submissions(r["cik"], ua):
            if a["form"] != "SC TO-I/A" or not (r["filed"] <= a["date"] <= until):
                continue
            if r["file_num"] and a["file_num"] and a["file_num"] != r["file_num"]:
                continue
            r["amendments"] += 1
            folder = a["acc"].replace("-", "")
            url = f"https://www.sec.gov/Archives/edgar/data/{int(r['cik'])}/{folder}/{a['doc']}"
            body = fetch(url, RAW / "docs" / folder / a["doc"])
            if body is None:
                r["amendment_fetch_failed"] = True
                continue
            manifest[url] = hashlib.sha256(body).hexdigest()
            t = text_of(body, 400_000)
            for pat in TERMINATED:
                m = pat.search(t)
                if m:
                    r["terminated"], r["termination_evidence"] = True, f"{a['acc']} {a['date']}: {m.group(0)[:120]}"
                    break

    eligible = [r for r in rows if r["eligible_0a"]]
    unconditioned = [r for r in eligible if not r["conditioned"]]
    k, n = sum(r["terminated"] for r in eligible), len(eligible)
    ku, nu = sum(r["terminated"] for r in unconditioned), len(unconditioned)
    by_year: dict[str, int] = {}
    for r in eligible:
        by_year[r["filed"][:4]] = by_year.get(r["filed"][:4], 0) + 1
    result = {
        "study": "ODDLOT-TENDER-v1", "stage": "0a", "sleeve": "A", "window_original_filed": [START, END],
        "prices_read": False, "approval": "Owner 2026-12-10: 'Approved: ODDLOT-TENDER-v1 stage 0a - an outcome-blind EDGAR "
        "metadata count of eligible issuer cash tenders with odd-lot priority (2018-05..2026-04) and of their withdrawals or "
        "terminations, no prices read.'",
        "fts_documents": len(hits), "fts_filings": len(filings), "original_sc_to_i_with_odd_lot_text": len(originals),
        "eligible_0a": n, "eligible_0a_by_year": dict(sorted(by_year.items())),
        "eligible_0a_without_financing_or_minimum_condition": nu,
        "dutch_auction": sum(r["dutch"] for r in eligible),
        "fetch_failures": failed,
        "terminated_or_withdrawn": {"eligible": [k, n], "unconditioned": [ku, nu]},
        "termination_rate_upper95": {"eligible": round(clopper_pearson_upper(k, n), 4),
                                     "unconditioned": round(clopper_pearson_upper(ku, nu), 4)},
        "breakeven_termination_rate_assumed": round(BREAKEVEN, 4),
        "notes": [
            "Eligibility uses keyword flags on the original filing's documents; the blind CSV coding before freeze is "
            "authoritative and may move deals in or out.",
            "Termination is keyword-based on SC TO-I/A text of the same file number within 200 days; every flagged deal is "
            "listed for review. Unflagged terminations reported outside an SC TO-I/A (8-K only) would be missed.",
            "Stage 0b (price filter at session s) is not run: it needs prices and a separate approval.",
        ],
    }
    (OUT / "STAGE0A_RESULT.json").write_text(json.dumps(result, indent=2) + "\n")
    (OUT / "fetch_manifest.json").write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n")
    with (OUT / "offers_0a.csv").open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    for p in ("STAGE0A_RESULT.json", "offers_0a.csv", "fetch_manifest.json"):
        print(p, hashlib.sha256((OUT / p).read_bytes()).hexdigest())
    print(json.dumps({k: result[k] for k in result if k not in ("approval", "notes")}, indent=2))


if __name__ == "__main__":
    main()
