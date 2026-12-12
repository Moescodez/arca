"""Live system operations checks for the Supervisor status board."""

from __future__ import annotations

import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[2]


def _check(
    name: str,
    *,
    ok: bool,
    unconfigured: bool = False,
    detail: str = "",
    why: str = "",
    fix: str = "",
) -> Dict[str, Any]:
    if unconfigured:
        status = "unconfigured"
    elif ok:
        status = "ok"
    else:
        status = "fail"
    return {
        "name": name,
        "status": status,
        "detail": detail,
        "why": why,
        "fix": fix,
    }


def _resolve_data_root() -> tuple[Path, str]:
    railway = Path("/app/data")
    if railway.is_dir():
        return railway, "Railway (/app/data)"
    from src.app.storage import runtime_path

    local = runtime_path(ROOT / "data")  # THESIQ_DATA_DIR moves it when set
    return local, "local (data/)"


def check_market_data_connection() -> Dict[str, Any]:
    """yfinance live smoke — fetch a single benchmark bar."""
    try:
        import yfinance as yf

        frame = yf.download("SPY", period="5d", progress=False, threads=False)
        ok = frame is not None and not getattr(frame, "empty", True)
        if ok:
            return _check(
                "Market Data Connection",
                ok=True,
                detail="yfinance returned SPY OHLCV (5d window).",
            )
        return _check(
            "Market Data Connection",
            ok=False,
            detail="yfinance returned empty data for SPY.",
            why="Yahoo Finance may be rate-limiting, offline, or blocked on this host.",
            fix="Wait ~15 minutes and retry · verify outbound HTTPS · python main.py test",
        )
    except Exception as exc:
        return _check(
            "Market Data Connection",
            ok=False,
            detail=f"yfinance check failed: {type(exc).__name__}",
            why="The market data client could not download benchmark bars.",
            fix="pip install yfinance · check network · python main.py test",
        )


def check_indicators_engine() -> Dict[str, Any]:
    """pandas/numpy compile + simple indicator smoke."""
    try:
        import numpy as np
        import pandas as pd

        rng = np.random.default_rng(42)
        closes = pd.Series(100 + np.cumsum(rng.normal(0, 1, 60)))
        delta = closes.diff()
        gain = delta.clip(lower=0).rolling(14).mean()
        loss = (-delta.clip(upper=0)).rolling(14).mean()
        rs = gain / loss.replace(0, np.nan)
        rsi = 100 - (100 / (1 + rs))
        last_rsi = float(rsi.iloc[-1])
        if not np.isfinite(last_rsi):
            raise ValueError("RSI smoke returned non-finite value")
        return _check(
            "Technical Indicators Engine",
            ok=True,
            detail=f"pandas/numpy RSI smoke OK (RSI≈{last_rsi:.1f}).",
        )
    except Exception as exc:
        return _check(
            "Technical Indicators Engine",
            ok=False,
            detail=f"Indicator smoke failed: {type(exc).__name__}",
            why="pandas/numpy indicator pipeline cannot compute on this runtime.",
            fix="pip install pandas numpy · activate .venv · python main.py test",
        )


def check_persistent_storage() -> Dict[str, Any]:
    """Verify research data directory is writable (Railway vs local)."""
    data_root, label = _resolve_data_root()
    probe_dir = data_root
    probe_dir.mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.NamedTemporaryFile(mode="w", dir=probe_dir, delete=True) as tmp:
            tmp.write("ok")
            tmp.flush()
        return _check(
            "SSD Storage / Persistent Volume",
            ok=True,
            detail=f"Writable data root: {label}",
        )
    except OSError as exc:
        return _check(
            "SSD Storage / Persistent Volume",
            ok=False,
            detail=f"Cannot write to {data_root}: {exc}",
            why="Research artifacts require a persistent writable volume.",
            fix="Mount /app/data on Railway · ensure data/ is writable locally · chmod u+w data/",
        )


def check_alerts_dispatcher() -> Dict[str, Any]:
    """Discord / Telegram env configuration."""
    discord = bool(os.environ.get("DISCORD_WEBHOOK_URL", "").strip())
    telegram = bool(
        os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
        and os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    )
    channels: List[str] = []
    if discord:
        channels.append("Discord")
    if telegram:
        channels.append("Telegram")
    if channels:
        return _check(
            "Alerts Dispatcher",
            ok=True,
            detail=f"Configured: {', '.join(channels)}",
        )
    return _check(
        "Alerts Dispatcher",
        ok=False,
        unconfigured=True,
        detail="No Discord webhook or Telegram bot/chat configured.",
        why="Outbound alert channels are optional but unset — supervisor cannot push notifications.",
        fix="Set DISCORD_WEBHOOK_URL and/or TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID in .env",
    )


def run_system_operations_status(*, live_market_check: bool = True) -> Dict[str, Any]:
    """Run all operational checks for the Supervisor panel."""
    checks: List[Dict[str, Any]] = [
        check_indicators_engine(),
        check_persistent_storage(),
        check_alerts_dispatcher(),
    ]
    if live_market_check:
        checks.insert(0, check_market_data_connection())
    else:
        checks.insert(
            0,
            _check(
                "Market Data Connection",
                ok=True,
                detail="Skipped live yfinance check (offline mode).",
            ),
        )

    failing = [c for c in checks if c["status"] == "fail"]
    unconfigured = [c for c in checks if c["status"] == "unconfigured"]
    overall = "ok"
    if failing:
        overall = "fail"
    elif unconfigured:
        overall = "warn"

    return {
        "title": "System Operations Status",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "overall": overall,
        "checks": checks,
        "research_only": True,
    }
