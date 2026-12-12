"""Bounded RTY development-only market discovery synthesis.

This module intentionally writes a new versioned evidence layer.  It does not
rewrite the frozen Stage 1-4 artifacts.  In particular it corrects two outcome
interpretation problems discovered during independent review:

* forward windows stop at the event's RTH session boundary; and
* outcomes are four-state (continuation/reversal/neither/ambiguous), so a
  no-hit observation is not called a reversal and a same-bar two-sided hit is
  not assigned an unknowable order.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import math
from pathlib import Path
from typing import Any, Iterable

import numpy as np
import pandas as pd

from src.backtest.futures_acquisition import ROOT
from src.research.advanced_price_action.stage1_analysis import (
    add_trend_features,
    add_volume_states,
    load_admitted_rth,
    resample_rth,
)
from src.research.advanced_price_action.stage1_spec import build_stage1_spec
from src.research.advanced_price_action.stage234_common import (
    apply_holm,
    build_feature_frame,
    cluster_difference,
    read_jsonl,
)
from src.research.advanced_price_action.stage234_spec import build_stage234_spec


APA_ROOT = ROOT / "reports/futures/advanced_price_action"
TV_ROOT = ROOT / "reports/futures/tradingview_orb15_refinement"
OUTPUT_ROOT = ROOT / "reports/futures/rty_market_discovery/v1"
TIMEFRAME_NAMES = {1: "1m", 5: "5m", 15: "15m", 60: "1h", 390: "1d"}
FAMILY_FILES = {
    "level": APA_ROOT / "e_levels_and_emas/v1/events.jsonl.gz",
    "candlestick": APA_ROOT / "f_candlesticks/v1/events.jsonl.gz",
    "chart": APA_ROOT / "g_chart_patterns/v1/events.jsonl.gz",
}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8")


def _read_checkpoint(timeframe: str) -> dict[str, Any]:
    path = APA_ROOT / f"checkpoints/RTY_{timeframe}_v1.json.gz"
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        return json.load(handle)


def _four_state_outcome(
    frame: pd.DataFrame, index: int, direction: str, horizon: int,
) -> dict[str, Any]:
    """Classify a fixed horizon without crossing the RTH session.

    Intrabar ordering is unavailable in OHLC bars.  If both barriers first
    appear in the same bar, the only defensible label is AMBIGUOUS.
    """
    current = frame.loc[index]
    future = frame.loc[
        (frame.index > index)
        & (frame.session_end_date.astype(str) == str(current.session_end_date))
        & (frame.selected_contract.astype(str) == str(current.selected_contract))
    ].head(horizon)
    if len(future) < horizon or not math.isfinite(float(current.atr14)) or current.atr14 <= 0:
        return {"state": "CENSORED", "censored": True, "horizon_observed": len(future)}
    start, atr = float(current.close), float(current.atr14)
    for offset, bar in enumerate(future.itertuples(), start=1):
        if direction == "BULLISH":
            favorable = float(bar.high) - start >= atr
            adverse = start - float(bar.low) >= atr
        else:
            favorable = start - float(bar.low) >= atr
            adverse = float(bar.high) - start >= atr
        if favorable and adverse:
            return {"state": "AMBIGUOUS", "censored": False, "first_hit_bar": offset}
        if favorable:
            return {"state": "CONTINUATION", "censored": False, "first_hit_bar": offset}
        if adverse:
            return {"state": "REVERSAL", "censored": False, "first_hit_bar": offset}
    return {"state": "NEITHER", "censored": False, "first_hit_bar": None}


def _frame_index(frame: pd.DataFrame) -> dict[tuple[str, str], int]:
    return {
        (str(row.selected_contract), pd.Timestamp(row.bar_end_utc).isoformat()): int(index)
        for index, row in frame.iterrows()
    }


def _correct_stage1() -> tuple[pd.DataFrame, dict[str, Any]]:
    spec = build_stage1_spec()
    minute = load_admitted_rth("RTY")
    frozen_events = [
        row for row in read_jsonl(APA_ROOT / "b_retracement_reversal/v1/events.jsonl.gz")
        if row["instrument"] == "RTY"
    ]
    frozen_labels = {
        row["event_id"]: row
        for row in read_jsonl(APA_ROOT / "b_retracement_reversal/v1/outcome_labels.jsonl.gz")
    }
    rows: list[dict[str, Any]] = []
    raw_checkpoint_events = sum(
        len(_read_checkpoint(TIMEFRAME_NAMES[minutes])["retracement_events"])
        for minutes in spec["timeframes_minutes"]
    )
    crossed_before = 0
    total_before = 0
    for minutes in spec["timeframes_minutes"]:
        name = TIMEFRAME_NAMES[minutes]
        events = [row for row in frozen_events if row["timeframe"] == name]
        bars = add_trend_features(
            add_volume_states(resample_rth(minute, minutes), spec["volume"]["baseline_sessions"]), spec
        )
        lookup = _frame_index(bars)
        horizon = int(spec["retracement"]["outcome_horizon_bars"][str(minutes)])
        for event in events:
            old = frozen_labels[event["event_id"]]
            total_before += 1
            if pd.Timestamp(old["horizon_end"]).date() != pd.Timestamp(event["available_at"]).date():
                crossed_before += 1
            key = (str(event["contract"]), pd.Timestamp(event["available_at"]).isoformat())
            index = lookup.get(key)
            result = {"state": "CENSORED", "censored": True, "horizon_observed": 0}
            if index is not None:
                result = _four_state_outcome(bars, index, event["direction"], horizon)
            rows.append({
                "source": "stage1_retracement", "event_id": event["event_id"],
                "timeframe": name, "session": str(event["evidence"]["session_end_date"]),
                "family": event["family"], "pattern": event["evidence"].get("bucket", "CONFIRMED_REVERSAL"),
                "volume_condition": "ABNORMAL_OPPOSING" if event["evidence"].get("abnormal_opposing_volume")
                else "NOT_ABNORMAL_OPPOSING", "direction": event["direction"], **result,
            })
    frame = pd.DataFrame(rows)
    audit = {
        "raw_checkpoint_event_rows": raw_checkpoint_events,
        "unique_frozen_event_ids": len(frozen_events),
        "duplicate_checkpoint_rows_removed": raw_checkpoint_events - len(frozen_events),
        "old_labels_total": total_before,
        "old_labels_crossing_session_boundary": crossed_before,
        "old_cross_session_rate": round(crossed_before / total_before, 6),
        "new_censored": int((frame.state == "CENSORED").sum()),
        "new_label_policy": "same RTH session only; continuation/reversal/neither/ambiguous",
    }
    return frame, audit


def _pattern_name(event: dict[str, Any], family: str) -> str:
    if family == "level":
        return f"{event['evidence']['level_name']}::{event['family']}"
    return str(event["evidence"]["pattern"])


def _control_candidates(frame: pd.DataFrame, event: dict[str, Any], family: str,
                        occupied: set[int]) -> pd.DataFrame:
    index = int(event["evidence"]["bar_index"])
    row = frame.loc[index]
    available = row.volume_state != "UNKNOWN"
    base = (
        (frame.clock_bin_30m == row.clock_bin_30m)
        & ((frame.volume_state != "UNKNOWN") == available)
        & (frame.session_end_date != row.session_end_date)
        & (~frame.index.isin(occupied))
    )
    if family == "level":
        base &= frame["15m_trend_state"] == row["15m_trend_state"]
    else:
        base &= frame["_prior_trend_control"] == event["evidence"].get("prior_trend")
    return frame.loc[base]


def _correct_patterns() -> tuple[pd.DataFrame, pd.DataFrame, dict[str, Any]]:
    spec = build_stage234_spec()
    frames: dict[str, pd.DataFrame] = {}
    for name, minutes in (("5m", 5), ("15m", 15)):
        frame = build_feature_frame("RTY", minutes).copy()
        frame["_prior_trend_control"] = frame.groupby(
            ["selected_contract", "session_end_date"], sort=False
        ).trend_state.shift(1)
        frames[name] = frame
    event_rows: list[dict[str, Any]] = []
    comparison_rows: list[dict[str, Any]] = []
    audit: dict[str, Any] = {}
    for family, path in FAMILY_FILES.items():
        events = [row for row in read_jsonl(path) if row["instrument"] == "RTY"]
        corrected: list[dict[str, Any]] = []
        for timeframe in sorted({str(row["timeframe"]) for row in events}):
            frame = frames[timeframe]
            timeframe_events = [row for row in events if str(row["timeframe"]) == timeframe]
            occupied = {int(row["evidence"]["bar_index"]) for row in timeframe_events}
            horizon = int(
                spec["stage2"]["outcome_horizon_bars"] if family == "level"
                else spec["stage3"]["outcome_horizon_bars"][timeframe.removesuffix("m")]
            )
            for event in timeframe_events:
                index = int(event["evidence"]["bar_index"])
                result = _four_state_outcome(frame, index, event["direction"], horizon)
                row = {
                    "source": family, "event_id": event["event_id"], "timeframe": timeframe,
                    "session": str(event["evidence"]["session_end_date"]),
                    "available_at": event["available_at"], "family": event["family"],
                    "pattern": _pattern_name(event, family), "direction": event["direction"], **result,
                    "control_id": None, "control_index": None, "control_session": None,
                    "control_state": None, "control_censored": None,
                }
                candidates = _control_candidates(frame, event, family, occupied)
                if not candidates.empty:
                    digest = int(hashlib.sha256(event["event_id"].encode()).hexdigest()[:12], 16)
                    control_index = int(candidates.index[digest % len(candidates)])
                    control = _four_state_outcome(frame, control_index, event["direction"], horizon)
                    row.update({
                        "control_id": f"RTY:{timeframe}:{control_index}",
                        "control_index": control_index,
                        "control_session": str(frame.loc[control_index].session_end_date),
                        "control_state": control["state"],
                        "control_censored": control["censored"],
                    })
                corrected.append(row); event_rows.append(row)
        corrected_df = pd.DataFrame(corrected)
        reuse = corrected_df.control_id.dropna().value_counts()
        audit[family] = {
            "events": len(corrected_df),
            "events_by_timeframe": corrected_df.timeframe.value_counts().sort_index().to_dict(),
            "states_by_timeframe": {
                timeframe: group.state.value_counts().sort_index().to_dict()
                for timeframe, group in corrected_df.groupby("timeframe")
            },
            "control_assignments": int(reuse.sum()),
            "unique_control_ids": int(len(reuse)),
            "maximum_control_reuse": int(reuse.max()) if len(reuse) else 0,
        }
        for (timeframe, pattern), group_all in corrected_df.groupby(["timeframe", "pattern"]):
            pairs = group_all.loc[
                group_all.control_id.notna()
                & (group_all.state != "CENSORED")
                & (group_all.control_state != "CENSORED")
            ].copy()
            group = pairs[["event_id", "session", "state"]].copy()
            control = pairs[["event_id", "control_session", "control_state"]].rename(
                columns={"control_session": "session", "control_state": "state"}
            )
            group["continuation_indicator"] = (group.state == "CONTINUATION").astype(float)
            control["continuation_indicator"] = (control.state == "CONTINUATION").astype(float)
            comparison = {"difference": None, "cluster_bootstrap_ci95": [None, None],
                          "bootstrap_sign_p": None}
            if not group.empty and not control.empty:
                comparison = cluster_difference(group, control, "continuation_indicator")
            comparison_rows.append({
                "family_group": family, "timeframe": timeframe, "pattern": pattern,
                "event_count": len(group), "control_count": len(control),
                "candidate_event_rows": len(group_all),
                "pair_incomplete_or_censored": len(group_all) - len(pairs),
                "event_sessions": int(group.session.nunique()),
                "control_sessions": int(control.session.nunique()),
                "event_continuation_rate": round(float(group.continuation_indicator.mean()), 6)
                if len(group) else None,
                "control_continuation_rate": round(float(control.continuation_indicator.mean()), 6)
                if len(control) else None,
                "event_reversal_rate": round(float((group.state == "REVERSAL").mean()), 6)
                if len(group) else None,
                "event_neither_rate": round(float((group.state == "NEITHER").mean()), 6)
                if len(group) else None,
                "event_ambiguous_rate": round(float((group.state == "AMBIGUOUS").mean()), 6)
                if len(group) else None,
                **comparison,
                "minimum_sample_met": bool(len(group) >= 30 and len(control) >= 30
                                            and group.session.nunique() >= 20
                                            and control.session.nunique() >= 20),
            })
    comparisons = pd.DataFrame(comparison_rows)
    for family in FAMILY_FILES:
        positions = comparisons.index[comparisons.family_group == family].tolist()
        subset = [comparisons.loc[position].to_dict() for position in positions]
        apply_holm(subset)
        for position, result in zip(positions, subset):
            comparisons.loc[position, "holm_adjusted_p"] = result.get("holm_adjusted_p")
            comparisons.loc[position, "survives_holm_and_sample_gate"] = result.get(
                "survives_holm_and_sample_gate", False
            )
    events = pd.DataFrame(event_rows)
    key_counts = events.groupby(["session", "available_at"]).size()
    audit["overlap"] = {
        "events_at_shared_timestamps": int(key_counts.loc[key_counts > 1].sum()),
        "shared_session_timestamps": int((key_counts > 1).sum()),
        "all_events": len(events),
    }
    return events, comparisons, audit


def _strategy_summary(admitted_sessions: list[str]) -> dict[str, Any]:
    path = TV_ROOT / "native_exports/corrected/RTY_5m_breakout_retest_3R.csv"
    source_spec = ROOT / "src/backtest/tradingview_orb15_spec_v1_3.py"
    analysis_path = TV_ROOT / "independent_analysis.json"
    independent = _json(analysis_path)
    reviewed = independent["corrected"]["RTY_5m_breakout_retest_3R"]
    data = pd.read_csv(path)
    exits = data.loc[data.Type.str.startswith("Exit")].copy()
    exits["timestamp"] = pd.to_datetime(exits["Date and time"])
    entries = data.loc[data.Type.str.startswith("Entry")].copy()
    entries["timestamp"] = pd.to_datetime(entries["Date and time"])
    thirds = np.array_split(np.array(admitted_sessions), 3)
    periods = []
    for number, sessions in enumerate(thirds, start=1):
        subset = exits.loc[exits.timestamp.dt.strftime("%Y-%m-%d").isin(set(sessions))]
        wins = subset.loc[subset["Net PnL USD"] > 0, "Net PnL USD"].sum()
        losses = -subset.loc[subset["Net PnL USD"] < 0, "Net PnL USD"].sum()
        periods.append({
            "period": number, "start": str(sessions[0]), "end": str(sessions[-1]),
            "admitted_sessions": len(sessions), "trades": len(subset),
            "net_pnl_usd": float(subset["Net PnL USD"].sum()),
            "profit_factor": round(float(wins / losses), 6) if losses else None,
        })
    winners = int((exits["Net PnL USD"] > 0).sum())
    return {
        "strategy_id": "tv-orb15-rty-5m-breakout-retest-3r-v1_3",
        "native_export": str(path.relative_to(ROOT)), "sha256": _sha256(path),
        "provenance_status": "DISTINCT_EXPORT; not one of the three byte-identical unresolved 1m files",
        "claim_sources": [
            {"path": str(source_spec.relative_to(ROOT)), "sha256": _sha256(source_spec)},
            {"path": str(analysis_path.relative_to(ROOT)), "sha256": _sha256(analysis_path)},
        ],
        "binding_limitation": (
            "No single receipt binds this CSV hash to the claimed source/settings and account replay; "
            "cost, slippage, drawdown, and Topstep values are inherited review claims, not newly certified."
        ),
        "rules": {
            "opening_range": "09:30-09:45 ET", "timeframe": "5m",
            "trigger": "close outside OR, later boundary touch and close on breakout side within 30 minutes",
            "entry": "market at next bar open after retest confirmation, strictly before 11:00 ET",
            "cancellation": "no valid retest within 30 minutes, next entry time >=11:00 ET, or initial risk >$500",
            "invalidation": "close through opposite opening-range edge; protective stop remains at that edge",
            "stop": "opposite opening-range edge", "target": "3R", "forced_flat": "15:55 ET",
            "size": 1, "max_initial_risk_usd": 500, "session_loss_limit_usd": 1000,
            "commission_usd_per_contract_order": 2.5, "baseline_slippage_ticks_per_order": 1,
        },
        "metrics": {
            "trades": len(exits), "winners": winners,
            "win_rate": round(winners / len(exits), 6),
            "net_pnl_usd": float(exits["Net PnL USD"].sum()),
            "expectancy_usd": round(float(exits["Net PnL USD"].mean()), 3),
            "profit_factor": reviewed["metrics"]["profit_factor"],
            "realized_plus_mae_drawdown_usd": reviewed["independent_realized_plus_mae_drawdown_usd"],
        },
        "cost_stress": [
            {
                "slippage_ticks_per_order": ticks,
                "trades": independent["holiday_corrected_mini_stress"][key]["metrics"]["trades"],
                "net_pnl_usd": independent["holiday_corrected_mini_stress"][key]["metrics"]["net_pnl_usd"],
                "profit_factor": independent["holiday_corrected_mini_stress"][key]["metrics"]["profit_factor"],
                "account_breached": independent["holiday_corrected_mini_stress"][key]["topstep_50k"]["breached"],
                "minimum_intratrade_buffer_usd": independent["holiday_corrected_mini_stress"][key]["topstep_50k"]["minimum_intratrade_buffer_usd"],
            }
            for ticks, key in (
                (2, "RTY_5m_breakout_retest_3R_slip2"),
                (3, "RTY_5m_breakout_retest_3R_slip3"),
            )
        ],
        "account_path": {
            "breached": reviewed["topstep_50k"]["breached"],
            "minimum_intratrade_buffer_usd": reviewed["topstep_50k"]["minimum_intratrade_buffer_usd"],
            "ending_balance_usd": reviewed["topstep_50k"]["ending_balance_usd"],
            "profit_target_met": reviewed["topstep_50k"]["profit_target_met"],
        },
        "chronological_thirds": periods,
        "entry_clock_bins": entries.timestamp.dt.floor("30min").dt.strftime("%H:%M").value_counts().sort_index().to_dict(),
        "best_trade": exits.loc[exits["Net PnL USD"].idxmax(), [
            "Trade number", "Date and time", "Net PnL USD", "Favorable excursion USD", "Adverse excursion USD"
        ]].to_dict(),
        "worst_trade": exits.loc[exits["Net PnL USD"].idxmin(), [
            "Trade number", "Date and time", "Net PnL USD", "Favorable excursion USD", "Adverse excursion USD"
        ]].to_dict(),
        "disposition": "DEFER_CONFIRMATION_INSUFFICIENT_INDEPENDENT_OBSERVATIONS",
    }


def _bootstrap_retracement(stage1: pd.DataFrame) -> dict[str, Any]:
    sample = stage1.loc[
        (stage1.timeframe == "5m") & (stage1.pattern == "REVERSAL_WARNING")
        & (stage1.state != "CENSORED")
    ].copy()
    sample["reversal_indicator"] = (sample.state == "REVERSAL").astype(float)
    left = sample.loc[sample.volume_condition == "ABNORMAL_OPPOSING"]
    right = sample.loc[sample.volume_condition == "NOT_ABNORMAL_OPPOSING"]
    comparison = cluster_difference(left, right, "reversal_indicator")
    return {
        "event_definition": "5m 30-50% retracement warning",
        "outcome_denominator": "all same-session uncensored observations; neither and ambiguous remain non-reversals",
        "abnormal_opposing": {"events": len(left), "sessions": int(left.session.nunique()),
                               "reversal_rate": round(float(left.reversal_indicator.mean()), 6)},
        "not_abnormal_opposing": {"events": len(right), "sessions": int(right.session.nunique()),
                                   "reversal_rate": round(float(right.reversal_indicator.mean()), 6)},
        **comparison,
    }


def _trend_rows() -> list[dict[str, Any]]:
    rows = [row for row in _json(APA_ROOT / "a_trend_lifecycle/v1/summary.json")
            if row["instrument"] == "RTY"]
    return sorted(rows, key=lambda row: (list(TIMEFRAME_NAMES.values()).index(row["timeframe"]), row["direction"]))


def _plot(trends: list[dict[str, Any]], strategy: dict[str, Any], path: Path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib import pyplot as plt

    path.parent.mkdir(parents=True, exist_ok=True)
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.5))
    usable = [row for row in trends if row["timeframe"] != "1d"]
    for direction, color in (("BULLISH", "#0b7a75"), ("BEARISH", "#c43d4b")):
        selected = [row for row in usable if row["direction"] == direction]
        axes[0].plot([row["timeframe"] for row in selected], [row["km_median_bars"] for row in selected],
                     marker="o", label=direction.title(), color=color)
    axes[0].set_title("RTY established-trend duration")
    axes[0].set_ylabel("Kaplan-Meier median bars")
    axes[0].legend(frameon=False)
    thirds = strategy["chronological_thirds"]
    axes[1].bar([f"T{row['period']}" for row in thirds], [row["net_pnl_usd"] for row in thirds],
                color=["#0b7a75" if row["net_pnl_usd"] >= 0 else "#c43d4b" for row in thirds])
    axes[1].axhline(0, color="#333", linewidth=.8)
    axes[1].set_title("Existing distinct 5m ORB retest export")
    axes[1].set_ylabel("Net P&L (USD), chronological thirds")
    fig.suptitle("RTY development evidence — admitted sessions only")
    fig.tight_layout()
    fig.savefig(path, dpi=160)
    plt.close(fig)


def _markdown(snapshot: dict[str, Any]) -> str:
    strategy = snapshot["existing_executable_strategy"]
    retracement = snapshot["corrected_retracement_comparison"]
    periods = "\n".join(
        f"| T{row['period']} | {row['start']}–{row['end']} | {row['trades']} | ${row['net_pnl_usd']:,.0f} | "
        f"{('undefined' if row['profit_factor'] is None else format(row['profit_factor'], '.3f'))} |"
        for row in strategy["chronological_thirds"]
    )
    trend_lines = "\n".join(
        f"| {row['timeframe']} | {row['direction'].title()} | {row['episodes']} | {row['km_median_bars']} | "
        f"{row['median_max_retracement_atr']:.3f} |"
        for row in snapshot["trend_lifecycle"]
    )
    top = snapshot["top_corrected_comparisons"]
    comparison_lines = "\n".join(
        f"| {row['family_group']} | {row['timeframe']} | {row['pattern']} | {row['event_count']} | "
        f"{row['event_continuation_rate']:.3f} | {row['control_continuation_rate']:.3f} | "
        f"{row['difference']:+.3f} | {row['holm_adjusted_p']:.3f} |"
        for row in top if row["difference"] is not None
    )
    return f"""# RTY Market Discovery Playbook — v1

