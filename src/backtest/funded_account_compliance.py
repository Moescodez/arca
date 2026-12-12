"""Versioned, conservative funded-account compliance model.

The v1 candidate replay inferred survival from closed-trade equity alone.  This
module consumes chronological minute equity *ranges*.  A range can prove a
breach, but when a new trailing peak and a possible floor crossing occur in the
same OHLC minute their order is unknowable; the result is explicitly UNKNOWN.

The thresholds below preserve the frozen research specification.  They are not
asserted to be current rules of any vendor product.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable


MODEL_VERSION = "funded_account_compliance_v2_minute_equity_range"
SURVIVED = "SURVIVED"
BREACHED = "BREACHED"
UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class EquityRange:
    timestamp: str
    session: str
    minimum: float
    maximum: float
    exposure_complete: bool = True
    known_exit_equity: float | None = None


class ComplianceTracker:
    """Track daily and trailing floors with inclusive breach boundaries."""

    def __init__(self, *, max_daily_loss: float = 1000.0, max_trailing_drawdown: float = 2000.0):
        self.max_daily_loss = float(max_daily_loss)
        self.max_trailing_drawdown = float(max_trailing_drawdown)
        self.equity = 0.0
        self.peak = 0.0
        self.session: str | None = None
        self.session_start = 0.0
        self.status = SURVIVED
        self.breach_time: str | None = None
        self.breach_rule: str | None = None
        self.uncertainty_reasons: list[str] = []

    @property
    def may_trade(self) -> bool:
        # UNKNOWN is deliberately fail-closed for continuation.  Research may
        # retain the observation, but it cannot simulate another trade as if
        # account eligibility had been established.
        return self.status == SURVIVED

    def observe(self, row: EquityRange) -> None:
        if self.status != SURVIVED:
            raise RuntimeError("account compliance is not established; further trading is prohibited")
        if row.minimum > row.maximum:
            raise ValueError("equity range minimum exceeds maximum")
        if self.session != row.session:
            self.session = row.session
            self.session_start = self.equity

        if not row.exposure_complete:
            possible_peak = max(self.peak, row.maximum)
            possible_breach = (
                row.minimum <= self.session_start - self.max_daily_loss
                or row.minimum <= possible_peak - self.max_trailing_drawdown
            )
            if possible_breach:
                self.mark_insufficient_evidence(
                    f"{row.timestamp}: exit-minute OHLC includes unknown post-exit movement"
                )
            if row.known_exit_equity is not None:
                self.peak = max(self.peak, float(row.known_exit_equity))
            return

        # Touching a frozen loss boundary is a breach.  The low of the minute
        # proves the daily crossing independent of intraminute ordering.
        if row.minimum <= self.session_start - self.max_daily_loss:
            self._breach(row.timestamp, "max_daily_loss")
            return

        peak_before = self.peak
        if row.minimum <= peak_before - self.max_trailing_drawdown:
            self._breach(row.timestamp, "max_trailing_drawdown")
            return

        peak_if_high_first = max(peak_before, row.maximum)
        if row.minimum <= peak_if_high_first - self.max_trailing_drawdown:
            self.status = UNKNOWN
            reason = f"{row.timestamp}: intraminute high/low order can change trailing-floor outcome"
            if reason not in self.uncertainty_reasons:
                self.uncertainty_reasons.append(reason)
        self.peak = peak_if_high_first

    def close_trade(self, realized_equity: float) -> None:
        if self.status == BREACHED:
            return
        self.equity = float(realized_equity)
        self.peak = max(self.peak, self.equity)

    def mark_insufficient_evidence(self, reason: str) -> None:
        if self.status != BREACHED:
            self.status = UNKNOWN
            if reason not in self.uncertainty_reasons:
                self.uncertainty_reasons.append(reason)

    def _breach(self, timestamp: str, rule: str) -> None:
        self.status = BREACHED
        self.breach_time = timestamp
        self.breach_rule = rule

    def receipt(self) -> dict[str, object]:
        return {
            "model_version": MODEL_VERSION,
            "status": self.status,
            "account_breached": True if self.status == BREACHED else False if self.status == SURVIVED else None,
            "breach_time": self.breach_time,
            "breach_rule": self.breach_rule,
            "max_daily_loss_usd": self.max_daily_loss,
            "max_trailing_drawdown_usd": self.max_trailing_drawdown,
            "threshold_comparison": "inclusive",
            "unrealized_pnl_included": True,
            "fees_included": True,
            "uncertainty_reasons": list(self.uncertainty_reasons),
        }



def replay_account_risk(rows: Iterable[dict] | None, sessions: Iterable[dict] | None = None,
                        metrics: dict | None = None) -> dict[str, object]:
    """Run saved minute equity ranges through the tracker. No path, no status."""
    if rows is None:
        return {"model_version": MODEL_VERSION, "status": "NOT_ESTABLISHED",
                "reason": "No minute equity path in this result"}
    tracker = ComplianceTracker()
    for row in rows:
        exited = bool(row.get("exit_minute"))
        tracker.observe(EquityRange(
            timestamp=row["time"], session=row["session"],
            minimum=row.get("possible_minimum", row["minimum"]),
            maximum=row.get("possible_maximum", row["maximum"]),
            exposure_complete=not exited,
            known_exit_equity=row["close_equity"] if exited else None))
        if tracker.status != SURVIVED:
            break
        if exited:
            tracker.close_trade(row["close_equity"])
    daily = [float(s["net_pnl"]) for s in sessions or []]
    metrics = metrics or {}
    return {**tracker.receipt(),
            "worst_session_net_usd": min(daily) if daily else None,
            "intrabar_drawdown_upper_bound_usd": metrics.get("intrabar_max_drawdown_upper_bound"),
            "replay_loss_limit_status": metrics.get("topstep_mll_status")}
