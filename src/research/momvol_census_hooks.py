"""Workflow hooks for MOMVOL-CENSUS-v1 (edge-discovery family A, S1-S2; owner approval R-2, 2026-11-20).

- selftest(rows): the MCST record of arca_momvol_census_selftest_v1.pine (Pine core = Python twin on synthetic bars).
- census(rows): the 237 MC| aggregate records of arca_momvol_census_es5_discovery_v1.pine -> statistics and the verdict under
  the decision rule fixed in docs/research/momentum_volume/CENSUS_SPEC_v1.json before any record existed.
"""
from __future__ import annotations

import json
from pathlib import Path

from src.research import momvol_census as C

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "reports/research/momvol_census_v1"
BASE = {"reference_signals": None, "matched_sessions": None, "exact": 0, "missing": [], "extra": [], "causal_problems": []}
EXPECTED_RECORDS = len(C.KEYS) + 8 + 1
ALPHA = 0.05


def _write(name: str, out: dict) -> dict:
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / name).write_text(json.dumps(out, indent=1, default=str))
    return out


def _entries(rows: list[dict], prefix: str) -> list[str]:
    return [r.get("Signal", "") for r in rows if r.get("Type", "").lower().startswith("entry") and r.get("Signal", "").startswith(prefix)]


def selftest(rows: list[dict]) -> dict:
    recs = _entries(rows, "MCST|")
    if len(recs) != 1:
        return _write("SELFTEST_v1.json", {**BASE, "verdict": "SELFTEST_MISSING", "note": f"{len(recs)} self-test records (expected 1)"})
    kv = dict(x.split("=", 1) for x in recs[0].split("|")[1:] if "=" in x)
    ok = kv.get("R") == "PASS" and kv.get("F") == "0" and kv.get("C") == kv.get("X") == str(EXPECTED_RECORDS)
    return _write("SELFTEST_v1.json", {**BASE, "verdict": "PARITY_PASS" if ok else "SELFTEST_FAIL", "reference_signals": EXPECTED_RECORDS,
                                       "exact": int(kv.get("C", 0) or 0) - int(kv.get("F", 0) or 0), "records_checked": kv.get("C"),
                                       "records_failed": kv.get("F"), "first_failure": kv.get("FF")})


def parse(rows: list[dict]) -> dict:
    recs, seqs, unterminated = {}, [], 0
    for s in _entries(rows, "MC|"):
        if not s.endswith("|E"):
            unterminated += 1
            continue
        parts = s.split("|")
        n = next((int(p[2:]) for p in parts if p.startswith("N=")), None)
        recs[n] = parts[1]
        seqs.append(n)
    s = sorted(x for x in seqs if x is not None)
    return {"records": [recs[k] for k in sorted(recs)], "unterminated": unterminated, "dup_seq": len(s) - len(set(s)),
            "missing_seq": (EXPECTED_RECORDS - len(set(s))), "incomplete_marker": bool(_entries(rows, "MCINCOMPLETE"))}


def verdict(res: dict) -> dict:
    """Decision rule fixed in CENSUS_SPEC_v1.json: per horizon, information = SIG - RND > 0 (one-sided, Holm over 4) and
    economics = mean SIG forward move net of base cost > 0."""
    rows = {}
    for h in C.HORIZONS:
        s = res["S1"][h]
        info = (s["SIG_minus_RND"].get("holm_p") is not None and s["SIG_minus_RND"]["holm_p"] < ALPHA)
        rows[h] = {"information": info, "net_base_positive": s["SIG"].get("net_base_atr", -1) > 0}
    if any(r["information"] and r["net_base_positive"] for r in rows.values()):
        label = "CONTINUATION_PRESENT"
    elif any(r["information"] for r in rows.values()):
        label = "CONTINUATION_BELOW_COSTS"
    else:
        label = "NO_CONTINUATION_INFORMATION"
    return {"label": label, "by_horizon": rows}


def census(rows: list[dict]) -> dict:
    p = parse(rows)
    integ = {k: p[k] for k in ("unterminated", "dup_seq", "missing_seq", "incomplete_marker")}
    if p["incomplete_marker"] or p["unterminated"] or p["dup_seq"] or p["missing_seq"] or len(p["records"]) != EXPECTED_RECORDS:
        return _write("CENSUS_RESULT_v1.json", {**BASE, "verdict": "CENSUS_INVALID", "integrity": integ, "records": len(p["records"])})
    res = C.analyse(p["records"])
    v = verdict(res)
    (OUT / "census_records_v1.txt").write_text("\n".join(p["records"]) + "\n")
    return _write("CENSUS_RESULT_v1.json", {**BASE, "verdict": v["label"], "exact": len(p["records"]), "reference_signals": EXPECTED_RECORDS,
                                            "integrity": integ, "decision": v, "meta": res["meta"],
                                            "S1": {str(h): v2 for h, v2 in res["S1"].items()},
                                            "S2": {f: {f"h{h}_lv{lv}": x for (h, lv), x in d.items()} for f, d in res["S2"].items()}})
