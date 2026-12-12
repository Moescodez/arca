#!/usr/bin/env python3
"""Vendor reconciliation: Databento GLBX.MDP3 ohlcv-1m against Massive for MGCJ5 and MGCM5, 2025-03-17..04-30 sessions.

Both sides are already-used development dates. The comparison is per contract and per minute (bar start, UTC):
presence, open/high/low/close exactness and volume. No strategy, statistic or chart is computed. Writes
reports/futures/claude_research/gold_mgc_hist_v1/reconciliation.json and records a research decision.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from src.backtest.gold import hist_specs as hs, registry_events as events  # noqa: E402

DB = ROOT / "data/futures/gold_mgc_hist_v1/raw/reconciliation"
MS = ROOT / "data/futures/gold_mgc_v1/raw"
OUT = ROOT / "reports/futures/claude_research/gold_mgc_hist_v1/reconciliation.json"
NAME = "GOLD-MGC-HIST-RECONCILIATION-v1"


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def massive(contract: str, lo: int, hi: int) -> pd.DataFrame:
    rows = []
    for p in sorted((MS / contract).glob("page_*.json.gz")):
        with gzip.open(p, "rt") as h:
            rows += json.load(h).get("results") or []
    f = pd.DataFrame(rows)
    f = f[(f.window_start >= lo) & (f.window_start < hi)].drop_duplicates("window_start")
    return f.assign(ts=f.window_start.astype("int64"))[["ts", "open", "high", "low", "close", "volume", "session_end_date"]]


def main() -> int:
    events.require("research_decision", hs.NAME)
    a, b = hs.PARTITIONS["reconciliation"]
    hs.assert_request_allowed(a, b, "reconciliation")
    src = DB / "ohlcv-1m_2025-03-17_2025-04-30.csv"
    d = pd.read_csv(src)
    d["ts"] = pd.to_datetime(d.ts_event, utc=True).astype("int64")
    lo, hi = int(d.ts.min()), int(d.ts.max()) + 60_000_000_000
    defs = pd.read_csv(DB / "definition_2025-03-17_2025-04-30.csv")
    spec = defs.drop_duplicates("raw_symbol").set_index("raw_symbol")[["min_price_increment", "contract_multiplier", "expiration", "instrument_class"]]
    out = {"name": NAME, "window_sessions": [a, b], "databento_file_sha256": sha(src), "definitions": spec.astype(str).to_dict("index"), "contracts": {}}
    for c in hs.RECONCILIATION_CONTRACTS:
        x = d[d.symbol == c].set_index("ts")[["open", "high", "low", "close", "volume"]]
        y = massive(c, lo, hi).set_index("ts")
        both = x.index.intersection(y.index)
        only_db, only_ms = x.index.difference(y.index), y.index.difference(x.index)
        r = {"databento_minutes": int(len(x)), "massive_minutes": int(len(y)), "matched": int(len(both)),
             "only_databento": int(len(only_db)), "only_massive": int(len(only_ms))}
        for col in ("open", "high", "low", "close"):
            diff = (x.loc[both, col].astype(float) - y.loc[both, col].astype(float)).abs()
            r[col] = {"exact": int((diff < 1e-9).sum()), "max_abs_diff": float(diff.max()) if len(diff) else 0.0,
                      "ticks_off": {str(int(round(k / 0.1))): int(v) for k, v in diff[diff >= 1e-9].round(1).value_counts().items()}}
        vd = (x.loc[both, "volume"].astype(float) - y.loc[both, "volume"].astype(float))
        r["volume"] = {"exact": int((vd == 0).sum()), "databento_total": float(x.loc[both, "volume"].sum()), "massive_total": float(y.loc[both, "volume"].sum()),
                       "median_ratio": float((x.loc[both, "volume"].astype(float) / y.loc[both, "volume"].astype(float)).median()) if len(both) else None}
        r["only_massive_volume_share"] = float(y.loc[only_ms, "volume"].sum() / y.volume.sum()) if len(y) else None
        r["only_databento_volume_share"] = float(x.loc[only_db, "volume"].sum() / x.volume.sum()) if len(x) else None
        r["only_massive_examples_utc"] = [pd.Timestamp(t, tz="UTC").isoformat() for t in list(only_ms[:5])]
        r["only_databento_examples_utc"] = [pd.Timestamp(t, tz="UTC").isoformat() for t in list(only_db[:5])]
        out["contracts"][c] = r
        print(f"{c}: DB {r['databento_minutes']}, Massive {r['massive_minutes']}, matched {r['matched']}, only DB {r['only_databento']}, only Massive {r['only_massive']}; "
              f"exact O/H/L/C {r['open']['exact']}/{r['high']['exact']}/{r['low']['exact']}/{r['close']['exact']}, volume exact {r['volume']['exact']}")
    out["recorded_at"] = datetime.now(timezone.utc).isoformat()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, indent=2, default=str) + "\n")
    summary = {c: {k: v for k, v in r.items() if k in ("databento_minutes", "massive_minutes", "matched", "only_databento", "only_massive")} |
               {"exact_close": r["close"]["exact"], "exact_volume": r["volume"]["exact"]} for c, r in out["contracts"].items()}
    events.record("research_decision", NAME, {"instrument": "MGC", "plan": hs.NAME, "window": [a, b], "summary": summary,
                                              "reconciliation_sha256": sha(OUT), "databento_file_sha256": out["databento_file_sha256"],
                                              "note": "Already-used development dates; no strategy run"}, source="scripts/gold/reconcile_databento_massive.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
