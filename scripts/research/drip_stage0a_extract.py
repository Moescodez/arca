"""DRIP-OCP-DISCOUNT-v1 stage 0a, step 2: fetch the hit documents and extract discount-term snippets (no prices).

Snippets are taken around mentions of a discount near optional/voluntary/additional cash wording. Any dollar amount
with cents near sale/closing/market price wording is masked before it is stored, so no price is read or kept.
Raw documents are cached under data/research/drip_ocp_v1/edgar_raw/docs/ (gitignored).
"""
from __future__ import annotations

import json
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts/research"))
from oddlot_stage0a_count import _get, text_of  # noqa: E402
from src.desk.sec_events import user_agent  # noqa: E402

RAW = ROOT / "data/research/drip_ocp_v1/edgar_raw"
CASH = re.compile(r"optional cash|voluntary cash|additional cash|cash investment|cash purchase", re.I)
DISC = re.compile(r"discount|9[0-9](?:\.\d+)?% of", re.I)
PRICE_CTX = re.compile(r"(sale price|closing price|last reported|market price|high and low|trading price)[^.]{0,120}?\$\s?\d[\d,]*\.\d{2}", re.I)
MONEY_CENTS = re.compile(r"\$\s?\d[\d,]*\.\d{2,}")


def mask(s: str) -> str:
    return PRICE_CTX.sub(lambda m: MONEY_CENTS.sub("$[MASKED]", m.group(0)), s)


def snippets(t: str, width: int = 350, cap: int = 12) -> list[str]:
    out, last = [], -10_000
    for m in DISC.finditer(t):
        if m.start() - last < width:
            continue
        w = t[max(0, m.start() - width): m.end() + width]
        if CASH.search(w):
            out.append(mask(w))
            last = m.start()
            if len(out) >= cap:
                break
    return out


def main() -> None:
    ua = user_agent()
    hs = json.loads((RAW / "hits_all.json").read_text())
    docs = {}
    for h in hs:
        docs[(h["adsh"], h["id"].split(":", 1)[1])] = h
    out, failed = defaultdict(list), []
    for i, ((adsh, fn), h) in enumerate(sorted(docs.items(), key=lambda kv: kv[1]["file_date"])):
        cik = str(int(h["ciks"][0]))
        folder = adsh.replace("-", "")
        url = f"https://www.sec.gov/Archives/edgar/data/{cik}/{folder}/{fn}"
        try:
            body = _get(url, ua, RAW / "docs" / folder / fn)
        except Exception:
            failed.append(url)
            continue
        sn = snippets(text_of(body, limit=1_500_000))
        if sn:
            out[h["ciks"][0]].append({"adsh": adsh, "file": fn, "form": h["form"], "filed": h["file_date"],
                                      "name": (h.get("display_names") or [""])[0], "sic": (h.get("sics") or [""])[0],
                                      "snippets": sn})
        if i % 200 == 0:
            print(i, len(docs), flush=True)
    (RAW / "snippets_by_cik.json").write_text(json.dumps(out))
    (RAW / "fetch_failed.json").write_text(json.dumps(failed))
    print("docs", len(docs), "issuers_with_snippets", len(out), "failed", len(failed))


if __name__ == "__main__":
    main()
