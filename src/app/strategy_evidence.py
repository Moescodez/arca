"""Read-only view of the completed trade-first development library.

Serves saved results only: it runs no backtest and reads no validation or
holdout partition. Every file is checked against the sealed CHECKSUMS manifest
and a mismatch fails closed rather than rendering altered numbers.
"""
from __future__ import annotations

import csv
from datetime import datetime
from functools import lru_cache
import hashlib
import json
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import RedirectResponse
import numpy as np

from src.app.research_investigation import router as investigation_router
from src.app.tradingview_packets import router as packets_router

ROOT = Path(__file__).resolve().parents[2]
LIBRARY = ROOT / "reports/futures/trade_first"
RESULT_ROOTS = {"MNQ": "micro_extension_v1/results", "MES": "micro_extension_v1/results",
                "M2K": "v1/results", "NQ": "v1/results", "ES": "v1/results"}
C1_EVALUATION_RECEIPT = LIBRARY / "mnq_c1_independent_evaluation/primary_check_v4/VERIFICATION_RECEIPT.json"
TIERS = {"base": "slip1", "stress": "slip3"}
SCOPE = {
    "classification": "EXPLORATORY_DEVELOPMENT",
    "window": "2025-04-14 to 2026-01-02",
    "independently_validated": False,
    "native_parity_established": False,
    "simulated": True,
    "broker_execution_enabled": False,
    "note": "Simulated development results on data already studied. Not realized earnings and not independent validation.",
}

router = APIRouter()
router.include_router(investigation_router)
router.include_router(packets_router)


class EvidenceIntegrityError(RuntimeError):
    pass


@lru_cache(maxsize=1)
def _manifest() -> dict[str, str]:
    return json.loads((LIBRARY / "CHECKSUMS.json").read_text())["files"]


def _verified(path: Path) -> Path:
    expected = _manifest().get(path.relative_to(ROOT).as_posix())
    if expected is None or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise EvidenceIntegrityError(f"checksum failure: {path.relative_to(ROOT)}")
    return path


def _rows(path: Path) -> list[dict[str, str]]:
    with _verified(path).open(newline="") as handle:
        return list(csv.DictReader(handle))


def _number(value: str | None) -> float | None:
    if value in (None, ""):
        return None
    return float(value)


def _summary(row: dict[str, str]) -> dict:
    trades = int(row["trades"])
    return {
        "id": row["identifier"], "product": row["product"], "config": row["config"], "setup": row["setup_name"],
        "trades": trades, "sessions": int(row["distinct_sessions"]),
        "stress_trades": int(row["stress_trades"]),
        "net": float(row["net_profit"]), "stress_net": float(row["stress_net_profit"]),
        "profit_factor": _number(row["profit_factor"]), "stress_profit_factor": _number(row["stress_profit_factor"]),
        "expectancy": _number(row["average_expectancy"]), "net_r": _number(row["average_net_r"]),
        "intrabar_drawdown": float(row["intrabar_max_drawdown_upper_bound"]),
        "stress_intrabar_drawdown": float(row["stress_max_drawdown_upper"]),
        "worst_streak": int(row["worst_losing_streak"]),
        "mll": row["topstep_mll_status"], "stress_mll": row["stress_mll"],
        "bootstrap_p": _number(row["bootstrap_p"]), "holm_p": _number(row["holm_p_40"]),
        "ci_low": _number(row["mean_daily_ci_low"]), "ci_high": _number(row["mean_daily_ci_high"]),
        "qualified": row["qualified_historical_candidate"] == "True",
        "failed_gates": [gate for gate in row["failed_gates"].split("|") if gate],
        "evidence_status": row["evidence_status"],
    }


@lru_cache(maxsize=1)
def library() -> dict:
    rows = _rows(LIBRARY / "RESEARCH_LEADERBOARD.csv")
    strategies = [_summary(row) for row in rows]
    return {"scope": SCOPE, "strategies": strategies, "registered": len(strategies),
            "positive_both": sum(s["net"] > 0 and s["stress_net"] > 0 for s in strategies),
            "qualified": sum(s["qualified"] for s in strategies),
            "no_fills": sum(s["trades"] == 0 for s in strategies),
            "c1_independent_evaluation": json.loads(C1_EVALUATION_RECEIPT.read_text())["status"]}


def _lookup(identifier: str) -> dict:
    for strategy in library()["strategies"]:
        if strategy["id"] == identifier:
            return strategy
    raise KeyError(identifier)