## Decision summary

This is a bounded, development-only first cycle over **{snapshot['coverage']['admitted_sessions']} admitted RTY RTH sessions** ({snapshot['coverage']['first_session']} through {snapshot['coverage']['last_session']}). Validation and holdout remained sealed. The corrected analysis found **{snapshot['robust_corrected_associations']} Holm-robust associations**, so Phase 4 promotes **no new executable strategy** and no new backtest was opened. The backlog below contains detector/preregistration candidates, not complete trading rules.

![RTY evidence profile](rty_evidence_profile.png)

## Data, causality, and correction

- Available bars: 1m, 5m, 15m, 1h, and daily; indicators reset at causal contract changes.
- Pivots use two left/two right bars and are available only after the two confirming bars.
- Same-clock volume uses 63 prior eligible sessions; early history remains `UNKNOWN`.
- All new forward labels stop at the event's RTH session end.
- Outcomes are `CONTINUATION`, `REVERSAL`, `NEITHER`, `AMBIGUOUS`, or `CENSORED`.
- The earlier Stage 1 labels crossed sessions in **{snapshot['stage1_outcome_audit']['old_labels_crossing_session_boundary']}/{snapshot['stage1_outcome_audit']['old_labels_total']} ({snapshot['stage1_outcome_audit']['old_cross_session_rate']:.1%})** RTY events. The old files are preserved; this playbook does not use those cross-session labels.
- Old Stage 2/3 binary labels called no-hit observations reversals and could assign same-bar two-sided hits. The corrected state counts are in `summary.json` and `corrected_pattern_events.csv`.

