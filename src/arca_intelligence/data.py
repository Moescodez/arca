"""Chart bars from admitted development snapshots only.

Sources are fixed: futures bindings (hash-checked by `diagnose_htf_study.load_market_binding`)
and the equity pilot snapshots whose SHA-256 is recorded in the pilot admission file. No path,
symbol or date range outside these is accepted, and bars inside a reserved window are refused
even if a snapshot were ever to contain them.
"""
from __future__ import annotations

import hashlib
import json
import sys
import threading
from collections import OrderedDict
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

FUTURES = ("MNQ", "MES", "M2K", "NQ", "ES")
EQUITY_ADMISSION = ROOT / "reports/futures/claude_research/cross_market_pilot_v1/admission.json"
TIMEFRAMES = {"1": 1, "5": 5, "15": 15, "30": 30, "60": 60, "D": 390}
DEFAULT_SESSIONS = {"1": 3, "5": 10, "15": 30, "30": 60, "60": 120, "D": 400}
MAX_SESSIONS = 400
MAX_BARS = 20000
# Single source of truth: src/data_acquisition/protected.py (index family). Owner approved 2026-11-18.
from src.data_acquisition.protected import windows as _protected_windows  # noqa: E402
RESERVED_WINDOWS = _protected_windows("index")
CLASSIFICATION = "DEVELOPMENT DATA. Already studied, so nothing seen here is independent evidence."


class DataRefused(ValueError):
    """The request falls outside the admitted, hash-verified snapshots."""


_frames: "OrderedDict[str, pd.DataFrame]" = OrderedDict()
_lock = threading.Lock()
_sha_cache: dict[tuple[str, float, int], str] = {}


def _sha(path: Path) -> str:
    stat = path.stat()
    key = (str(path), stat.st_mtime, stat.st_size)
    if key not in _sha_cache:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1 << 20), b""):
                digest.update(chunk)
        _sha_cache[key] = digest.hexdigest()
    return _sha_cache[key]


def _equity_admissions() -> dict[str, dict]:
    if not EQUITY_ADMISSION.exists():
        return {}
    body = json.loads(EQUITY_ADMISSION.read_text())
    return {k: v for k, v in body.get("admissions", {}).items() if v.get("eligible") and v.get("snapshot")}


def sources() -> list[dict[str, Any]]:
    """Every chartable market, with provenance. Does not open bars."""
    rows: list[dict[str, Any]] = []
    try:
        import diagnose_htf_study as diagnose
    except Exception as exc:  # pragma: no cover - environment failure
        diagnose = None
        error = str(exc)
    for market in FUTURES:
        if diagnose is None:
            rows.append({"symbol": market, "asset_class": "Futures", "available": False, "reason": error})
            continue
        try:
            info = diagnose.load_market_binding(market)
        except Exception as exc:
            rows.append({"symbol": market, "asset_class": "Futures", "available": False, "reason": str(exc)})
            continue
        rows.append({"symbol": market, "asset_class": "Futures", "available": True,
                     "first_session": info["admitted_sessions"][0], "last_session": info["admitted_sessions"][-1],
                     "sessions": len(info["admitted_sessions"]), "status": info.get("status") or "BOUND_TO_TRADE_FIRST_STUDY",
                     "snapshot": info["snapshot"], "sha256": info["sha256"], "resolution": "1m, regular session, contract specific",
                     "provenance": info.get("source"), "reuse": info.get("reuse")})
    for symbol, info in _equity_admissions().items():
        rows.append({"symbol": symbol, "asset_class": "ETF" if symbol in ("SPY", "SMH", "QQQ", "IWM") else "Equity", "available": True,
                     "first_session": info["first_session"], "last_session": info["last_session"],
                     "sessions": info.get("sessions_all_390"), "status": "ADMITTED (cross-market pilot)",
                     "snapshot": info["snapshot"], "sha256": info["snapshot_sha256"], "resolution": "1m, regular session, unadjusted",
                     "provenance": "Massive REST pages, hashed in cross_market_pilot_v1/admission.json", "reuse": "Studied by the cross-market pilot and M3"})
    return rows


def _resolve(symbol: str) -> tuple[Path, str]:
    if symbol in FUTURES:
        import diagnose_htf_study as diagnose
        try:
            info = diagnose.load_market_binding(symbol)
        except ValueError as exc:
            raise DataRefused(str(exc)) from exc
        return ROOT / info["snapshot"], info["sha256"]
    equity = _equity_admissions()
    if symbol in equity:
        info = equity[symbol]
        path = ROOT / info["snapshot"]
        if not path.exists():
            raise DataRefused(f"{symbol} snapshot is not on disk")
        if _sha(path) != info["snapshot_sha256"]:
            raise DataRefused(f"{symbol} snapshot failed its hash check")
        return path, info["snapshot_sha256"]
    raise DataRefused(f"{symbol} is not an admitted market")