def _tier(strategy: dict, tier: str) -> dict:
    folder = LIBRARY / RESULT_ROOTS[strategy["product"]] / strategy["product"] / strategy["config"] / TIERS[tier]
    metrics = json.loads(_verified(folder / "metrics.json").read_text())
    sessions = _rows(folder / "sessions.csv")
    marks: dict[str, tuple[float, float, float, float]] = {}
    peak_close = peak_high = minute_close_dd = intrabar_dd = 0.0
    for mark in _rows(folder / "equity.csv"):
        close, low, high = float(mark["close_equity"]), float(mark["possible_minimum"]), float(mark["possible_maximum"])
        peak_close, peak_high = max(peak_close, close), max(peak_high, high)
        minute_close_dd, intrabar_dd = max(minute_close_dd, peak_close - close), max(intrabar_dd, peak_high - low)
        worst_close, worst_low, *_ = marks.get(mark["session"], (0.0, 0.0))
        marks[mark["session"]] = (max(worst_close, peak_close - close), max(worst_low, peak_high - low), peak_close, peak_high)
    curve = []
    peak_close = peak_high = 0.0
    for row in sessions:
        equity = float(row["cumulative_net"])
        if row["session"] in marks:
            worst_close, worst_low, peak_close, peak_high = marks[row["session"]]
        else:
            # No position this session: the account stays underwater at its last equity.
            worst_close, worst_low = max(peak_close - equity, 0.0), max(peak_high - equity, 0.0)
        curve.append({"session": row["session"], "net": float(row["net_pnl"]), "equity": equity,
                      "trades": int(row["trades"]), "drawdown_close": -worst_close, "drawdown_intrabar": -worst_low})
    trades = []
    for row in _rows(folder / "trades.csv"):
        entry, exit_ = datetime.fromisoformat(row["entry_time"]), datetime.fromisoformat(row["exit_time"])
        # Excursions in R from the saved 1-minute lower bounds. Older runs did not record them.
        risk = abs(float(row["entry"]) - float(row["initial_stop"])) if row.get("initial_stop") else 0.0
        mae, mfe = _number(row.get("mae_lower_points")), _number(row.get("mfe_lower_points"))
        trades.append({"session": row["session"], "direction": int(row["direction"]), "contract": row["contract"],
                       "entry_time": row["entry_time"], "exit_time": row["exit_time"],
                       "entry": float(row["entry"]), "exit": float(row["exit"]), "reason": row["exit_reason"],
                       "quantity": int(row["quantity"]), "net": float(row["net_pnl"]), "fees": float(row["fees"]),
                       "net_r": float(row["net_r"]), "regime": row["volatility_regime"],
                       "minutes": (exit_ - entry).total_seconds() / 60,
                       "mae_r": mae / risk if mae is not None and risk else None,
                       "mfe_r": mfe / risk if mfe is not None and risk else None})
    months: dict[str, dict] = {}
    for row in curve:
        month = months.setdefault(row["session"][:7], {"month": row["session"][:7], "net": 0.0, "trades": 0})
        month["net"] += row["net"]
        month["trades"] += row["trades"]
    return {"metrics": metrics, "curve": curve, "trades": trades, "months": list(months.values()),
            "reconciled_drawdown": {"minute_close": minute_close_dd, "intrabar": intrabar_dd}}


@lru_cache(maxsize=48)
def strategy_detail(identifier: str) -> dict:
    strategy = _lookup(identifier)
    detail = {"summary": strategy, "scope": SCOPE}
    if strategy["trades"] == 0 and strategy["stress_trades"] == 0:
        detail["tiers"] = None
        detail["empty_reason"] = "No risk-eligible fills. This is not a break-even result."
        return detail
    detail["tiers"] = {tier: _tier(strategy, tier) for tier in TIERS}
    return detail


@lru_cache(maxsize=1)
def overlap() -> dict:
    """Daily P&L overlap of configurations positive under both cost tiers.

    Selection on the same sample makes this descriptive only; it is not a tested
    portfolio, and sizes are as registered rather than risk-normalized.
    """
    chosen = [s for s in library()["strategies"] if s["net"] > 0 and s["stress_net"] > 0]
    series = {s["id"]: {row["session"]: float(row["net_pnl"]) for row in _rows(
        LIBRARY / RESULT_ROOTS[s["product"]] / s["product"] / s["config"] / "slip3/sessions.csv")} for s in chosen}
    ids = list(series)
    sessions = sorted(set.intersection(*(set(v) for v in series.values())))
    matrix = np.array([[series[i][day] for day in sessions] for i in ids])
    cells = []
    for a, left in enumerate(ids):
        for b, right in enumerate(ids):
            active = (matrix[a] != 0) | (matrix[b] != 0)
            both_lost = int(((matrix[a] < 0) & (matrix[b] < 0)).sum())
            correlation = float(np.corrcoef(matrix[a][active], matrix[b][active])[0, 1]) if active.sum() > 2 else None
            cells.append({"row": left, "column": right, "correlation": correlation, "both_lost": both_lost,
                          "active_sessions": int(active.sum())})
    return {"ids": ids, "cells": cells, "sessions": len(sessions), "tier": "stress",
            "note": "Descriptive only. These configurations were selected on the same sample, and MNQ-C2 is C1 with an added filter."}


@router.get("/research/futures/evidence", include_in_schema=False)
def page():
    return RedirectResponse("/terminal#strategies", status_code=302)


@router.get("/api/futures-research/evidence")
def evidence_library():
    try:
        return library()
    except EvidenceIntegrityError as exc:
        raise HTTPException(409, str(exc))


@router.get("/api/futures-research/evidence/overlap")
def evidence_overlap():
    try:
        return overlap()
    except EvidenceIntegrityError as exc:
        raise HTTPException(409, str(exc))


@router.get("/api/futures-research/evidence/{identifier}")
def evidence_detail(identifier: str):
    try:
        return strategy_detail(identifier)
    except KeyError:
        raise HTTPException(404, "Unknown strategy")
    except EvidenceIntegrityError as exc:
        raise HTTPException(409, str(exc))
