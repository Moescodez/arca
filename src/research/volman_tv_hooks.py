"""Workflow result hooks for the VOLMAN-INDEX-v2.1 engineering presets (self-test and outcome-blind census).

The native workflow (src/research/tradingview_workflow.py, `parity`) calls `compare(signals_from_export(rows))` on the exported
List of trades. Only the entry comments are read: "VMST|R=..|P=..|...|E" (self-test) and "VMC|W1|D=..|...|N=..|E" (census:
dates and counts only). The census hook REFUSES any record dated inside a sealed or later window. Results go to
reports/research/volman_v2/. Nothing here registers anything or reads market data.
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "reports/research/volman_v2"
BASE = {"reference_signals": None, "matched_sessions": None, "exact": 0, "missing": [], "extra": [], "causal_problems": []}
WINDOWS = {"W1": (19000101, 20221031), "W2": (20241101, 20251231)}
MIN_W1_YEARS = 20.0
MIN_W2_BARS = 250
MAX_ODD_ROLL_SHARE = 0.02


def _write(name: str, out: dict) -> dict:
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / name).write_text(json.dumps(out, indent=1, default=str))
    return out


def _entries(rows: list[dict], prefix: str) -> list[str]:
    return [r.get("Signal", "") for r in rows if r.get("Type", "").lower().startswith("entry") and r.get("Signal", "").startswith(prefix)]


def _kv(rec: str) -> dict:
    return dict(x.split("=", 1) for x in rec.split("|") if "=" in x)


def selftest(rows: list[dict]) -> dict:
    recs = _entries(rows, "VMST|")
    if len(recs) != 1:
        return _write("SELFTEST_v1.json", {**BASE, "verdict": "SELFTEST_MISSING", "note": f"{len(recs)} self-test records (expected 1)"})
    kv = _kv(recs[0])
    ok = kv.get("R") == "PASS" and kv.get("P") == "3" and recs[0].endswith("|E")
    return _write("SELFTEST_v1.json", {**BASE, "verdict": "PARITY_PASS" if ok else "SELFTEST_FAIL", "reference_signals": 3,
                                       "exact": int(kv.get("P", 0) or 0), "modes": {k: kv.get(k) for k in ("W1", "E1", "E2")},
                                       "core": kv.get("C"), "record": recs[0]})


def census(rows: list[dict], tag: str) -> dict:
    lo, hi = WINDOWS[tag]
    recs = [r for r in _entries(rows, f"VMC|{tag}|") if r.endswith("|E")]
    bad = [r for r in _entries(rows, "VMC|") if not r.startswith(f"VMC|{tag}|")]
    if bad:
        raise ValueError(f"refused: census {tag} export carries records of another window")
    parsed = sorted((_kv(r) for r in recs), key=lambda k: int(k["N"]))
    outside = [k for k in parsed if not lo <= int(k["D"]) <= hi]
    if outside:
        raise ValueError(f"refused: census {tag} record dated outside {lo}..{hi}: {outside[0]['D']}")
    name = f"CENSUS_{tag}_v1.json"
    if not parsed:
        return _write(name, {**BASE, "verdict": "CENSUS_MISSING"})
    seqs = [int(k["N"]) for k in parsed]
    gaps = (seqs[-1] - seqs[0] + 1) - len(set(seqs))
    last = parsed[-1]
    bars = int(last["B"])
    odd_share = int(last["RO"]) / bars if bars else 1.0
    years = (bars - 252) / 252.0 if tag == "W1" else bars / 252.0
    feasible = (years >= MIN_W1_YEARS if tag == "W1" else bars >= MIN_W2_BARS) and odd_share <= MAX_ODD_ROLL_SHARE and gaps == 0
    return _write(name, {**BASE, "verdict": "CENSUS_FEASIBLE" if feasible else "CENSUS_NOT_FEASIBLE", "reference_signals": bars,
                         "exact": len(parsed), "window": tag, "covered_through": last["D"], "first_bar": last["F"], "bars": bars,
                         "evaluated_years_after_warmup" if tag == "W1" else "years": round(years, 2), "calendar_gaps_gt4d": int(last["G"]),
                         "rolls": int(last["R"]), "rolls_outside_quarter_months": int(last["RO"]), "settlement_vs_last_diff_bars": int(last["S"]),
                         "zero_volume_bars": int(last["Z"]), "flat_bars": int(last["FL"]), "mes_first_bar": last["M"],
                         "bar_open_hhmm_start_end": [last["O0"], last["O1"]], "bar_open_changes": int(last["OC"]),
                         "bar_open_change_first_last": [last["OF"], last["OL"]], "bar_close_hhmm_end": last["CL"],
                         "record_sequence_gaps": gaps, "records": len(parsed),
                         "note": "Covered through the last exported record (two sessions before the window end at most)."})
