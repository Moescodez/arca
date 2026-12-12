"""QQQ level atlas code v2 (audit items 4 and 13): parity of the Python detector against TradingView's export v3.

Python: level_atlas_v2 from the TradingView seed v3 (2024-11-04) on owned QQQ bars up to a cutoff.
TradingView: arca_levels_history_export_v3.pine run server-side with the same cutoff, rows saved by Claude as
reports/research/level_atlas_v2/PARITY_TV_<tf>_<date>.json.
Compares every non-retired zone with top >= 380 (ACTIVE and CANDIDATE): prices, role, flipped, rejections, state, bars since
last rejection and sessions since last touch. Zone states only; no comparison of outcomes is computed.

Known data differences, checked rather than hidden:
- prices: Massive and TradingView extremes differ by cents, so zones pair when role matches and both edges are within
  PRICE_TOL; the largest gap is reported;
- bars: qqq_mtf_data refuses early closes (no bars), and TradingView has one 4h bar for each, so on 4h TradingView's bars
  since last rejection may exceed Python's by exactly the early closes after the rejection ("explained").

Usage: python scripts/research/level_atlas_v2_parity.py PARITY_TV_1W_2026-01-05.json [more files]
"""
from __future__ import annotations

import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.data_acquisition.protected import assert_permitted  # noqa: E402
from src.research import level_atlas_v2 as A  # noqa: E402
from src.research import qqq_mtf_data as D  # noqa: E402

OUT = ROOT / "reports/research/level_atlas_v2"
SEED_FILE = OUT / "TV_SEED_ZONES_v4_2024-11-04.json"   # DEFINITIONS_v2 rules, seam pivots
MIN_TOP = 380.0
PRICE_TOL = 0.10


def seeds(tf: str):
    """As scripts/research/level_atlas_census.py seeds(), from seed v4: zones (clock_since_last_touch is in the STALE clock's
    units: 4h sessions, 1W weekly bars) and seam pivots for detect_zones(extra_pivots=)."""
    block = json.loads(SEED_FILE.read_text())["weekly_2_2" if tf == "1W" else "h4_5_5"]
    out = []
    for k, z in enumerate(block["zones"]):
        role = "SUPPORT" if z["role"] == 1 else "RESISTANCE"
        origin = role if not z["flipped"] else ("RESISTANCE" if role == "SUPPORT" else "SUPPORT")
        price = z["top"] if origin == "RESISTANCE" else z["bottom"]
        active = z["state"] == "ACTIVE"
        zz = A.Zone(f"{tf}-SEED-{k}-{z['active'] or 'cand'}", tf, role, z["top"], z["bottom"], origin,
                    [(-1 - z["bars_since_last_rejection"], "before 2024-11", price)] * z["rejections"], z["state"],
                    active_from=z["active"] if active else None, active_from_utc=0 if active else None,
                    flipped=bool(z["flipped"]), source="TV_SEED_v4_2024-11-04")
        zz.last_touch_session = -z["clock_since_last_touch"]
        out.append(zz)
    seam = [(x["q"], x["side"] == "HIGH", x["price"], x["atr14_at_pivot"]) for x in block["seam_pivots"]]
    return out, block["atr14_at_snapshot"], seam


def python_state(agg, session_dates, tf: str, cutoff_ms: int):
    bars = [b for b in agg[tf] if b["start_utc"] < cutoff_ms]
    counts = A.session_clock(bars, tf, session_dates)
    sd, atr0, seam = seeds(tf)
    zones, _ = A.detect_zones(bars, tf, seed=sd, atr_seed=atr0, session_counts=counts, extra_pivots=seam)
    clock = sum(counts)
    rows = []
    for z in zones:
        if z.state == "RETIRED" or z.top < MIN_TOP:
            continue
        rows.append({"top": round(z.top, 4), "bottom": round(z.bottom, 4), "role": 1 if z.role == "SUPPORT" else -1,
                     "flipped": int(z.flipped), "rejections": len(z.rejections), "state": 1 if z.state == "ACTIVE" else 0,
                     "bars_since_last_rejection": len(bars) - 1 - z.rejections[-1][0],
                     "sessions_since_last_touch": clock - z.last_touch_session, "zid": z.zid, "active_from": z.active_from,
                     "last_rejection_date": z.rejections[-1][1]})
    return rows, len(bars)


