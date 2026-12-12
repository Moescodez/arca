"""Bounded ES Cycle 3, reusing the corrected NQ detectors and statistics.

Phases deliberately separate the pattern study from precursor registration.
Neither phase fetches data, runs a trading strategy, nor opens sealed rows.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from src.research import nq_market_discovery as nq
from src.research.advanced_price_action.stage234_common import apply_holm, cluster_difference
from src.research.experiment_registry import read_registry, register_experiment, record_spec_experiment_outcome

ROOT = nq.ROOT
OUT = ROOT / "reports/futures/es_market_discovery/v1"
SOURCE = ROOT / "data/futures/massive/normalized/ES_continuous_unadjusted_1min.csv.gz"
SOURCE_SHA = "f0cfec5d217af646926e62f07bfe1783088744efca42e8cd578bad4ca6c82caf"
PREFIX_ROWS = 282_914
END = "2026-01-02"
FAMILIES = ("retracement", "level", "candlestick", "chart")


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def write_json(path: Path, value) -> None:
    nq._write_json(path, value)


def records(frame: pd.DataFrame) -> list:
    return frame.replace({np.nan: None}).to_dict("records")


def admission() -> tuple[dict, list[str]]:
    receipt = nq._json(nq.ADMISSION_PATH)
    product = next(row for row in receipt["products"] if row["product"] == "ES")
    sessions = sorted(row["session_end_date"] for row in product["session_quality"]
                      if row["admitted"] and row["session_end_date"] <= END)
    assert len(sessions) == 199 and sessions[0] == "2025-03-17" and sessions[-1] == END
    return product, sessions


def load_development() -> tuple[pd.DataFrame, dict]:
    product, sessions = admission()
    assert nq._sha256(SOURCE) == SOURCE_SHA, "ES source changed"
    frame = pd.read_csv(SOURCE, nrows=PREFIX_ROWS, usecols=[
        "timestamp_utc", "open", "high", "low", "close", "volume",
        "session_end_date", "selected_contract", "roll_event",
    ])
    assert len(frame) == PREFIX_ROWS and frame.session_end_date.max() == END
    assert (frame.session_end_date <= END).all()
    frame = frame.loc[frame.session_end_date.isin(sessions)].copy()
    frame["bar_start_utc"] = pd.to_datetime(frame.pop("timestamp_utc"), utc=True)
    frame["bar_start_et"] = frame.bar_start_utc.dt.tz_convert("America/New_York")
    clock = frame.bar_start_et.dt.hour * 60 + frame.bar_start_et.dt.minute
    frame = frame.loc[(frame.bar_start_et.dt.strftime("%Y-%m-%d") == frame.session_end_date)
                      & clock.between(570, 959)].sort_values("bar_start_utc").reset_index(drop=True)
    frame["instrument"] = "ES"
    assert frame.groupby("session_end_date").size().eq(390).all()
    assert not frame.bar_start_utc.duplicated().any()
    assert frame[["open", "high", "low", "close", "volume"]].notna().all().all()
    assert (frame.high >= frame[["open", "low", "close"]].max(axis=1)).all()
    assert (frame.low <= frame[["open", "high", "close"]].min(axis=1)).all()
    assert (frame.volume >= 0).all()
    return frame, {
        "instrument": "ES", "development_sessions_admitted": len(sessions),
        "development_first": sessions[0], "development_last": sessions[-1],
        "development_rth_rows": len(frame), "physical_prefix_rows": PREFIX_ROWS,
        "source_sha256": SOURCE_SHA, "admission_sha256": nq._sha256(nq.ADMISSION_PATH),
        "full_inventory_admitted": product["sessions_admitted"],
        "excluded_early_closes": ["2025-07-03", "2025-07-04", "2025-11-28", "2025-12-24"],
        "unused_canonical_development_session": "2026-01-05",
        "boundary_reason": "conservative common frozen NQ/RTY development endpoint",
        "contracts": sorted(frame.selected_contract.unique()),
        "validation_and_holdout_accessed": False,
    }


def spec_pattern() -> dict:
    spec = nq.build_nq_cycle2_spec()
    spec.pop("spec_sha256")
    spec.update(schema_version="es_cycle3_pattern_spec_v1", frozen_at=now(), instrument="ES",
                source_sha256=SOURCE_SHA, physical_csv_prefix_rows=PREFIX_ROWS)
    spec["mfe_mae_definition"] = "maximum excursion including zero at entry"
    spec["opening_range_roll_policy"] = "exclude opening-range events on four roll sessions"
    spec["chronological_subperiods"] += "; controls may cross thirds, disclosed descriptively"
    spec["research_scope"] = "patterns only; no new strategy or costed backtest"
    spec["implementation_sha256"] = nq._sha256(Path(__file__))
    spec["shared_nq_implementation_sha256"] = nq._sha256(Path(nq.__file__))
    spec["spec_sha256"] = nq._digest(spec)
    return spec


def register(spec: dict, families: tuple[str, ...], phase: str) -> dict:
    ids = {}
    for family in families:
        strategy = f"es-cycle3-{phase}-{family}-v1"
        register_experiment(
            hypothesis=f"ES exploratory {family}: causal conditions and subsequent directional movement",
            strategy_id=strategy, spec_sha256=spec["spec_sha256"], parameters={"spec": spec},
            instrument="ES", timeframe="5m" if phase == "precursor" else "1m/5m/15m/1h/1d",
            partition="development_only_2025-03-17_2026-01-02", status="PREREGISTERED_EXPLORATORY",
            timestamp=spec["frozen_at"], outcome=None,
            source=str((OUT / f"{phase}_spec.json").relative_to(ROOT)),
        )
        ids[family] = strategy
    return ids


def registry_outcomes(spec: dict, ids: dict, outcomes: dict, phase: str) -> dict:
    for family, result in outcomes.items():
        record_spec_experiment_outcome(
            strategy_id=ids[family], spec_sha256=spec["spec_sha256"], outcome=result,
            status="DEVELOPMENT_EXPLORATORY_NO_PROMOTION", recorded_at=now(),
            source=str((OUT / f"{phase}_summary.json").relative_to(ROOT)),
        )
    ledger = read_registry()
    rows = [row for row in ledger if row.get("strategy_id") in ids.values()]
    return {"event_ids": [row["event_id"] for row in rows], "event_count": len(rows),
            "ledger_count_at_completion": len(ledger), "ledger_tip_at_completion": ledger[-1]["event_checksum"]}


def checksums() -> None:
    paths = sorted(p for p in OUT.rglob("*") if p.is_file() and p.name != "checksums.json")
    write_json(OUT / "checksums.json", {
        "files": [{"path": str(p.relative_to(ROOT)), "sha256": nq._sha256(p),
                   "bytes": p.stat().st_size} for p in paths],
        "validation_and_holdout_accessed": False, "broker_execution_enabled": False,
    })


def study_patterns() -> None:
    if (OUT / "pattern_spec.json").exists():
        raise RuntimeError("Pattern phase already registered; inspect existing evidence, do not duplicate")
    OUT.mkdir(parents=True, exist_ok=True)
    spec = spec_pattern()
    write_json(OUT / "pattern_spec.json", spec)
    ids = register(spec, FAMILIES, "pattern")
    print("Pattern definitions preregistered", spec["spec_sha256"], flush=True)
    minute, audit = load_development()
    _, sessions = admission()
    bars, retracements, trends, stage1 = nq._build_stage1(minute, spec, sessions, instrument="ES")
    print("ES trend/retracement extraction complete", len(retracements), flush=True)
    events, comparisons, pattern_audit = nq._build_patterns(bars, minute, spec, sessions, instrument="ES")
    retracement = nq._retracement_summary(retracements, sessions)
    for name, frame in [("retracement_events", retracements), ("trend_summary", trends),
                        ("pattern_events", events), ("pattern_comparisons", comparisons)]:
        frame.to_csv(OUT / f"{name}.csv", index=False)
    # Save the bounded causal frame once; the separately registered precursor
    # phase will use this cache only after pattern verification.
    features = nq._augment_feature_frame(bars[5], nq._session_levels(minute), bars, 5)
    features = features.drop(columns=["session_high", "session_low"])
    features.to_pickle(OUT / "development_features_5m.pkl.gz", compression="gzip")
    for minutes in (1, 5, 15, 60, 390):
        bars[minutes].to_pickle(OUT / f"development_bars_{minutes}m.pkl.gz", compression="gzip")
    periods = {str(s): f"T{i}" for i, group in enumerate(np.array_split(sessions, 3), 1) for s in group}
    pairs = events.loc[events.control_id.notna() & (events.state != "CENSORED")
                       & (events.control_state != "CENSORED")]
    outcomes = {"retracement": retracement, **{
        family: {"comparisons": records(comparisons.loc[comparisons.family_group == family])}
        for family in FAMILIES[1:]}}
    summary = {
        "spec_sha256": spec["spec_sha256"], "completed_at": now(), "admission": audit,
        "stage1_audit": stage1, "pattern_audit": pattern_audit,
        "trend_lifecycle": records(trends), "retracement_warning_comparison": retracement,
        "robust_associations": int(comparisons.survives_holm_and_sample_gate.sum()),
        "complete_pattern_pairs": len(pairs),
        "cross_third_controls": int((pairs.session.map(periods) != pairs.control_session.map(periods)).sum()),
        "registry_strategy_ids": ids, "family_outcomes": outcomes,
        "feature_cache_sha256": nq._sha256(OUT / "development_features_5m.pkl.gz"),
        "validation_and_holdout_accessed": False, "broker_execution_enabled": False,
        "new_strategy_promoted": False, "new_backtest_opened": False,
    }
    summary["registry_receipt"] = registry_outcomes(spec, ids, outcomes, "pattern")
    write_json(OUT / "pattern_summary.json", summary)
    comparisons_by_regime(events).to_csv(OUT / "pattern_regime_slices.csv", index=False)
    three_market(comparisons, trends)
    checksums()
    print(json.dumps({"phase": "patterns", "sessions": len(sessions), "events": len(events),
                      "comparisons": len(comparisons), "robust": summary["robust_associations"]}), flush=True)


def comparisons_by_regime(events: pd.DataFrame) -> pd.DataFrame:
    rows = []
    pairs = events.loc[events.control_id.notna() & (events.state != "CENSORED")
                       & (events.control_state != "CENSORED")].copy()
    for keys, group in pairs.groupby(["source", "timeframe", "pattern", "volatility_regime"]):
        a = group.assign(value=(group.state == "CONTINUATION").astype(float))
        b = group.assign(session=group.control_session, value=(group.control_state == "CONTINUATION").astype(float))
        row = dict(zip(["family", "timeframe", "pattern", "volatility_regime"], keys))
        row.update(pairs=len(group), event_sessions=group.session.nunique(),
                   control_sessions=group.control_session.nunique(), event_rate=a.value.mean(),
                   control_rate=b.value.mean(), **cluster_difference(a, b, "value"))
        row["minimum_sample_met"] = len(group) >= 30 and min(row["event_sessions"], row["control_sessions"]) >= 20
        rows.append(row)
    apply_holm(rows)  # Secondary exploratory slices; one additional global family.
    return pd.DataFrame(rows)


def three_market(es: pd.DataFrame, trends: pd.DataFrame) -> None:
    all_rows, all_trends, sources = [], [trends.assign(market="ES")], {}
    for market, root in (("ES", OUT), ("NQ", nq.OUTPUT_ROOT), ("RTY", nq.RTY_ROOT)):
        path = root / ("pattern_comparisons.csv" if market == "ES" else "corrected_pattern_comparisons.csv")
        frame = es.copy() if market == "ES" else pd.read_csv(path)
        frame["market"] = market
        if market == "RTY":
            frame["complete_pairs"] = frame.event_count
        cols = ["market", "family_group", "timeframe", "pattern", "candidate_event_rows", "complete_pairs",
                "event_sessions", "control_sessions", "event_continuation_rate", "control_continuation_rate",
                "difference", "cluster_bootstrap_ci95", "holm_adjusted_p", "minimum_sample_met",
                "survives_holm_and_sample_gate"]
        all_rows.append(frame[cols])
        if market != "ES":
            prior = nq._json(root / "summary.json")
            all_trends.append(pd.DataFrame(prior["trend_lifecycle"]).assign(market=market))
            sources[market] = {"comparison_sha256": nq._sha256(path),
                               "summary_sha256": nq._sha256(root / "summary.json"),
                               "playbook_sha256": nq._sha256(root / "PLAYBOOK.md")}
    long = pd.concat(all_rows, ignore_index=True)
    long.to_csv(OUT / "three_market_results.csv", index=False)
    pd.concat(all_trends, ignore_index=True).to_csv(OUT / "three_market_trends.csv", index=False)
    synthesis = []
    for key, group in long.groupby(["family_group", "timeframe", "pattern"]):
        estimates = group.dropna(subset=["difference"])
        enough = bool(len(group) == 3 and group.minimum_sample_met.all())
        signs = set(np.sign(estimates.difference))
        classification = "TOO_RARE_OR_MISSING" if not enough else (
            "SIMILAR_POINT_ESTIMATE_DIRECTION" if len(signs) == 1 else "CONFLICTING_POINT_ESTIMATES")
        supported = []
        for _, row in estimates.iterrows():
            ci = json.loads(row.cluster_bootstrap_ci95) if isinstance(row.cluster_bootstrap_ci95, str) else row.cluster_bootstrap_ci95
            if ci[0] is not None and (ci[0] > 0 or ci[1] < 0):
                supported.append(int(np.sign(row.difference)))
        synthesis.append({"family": key[0], "timeframe": key[1], "pattern": key[2],
                          "classification": classification, "markets": len(group),
                          "minimum_pairs": int(group.complete_pairs.min()),
                          "unadjusted_CI_supported_markets": len(supported),
                          "opposite_CI_supported_signs": len(set(supported)) > 1,
                          "holm_supported_markets": int(group.survives_holm_and_sample_gate.sum()),
                          "interpretation": "exploratory; same calendar markets are correlated; RTY matching differs"})
    pd.DataFrame(synthesis).to_csv(OUT / "three_market_synthesis.csv", index=False)
    write_json(OUT / "prior_evidence_bindings.json", sources)


PREDICTORS = {
    "beyond_opening_range": "signed close beyond the completed 09:30-09:45 range; roll sessions unavailable",
    "narrow_opening_range": "completed opening range width <=2 current ATR; roll sessions unavailable",
    "beyond_prior_session": "signed close beyond prior admitted same-contract high/low",
    "near_prior_session": "distance to directional prior-session high/low <=0.5 ATR",
    "aligned_15m": "last completed 15m trend equals tested direction",
    "aligned_60m": "last completed 60m trend equals tested direction",
    "volatility_contraction": "ATR14/prior63 ATR median <0.75",
    "volatility_expansion": "ATR14/prior63 ATR median >1.25",
    "high_relative_volume": "same-clock prior63-session relative volume >=1.3",
    "near_vwap_on_side": "signed close-minus-session-VWAP in [0,1] ATR",
    "near_ema20_on_side": "signed close-minus-EMA20 in [0,1] ATR",
    "near_ema50_on_side": "signed close-minus-EMA50 in [0,1] ATR",
    "near_ema200_on_side": "signed close-minus-EMA200 in [0,1] ATR",
}


def spec_precursor() -> dict:
    spec = {
        "schema_version": "es_cycle3_precursor_spec_v1", "frozen_at": now(),
        "instrument": "ES", "partition": "development_only", "end": END,
        "source_pattern_spec_sha256": nq._json(OUT / "pattern_spec.json")["spec_sha256"],
        "feature_cache_sha256": nq._sha256(OUT / "development_features_5m.pkl.gz"),
        "decision_universe": "every 5m close from 09:45 through 15:00 ET, both BULLISH and BEARISH directions",
        "eligibility": "finite positive ATR, full next12 same-session same-contract bars; no outcome-based filtering",
        "barriers": {"favorable_atr": 2.0, "adverse_atr": 1.0, "horizon_bars": 12},
        "ambiguous_policy": "same-bar first hits are AMBIGUOUS and counted as non-success",
        "sideways_policy": "neither barrier reached is NEITHER and counted as non-success",
        "predictors": PREDICTORS, "predictor_selection": "13 fixed binary features, separately tested in both directions; no search or tuning",
        "matching": ["direction", "different session", "same chronological third", "30m clock bin",
                     "volume-baseline availability", "causal volatility regime", "15m trend"],
        "matching_omissions": {"volatility_contraction": ["causal volatility regime"],
                               "volatility_expansion": ["causal volatility regime"],
                               "aligned_15m": ["15m trend"], "aligned_60m": ["15m trend"]},
        "control_selection": "feature false, known feature value, same eligibility; deterministic hash modulo candidates, reuse disclosed",
        "uncertainty": "session-cluster bootstrap 2000 draws seed2341; overlapping horizons and control reuse disclosed",
        "multiplicity": "Holm across all26 feature-direction comparisons",
        "minimum_gate": {"pairs": 30, "event_sessions": 20, "control_sessions": 20, "alpha": .05},
        "implementation_sha256": nq._sha256(Path(__file__)),
        "validation_and_holdout_accessed": False, "broker_execution_enabled": False,
        "new_strategy_promoted": False,
    }
    spec["spec_sha256"] = nq._digest(spec)
    return spec


def causal_predictors(frame: pd.DataFrame, direction: str) -> pd.DataFrame:
    """Uses completed bars only; no shifts toward future rows or outcome columns."""
    sign = 1 if direction == "BULLISH" else -1
    result = pd.DataFrame(index=frame.index)
    atr = frame.atr14
    side = "high" if sign == 1 else "low"
    roll = frame.groupby("session_end_date").roll_event.transform("any")
    or_known = frame.opening_range_high.notna() & frame.opening_range_low.notna() & ~roll
    values = {
        "beyond_opening_range": ((sign * (frame.close - frame[f"opening_range_{side}"]) > 0), or_known),
        "narrow_opening_range": (((frame.opening_range_high-frame.opening_range_low)/atr <= 2), or_known),
        "beyond_prior_session": ((sign*(frame.close-frame[f"previous_session_{side}"]) > 0), frame[f"previous_session_{side}"].notna()),
        "near_prior_session": (((frame.close-frame[f"previous_session_{side}"]).abs()/atr <= .5), frame[f"previous_session_{side}"].notna()),
        "aligned_15m": (frame["15m_trend_state"] == direction, frame["15m_trend_state"].notna()),
        "aligned_60m": (frame["60m_trend_state"] == direction, frame["60m_trend_state"].notna()),
        "volatility_contraction": (frame.causal_volatility_ratio < .75, frame.causal_volatility_ratio.notna()),
        "volatility_expansion": (frame.causal_volatility_ratio > 1.25, frame.causal_volatility_ratio.notna()),
        "high_relative_volume": (frame.relative_volume >= 1.3, frame.relative_volume.notna()),
    }
    for name, column in [("near_vwap_on_side", "session_vwap"), ("near_ema20_on_side", "ema20"),
                         ("near_ema50_on_side", "ema50"), ("near_ema200_on_side", "ema200")]:
        values[name] = ((sign*(frame.close-frame[column])/atr).between(0, 1), frame[column].notna())
    for name, (value, known) in values.items():
        result[name] = value.astype("boolean").where(known & atr.gt(0))
    return result


def precursor_outcome(frame: pd.DataFrame, index: int, direction: str) -> dict:
    row = frame.loc[index]
    future = frame.iloc[index+1:index+13]
    if len(future) != 12 or not (future.session_end_date == row.session_end_date).all() or not (future.selected_contract == row.selected_contract).all():
        return {"state": "CENSORED", "success": None}
    start, atr = float(row.close), float(row.atr14)
    favorable = (future.high.to_numpy()-start) if direction == "BULLISH" else (start-future.low.to_numpy())
    adverse = (start-future.low.to_numpy()) if direction == "BULLISH" else (future.high.to_numpy()-start)
    f, a = np.flatnonzero(favorable >= 2*atr), np.flatnonzero(adverse >= atr)
    ft, at = int(f[0]+1) if len(f) else 99, int(a[0]+1) if len(a) else 99
    state = "NEITHER" if ft == at == 99 else "AMBIGUOUS" if ft == at else "FAVORABLE" if ft < at else "ADVERSE"
    return {"state": state, "success": int(state == "FAVORABLE"),
            "mfe_atr": max(0., float(favorable.max()/atr)), "mae_atr": max(0., float(adverse.max()/atr)),
            "first_favorable_bars": None if ft == 99 else ft, "first_adverse_bars": None if at == 99 else at,
            "horizon_end": future.iloc[-1].bar_end_utc.isoformat()}


def study_precursors() -> None:
    verified = nq._json(OUT / "pattern_verification.json")
    if verified.get("status") not in ("PASS", "PASS_WITH_LIMITATIONS"):
        raise RuntimeError("Independent ES pattern verification must pass before precursor registration")
    if (OUT / "precursor_spec.json").exists():
        raise RuntimeError("Precursor phase already registered; do not duplicate")
    pattern = nq._json(OUT / "pattern_summary.json")
    assert nq._sha256(OUT / "development_features_5m.pkl.gz") == pattern["feature_cache_sha256"]
    spec = spec_precursor()
    write_json(OUT / "precursor_spec.json", spec)
    ids = register(spec, ("directional_move",), "precursor")
    print("Precursor definitions separately preregistered", spec["spec_sha256"], flush=True)
    frame = pd.read_pickle(OUT / "development_features_5m.pkl.gz")
    assert frame.session_end_date.max() <= END
    _, sessions = admission()
    periods = {str(s): f"T{i}" for i, group in enumerate(np.array_split(sessions, 3), 1) for s in group}
    clock = frame.bar_end_et.dt.hour*60+frame.bar_end_et.dt.minute
    eligible = clock.between(585, 900) & frame.atr14.gt(0) & np.isfinite(frame.atr14)
    rows = []
    for direction in ("BULLISH", "BEARISH"):
        predictors = causal_predictors(frame, direction)
        for index in frame.index[eligible]:
            row = frame.loc[index]
            result = precursor_outcome(frame, int(index), direction)
            rows.append({"decision_id": f"ES:5m:{index}:{direction}", "bar_index": index,
                         "available_at": row.bar_end_utc.isoformat(), "session": str(row.session_end_date),
                         "contract": str(row.selected_contract), "direction": direction,
                         "third": periods[str(row.session_end_date)], "clock_bin": int(row.clock_bin_30m),
                         "volume_available": bool(pd.notna(row.relative_volume)),
                         "volatility_regime": row.causal_volatility_regime, "trend15": row["15m_trend_state"],
                         **{k: None if pd.isna(v) else bool(v) for k,v in predictors.loc[index].items()}, **result})
    universe = pd.DataFrame(rows)
    universe.to_csv(OUT / "precursor_decisions.csv", index=False)
    complete = universe.loc[universe.state != "CENSORED"].copy()
    comparison_rows, pair_rows = [], []
    for direction in ("BULLISH", "BEARISH"):
        group = complete.loc[complete.direction == direction]
        for predictor in PREDICTORS:
            known = group.loc[group[predictor].notna()].copy()
            events = known.loc[known[predictor] == True]
            controls = known.loc[known[predictor] == False]
            keys = ["third", "clock_bin", "volume_available"]
            if not predictor.startswith("volatility_"):
                keys.append("volatility_regime")
            if not predictor.startswith("aligned_"):
                keys.append("trend15")
            pool = {key: g for key,g in controls.groupby(keys, dropna=False)}
            pairs = []
            for _, event in events.iterrows():
                key = tuple(event[k] for k in keys)
                candidates = pool.get(key)
                if candidates is None:
                    continue
                candidates = candidates.loc[candidates.session != event.session]
                if candidates.empty:
                    continue
                h = int(hashlib.sha256((event.decision_id+predictor).encode()).hexdigest()[:12],16)
                control = candidates.iloc[h % len(candidates)]
                pairs.append({"predictor": predictor, "direction": direction,
                              "event_id": event.decision_id, "control_id": control.decision_id,
                              "session": event.session, "control_session": control.session,
                              "third": event.third, "event_success": int(event.success),
                              "control_success": int(control.success)})
            pairs_frame = pd.DataFrame(pairs)
            row = {"predictor": predictor, "direction": direction, "eligible_decisions": len(group),
                   "known_predictor_decisions": len(known), "unknown_predictor_decisions": len(group)-len(known),
                   "event_count": len(events), "non_event_count": len(controls), "complete_pairs": len(pairs),
                   "unmatched_events": len(events)-len(pairs), "matching_keys": json.dumps(keys)}
            if pairs:
                left = pairs_frame.assign(value=pairs_frame.event_success)
                right = pairs_frame.assign(session=pairs_frame.control_session, value=pairs_frame.control_success)
                row.update(event_sessions=left.session.nunique(), control_sessions=right.session.nunique(),
                           event_probability=left.value.mean(), control_probability=right.value.mean(),
                           unique_controls=pairs_frame.control_id.nunique(),
                           maximum_control_reuse=int(pairs_frame.control_id.value_counts().max()),
                           **cluster_difference(left,right,"value"))
                row["minimum_sample_met"] = len(pairs)>=30 and min(row["event_sessions"],row["control_sessions"])>=20
            else:
                row.update(event_sessions=0,control_sessions=0,event_probability=None,control_probability=None,
                           difference=None,cluster_bootstrap_ci95=[None,None],bootstrap_sign_p=None,minimum_sample_met=False)
            comparison_rows.append(row)
            pair_rows.extend(pairs)
    apply_holm(comparison_rows)
    comparisons = pd.DataFrame(comparison_rows)
    comparisons.to_csv(OUT / "precursor_comparisons.csv", index=False)
    pd.DataFrame(pair_rows).to_csv(OUT / "precursor_matched_pairs.csv", index=False)
    summary = {"spec_sha256": spec["spec_sha256"], "completed_at": now(),
               "decision_rows": len(universe), "unique_timestamps": universe.available_at.nunique(),
               "complete_decisions": len(complete), "state_counts": universe.state.value_counts().to_dict(),
               "by_direction": {d: {"decisions": len(g), "success_probability": float(g.success.mean()),
                                    "state_counts": g.state.value_counts().to_dict()} for d,g in complete.groupby("direction")},
               "comparisons": records(comparisons),
               "robust_associations": int(comparisons.survives_holm_and_sample_gate.sum()),
               "registry_strategy_ids": ids, "new_strategy_promoted": False,
               "validation_and_holdout_accessed": False, "broker_execution_enabled": False,
               "limitations": ["exploratory within development; no held-out prediction accuracy",
                               "overlapping 60-minute outcomes and reused controls; session-cluster uncertainty",
                               "long and short rows are correlated; never add their counts as independent timestamps",
                               "bar-close reference prices and excursions are not executable fills or net profitability"]}
    outcome = {"comparisons": records(comparisons), "state_counts": summary["state_counts"]}
    summary["registry_receipt"] = registry_outcomes(spec, ids, {"directional_move": outcome}, "precursor")
    write_json(OUT / "precursor_summary.json", summary)
    checksums()
    print(json.dumps({"phase":"precursors", "decisions":len(universe), "comparisons":len(comparisons),
                      "robust":summary["robust_associations"]}), flush=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("phase", choices=["patterns", "precursors"])
    args = parser.parse_args()
    (study_patterns if args.phase == "patterns" else study_precursors)()


if __name__ == "__main__":
    main()
