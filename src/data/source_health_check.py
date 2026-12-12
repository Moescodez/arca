"""
DATAEDGE1 — Source health check (no secrets printed).
"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

from configs.source_registry import build_source_registry_entries

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"


def _probe_yahoo() -> str:
    try:
        import yfinance as yf

        hist = yf.Ticker("SPY").history(period="5d")
        return "AVAILABLE" if hist is not None and not hist.empty else "ERROR"
    except Exception:
        return "ERROR"


def _probe_finnhub() -> str:
    key = os.getenv("FINNHUB_API_KEY", "").strip()
    if not key:
        return "KEY_MISSING"
    try:
        from src.data_fetchers.finnhub_fetcher import FinnhubFetcher

        fh = FinnhubFetcher()
        if hasattr(fh, "is_available") and not fh.is_available:
            return "ERROR"
        return "AVAILABLE"
    except Exception:
        return "ERROR"


def _probe_polygon() -> str:
    key = os.getenv("POLYGON_API_KEY", "").strip() or os.getenv("MASSIVE_API_KEY", "").strip()
    if not key:
        return "KEY_MISSING"
    return "AVAILABLE"


def _probe_alpha_vantage() -> str:
    return "AVAILABLE" if os.getenv("ALPHA_VANTAGE_API_KEY", "").strip() else "KEY_MISSING"


def _probe_newsapi() -> str:
    return "AVAILABLE" if os.getenv("NEWS_API_KEY", "").strip() else "KEY_MISSING"


def _probe_sec_edgar() -> str:
    return "AVAILABLE" if os.getenv("SEC_EDGAR_USER_AGENT", "").strip() else "KEY_MISSING"


def _local_reports_status() -> Dict[str, str]:
    out: Dict[str, str] = {}
    if not REPORTS.exists():
        out["local_reports"] = "NOT_CONFIGURED"
        return out
    rb = sorted(REPORTS.glob("research_board_full_*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    out["research_board_full"] = "AVAILABLE" if rb else "NOT_CONFIGURED"
    pa = sorted(REPORTS.glob("pattern_accuracy_*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    out["pattern_accuracy"] = "AVAILABLE" if pa else "NOT_CONFIGURED"
    bt = sorted(REPORTS.glob("*backtest*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    out["backtest_reports"] = "AVAILABLE" if bt else "NOT_CONFIGURED"
    out["local_reports"] = "AVAILABLE" if rb else "NOT_CONFIGURED"
    return out


def run_source_health_check() -> Dict[str, Any]:
    registry = build_source_registry_entries()
    probes = {
        "Yahoo Finance": _probe_yahoo(),
        "Finnhub": _probe_finnhub(),
        "Polygon": _probe_polygon(),
        "Alpha Vantage": _probe_alpha_vantage(),
        "NewsAPI": _probe_newsapi(),
        "SEC EDGAR": _probe_sec_edgar(),
    }
    local = _local_reports_status()

    sources: List[Dict[str, Any]] = []
    for entry in registry:
        status = entry.enabled_status
        if entry.source_name in probes:
            status = probes[entry.source_name]
        sources.append({**entry.to_dict(), "health_status": status})

    for name, status in local.items():
        sources.append(
            {
                "source_name": name,
                "source_type": "report",
                "health_status": status,
            }
        )

    usable = sum(1 for s in sources if s.get("health_status") in ("AVAILABLE", "ENABLED", "MANUAL_ONLY"))
    overall = "ENABLED" if usable >= 4 else "WARNING" if usable >= 2 else "NOT_CONFIGURED"

    return {
        "title": "Source Health Check (DATAEDGE1)",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "overall_status": overall,
        "sources": sources,
        "summary": f"{usable}/{len(sources)} sources usable",
    }


def format_source_health_console(payload: Dict[str, Any]) -> str:
    lines = ["", "SOURCE HEALTH CHECK (DATAEDGE1)", "=" * 50, f"Overall: {payload.get('overall_status')}"]
    for s in payload.get("sources") or []:
        lines.append(f"  {s.get('source_name')}: {s.get('health_status')}")
    return "\n".join(lines)


def write_source_health_check(payload: Dict[str, Any]) -> Dict[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    import json

    js = REPORTS / f"source_health_check_{ts}.json"
    md = REPORTS / f"source_health_check_{ts}.md"
    js.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    md_lines = [
        f"# {payload.get('title')}",
        "",
        f"**Generated:** {payload.get('generated_at')}",
        f"**Overall:** {payload.get('overall_status')}",
        "",
        "## Sources",
        "",
    ]
    for s in payload.get("sources") or []:
        md_lines.append(f"- **{s.get('source_name')}:** {s.get('health_status')}")
    md.write_text("\n".join(md_lines), encoding="utf-8")
    return {"json": str(js), "markdown": str(md)}
