"""Independent, read-only recalculation of ES saved evidence before acceptance.

This verifier does not call the study's outcome, comparison, or feature helpers,
load sealed prices, rerun pattern detection, or mutate the experiment registry.
Only its verification receipt is written.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "reports/futures/es_market_discovery/v1"
END = "2026-01-02"


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def canonical(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def read_json(name: str):
    return json.loads((OUT / name).read_text())


def close(actual, expected, tolerance=1e-6):
    if expected is None or pd.isna(expected):
        assert actual is None or pd.isna(actual), (actual, expected)
    else:
        assert actual is not None and pd.notna(actual) and abs(float(actual) - float(expected)) <= tolerance, (actual, expected)


def reference_outcome(frame: pd.DataFrame, position: int, direction: str, horizon: int,
                      favorable_atr=1.0, adverse_atr=1.0) -> dict:
    """Plain positional barrier walk, independent of the production vectorization."""
    row = frame.iloc[position]
    future = frame.iloc[position + 1:position + 1 + horizon]
    atr = float(row.atr14)
    if (len(future) != horizon or not np.isfinite(atr) or atr <= 0
            or not future.session_end_date.eq(row.session_end_date).all()
            or not future.selected_contract.eq(row.selected_contract).all()):
        return {"state": "CENSORED", "mfe_atr": None, "mae_atr": None,
                "signed_return_atr": None, "favorable_time": None, "adverse_time": None}
    favorable, adverse, ft, at = 0.0, 0.0, None, None
    for count, bar in enumerate(future.itertuples(), 1):
        up = (float(bar.high) - float(row.close)) / atr
        down = (float(row.close) - float(bar.low)) / atr
        gain, loss = (up, down) if direction == "BULLISH" else (down, up)
        favorable, adverse = max(favorable, gain), max(adverse, loss)
        if ft is None and gain >= favorable_atr:
            ft = count
        if at is None and loss >= adverse_atr:
            at = count
    if ft is None and at is None:
        state = "NEITHER"
    elif ft == at:
        state = "AMBIGUOUS"
    elif ft is not None and (at is None or ft < at):
        state = "CONTINUATION"
    else:
        state = "REVERSAL"
    sign = 1 if direction == "BULLISH" else -1
    return {"state": state, "mfe_atr": favorable, "mae_atr": adverse,
            "signed_return_atr": sign * (float(future.iloc[-1].close) - float(row.close)) / atr,
            "favorable_time": ft, "adverse_time": at}


def reference_cluster(left_sessions, left_values, right_sessions, right_values):
    """Explicit session weights reproduce the frozen empirical bootstrap."""
    left = pd.DataFrame({"session": left_sessions, "value": left_values})
    right = pd.DataFrame({"session": right_sessions, "value": right_values})
    sessions = sorted(set(left.session) | set(right.session))
    a = left.groupby("session").value.agg(["sum", "count"]).reindex(sessions, fill_value=0)
    b = right.groupby("session").value.agg(["sum", "count"]).reindex(sessions, fill_value=0)
    draws = np.random.default_rng(2341).integers(0, len(sessions), size=(2000, len(sessions)))
    weights = np.stack([np.bincount(row, minlength=len(sessions)) for row in draws])
    ac, bc = weights @ a["count"].to_numpy(), weights @ b["count"].to_numpy()
    valid = (ac > 0) & (bc > 0)
    effects = (weights[valid] @ a["sum"].to_numpy()) / ac[valid] - (weights[valid] @ b["sum"].to_numpy()) / bc[valid]
    p = min(1.0, 2 * min((np.sum(effects <= 0) + 1)/(len(effects) + 1),
                         (np.sum(effects >= 0) + 1)/(len(effects) + 1)))
    return left.value.mean() - right.value.mean(), np.quantile(effects, [.025, .975]), p


def reference_holm(raw):
    indexed = sorted((float(p), i) for i, p in enumerate(raw) if pd.notna(p))
    output, previous = [None] * len(raw), 0.0
    for rank, (p, index) in enumerate(indexed):
        previous = min(1.0, max(previous, (len(indexed) - rank) * p))
        output[index] = previous
    return output


def registry_check(phase: str, summary: dict, spec: dict):
    rows = [json.loads(line) for line in (ROOT / "data/research/experiment_registry.jsonl").read_text().splitlines() if line]
    previous = "0" * 64
    for row in rows:
        assert row["previous_checksum"] == previous
        assert canonical({k: v for k, v in row.items() if k != "event_checksum"}) == row["event_checksum"]
        previous = row["event_checksum"]
    ids = set(summary["registry_strategy_ids"].values())
    relevant = [row for row in rows if row.get("strategy_id") in ids]
    assert set(summary["registry_receipt"]["event_ids"]) == {row["event_id"] for row in relevant}
    for family, strategy in summary["registry_strategy_ids"].items():
        registrations = [r for r in relevant if r["strategy_id"] == strategy and r["event_type"] == "experiment_registration"]
        outcomes = [r for r in relevant if r["strategy_id"] == strategy and r["event_type"] == "experiment_outcome"]
        assert len(registrations) == len(outcomes) == 1
        registration, outcome = registrations[0], outcomes[0]
        assert rows.index(registration) < rows.index(outcome)
        assert registration["spec_sha256"] == outcome["spec_sha256"] == spec["spec_sha256"]
        assert datetime.fromisoformat(registration["recorded_at"]) < datetime.fromisoformat(outcome["recorded_at"])
        assert datetime.fromisoformat(spec["frozen_at"]) <= datetime.fromisoformat(registration["recorded_at"])
        assert datetime.fromisoformat(outcome["recorded_at"]) <= datetime.now(timezone.utc)
        result = summary["family_outcomes"][family] if phase == "pattern" else {
            "comparisons": summary["comparisons"], "state_counts": summary["state_counts"]}
        assert outcome["result_sha256"] == canonical(result)
    receipt = summary["registry_receipt"]
    assert rows[receipt["ledger_count_at_completion"] - 1]["event_checksum"] == receipt["ledger_tip_at_completion"]
    return {"full_chain_events": len(rows), "phase_events": len(relevant), "bindings_verified": True}


def verify_features(bars: dict, features: pd.DataFrame):
    assert features.session_end_date.max() <= END
    assert features.session_end_date.nunique() == 199
    assert not {"session_high", "session_low"} & set(features.columns)
    assert not features.bar_end_utc.duplicated().any()
    checked = 0
    for _, group in features.groupby("selected_contract", sort=False):
        prev = group.close.shift()
        tr = pd.concat([group.high - group.low, (group.high-prev).abs(), (group.low-prev).abs()], axis=1).max(axis=1)
        atr = tr.ewm(alpha=1/14, adjust=False, min_periods=14).mean()
        assert np.allclose(atr, group.atr14, equal_nan=True)
        ratio = atr / atr.shift().rolling(63, min_periods=63).median()
        assert np.allclose(ratio, group.causal_volatility_ratio, equal_nan=True)
        for span in [20, 50, 200]:
            ema = group.close.ewm(span=span, adjust=False, min_periods=span).mean()
            assert np.allclose(ema, group[f"ema{span}"], equal_nan=True)
        checked += len(group)
    m = bars[1]
    previous_contract, previous_high, previous_low = None, None, None
    for session, minute in m.groupby("session_end_date", sort=True):
        f = features.loc[features.session_end_date == session]
        contract = str(minute.iloc[-1].selected_contract)
        expected_high = previous_high if contract == previous_contract else np.nan
        expected_low = previous_low if contract == previous_contract else np.nan
        assert np.allclose(f.previous_session_high, expected_high, equal_nan=True)
        assert np.allclose(f.previous_session_low, expected_low, equal_nan=True)
        clock = f.bar_end_et.dt.hour*60+f.bar_end_et.dt.minute
        assert f.loc[clock < 585, ["opening_range_high", "opening_range_low"]].isna().all().all()
        assert np.allclose(f.loc[clock >= 585, "opening_range_high"], minute.iloc[:15].high.max())
        assert np.allclose(f.loc[clock >= 585, "opening_range_low"], minute.iloc[:15].low.min())
        pv = ((f.high+f.low+f.close)/3*f.volume).cumsum()/f.volume.cumsum()
        assert np.allclose(f.session_vwap, pv, equal_nan=True)
        previous_contract, previous_high, previous_low = contract, minute.high.max(), minute.low.min()
    for slot, group in features.groupby(features.bar_start_et.dt.strftime("%H:%M")):
        expected = group.volume / group.volume.shift().rolling(63, min_periods=63).median()
        assert np.allclose(group.relative_volume, expected, equal_nan=True)
    for minutes in (15, 60):
        context = bars[minutes].set_index(["selected_contract", "bar_end_utc"])
        for contract, group in features.groupby("selected_contract"):
            ref = context.loc[contract]
            positions = ref.index.searchsorted(group.bar_end_utc, side="right") - 1
            known = positions >= 0
            expected = ref.iloc[positions[known]].trend_state.to_numpy()
            assert np.array_equal(group.loc[known, f"{minutes}m_trend_state"].to_numpy(), expected)
    return {"causal_feature_rows_recomputed": checked, "roll_safe_levels": True,
            "opening_range_available_after_0945": True, "prior_same_clock_volume": True,
            "asof_higher_timeframe_context": True}


def verify_patterns() -> dict:
    spec, summary = read_json("pattern_spec.json"), read_json("pattern_summary.json")
    assert canonical({k: v for k, v in spec.items() if k != "spec_sha256"}) == spec["spec_sha256"]
    assert summary["spec_sha256"] == spec["spec_sha256"]
    assert spec["physical_csv_prefix_rows"] == 282914 and spec["development_end_inclusive"] == END
    assert not summary["validation_and_holdout_accessed"] and not summary["broker_execution_enabled"]
    assert not summary["new_strategy_promoted"] and not summary["new_backtest_opened"]
    assert digest(ROOT / "data/futures/massive/normalized/ES_continuous_unadjusted_1min.csv.gz") == spec["source_sha256"]
    bars = {m: pd.read_pickle(OUT / f"development_bars_{m}m.pkl.gz") for m in (1,5,15,60,390)}
    features = pd.read_pickle(OUT / "development_features_5m.pkl.gz")
    assert digest(OUT / "development_features_5m.pkl.gz") == summary["feature_cache_sha256"]
    assert len(bars[1]) == 77610 and bars[1].session_end_date.nunique() == 199
    for frame in bars.values():
        assert frame.session_end_date.max() <= END
        assert frame.instrument.eq("ES").all()
    feature_checks = verify_features(bars, features)
    events = pd.read_csv(OUT / "pattern_events.csv")
    retracements = pd.read_csv(OUT / "retracement_events.csv")
    comparisons = pd.read_csv(OUT / "pattern_comparisons.csv")
    assert events.event_id.is_unique and retracements.event_id.is_unique
    assert events.session.max() <= END and events.control_session.dropna().max() <= END
    assert retracements.session.max() <= END
    time_lookup = {m: {str(pd.Timestamp(t)): i for i,t in enumerate(f.bar_end_utc)} for m,f in bars.items()}
    total_outcomes = 0
    for kind, ledger in [("pattern", events), ("retracement", retracements)]:
        for row in ledger.itertuples():
            minutes = {"1m":1,"5m":5,"15m":15,"1h":60,"1d":390}[row.timeframe]
            horizon = {1:30,5:12,15:8,60:4,390:3}[minutes]
            position = time_lookup[minutes][str(pd.Timestamp(row.available_at))]
            expected = reference_outcome(bars[minutes], position, row.direction, horizon)
            assert row.state == expected["state"], (kind,row.event_id,row.state,expected)
            for col in ["mfe_atr","mae_atr","signed_return_atr"]:
                close(getattr(row,col),expected[col])
            close(row.time_to_continuation_bars, expected["favorable_time"])
            close(row.time_to_reversal_bars, expected["adverse_time"])
            total_outcomes += 1
            if kind == "pattern" and pd.notna(row.control_id):
                control = int(row.control_index)
                assert row.control_id == f"ES:{row.timeframe}:{control}"
                assert row.control_session == bars[minutes].iloc[control].session_end_date
                assert row.session != row.control_session
                expected = reference_outcome(bars[minutes],control,row.direction,horizon)
                assert row.control_state == expected["state"]
                for col in ["mfe_atr","mae_atr","signed_return_atr"]:
                    close(getattr(row,"control_"+col),expected[col])
                total_outcomes += 1
    for (family, timeframe), group in events.groupby(["source","timeframe"]):
        minutes = int(timeframe.removesuffix("m"))
        occupied = {time_lookup[minutes][str(pd.Timestamp(t))] for t in group.available_at}
        assert not set(group.control_index.dropna().astype(int)) & occupied
    pairs = events.loc[events.control_id.notna() & events.state.ne("CENSORED") & events.control_state.ne("CENSORED")]
    assert (pairs.clock_bin == pairs.control_clock_bin).all()
    for a,b in [("volume_available","control_volume_available"),("volatility_regime","control_volatility_regime"),("matching_trend","control_matching_trend")]:
        assert pairs[a].astype(str).eq(pairs[b].astype(str)).all()
    assert len(pairs) == summary["complete_pattern_pairs"]
    recalculated_p = []
    for row in comparisons.itertuples():
        all_group = events.loc[events.source.eq(row.family_group) & events.timeframe.eq(row.timeframe) & events.pattern.eq(row.pattern)]
        group = pairs.loc[pairs.source.eq(row.family_group) & pairs.timeframe.eq(row.timeframe) & pairs.pattern.eq(row.pattern)]
        assert len(all_group) == row.candidate_event_rows and len(group) == row.complete_pairs
        assert group.session.nunique() == row.event_sessions and group.control_session.nunique() == row.control_sessions
        minimum = len(group)>=30 and group.session.nunique()>=20 and group.control_session.nunique()>=20
        assert minimum == row.minimum_sample_met
        if not len(group):
            recalculated_p.append(None)
            continue
        event_success = group.state.eq("CONTINUATION").astype(float)
        control_success = group.control_state.eq("CONTINUATION").astype(float)
        diff, ci, p = reference_cluster(group.session, event_success, group.control_session, control_success)
        close(row.event_continuation_rate,event_success.mean())
        close(row.control_continuation_rate,control_success.mean())
        close(row.difference,diff)
        assert np.allclose(json.loads(row.cluster_bootstrap_ci95),ci,atol=1e-7)
        close(row.bootstrap_sign_p,p)
        recalculated_p.append(round(p,8))
        for out_col,in_col in [("event_mean_mfe_atr","mfe_atr"),("event_mean_mae_atr","mae_atr"),("control_mean_mfe_atr","control_mfe_atr"),("control_mean_mae_atr","control_mae_atr")]:
            close(getattr(row,out_col),group[in_col].mean())
    for family, group in comparisons.groupby("family_group"):
        adjusted=reference_holm([recalculated_p[i] for i in group.index])
        for (_,row),p in zip(group.iterrows(),adjusted):
            close(row.holm_adjusted_p,p)
            assert row.survives_holm_and_sample_gate == bool(row.minimum_sample_met and p is not None and p<.05)
    assert int(comparisons.survives_holm_and_sample_gate.sum()) == summary["robust_associations"]
    for family in ("level", "candlestick", "chart"):
        registered = summary["family_outcomes"][family]["comparisons"]
        stored = comparisons.loc[comparisons.family_group == family]
        assert len(registered) == len(stored)
        for registered_row in registered:
            match = stored.loc[stored.timeframe.eq(registered_row["timeframe"]) & stored.pattern.eq(registered_row["pattern"])].iloc[0]
            for key in ("candidate_event_rows", "complete_pairs", "event_continuation_rate", "control_continuation_rate", "difference", "holm_adjusted_p", "event_mean_mfe_atr", "event_mean_mae_atr", "control_mean_mfe_atr", "control_mean_mae_atr"):
                close(match[key], registered_row[key])
    warning = retracements.loc[retracements.timeframe.eq("5m") & retracements.pattern.eq("REVERSAL_WARNING") & retracements.state.ne("CENSORED")]
    warning_summary = summary["retracement_warning_comparison"]
    for condition, key in [(True,"abnormal_opposing"),(False,"not_abnormal_opposing")]:
        group = warning.loc[warning.abnormal_opposing_volume == condition]
        recorded = warning_summary[key]
        assert len(group) == recorded["events"] and group.session.nunique() == recorded["sessions"]
        close(recorded["reversal_rate"],group.state.eq("REVERSAL").mean())
        close(recorded["mean_mfe_atr"],group.mfe_atr.mean())
        close(recorded["mean_mae_atr"],group.mae_atr.mean())
    left = warning.loc[warning.abnormal_opposing_volume]
    right = warning.loc[~warning.abnormal_opposing_volume]
    diff, ci, p = reference_cluster(left.session,left.state.eq("REVERSAL").astype(float),right.session,right.state.eq("REVERSAL").astype(float))
    close(warning_summary["difference"],diff)
    close(warning_summary["bootstrap_sign_p"],p)
    assert np.allclose(warning_summary["cluster_bootstrap_ci95"],ci,atol=1e-7)
    sessions=sorted(bars[1].session_end_date.unique())
    periods={str(s):f"T{i}" for i,g in enumerate(np.array_split(sessions,3),1) for s in g}
    crossing=int((pairs.session.map(periods) != pairs.control_session.map(periods)).sum())
    assert crossing == summary["cross_third_controls"]
    cross = pd.read_csv(OUT / "three_market_results.csv")
    for market in ("ES","NQ","RTY"):
        original = comparisons if market == "ES" else pd.read_csv(ROOT/f"reports/futures/{market.lower()}_market_discovery/v1/corrected_pattern_comparisons.csv")
        group = cross.loc[cross.market == market]
        assert len(group) == len(original)
        for row in original.itertuples():
            matched = group.loc[group.family_group.eq(row.family_group) & group.timeframe.eq(row.timeframe) & group.pattern.eq(row.pattern)].iloc[0]
            close(matched.candidate_event_rows,row.candidate_event_rows)
            close(matched.complete_pairs,row.event_count if market == "RTY" else row.complete_pairs)
            close(matched.difference,row.difference)
            close(matched.holm_adjusted_p,row.holm_adjusted_p)
    binding=read_json("prior_evidence_bindings.json")
    for market, hashes in binding.items():
        root=ROOT/f"reports/futures/{market.lower()}_market_discovery/v1"
        for file,key in [("corrected_pattern_comparisons.csv","comparison_sha256"),("summary.json","summary_sha256"),("PLAYBOOK.md","playbook_sha256")]:
            assert digest(root/file)==hashes[key]
    registry=registry_check("pattern",summary,spec)
    files=["pattern_spec.json","pattern_summary.json","pattern_events.csv","pattern_comparisons.csv","retracement_events.csv","development_features_5m.pkl.gz"]
    return {"status":"PASS_WITH_LIMITATIONS","verified_at":datetime.now(timezone.utc).isoformat(),
            "spec_sha256":spec["spec_sha256"],"source_prices_loaded":False,
            "checks":{"sessions":199,"minute_bars":77610,"unique_pattern_events":len(events),
                      "unique_retracement_events":len(retracements),"outcomes_independently_recomputed":total_outcomes,
                      "comparison_rows_independently_recomputed":len(comparisons),"robust_associations":summary["robust_associations"],
                      "three_market_rows_bound":len(cross),"cross_third_controls":crossing,
                      **feature_checks},"registry":registry,
            "bindings":{name:digest(OUT/name) for name in files},
            "limitations":["Exploratory development evidence; no held-out confirmation or executable strategy.",
                           "NQ/ES pattern controls may cross chronological thirds; thirds are descriptive.",
                           "RTY prior controls lacked causal-volatility matching and roll-safe prior levels.",
                           "Daily labels censor under same-session horizon; daily EMA200 warm-up unavailable.",
                           "Pattern detection completeness is code-reviewed, not independently re-run."],
            "validation_and_holdout_accessed":False,"broker_execution_enabled":False}


def reference_predictors(row, direction: str, roll_sessions: set[str]) -> dict:
    """Direct per-row definitions; deliberately independent of study vectorization."""
    sign=1 if direction=="BULLISH" else -1
    atr=float(row.atr14)
    output={}
    side="high" if direction=="BULLISH" else "low"
    opening=getattr(row,f"opening_range_{side}")
    prior=getattr(row,f"previous_session_{side}")
    known_or=(pd.notna(row.opening_range_high) and pd.notna(row.opening_range_low)
              and row.session_end_date not in roll_sessions)
    output["beyond_opening_range"]=bool(sign*(row.close-opening)>0) if known_or else None
    output["narrow_opening_range"]=bool((row.opening_range_high-row.opening_range_low)/atr<=2) if known_or else None
    output["beyond_prior_session"]=bool(sign*(row.close-prior)>0) if pd.notna(prior) else None
    output["near_prior_session"]=bool(abs(row.close-prior)/atr<=.5) if pd.notna(prior) else None
    for minutes in (15,60):
        trend=row[f"{minutes}m_trend_state"]
        output[f"aligned_{minutes}m"]=bool(trend==direction) if pd.notna(trend) else None
    ratio=row.causal_volatility_ratio
    output["volatility_contraction"]=bool(ratio<.75) if pd.notna(ratio) else None
    output["volatility_expansion"]=bool(ratio>1.25) if pd.notna(ratio) else None
    output["high_relative_volume"]=bool(row.relative_volume>=1.3) if pd.notna(row.relative_volume) else None
    for predictor,column in [("near_vwap_on_side","session_vwap"),("near_ema20_on_side","ema20"),
                             ("near_ema50_on_side","ema50"),("near_ema200_on_side","ema200")]:
        value=getattr(row,column)
        distance=sign*(row.close-value)/atr
        output[predictor]=bool(0<=distance<=1) if pd.notna(value) else None
    return output


def verify_precursors() -> dict:
    spec, summary=read_json("precursor_spec.json"),read_json("precursor_summary.json")
    pattern_receipt=read_json("pattern_verification.json")
    assert pattern_receipt["status"] in ("PASS","PASS_WITH_LIMITATIONS")
    assert datetime.fromisoformat(pattern_receipt["verified_at"]) < datetime.fromisoformat(spec["frozen_at"])
    assert canonical({k:v for k,v in spec.items() if k!="spec_sha256"})==spec["spec_sha256"]
    assert summary["spec_sha256"]==spec["spec_sha256"]
    assert spec["barriers"]=={"favorable_atr":2.0,"adverse_atr":1.0,"horizon_bars":12}
    assert spec["feature_cache_sha256"]==digest(OUT/"development_features_5m.pkl.gz")
    assert not summary["validation_and_holdout_accessed"] and not summary["broker_execution_enabled"]
    frame=pd.read_pickle(OUT/"development_features_5m.pkl.gz")
    decisions=pd.read_csv(OUT/"precursor_decisions.csv")
    pairs=pd.read_csv(OUT/"precursor_matched_pairs.csv")
    comparisons=pd.read_csv(OUT/"precursor_comparisons.csv")
    assert len(comparisons)==26 and len(spec["predictors"])==13
    assert decisions.decision_id.is_unique
    assert decisions.session.max()<=END
    clock=frame.bar_end_et.dt.hour*60+frame.bar_end_et.dt.minute
    indices=set(frame.index[clock.between(585,900) & frame.atr14.gt(0) & np.isfinite(frame.atr14)])
    assert len(decisions)==2*len(indices)
    assert decisions.available_at.nunique()==len(indices)==summary["unique_timestamps"]
    roll_sessions=set(frame.loc[frame.roll_event,"session_end_date"])
    complete=decisions.loc[decisions.state.ne("CENSORED")]
    assert len(complete)==summary["complete_decisions"]
    feature_values=0
    for direction, group in decisions.groupby("direction"):
        assert set(group.bar_index)==indices
        for decision in group.itertuples():
            row=frame.iloc[int(decision.bar_index)]
            assert pd.Timestamp(decision.available_at)==row.bar_end_utc
            assert decision.decision_id==f"ES:5m:{decision.bar_index}:{direction}"
            assert decision.session==row.session_end_date and decision.contract==row.selected_contract
            expected=reference_outcome(frame,int(decision.bar_index),direction,12,2,1)
            state={"CONTINUATION":"FAVORABLE","REVERSAL":"ADVERSE"}.get(expected["state"],expected["state"])
            assert decision.state==state
            close(decision.success,None if state=="CENSORED" else int(state=="FAVORABLE"))
            for col in ("mfe_atr","mae_atr"):
                close(getattr(decision,col),expected[col])
            close(decision.first_favorable_bars,expected["favorable_time"])
            close(decision.first_adverse_bars,expected["adverse_time"])
            if state!="CENSORED":
                assert pd.Timestamp(decision.horizon_end)==frame.iloc[int(decision.bar_index)+12].bar_end_utc
            predictors=reference_predictors(row,direction,roll_sessions)
            for key,value in predictors.items():
                observed=getattr(decision,key)
                assert (pd.isna(observed) if value is None else observed==value), (key,observed,value)
                feature_values+=1
    assert decisions.state.value_counts().to_dict()==summary["state_counts"]
    lookup=decisions.set_index("decision_id")
    pvalues=[]
    for row in comparisons.itertuples():
        group=complete.loc[complete.direction==row.direction]
        known=group.loc[group[row.predictor].notna()]
        event=known.loc[known[row.predictor]==True]
        control=known.loc[known[row.predictor]==False]
        matched=pairs.loc[pairs.direction.eq(row.direction) & pairs.predictor.eq(row.predictor)]
        assert len(group)==row.eligible_decisions and len(known)==row.known_predictor_decisions
        assert len(group)-len(known)==row.unknown_predictor_decisions
        assert len(event)==row.event_count and len(control)==row.non_event_count
        assert len(matched)==row.complete_pairs and len(event)-len(matched)==row.unmatched_events
        assert matched.event_id.is_unique
        keys=["third","clock_bin","volume_available"]
        if row.predictor not in ("volatility_contraction","volatility_expansion"):
            keys.append("volatility_regime")
        if row.predictor not in ("aligned_15m","aligned_60m"):
            keys.append("trend15")
        assert json.loads(row.matching_keys)==keys
        for pair in matched.itertuples():
            a,b=lookup.loc[pair.event_id],lookup.loc[pair.control_id]
            assert a.direction==b.direction==row.direction
            assert a[row.predictor]==True and b[row.predictor]==False
            assert a.session!=b.session and a.session==pair.session and b.session==pair.control_session
            assert a.success==pair.event_success and b.success==pair.control_success
            for key in keys:
                assert a[key]==b[key] or (pd.isna(a[key]) and pd.isna(b[key]))
        minimum=len(matched)>=30 and matched.session.nunique()>=20 and matched.control_session.nunique()>=20
        assert minimum==row.minimum_sample_met
        if len(matched):
            diff,ci,p=reference_cluster(matched.session,matched.event_success,matched.control_session,matched.control_success)
            close(row.event_probability,matched.event_success.mean())
            close(row.control_probability,matched.control_success.mean())
            close(row.difference,diff)
            close(row.bootstrap_sign_p,p)
            assert np.allclose(json.loads(row.cluster_bootstrap_ci95),ci,atol=1e-7)
            assert row.unique_controls==matched.control_id.nunique()
            assert row.maximum_control_reuse==matched.control_id.value_counts().max()
            pvalues.append(round(p,8))
        else:
            pvalues.append(None)
    adjusted=reference_holm(pvalues)
    for row,p in zip(comparisons.itertuples(),adjusted):
        close(row.holm_adjusted_p,p)
        assert row.survives_holm_and_sample_gate==bool(row.minimum_sample_met and p is not None and p<.05)
    assert int(comparisons.survives_holm_and_sample_gate.sum())==summary["robust_associations"]
    for recorded in summary["comparisons"]:
        row=comparisons.loc[comparisons.predictor.eq(recorded["predictor"]) & comparisons.direction.eq(recorded["direction"])].iloc[0]
        for key in ("event_count","complete_pairs","event_probability","control_probability","difference","holm_adjusted_p"):
            close(row[key],recorded[key])
    registry=registry_check("precursor",summary,spec)
    files=["precursor_spec.json","precursor_summary.json","precursor_decisions.csv","precursor_matched_pairs.csv","precursor_comparisons.csv"]
    return {"status":"PASS_WITH_LIMITATIONS","verified_at":datetime.now(timezone.utc).isoformat(),
            "spec_sha256":spec["spec_sha256"],"checks":{"unique_timestamps":len(indices),
            "decision_rows_independently_recomputed":len(decisions),"causal_predictor_values_recomputed":feature_values,
            "matched_pair_rows_verified":len(pairs),"comparison_rows_independently_recomputed":len(comparisons),
            "robust_associations":summary["robust_associations"],"eligible_universe_complete":True,
            "all_loss_sideways_ambiguous_rows_retained":True,"registered_after_pattern_verification":True},
            "registry":registry,"bindings":{name:digest(OUT/name) for name in files},
            "limitations":["Exploratory development associations, not held-out predictive accuracy or strategy profitability.",
                           "Overlapping horizons and reused controls induce dependence; session-cluster intervals retained.",
                           "Volatility and HTF predictor tests intentionally omit related matching dimensions.",
                           "Long/short rows are correlated views of the same eligible timestamps."],
            "validation_and_holdout_accessed":False,"broker_execution_enabled":False}


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("phase",choices=["patterns","precursors"])
    args=parser.parse_args()
    started=time.monotonic()
    receipt=verify_patterns() if args.phase=="patterns" else verify_precursors()
    receipt["verification_duration_seconds"]=round(time.monotonic()-started,3)
    filename="pattern_verification.json" if args.phase=="patterns" else "precursor_verification.json"
    (OUT/filename).write_text(json.dumps(receipt,indent=2,sort_keys=True)+"\n")
    print(json.dumps(receipt,indent=2))


if __name__=="__main__":
    main()
