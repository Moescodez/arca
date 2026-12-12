"""
Transaction cost + slippage modeling for validation backtests (research only).
Does not claim profitability. No broker dependency.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional


DEFAULT_COMMISSION = 0.0
BASE_SLIPPAGE_BPS = 5.0


def estimate_stock_friction(
    sample: Dict[str, Any],
    *,
    gross_return_pct: float,
) -> Dict[str, Any]:
    """Estimate round-trip friction for stocks/ETFs from sample context."""
    vol_regime = str(sample.get("volatility_regime") or "")
    high_vol = "high" in vol_regime.lower()
    spread_bps = 8.0 if high_vol else 4.0
    slippage_bps = BASE_SLIPPAGE_BPS + (10.0 if high_vol else 0.0)
    liquidity_penalty_bps = 3.0
    volume_missing = sample.get("volume_regime") in (None, "unknown", "")
    if volume_missing:
        liquidity_penalty_bps += 5.0

    total_bps = spread_bps + slippage_bps + liquidity_penalty_bps + DEFAULT_COMMISSION
    estimated_cost_pct = round(total_bps / 100.0 * 2, 3)  # round-trip approx
    net = round(gross_return_pct - estimated_cost_pct, 3)
    complete = not volume_missing

    return {
        "asset_type": "stocks_etfs",
        "gross_return": gross_return_pct,
        "estimated_cost": estimated_cost_pct,
        "net_return_estimate": net,
        "spread_bps": spread_bps,
        "slippage_bps": slippage_bps,
        "commission": DEFAULT_COMMISSION,
        "liquidity_penalty_bps": liquidity_penalty_bps,
        "cost_model_used": "stock_etf_friction_v1",
        "cost_confidence": "medium" if complete else "low",
        "slippage_warning": high_vol or not complete,
        "cost_model_incomplete": not complete,
        "edge_survives_costs": net > 0 if gross_return_pct > 0 else False,
    }


def estimate_options_readiness_friction(sample: Dict[str, Any]) -> Dict[str, Any]:
    """Options readiness only — manual chain check required."""
    return {
        "asset_type": "options_readiness",
        "bid_ask_spread_risk": "manual chain check required",
        "iv_crush_risk": "earnings proximity unknown without calendar",
        "theta_decay_risk": "simulation only — no contract selected",
        "liquidity_risk": "open interest not loaded",
        "manual_contract_checklist": [
            "Confirm bid/ask spread %",
            "Confirm volume and open interest",
            "Confirm DTE vs setup horizon",
            "Confirm earnings/IV event risk",
        ],
        "cost_model_used": "options_readiness_v1",
        "cost_confidence": "low",
        "cost_model_incomplete": True,
        "disclaimer": "Research simulation only — no contract recommendations",
    }


def apply_costs_to_samples(samples: List[Dict[str, Any]], horizon_key: str = "return_5d") -> List[Dict[str, Any]]:
    out = []
    for s in samples:
        row = dict(s)
        gross = row.get(horizon_key)
        if gross is None:
            out.append(row)
            continue
        cost = estimate_stock_friction(row, gross_return_pct=float(gross))
        row.update(
            {
                "gross_return": cost["gross_return"],
                "estimated_cost": cost["estimated_cost"],
                "net_return_estimate": cost["net_return_estimate"],
                "cost_model_used": cost["cost_model_used"],
                "cost_confidence": cost["cost_confidence"],
                "slippage_warning": cost["slippage_warning"],
                "edge_survives_costs": cost["edge_survives_costs"],
            }
        )
        row["options_cost_readiness"] = estimate_options_readiness_friction(row)
        out.append(row)
    return out


def build_cost_model_report(backtest: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    from src.backtest.validation_lab.common import load_latest_backtest

    data = backtest or load_latest_backtest()
    if not data:
        return {"error": "No research_board_backtest report found."}
    h = f"return_{data.get('primary_horizon', 5)}d"
    samples = apply_costs_to_samples(data.get("samples") or [], h)
    survived = sum(1 for s in samples if s.get("edge_survives_costs"))
    eroded = sum(
        1
        for s in samples
        if s.get("gross_return") is not None
        and float(s["gross_return"]) > 0
        and not s.get("edge_survives_costs")
    )
    return {
        "sample_count": len(samples),
        "horizon_key": h,
        "cost_model_used": "stock_etf_friction_v1",
        "edge_survives_after_costs": survived,
        "positive_gross_eroded_by_costs": eroded,
        "samples_with_costs": samples[:50],
        "disclaimer": "Cost estimates are illustrative — not profitability claims.",
    }


def write_cost_model_report() -> Dict[str, str]:
    import json
    from datetime import datetime
    from pathlib import Path

    from src.backtest.validation_lab.common import REPORTS

    payload = build_cost_model_report()
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"cost_model_report_{ts}.json"
    md_path = REPORTS / f"cost_model_report_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    lines = [
        "# Cost Model Report",
        "",
        f"Samples: {payload.get('sample_count')}",
        f"Edge survives after costs: {payload.get('edge_survives_after_costs')}",
        f"Positive gross eroded: {payload.get('positive_gross_eroded_by_costs')}",
        "",
        f"*{payload.get('disclaimer')}*",
    ]
    md_path.write_text("\n".join(lines), encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}
