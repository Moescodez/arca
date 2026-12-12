#!/usr/bin/env python3
"""LEVEL-DEPLETION v3 decision packet item 8: verify the NQ 2010-06-07..2018-12-31 quote against the EXACT roll candidates the
admission uses (prospective collector `_select_contract`, front two quarterlies by expiry, prior-session volume decides),
and confirm every symbol resolves on Databento. METADATA ONLY (metadata.get_cost, symbology.resolve); nothing purchased.
Writes docs/research/level_depletion/v3/NQ_QUOTE_VERIFIED.json. The key is read from .env and never printed."""
from __future__ import annotations

import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts/research"))
import requests  # noqa: E402
from c1_hist_databento import BASE, DATASET, get_cost, key  # noqa: E402
from src.research.prospective_futures_collector import _select_contract  # noqa: E402

START, END = date(2010, 6, 7), date(2018, 12, 31)


def main():
    k = key()
    need: dict[int, set[str]] = {}
    d = START - timedelta(days=45)                         # warm-up and prior-session volume need the weeks before
    while d <= END:
        if d.weekday() < 5:
            need.setdefault(d.year, set()).update(_select_contract("NQ", d))
        d += timedelta(days=1)
    rows, unresolved = [], {}
    for y, syms in sorted(need.items()):
        s = max(date(y, 1, 1), date(2010, 6, 6)).isoformat()        # GLBX.MDP3 starts 2010-06-06
        e = min(date(y + 1, 1, 1), END + timedelta(days=1)).isoformat()
        syms = sorted(syms)
        r = requests.post(f"{BASE}/symbology.resolve", auth=(k, ""), timeout=60,
                          data={"dataset": DATASET, "symbols": ",".join(syms), "stype_in": "raw_symbol", "stype_out": "instrument_id",
                                "start_date": s, "end_date": e})
        res = r.json() if r.status_code == 200 else {"error": r.status_code}
        missing = res.get("not_found") or [] if isinstance(res, dict) else []
        if missing:
            unresolved[y] = missing
        for schema in ("ohlcv-1m", "definition"):
            rows.append({"year": y, "start": s, "end": e, "symbols": syms, "schema": schema, "usd": round(get_cost(k, syms, schema, s, e), 6)})
    total = round(sum(r["usd"] for r in rows), 4)
    out = {"queried_at": datetime.now(timezone.utc).isoformat(), "dataset": DATASET, "window": ["2010-06-06", str(END)],
           "rule": "symbols = every NQ contract that _select_contract returns on any weekday in the window (front two by expiry)",
           "rows": rows, "unresolved_symbols": unresolved, "total_usd": total}
    p = ROOT / "docs/research/level_depletion/v3/NQ_QUOTE_VERIFIED.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(out, indent=1))
    print(json.dumps({"total_usd": total, "unresolved": unresolved, "per_year": [(r["year"], len(r["symbols"]), r["usd"]) for r in rows if r["schema"] == "ohlcv-1m"],
                      "symbols_2018": next(r["symbols"] for r in rows if r["year"] == 2018)}, indent=0))


if __name__ == "__main__":
    main()
