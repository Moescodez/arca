"""Risk profiles: the rules a paper account trades under, independent of any broker or prop firm.

A profile answers five questions for the controller: which trade date a moment belongs to, when the session closes,
whether an opening is allowed now (and how many contracts), what the product's tick value and fee are, and what kernel
RiskPolicy (including the gap reserve) applies. Loss limits come from the profile's `Account` (`LossLimits`).

- `ResearchProfile` (the default for strategy validation): exchange regular hours, Arca's frozen research costs and
  account thresholds, no prop-firm rules. Thresholds and fees are research values, not any vendor's current rules.
- `TopstepProfile`: wraps `topstep_rules` unchanged (kept for M1-M5; not the current priority).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from src.paper_execution import topstep_rules as tr
from src.paper_execution.kernel import RiskPolicy

ET = ZoneInfo("America/New_York")


@dataclass(frozen=True)
class Product:
    symbol: str
    tick_size: float                 # price units per tick, to convert strategy prices to integer ticks
    tick_value_cents: int
    round_trip_fee_cents: int
    gap_ticks: dict                  # ASSUMPTION_UNCALIBRATED: max adverse gap beyond stop + slippage, by regime


# Research costs: $1.22 a round turn for the index micros is the frozen research fee (tests/reference/fill_reference.py);
# MGC uses $1.92 (GOLD-MGC-COSTS-v1). Gap reserves are Arca assumptions to calibrate in a registered study.
RESEARCH_PRODUCTS = {
    "MNQ": Product("MNQ", 0.25, 50, 122, {"normal": 8, "reopen": 8, "news": 80}),
    "MES": Product("MES", 0.25, 125, 122, {"normal": 4, "reopen": 4, "news": 40}),
    "M2K": Product("M2K", 0.10, 50, 122, {"normal": 10, "reopen": 10, "news": 100}),
    "MGC": Product("MGC", 0.10, 100, 192, {"normal": 20, "reopen": 50, "news": 150}),
}


def research_account(size: str = "50K") -> tr.Account:
    """Frozen research thresholds: $1,000 daily and $2,000 trailing on a $50,000 account; at most 10 contracts."""
    start = {"50K": 5_000_000}[size]
    return tr.Account("RESEARCH", size, start, 200_000, start, 100_000, 10)


@dataclass(frozen=True)
class Decision:
    allowed: bool
    reasons: tuple
    max_new_contracts: int


class ResearchProfile:
    """Regular hours 09:30-16:00 ET on exchange trade dates from a supplied calendar; no prop-firm rules."""

    name = "research_rth_v1"

    def __init__(self, *, open_cutoff_before_close: timedelta = timedelta(minutes=5), news_blackout: bool = False,
                 products: dict | None = None):
        self.cutoff, self.news_blackout = open_cutoff_before_close, news_blackout
        self.products = products or RESEARCH_PRODUCTS

    def product(self, symbol: str) -> Product:
        return self.products[symbol]

    def trade_date(self, moment: datetime) -> date | None:
        local = tr.ct(moment).astimezone(ET)
        if local.weekday() >= 5 or not time(9, 30) <= local.time() < time(16, 0):
            return None
        return local.date()

    def session_close(self, day: date, calendar: tr.Calendar) -> datetime:
        close = calendar.early_close.get(day)
        return datetime.combine(day, close, tr.CT) if close else datetime.combine(day, time(16, 0), ET)

    def check_open(self, acct: tr.Account, symbol: str, moment: datetime, quantity: int, open_contracts: int,
                   calendar: tr.Calendar | None, releases: list[datetime]) -> Decision:
        if symbol not in self.products:
            return Decision(False, (f"product {symbol} not modelled",), 0)
        reasons = []
        day = self.trade_date(moment)
        if calendar is None:
            reasons.append("session CALENDAR_MISSING")
        elif day is None:
            reasons.append("session CLOSED")
        elif day in calendar.closed:
            reasons.append("session CLOSED_HOLIDAY")
        elif tr.ct(moment) >= self.session_close(day, calendar) - self.cutoff:
            reasons.append("after the opening cutoff")
        if self.news_blackout and tr.in_news_window(moment, releases):
            reasons.append(f"{symbol} openings blocked in a Tier 1 window")
        room = max(0, acct.max_micros - open_contracts)
        if type(quantity) is not int or quantity < 1:
            reasons.append("quantity must be a positive integer")
        elif quantity > room:
            reasons.append(f"quantity {quantity} exceeds remaining limit {room}")
        return Decision(not reasons, tuple(reasons), room)

    def risk_policy(self, acct: tr.Account, symbol: str, moment: datetime, releases: list[datetime],
                    calendar: tr.Calendar, *, stop_slippage_ticks: int, budget_cents: int) -> RiskPolicy:
        decision = self.check_open(acct, symbol, moment, 1, 0, calendar, releases)
        if not decision.allowed:
            raise ValueError("opening not allowed: " + "; ".join(decision.reasons))
        p = self.products[symbol]
        regime = "news" if any(start <= tr.ct(moment) <= end + timedelta(minutes=30)
                               for start, end in tr.news_windows(releases)) else "normal"
        return RiskPolicy(symbol, p.tick_value_cents, p.round_trip_fee_cents, stop_slippage_ticks, budget_cents,
                          decision.max_new_contracts, max_adverse_gap_ticks=p.gap_ticks[regime])


class TopstepProfile:
    """The M1 Topstep public-page rules, unchanged."""

    name = tr.RULESET_VERSION

    def product(self, symbol: str) -> tr.Product:
        return tr.PRODUCTS[symbol]

    def trade_date(self, moment: datetime) -> date | None:
        return tr.trade_date(moment)

    def session_close(self, day: date, calendar: tr.Calendar) -> datetime:
        return tr.session_close(day, calendar)

    def check_open(self, *args, **kwargs):
        return tr.check_open(*args, **kwargs)

    def risk_policy(self, *args, **kwargs) -> RiskPolicy:
        return tr.risk_policy(*args, **kwargs)
