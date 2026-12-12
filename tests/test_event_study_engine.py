"""Acceptance tests for the conditional event-study engine (design docs/research/capability_audit/EVENT_STUDY_ENGINE_DESIGN.md §7).
Thresholds were fixed in the design before the engine was written."""
import hashlib
import socket
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from scipy.stats import norm

from src.research.event_study import engine, inference, spec as S
from src.research.event_study.baselines import validate_controls
from src.research.event_study.contract import Refused, check_prefix_invariance, validate_events, validate_features
from src.research.event_study.reproduce import reproduce_holm, reproduce_stage3_summary

ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------- synthetic clustered binary outcomes
def clustered(seed, effect, rho, *, session_level, sessions=400, per=5):
    r = np.random.default_rng(seed)
    s = np.repeat(np.arange(sessions), per)
    u = r.normal(0, np.sqrt(rho / (1 - rho)), sessions)[s]
    cond = (r.random(sessions) < .5)[s] if session_level else r.random(len(s)) < .5
    y = (norm.ppf(np.where(cond, .5 + effect, .5)) * np.sqrt(1 + rho / (1 - rho)) + u + r.normal(0, 1, len(s)) > 0).astype(float)
    return s, cond, y


def _cmp(s, c, y, seed):
    return inference.compare(pd.DataFrame({"session": s[c], "m": y[c]}), pd.DataFrame({"session": s[~c], "m": y[~c]}), "m", seed=seed)


def test_1_planted_effect_is_recovered_with_honest_intervals():
    # Design: 200 seeds. Deviation (disclosed): coverage is checked over 1,000 seeds because a correctly calibrated 95%
    # interval exceeds the 0.97 bound in about 6% of 200-seed samples (observed 0.975 at 200; 0.946 +/- 0.014 at 1,000).
    detect = cover = 0
    for k in range(1000):
        s, c, y = clustered(k, .08, .3, session_level=False)
        r = _cmp(s, c, y, k)
        detect += r["bootstrap_sign_p"] < .05
        lo, hi = r["cluster_bootstrap_ci95"]
        cover += lo <= .08 <= hi
    assert detect / 1000 >= .80
    assert .90 <= cover / 1000 <= .97


def test_2_clustered_null_false_positive_rate_and_iid_inflation():
    fp = fpi = 0
    n = 1000
    for k in range(n):
        s, c, y = clustered(20_000 + k, 0, .5, session_level=True)
        fp += _cmp(s, c, y, k)["bootstrap_sign_p"] < .05
        a, b = y[c], y[~c]
        p = np.r_[a, b].mean()
        z = abs(a.mean() - b.mean()) / np.sqrt(p * (1 - p) * (1 / len(a) + 1 / len(b)))
        fpi += 2 * (1 - norm.cdf(z)) < .05
    assert .02 <= fp / n <= .06
    assert fpi / n > .08                                     # treating clustered events as independent is wrong


def test_3_overlap_and_cluster_effective_sample_size():
    n, h = 3000, 30
    times = pd.Series(pd.date_range("2025-01-02 14:30", periods=n, freq="1min", tz="UTC"))
    blocks = inference.overlap_ess(times, pd.Timedelta(minutes=h))
    assert abs(blocks - n / h) / (n / h) <= .15
    r = np.random.default_rng(5)
    means = []
    for _ in range(1500):
        e = r.normal(size=n + h)
        sums = np.convolve(e, np.ones(h), "valid")[:n]               # overlapping h-bar forward sums
        means.append(sums.mean())
    ess_empirical = h / np.var(means)                                # var(single sum) = h
    assert abs(ess_empirical - n / h) / (n / h) <= .15
    k, m, rho = 400, 5, .3
    s, _, y = clustered(9, 0, rho, session_level=False, sessions=k, per=m)
    est = inference.effective_sample_size(y, s)
    rho_binary = inference.icc_binary(y, s)
    assert abs(est["ess"] - k * m / (1 + (m - 1) * rho_binary)) < .01 and 0 < rho_binary < rho