## Typical trend behavior

| Timeframe | Direction | Episodes | KM median bars | Median max retracement (ATR) |
|---|---:|---:|---:|---:|
{trend_lines}

The 1m and 5m established states are usually short-lived (three-bar KM medians). RTY therefore behaves more like a transition-heavy intraday market than a market where every EMA-aligned state should be extrapolated. The 1h bearish sample is only three episodes. Daily established-trend statistics are unavailable because the exact-contract EMA200 never warms up inside this admitted history; daily volume states are descriptive only.

## Repeated setups versus matched baselines

The matched controls preserve 30-minute clock bin, volume-baseline availability, a different session, and the applicable prior/15m trend context. Inference is session-cluster bootstrapped and Holm-adjusted within level, candlestick, and chart-pattern families.

| Family | TF | Registered setup | Complete pairs | Event continuation | Matched control | Difference | Holm p |
|---|---|---|---:|---:|---:|---:|---:|
{comparison_lines}

None survives the registered sample and multiplicity gate. Only event/control pairs with both full outcomes enter a comparison. Controls are deterministic but reusable: level used {snapshot['pattern_outcome_audit']['level']['unique_control_ids']} unique controls for {snapshot['pattern_outcome_audit']['level']['control_assignments']} assignments (maximum reuse {snapshot['pattern_outcome_audit']['level']['maximum_control_reuse']}), and candlesticks used {snapshot['pattern_outcome_audit']['candlestick']['unique_control_ids']} for {snapshot['pattern_outcome_audit']['candlestick']['control_assignments']} (maximum reuse {snapshot['pattern_outcome_audit']['candlestick']['maximum_control_reuse']}). The CSV exposes every control ID/index/session. Shared event timestamps are reported explicitly because detections are not independent observations.

