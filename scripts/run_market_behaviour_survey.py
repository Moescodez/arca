"""M3 discovery: which intraday behaviours do these markets show often enough, and large enough, to trade after costs?

Descriptive only. No strategy, no trades, no profit claim. It reads the first half of the development window
(sessions up to 2025-08-29), so the second half (2025-09-02 to 2026-01-02) stays unread for a later pilot. Every
statistic here is one of many computed together, so it generates hypotheses and supports none.

Markets: ES, NQ, M2K futures (trade_first/v1 bindings, hash-checked) and SPY, QQQ, IWM, SMH, NVDA, JPM
(saved Massive pages through run_cross_market_families.load_market). MES and MNQ are left out: same index as ES and NQ.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/run_market_behaviour_survey.py --plan
    OMP_NUM_THREADS=1 .venv/bin/python scripts/run_market_behaviour_survey.py
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import run_cross_market_families as families  # noqa: E402
from src.research import experiment_registry as registry  # noqa: E402

OUT = ROOT / "reports/futures/claude_research/market_behaviour_survey_v1"
BINDINGS = ROOT / "reports/futures/trade_first/v1/DATA_BINDINGS.json"
LAST_DISCOVERY = "2025-08-29"
STRATEGY_ID = "ARCA-M3-BEHAVIOUR-SURVEY-DISCOVERY-v1"
FUTURES = {"ES": {"tick": .25, "point": 50., "fee": 3.78}, "NQ": {"tick": .25, "point": 20., "fee": 3.78}, "M2K": {"tick": .1, "point": 5., "fee": 1.22}}
STOCKS = {"SPY": "ETF, large caps", "QQQ": "ETF, Nasdaq 100", "IWM": "ETF, small caps", "SMH": "ETF, semiconductors", "NVDA": "Stock, semiconductors", "JPM": "Stock, financials"}
HYPOTHESIS = "Descriptive survey of intraday behaviour on the discovery half of the development window; generates hypotheses, tests none."


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def spec() -> dict:
    return {"study": "market_behaviour_survey_v1", "purpose": HYPOTHESIS, "discovery_sessions": f"first admitted session to {LAST_DISCOVERY}",
            "held_back": "2025-09-02 to 2026-01-02, unread here, reserved for one M3 pilot", "markets": {**{k: "CME futures" for k in FUTURES}, **STOCKS},
            "costs": "Round trip of one tick slippage per side plus fees: futures per contract as in the frozen engine, stocks $0.01 a share a side",
            "behaviours": {"A_intraday_momentum": "prior close to 10:00 return against 15:30 to 16:00 return, and against 10:00 to 15:30",
                           "B_overnight_gap": "open against prior regular-session close, in daily ATR units; fill rate and open-to-close continuation",
                           "C_compression": "NR7 days and low first-hour range against later range expansion and first-hour breakout follow-through",
                           "D_opening_range": "first close beyond the 15-minute opening range, then rejection back inside by the close",
                           "E_persistence": "variance ratio of 5-minute returns at 30 minutes, and trend-day share",
                           "F_cost": "median absolute 30-minute move against round-trip cost"},
            "statistics": "One observation per session; t = mean / (sd / sqrt n). About 60 statistics are computed together, so none is significant on its own"}


def plan() -> None:
    OUT.mkdir(parents=True, exist_ok=False)
    with (OUT / "SPEC.json").open("x") as handle:
        json.dump(spec(), handle, indent=2)
    digest = sha(OUT / "SPEC.json")
    added = registry.register_experiment(hypothesis=HYPOTHESIS, strategy_id=STRATEGY_ID, spec_sha256=digest,
                                         parameters={"plan_sha256": digest, "kind": "descriptive_survey", "markets": sorted({**FUTURES, **STOCKS})},
                                         instrument=",".join(sorted({**FUTURES, **STOCKS})), timeframe="1m", partition=f"development discovery half, to {LAST_DISCOVERY}",
                                         status="REGISTERED_BEFORE_BARS", timestamp=datetime.now(timezone.utc).isoformat(), source=str((OUT / "SPEC.json").relative_to(ROOT)))
    print(STRATEGY_ID, "registered" if added else "already registered", digest)


def load(market: str):
    """Minute bars cut to the discovery half before any statistic, plus the scheduled calendar and a cost in price units."""
    if market in FUTURES:
        info = json.loads(BINDINGS.read_text())[market]
        if sha(ROOT / info["snapshot"]) != info["sha256"]:
            raise SystemExit(f"{market} snapshot hash mismatch")
        frame, scheduled, meta = pd.read_pickle(ROOT / info["snapshot"]), info["scheduled_sessions"], FUTURES[market]
        cost = lambda price: 2 * (meta["tick"] + meta["fee"] / meta["point"])  # noqa: E731
        source = {"snapshot": info["snapshot"], "sha256": info["sha256"]}
    else:
        frame, scheduled, _ = families.load_market(market)
        expected = families.saved_page_hashes(market)
        pages = sorted((families.pilot.DATA / "raw" / market).glob("page_*.json.gz"))
        if not expected or {p.name: sha(p) for p in pages if p.name in expected} != expected:
            raise SystemExit(f"{market} raw pages do not match their admission hashes")
        cost = lambda price: 2 * (.01 + .01)  # noqa: E731
        source = {"raw_pages": len(expected), "page_hashes_checked": True}
    frame = frame[frame.session_end_date <= LAST_DISCOVERY].reset_index(drop=True)
    assert frame.session_end_date.max() <= LAST_DISCOVERY
    return frame, [d for d in scheduled if d <= LAST_DISCOVERY], cost, source


def sessions(frame: pd.DataFrame, scheduled: list[str], cost) -> pd.DataFrame:
    previous = {day: scheduled[i - 1] if i else None for i, day in enumerate(scheduled)}
    rows, last = [], None
    for day, g in frame.groupby("session_end_date", sort=True):
        g = g.reset_index(drop=True)
        assert len(g) == 390
        o, h, l, c = g.open.to_numpy(), g.high.to_numpy(), g.low.to_numpy(), g.close.to_numpy()
        row = {"day": day, "contract": g.selected_contract.iloc[0], "open": o[0], "close": c[-1], "high": h.max(), "low": l.min(),
               "c1000": c[29], "c1530": c[359], "or_hi": h[:15].max(), "or_lo": l[:15].min(), "fh_hi": h[:60].max(), "fh_lo": l[:60].min(),
               "rest_range": h[60:].max() - l[60:].min(), "cost": cost(c[-1]), "prev_close": np.nan}
        if last is not None and previous.get(day) == last["day"] and last["contract"] == row["contract"]:
            row["prev_close"] = last["close"]
        # First close beyond the opening range after 09:45, then where the session ends.
        beyond = np.where((c[15:] > row["or_hi"]) | (c[15:] < row["or_lo"]))[0]
        if len(beyond):
            i = 15 + beyond[0]
            d = 1 if c[i] > row["or_hi"] else -1
            row.update(or_break_dir=d, or_break_px=c[i], or_rejected=bool(row["or_lo"] <= c[-1] <= row["or_hi"]),
                       or_opposite=bool((l[i:] < row["or_lo"]).any() if d == 1 else (h[i:] > row["or_hi"]).any()))
        # First close beyond the first-hour range after 10:30.
        beyond = np.where((c[60:] > row["fh_hi"]) | (c[60:] < row["fh_lo"]))[0]
        if len(beyond):
            i = 60 + beyond[0]
            d = 1 if c[i] > row["fh_hi"] else -1
            row.update(fh_break_dir=d, fh_follow=d * (c[-1] - c[i]))
        r5 = np.diff(np.log(c[4::5]))
        row["r5_var"], row["r30_var"] = float(np.var(r5)), float(np.var(np.diff(np.log(c[29::30]))))
        row["abs30_median"] = float(np.median(np.abs(np.diff(c[29::30]))))
        rows.append(row)
        last = row
    s = pd.DataFrame(rows)
    tr = pd.concat([s.high - s.low, (s.high - s.close.shift()).abs(), (s.low - s.close.shift()).abs()], axis=1).max(axis=1)
    s["atr14"] = tr.rolling(14, min_periods=14).mean().shift()  # prior sessions only
    s["range"] = s.high - s.low
    s["nr7"] = s.range.shift().eq(s.range.shift().rolling(7, min_periods=7).min())
    return s


def t(x) -> dict:
    x = pd.Series(x, dtype=float).dropna()
    n = len(x)
    if n < 10 or x.std() == 0:
        return {"n": n, "mean": float(x.mean()) if n else None, "t": None}
    return {"n": n, "mean": float(x.mean()), "t": float(x.mean() / (x.std() / np.sqrt(n)))}


def summarise(s: pd.DataFrame) -> dict:
    v = s.dropna(subset=["prev_close", "atr14"]).copy()
    r1, rL, rM = np.log(v.c1000 / v.prev_close), np.log(v.close / v.c1530), np.log(v.c1530 / v.c1000)
    cost_bps = (v.cost / v.close * 1e4)
    gap = (v.open - v.prev_close) / v.atr14
    up = v.open > v.prev_close
    filled = np.where(up, v.low <= v.prev_close, v.high >= v.prev_close)
    cont = np.sign(v.open - v.prev_close) * np.log(v.close / v.open) * 1e4
    buckets = pd.cut(gap.abs(), [0, .2, .5, 10], labels=["<0.2 ATR", "0.2-0.5 ATR", ">0.5 ATR"], include_lowest=True)
    fh_rel = (v.fh_hi - v.fh_lo) / v.atr14
    terc = pd.qcut(fh_rel, 3, labels=["low", "mid", "high"])
    fh = v.dropna(subset=["fh_break_dir"])
    orb = v.dropna(subset=["or_break_dir"])
    vr = s.r30_var.mean() / (6 * s.r5_var.mean())
    return {
        "sessions": len(s), "sessions_with_prior": len(v), "first": s.day.iloc[0], "last": s.day.iloc[-1],
        "cost_bps_median": float(cost_bps.median()),
        "A_intraday_momentum": {"corr_first30_last30": float(np.corrcoef(r1, rL)[0, 1]), "corr_first30_midday": float(np.corrcoef(r1, rM)[0, 1]),
                                "sign_agree_last30": float((np.sign(r1) == np.sign(rL)).mean()),
                                "last30_follow_bps": t(np.sign(r1) * rL * 1e4), "midday_follow_bps": t(np.sign(r1) * rM * 1e4),
                                "last30_follow_net_bps": t(np.sign(r1) * rL * 1e4 - cost_bps), "midday_follow_net_bps": t(np.sign(r1) * rM * 1e4 - cost_bps)},
        "B_overnight_gap": {"by_size": {str(b): {"sessions": int((buckets == b).sum()), "fill_rate": float(filled[buckets == b].mean()) if (buckets == b).any() else None,
                                                 "continuation_bps": t(cont[buckets == b])} for b in buckets.cat.categories},
                            "fade_large_gap_net_bps": t(-cont[buckets == ">0.5 ATR"] - cost_bps[buckets == ">0.5 ATR"])},
        "C_compression": {"nr7_next_range_atr": t((v.range / v.atr14)[v.nr7]), "other_range_atr": t((v.range / v.atr14)[~v.nr7]),
                          "rest_over_first_hour_by_tercile": {str(k): float((v.rest_range / (v.fh_hi - v.fh_lo))[terc == k].median()) for k in terc.cat.categories},
                          "fh_break_follow_bps_by_tercile": {str(k): t((fh.fh_follow / fh.close * 1e4)[terc[fh.index] == k]) for k in terc.cat.categories},
                          "fh_break_follow_net_bps": t(fh.fh_follow / fh.close * 1e4 - cost_bps[fh.index])},
        "D_opening_range": {"broken_share": float(len(orb) / len(v)), "rejected_back_inside": float(orb.or_rejected.mean()), "reached_opposite_side": float(orb.or_opposite.mean()),
                            "break_to_close_bps": t(orb.or_break_dir * np.log(orb.close / orb.or_break_px) * 1e4)},
        "E_persistence": {"variance_ratio_30m": float(vr), "trend_day_share": float(((v.close - v.open).abs() / v.range >= .7).mean())},
        "F_cost": {"median_abs_30m_over_cost": float((v.abs30_median / v.cost).median())},
    }


def run() -> None:
    digest = sha(OUT / "SPEC.json")
    if json.loads((OUT / "SPEC.json").read_text()) != json.loads(json.dumps(spec())):
        raise SystemExit("Code no longer matches SPEC.json: stop")
    if not any(r.get("strategy_id") == STRATEGY_ID and r.get("spec_sha256") == digest for r in registry.read_registry()):
        raise SystemExit("Not registered: run --plan first")
    if (OUT / "results.json").exists():
        raise SystemExit("Already ran. It is not rerun.")
    results, sources, frames = {"spec_sha256": digest, "markets": {}}, {}, []
    for market in [*FUTURES, *STOCKS]:
        frame, scheduled, cost, sources[market] = load(market)
        s = sessions(frame, scheduled, cost)
        s.insert(0, "market", market)
        frames.append(s)
        results["markets"][market] = summarise(s)
        print(market, len(s), "sessions", flush=True)
        del frame
    results["sources"] = sources
    pd.concat(frames).to_csv(OUT / "sessions.csv", index=False)
    with (OUT / "results.json").open("x") as handle:
        json.dump(results, handle, indent=2, default=float)
    print("written", OUT / "results.json")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--plan", action="store_true")
    args = parser.parse_args()
    plan() if args.plan else run()
