"""
Phase BT4 — Failure analysis engine.
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from datetime import datetime
from typing import Any, Dict, List, Optional

from src.backtest.validation_lab.common import load_latest_backtest, timestamp_slug


def _failure_causes(sample: Dict, horizon_key: str) -> List[str]:
    causes: List[str] = []
    ret = sample.get(horizon_key)
    if ret is None or float(ret) >= 0:
        return causes
    if sample.get("risk_status") == "BAD_RISK":
        causes.append("risk gate failed")
    if sample.get("setup_label") not in ("A", "B"):
        causes.append("weak technical grade")
    if sample.get("backtest_edge_label") in ("AVOID", "WEAK", "INSUFFICIENT"):
        causes.append("poor backtest label")
    if sample.get("volatility_regime") == "high_volatility":
        causes.append("high volatility regime")
    if sample.get("market_regime") == "bearish" and sample.get("trade_bias") == "long":
        causes.append("adverse market regime")
    if not causes:
        causes.append("unclassified weakness — review manually")
    return causes


def run_failure_analysis(backtest: Optional[Dict] = None) -> Dict[str, Any]:
    data = backtest or load_latest_backtest()
    if not data:
        return {"error": "No backtest report found."}
    samples = data.get("samples") or []
    h = f"return_{data.get('primary_horizon', 5)}d"

    failures = [s for s in samples if s.get(h) is not None and float(s[h]) < 0]
    cause_counter: Counter = Counter()
    by_ticker: Dict[str, int] = defaultdict(int)
    by_pattern: Dict[str, int] = defaultdict(int)
    by_regime: Dict[str, int] = defaultdict(int)

    detailed: List[Dict] = []
    for s in failures:
        causes = _failure_causes(s, h)
        for c in causes:
            cause_counter[c] += 1
        by_ticker[s.get("ticker", "?")] += 1
        by_pattern[s.get("pattern", "?")] += 1
        by_regime[s.get("market_regime", "?")] += 1
        detailed.append({"ticker": s.get("ticker"), "date": s.get("entry_date"), "causes": causes, "return": s.get(h)})

    return {
        "generated_at": datetime.utcnow().replace(microsecond=0).isoformat() + "Z",
        "failure_count": len(failures),
        "total_samples": len(samples),
        "failure_rate_pct": round(len(failures) / max(len(samples), 1) * 100, 1),
        "top_causes": cause_counter.most_common(10),
        "by_ticker": dict(sorted(by_ticker.items(), key=lambda x: -x[1])[:10]),
        "by_pattern": dict(sorted(by_pattern.items(), key=lambda x: -x[1])[:10]),
        "by_regime": dict(by_regime),
        "failure_details": detailed[:50],
        "disclaimer": "Evidence-based grouping only — not blame assignment.",
    }


def write_failure_analysis_reports(payload: Dict[str, Any]) -> Dict[str, str]:
    from src.backtest.validation_lab.common import REPORTS

    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = timestamp_slug()
    json_path = REPORTS / f"failure_analysis_{ts}.json"
    md_path = REPORTS / f"failure_analysis_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    lines = [
        "# Failure Analysis",
        "",
        f"Failures: {payload.get('failure_count')} / {payload.get('total_samples')} "
        f"({payload.get('failure_rate_pct')}%)",
        "",
        "## Top Causes",
        "",
    ]
    for cause, count in payload.get("top_causes") or []:
        lines.append(f"- {cause}: {count}")
    md_path.write_text("\n".join(lines), encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}


def format_failure_console(payload: Dict[str, Any]) -> str:
    if payload.get("error"):
        return f"❌ {payload['error']}"
    lines = [
        f"\nFAILURE ANALYSIS — {payload.get('failure_count')} weak outcomes "
        f"({payload.get('failure_rate_pct')}%)"
    ]
    for cause, count in (payload.get("top_causes") or [])[:5]:
        lines.append(f"  · {cause}: {count}")
    return "\n".join(lines)