For the registered 5m 30–50% retracement warning, abnormal opposing volume produced a corrected reversal rate of **{retracement['abnormal_opposing']['reversal_rate']:.1%}** ({retracement['abnormal_opposing']['events']} events) versus **{retracement['not_abnormal_opposing']['reversal_rate']:.1%}** ({retracement['not_abnormal_opposing']['events']} events), a session-cluster difference of **{retracement['difference']:+.1%}** with 95% CI **[{retracement['cluster_bootstrap_ci95'][0]:+.1%}, {retracement['cluster_bootstrap_ci95'][1]:+.1%}]**. This is descriptive, not a tradable edge.

## Exact executable reference preset and actual result

The one retained historical reference is `{strategy['strategy_id']}`. It uses the distinct native export SHA `{strategy['sha256']}`; three byte-identical RTY 1m exports are explicitly excluded as unresolved/misattributed. The source file and independent-analysis file hashes are recorded in `summary.json`, but **no single receipt binds the CSV to those source/settings and account-replay claims**.

- 09:30–09:45 ET opening range; 5m close outside, later retest within 30 minutes, next-bar-open entry before 11:00.
- Order is market at the next bar open. Cancel if no valid retest appears within 30 minutes, the next entry would be at/after 11:00, or initial risk exceeds $500. A close through the opposite opening-range edge invalidates the setup; the protective stop remains at that edge.
- One RTY; opposite opening-range edge stop; 3R target; 15:55 forced flat.
- $500 maximum initial risk; $1,000 session loss limit; $2.50 commission per contract/order; one tick/order baseline slippage.
- **{strategy['metrics']['trades']} trades, {strategy['metrics']['winners']} winners, ${strategy['metrics']['net_pnl_usd']:,.0f} net, ${strategy['metrics']['expectancy_usd']:,.2f} expectancy.** The pre-existing independent review (an inherited claim, not newly rebound) reports PF 1.917 and realized-plus-MAE drawdown $1,557.50; its Topstep replay did not breach but did not reach its terminal profit target.