def tv_state(d):
    n = len(d["top"])
    rows = [{"top": round(d["top"][i], 4), "bottom": round(d["bottom"][i], 4), "role": d["role"][i], "flipped": d["flipped"][i],
             "rejections": d["rejections"][i], "state": d["state"][i],
             "bars_since_last_rejection": d["bars_since_last_rejection"][i],
             "sessions_since_last_touch": d["sessions_since_last_touch"][i], "active_yyyymmdd": d["active"][i]} for i in range(n)]
    return list(reversed(rows))                      # creation order


KEYS = ("role", "flipped", "rejections", "state", "bars_since_last_rejection", "sessions_since_last_touch")


def compare(py, tv, tf, refused, cutoff_date):
    """Pairs zones by role and edges within PRICE_TOL (nearest first), then compares the other fields."""
    out = {"python_zones": len(py), "tv_zones": len(tv), "matched": 0, "max_price_gap": 0.0, "only_python": [], "only_tv": [],
           "field_diffs": [], "explained_bar_diffs": 0}
    free = list(range(len(tv)))
    for r in py:
        cands = [(max(abs(r["top"] - tv[j]["top"]), abs(r["bottom"] - tv[j]["bottom"])), j) for j in free if tv[j]["role"] == r["role"]]
        cands = [c for c in cands if c[0] <= PRICE_TOL + 1e-9]
        if not cands:
            out["only_python"].append(r)
            continue
        gap, j = min(cands)
        free.remove(j)
        t = tv[j]
        out["matched"] += 1
        out["max_price_gap"] = max(out["max_price_gap"], round(gap, 4))
        d = {f: (r[f], t[f]) for f in KEYS if r[f] != t[f]}
        if "bars_since_last_rejection" in d and tf == "4h":
            since = "" if r["last_rejection_date"].startswith("before") else r["last_rejection_date"]   # seed: every early close counts
            extra = sum(1 for x in refused if since < x < cutoff_date)
            if t["bars_since_last_rejection"] - r["bars_since_last_rejection"] == extra:
                del d["bars_since_last_rejection"]
                out["explained_bar_diffs"] += 1
        if d:
            out["field_diffs"].append({"python": r, "tv": t, "diffs": d})
    out["only_tv"] = [tv[j] for j in free]
    out["exact_after_known_differences"] = not (out["only_python"] or out["only_tv"] or out["field_diffs"])
    return out


def main(files) -> int:
    assert_permitted("QQQ", date(2024, 11, 4), date(2026, 11, 26), release="QQQ-2026-PATTERN-EXPLORATION-v1")
    s = D.minutes_by_session(D.read_pages(), "2024-11-04", "2026-11-26")
    adm, refused = D.admit(s)
    refused = [x["session"] for x in refused]
    agg = D.aggregate(s, adm)
    rc = 0
    for f in files:
        p = OUT / f
        tvd = json.loads(p.read_text())
        py, nbars = python_state(agg, list(s), tvd["tf"], tvd["t_cutoff_ms"])   # every exchange session, admitted or not
        cutoff_date = datetime.fromtimestamp(tvd["t_cutoff_ms"] / 1000, timezone.utc).astimezone(D.ET).date().isoformat()
        res = compare(py, tv_state(tvd), tvd["tf"], refused, cutoff_date)
        res.update({"tf": tvd["tf"], "cutoff_ms": tvd["t_cutoff_ms"], "python_bars": nbars, "tv_file": f,
                    "atr14_at_snapshot_tv": tvd["atr14_at_snapshot"]})
        dst = OUT / f.replace("PARITY_TV_", "PARITY_RESULT_")
        dst.write_text(json.dumps(res, indent=1, default=str) + "\n")
        print(f"{tvd['tf']} cutoff {tvd['t_cutoff_ms']}: python {res['python_zones']} tv {res['tv_zones']} matched {res['matched']} "
              f"only_python {len(res['only_python'])} only_tv {len(res['only_tv'])} field_diffs {len(res['field_diffs'])} "
              f"explained_bar_diffs {res['explained_bar_diffs']} max_price_gap {res['max_price_gap']} "
              f"exact_after_known_differences {res['exact_after_known_differences']}")
        for x in res["only_python"] + res["only_tv"]:
            print("  unmatched", x)
        for x in res["field_diffs"]:
            print("  diff", x)
        rc |= 0 if res["exact_after_known_differences"] else 1
    return rc


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