@pytest.mark.parametrize("kind,folder", [("charts", "g_chart_patterns"), ("candles", "f_candlesticks")])
def test_4_exact_reproduction_of_saved_stage3_outputs(kind, folder):
    d = ROOT / f"reports/futures/advanced_price_action/{folder}/v1"
    if not d.exists():
        pytest.skip("saved stage-3 evidence not present (gitignored reports)")
    got = pd.read_csv(pd.io.common.StringIO(reproduce_stage3_summary(d, kind).to_csv(index=False)))
    assert got.equals(pd.read_csv(d / "summary.csv"))
    saved = pd.read_csv(d / "matched_comparisons.csv")
    h = reproduce_holm(d / "matched_comparisons.csv")
    assert all((pd.isna(a) and pd.isna(b)) or abs(a - b) < 1e-9 for a, b in zip(h.holm_adjusted_p, saved.holm_adjusted_p))
    assert list(h.survives_holm_and_sample_gate) == list(saved.survives_holm_and_sample_gate)


# ---------------------------------------------------------------- a small synthetic study for refusals and the report
def study(tmp_path, n_sessions=60, per=3):
    rows, feats, labs = [], [], []
    r = np.random.default_rng(1)
    for i in range(n_sessions):
        day = (pd.Timestamp("2025-03-17") + pd.offsets.BDay(i)).date().isoformat()
        for j in range(per):
            eid = f"e{i}_{j}"
            t = pd.Timestamp(f"{day} 15:{10 + 5 * j}", tz="UTC")
            rows.append({"event_id": eid, "instrument": "NQ", "session": day, "available_at": t.isoformat(), "direction": "BULLISH"})
            feats.append({"event_id": eid, "feature": "gap_sign", "value": float(r.choice([-1, 1])), "feature_available_at": (t - pd.Timedelta(hours=1)).isoformat()})
            feats.append({"event_id": eid, "feature": "range_atr", "value": float(r.gamma(2, .5)), "feature_available_at": t.isoformat()})
            cls = r.choice(["FAVORABLE_FIRST", "ADVERSE_FIRST", "SAME_BAR_AMBIGUOUS", "NEITHER"], p=[.45, .45, .05, .05])
            labs.append({"event_id": eid, "outcome_class": cls, "signed_return_atr": float(r.normal()), "mfe_atr": 1.0, "mae_atr": 1.0})
    ev, ft, lb = pd.DataFrame(rows), pd.DataFrame(feats), pd.DataFrame(labs)
    sp = {"study": "synthetic", "events_sha256": S.table_sha(ev), "features_sha256": S.table_sha(ft), "alpha": .05,
          "registration_ref": "TEST-ONLY", "partition": "synthetic", "outcome": "barrier 1 ATR",
          "conditions": [{"name": "gap_up", "feature": "gap_sign", "op": "==", "value": 1.0},
                         {"name": "wide_range_causal", "feature": "range_atr", "op": "causal_quantile_bin", "quantile_range": [.66, 1.0], "min_history": 30}]}
    ledger = tmp_path / "ledger.jsonl"
    return ev, ft, lb, sp, ledger


def test_5_refusals(tmp_path):
    ev, ft, lb, sp, ledger = study(tmp_path)
    late = ft.copy()
    late.loc[0, "feature_available_at"] = "2030-01-01T00:00:00+00:00"
    with pytest.raises(Refused, match="after their event"):
        validate_features(ev, late)
    with pytest.raises(Refused, match="outcome-named"):
        validate_features(ev, pd.concat([ft, pd.DataFrame([{"event_id": "e0_0", "feature": "fwd_return_30", "value": 1.0,
                                                             "feature_available_at": ev.available_at[0]}])]))
    with pytest.raises(Refused, match="full-sample quantiles"):
        S.validate_spec({**sp, "conditions": [{"name": "x", "feature": "range_atr", "op": "quantile_bin"}]})
    with pytest.raises(Refused, match="registration"):
        S.validate_spec({**sp, "registration_ref": ""})
    token = S.freeze(sp, ledger)
    engine.run(sp, token, ledger, ev, ft, lb)                                  # outcomes read under this spec
    changed = {**sp, "conditions": sp["conditions"][:1]}
    with pytest.raises(Refused, match="already read"):
        S.freeze(changed, ledger)                                              # changing conditions after outcomes
    with pytest.raises(Refused, match="changed after it was frozen"):
        engine.run(changed, token, ledger, ev, ft, lb)
    with pytest.raises(Refused, match="protected session"):
        validate_events(pd.DataFrame([{"event_id": "x", "instrument": "NQ", "session": "2026-03-02", "available_at": "2026-03-02T15:00:00+00:00"}]))
    from src.research import pattern_detection_rules as pdr                    # a detector that uses future data
    bars = pd.DataFrame({"high": np.cumsum(np.random.default_rng(3).normal(0, 1, 400)) + 100},
                        index=pd.date_range("2025-03-17 14:30", periods=400, freq="5min", tz="UTC"))
    bars["low"] = bars.high - 1

    def peaks(f):
        p, _ = pdr._pivots(f.high.to_numpy(), f.low.to_numpy())
        return pd.DataFrame({"available_at": f.index[p]})
    with pytest.raises(Refused, match="prefix-invariant"):
        check_prefix_invariance(peaks, bars, [200, 300])


