#!/usr/bin/env python3
"""ARCA-R002 experiments 1 and 2 (spec: docs/research/gold_r002/SPEC_v1.json, frozen before any MGC bar is read).

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/gold_r002_magnitude.py register   # once, before bars
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/gold_r002_magnitude.py e1         # once
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/gold_r002_magnitude.py e2         # once, only if e1 passed
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/gold_r002_magnitude.py verify     # independent recomputation
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/gold_r002_magnitude.py record     # registry outcomes
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.research.experiment_registry import append_event, read_registry, register_experiment  # noqa: E402

SPEC = ROOT / "docs/research/gold_r002/SPEC_v1.json"
OUT = ROOT / "reports/research/gold_r002"
E1, E2 = "ARCA-GOLD-MAG-MGC-REPLICATION-v1", "ARCA-GOLD-MAG-BRACKET-MGC-v1"
SEED, BOOT = 20261116, 2000
WINDOW = (180, 810)
TICK, PV = 0.1, 10.0
COSTS = {"base": (1.92, 1), "stress": (2.50, 2)}  # round turn $, slippage ticks a side
FULL = ["F1_RV_RATIO", "F4_RVOL", "F2_RANGE60"]
BASE = ["F1_RV_RATIO"]


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def screen():
    spec = importlib.util.spec_from_file_location("explosive_move_screen", ROOT / "scripts/research/explosive_move_screen.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _registered(sid: str) -> list[dict]:
    return [r for r in read_registry() if r.get("event_type") == "experiment_registration" and r.get("strategy_id") == sid]


def register() -> int:
    s = sha(SPEC)
    common = dict(spec_sha256=s, instrument="MGC (fit on GC)", timeframe="5m decisions from 1m bars",
                  partition="MGC 2025 development (consumed for other gold hypotheses; never for this one); GC 2019-24 development split for the frozen fit",
                  timestamp=datetime.now(timezone.utc).isoformat(), source=str(SPEC.relative_to(ROOT)))
    for sid, hyp, kind in ((E1, "The GC relative-volume/range magnitude forecaster, frozen on GC development, predicts unusually large 30-minute MGC "
                                "moves on MGC 2025 beyond time of day and recent volatility (information test).", "formal_information_test"),
                           (E2, "A direction-agnostic OCO stop bracket placed only at forecaster-flagged MGC decisions earns positive net R under "
                                "stress costs and beats the same bracket at random same-hour times (runs only if E1 passes).", "formal_trading_rule")):
        if _registered(sid):
            print("already registered", sid)
            continue
        ok = register_experiment(hypothesis=hyp, strategy_id=sid, parameters={"kind": kind, "plan_sha256": s, "campaign": "ARCA-R002",
                                                                              "bootstrap": BOOT, "seed": SEED},
                                 status="REGISTERED_BEFORE_BARS", **common)
        print("registered" if ok else "not appended", sid)
    return 0


# ------------------------------------------------------------------ data
def load_mgc(S):
    sys.path.insert(0, str(ROOT / "scripts/gold"))
    import run_gold_sessions as batch  # hash-checks the snapshot against its registered admission
    from src.data_acquisition import protected
    adm, table, evaluation, excluded = batch.load()
    df = pd.read_csv(ROOT / adm["snapshot"])
    first, last = min(evaluation), max(evaluation)
    protected.assert_permitted("MGC", datetime.fromisoformat(first).date(), datetime.fromisoformat(last).date())
    frame = pd.DataFrame({"window_start": pd.to_datetime(df["ts_ns"], utc=True), "open": df["open"], "high": df["high"], "low": df["low"],
                          "close": df["close"], "volume": df["volume"], "session_end_date": df["session"], "selected_contract": df["contract"]})
    return frame, set(evaluation), adm["snapshot_sha256"]


def fit_frozen(S, gc_rows):
    from sklearn.linear_model import LogisticRegression
    dev, _ = S.split(gc_rows)
    hours = sorted(dev["hour"].unique())
    models = {}
    for name, cols in (("full", FULL), ("base", BASE)):
        Xd, _ = S._design(dev, dev.iloc[:1], cols, hours)
        m = LogisticRegression(C=1e6, max_iter=3000).fit(Xd, dev["EV"].to_numpy())
        models[name] = (m, cols)
    pd_full = models["full"][0].predict_proba(S._design(dev, dev.iloc[:1], FULL, hours)[0])[:, 1]
    return dev, hours, models, float(np.quantile(pd_full, .9))


def predict(S, dev, hours, model, rows):
    m, cols = model
    _, Xt = S._design(dev, rows, cols, hours)
    return np.clip(m.predict_proba(Xt)[:, 1], 1e-9, 1 - 1e-9)


def build(S):
    gc_frame, gc_analysis, gc_sha = S.load_gc()
    gc_rows, _ = S.build_rows(S.sessions_from_frame(gc_frame), gc_analysis, WINDOW)
    del gc_frame
    dev, hours, models, thr = fit_frozen(S, gc_rows)
    del gc_rows
    mgc_frame, mgc_eval, mgc_sha = load_mgc(S)
    sessions = S.sessions_from_frame(mgc_frame)
    rows, counts = S.build_rows(sessions, mgc_eval, WINDOW)
    rows = rows[rows["hour"].isin(hours)].reset_index(drop=True)
    rows["p_full"] = predict(S, dev, hours, models["full"], rows)
    rows["p_base"] = predict(S, dev, hours, models["base"], rows)
    rows["flag"] = rows["p_full"] >= thr
    coef = {k: [float(x) for x in models[k][0].coef_.ravel()] + [float(models[k][0].intercept_[0])] for k in models}
    return {"rows": rows, "dev": dev, "hours": hours, "models": models, "thr": thr, "frame": mgc_frame, "counts": dict(counts),
            "prov": {"gc_sha256": gc_sha, "mgc_sha256": mgc_sha, "gc_dev_rows": len(dev), "coefficients": coef, "threshold": thr}}


def _ll(y, p):
    return -(y * np.log(p) + (1 - y) * np.log(1 - p))


# ------------------------------------------------------------------ E1
def e1() -> int:
    if not _registered(E1):
        raise SystemExit("refused: register before reading bars")
    target = OUT / "E1_RESULT.json"
    if target.exists():
        raise SystemExit("refused: E1 has run; it runs once")
    from sklearn.metrics import roc_auc_score
    S = screen()
    b = build(S)
    rows, rng = b["rows"], np.random.default_rng(SEED)
    y = rows["EV"].to_numpy()
    gain = _ll(y, rows["p_base"].to_numpy()) - _ll(y, rows["p_full"].to_numpy())
    boot = S.session_boot(rows["session"].to_numpy(), gain, rng)
    p = float((boot <= 0).mean())
    flag, base_rate = rows["flag"].to_numpy(), float(y.mean())
    precision = float(y[flag].mean()) if flag.any() else 0.0
    passed = bool(gain.mean() > 0 and p < .05 and precision >= 1.5 * base_rate)
    shuf = rows.copy()
    shuf["F4_RVOL"] = shuf.groupby("session")["F4_RVOL"].transform(lambda s: s.sample(frac=1, random_state=SEED).to_numpy())
    gain_shuf = _ll(y, rows["p_base"].to_numpy()) - _ll(y, predict(S, b["dev"], b["hours"], b["models"]["full"], shuf))
    a30 = rows["r30"].abs()
    fl, ev = rows[flag], rows[(rows["EV"] == 1)]
    mom_sign = np.sign(fl["F6_MOM30"])
    cost_pts = {k: fee / PV + 2 * slip * TICK for k, (fee, slip) in COSTS.items()}
    doc = {"id": E1, "spec_sha256": sha(SPEC), "provenance": b["prov"], "counts": b["counts"],
           "n_decisions": int(len(rows)), "n_sessions": int(rows["session"].nunique()), "n_events": int(y.sum()), "base_rate": base_rate,
           "primary": {"mean_logloss_gain": float(gain.mean()), "bootstrap_p": p, "flagged": int(flag.sum()),
                       "flag_share": float(flag.mean()), "precision_flagged": precision, "precision_ratio": precision / base_rate if base_rate else None,
                       "recall": float(flag[y == 1].mean()) if y.sum() else None},
           "verdict": "PASS (magnitude information replicates on MGC 2025)" if passed else "FALSIFIED",
           "secondary": {
               "auc_full": float(roc_auc_score(y, rows["p_full"])), "auc_base": float(roc_auc_score(y, rows["p_base"])),
               "control_shuffled_rvol_gain": float(gain_shuf.mean()),
               "direction": {"up_share_flagged": float((fl["r30"] > 0).mean()), "up_share_events": float((ev["r30"] > 0).mean()),
                             "momentum_sign_hit_rate_flagged": float(((mom_sign * fl["r30"]) > 0).mean()),
                             "momentum_sign_mean_points_flagged": float((mom_sign * fl["r30"]).mean())},
               "remaining_move_points": {"flagged_mean_abs": float(a30[flag].mean()), "unflagged_mean_abs": float(a30[~flag].mean()),
                                         "flagged_median_abs": float(a30[flag].median()), "cost_points": cost_pts,
                                         "oracle_net_points_flagged": {k: float(a30[flag].mean() - c) for k, c in cost_pts.items()}},
               "false_alarms_per_session": float((flag & (y == 0)).sum() / rows["session"].nunique())},
           "written_at": datetime.now(timezone.utc).isoformat()}
    OUT.mkdir(parents=True, exist_ok=True)
    rows.to_csv(OUT / "e1_decisions.csv.gz", index=False)
    target.write_text(json.dumps(doc, indent=1, default=lambda x: x.item() if hasattr(x, "item") else str(x)) + "\n")
    print(json.dumps({k: doc[k] for k in ("n_decisions", "n_sessions", "n_events", "base_rate", "primary", "verdict")}, indent=1, default=str))
    print(json.dumps(doc["secondary"], indent=1))
    print("sha256", sha(target))
    return 0


# ------------------------------------------------------------------ E2
def minute_book(frame: pd.DataFrame) -> dict[str, dict[int, tuple]]:
    et = pd.to_datetime(frame["window_start"], utc=True).dt.tz_convert("America/New_York")
    sess = frame["session_end_date"].astype(str).str[:10]
    day0 = pd.to_datetime(sess)
    m = ((et.dt.tz_localize(None).dt.normalize() - day0).dt.days * 1440 + et.dt.hour * 60 + et.dt.minute).to_numpy()
    book: dict[str, dict[int, tuple]] = {}
    for s, mm, o, h, l, c in zip(sess.to_numpy(), m, frame["open"].to_numpy(float), frame["high"].to_numpy(float),
                                 frame["low"].to_numpy(float), frame["close"].to_numpy(float)):
        book.setdefault(s, {})[int(mm)] = (o, h, l, c)
    return book


def _up(x):
    return round(np.ceil(round(x / TICK, 6)) * TICK, 1)


def _dn(x):
    return round(np.floor(round(x / TICK, 6)) * TICK, 1)


def bracket(minutes: dict[int, tuple], t: int, c0: float, k: float, slip_ticks: int, optimistic: bool = False):
    """Returns (direction, entry, exit, reason) or None when the bracket never triggers in its 30 minutes."""
    s = slip_ticks * TICK
    B, Sx = _up(c0 + k), _dn(c0 - k)
    pos = entry = stop = last_close = None
    for mm in range(t, t + 30):
        bar = minutes.get(mm)
        if bar is None:
            continue
        o, h, l, c = bar
        if pos is None:
            hb, hs = h >= B, l <= Sx
            if hb and hs and optimistic:  # E3 bound: side of the minute's close, no stop in that minute
                if c == o:
                    continue
                hb, hs = c > o, c < o
                pos = 1 if hb else -1
                entry, stop = (max(B, o) + s, c0) if hb else (min(Sx, o) - s, c0)
                last_close = c
                continue
            if hb and hs:  # both sides traded inside one minute: resolved against the trade
                return 1, max(B, o) + s, c0 - s, "AMBIGUOUS_BOTH_SIDES"
            if hb:
                pos, entry, stop = 1, max(B, o) + s, c0
                if l <= stop and not optimistic:
                    return 1, entry, stop - s, "STOP_ENTRY_MINUTE"
            elif hs:
                pos, entry, stop = -1, min(Sx, o) - s, c0
                if h >= stop and not optimistic:
                    return -1, entry, stop + s, "STOP_ENTRY_MINUTE"
            last_close = c if pos is not None else None
            continue
        if pos == 1 and l <= stop:
            return 1, entry, min(stop, o) - s, "STOP"
        if pos == -1 and h >= stop:
            return -1, entry, max(stop, o) + s, "STOP"
        last_close = c
    if pos is None:
        return None
    return pos, entry, last_close - s * pos, "TIME"


def market_trade(minutes, t, direction, k, slip_ticks):
    s = slip_ticks * TICK
    entry, stop, res = None, None, None
    for mm in range(t, t + 30):
        bar = minutes.get(mm)
        if bar is None:
            continue
        o, h, l, c = bar
        if entry is None:
            entry = o + s * direction
            stop = entry - k * direction
        if (direction == 1 and l <= stop) or (direction == -1 and h >= stop):
            return direction, entry, (min(stop, o) - s if direction == 1 else max(stop, o) + s), "STOP"
        res = (direction, entry, c - s * direction, "TIME")
    return res


def _net(trade, k, fee):
    d, e, x = trade[0], trade[1], trade[2]
    usd = (x - e) * d * PV - fee
    return usd, usd / (k * PV)


def simulate_all(rows: pd.DataFrame, book, optimistic: bool = False) -> pd.DataFrame:
    out = []
    for r in rows.itertuples(index=False):
        mins = book.get(r.session, {})
        k = max(TICK, round(0.2 * r.scale, 1))
        rec = {"session": r.session, "t": r.t, "hour": r.hour, "flag": bool(r.flag), "k": k}
        c0 = r.close if hasattr(r, "close") else None
        for cname, (fee, slip) in COSTS.items():
            tr = bracket(mins, int(r.t), c0, k, slip, optimistic)
            if tr is None:
                rec[f"br_{cname}_usd"] = rec[f"br_{cname}_r"] = np.nan
                rec["br_end"] = int(r.t) + 29
            else:
                rec[f"br_{cname}_usd"], rec[f"br_{cname}_r"] = _net(tr, k, fee)
                rec["br_reason"], rec["br_dir"] = tr[3], tr[0]
                rec["br_end"] = int(r.t) + 29
            d = int(np.sign(r.F6_MOM30)) or 1
            for nm, dd in (("mom", d), ("rev", -d)):
                mt = market_trade(mins, int(r.t), dd, k, slip)
                rec[f"{nm}_{cname}_r"] = _net(mt, k, fee)[1] if mt else np.nan
        out.append(rec)
    return pd.DataFrame(out)


def take_non_overlapping(sim: pd.DataFrame) -> pd.DataFrame:
    keep, busy_until = [], {}
    for i, r in sim[sim["flag"]].sort_values(["session", "t"]).iterrows():
        if r["t"] <= busy_until.get(r["session"], -1):
            continue
        keep.append(i)
        busy_until[r["session"]] = r["t"] + 29
    return sim.loc[keep]


E3 = "ARCA-GOLD-MAG-BRACKET-MGC-FILLBOUND-v1"


def e2() -> int:
    return _bracket_study(E2, OUT / "E2_RESULT.json", optimistic=False)


def e3() -> int:
    return _bracket_study(E3, OUT / "E3_RESULT.json", optimistic=True)


def _bracket_study(sid: str, target: Path, optimistic: bool) -> int:
    if not _registered(sid):
        raise SystemExit("refused: register before reading bars")
    e1doc = json.loads((OUT / "E1_RESULT.json").read_text())
    if target.exists():
        raise SystemExit(f"refused: {sid} has run; it runs once")
    if not e1doc["verdict"].startswith("PASS"):
        doc = {"id": sid, "status": "NOT_RUN_STOPPING_RULE", "reason": f"E1 verdict {e1doc['verdict']}", "written_at": datetime.now(timezone.utc).isoformat()}
        OUT.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(doc, indent=1) + "\n")
        print(doc)
        return 0
    S = screen()
    rows = pd.read_csv(OUT / "e1_decisions.csv.gz")
    frame, _, _ = load_mgc(S)
    book = minute_book(frame)
    # the decision close is the 5-minute bar close = close of minute t-1
    rows["close"] = [book.get(s, {}).get(int(t) - 1, (np.nan,) * 4)[3] for s, t in zip(rows["session"].astype(str), rows["t"])]
    rows = rows[rows["close"].notna()].reset_index(drop=True)
    sim = simulate_all(rows, book, optimistic)
    taken = take_non_overlapping(sim)
    trades = taken[taken["br_stress_r"].notna()]
    rng = np.random.default_rng(SEED)
    res = {}
    for cname in COSTS:
        r = trades[f"br_{cname}_r"].to_numpy()
        sess = trades["session"].to_numpy()
        boot = S.session_boot(sess, r, rng) if len(r) else np.array([np.nan])
        res[cname] = {"trades": int(len(r)), "mean_r": float(r.mean()) if len(r) else None, "total_usd": float(trades[f"br_{cname}_usd"].sum()),
                      "ci95_r": [float(np.nanquantile(boot, .025)), float(np.nanquantile(boot, .975))], "win_rate": float((r > 0).mean()) if len(r) else None}
    # random-time benchmark: same bracket at decisions drawn from all rows in the same hour (stress costs)
    by_hour = {h: g["br_stress_r"].fillna(0.0).to_numpy() for h, g in sim.groupby("hour")}  # untriggered = 0R
    taken_all = taken.copy()
    rule_mean_all = float(taken_all["br_stress_r"].fillna(0.0).mean())  # untriggered brackets count as 0R, same as the benchmark
    hours = taken_all["hour"].to_numpy()
    reps = np.empty(BOOT)
    for b_ in range(BOOT):
        reps[b_] = np.mean([by_hour[h][rng.integers(0, len(by_hour[h]))] for h in hours])
    p_random = float((reps >= rule_mean_all).mean())
    stress = res["stress"]
    passed = bool(stress["trades"] >= 100 and stress["mean_r"] is not None and stress["mean_r"] > 0 and stress["ci95_r"][0] > 0 and p_random < .05)
    rng_by_sess = {sx: max(v[1] for v in mm.values()) - min(v[2] for v in mm.values()) for sx, mm in book.items() if mm}
    ordered = sorted(rng_by_sess)
    prior20 = {sx: (np.mean([rng_by_sess[q] for q in ordered[max(0, i - 20):i]]) if i >= 20 else np.nan) for i, sx in enumerate(ordered)}
    pv = trades["session"].astype(str).map(prior20)
    tercile = pd.qcut(pv.rank(method="first"), 3, labels=["low", "mid", "high"]) if pv.notna().sum() >= 3 else pd.Series("n/a", index=trades.index)
    half = trades["session"].astype(str).str[:7].map(lambda s: "2025-H1" if s <= "2025-06" else "2025-H2")
    doc = {"id": sid, "spec_sha256": sha(SPEC), "intrabar": "optimistic upper bound" if optimistic else "conservative", "brackets_placed": int(len(taken)), "brackets_triggered": int(len(trades)),
           "results": res, "per_decision_mean_r_stress_incl_untriggered": rule_mean_all,
           "random_time_benchmark": {"mean_r": float(reps.mean()), "p": p_random, "replications": BOOT},
           "momentum_baseline_stress_mean_r": float(taken["mom_stress_r"].mean()), "reversal_baseline_stress_mean_r": float(taken["rev_stress_r"].mean()),
           "exit_reasons": trades["br_reason"].value_counts().to_dict(),
           "by_half_year_stress_mean_r": trades.groupby(half)["br_stress_r"].agg(["count", "mean"]).round(4).to_dict(),
           "by_prior20_range_tercile_stress_mean_r": trades.groupby(tercile, observed=True)["br_stress_r"].agg(["count", "mean"]).round(4).to_dict(),
           "verdict": ("UNDETERMINED (needs tick data)" if passed else "REJECTED_UNDER_ANY_INTRABAR_ORDERING") if optimistic
                      else ("FURTHER_TESTING_JUSTIFIED (development only)" if passed else "NO_SUPPORTED_EDGE"),
           "written_at": datetime.now(timezone.utc).isoformat()}
    trades.to_csv(OUT / f"{target.stem.lower()}_trades.csv", index=False)
    target.write_text(json.dumps(doc, indent=1, default=lambda x: x.item() if hasattr(x, "item") else str(x)) + "\n")
    print(json.dumps(doc, indent=1, default=str))
    return 0


def record() -> int:
    for sid, name in ((E1, "E1_RESULT.json"), (E2, "E2_RESULT.json"), (E3, "E3_RESULT.json")):
        path = OUT / name
        if not path.exists():
            continue
        doc = json.loads(path.read_text())
        ev = f"{sid}-RESULT-1"
        event = {"event_id": hashlib.sha256(ev.encode()).hexdigest(), "event_type": "research_decision", "name": ev, "instrument": "MGC",
                 "recorded_at": datetime.now(timezone.utc).isoformat(),
                 "payload": {"spec_sha256": doc.get("spec_sha256", sha(SPEC)), "file": str(path.relative_to(ROOT)), "file_sha256": sha(path),
                             "verdict": doc.get("verdict") or doc.get("status"), "campaign": "ARCA-R002"},
                 "source": str(Path(__file__).relative_to(ROOT)), "broker_execution_enabled": False}
        print("appended" if append_event(event) else "already present", ev)
    return 0


if __name__ == "__main__":
    steps = {"register": register, "e1": e1, "e2": e2, "e3": e3, "record": record}
    step = sys.argv[1] if len(sys.argv) > 1 else ""
    if step not in steps:
        raise SystemExit("usage: " + "|".join(steps))
    raise SystemExit(steps[step]())
