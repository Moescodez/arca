#!/usr/bin/env python3
"""LEVEL-DEPLETION recorder parity: TradingView List-of-trades export vs the Python tracker on ARCA's own bars.

    .venv/bin/python scripts/tradingview/level_depletion_parity.py EXPORT.csv --bars 1 --from 2025-03-17 --to 2026-01-02

Reads the recorder's entry comments (LD = touch event, LS = session, LO = outcome; LO is refused in a census comparison) and
the admitted NQ development snapshot (consumed, permitted; hash-checked by scripts/diagnose_htf_study.load_market). Runs
src/research/level_depletion.LevelTracker on the same sessions at the same bar size and compares events keyed by
(session, minute, level): presence, touch ordinal, confluence, terciles and ATR. Outcome-blind: no outcome is computed.
Writes reports/research/level_depletion_tv_parity_v1/PARITY_<bars>m.json.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from datetime import date
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
from src.data_acquisition import protected  # noqa: E402
from src.research.level_depletion import NQ, NQ5, LevelTracker  # noqa: E402

OUT = ROOT / "reports/research/level_depletion_tv_parity_v1"


class Bar(NamedTuple):
    session: str
    contract: int
    et_minute: int
    open: float
    high: float
    low: float
    close: float
    volume: float


def parse(path: Path) -> dict:
    """Recorder records from a List-of-trades CSV ('Signal' column = entry comment)."""
    ev, pl, sess, out, seqs, bad = [], [], [], [], [], 0
    for r in csv.DictReader(open(path, encoding="utf-8-sig")):
        sig = r.get("Signal", "")
        if not r.get("Type", "").lower().startswith("entry") or sig[:3] not in ("LD|", "LP|", "LS|", "LO|"):
            continue
        parts = sig.split("|")
        bad += parts[-1] != "E"
        kv = dict(x.split("=", 1) for x in parts[1:] if "=" in x)
        seqs.append(int(kv["N"]))
        num = lambda k: None if kv.get(k) in (None, "", "NaN", "na") else float(kv[k])
        if parts[0] in ("LD", "LP"):
            (ev if parts[0] == "LD" else pl).append({"session": kv["S"], "minute": int(kv["T"]), "level": kv["L"], "side": int(kv["D"]), "price": num("P"),
                       "k": int(kv["K"]), "atr": num("A"), "confluent": kv["C"] == "1", "speed": num("V"),
                       "speed_tercile": None if num("VT") is None else int(num("VT")), "rvol": num("RV"),
                       "rvol_tercile": None if num("RT") is None else int(num("RT")), "roll": int(kv["RL"]),
                       "seq": int(kv["N"]), "since_active": num("SA"), "since_prev": num("SP"), "prev_range_atr": num("PR"),
                       "two_day": kv.get("TD") == "1", "dist_open_atr": num("DO")})
        elif parts[0] == "LS":
            sess.append({"session": kv["S"], "bars": int(kv["B"]), "roll": int(kv["R"])})
        else:
            out.append({"q": int(kv["Q"]), "label": kv["O"]})
    s = sorted(seqs)
    return {"events": ev, "placebo_events": pl, "sessions": sess, "outcomes": out, "unterminated": bad,
            "missing_seq": len(set(range(s[0], s[-1] + 1)) - set(s)) if s else 0, "dup_seq": len(s) - len(set(s))}


def python_events(minute, step: int, start: str, end: str, placebo: bool = False) -> list[dict]:
    """Run the tracker on ARCA's admitted bars (1m, or 5m built by start minute) for sessions in [start, end]."""
    import pandas as pd
    m = minute.copy()
    et = pd.to_datetime(m.bar_start_et) if "bar_start_et" in m else pd.to_datetime(m.bar_start_utc, utc=True).dt.tz_convert("America/New_York")
    m["t"] = et.dt.hour * 60 + et.dt.minute
    m["s"] = m.session_end_date.astype(str)
    codes = {c: i for i, c in enumerate(dict.fromkeys(m.selected_contract.astype(str)))}
    m["ct"] = m.selected_contract.astype(str).map(codes)
    if step == 5:
        m["b"] = (m.t // 5) * 5
        m = m.groupby(["s", "b"], sort=True).agg(ct=("ct", "first"), open=("open", "first"), high=("high", "max"), low=("low", "min"),
                                                  close=("close", "last"), volume=("volume", "sum")).reset_index().rename(columns={"b": "t"})
    w = NQ5 if step == 5 else NQ
    tr = LevelTracker(w, placebo=placebo)
    out = []
    for r in m.itertuples(index=False):
        b = Bar(r.s.replace("-", ""), int(r.ct), int(r.t), float(r.open), float(r.high), float(r.low), float(r.close), float(r.volume))
        for e in tr.on_minute(b):
            if start.replace("-", "") <= b.session <= end.replace("-", ""):
                out.append(e)
    return out


def compare(tv: list[dict], py: list[dict], atr_tol: float = 0.02) -> dict:
    key = lambda e: (str(e["session"]).replace("-", ""), int(e["minute"]), e["level"])
    a, b = {key(e): e for e in tv}, {key(e): e for e in py}
    both = sorted(set(a) & set(b))
    agree = Counter()
    for k in both:
        x, y = a[k], b[k]
        agree["k"] += x["k"] == y["k"]
        agree["confluent"] += x["confluent"] == y["confluent"]
        agree["speed_tercile"] += x["speed_tercile"] == y["speed_tercile"]
        agree["rvol_tercile"] += x["rvol_tercile"] == y["rvol_tercile"]
        agree["atr_within_2pct"] += x["atr"] is not None and y["atr"] is not None and abs(x["atr"] - y["atr"]) <= atr_tol * y["atr"]
    n = max(len(both), 1)
    return {"tv_events": len(a), "python_events": len(b), "matched": len(both), "tv_only": len(set(a) - set(b)), "python_only": len(set(b) - set(a)),
            "match_rate_of_python": round(len(both) / max(len(b), 1), 4), "field_agreement": {k: round(v / n, 4) for k, v in agree.items()},
            "examples_tv_only": sorted(set(a) - set(b))[:10], "examples_python_only": sorted(set(b) - set(a))[:10]}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("export")
    ap.add_argument("--bars", type=int, choices=(1, 5), required=True)
    ap.add_argument("--from", dest="start", required=True)
    ap.add_argument("--to", dest="end", required=True)
    a = ap.parse_args()
    protected.assert_permitted("NQ", date.fromisoformat(a.start), date.fromisoformat(a.end))
    rec = parse(Path(a.export))
    if rec["outcomes"]:
        raise SystemExit("refused: the export contains outcome records (RESEARCH mode); a parity check must be outcome-blind")
    import diagnose_htf_study as D
    _, minute = D.load_market("NQ")
    res = {"export": a.export, "bars": a.bars, "window": [a.start, a.end], "integrity": {k: rec[k] for k in ("unterminated", "missing_seq", "dup_seq")},
           "tv_sessions": len(rec["sessions"]), **compare(rec["events"], python_events(minute, a.bars, a.start, a.end))}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"PARITY_{a.bars}m.json").write_text(json.dumps(res, indent=1, default=str))
    print(json.dumps(res, indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
