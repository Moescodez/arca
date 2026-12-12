"""Workflow hook for TV-ES-MOMVOL-COVERAGE-5M-v1 (MOMVOL-CONTINUATION-v1 step 0, owner-approved 2026-11-18). OUTCOME-BLIND.

The recorder emits one CS record per RTH session (bars, missing slots, malformed and zero-volume bars, roll id, ATR14(5m), signal
counts under the causal rule). No price path after a signal exists in the export, so no outcome or P&L can be computed here.
Acceptance rules below were fixed before any export was read.
"""
from __future__ import annotations

import csv
import json
import math
import statistics
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "reports/research/momvol_v1"
BASE_KEYS = {"matched_sessions": None, "causal_problems": []}
WINDOWS = {"discovery": ("20111121", "20181231"), "validation": ("20190102", "20221021")}
RULES = {"first_session_by": "20111231", "last_session_from": "20221001", "complete_share_min": 0.90,
         "complete_min": {"discovery": 1500, "validation": 800}, "malformed_bars_max": 0, "zero_volume_share_max": 0.001}
EXPECTED_BARS = 78
ES = {"tick": 0.25, "tick_value": 12.50, "point_value": 50.0, "commission_side": 2.25}
STOP_ATR = 2.0
SIGNAL_FIELDS = ("SR", "SL", "SM")


def cost_r(atr: float, ticks_per_side: int) -> float:
    """Round-trip cost in R for a 2 ATR stop: slippage both sides + commission both sides, over the stop's dollar risk."""
    usd = 2 * ticks_per_side * ES["tick_value"] + 2 * ES["commission_side"]
    return usd / (STOP_ATR * atr * ES["point_value"])


def parse_rows(rows: list[dict]) -> dict:
    recs, seqs, bad, outcome_like = [], [], 0, 0
    for r in rows:
        sig = r.get("Signal", "")
        if not r.get("Type", "").lower().startswith("entry"):
            continue
        if sig[:3] in ("LO|", "LD|", "LP|"):
            outcome_like += 1
        if not sig.startswith("CS|"):
            continue
        parts = sig.split("|")
        bad += parts[-1] != "E"
        kv = dict(x.split("=", 1) for x in parts[1:] if "=" in x)
        seqs.append(int(kv["N"]))
        num = lambda k: None if kv.get(k) in (None, "", "NaN", "na") else float(kv[k])
        recs.append({"session": kv["S"], "bars": int(kv["B"]), "missing": int(kv["G"]), "zero_volume": int(kv["Z"]),
                     "malformed": int(kv["X"]), "roll": int(kv["R"]), "nonfull": kv["NF"] == "1", "atr10": num("A10"),
                     "atr12": num("A12"), "atr_mean": num("AM"), "signals_raw": int(kv["SR"]), "signals_lockout": int(kv["SL"]),
                     "momentum_raw": int(kv["SM"]), "thr_m": num("TM"), "thr_rv": num("TV")})
    s = sorted(seqs)
    return {"sessions": recs, "unterminated": bad, "missing_seq": len(set(range(s[0], s[-1] + 1)) - set(s)) if s else 0,
            "dup_seq": len(s) - len(set(s)), "foreign_records": outcome_like}


