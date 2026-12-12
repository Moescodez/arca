"""ODDLOT-TENDER-v1: blind coding of the ORIGINAL offer terms for the stage-0a eligible offers (owner-approved 2026-12-10).

    .venv/bin/python scripts/research/oddlot_blind_terms.py

The inputs are the cached documents of each ORIGINAL SC TO-I accession only (the stage-0a cache, from EDGAR full-text
search hits) and the cached EDGAR submissions metadata, for the acceptance time. If an offer's cached documents lack
the Offer to Purchase, the original filing's own index is fetched, never an amendment. It opens no SC TO-I/A
document and no market price.

The coded fields are offer terms only:
- ticker and exchange as stated in the offer;
- fixed or Dutch auction, floor and cap price;
- the original expiration date;
- the odd-lot date rule;
- the conditions.

Fields a pattern cannot read are left blank and listed; OVERRIDES fills them by hand from the same original documents,
with the quoted source.

Output: docs/research/oddlot_tender_v1/BLIND_TERMS_v1.csv and its .sha256, committed before any price or amendment term
is opened.
"""
from __future__ import annotations

import csv
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/research"))
sys.path.insert(0, str(ROOT))

import oddlot_stage0a_count as S0  # noqa: E402

OFFERS = ROOT / "reports/research/oddlot_tender_v1/stage0a/offers_0a.csv"
OUT = ROOT / "docs/research/oddlot_tender_v1/BLIND_TERMS_v2.csv"   # v1 (f3ecee1d…) kept unchanged: its case-insensitive ticker
# pattern coded the word "symbol" as ticker SYMBO for 6 offers (found by the stage-0b quote, 2026-12-10, before any price was read)
ET = ZoneInfo("America/New_York")
MONTH = r"(?:January|February|March|April|May|June|July|August|September|October|November|December)"
DATE = rf"({MONTH}\.?\s+\d{{1,2}}\s*,\s*\d{{4}})"
MONEY = r"(?:U\.?S\.?\s?)?\$\s?(\d{1,4}(?:,\d{3})*(?:\.\d{1,4})?)"
EXCH = (r"(New York Stock Exchange|NYSE American|NYSE MKT|NYSE Amex|NYSE|Nasdaq Global Select Market|Nasdaq Global Market|"
        r"Nasdaq Capital Market|NASDAQ Global Select Market|NASDAQ Global Market|NASDAQ Capital Market|Nasdaq Stock Market|"
        r"NASDAQ Stock Market|Nasdaq|NASDAQ|OTCQX|OTCQB|OTC Markets|OTC Pink|OTC Bulletin Board|Toronto Stock Exchange|TSX)")

# Hand-coded from the same original documents only: {adsh: {field: (value, "quoted source")}}.
OVERRIDES: dict[str, dict[str, tuple[str, str]]] = {
    "0001193125-20-236251": {"offer_type": ("fixed_tiered", "Purchase Price of - $1.80 per share if up to 6,000,000 shares are "
                                            "tendered, or $1.96 per share if more than 6,000,000"),
                             "floor_price": ("1.80", "the lower tier; the tier paid depends on the total tendered, unknown at entry")},
    "0001104659-24-097910": {"offer_type": ("fixed", "At HK$9.11 per Class A Ordinary Share (Equivalent of US$3.50 per American "
                                                     "Depositary Share)"),
                             "floor_price": ("3.50", "US$3.50 per American Depositary Share")},
}


def _date(s: str) -> str:
    return datetime.strptime(re.sub(r"\s*,\s*", ", ", re.sub(r"\.", "", s)).strip(), "%B %d, %Y").date().isoformat()


def _num(s: str) -> str:
    return s.replace(",", "")


def offer_text(folder: Path) -> str:
    """The original filing's Offer to Purchase if identifiable, else all cached original documents joined."""
    texts = [(p.name, S0.text_of(p.read_bytes(), 600_000)) for p in sorted(folder.glob("*"))]
    otp = [t for _, t in texts if re.search(r"offer\s+to\s+purchase", t[:6000], re.I)]
    return max(otp, key=len) if otp else " ".join(t for _, t in texts)


