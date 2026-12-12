"""SIP-ORB5-LONG-v1 stage 0: outcome-blind daily census on the held grouped-daily snapshot (owner-approved 2026-12-10).

    .venv/bin/python scripts/research/sip_orb5_census.py

Approval (owner, 2026-12-10): "Run the outcome-blind daily census on the held Massive daily snapshot for 2024-12..2026-01
(ETFs excluded, staying strictly out of the reserved 2022-11..2024-10 and sealed 2026-H1 windows): report only eligible
stocks per day (open > $5, 14d avg vol >= 1M, ATR14 > $0.50) and the distribution of 0.25 * ATR14 stop widths in bps
(no intraday returns or outcomes read)."

What it reads:
- grouped-daily files of the PRE-EARN Massive snapshot (manifest sha c1984b38..., receipt row 2322) dated 2024-12-09..
  2026-01-02 only. Files dated 2026-01-03 or later are never opened. Every file is sha-checked against the manifest.
- the snapshot's monthly reference-ticker lists dated on or before 2026-01-02 (type CS = common stock; ETFs, ETNs,
  funds, preferreds, ADRs, warrants, units and rights are excluded) and its split list (to drop split-distorted days).

What it computes, per stock-day t, from sessions before t plus the open of t (all known at 09:30 of t):
- eligible = open_t > $5, mean volume of t-14..t-1 >= 1M shares, ATR14 (mean true range of t-14..t-1) > $0.50;
- stop width = 0.25 x ATR14 / open_t in bps; the spec's cost ratio 2S / stop with S = max($0.01, 2 bps of open).
No close-to-close, open-to-close or later return is computed or read. Nothing per ticker or per date is saved or printed;
only aggregates. D1 (2026 dates) is therefore respected for the 2026-01-02 session.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import statistics
import sys
from collections import defaultdict
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.data_acquisition.protected import _BARE, assert_permitted_each  # noqa: E402

SNAP = ROOT / "data/research/pre_earn_drift_v1"
SNAP_MANIFEST_SHA = "c1984b3805dd9b6052a5be9d2e85adfab0612e902813ee88029eb37f299a2981"
FIRST, LAST = date(2024, 12, 9), date(2026, 1, 2)
LOOKBACK = 14
OUT = ROOT / "reports/research/sip_orb5_long_v1/census/CENSUS_RESULT.json"
MIN_OPEN, MIN_AVGVOL, MIN_ATR = 5.0, 1_000_000, 0.50


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def q(xs: list[float], ps=(0.05, 0.10, 0.25, 0.50, 0.75, 0.90, 0.95)) -> dict:
    xs = sorted(xs)
    if not xs:
        return {}
    out = {f"p{int(p * 100):02d}": round(xs[min(len(xs) - 1, int(p * (len(xs) - 1) + 0.5))], 4) for p in ps}
    out.update(n=len(xs), mean=round(statistics.fmean(xs), 4), min=round(xs[0], 4), max=round(xs[-1], 4))
    return out


def load() -> dict:
    """Sha-checked snapshot reads, 2024-12-09..2026-01-02 only: sessions, common-stock bars and splits."""
    if sha(SNAP / "MANIFEST.json") != SNAP_MANIFEST_SHA:
        raise SystemExit("refused: the PRE-EARN snapshot manifest changed")
    manifest = json.loads((SNAP / "MANIFEST.json").read_text())

    sessions = sorted(date.fromisoformat(p.name[:10]) for p in (SNAP / "raw/grouped_daily").glob("*.json.gz"))
    sessions = [s for s in sessions if FIRST <= s <= LAST]           # later files are never opened

    # common stocks from the monthly reference lists dated on or before LAST
    ref_dirs = sorted(d for d in (SNAP / "raw/reference_tickers").iterdir()
                      if d.is_dir() and date.fromisoformat(d.name) <= LAST)
    cs: set[str] = set()
    types_seen = defaultdict(set)
    for d in ref_dirs:
        for page in sorted(d.glob("page_*.json.gz")):
            rel = str(page.relative_to(ROOT))
            if manifest["sha256"].get(rel) != sha(page):
                raise SystemExit(f"refused: {rel} does not match its manifest")
            for r in json.load(gzip.open(page)).get("results") or []:
                types_seen[r.get("ticker")].add(r.get("type"))
    for t, ty in types_seen.items():
        if t and ty == {"CS"}:                                        # common stock in every list it appears in
            cs.add(t)
    mixed_type = sum(1 for t, ty in types_seen.items() if "CS" in ty and ty != {"CS"})
    bare = sorted(t for t in cs if _BARE.fullmatch(t))
    fam = assert_permitted_each(bare, FIRST, LAST)                   # raises if any symbol is protected on these dates
    universe = {t for t in bare if fam[t] == "context"}               # no index-family symbol is used

    splits = defaultdict(list)
    for page in sorted((SNAP / "raw/splits").glob("page_*.json.gz")):
        rel = str(page.relative_to(ROOT))
        if manifest["sha256"].get(rel) != sha(page):
            raise SystemExit(f"refused: {rel} does not match its manifest")
        for r in json.load(gzip.open(page)).get("results") or []:
            ed = date.fromisoformat(r["execution_date"])
            if ed <= LAST:
                splits[r["ticker"]].append(ed)

    bars: dict[str, dict[int, tuple]] = defaultdict(dict)
    for i, s in enumerate(sessions):
        p = SNAP / f"raw/grouped_daily/{s.isoformat()}.json.gz"
        rel = str(p.relative_to(ROOT))
        if manifest["sha256"].get(rel) != sha(p):
            raise SystemExit(f"refused: {rel} does not match its manifest")
        for r in json.load(gzip.open(p)).get("results") or []:
            t = r.get("T")
            if t in universe and all(k in r for k in ("o", "h", "l", "c", "v")):
                bars[t][i] = (float(r["o"]), float(r["h"]), float(r["l"]), float(r["c"]), float(r["v"]))

    return {"sessions": sessions, "bars": bars, "splits": splits, "bare": bare, "universe": universe,
            "mixed_type": mixed_type, "ref_dirs": ref_dirs}


def eligible(d: dict, i: int, drop: dict | None = None):
    """Yield (ticker, open_t, mean volume t-14..t-1, ATR14) for every eligible stock on session index i."""
    sessions, bars, splits = d["sessions"], d["bars"], d["splits"]
    s = sessions[i]
    for t, b in bars.items():
        if i not in b:
            continue
        if any(j not in b for j in range(i - LOOKBACK - 1, i)):
            if drop is not None:
                drop["incomplete_history"] += 1
            continue
        if any(sessions[i - LOOKBACK] <= ed <= s for ed in splits.get(t, ())):
            if drop is not None:
                drop["split_in_lookback"] += 1
            continue
        o = b[i][0]
        avgvol = statistics.fmean(b[j][4] for j in range(i - LOOKBACK, i))
        atr = statistics.fmean(max(b[j][1], b[j - 1][3]) - min(b[j][2], b[j - 1][3]) for j in range(i - LOOKBACK, i))
        if o > MIN_OPEN and avgvol >= MIN_AVGVOL and atr > MIN_ATR:
            yield t, o, avgvol, atr


def main() -> None:
    d = load()
    sessions, bare, universe, mixed_type, ref_dirs = d["sessions"], d["bare"], d["universe"], d["mixed_type"], d["ref_dirs"]
    per_session = []
    stop_bps, cost_ratio, tick_r = [], [], []
    by_price = defaultdict(list)
    drop = defaultdict(int)
    for i in range(LOOKBACK + 1, len(sessions)):
        n_elig = 0
        for _t, o, _v, atr in eligible(d, i, drop):
            n_elig += 1
            stop = 0.25 * atr
            sb = stop / o * 1e4
            sl = max(0.01, 0.0002 * o)
            stop_bps.append(sb)
            cost_ratio.append(2 * sl / stop)
            tick_r.append(0.01 / stop)
            tier = "5-20" if o < 20 else "20-50" if o < 50 else "50-100" if o < 100 else "100+"
            by_price[tier].append(sb)
        per_session.append(n_elig)

    month = defaultdict(list)
    for i, n in zip(range(LOOKBACK + 1, len(sessions)), per_session):
        month[sessions[i].strftime("%Y-%m")].append(n)
    out = {
        "study": "SIP-ORB5-LONG-v1", "stage": "0 census (outcome-blind, daily snapshot)", "trials": 0,
        "approval": "owner 2026-12-10, item 2 of the SIP-ORB5 approval message",
        "snapshot_manifest_sha256": SNAP_MANIFEST_SHA, "script_sha256": sha(Path(__file__)),
        "sessions_read": {"first": sessions[0].isoformat(), "last": sessions[-1].isoformat(), "n": len(sessions)},
        "census_sessions": {"first": sessions[LOOKBACK + 1].isoformat(), "last": sessions[-1].isoformat(),
                            "n": len(per_session), "note": "first 15 sessions are lookback (ATR needs a prior close)"},
        "universe": {"common_stocks_bare_symbols": len(bare), "context_family_used": len(universe),
                     "excluded_mixed_type_tickers": mixed_type, "reference_lists": [d.name for d in ref_dirs],
                     "filter": "type CS in every monthly list; ETFs/ETNs/funds/ADRs/preferreds/warrants/units/rights out"},
        "rule": {"open_gt": MIN_OPEN, "mean_volume_t-14..t-1_ge": MIN_AVGVOL, "atr14_t-14..t-1_gt": MIN_ATR,
                 "stop": "0.25 x ATR14", "S": "max($0.01, 2 bps of open)"},
        "dropped_stock_days": dict(drop),
        "eligible_per_session": q([float(x) for x in per_session]),
        "eligible_per_session_by_month_median": {m: statistics.median(v) for m, v in sorted(month.items())},
        "stop_width_bps": q(stop_bps),
        "stop_width_bps_by_open_price": {k: q(v) for k, v in sorted(by_price.items())},
        "cost_ratio_2S_over_stop_R": q(cost_ratio),
        "share_of_stock_days_cost_ratio_gt_0.10R": round(sum(x > 0.10 for x in cost_ratio) / len(cost_ratio), 4),
        "one_tick_in_R": q(tick_r),
        "caveats": [
            "Massive grouped-daily bars are unadjusted; stock-days with a split in the lookback or on t are dropped.",
            "Eligibility is the spec's daily universe, not its candidate list: RVOL and the first 5-minute candle need "
            "intraday bars, so the top-10 names are not identified here and may differ in ATR% from the universe.",
            "Daily volume and prices are consolidated (all venues) per Massive; delisted names appear only while listed.",
            "No return of any horizon was computed. Only aggregates are saved.",
        ],
        "created_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, indent=1))
    print(json.dumps({k: out[k] for k in out if k not in ("eligible_per_session_by_month_median", "caveats")}, indent=1))
    print("by month (median eligible):", out["eligible_per_session_by_month_median"])
    print("result sha256:", sha(OUT))


if __name__ == "__main__":
    main()