Cost sensitivity remained positive but weakened: at two ticks/order, {strategy['cost_stress'][0]['trades']} trades produced **${strategy['cost_stress'][0]['net_pnl_usd']:,.0f}, PF {strategy['cost_stress'][0]['profit_factor']:.3f}**; at three ticks/order, {strategy['cost_stress'][1]['trades']} trades produced **${strategy['cost_stress'][1]['net_pnl_usd']:,.0f}, PF {strategy['cost_stress'][1]['profit_factor']:.3f}**. Neither reviewed stress path breached the account model, but the minimum intratrade buffers fell to ${strategy['cost_stress'][0]['minimum_intratrade_buffer_usd']:,.0f} and ${strategy['cost_stress'][1]['minimum_intratrade_buffer_usd']:,.0f}. This is survival evidence, not confirmation.

| Development third | Dates | Trades | Net P&L | PF |
|---|---|---:|---:|---:|
{periods}

The small trade count, sparse calendar, and dependence on one export make the correct disposition `{strategy['disposition']}`.

## Examples and counterexample

- Best observed exit: {strategy['best_trade']['Date and time']}, P&L ${strategy['best_trade']['Net PnL USD']:,.0f}, favorable excursion ${strategy['best_trade']['Favorable excursion USD']:,.0f}, adverse excursion ${strategy['best_trade']['Adverse excursion USD']:,.0f}.
- Worst observed exit: {strategy['worst_trade']['Date and time']}, P&L ${strategy['worst_trade']['Net PnL USD']:,.0f}, favorable excursion ${strategy['worst_trade']['Favorable excursion USD']:,.0f}, adverse excursion ${strategy['worst_trade']['Adverse excursion USD']:,.0f}. This is the concrete counterexample to treating every confirmed retest as persistent.