def code(t: str) -> dict[str, str]:
    head = t[:20000]
    out = {"offer_type": "", "floor_price": "", "cap_price": "", "expiration_original": "", "ticker": "", "exchange": "",
           "odd_lot_date_rule": "", "financing_condition": "", "minimum_condition": "", "sought": ""}
    m = (re.search(rf"not\s+(?:greater|more)\s+than\s+{MONEY}\s+(?:per\s+share\s+)?(?:nor|or|and\s+not)\s+less\s+than\s+{MONEY}", head, re.I)
         or None)
    if m:
        out.update(offer_type="dutch", cap_price=_num(m.group(1)), floor_price=_num(m.group(2)))
    else:
        m = re.search(rf"not\s+less\s+than\s+{MONEY}\s+(?:per\s+share\s+)?(?:nor|and\s+not|or)\s+(?:greater|more)\s+than\s+{MONEY}", head, re.I)
        if m:
            out.update(offer_type="dutch", floor_price=_num(m.group(1)), cap_price=_num(m.group(2)))
        else:
            m = re.search(rf"(?:price|range)\s+of\s+{MONEY}\s+(?:to|and)\s+{MONEY}\s+per\s+share", head, re.I)
            if m and re.search(r"dutch", head, re.I):
                out.update(offer_type="dutch", floor_price=_num(m.group(1)), cap_price=_num(m.group(2)))
            else:
                m = (re.search(rf"(?:purchase\s+)?price\s+of\s+{MONEY}\s+per\s+(?:share|Share|ordinary|common|American\s+Depositary)", head, re.I)
                     or re.search(rf"(?:at|for)\s+{MONEY}\s+per\s+(?:share|Share)", head, re.I))
                if m:
                    out.update(offer_type="fixed", floor_price=_num(m.group(1)))
    m = (re.search(rf"(?:offer|it)\s+will\s+expire\w*\s+at\s+.{{0,160}}?{DATE}", head, re.I)
         or re.search(rf"expire\w*\s+at\s+.{{0,160}}?{DATE}", head, re.I) or re.search(rf"expir\w*.{{0,200}}?{DATE}", head, re.I))
    if m:
        out["expiration_original"] = _date(m.group(1))
    m = re.search(rf"(?:listed|traded|quoted)\s+(?:and\s+traded\s+)?on\s+(?:the\s+)?{EXCH}[^.]{{0,120}}?(?:symbol|ticker)s?\s+"
                  r"[“\"'‘]?((?-i:[A-Z]{1,5}(?:\.[A-Z])?))[”\"'’]?", t, re.I)
    if not m:
        m = re.search(rf"{EXCH}.{{0,200}}?under\s+(?:the\s+)?(?:trading\s+|ticker\s+)?symbols?\s+[“\"'‘]?\s*((?-i:[A-Z]{{1,5}}(?:\.[A-Z])?))[.\s]*[”\"'’]?", t)
    if m:
        out.update(exchange=m.group(1), ticker=m.group(2).upper())
    ol = re.search(r"odd[\s-]+lots?.{0,1500}", t, re.I | re.S)
    if ol:
        seg = ol.group(0)
        d = re.search(rf"(?:as\s+of|at)\s+the\s+close\s+of\s+business\s+on\s+{DATE}", seg, re.I) or re.search(rf"record\s+date[^.]{{0,60}}?{DATE}", seg, re.I)
        if d:
            out["odd_lot_date_rule"] = "date:" + _date(d.group(1))
        elif re.search(r"expiration\s+(?:date|time)|date\s+of\s+(?:tender|purchase)", seg, re.I):
            out["odd_lot_date_rule"] = "holder_at_tender_or_expiration"
        else:
            out["odd_lot_date_rule"] = "unspecified"
    out["us_exchange_stated"] = str(bool(re.search(r"(?:listed|traded)\s+on\s+(?:the\s+)?(?:New York Stock Exchange|NYSE|Nasdaq|NASDAQ)", t)))
    out["security"] = "ADS" if re.search(r"american\s+depositary\s+shares?", head[:3000], re.I) else "share"
    low = t.lower()
    out["financing_condition"] = str(S0._affirmed(r"financing\s+condition", low))
    out["minimum_condition"] = str(S0._affirmed(r"minimum\s+(?:tender\s+)?condition", low))
    m = re.search(rf"up\s+to\s+(?:{MONEY}(?:\s+(million|billion))?|([\d,]+)\s+(?:shares|of\s+its))", head, re.I)
    if m:
        out["sought"] = (f"${_num(m.group(1))}{(' ' + m.group(2)) if m.group(2) else ''}" if m.group(1) else f"{_num(m.group(3))} shares")
    return out


def acceptance(cik: str, adsh: str) -> str:
    sub = S0.RAW / "submissions"
    blocks = []
    main = sub / f"{int(cik):010d}.json"
    if main.exists():
        d = json.loads(main.read_text())
        blocks.append(d["filings"]["recent"])
        blocks += [json.loads((sub / f["name"]).read_text()) for f in d["filings"].get("files", []) if (sub / f["name"]).exists()]
    for b in blocks:
        if adsh in b["accessionNumber"]:
            return b["acceptanceDateTime"][b["accessionNumber"].index(adsh)]
    return ""


def main() -> None:
    offers = [r for r in csv.DictReader(OFFERS.open()) if r["eligible_0a"] == "True"]
    rows, unresolved = [], []
    for r in offers:
        folder = S0.RAW / "docs" / r["adsh"].replace("-", "")
        c = code(offer_text(folder))
        for field, (value, _src) in OVERRIDES.get(r["adsh"], {}).items():
            c[field] = value
        acc = acceptance(r["cik"], r["adsh"])
        acc_et = (datetime.fromisoformat(acc.replace("Z", "+00:00")).astimezone(ET).isoformat() if acc else "")
        row = {"adsh": r["adsh"], "cik": r["cik"], "company": r["name"].split("  (")[0], "original_filed": r["filed"],
               "acceptance_utc": acc, "acceptance_et": acc_et, **c}
        missing = [k for k in ("offer_type", "floor_price", "expiration_original", "ticker", "acceptance_utc") if not row[k]]
        row["unresolved"] = ";".join(missing)
        if missing:
            unresolved.append((r["adsh"], row["company"], missing))
        rows.append(row)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    digest = hashlib.sha256(OUT.read_bytes()).hexdigest()
    OUT.with_suffix(".sha256").write_text(f"{digest}  {OUT.name}\n")
    print(f"{len(rows)} offers coded; {len(unresolved)} with blank fields; sha256 {digest}")
    for u in unresolved:
        print("UNRESOLVED", *u)
    print("coded_at", datetime.now(timezone.utc).isoformat())


if __name__ == "__main__":
    main()