def coverage(rows: list[dict]) -> dict:
    rec = parse_rows(rows)
    if rec["foreign_records"]:
        raise ValueError("refused: event or outcome records in a coverage export")
    ss = sorted(rec["sessions"], key=lambda x: x["session"])
    integ = {k: rec[k] for k in ("unterminated", "missing_seq", "dup_seq")}
    if not ss:
        return _write({**BASE_KEYS, "verdict": "COVERAGE_INVALID (no session records)", "reference_signals": None, "exact": 0,
                       "missing": [], "extra": [], "integrity": integ, "outcomes_computed": False})
    total_bars = sum(x["bars"] for x in ss)
    windows, checks = {}, {}
    for name, (a, b) in WINDOWS.items():
        w = [x for x in ss if a <= x["session"] <= b]
        full = [x for x in w if not x["nonfull"]]
        comp = [x for x in full if x["bars"] == EXPECTED_BARS and x["missing"] == 0]
        share = len(comp) / len(full) if full else 0.0
        atr = [x["atr12"] for x in comp if x["atr12"]]
        lock = sum(x["signals_lockout"] for x in comp)
        se = 1 / math.sqrt(lock) if lock else float("inf")             # R SD assumed 1.0 (conservative for a 2 ATR bracket)
        z = 2.2414                                                      # one-sided 0.0125 (Holm first step of 2, two-sided 0.05/2)
        power = 0.5 * math.erfc(-(0.05 / se - z) / math.sqrt(2)) if lock else 0.0
        by_year = defaultdict(list)
        for x in comp:
            by_year[x["session"][:4]].append(x)
        windows[name] = {
            "sessions_recorded": len(w), "full_days": len(full), "complete": len(comp), "complete_share": round(share, 4),
            "early_close_or_holiday_sessions": len(w) - len(full), "missing_slots_in_full_days": sum(x["missing"] for x in full),
            "atr12_median_points": round(statistics.median(atr), 3) if atr else None,
            "cost_r_base_median": round(statistics.median(cost_r(v, 1) for v in atr), 4) if atr else None,
            "cost_r_stress_median": round(statistics.median(cost_r(v, 2) for v in atr), 4) if atr else None,
            "signals_raw": sum(x["signals_raw"] for x in comp), "momentum_only_raw": sum(x["momentum_raw"] for x in comp),
            "trades_lower_bound_lockout": lock, "signals_per_session": round(lock / len(comp), 3) if comp else None,
            "se_r_assumed_sd1": round(se, 4), "power_at_0_05R": round(power, 3),
            "sessions_without_thresholds": sum(1 for x in comp if x["thr_m"] is None or x["thr_rv"] is None),
            "rolls": len({x["roll"] for x in w}) - 1,
            "by_year": {y: {"complete": len(v), "trades_lower_bound": sum(x["signals_lockout"] for x in v),
                            "atr12_median": round(statistics.median([x["atr12"] for x in v if x["atr12"]]), 3) if any(x["atr12"] for x in v) else None,
                            "cost_r_base_median": round(statistics.median([cost_r(x["atr12"], 1) for x in v if x["atr12"]]), 4) if any(x["atr12"] for x in v) else None}
                        for y, v in sorted(by_year.items())}}
        checks[f"{name}_complete_share"] = share >= RULES["complete_share_min"]
        checks[f"{name}_complete_min"] = len(comp) >= RULES["complete_min"][name]
    checks["first_session"] = ss[0]["session"] <= RULES["first_session_by"]
    checks["last_session"] = ss[-1]["session"] >= RULES["last_session_from"]
    checks["malformed_bars"] = sum(x["malformed"] for x in ss) <= RULES["malformed_bars_max"]
    checks["zero_volume_share"] = (sum(x["zero_volume"] for x in ss) / total_bars if total_bars else 1) <= RULES["zero_volume_share_max"]
    checks["integrity"] = not any(integ.values())
    verdict = "COVERAGE_OK" if all(checks.values()) else "COVERAGE_INSUFFICIENT (" + ", ".join(k for k, v in checks.items() if not v) + ")"
    out = {**BASE_KEYS, "verdict": verdict, "reference_signals": None, "exact": len(ss), "missing": [], "extra": [],
           "data_source": "TradingView CME_MINI:ES1! 5-minute RTH, unadjusted (request.security backadjustment off)",
           "first_session": ss[0]["session"], "last_session": ss[-1]["session"], "sessions_recorded": len(ss),
           "bars_recorded": total_bars, "malformed_bars": sum(x["malformed"] for x in ss),
           "zero_volume_bars": sum(x["zero_volume"] for x in ss), "rules": RULES, "checks": checks, "windows": windows,
           "integrity": integ, "cost_model": {**ES, "stop_atr": STOP_ATR, "base_ticks_per_side": 1, "stress_ticks_per_side": 2},
           "outcomes_computed": False}
    return _write(out)


def _write(out: dict) -> dict:
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "ES_COVERAGE.json").write_text(json.dumps(out, indent=1, default=str))
    return out


def signals_from_export(rows):
    return rows


def compare(rows):
    return coverage(rows)


def from_csv(path: Path) -> dict:
    return coverage(list(csv.DictReader(open(path, encoding="utf-8-sig"))))
