"""Synthetic, hash-bound saved-artifact snapshots for relationship and FORGE tests.

These tests used to read the live, gitignored
``data/research/companies/<SYM>/strategy_backtests.json`` artifacts, the real
price CSVs they bind and the live prospective ledgers.  Automated refresh jobs
rewrite those files, so a test run could freeze ``AS_OF`` at import and then
see an artifact observed after it (a data race), and a fresh checkout has none
of them.

Two builders write a self-contained project root under ``tmp_path`` instead.
Prices are deterministic synthetic bars (no vendor data); nothing depends on
live data, and every observation time is fixed.

* :func:`build_relationship_snapshot` writes, per symbol, a CSV and a minimal
  ``strategy_backtests`` manifest that binds it by path and SHA-256. That is
  all the relationship audit reads.
* :func:`build_forge_snapshot` builds on it and replaces QQQ with an artifact
  produced by the real pattern-backtest pipeline
  (``refresh_pattern_backtests_for_ticker``) on synthetic bars, with no
  network.  It then reproduces the conditions the FORGE tests assert:
  a shadow candidate registered through the real writer, followed by an
  artifact whose frozen ``pattern_backtester.py`` hash no longer matches the
  source (so the strategy is stale and the regime diagnostic reports drift).
"""

from __future__ import annotations

import hashlib
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]

SYMBOLS = ("QQQ", "NVDA", "SPY", "AMD")

# Every artifact is observed at this instant; the last bar is the Friday before.
OBSERVED_AT = "2026-11-02T14:00:00+00:00"
LAST_SESSION = "2026-10-30"
SESSIONS = 1260  # about five years, the pipeline's default period

# ``as_of`` values at or after the observation; earlier ones must fail closed.
AS_OF_TIMESTAMP = "2026-11-02T23:59:59+00:00"
AS_OF_DATE = "2026-11-02"
BEFORE_OBSERVATION_DATE = "2026-10-20"

# The shadow candidate is registered after observation, before AS_OF.
SHADOW_REGISTERED_AT = "2026-11-02T15:00:00+00:00"
DRIFTED_IMPLEMENTATION = "src/backtest/pattern_backtester.py"

# Daily-return betas to a shared market factor, so the pairs are correlated.
_BETA = {"SPY": 1.0, "QQQ": 1.2, "NVDA": 1.8, "AMD": 1.7}
_START_PRICE = {"SPY": 300.0, "QQQ": 250.0, "NVDA": 40.0, "AMD": 80.0}


def synthetic_frame(symbol: str) -> pd.DataFrame:
    """Deterministic daily OHLCV bars for ``symbol`` (naive session-date index)."""
    dates = pd.bdate_range(end=LAST_SESSION, periods=SESSIONS)
    market = np.random.default_rng(20261102).normal(0.0004, 0.012, len(dates))
    seed = int(hashlib.sha256(symbol.encode()).hexdigest()[:8], 16)
    rng = np.random.default_rng(seed)
    returns = _BETA[symbol] * market + rng.normal(0.0, 0.01, len(dates))
    close = _START_PRICE[symbol] * np.exp(np.cumsum(returns))
    open_ = close * (1 - rng.normal(0.0, 0.003, len(dates)))
    high = np.maximum(open_, close) * (1 + np.abs(rng.normal(0.0, 0.004, len(dates))))
    low = np.minimum(open_, close) * (1 - np.abs(rng.normal(0.0, 0.004, len(dates))))
    volume = rng.integers(1_000_000, 50_000_000, len(dates)).astype(float)
    return pd.DataFrame(
        {"Open": open_, "High": high, "Low": low, "Close": close, "Volume": volume},
        index=pd.DatetimeIndex(dates, name="Date"),
    )


def _companies(root: Path, symbol: str) -> Path:
    return root / "data" / "research" / "companies" / symbol / "strategy_backtests.json"


