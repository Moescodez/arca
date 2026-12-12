#!/usr/bin/env python3
"""Data alignment between the spot-gold sample (Massive C:XAUUSD) and admitted MGC futures minutes, on the same
sessions. A data-quality check only: no signal, trade or return is computed.

Spot and futures are different instruments, so the price difference (the basis) is expected. It reflects carry,
contract month and quote basis. This measures its level and stability, and whether minute-to-minute moves agree.

    .venv/bin/python scripts/datasets/compare_xau_mgc.py

Inputs (read-only):
- data/historical/massive_fx/XAUUSD/raw/*.json, with receipts;
- the admitted MGC snapshot of GOLD-MGC-ADMISSION-FULL-SESSION-v3, hash-checked against the registry first.
Standard library only.
"""
from __future__ import annotations

import csv
import gzip
import hashlib
import json
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
XAU = ROOT / "data/historical/massive_fx/XAUUSD"
ADMISSION = "GOLD-MGC-ADMISSION-FULL-SESSION-v3"


def pct(xs: list[float], q: float) -> float:
    xs = sorted(xs)
    return xs[min(len(xs) - 1, max(0, round(q * (len(xs) - 1))))]


def main() -> int:
    from src.research.experiment_registry import read_registry
    adm = next(r for r in read_registry() if r.get("event_type") == "dataset_admission" and r.get("name") == ADMISSION)
    snap = ROOT / adm["payload"]["snapshot"]
    digest = hashlib.sha256(snap.read_bytes()).hexdigest()
    if digest != adm["payload"]["snapshot_sha256"]:
        raise SystemExit("refused: the MGC snapshot does not match its admission hash")
    xau = {}
    for rec_path in sorted((XAU / "raw").glob("*.receipt.json")):
        rec = json.loads(rec_path.read_text())
        raw = (XAU / "raw" / f"{rec['key']}.json").read_bytes()
        if hashlib.sha256(raw).hexdigest() != rec["sha256"]:
            raise SystemExit(f"refused: {rec['key']} does not match its receipt")
        xau[rec["key"].split("_", 1)[1]] = {r["t"]: r["c"] for r in json.loads(raw).get("results") or []}
    mgc = {s: {} for s in xau}
    with gzip.open(snap, "rt") as f:
        for row in csv.DictReader(f):
            if row["session"] in mgc:
                mgc[row["session"]][int(row["ts_ns"]) // 1_000_000] = (float(row["close"]), row["contract"])
    per, all_basis, skipped = {}, [], {}
    for s in sorted(xau):
        if not xau[s] or not mgc[s]:
            skipped[s] = ("no spot bars (provider-empty day)" if not xau[s] else
                          "no admitted MGC session here (2026 dates are MGC's spent validation partition, not read for this check)")
            continue
        common = sorted(set(xau[s]) & set(mgc[s]))
        basis = [mgc[s][t][0] - xau[s][t] for t in common]
        pairs = [(t0, t1) for t0, t1 in zip(common, common[1:]) if t1 - t0 == 60_000]
        rx = [xau[s][b] - xau[s][a] for a, b in pairs]
        rm = [mgc[s][b][0] - mgc[s][a][0] for a, b in pairs]
        corr = statistics.correlation(rx, rm) if len(pairs) > 2 and statistics.pstdev(rx) and statistics.pstdev(rm) else None
        med = statistics.median(basis) if basis else None
        per[s] = {"xau_minutes": len(xau[s]), "mgc_minutes": len(mgc[s]), "matched": len(common),
                  "mgc_contract": sorted({c for _, c in mgc[s].values()}),
                  "basis_usd_median": round(med, 2) if basis else None,
                  "basis_usd_p05_p95": [round(pct(basis, .05), 2), round(pct(basis, .95), 2)] if basis else None,
                  "basis_pct_of_price": round(100 * med / statistics.median(xau[s].values()), 3) if basis else None,
                  "minutes_basis_off_median_over_5usd": sum(abs(b - med) > 5 for b in basis) if basis else None,
                  "one_minute_change_correlation": round(corr, 4) if corr is not None else None}
        all_basis += basis
    meds = [v["basis_usd_median"] for v in per.values() if v["basis_usd_median"] is not None]
    pcts = [v["basis_pct_of_price"] for v in per.values() if v["basis_pct_of_price"] is not None]
    cors = [v["one_minute_change_correlation"] for v in per.values() if v["one_minute_change_correlation"] is not None]
    summary = {"sessions_compared": len(per), "sessions_skipped": len(skipped), "matched_minutes": sum(v["matched"] for v in per.values()),
               "basis_usd_session_median_range": [min(meds), max(meds)] if meds else None,
               "basis_pct_session_median_p05_p50_p95": [pct(pcts, .05), pct(pcts, .5), pct(pcts, .95)] if pcts else None,
               "one_minute_correlation_p05_p50_p95": [pct(cors, .05), pct(cors, .5), pct(cors, .95)] if cors else None,
               "sessions_correlation_below_0_5": sum(c < 0.5 for c in cors)}
    result = {"schema": "arca_xau_mgc_alignment_v1", "computed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "mgc_admission": ADMISSION, "mgc_snapshot_sha256": digest, "summary": summary, "skipped": skipped, "sessions": per,
              "note": ("Spot XAUUSD (quote-based) against front-month MGC futures (trades). The basis is expected: carry "
                       "to delivery, contract month and quote basis. These figures describe data alignment only; never "
                       "substitute one instrument for the other")}
    (XAU / "COMPARISON_MGC.json").write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps({"summary": summary}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
