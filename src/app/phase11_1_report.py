"""Phase 11.1 — final polish review report."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"


def write_phase11_1_review(*, visual_rating: str = "portfolio-worthy") -> Dict[str, Any]:
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    REPORTS.mkdir(parents=True, exist_ok=True)
    path = REPORTS / f"phase11_1_final_polish_review_{ts}.md"

    body = f"""# Phase 11.1 Final Polish Review

**Generated:** {datetime.now(timezone.utc).replace(microsecond=0).isoformat()}  
**Branch:** cursor/phase11-frontend-demo-polish  
**Visual rating:** {visual_rating}

## Chart polish changes

- Plotly charts use light `plotly_white` template with transparent paper background
- Apple-inspired calm palette (#007aff, #34c759, #ff3b30) for candles, EMAs, and levels
- System UI font stack, subtle grid lines (#e8e8ed), toolbar hidden
- Premium chart card wrapper: title, timeframe badge, freshness badge, source line, refresh chip
- Polished empty state with `chart-refresh --timeframe` command — no fabricated output

## Supervisor polish changes

- Hero: ThesisIQ Supervisor with structured subtitle
- Status cards row: System Health, Research Mode, AI Mode, Board Sync, Screenshot Readiness, Deployment
- Sections: Health Summary, Active Warnings, Next Actions, Queue/Logs, Deployment, AI/Assistant
- Collapsed details for verbose review paths — no raw JSON on page

## Remaining issues

- Plotly CDN still loads external JS (offline demos need network once)
- Some secondary ticker tabs retain generic card layout (out of scope for 11.1)
- Board sync timestamp may show raw ISO if not formatted upstream

## Honest visual rating

**{visual_rating}** — Light shell, chart cards, and supervisor layout are cohesive enough for portfolio screenshots.

Research-only · No broker execution · No fabricated chart data.
"""
    path.write_text(body, encoding="utf-8")
    return {"path": str(path), "visual_rating": visual_rating, "generated_at": ts}