def _frame(symbol: str) -> tuple[pd.DataFrame, str]:
    path, sha = _resolve(symbol)
    key = f"{symbol}:{sha}"
    with _lock:
        if key in _frames:
            _frames.move_to_end(key)
            return _frames[key], sha
        frame = pd.read_pickle(path)
        frame = frame[["session_end_date", "open", "high", "low", "close", "volume", "bar_start_et", "selected_contract"]].copy()
        frame["session_end_date"] = frame["session_end_date"].astype(str)
        for start, end, reason in RESERVED_WINDOWS:
            if ((frame.session_end_date >= start) & (frame.session_end_date <= end)).any():
                raise DataRefused(f"{symbol} snapshot overlaps a protected window ({reason}). Not served.")
        frame = frame.sort_values("bar_start_et").reset_index(drop=True)
        _frames[key] = frame
        while len(_frames) > 3:
            _frames.popitem(last=False)
        return frame, sha


def _wall_clock_seconds(stamps: pd.Series) -> pd.Series:
    """Exchange wall-clock time (ET) encoded as UTC seconds, so the chart axis reads in ET."""
    naive = stamps.dt.tz_localize(None)
    return (naive - pd.Timestamp("1970-01-01")) // pd.Timedelta(seconds=1)


def aggregate(frame: pd.DataFrame, minutes: int) -> pd.DataFrame:
    """Session-anchored OHLCV. A bar is labelled by its start and contains only that session's minutes."""
    if minutes == 1:
        out = frame.copy()
        out["start"] = out["bar_start_et"]
    else:
        out = frame.copy()
        session_open = out.groupby("session_end_date")["bar_start_et"].transform("min")
        offset = ((out["bar_start_et"] - session_open) // pd.Timedelta(minutes=1)) // minutes * minutes
        out["start"] = session_open + pd.to_timedelta(offset, unit="m")
        out = (out.groupby(["session_end_date", "start"], sort=True)
                  .agg(open=("open", "first"), high=("high", "max"), low=("low", "min"), close=("close", "last"),
                       volume=("volume", "sum"), minutes=("open", "size"), selected_contract=("selected_contract", "last"))
                  .reset_index())
    return out


def bars(symbol: str, timeframe: str = "5", sessions: int | None = None, end_session: str | None = None) -> dict[str, Any]:
    if timeframe not in TIMEFRAMES:
        raise DataRefused(f"Timeframe must be one of {', '.join(TIMEFRAMES)}")
    count = DEFAULT_SESSIONS[timeframe] if sessions is None else int(sessions)
    if not 1 <= count <= MAX_SESSIONS:
        raise DataRefused(f"sessions must be between 1 and {MAX_SESSIONS}")
    if end_session is not None:
        try:
            date.fromisoformat(end_session)
        except ValueError as exc:
            raise DataRefused("end_session must be YYYY-MM-DD") from exc
    frame, sha = _frame(symbol)
    all_sessions = sorted(frame.session_end_date.unique())
    if end_session is not None:
        all_sessions = [s for s in all_sessions if s <= end_session]
        if not all_sessions:
            raise DataRefused("No admitted session on or before end_session")
    chosen = all_sessions[-count:]
    window = frame[frame.session_end_date.isin(chosen)]
    out = aggregate(window, TIMEFRAMES[timeframe])
    if len(out) > MAX_BARS:
        raise DataRefused(f"Request would return {len(out)} bars; the limit is {MAX_BARS}. Use fewer sessions or a higher timeframe.")
    times = _wall_clock_seconds(out["start"])
    rows = [{"time": int(t), "open": float(o), "high": float(h), "low": float(l), "close": float(c), "volume": float(v), "session": s}
            for t, o, h, l, c, v, s in zip(times, out.open, out.high, out.low, out.close, out.volume, out.session_end_date)]
    return {"symbol": symbol, "timeframe": timeframe, "sessions": chosen[0:1] + chosen[-1:], "session_count": len(chosen),
            "available_sessions": {"first": frame.session_end_date.iloc[0], "last": frame.session_end_date.iloc[-1]},
            "time_basis": "America/New_York wall clock encoded as UTC epoch seconds", "snapshot_sha256": sha,
            "bars": rows, "classification": CLASSIFICATION}
