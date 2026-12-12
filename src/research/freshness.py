"""
Phase 12 — workspace desk freshness for operator workflow.

Research-only. Reads local artifact timestamps — never fabricates data.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from src.research.ticker_data import COMPANIES_ROOT, artifact_path, company_dir

FRESHNESS_STATUSES = ("FRESH", "STALE", "MISSING", "UNKNOWN", "RATE_LIMITED")

DESK_SPECS: Dict[str, Dict[str, Any]] = {
    "profile": {"artifact": "profile.json", "max_age_hours": 168},
    "fundamentals": {"artifact": "fundamentals.json", "max_age_hours": 168},
    "technicals": {"artifact": "technicals.json", "max_age_hours": 48},
    "patterns": {"artifact": "patterns.json", "max_age_hours": 48},
    "charts": {"chart_tf": "1D", "max_age_hours": 48},
    "risk_plan": {"artifact": "risk_plan.json", "max_age_hours": 24},
    "news": {"artifact": "news.json", "max_age_hours": 24},
    "earnings_intel": {"artifact": "earnings_intel.json", "max_age_hours": 72},
    "analysts": {"artifact": "analysts.json", "max_age_hours": 168},
    "options_research": {"artifact": "options_research.json", "max_age_hours": 48},
    "confluence": {"artifact": "confluence.json", "max_age_hours": 24},
    "ai_evidence": {"artifact": "ai_evidence_packet.json", "max_age_hours": 24},
    "ai_thesis": {"artifact": "ai_thesis.json", "max_age_hours": 24},
    "board_record": {"artifact": "board_record.json", "max_age_hours": 24},
}

_RATE_LIMIT_TOKENS = ("rate_limit", "rate limited", "429", "too many requests")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_ts(raw: Any) -> Optional[datetime]:
    if raw is None or raw == "":
        return None
    if isinstance(raw, (int, float)):
        try:
            return datetime.fromtimestamp(float(raw), tz=timezone.utc)
        except (OSError, ValueError, OverflowError):
            return None
    text = str(raw).strip()
    if not text:
        return None
    for fmt in (
        "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d",
    ):
        try:
            dt = datetime.strptime(text.replace("+00:00", "+0000"), fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
        except ValueError:
            continue
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def _artifact_timestamp(path: Path, data: Optional[Dict[str, Any]]) -> Optional[datetime]:
    if data:
        for key in ("updated_at", "generated_at", "as_of", "freshness", "board_generated_at"):
            ts = _parse_ts(data.get(key))
            if ts:
                return ts
    if path.exists():
        mtime = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
        return mtime
    return None


def _is_rate_limited(data: Optional[Dict[str, Any]]) -> bool:
    if not data:
        return False
    blob = json.dumps(data, default=str).lower()
    return any(tok in blob for tok in _RATE_LIMIT_TOKENS)


def _classify(age_hours: Optional[float], *, exists: bool, rate_limited: bool, max_age: float) -> str:
    if rate_limited:
        return "RATE_LIMITED"
    if not exists:
        return "MISSING"
    if age_hours is None:
        return "UNKNOWN"
    if age_hours <= max_age:
        return "FRESH"
    return "STALE"


def _desk_path(ticker: str, spec: Dict[str, Any]) -> Tuple[Optional[Path], Optional[Dict[str, Any]]]:
    sym = ticker.upper()
    if spec.get("artifact"):
        path = artifact_path(sym, spec["artifact"])
        data = None
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                data = {}
        return path, data
    tf = spec.get("chart_tf") or "1D"
    path = company_dir(sym) / "charts" / f"{tf}.json"
    data = None
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    return path, data


def desk_freshness(ticker: str, desk: str) -> Dict[str, Any]:
    """Freshness for one desk on one ticker."""
    spec = DESK_SPECS.get(desk)
    if not spec:
        return {"desk": desk, "ticker": ticker.upper(), "status": "UNKNOWN", "reason": "unknown_desk"}
    path, data = _desk_path(ticker, spec)
    exists = path is not None and path.exists()
    rate_limited = _is_rate_limited(data)
    ts = _artifact_timestamp(path, data) if path else None
    age_hours = None
    if ts:
        age_hours = (_now() - ts).total_seconds() / 3600.0
    status = _classify(
        age_hours,
        exists=exists,
        rate_limited=rate_limited,
        max_age=float(spec.get("max_age_hours") or 48),
    )
    return {
        "desk": desk,
        "ticker": ticker.upper(),
        "status": status,
        "age_hours": round(age_hours, 2) if age_hours is not None else None,
        "artifact_path": str(path) if path else None,
        "last_updated": ts.isoformat() if ts else None,
        "max_age_hours": spec.get("max_age_hours"),
        "research_only": True,
    }


def ticker_freshness(ticker: str) -> Dict[str, Any]:
    """All desk freshness rows for one ticker."""
    sym = ticker.upper().strip()
    desks = {name: desk_freshness(sym, name) for name in DESK_SPECS}
    counts = {s: 0 for s in FRESHNESS_STATUSES}
    for row in desks.values():
        st = row.get("status") or "UNKNOWN"
        counts[st] = counts.get(st, 0) + 1
    stale_desks = [k for k, v in desks.items() if v.get("status") in ("STALE", "MISSING", "RATE_LIMITED")]
    if counts.get("MISSING", 0) == len(DESK_SPECS):
        overall = "MISSING"
    elif counts.get("RATE_LIMITED", 0) > 0:
        overall = "RATE_LIMITED"
    elif counts.get("STALE", 0) + counts.get("MISSING", 0) > len(DESK_SPECS) // 2:
        overall = "STALE"
    elif counts.get("STALE", 0) + counts.get("MISSING", 0) > 0:
        overall = "PARTIAL"
    elif counts.get("FRESH", 0) >= len(DESK_SPECS) - 1:
        overall = "FRESH"
    else:
        overall = "UNKNOWN"
    return {
        "ticker": sym,
        "overall_status": overall,
        "desk_counts": counts,
        "desks": desks,
        "stale_desks": stale_desks,
        "refresh_command": f"python main.py populate-workspace --tickers {sym} --safe --fast",
        "research_only": True,
    }


def list_saved_tickers() -> List[str]:
    """Tickers with a local company workspace directory."""
    if not COMPANIES_ROOT.exists():
        return []
    out = []
    for p in COMPANIES_ROOT.iterdir():
        if p.is_dir() and not p.name.startswith("."):
            sym = p.name.upper()
            if sym.isalpha() or sym.replace(".", "").isalnum():
                out.append(sym)
    return sorted(out)


def resolve_freshness_tickers(
    *,
    tickers: Optional[List[str]] = None,
    watchlist: bool = False,
    all_saved: bool = False,
    watchlist_key: str = "core_watchlist",
) -> List[str]:
    if tickers:
        return [t.upper() for t in tickers if t]
    if all_saved:
        saved = list_saved_tickers()
        if saved:
            return saved
    if watchlist:
        from src.research.ticker_data import resolve_universe_tickers

        return resolve_universe_tickers(watchlist_key)
    from src.research.ticker_data import resolve_universe_tickers

    return resolve_universe_tickers("core_watchlist")


def workspace_freshness(tickers: List[str]) -> Dict[str, Any]:
    """Aggregate freshness across tickers for command center."""
    rows = [ticker_freshness(t) for t in tickers]
    totals = {s: 0 for s in FRESHNESS_STATUSES}
    desk_totals = {name: {s: 0 for s in FRESHNESS_STATUSES} for name in DESK_SPECS}
    for row in rows:
        for st, n in (row.get("desk_counts") or {}).items():
            totals[st] = totals.get(st, 0) + n
        for desk, info in (row.get("desks") or {}).items():
            st = info.get("status") or "UNKNOWN"
            desk_totals.setdefault(desk, {s: 0 for s in FRESHNESS_STATUSES})
            desk_totals[desk][st] = desk_totals[desk].get(st, 0) + 1
    ticker_overall = {
        "FRESH": sum(1 for r in rows if r.get("overall_status") == "FRESH"),
        "PARTIAL": sum(1 for r in rows if r.get("overall_status") == "PARTIAL"),
        "STALE": sum(1 for r in rows if r.get("overall_status") == "STALE"),
        "MISSING": sum(1 for r in rows if r.get("overall_status") == "MISSING"),
        "RATE_LIMITED": sum(1 for r in rows if r.get("overall_status") == "RATE_LIMITED"),
        "UNKNOWN": sum(1 for r in rows if r.get("overall_status") == "UNKNOWN"),
    }
    return {
        "tickers": tickers,
        "ticker_count": len(tickers),
        "desk_status_totals": totals,
        "ticker_overall_counts": ticker_overall,
        "desk_breakdown": desk_totals,
        "rows": rows,
        "suggested_command": "python main.py populate-workspace --watchlist --safe --fast",
        "research_only": True,
        "generated_at": _now().replace(microsecond=0).isoformat(),
    }


def format_freshness_console(payload: Dict[str, Any]) -> str:
    lines = [
        f"\n🕐 WORKSPACE FRESHNESS — {payload.get('ticker_count', 0)} tickers",
        "",
    ]
    totals = payload.get("desk_status_totals") or {}
    lines.append(
        f"   FRESH {totals.get('FRESH', 0)} · STALE {totals.get('STALE', 0)} · "
        f"MISSING {totals.get('MISSING', 0)} · RATE_LIMITED {totals.get('RATE_LIMITED', 0)}"
    )
    for row in payload.get("rows") or []:
        sym = row.get("ticker")
        overall = row.get("overall_status")
        stale = ", ".join(row.get("stale_desks") or []) or "—"
        lines.append(f"   · {sym}: {overall} ({stale})")
    lines.append(f"\n   Refresh: {payload.get('suggested_command')}")
    lines.append("   Research-only — not financial advice.\n")
    return "\n".join(lines)
