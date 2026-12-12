"""DRIP-OCP-DISCOUNT-v1 stage 0a, step 1: EDGAR full-text search hits (metadata only; owner-approved 2026-12-10).

No prices are read. Hits are cached under data/research/drip_ocp_v1/edgar_raw/fts/ (gitignored).
"""
from __future__ import annotations

import json
import sys
import urllib.parse
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts/research"))
from oddlot_stage0a_count import _get  # noqa: E402
from src.desk.sec_events import user_agent  # noqa: E402

FTS = "https://efts.sec.gov/LATEST/search-index"
RAW = ROOT / "data/research/drip_ocp_v1/edgar_raw"
START, END = "2010-01-01", "2026-06-30"
PROSP = "S-3D,S-3DPOS,S-3,S-3ASR,POS AM,424B2,424B3,424B5"
QUERIES = [
    '"optional cash" discount "dividend reinvestment"',
    '"voluntary cash" discount "dividend reinvestment"',
    '"additional cash" discount "direct stock purchase"',
    '"optional cash" discount "direct stock purchase"',
    '"optional cash" "97% of"',
    '"optional cash" "95% of"',
    '"optional cash" "98% of"',
]
FORMS = [PROSP, "8-K"]


def hits(ua: str) -> list[dict]:
    out = []
    for qi, q in enumerate(QUERIES):
        for fi, forms in enumerate(FORMS):
            frm = 0
            while True:
                p = {"q": q, "forms": forms, "dateRange": "custom", "startdt": START, "enddt": END, "from": frm}
                d = json.loads(_get(FTS + "?" + urllib.parse.urlencode(p), ua, RAW / "fts" / f"q{qi}_f{fi}_{frm:05d}.json"))
                page = d["hits"]["hits"]
                for h in page:
                    out.append({"q": qi, "id": h["_id"], **h["_source"]})
                frm += len(page)
                if not page or frm >= d["hits"]["total"]["value"]:
                    break
    return out


if __name__ == "__main__":
    ua = user_agent()
    hs = hits(ua)
    (RAW / "hits_all.json").write_text(json.dumps(hs))
    adsh = {h["adsh"] for h in hs}
    ciks = Counter(h["ciks"][0] for h in hs)
    sics = Counter((h.get("sics") or [""])[0] for h in {h["adsh"]: h for h in hs}.values())
    print("hits", len(hs), "filings", len(adsh), "issuers", len(ciks))
    print("top sic", sics.most_common(15))
