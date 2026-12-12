"""Funded-account compliance v3: v2's frozen rules with fail-closed evidence checks (AUD-01, AUD-04).

v2 (`funded_account_compliance.py`) is unchanged: saved account-risk cards are re-verified against it by
`scripts/verify_research_job.py` and `src/arca_mcp/job.py`. v3 is opt-in. For complete, finite, chronological
evidence it returns exactly v2's receipt apart from `model_version` (tested on synthetic paths and every saved
development path). It never certifies survival otherwise:

- a non-finite threshold, range endpoint, exit equity, realised equity or session P&L -> INVALID_EVIDENCE;
- a timestamp earlier than the previous one, or an empty session label -> INVALID_EVIDENCE;
- no equity path (None) -> NOT_ESTABLISHED;
- an empty path -> NO_EXPOSURE only when the caller states trade_count == 0, otherwise NOT_ESTABLISHED.

Thresholds are the frozen research values, not current vendor rules.
"""
from __future__ import annotations

import math
from datetime import datetime
from typing import Iterable

from src.backtest.funded_account_compliance import ComplianceTracker, EquityRange

MODEL_VERSION = "funded_account_compliance_v3_finite_chronological_coverage"
NO_EXPOSURE = "NO_EXPOSURE"
NOT_ESTABLISHED = "NOT_ESTABLISHED"
INVALID_EVIDENCE = "INVALID_EVIDENCE"


class InvalidEvidence(ValueError):
    """The equity evidence cannot support any account-risk status."""


def finite(name: str, value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise InvalidEvidence(f"{name} must be a finite number, got {value!r}")
    return float(value)


def instant(timestamp: object) -> datetime:
    try:
        moment = datetime.fromisoformat(str(timestamp))
    except ValueError as exc:
        raise InvalidEvidence(f"unparseable timestamp {timestamp!r}") from exc
    if moment.tzinfo is None:
        raise InvalidEvidence(f"timestamp without a UTC offset: {timestamp!r}")
    return moment


class ComplianceTrackerV3(ComplianceTracker):
    """v2's tracker with every input validated before any state changes."""

    def __init__(self, *, max_daily_loss: float = 1000.0, max_trailing_drawdown: float = 2000.0):
        for name, value in (("max_daily_loss", max_daily_loss), ("max_trailing_drawdown", max_trailing_drawdown)):
            if finite(name, value) <= 0:
                raise InvalidEvidence(f"{name} must be positive")
        super().__init__(max_daily_loss=max_daily_loss, max_trailing_drawdown=max_trailing_drawdown)
        self.last_instant: datetime | None = None

    def observe(self, row: EquityRange) -> None:
        finite("minimum", row.minimum)
        finite("maximum", row.maximum)
        if row.known_exit_equity is not None:
            finite("known_exit_equity", row.known_exit_equity)
        if not row.session:
            raise InvalidEvidence("session label required")
        moment = instant(row.timestamp)
        if self.last_instant is not None and moment < self.last_instant:
            raise InvalidEvidence(f"timestamp {row.timestamp} is earlier than the previous observation")
        self.last_instant = moment
        super().observe(row)

    def close_trade(self, realized_equity: float) -> None:
        finite("realized_equity", realized_equity)
        super().close_trade(realized_equity)

    def receipt(self) -> dict[str, object]:
        return {**super().receipt(), "model_version": MODEL_VERSION}


def replay_account_risk_v3(rows: Iterable[dict] | None, sessions: Iterable[dict] | None = None,
                           metrics: dict | None = None, *, trade_count: int | None = None) -> dict[str, object]:
    """v2's `replay_account_risk` with explicit coverage and evidence statuses. Never raises on bad evidence."""
    if rows is None:
        return {"model_version": MODEL_VERSION, "status": NOT_ESTABLISHED, "reason": "No minute equity path in this result"}
    rows = list(rows)
    if not rows:
        if trade_count == 0:
            return {"model_version": MODEL_VERSION, "status": NO_EXPOSURE, "reason": "No trades: the account was never exposed"}
        detail = "trade count not stated" if trade_count is None else f"{trade_count} trades"
        return {"model_version": MODEL_VERSION, "status": NOT_ESTABLISHED, "reason": f"Empty equity path ({detail})"}
    tracker = ComplianceTrackerV3()
    try:
        for row in rows:
            exited = bool(row.get("exit_minute"))
            tracker.observe(EquityRange(
                timestamp=row["time"], session=row["session"],
                minimum=row.get("possible_minimum", row["minimum"]),
                maximum=row.get("possible_maximum", row["maximum"]),
                exposure_complete=not exited,
                known_exit_equity=row["close_equity"] if exited else None))
            if tracker.status != "SURVIVED":
                break
            if exited:
                tracker.close_trade(row["close_equity"])
        daily = [finite("session net_pnl", s["net_pnl"]) for s in sessions or []]
    except (ValueError, KeyError, TypeError) as exc:
        return {"model_version": MODEL_VERSION, "status": INVALID_EVIDENCE, "reason": f"{type(exc).__name__}: {exc}"}
    metrics = metrics or {}
    return {**tracker.receipt(),
            "worst_session_net_usd": min(daily) if daily else None,
            "intrabar_drawdown_upper_bound_usd": metrics.get("intrabar_max_drawdown_upper_bound"),
            "replay_loss_limit_status": metrics.get("topstep_mll_status")}
