"""Stage 4 attribution of causal price-action features to frozen M2K trades.

This module does not filter, resize, or resimulate entries.  It attaches only
features available at each native decision timestamp to the unchanged 181-trade
admitted fixed-q2/3R ledger and measures descriptive outcome differences.
"""

from __future__ import annotations

import gzip
import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from src.research.advanced_price_action.stage1_analysis import REPORT_ROOT
from src.research.advanced_price_action.stage234_common import (
    apply_holm, build_feature_frame, cluster_difference, write_json,
)
from src.research.advanced_price_action.stage234_spec import build_stage234_spec


OUTPUT_ROOT = REPORT_ROOT / "i_research_integration/v2_stage4"
TRADE_LEDGER = REPORT_ROOT / "h_trade_management/v1/trade_ledgers.csv"


def _events(path: Path) -> list[dict[str, Any]]:
    rows = []
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            row = json.loads(line)
            if row.get("instrument") == "M2K":
                rows.append(row)
    return rows


def _aligned(direction: str, state: str) -> bool:
    return (direction == "long" and state == "BULLISH") or (direction == "short" and state == "BEARISH")


def _side_aligned(direction: str, close: float, level: float) -> bool:
    return bool(math.isfinite(level) and ((direction == "long" and close > level)
                                         or (direction == "short" and close < level)))


def _trade_metrics(group: pd.DataFrame) -> dict[str, Any]:
    if group.empty:
        return {"trades": 0, "sessions": 0, "net_pnl_usd": 0.0, "win_rate": None,
                "profit_factor": None, "average_r": None, "maximum_drawdown_usd": None}
    pnl = group.pnl_usd.astype(float)
    gains, losses = float(pnl[pnl > 0].sum()), float(-pnl[pnl < 0].sum())
    equity = pnl.cumsum()
    drawdown = equity.cummax() - equity
    return {
        "trades": len(group), "sessions": int(group.session.nunique()),
        "net_pnl_usd": round(float(pnl.sum()), 2), "win_rate": round(float((pnl > 0).mean()), 6),
        "profit_factor": round(gains / losses, 6) if losses else None,
        "average_r": round(float((pnl / group.planned_risk_usd).mean()), 6),
        "maximum_drawdown_usd": round(float(drawdown.max()), 2),
    }


def _last_event(events: list[dict[str, Any]], decision: pd.Timestamp, session: str,
                timeframe: str, maximum_age_minutes: int) -> dict[str, Any] | None:
    candidates = []
    for event in events:
        if event["timeframe"] != timeframe or event["evidence"]["session_end_date"] != session:
            continue
        available = pd.Timestamp(event["available_at"])
        if available.tzinfo is not None:
            available = available.tz_convert("America/New_York").tz_localize(None)
        age = (decision - available).total_seconds() / 60
        if 0 <= age <= maximum_age_minutes:
            candidates.append((available, event))
    return max(candidates, key=lambda value: value[0])[1] if candidates else None


def attribute_trades() -> pd.DataFrame:
    spec = build_stage234_spec()
    frame = build_feature_frame("M2K", 5)
    native = pd.read_csv(TRADE_LEDGER)
    native = native.loc[native.variant == "FIXED_3R"].copy()
    native["entry_time"] = pd.to_datetime(native.entry_time)
    native["session"] = native.entry_time.dt.strftime("%Y-%m-%d")
    candles = _events(REPORT_ROOT / "f_candlesticks/v1/events.jsonl.gz")
    charts = _events(REPORT_ROOT / "g_chart_patterns/v1/events.jsonl.gz")
    rows = []
    for trade in native.sort_values("entry_time").itertuples():
        candidates = frame.loc[
            (frame.session_end_date.astype(str) == trade.session)
            & (frame.bar_end_et.dt.tz_localize(None) <= trade.entry_time)
        ]
        if candidates.empty:
            raise ValueError(f"no completed M2K feature bar before trade {trade.trade_number}")
        feature = candidates.iloc[-1]
        close, atr = float(feature.close), float(feature.atr14)
        levels = [feature.previous_session_high, feature.previous_session_low,
                  feature.opening_range_high, feature.opening_range_low,
                  feature.session_vwap, feature.ema20, feature.ema50, feature.ema200]
        near_level = math.isfinite(atr) and atr > 0 and any(
            math.isfinite(float(level)) and abs(close - float(level)) <= spec["stage2"]["zone_half_width_atr"] * atr
            for level in levels
        )
        decision = pd.Timestamp(feature.bar_end_et).tz_localize(None)
        candle = _last_event(candles, decision, trade.session, "5m", 5)
        chart = _last_event(charts, decision, trade.session, "5m", 30)
        rows.append({
            "trade_number": int(trade.trade_number), "session": trade.session,
            "entry_time": trade.entry_time.isoformat(), "decision_bar_end": decision.isoformat(),
            "direction": trade.direction, "pnl_usd": float(trade.pnl_usd),
            "planned_risk_usd": float(trade.planned_risk_usd),
            "15m_established_aligned": _aligned(trade.direction, str(feature["15m_trend_state"]))
                                      and feature["15m_trend_stage"] == "ESTABLISHED",
            "60m_primary_aligned": _aligned(trade.direction, str(feature["60m_trend_state"])),
            "ema20_side_aligned": _side_aligned(trade.direction, close, float(feature.ema20)),
            "ema50_side_aligned": _side_aligned(trade.direction, close, float(feature.ema50)),
            "ema200_side_aligned": _side_aligned(trade.direction, close, float(feature.ema200)),
            "vwap_side_aligned": _side_aligned(trade.direction, close, float(feature.session_vwap)),
            "elevated_relative_volume": feature.volume_state in {"ELEVATED_VOLUME", "EXCEPTIONAL_VOLUME"},
            "relative_volume_available": feature.volume_state != "UNKNOWN",
            "near_frozen_level": bool(near_level),
            "recent_candle_present": candle is not None,
            "recent_candle_aligned": bool(candle and _aligned(trade.direction, candle["direction"])),
            "recent_candle_pattern": candle["evidence"]["pattern"] if candle else None,
            "recent_chart_present": chart is not None,
            "recent_chart_aligned": bool(chart and _aligned(trade.direction, chart["direction"])),
            "recent_chart_pattern": chart["evidence"]["pattern"] if chart else None,
        })
    return pd.DataFrame(rows)


