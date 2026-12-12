"""Cached evidence age audit, separate from server availability and desk quality."""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from configs.supervisor import SUPERVISOR_DATA_DIR
from src.supervisor.improvement_store import write_state

FRESHNESS_PATH = SUPERVISOR_DATA_DIR / "evidence_freshness.json"
MAX_AGE_HOURS = {"news": 72, "options_research": 24, "earnings_intel": 168,
                 "analysts": 168, "company_summary": 2160, "profile": 2160,
                 "technicals": 96, "patterns": 96, "risk_plan": 96,
                 "confluence": 96, "strategy_match": 720}


def artifact_age_status(data, max_hours, *, now=None):
    now = now or datetime.now(timezone.utc)
    if not data:
        return "missing", None
    raw = data.get("evidence_as_of") or data.get("fetched_at") or data.get("updated_at") or data.get("generated_at")
    try:
        stamp = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            raise ValueError("Evidence timestamp lacks timezone")
        age = (now - stamp).total_seconds() / 3600
        return ("unknown" if age < 0 else "stale" if age > max_hours else "current"), age
    except (TypeError, ValueError):
        return "unknown", None


def completed_weekday_session(now):
    """Weekday baseline only; exchange holidays/early closes need a calendar feed."""
    et = now.astimezone(ZoneInfo("America/New_York"))
    day = et.date()
    if et.hour < 16:
        day -= timedelta(days=1)
    while day.weekday() >= 5:
        day -= timedelta(days=1)
    return day


def daily_chart_freshness(chart, *, now=None):
    now = now or datetime.now(timezone.utc)
    if not chart or not chart.get("bars"):
        return "missing"
    raw = chart.get("end_timestamp") or chart.get("freshness")
    try:
        stamp = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return "unknown"
    day = stamp.date()
    today = now.astimezone(ZoneInfo("America/New_York")).date()
    if day > today:
        return "unknown"
    return "current" if day >= completed_weekday_session(now) else "stale"


def audit_evidence_freshness(tickers, *, now=None, persist=True):
    from src.ai.evidence_compiler import compile_evidence_packet
    from src.research.chart_cache import load_chart_artifact

    now = now or datetime.now(timezone.utc)
    rows = []
    for ticker in tickers:
        packet = compile_evidence_packet(ticker)
        sections = []
        for name, section in packet.get("sections", {}).items():
            if name not in MAX_AGE_HOURS:
                continue
            age = None
            status = "missing" if section.get("missing_or_available") == "missing" else "unknown"
            if status != "missing":
                try:
                    stamp = datetime.fromisoformat(str(section.get("freshness")).replace("Z", "+00:00"))
                    if stamp.tzinfo is None:
                        raise ValueError("Evidence timestamp lacks timezone")
                    age = (now - stamp).total_seconds() / 3600
                    status = "unknown" if age < 0 else "stale" if age > MAX_AGE_HOURS[name] else "current"
                except (TypeError, ValueError):
                    pass
            sections.append({"section": name, "status": status, "age_hours": round(age, 1) if age is not None else None,
                             "max_age_hours": MAX_AGE_HOURS[name], "source": section.get("source")})
        chart_status = daily_chart_freshness(load_chart_artifact(ticker, "1D"), now=now)
        rows.append({"ticker": ticker, "daily_chart": chart_status, "sections": sections,
                     "current": chart_status == "current" and all(s["status"] == "current" for s in sections)})
    report = {"generated_at": now.isoformat(), "tickers": rows, "ticker_count": len(rows),
              "current_count": sum(r["current"] for r in rows),
              "status": "current" if rows and all(r["current"] for r in rows) else "needs_review",
              "scope": "Saved evidence timestamps only; daily bars use a weekday calendar baseline, not exchange holiday/early-close validation."}
    if persist:
        write_state(FRESHNESS_PATH, report)
    return report
