"""Read-only, fail-closed view of the human-manual paper research ledgers."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from src.research.paper_runtime import PAPER_ROOT, audit_paper_runtime


_TICKER = re.compile(r"[A-Z][A-Z0-9.-]{0,9}")


def _symbol(value: str) -> str:
    ticker = str(value or "").strip().upper().lstrip("$")
    if not _TICKER.fullmatch(ticker):
        raise ValueError("ticker must be a stock or ETF symbol")
    return ticker


def _authority() -> dict[str, bool]:
    return {
        "research_only": True,
        "broker_connection": False,
        "credential_storage": False,
        "automated_execution": False,
        "system_order_authority": False,
        "evaluation_account_authorized": False,
        "live_trading_authorized": False,
    }


def build_paper_status(
    ticker: str,
    *,
    paper_root: Path = PAPER_ROOT,
) -> dict[str, Any]:
    """Return cached ledger state without registering or appending anything."""
    symbol = _symbol(ticker)
    try:
        if paper_root.is_symlink() or (paper_root / "manifests").is_symlink():
            raise ValueError("paper evidence root must not be a symlink")
        audit = audit_paper_runtime(paper_root=paper_root)
        raw_results = audit.get("results")
        if not isinstance(raw_results, list):
            raise ValueError("paper audit returned no results list")
        matches = [
            item
            for item in raw_results
            if isinstance(item, dict)
            and (
                str(item.get("ticker") or "").upper() == symbol
                or str(item.get("manifest") or "").upper().startswith(f"{symbol}_")
            )
        ]
        invalid_count = sum(
            item.get("status") != "VALID_RESEARCH_ONLY" for item in matches
        )
        valid_count = len(matches) - invalid_count
        if not matches:
            status = "NOT_REGISTERED"
        elif invalid_count:
            status = "INVALID_FAIL_CLOSED"
        else:
            status = "VALID_RESEARCH_ONLY"
        error = None
    except (OSError, TypeError, ValueError) as exc:
        matches = []
        valid_count = 0
        invalid_count = 1
        status = "INVALID_FAIL_CLOSED"
        error = str(exc)

    return {
        "schema_version": "paper_research_status_api_v1",
        "status": status,
        "ticker": symbol,
        "mode": "human_manual_paper",
        "manifest_count": len(matches),
        "valid_count": valid_count,
        "invalid_count": invalid_count,
        "results": matches,
        "error": error,
        "cached_only": True,
        "read_only": True,
        "work_started": False,
        "provider_calls": 0,
        "order_actions": 0,
        "authority": _authority(),
        "qualification_blocker": (
            "Local paper evidence is tamper evident, not independently immutable, "
            "and cannot grant evaluation-account, broker, live-trading, or order authority."
        ),
    }


__all__ = ["build_paper_status"]
