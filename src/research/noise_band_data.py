"""Hash-pinned loaders for NOISEBAND-NQ-v1 (arms T1, T3, T4). Each loader:
- calls the protected-window guard before reading;
- checks the file's sha256 against the value pinned at the freeze;
- returns regular-hours `SessionBars` (09:30-15:59 ET bar starts) in session order, plus provenance.

Nothing here computes a signal or an outcome.
"""
from __future__ import annotations

import hashlib
from datetime import date
from pathlib import Path
from typing import Dict, List, Tuple

import pandas as pd

from src.backtest.replay_market_next_open import SessionBars
from src.data_acquisition.protected import assert_permitted

ROOT = Path(__file__).resolve().parents[2]

SOURCES = {
    "T1_A": {"path": "data/futures/ema50_reclaim_development_20241101_20250314/admitted/NQ_common_rth.pkl.gz",
             "sha256": "a511b718999eee0035bab77d17acc44644fc0de2f0a03d9dceaae30b0bd02f95",
             "window": ("2024-11-01", "2025-03-14")},
    "T1_B": {"path": "reports/futures/trade_first/v1/inputs/NQ_development.pkl.gz",
             "sha256": "425516653201f4c8a31328d4a008d2fc82c010cd22538ab79e820a9c0891538e",
             "window": ("2025-03-17", "2026-01-01"),
             "binding": "reports/futures/trade_first/v1/DATA_BINDINGS.json (NQ)"},
    "T3": {"path": "data/futures/nq_hist_2010_2018_v1/admitted/NQ_rth_2010-06-07_2014-12-31.csv.gz",
           "sha256": None,  # pinned from reports/research/noise_band_v1/ADMISSION_NQ_2010_2014.json at the freeze
           "window": ("2010-06-07", "2014-12-31"),
           "admission": "reports/research/noise_band_v1/ADMISSION_NQ_2010_2014.json"},
    "T4": {"path": "reports/research/c1_hist_b_v1/inputs/canonical_bars.csv.gz",
           "sha256": "417631fe2109c97e88711b3817a7334e83734107292a67d153916749b6863715",
           "window": ("2019-05-06", "2022-10-21"),
           "admission": "reports/research/c1_hist_b_v1/ADMISSION_v2.json"},
}
T1_EXCLUDED = ("2026-01-02",)  # listed as the first sealed index day in the TradingView-first plan


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _check(key: str, pinned: Dict[str, str]) -> Path:
    src = SOURCES[key]
    lo, hi = src["window"]
    assert_permitted("NQ", date.fromisoformat(lo), date.fromisoformat(hi))
    p = ROOT / src["path"]
    want = pinned.get(key) or src["sha256"]
    if not want:
        raise ValueError(f"{key}: no pinned sha256")
    got = _sha(p)
    if got != want:
        raise ValueError(f"{key}: sha256 {got[:12]} does not match pinned {want[:12]}")
    return p


def _to_sessions(df: pd.DataFrame, lo: str, hi: str) -> List[SessionBars]:
    df = df[(df.session >= lo) & (df.session <= hi) & (~df.session.isin(T1_EXCLUDED))]
    df = df[(df.minute >= 570) & (df.minute <= 959)].sort_values(["session", "minute"], kind="mergesort")
    if df.duplicated(["session", "minute"]).any():
        raise ValueError("duplicate session minutes")
    out = []
    for s, g in df.groupby("session", sort=True):
        contracts = g.contract.unique()
        if len(contracts) != 1:
            raise ValueError(f"{s}: more than one contract in a session")
        out.append(SessionBars(s, g.minute.tolist(), g.open.tolist(), g.high.tolist(), g.low.tolist(), g.close.tolist(),
                               g.volume.astype(float).tolist(), str(contracts[0])))
    return out


def _from_et(df: pd.DataFrame, et_col: str) -> pd.DataFrame:
    et = df[et_col]
    if not str(et.dt.tz) == "America/New_York":
        et = et.dt.tz_convert("America/New_York")
    return pd.DataFrame({"session": df.session_end_date.astype(str), "minute": (et.dt.hour * 60 + et.dt.minute).astype(int),
                         "open": df.open, "high": df.high, "low": df.low, "close": df.close, "volume": df.volume,
                         "contract": df.selected_contract.astype(str)})


def load(arm: str, pinned: Dict[str, str] | None = None) -> Tuple[List[SessionBars], Dict]:
    pinned = pinned or {}
    if arm == "T1":
        frames, prov = [], {}
        for key in ("T1_A", "T1_B"):
            p = _check(key, pinned)
            frames.append(_from_et(pd.read_pickle(p), "bar_start_et"))
            prov[key] = {"path": SOURCES[key]["path"], "sha256": _sha(p)}
        df = pd.concat(frames, ignore_index=True)
        return _to_sessions(df, "2024-11-01", "2026-01-01"), prov
    if arm == "T3":
        p = _check("T3", pinned)
        d = pd.read_csv(p)
        df = pd.DataFrame({"session": d.session_end_date.astype(str), "minute": d.minute.astype(int), "open": d.open,
                           "high": d.high, "low": d.low, "close": d.close, "volume": d.volume,
                           "contract": d.selected_contract.astype(str)})
        return _to_sessions(df, *SOURCES["T3"]["window"]), {"T3": {"path": SOURCES["T3"]["path"], "sha256": _sha(p)}}
    if arm == "T4":
        p = _check("T4", pinned)
        d = pd.read_csv(p)
        d["et"] = pd.to_datetime(d.window_start, utc=True).dt.tz_convert("America/New_York")
        return _to_sessions(_from_et(d, "et"), *SOURCES["T4"]["window"]), {"T4": {"path": SOURCES["T4"]["path"], "sha256": _sha(p)}}
    raise ValueError(f"unknown arm {arm}")


def structure(sessions: List[SessionBars]) -> Dict:
    """Outcome-blind structure summary: counts only, no prices."""
    rolls = sum(1 for a, b in zip(sessions, sessions[1:]) if a.contract != b.contract)
    return {"sessions": len(sessions), "first": sessions[0].session if sessions else None,
            "last": sessions[-1].session if sessions else None, "rows": sum(len(s.minutes) for s in sessions),
            "sessions_without_0930": sum(1 for s in sessions if not s.minutes or s.minutes[0] != 570),
            "sessions_short_of_390": sum(1 for s in sessions if len(s.minutes) < 390),
            "min_minutes": min((len(s.minutes) for s in sessions), default=None), "rolls": rolls}
