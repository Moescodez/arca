"""Topstep rule model v1: dated public-page rules plus an evaluator, for the offline paper engine only (M1).

Every value carries a source URL and the date it was read. This is a model of Topstep's public help pages as read
on 2026-11-09, not a determination of the owner's signed terms. Money is integer cents; times are timezone-aware.
Values marked ASSUMPTION are Arca's own conservative placeholders, not Topstep rules, and must be calibrated in a
registered study before any Practice use. No network access, account access or order routing exists here.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from src.paper_execution.kernel import RiskPolicy

RULESET_VERSION = "topstep_public_rules_v1_read_20261109"
CT = ZoneInfo("America/Chicago")
READ = "2026-11-09"
SOURCES = {
    "hours": ("https://help.topstep.com/en/articles/8284206-when-and-what-products-can-i-trade", READ, "undated ('over a week ago')"),
    "combine": ("https://help.topstep.com/en/articles/8284197-trading-combine-parameters", READ, "2026-09-24"),
    "mll": ("https://help.topstep.com/en/articles/8284204-what-is-the-maximum-loss-limit", READ, "2026-09-18"),
    "news": ("https://help.topstep.com/en/articles/13613539-risk-adjustments-high-risk-high-volatility", READ, "undated ('this week')"),
    "fees": ("https://help.topstep.com/en/articles/8284213-topstepx-commissions-and-fees", READ, "2026-09-30"),
    "dll": ("https://help.topstep.com/en/articles/13620045-what-is-the-responsible-trading-program", READ, "via search summary"),
}
# Unresolved conflicts between public sources; each must be confirmed in the account before Practice use.
OPEN_QUESTIONS = (
    "Daily Loss Limit: the Responsible Trading Program page says it is automatic for new Combines and XFAs; an older "
    "beginner guide calls it optional. Modelled as ON (the conservative reading).",
    "MLL dollar amounts ($2,000/$3,000/$4,500) and profit targets come from a search summary of Topstep pages; the MLL "
    "article itself states only the 50K figure.",
    "Holiday and early-close schedules are not on the hours page: a dated calendar must be supplied by the caller.",
)

DAY_OPEN = time(17, 0)          # hours: trading day runs 5:00 PM CT ...
DAY_CLOSE = time(15, 10)        # ... through 3:10 PM CT the next calendar day; flat by 3:10, no overnight holds
OPEN_CUTOFF_BEFORE_CLOSE = timedelta(minutes=2)   # hours: "Avoid opening new positions after 3:08 PM CT"
NEWS_HALF_WINDOW = timedelta(minutes=5)   # news: 5 minutes before and after each Tier 1 release


@dataclass(frozen=True)
class Product:
    symbol: str
    tick_value_cents: int
    round_trip_fee_cents: int                    # fees page, 2026-09-30
    standard_max: dict                           # news page "standard" product limits, by account size
    news_opening_cap: dict                       # news page, opening transactions inside a Tier 1 window (0 = blocked)
    gap_ticks: dict                              # ASSUMPTION: max adverse gap beyond stop + slippage, by regime


PRODUCTS = {
    # MGC: 10 oz, 0.10 tick = $1.00. GC: 100 oz, 0.10 tick = $10.00.
    "MGC": Product("MGC", 100, 192, {"50K": 30, "100K": 60, "150K": 90},
                   {"25K": 1, "50K": 3, "100K": 6, "150K": 9, "250K": 15},
                   {"normal": 20, "reopen": 50, "news": 150}),
    "GC": Product("GC", 1000, 432, {"50K": 3, "100K": 6, "150K": 9},
                  {"25K": 0, "50K": 0, "100K": 0, "150K": 0, "250K": 0},
                  {"normal": 20, "reopen": 50, "news": 150}),
}
# gap_ticks rationale (ASSUMPTION_UNCALIBRATED): 2 points in normal trading, 5 points in the first 30 minutes after the
# 17:00 CT reopen, 15 points inside or within 30 minutes after a Tier 1 window (a typical post-release gold move is
# about 14 points, docs/xauusd/CHECK_B_EVENT_EXECUTION.md). Calibrate in a registered descriptive study.


@dataclass(frozen=True)
class Account:
    kind: str                       # "COMBINE" or "EXPRESS"
    size: str                       # "50K", "100K", "150K"
    starting_balance_cents: int     # Combine: the account size; XFA: $0 (mll)
    mll_cents: int                  # distance below the starting balance (mll; amounts per OPEN_QUESTIONS)
    lock_cents: int                 # the MLL stops trailing at this floor: Combine account size, XFA $0 (mll)
    dll_cents: int | None           # Daily Loss Limit, modelled ON (dll; see OPEN_QUESTIONS)
    max_micros: int                 # combine page: 50/100/150 micros (minis 5/10/15)


def account(kind: str, size: str) -> Account:
    mll = {"50K": 200_000, "100K": 300_000, "150K": 450_000}[size]
    dll = {"50K": 100_000, "100K": 200_000, "150K": 300_000}[size]
    micros = {"50K": 50, "100K": 100, "150K": 150}[size]
    if kind == "COMBINE":
        start = {"50K": 5_000_000, "100K": 10_000_000, "150K": 15_000_000}[size]
        return Account(kind, size, start, mll, start, dll, micros)
    if kind == "EXPRESS":
        return Account(kind, size, 0, mll, 0, dll, micros)
    raise ValueError("kind must be COMBINE or EXPRESS")


@dataclass(frozen=True)
class Calendar:
    """Dated exchange schedule supplied by the caller. Without one the evaluator refuses to open positions."""
    source: str
    closed: frozenset = frozenset()                       # trade dates with no session
    early_close: dict = field(default_factory=dict)       # trade date -> CT close time


def ct(moment: datetime) -> datetime:
    if moment.tzinfo is None:
        raise ValueError("timezone-aware datetime required")
    return moment.astimezone(CT)


def trade_date(moment: datetime) -> date | None:
    """The trade date a moment belongs to, or None in the 15:10-17:00 CT daily break and over the weekend."""
    local = ct(moment)
    t, d = local.time(), local.date()
    if t >= DAY_OPEN:
        d = d + timedelta(days=1)
    elif t >= DAY_CLOSE:
        return None
    if d.weekday() >= 5:                                  # a Saturday or Sunday trade date: weekend closure
        return None
    return d


def session_close(day: date, calendar: Calendar) -> datetime:
    return datetime.combine(day, calendar.early_close.get(day, DAY_CLOSE), CT)


def session_state(moment: datetime, calendar: Calendar | None) -> tuple[str, date | None]:
    if calendar is None:
        return "CALENDAR_MISSING", None
    day = trade_date(moment)
    if day is None:
        return "CLOSED", None
    if day in calendar.closed:
        return "CLOSED_HOLIDAY", day
    if ct(moment) >= session_close(day, calendar):
        return "CLOSED", day                              # after an early close
    return "OPEN", day


def news_windows(releases: list[datetime]) -> list[tuple[datetime, datetime]]:
    return [(ct(r) - NEWS_HALF_WINDOW, ct(r) + NEWS_HALF_WINDOW) for r in releases]


def in_news_window(moment: datetime, releases: list[datetime]) -> bool:
    local = ct(moment)
    return any(start <= local <= end for start, end in news_windows(releases))      # inclusive both ends


def gap_regime(moment: datetime, releases: list[datetime]) -> str:
    local = ct(moment)
    if any(start <= local <= end + timedelta(minutes=30) for start, end in news_windows(releases)):
        return "news"
    if local.time() >= DAY_OPEN and local - datetime.combine(local.date(), DAY_OPEN, CT) <= timedelta(minutes=30):
        return "reopen"
    return "normal"


@dataclass(frozen=True)
class Decision:
    allowed: bool
    reasons: tuple
    max_new_contracts: int


def check_open(acct: Account, symbol: str, moment: datetime, quantity: int, open_contracts: int,
               calendar: Calendar | None, releases: list[datetime]) -> Decision:
    """May `quantity` new contracts be opened now? Fail closed: every unmet rule is listed."""
    product = PRODUCTS.get(symbol)
    if product is None:
        return Decision(False, (f"product {symbol} not modelled",), 0)
    reasons = []
    state, day = session_state(moment, calendar)
    if state != "OPEN":
        reasons.append(f"session {state}")
    elif ct(moment) >= session_close(day, calendar) - OPEN_CUTOFF_BEFORE_CLOSE:
        reasons.append("after the opening cutoff (2 minutes before the close)")
    cap = min(product.standard_max.get(acct.size, 0), acct.max_micros if symbol == "MGC" else acct.max_micros // 10)
    if in_news_window(moment, releases):
        cap = min(cap, product.news_opening_cap.get(acct.size, 0))
        if cap == 0:
            reasons.append(f"{symbol} openings blocked in a Tier 1 window")
    room = max(0, cap - open_contracts)
    if type(quantity) is not int or quantity < 1:
        reasons.append("quantity must be a positive integer")
    elif quantity > room:
        reasons.append(f"quantity {quantity} exceeds remaining limit {room}")
    return Decision(not reasons, tuple(reasons), room)


class LossLimits:
    """MLL trailing on end-of-day balance (never down, locks at `lock_cents`) and the Daily Loss Limit, touch = breach."""

    def __init__(self, acct: Account):
        self.acct = acct
        self.floor = acct.starting_balance_cents - acct.mll_cents
        self.session_start = acct.starting_balance_cents

    def end_of_day(self, balance_cents: int) -> None:
        if type(balance_cents) is not int:
            raise ValueError("balance must be integer cents")
        self.floor = min(self.acct.lock_cents, max(self.floor, balance_cents - self.acct.mll_cents))
        self.session_start = balance_cents

    def after_payout(self) -> None:
        if self.acct.kind != "EXPRESS":
            raise ValueError("payouts apply to Express Funded accounts")
        self.floor = 0                                     # mll: set to $0 after a payout

    def breach(self, equity_cents: int) -> str | None:
        """Equity includes unrealised P&L. Returns the breached rule, or None."""
        if type(equity_cents) is not int:
            raise ValueError("equity must be integer cents")
        if equity_cents <= self.floor:
            return "MLL"
        if self.acct.dll_cents is not None and equity_cents <= self.session_start - self.acct.dll_cents:
            return "DLL"
        return None

    def headroom_cents(self, equity_cents: int) -> int:
        """Loss that can still be absorbed while staying strictly above both limits."""
        limits = [self.floor] + ([self.session_start - self.acct.dll_cents] if self.acct.dll_cents is not None else [])
        return equity_cents - max(limits) - 1


def risk_policy(acct: Account, symbol: str, moment: datetime, releases: list[datetime], calendar: Calendar, *,
                stop_slippage_ticks: int, budget_cents: int, open_contracts: int = 0) -> RiskPolicy:
    """A kernel RiskPolicy whose gap reserve, fee, tick value and contract limit come from this rule model.

    Refuses (ValueError) whenever opening is not allowed now, so no policy exists for a forbidden moment."""
    decision = check_open(acct, symbol, moment, 1, open_contracts, calendar, releases)
    if not decision.allowed:
        raise ValueError("opening not allowed: " + "; ".join(decision.reasons))
    product = PRODUCTS[symbol]
    return RiskPolicy(symbol, product.tick_value_cents, product.round_trip_fee_cents, stop_slippage_ticks,
                      budget_cents, decision.max_new_contracts,
                      max_adverse_gap_ticks=product.gap_ticks[gap_regime(moment, releases)])