def test_6_control_discipline(tmp_path):
    ev, *_ = study(tmp_path, n_sessions=2, per=2)
    base = [{"event_id": e, "status": "MATCHED", "session": "2025-03-10", "control_time": "2025-03-10T15:00:00+00:00",
             "direction_known_at": "2025-03-10T15:00:00+00:00", "selection_known_at": "2025-03-10T14:55:00+00:00",
             "outcome_class": "ADVERSE_FIRST"} for e in ev.event_id]
    assert validate_controls(ev, pd.DataFrame(base))["coverage"] == 1.0
    borrowed = [dict(base[0], direction_known_at="2025-03-10T16:00:00+00:00")] + base[1:]
    with pytest.raises(Refused, match="borrowed later direction"):
        validate_controls(ev, pd.DataFrame(borrowed))
    with pytest.raises(Refused, match="post-event"):
        validate_controls(ev, pd.DataFrame([dict(base[0], status="DROPPED_TREND_BROKE")] + base[1:]))
    with pytest.raises(Refused, match="no recorded control attempt"):
        validate_controls(ev, pd.DataFrame(base[1:]))
    partial = [dict(base[0], status="NO_CANDIDATE")] + base[1:]
    assert validate_controls(ev, pd.DataFrame(partial))["coverage"] == .75


def _keys(x):
    if isinstance(x, dict):
        return set(x) | set().union(*(_keys(v) for v in x.values())) if x else set()
    if isinstance(x, list):
        return set().union(*(_keys(v) for v in x)) if x else set()
    return set()


def test_7_separation_of_measures(tmp_path):
    ev, ft, lb, sp, ledger = study(tmp_path)
    rep = engine.run(sp, S.freeze(sp, ledger), ledger, ev, ft, lb)
    assert isinstance(rep["Q5_net_expectancy"], str) and rep["Q5_net_expectancy"].startswith("not computed")
    for q in ("Q2_Q3_cells", "Q3_distributions", "Q4_comparisons"):
        assert not {k for k in map(str, _keys(rep[q])) if "net_r" in k or "expectancy" in k}
    assert "SAME_BAR_AMBIGUOUS" in rep["Q3_distributions"]["ALL"]["class_shares"]      # ambiguity reported, not folded
    sp2 = {**sp, "study": "synthetic-2"}
    bogus = {"engine": "my_backtest", "trades": [{"net_r": 1.0, "session": "x"}]}
    assert isinstance(engine.run(sp2, S.freeze(sp2, ledger), ledger, ev, ft, lb, trade_result=bogus)["Q5_net_expectancy"], str)
    sp3 = {**sp, "study": "synthetic-3"}
    ok = {"engine": "replay_resting_limit_v2", "fills": 3, "trades": [{"net_r": .5, "session": "a"}, {"net_r": -1, "session": "b"}, {"net_r": .2, "session": "c"}]}
    q5 = engine.run(sp3, S.freeze(sp3, ledger), ledger, ev, ft, lb, trade_result=ok)["Q5_net_expectancy"]
    assert q5["engine"] == "replay_resting_limit_v2" and q5["trades"] == 3
    assert rep["family_size"] == 4 and all("holm_adjusted_p" in c for c in rep["Q4_comparisons"])


def test_8_read_only_and_no_network(tmp_path, monkeypatch):
    reg = ROOT / "data/research/experiment_registry.jsonl"
    before = hashlib.sha256(reg.read_bytes()).hexdigest() if reg.exists() else None

    def blocked(*a, **k):
        raise AssertionError("network access attempted")
    monkeypatch.setattr(socket, "socket", blocked)
    ev, ft, lb, sp, ledger = study(tmp_path)
    out = tmp_path / "out"
    engine.run(sp, S.freeze(sp, ledger), ledger, ev, ft, lb, out_dir=out)
    assert (out / "event_study_report.json").exists()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["ledger.jsonl", "out"]
    if before:
        assert hashlib.sha256(reg.read_bytes()).hexdigest() == before