def _write_minimal_artifact(root: Path, symbol: str) -> None:
    frame = synthetic_frame(symbol)
    csv_bytes = frame.to_csv(float_format="%.17g").encode("utf-8")
    csv_sha = hashlib.sha256(csv_bytes).hexdigest()
    csv_path = root / "reports" / "backtests" / symbol / "inputs" / f"{csv_sha}.csv"
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    csv_path.write_bytes(csv_bytes)
    sessions = [day.date().isoformat() for day in frame.index]
    manifest = {
        "ticker": symbol,
        "fetched_at": OBSERVED_AT,
        "updated_at": OBSERVED_AT,
        "input_snapshot": {
            "path": str(csv_path),
            "sha256": csv_sha,
            "index_timezone": None,
            "read_csv_float_precision": "round_trip",
        },
        "data_provenance": {
            f"{symbol}:1d": {
                "source": "synthetic_test_fixture",
                "bars": len(sessions),
                "first_bar": sessions[0],
                "last_bar": sessions[-1],
                "last_completed_session": sessions[-1],
                "bar_completeness_checked_at": OBSERVED_AT,
                "data_hash": csv_sha,
            }
        },
    }
    path = _companies(root, symbol)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def build_relationship_snapshot(root: Path) -> Path:
    """Write minimal bound artifacts for every symbol; return the resolved root."""
    # Resolve first: the pipeline stores absolute snapshot paths, and macOS
    # temp dirs sit behind the /tmp -> /private/tmp symlink.
    root = Path(root).resolve()
    for symbol in SYMBOLS:
        _write_minimal_artifact(root, symbol)
    return root


def _write_pipeline_artifact(root: Path, symbol: str) -> Path:
    """Run the real pattern-backtest writer on synthetic bars into ``root``."""
    from src.backtest import pattern_backtester
    from src.data.datafill import refresh_pattern_backtests as refresh
    from src.research import ticker_data

    frame = synthetic_frame(symbol)
    observed = datetime.fromisoformat(OBSERVED_AT).astimezone(timezone.utc)

    class _SyntheticFetcher:
        def get_data(self, ticker: str, period: str, interval: str) -> pd.DataFrame:
            if ticker != symbol or interval != "1d":
                raise AssertionError(f"unexpected fetch {ticker} {period} {interval}")
            return frame.copy()

    class _OfflineEngine(pattern_backtester.PatternBacktestEngine):
        def __init__(self, *args, **kwargs):
            kwargs.setdefault("fetcher", _SyntheticFetcher())
            kwargs.setdefault("now_provider", lambda: observed)
            super().__init__(*args, **kwargs)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(pattern_backtester, "PatternBacktestEngine", _OfflineEngine)
        patch.setattr(refresh, "ROOT", root)
        patch.setattr(refresh, "BACKTEST_CACHE", root / "data" / "cache" / "backtests")
        patch.setattr(ticker_data, "COMPANIES_ROOT", root / "data" / "research" / "companies")
        result = refresh.refresh_pattern_backtests_for_ticker(symbol, safe=False, period="5y")
    if result.get("status") != "OK":
        raise AssertionError(f"synthetic pipeline run failed: {result.get('error')}")

    path = _companies(root, symbol)
    artifact = json.loads(path.read_text(encoding="utf-8"))
    artifact["fetched_at"] = artifact["updated_at"] = OBSERVED_AT
    artifact["data_provenance"][f"{symbol}:1d"]["source"] = "synthetic_test_fixture"
    path.write_text(json.dumps(artifact, indent=2, default=str), encoding="utf-8")
    return path


def build_forge_snapshot(root: Path) -> Path:
    """Write a FORGE-ready root: relationship artifacts plus a pipeline QQQ."""
    from src.data.datafill.refresh_pattern_backtests import STRATEGY_IMPLEMENTATION_PATHS
    from src.research.prospective_validation import register_shadow_candidate

    root = build_relationship_snapshot(root)
    # Tracked code and config that the verifiers hash or read under the root.
    for relative in (*STRATEGY_IMPLEMENTATION_PATHS, "configs/vp_manifest.json"):
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REPO_ROOT / relative, target)

    shutil.rmtree(root / "reports" / "backtests" / "QQQ")
    artifact_path = _write_pipeline_artifact(root, "QQQ")
    register_shadow_candidate(
        "QQQ",
        artifact_path,
        selection_reason="Synthetic fixture candidate registered for FORGE tests.",
        root=root,
        _testing_registration_now=SHADOW_REGISTERED_AT,
    )
    # The saved backtest now claims an implementation that differs from both
    # the current source and the registered candidate.
    artifact = json.loads(artifact_path.read_text(encoding="utf-8"))
    artifact["validation"]["implementation_hashes"][DRIFTED_IMPLEMENTATION] = (
        hashlib.sha256(b"earlier pattern_backtester.py").hexdigest()
    )
    artifact_path.write_text(json.dumps(artifact, indent=2, default=str), encoding="utf-8")
    return root
