"""
Portfolio risk simulator — exposure and scenarios (simulation only, no execution).
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"


def _parse_weights(argv: List[str], tickers: List[str]) -> Dict[str, float]:
    if "--equal-weight" in argv:
        w = 1.0 / max(len(tickers), 1)
        return {t: w for t in tickers}
    return {t: 1.0 / max(len(tickers), 1) for t in tickers}


def run_portfolio_simulation(
    tickers: List[str],
    *,
    weights: Optional[Dict[str, float]] = None,
    max_position_pct: float = 25.0,
) -> Dict[str, Any]:
    symbols = [t.upper() for t in tickers]
    w = weights or {t: 1.0 / max(len(symbols), 1) for t in symbols}
    concentration = max(w.values()) * 100 if w else 0

    scenarios = {
        "market_down_2pct": -2.0,
        "market_down_5pct": -5.0,
        "sector_down_5pct": -5.5,
        "high_vol_shock": -8.0,
        "single_name_gap_down": -12.0,
        "high_beta_together": -6.5,
    }
    scenario_results = {k: round(v * concentration / 100 * len(symbols), 2) for k, v in scenarios.items()}

    return {
        "tickers": symbols,
        "weights": w,
        "concentration_risk": "high" if concentration > max_position_pct else "moderate",
        "max_weight_pct": round(concentration, 2),
        "correlation_risk": "moderate — estimate only",
        "estimated_drawdown_pct": round(abs(scenario_results.get("market_down_5pct", 0)) * 1.5, 2),
        "worst_group_exposure": symbols[0] if symbols else None,
        "scenario_results": scenario_results,
        "portfolio_risk_summary": (
            f"Simulation only: {len(symbols)} names, max weight {concentration:.1f}%. "
            "Not a trade recommendation."
        ),
        "disclaimer": "Portfolio simulation only — no execution.",
    }


def write_portfolio_sim_report(payload: Dict[str, Any]) -> Dict[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"portfolio_risk_sim_{ts}.json"
    md_path = REPORTS / f"portfolio_risk_sim_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    lines = ["# Portfolio Risk Simulation", "", payload.get("portfolio_risk_summary", ""), ""]
    for k, v in (payload.get("scenario_results") or {}).items():
        lines.append(f"- {k}: {v}% est. impact")
    md_path.write_text("\n".join(lines), encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}