def run_stage4() -> dict[str, Any]:
    spec = build_stage234_spec()
    trades = attribute_trades()
    features = [
        "15m_established_aligned", "60m_primary_aligned", "ema20_side_aligned",
        "ema50_side_aligned", "ema200_side_aligned", "vwap_side_aligned",
        "elevated_relative_volume", "near_frozen_level", "recent_candle_aligned",
        "recent_chart_aligned",
    ]
    comparisons = []
    for feature in features:
        left, right = trades.loc[trades[feature]], trades.loc[~trades[feature]]
        effect = cluster_difference(left, right, "pnl_usd") if len(left) and len(right) else {
            "difference": None, "cluster_bootstrap_ci95": [None, None], "bootstrap_sign_p": None,
        }
        comparisons.append({
            "feature": feature, "aligned_or_present": _trade_metrics(left),
            "other": _trade_metrics(right), "event_count": len(left), "control_count": len(right),
            "event_sessions": int(left.session.nunique()), "control_sessions": int(right.session.nunique()),
            **effect,
            "minimum_sample_met": bool(len(left) >= 30 and len(right) >= 30
                                       and left.session.nunique() >= 20 and right.session.nunique() >= 20),
        })
    apply_holm(comparisons)
    OUTPUT_ROOT.mkdir(parents=True, exist_ok=True)
    trades.to_csv(OUTPUT_ROOT / "m2k_fixed_q2_3r_attributed_ledger.csv", index=False)
    # Keep nested metric records inspectable in JSON; use a flattened CSV for quick review.
    write_json(OUTPUT_ROOT / "feature_comparisons.json", comparisons)
    flat = []
    for row in comparisons:
        flat.append({
            "feature": row["feature"], "true_trades": row["aligned_or_present"]["trades"],
            "false_trades": row["other"]["trades"],
            "true_net_pnl_usd": row["aligned_or_present"]["net_pnl_usd"],
            "false_net_pnl_usd": row["other"]["net_pnl_usd"],
            "true_average_r": row["aligned_or_present"]["average_r"],
            "false_average_r": row["other"]["average_r"],
            "mean_pnl_difference_usd": row["difference"],
            "ci95": row["cluster_bootstrap_ci95"], "bootstrap_sign_p": row["bootstrap_sign_p"],
            "holm_adjusted_p": row["holm_adjusted_p"],
            "minimum_sample_met": row["minimum_sample_met"],
            "survives_holm_and_sample_gate": row["survives_holm_and_sample_gate"],
        })
    pd.DataFrame(flat).to_csv(OUTPUT_ROOT / "feature_comparisons.csv", index=False)
    stage1 = json.loads((REPORT_ROOT / "h_trade_management/v1/results.json").read_text(encoding="utf-8"))
    result = {
        "schema_version": "advanced_price_action_stage4_results_v1",
        "spec_sha256": spec["spec_sha256"], "trades_attributed": len(trades),
        "baseline_fixed_3r": stage1["simulated_results"]["FIXED_3R"],
        "comparisons": len(comparisons),
        "robust_associations": sum(row["survives_holm_and_sample_gate"] for row in comparisons),
        "new_strategy_or_exit_variants_run": 0,
        "variant_decision": (
            "No registered Stage 2 or Stage 3 comparison survived both the minimum-sample and Holm gates; "
            "therefore the frozen Stage 4 policy did not authorize new entry or exit variants."
        ),
        "validation_and_holdout_accessed": False, "broker_execution_enabled": False,
    }
    write_json(OUTPUT_ROOT / "results.json", result)
    return result


if __name__ == "__main__":
    print(json.dumps(run_stage4(), indent=2, sort_keys=True))