## Detector/preregistration candidate backlog (not promoted)

1. `RTY-5M-PREVIOUS-SESSION-LOW-BREAKOUT-RETEST-v1`: Stage 2 zone ±0.10 ATR; 12-bar same-session four-state horizon; registered matched control; unchanged ORB risk/cost model if it ever clears Holm and sample gates.
2. `RTY-5M-EVENING-STAR-v1`: registered candle ratios/context; 12-bar same-session four-state horizon; matched clock/trend/volume-availability control; unchanged risk/cost model only after discovery gates.
3. `RTY-5M-REVERSAL-WARNING-ABNORMAL-VOLUME-v1`: 30–50% causal retracement plus elevated/exceptional opposing candle volume; same-session horizon; matched depth-only comparator.

All three remain detector hypotheses, not complete executable trading rules. No production schedule, frozen strategy, broker execution, validation partition, or holdout partition was touched.

## When not to claim an advantage

- `NEITHER` is common and is not a reversal.
- `AMBIGUOUS` means OHLC bars cannot order the two barrier hits.
- End-of-session events without the full horizon are censored.
- Unknown volume warmup, sparse 1h bearish episodes, absent daily EMA200 warmup, clustered detections, and multiple testing all reduce confidence.
- The distinct 5m export demonstrates a historical development result only; it does not validate any newly discovered filter.

