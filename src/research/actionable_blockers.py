"""FIX-READINESS1 — Actionable blocker explanations with fix commands."""

from __future__ import annotations

from typing import Any, Dict, List, Tuple

BLOCKER_CATALOG: Dict[str, Dict[str, str]] = {
    "price_data_status_bad_data": {
        "title": "BAD_DATA price/OHLCV",
        "cause": "Latest close missing/stale, price sanity mismatch, or malformed OHLCV.",
        "next_command": "python main.py diagnose-price-data --tickers PLTR AMD NVDA META TSLA --latest",
        "fix_command": "python main.py datafill-run --tickers PLTR AMD NVDA META TSLA --safe --fast",
    },
    "classification_avoid": {
        "title": "Classification Avoid",
        "cause": "Research classification marks name as Avoid — desk evidence weak.",
        "next_command": "python main.py company-research-ai-run --ticker TICKER --safe",
        "fix_command": "python main.py full-cycle-run --tickers TICKER --safe --fast",
    },
    "BAD_RISK": {
        "title": "Risk gate failed",
        "cause": "Risk plan incomplete, R/R below minimum, or data_status blocked risk.",
        "next_command": "python main.py build-risk-plans --tickers PLTR AMD NVDA META TSLA --latest",
        "fix_command": "python main.py diagnose-price-data --tickers TICKER --latest",
    },
    "backtest_INSUFFICIENT": {
        "title": "Backtest insufficient sample",
        "cause": "Pattern backtest sample size below required threshold.",
        "next_command": "python main.py diagnose-backtest-coverage --tickers PLTR AMD NVDA META TSLA --latest",
        "fix_command": "python main.py refresh-pattern-backtests --tickers TICKER --safe",
    },
    "missing_target": {
        "title": "Target missing",
        "cause": "Risk plan not built or no valid resistance/pattern/ATR target found.",
        "next_command": "python main.py build-risk-plans --tickers PLTR AMD NVDA META TSLA --latest",
        "fix_command": "python main.py build-risk-plans --ticker TICKER --latest",
    },
    "missing_invalidation": {
        "title": "Invalidation missing",
        "cause": "No valid support/pattern failure/ATR invalidation for actionable bias.",
        "next_command": "python main.py build-risk-plans --tickers PLTR AMD NVDA META TSLA --latest",
        "fix_command": "python main.py build-risk-plans --ticker TICKER --latest",
    },
    "missing_rr": {
        "title": "R/R missing",
        "cause": "Target or invalidation missing — cannot compute risk/reward.",
        "next_command": "python main.py build-risk-plans --tickers PLTR AMD NVDA META TSLA --latest",
        "fix_command": None,
    },
    "evidence_failed": {
        "title": "Evidence failed",
        "cause": "Multi-source evidence completeness gate failed.",
        "next_command": "python main.py verify-data-edge --latest",
        "fix_command": "python main.py datafill-run --tickers TICKER --safe --fast",
    },
    "evidence_insufficient": {
        "title": "Evidence insufficient",
        "cause": "Corroborated fields missing for high-conviction promotion.",
        "next_command": "python main.py data-coverage-audit --latest",
        "fix_command": "python main.py datafill-run --tickers TICKER --safe --fast",
    },
}


def explain_blocker(reason: str) -> Dict[str, Any]:
    key = reason.strip()
    base = BLOCKER_CATALOG.get(key, {})
    return {
        "reason": key,
        "title": base.get("title", key.replace("_", " ").title()),
        "cause": base.get("cause", "Review ticker record and desk reports."),
        "next_command": base.get("next_command"),
        "fix_command": base.get("fix_command"),
    }


def build_actionable_blocker_summary(
    block_reason_counts: List[Tuple[str, int]],
    *,
    sample_tickers: List[str] | None = None,
) -> List[Dict[str, Any]]:
    tickers = sample_tickers or ["PLTR", "AMD", "NVDA", "META", "TSLA"]
    ticker_str = " ".join(tickers[:5])
    items: List[Dict[str, Any]] = []
    for reason, count in block_reason_counts:
        info = explain_blocker(reason)
        cmd = info.get("next_command") or ""
        if tickers and "--tickers" in cmd:
            cmd = cmd.replace("PLTR AMD NVDA META TSLA", ticker_str)
        items.append(
            {
                "reason": reason,
                "count": count,
                "title": info["title"],
                "cause": info["cause"],
                "why_it_matters": "Blocks Top 5 promotion until resolved.",
                "next_command": cmd or None,
            }
        )
    return items
