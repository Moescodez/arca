"""Earnings timing — future dates and thesis window for trade planning."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any, Dict, Optional

# ~30 trading days ≈ 42 calendar days
TRADING_DAYS_TO_CALENDAR = {30: 42, 20: 28, 10: 14, 5: 7}


def _parse_date(raw: Any) -> Optional[date]:
    if not raw:
        return None
    try:
        return datetime.strptime(str(raw)[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def _calendar_window_days(trading_window: int) -> int:
    return TRADING_DAYS_TO_CALENDAR.get(trading_window, max(trading_window + 12, trading_window))


def _report_timing_label(raw: Optional[str]) -> str:
    t = str(raw or "").lower()
    if t in ("premarket", "bmo", "before market open", "am"):
        return "Before market open (BMO)"
    if t in ("after-hours", "amc", "after market close", "pm"):
        return "After market close (AMC)"
    return "Unknown"


def _post_earnings_pattern(ticker: str) -> str:
    try:
        from src.research.earnings_runup_study import load_latest_earnings_runup_study

        study = load_latest_earnings_runup_study(ticker.upper())
        if study:
            return str((study.get("summary") or {}).get("post_earnings_pattern") or "")
    except Exception:
        pass
    return ""


def build_earnings_timing_context(
    ticker: str,
    *,
    thesis_window_days: int = 30,
) -> Dict[str, Any]:
    """
    Build trade-timing context from earnings history cache (past + future dates).
    """
    from src.data.earnings_history.cache import is_stale, load_earnings_history_cache
    from src.data.earnings_history.refresh import refresh_earnings_history_for_ticker

    sym = ticker.upper().strip()
    hist = load_earnings_history_cache(sym)
    if not hist or is_stale(hist):
        hist = refresh_earnings_history_for_ticker(sym)

    today = date.today()
    cal_span = _calendar_window_days(thesis_window_days)

    next_date = _parse_date(hist.get("next_earnings_date"))
    last_date = _parse_date(hist.get("last_earnings_date"))

    future_events = list(hist.get("future_events") or [])
    next_event = future_events[0] if future_events else {}
    report_timing = _report_timing_label(next_event.get("actual_release_timing"))

    days_until = (next_date - today).days if next_date else None
    days_since_last = (today - last_date).days if last_date else None

    window_start: Optional[date] = None
    window_end: Optional[date] = None
    timing_phase = "unknown"
    in_thesis_window = False

    if next_date:
        window_end = next_date
        window_start = next_date - timedelta(days=cal_span)
        if today < window_start:
            timing_phase = "before_window"
        elif today <= next_date:
            timing_phase = "in_thesis_window"
            in_thesis_window = True
        else:
            timing_phase = "past_next_date"

    post_pattern = _post_earnings_pattern(sym)
    fade_after = "fade" in post_pattern.lower()
    continue_after = "continue" in post_pattern.lower()

    if not next_date:
        trade_note = "No upcoming earnings date on file — run: python main.py refresh-earnings-history --tickers " + sym
        simplified = "Momentum into earnings only — need next earnings date for timing."
    elif timing_phase == "before_window" and days_until is not None:
        trade_note = (
            f"Next earnings {next_date.isoformat()} ({report_timing}). "
            f"Thesis window opens ~{window_start.isoformat()} ({days_until - cal_span} calendar days). "
            f"Watch from {window_start.isoformat()} for 30d momentum + RS vs QQQ."
        )
        simplified = "Wait for thesis window — don't front-run early."
    elif in_thesis_window and days_until is not None:
        if days_until == 0:
            trade_note = f"Earnings today ({report_timing}). Exit/hold plan depends on post-print behavior."
        elif days_until <= 5:
            trade_note = (
                f"Earnings in {days_until}d ({next_date.isoformat()}, {report_timing}). "
                f"Late window — only enter if momentum filters already aligned."
            )
        else:
            trade_note = (
                f"In {thesis_window_days}d pre-earnings window — {days_until}d until {next_date.isoformat()} ({report_timing}). "
                f"Enter only if: 30d return positive, beating QQQ, EMAs aligned."
            )
        if fade_after:
            trade_note += " Historical pattern: fade after earnings — plan exit into/at print."
        elif continue_after:
            trade_note += " Historical pattern: run-up may continue after earnings."
        simplified = "Active thesis window — momentum + RS filters required."
    else:
        trade_note = f"Next earnings {next_date.isoformat() if next_date else 'n/a'} — phase: {timing_phase}."
        simplified = "Check momentum filters before next cycle."

    return {
        "ticker": sym,
        "next_earnings_date": next_date.isoformat() if next_date else None,
        "last_earnings_date": last_date.isoformat() if last_date else None,
        "days_until_next_earnings": days_until,
        "days_since_last_earnings": days_since_last,
        "report_timing": report_timing,
        "fiscal_quarter_next": next_event.get("fiscal_quarter"),
        "thesis_window_trading_days": thesis_window_days,
        "thesis_window_start": window_start.isoformat() if window_start else None,
        "thesis_window_end": window_end.isoformat() if window_end else None,
        "timing_phase": timing_phase,
        "in_thesis_window": in_thesis_window,
        "post_earnings_pattern": post_pattern or None,
        "simplified_thesis": (
            "Only trade into earnings when momentum + relative strength vs QQQ align — not blind earnings season."
        ),
        "trade_timing_note": trade_note,
        "future_events": future_events[:3],
        "past_event_count": hist.get("past_event_count"),
        "backtest_ready": hist.get("backtest_ready"),
    }


def format_earnings_timing_console(ticker: str, *, thesis_window_days: int = 30) -> str:
    ctx = build_earnings_timing_context(ticker, thesis_window_days=thesis_window_days)
    lines = [
        f"\n📅 Earnings Timing — {ctx.get('ticker')}",
        f"   Next earnings: {ctx.get('next_earnings_date') or '—'} "
        f"({ctx.get('report_timing')}) · {ctx.get('days_until_next_earnings', '—')} days away",
        f"   Last earnings: {ctx.get('last_earnings_date') or '—'}",
        f"   Thesis window: {ctx.get('thesis_window_start') or '—'} → {ctx.get('thesis_window_end') or '—'} "
        f"({ctx.get('thesis_window_trading_days')}d pre)",
        f"   Phase: {ctx.get('timing_phase')} · in window: {ctx.get('in_thesis_window')}",
        f"   Thesis: {ctx.get('simplified_thesis')}",
        f"   Timing note: {ctx.get('trade_timing_note')}",
    ]
    if ctx.get("post_earnings_pattern"):
        lines.append(f"   Post-print pattern: {ctx.get('post_earnings_pattern')}")
    future = ctx.get("future_events") or []
    if future:
        lines.append("   Upcoming dates:")
        for ev in future:
            lines.append(
                f"     · {ev.get('earnings_date')} · {ev.get('fiscal_quarter') or '—'} · "
                f"{ev.get('actual_release_timing') or 'timing unknown'}"
            )
    return "\n".join(lines)