## Reproduction

```bash
.venv/bin/python -m src.research.rty_market_discovery
.venv/bin/python -m pytest tests/test_rty_market_discovery.py -q
```

Source tables: `corrected_retracement_events.csv`, `corrected_pattern_events.csv`, `corrected_pattern_comparisons.csv`, and `summary.json`.
"""


def run() -> dict[str, Any]:
    admission = _json(ROOT / "reports/futures/RTY_M2K_stage1_dataset_admission.json")
    rty = next(row for row in admission["products"] if row["product"] == "RTY")
    admitted = [row["session_end_date"] for row in rty["session_quality"] if row["admitted"]]
    stage1, stage1_audit = _correct_stage1()
    patterns, comparisons, pattern_audit = _correct_patterns()
    strategy = _strategy_summary(admitted)
    trends = _trend_rows()
    robust = comparisons.loc[comparisons.survives_holm_and_sample_gate == True]  # noqa: E712
    ranked = comparisons.loc[comparisons.difference.notna()].copy()
    ranked["absolute_difference"] = ranked.difference.abs()
    top = ranked.sort_values(["absolute_difference", "event_count"], ascending=False).head(10)
    snapshot = {
        "schema_version": "rty_market_discovery_v1",
        "evidence_scope": "development only; validation and holdout sealed",
        "coverage": {"admitted_sessions": len(admitted), "first_session": admitted[0],
                     "last_session": admitted[-1], "timeframes": ["1m", "5m", "15m", "1h", "1d"]},
        "registered_spec_sha256": {"stage1": build_stage1_spec()["spec_sha256"],
                                   "stage234": build_stage234_spec()["spec_sha256"]},
        "stage1_outcome_audit": stage1_audit,
        "pattern_outcome_audit": pattern_audit,
        "corrected_retracement_comparison": _bootstrap_retracement(stage1),
        "trend_lifecycle": trends,
        "top_corrected_comparisons": top.replace({np.nan: None}).to_dict("records"),
        "robust_corrected_associations": len(robust),
        "new_backtest_opened": False,
        "existing_executable_strategy": strategy,
        "unresolved_provenance_exclusions": {
            "sha256": "b080d22c9b05b728a0030f5e8fac3b575c23a27905d632f71bb538d5ba8d6812",
            "files": ["RTY_1m_breakout_retest_2R.csv", "RTY_1m_confirmed_breakout_2R.csv",
                      "RTY_1m_confirmed_breakout_3R.csv"],
            "reason": "byte-identical exports cannot support independent configuration claims",
        },
        "validation_and_holdout_accessed": False,
        "broker_execution_enabled": False,
    }
    OUTPUT_ROOT.mkdir(parents=True, exist_ok=True)
    stage1.to_csv(OUTPUT_ROOT / "corrected_retracement_events.csv", index=False)
    patterns.to_csv(OUTPUT_ROOT / "corrected_pattern_events.csv", index=False)
    comparisons.to_csv(OUTPUT_ROOT / "corrected_pattern_comparisons.csv", index=False)
    _write_json(OUTPUT_ROOT / "summary.json", snapshot)
    _plot(trends, strategy, OUTPUT_ROOT / "rty_evidence_profile.png")
    (OUTPUT_ROOT / "PLAYBOOK.md").write_text(_markdown(snapshot), encoding="utf-8")
    evidence = [OUTPUT_ROOT / name for name in (
        "corrected_retracement_events.csv", "corrected_pattern_events.csv",
        "corrected_pattern_comparisons.csv", "summary.json", "rty_evidence_profile.png", "PLAYBOOK.md"
    )]
    _write_json(OUTPUT_ROOT / "checksums.json", {
        "files": [{"path": str(path.relative_to(ROOT)), "sha256": _sha256(path), "bytes": path.stat().st_size}
                  for path in evidence],
        "validation_and_holdout_accessed": False, "broker_execution_enabled": False,
    })
    return snapshot


if __name__ == "__main__":
    result = run()
    print(json.dumps({
        "admitted_sessions": result["coverage"]["admitted_sessions"],
        "robust_corrected_associations": result["robust_corrected_associations"],
        "new_backtest_opened": result["new_backtest_opened"],
        "output": str(OUTPUT_ROOT.relative_to(ROOT)),
    }, indent=2))
