"""
Regime-aware rule diagnostics from validation backtest samples.
"""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

REPORTS = Path(__file__).resolve().parents[2] / "reports"

REGIMES = (
    "bullish",
    "bearish",
    "sideways",
    "high_volatility",
    "low_volatility",
    "sector_strength",
    "sector_weakness",
    "earnings_season",
    "non_earnings",
    "risk_on",
    "risk_off",
)


def _regime_key(sample: Dict[str, Any]) -> str:
    mr = sample.get("market_regime") or "sideways"
    vr = sample.get("volatility_regime") or ""
    if "high" in str(vr):
        return "high_volatility"
    if "low" in str(vr):
        return "low_volatility"
    if mr == "bullish":
        return "bullish"
    if mr == "bearish":
        return "bearish"
    return "sideways"


def build_regime_diagnostics(backtest: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    from src.backtest.validation_lab.common import load_latest_backtest

    data = backtest or load_latest_backtest()
    if not data:
        return {"error": "No backtest report found."}
    h = f"return_{data.get('primary_horizon', 5)}d"
    groups: Dict[str, List[float]] = defaultdict(list)
    setup_groups: Dict[str, Dict[str, List[float]]] = defaultdict(lambda: defaultdict(list))

    for s in data.get("samples") or []:
        ret = s.get(h)
        if ret is None:
            continue
        rk = _regime_key(s)
        groups[rk].append(float(ret))
        sl = s.get("setup_label") or "unknown"
        setup_groups[rk][sl].append(float(ret))

    by_regime = []
    for regime, returns in sorted(groups.items()):
        n = len(returns)
        avg = sum(returns) / n if n else 0
        win = sum(1 for r in returns if r > 0) / max(n, 1) * 100
        by_regime.append(
            {
                "regime": regime,
                "count": n,
                "avg_return": round(avg, 3),
                "win_rate": round(win, 1),
                "robustness": "insufficient" if n < 15 else "developing" if n < 30 else "promising",
                "setups": {
                    k: {"count": len(v), "avg": round(sum(v) / len(v), 3) if v else 0}
                    for k, v in setup_groups[regime].items()
                },
            }
        )

    return {
        "generated_at": datetime.utcnow().replace(microsecond=0).isoformat() + "Z",
        "horizon": h,
        "by_regime": by_regime,
        "risk_gate_note": "Compare risk_status OK vs BAD_RISK within each regime manually",
        "overfitting_warnings": [r["regime"] for r in by_regime if r["count"] < 15],
        "no_auto_rule_changes": True,
        "requires_human_approval": True,
    }


def write_regime_diagnostics_reports() -> Dict[str, str]:
    payload = build_regime_diagnostics()
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"regime_diagnostics_{ts}.json"
    md_path = REPORTS / f"regime_diagnostics_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    lines = ["# Regime Diagnostics", ""]
    for r in payload.get("by_regime") or []:
        lines.append(f"- **{r['regime']}** n={r['count']} avg={r['avg_return']}% win={r['win_rate']}%")
    md_path.write_text("\n".join(lines), encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}
