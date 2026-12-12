"""ARCA-EXPLOSIVE-MOVE-SCREEN-v1: what is observable before unusually large 30-minute moves, on NQ and GC.

Spec: docs/research/explosive_moves/SPEC_v1.json. Discovery; tests no trading rule; every window is consumed.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/explosive_move_screen.py register   # once, before any bar
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/explosive_move_screen.py run        # once
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/explosive_move_screen.py record     # registry decision, once
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.research.experiment_registry import append_event, read_registry, register_experiment  # noqa: E402

SPEC = ROOT / "docs/research/explosive_moves/SPEC_v1.json"
OUT = ROOT / "reports/research/explosive_moves_v1"
ID = "ARCA-EXPLOSIVE-MOVE-SCREEN-v1"
WINDOWS = {"NQ": (630, 900), "GC": (180, 810)}
LOOK, H30, H60, PRIOR, BOOT, SEED = 12, 6, 12, 60, 2000, 20261113
UNSIGNED = ["F2_RANGE60", "F4_RVOL", "F5_VOL_TREND", "F10_LEVEL_DIST", "A6", "A7", "A8", "A9", "A11"]
SIGNED = ["F6_MOM30", "F7_EMA_SLOPE", "F8_RSI12", "F9_VWAP_DIST", "F11_RANGE_POS"]
PAIRS = [("EV", "F1_RV_RATIO", "F4_RVOL"), ("EV", "F10_LEVEL_DIST", "F4_RVOL"), ("UP", "F6_MOM30", "F9_VWAP_DIST")]
LOGGED = {"F1_RV_RATIO", "F2_RANGE60", "F4_RVOL", "F5_VOL_TREND", "F10_LEVEL_DIST", "A6", "A7", "A8", "A9", "A11"}
COST_POINTS = {"NQ": 1.22 / 2 + 2 * .25, "GC": 1.92 / 10 + 2 * .1}       # micro fee in points + 1 tick a side


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


# ------------------------------------------------------------------ bars -> sessions on a 5-minute grid
def sessions_from_frame(frame: pd.DataFrame) -> list[dict]:
    """frame: window_start (UTC), open, high, low, close, volume, session_end_date, selected_contract (one-minute bars)."""
    et = pd.to_datetime(frame["window_start"], utc=True).dt.tz_convert("America/New_York")
    sess = frame["session_end_date"].astype(str).str[:10]
    day0 = pd.to_datetime(sess)
    m = ((et.dt.tz_localize(None).dt.normalize() - day0).dt.days * 1440 + et.dt.hour * 60 + et.dt.minute).to_numpy()
    f = pd.DataFrame({"s": sess.to_numpy(), "m": m, "o": frame["open"].to_numpy(float), "h": frame["high"].to_numpy(float),
                      "l": frame["low"].to_numpy(float), "c": frame["close"].to_numpy(float), "v": frame["volume"].to_numpy(float),
                      "k": frame["selected_contract"].astype(str).to_numpy()}).sort_values(["s", "m"])
    f["tp_v"] = (f["h"] + f["l"] + f["c"]) / 3 * f["v"]
    out = []
    for name, g in f.groupby("s", sort=True):
        g = g.reset_index(drop=True)
        cum_pv, cum_v = g["tp_v"].cumsum().to_numpy(), g["v"].cumsum().to_numpy()
        b = (g["m"].to_numpy() // 5)
        agg = g.assign(b=b, cpv=cum_pv, cv=cum_v).groupby("b").agg(o=("o", "first"), h=("h", "max"), l=("l", "min"),
                                                                     c=("c", "last"), v=("v", "sum"), n=("c", "size"),
                                                                     cpv=("cpv", "last"), cv=("cv", "last"))
        agg = agg[agg["n"] == 5]
        if agg.empty:
            continue
        ends = (agg.index.to_numpy() + 1) * 5
        grid = np.arange(ends.min(), ends.max() + 5, 5)
        pos = {e: i for i, e in enumerate(grid)}
        arr = {k: np.full(len(grid), np.nan) for k in ("o", "h", "l", "c", "v", "vwap")}
        for e, row in zip(ends, agg.itertuples()):
            i = pos[e]
            arr["o"][i], arr["h"][i], arr["l"][i], arr["c"][i], arr["v"][i] = row.o, row.h, row.l, row.c, row.v
            arr["vwap"][i] = row.cpv / row.cv if row.cv > 0 else np.nan
        out.append({"name": name, "contract": g["k"].iloc[0], "grid": grid, **arr,
                    "open": g["o"].iloc[0], "high": g["h"].max(), "low": g["l"].min(), "close": g["c"].iloc[-1]})
    return out


def build_rows(sessions: list[dict], analysis: set[str], window: tuple[int, int]) -> tuple[pd.DataFrame, Counter]:
    slots = np.arange(window[0], window[1] + 5, 5)
    n, S = len(sessions), len(slots)
    mats = {k: np.full((n, S), np.nan) for k in ("a30", "rv", "vol", "ret5")}
    raw = []
    counts = Counter()
    for i, s in enumerate(sessions):
        grid, c, h, l, v = s["grid"], s["c"], s["h"], s["l"], s["v"]
        ema = pd.Series(c).ewm(span=12, adjust=False, ignore_na=True).mean().to_numpy()
        hi_sofar, lo_sofar = np.fmax.accumulate(np.nan_to_num(h, nan=-np.inf)), np.fmin.accumulate(np.nan_to_num(l, nan=np.inf))
        idx = {int(e): j for j, e in enumerate(grid)}
        for k, t in enumerate(slots):
            j = idx.get(int(t))
            if j is None or j < LOOK:
                continue
            win = slice(j - LOOK + 1, j + 1)
            if np.isnan(c[j - LOOK:j + 1]).any() or np.isnan(v[win]).any():
                continue
            rets = np.diff(c[j - LOOK:j + 1])
            rv = float(np.sqrt(np.mean(rets[-6:] ** 2)))
            r30 = c[j + H30] - c[j] if j + H30 < len(c) else np.nan
            r60 = c[j + H60] - c[j] if j + H60 < len(c) else np.nan
            mats["a30"][i, k], mats["rv"][i, k], mats["vol"][i, k], mats["ret5"][i, k] = abs(r30), rv, v[j], abs(rets[-1])
            gains, losses = rets[rets > 0].sum(), -rets[rets < 0].sum()
            raw.append((i, k, t, c[j], rv, float(np.nanmax(h[win]) - np.nanmin(l[win])), v[j],
                        v[j - 2:j + 1].sum() / (v[j - 11:j - 2].sum() / 3) if v[j - 11:j - 2].sum() > 0 else np.nan,
                        c[j] - c[j - 6], ema[j] - ema[j - 3], (100 * gains / (gains + losses) - 50) if gains + losses > 0 else 0.0,
                        c[j] - s["vwap"][j], (c[j] - lo_sofar[j]) / (hi_sofar[j] - lo_sofar[j]) - .5 if hi_sofar[j] > lo_sofar[j] else 0.0,
                        rets[-1], r30, r60))
    cols = ["i", "k", "t", "close", "rv", "range60", "vol", "voltrend", "mom", "emaslope", "rsi", "vwapd", "rpos", "ret5", "r30", "r60"]
    R = pd.DataFrame(raw, columns=cols)
    rows = []
    trs = [np.nan] + [max(sessions[x]["high"], sessions[x - 1]["close"]) - min(sessions[x]["low"], sessions[x - 1]["close"])
                      for x in range(1, n)]
    for r in R.itertuples(index=False):
        i, k = int(r.i), int(r.k)
        s = sessions[i]
        if s["name"] not in analysis:
            continue
        if i < PRIOR + 1 or s["contract"] != sessions[i - 1]["contract"]:
            counts["no_history_or_roll"] += 1
            continue
        hist = slice(i - PRIOR, i)
        if np.sum(~np.isnan(mats["a30"][hist, k])) < 30:
            counts["thin_tod_history"] += 1
            continue
        scale = np.nanquantile(mats["a30"][hist, k], .9)
        rv_med, vol_med = np.nanmedian(mats["rv"][hist, k]), np.nanmedian(mats["vol"][hist, k])
        burst_q = np.nanquantile(mats["ret5"][hist, k], .9)
        atr = float(np.nanmean(trs[i - 14:i]))
        p = sessions[i - 1]
        if not (scale > 0 and rv_med > 0 and vol_med > 0 and atr > 0) or np.isnan(r.r30):
            counts["missing_scale_or_label"] += 1
            continue
        lvl = min(abs(r.close - x) for x in (p["open"], p["high"], p["low"], p["close"]))
        f = {"session": s["name"], "t": int(r.t), "hour": int(r.t // 60), "atr": atr, "scale": scale,
             "F1_RV_RATIO": r.rv / rv_med, "F2_RANGE60": r.range60 / atr, "F4_RVOL": r.vol / vol_med, "F5_VOL_TREND": r.voltrend,
             "F6_MOM30": r.mom / atr, "F7_EMA_SLOPE": r.emaslope / atr, "F8_RSI12": r.rsi, "F9_VWAP_DIST": r.vwapd / atr,
             "F10_LEVEL_DIST": lvl / atr, "F11_RANGE_POS": r.rpos, "r30": r.r30, "r60": r.r60, "m30": r.r30 / scale,
             "EV": int(abs(r.r30) >= scale), "UP": int(r.r30 > 0), "burst": int(abs(r.ret5) >= burst_q and r.ret5 != 0),
             "burst_sign": float(np.sign(r.ret5))}
        for a, src in (("A6", "F6_MOM30"), ("A7", "F7_EMA_SLOPE"), ("A8", "F8_RSI12"), ("A9", "F9_VWAP_DIST"), ("A11", "F11_RANGE_POS")):
            f[a] = abs(f[src])
        rows.append(f)
    return pd.DataFrame(rows), counts


# ------------------------------------------------------------------ tests
def _x(df: pd.DataFrame, col: str) -> np.ndarray:
    x = df[col].to_numpy(float)
    return np.log(x + (1e-2 if col == "F10_LEVEL_DIST" else 1e-4)) if col in LOGGED else x


def _design(dev, test, cols, hours):
    def mk(d):
        H = np.stack([(d["hour"].to_numpy() == h).astype(float) for h in hours], axis=1) if hours else np.zeros((len(d), 0))
        X = [H]
        for c in cols:
            X.append((_x(d, c) if isinstance(c, str) else _x(d, c[0]) * _x(d, c[1]))[:, None])
        return np.hstack(X)
    Xd, Xt = mk(dev), mk(test)
    mu, sd = Xd.mean(axis=0), Xd.std(axis=0)
    sd[sd == 0] = 1
    return (Xd - mu) / sd, (Xt - mu) / sd


def delta_ll(dev, test, target, base_cols, extra_cols):
    from sklearn.linear_model import LogisticRegression
    hours = sorted(dev["hour"].unique())
    out = []
    for cols in (base_cols, base_cols + extra_cols):
        Xd, Xt = _design(dev, test, cols, hours)
        m = LogisticRegression(C=1e6, max_iter=3000).fit(Xd, dev[target].to_numpy())
        p = np.clip(m.predict_proba(Xt)[:, 1], 1e-9, 1 - 1e-9)
        y = test[target].to_numpy()
        out.append(-(y * np.log(p) + (1 - y) * np.log(1 - p)))
    return out[0] - out[1], out[1]


def session_boot(sessions: np.ndarray, values: np.ndarray, rng) -> np.ndarray:
    keys, inv = np.unique(sessions, return_inverse=True)
    sums, cnt = np.bincount(inv, weights=values), np.bincount(inv)
    idx = rng.integers(0, len(keys), size=(BOOT, len(keys)))
    return sums[idx].sum(axis=1) / cnt[idx].sum(axis=1)


def holm(p):
    items, out, run = sorted(p.items(), key=lambda kv: kv[1]), {}, 0.0
    for rank, (k, v) in enumerate(items):
        run = max(run, min(1.0, (len(items) - rank) * v))
        out[k] = run
    return out


def split(rows: pd.DataFrame):
    ss = sorted(rows["session"].unique())
    cut = int(len(ss) * .6)
    dev_s, test_s = set(ss[:cut]), set(ss[cut + 1:])
    return rows[rows["session"].isin(dev_s)], rows[rows["session"].isin(test_s)]


def analyse_market(name: str, rows: pd.DataFrame, rng) -> tuple[dict, dict]:
    from scipy.stats import spearmanr
    from sklearn.metrics import roc_auc_score
    dev, test = split(rows)
    tests, desc = {}, {"n_rows": len(rows), "n_dev": len(dev), "n_test": len(test), "sessions_test": int(test["session"].nunique()),
                       "ev_base_rate": float(rows["EV"].mean()), "ev_by_hour": rows.groupby("hour")["EV"].mean().round(4).to_dict()}
    sess_t = test["session"].to_numpy()
    for f in UNSIGNED:
        d, _ = delta_ll(dev, test, "EV", ["F1_RV_RATIO"], [f])
        b = session_boot(sess_t, d, rng)
        auc_dev = roc_auc_score(dev["EV"], _x(dev, f))
        sgn = 1 if auc_dev >= .5 else -1
        dec = pd.qcut(rows[f].rank(method="first"), 10, labels=False)
        tests[f"{name}/MAG/{f}"] = {"stat_dll": float(d.mean()), "p": float((b <= 0).mean()),
                                    "auc_test": float(roc_auc_score(test["EV"], sgn * _x(test, f))), "auc_dev": float(auc_dev),
                                    "enrichment_by_decile": (rows.groupby(dec)["EV"].mean() / rows["EV"].mean()).round(3).tolist()}
    f1 = rows["F1_RV_RATIO"]
    desc["F1_baseline_enrichment_by_decile"] = (rows.groupby(pd.qcut(f1.rank(method="first"), 10, labels=False))["EV"].mean()
                                                / rows["EV"].mean()).round(3).tolist()
    desc["F1_auc_test"] = float(roc_auc_score(test["EV"], _x(test, "F1_RV_RATIO")))
    for f in SIGNED:
        d, _ = delta_ll(dev, test, "UP", [], [f])
        b = session_boot(sess_t, d, rng)
        rho_dev = spearmanr(dev[f], dev["m30"]).statistic
        sgn = 1 if rho_dev >= 0 else -1
        ev = test[test["EV"] == 1]
        tests[f"{name}/DIR/{f}"] = {"stat_dll": float(d.mean()), "p": float((b <= 0).mean()), "rho_dev": float(rho_dev),
                                    "rho_test": float(spearmanr(test[f], test["m30"]).statistic),
                                    "hit_rate_test": float(((sgn * test[f] > 0) == (test["r30"] > 0)).mean()),
                                    "hit_rate_in_events_test": float(((sgn * ev[f] > 0) == (ev["r30"] > 0)).mean()) if len(ev) else None}
    for target, a, bcol in PAIRS:
        base = ["F1_RV_RATIO"] if target == "EV" else []
        d, _ = delta_ll(dev, test, target, base + [a, bcol], [(a, bcol)])
        bt = session_boot(sess_t, d, rng)
        tests[f"{name}/PAIR/{a}x{bcol}"] = {"target": target, "stat_dll": float(d.mean()), "p": float((bt <= 0).mean())}
    bu = test[test["burst"] == 1]
    vals = (bu["burst_sign"] * bu["m30"]).to_numpy()
    bb = session_boot(bu["session"].to_numpy(), vals, rng)
    tests[f"{name}/BURST"] = {"n": len(bu), "stat_mean_m30_in_burst_direction": float(vals.mean()), "p": float((bb <= 0).mean()),
                              "share_of_test_events_preceded_by_burst": float(test.loc[test["EV"] == 1, "burst"].mean())}
    # detection: baseline + best development magnitude feature, top decile of development probabilities
    from sklearn.linear_model import LogisticRegression
    hours = sorted(dev["hour"].unique())
    best = max(UNSIGNED, key=lambda f: roc_auc_score(dev["EV"], _x(dev, f)) if roc_auc_score(dev["EV"], _x(dev, f)) >= .5
               else 1 - roc_auc_score(dev["EV"], _x(dev, f)))
    Xd, Xt = _design(dev, test, ["F1_RV_RATIO", best], hours)
    m = LogisticRegression(C=1e6, max_iter=3000).fit(Xd, dev["EV"])
    thr = np.quantile(m.predict_proba(Xd)[:, 1], .9)
    flag = m.predict_proba(Xt)[:, 1] >= thr
    ev = test["EV"].to_numpy() == 1
    desc["detection_test"] = {"feature": best, "recall": float(flag[ev].mean()), "precision": float(ev[flag].mean()) if flag.any() else None,
                              "base_rate_test": float(ev.mean()), "false_alarms_per_session": float((flag & ~ev).sum() / test["session"].nunique()),
                              "events_per_session": float(ev.sum() / test["session"].nunique())}
    return tests, desc


def verify(frames: dict, rows_by_market: dict, rng) -> list[str]:
    bad = []
    for name, rows in rows_by_market.items():
        fr = frames[name]
        et = pd.to_datetime(fr["window_start"], utc=True).dt.tz_convert("America/New_York")
        sess = fr["session_end_date"].astype(str).str[:10].to_numpy()
        day0 = pd.to_datetime(pd.Series(sess))
        m = ((et.dt.tz_localize(None).dt.normalize() - day0).dt.days * 1440 + et.dt.hour * 60 + et.dt.minute + 1).to_numpy()
        close = fr["close"].to_numpy(float)
        tpv = ((fr["high"] + fr["low"] + fr["close"]) / 3 * fr["volume"]).to_numpy(float)
        vol = fr["volume"].to_numpy(float)
        key = {(sess[i], int(m[i])): i for i in range(len(m))}
        order = pd.DataFrame({"s": sess, "m": m, "tpv": tpv, "v": vol})
        sample = rows.sample(min(1000, len(rows)), random_state=SEED)
        for r in sample.itertuples():
            i0, i30, i30b = key.get((r.session, r.t)), key.get((r.session, r.t + 30)), key.get((r.session, r.t - 30))
            if i0 is None or i30 is None or i30b is None:
                bad.append(f"{name} {r.session} {r.t}: bar missing in independent path")
                continue
            if abs((close[i30] - close[i0]) - r.r30) > 1e-6 or abs((close[i0] - close[i30b]) / r.atr - r.F6_MOM30) > 1e-9:
                bad.append(f"{name} {r.session} {r.t}: r30 or F6 differs")
            g = order[(order["s"] == r.session) & (order["m"] <= r.t)]
            vw = g["tpv"].sum() / g["v"].sum()
            if abs((close[i0] - vw) / r.atr - r.F9_VWAP_DIST) > 1e-6:
                bad.append(f"{name} {r.session} {r.t}: F9 differs")
    return bad


# ------------------------------------------------------------------ data and steps
def load_nq():
    spec = importlib.util.spec_from_file_location("fomcc_runner", ROOT / "scripts/research/mnq_fomcc.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    fspec, _ = mod.F.load_spec(mod.F.SPEC)
    frame, frame_sha, evaluation, _ = mod._bars(fspec)
    return frame[["window_start", "open", "high", "low", "close", "volume", "session_end_date", "selected_contract"]], set(evaluation), frame_sha


def load_gc():
    from src.backtest.gold import registry_events as events
    adm = events.require("dataset_admission", "GOLD-GC-HIST-ADMISSION-v1-history")["payload"]
    snap = ROOT / adm["snapshot"]
    if sha(snap) != adm["snapshot_sha256"]:
        raise SystemExit("refused: GC snapshot differs from its admission")
    df = pd.read_csv(snap)
    frame = pd.DataFrame({"window_start": pd.to_datetime(df["ts_ns"], utc=True), "open": df["open"], "high": df["high"], "low": df["low"],
                          "close": df["close"], "volume": df["volume"], "session_end_date": df["session"], "selected_contract": df["contract"]})
    analysis = {s for s in df["session"].unique() if "2019-01-02" <= s <= "2024-10-31"}
    return frame, analysis, adm["snapshot_sha256"]


def _registered():
    return [r for r in read_registry() if r.get("event_type") == "experiment_registration" and r.get("strategy_id") == ID]


def register() -> int:
    if _registered():
        raise SystemExit("refused: already registered")
    s = sha(SPEC)
    ok = register_experiment(
        hypothesis="Discovery: causal indicator features (volatility, volume, momentum, VWAP, prior-session levels, range position) "
                   "predict 30-minute explosive moves or their direction on NQ and GC beyond time of day and recent volatility; "
                   "pre-specified pairs and a burst-continuation check. Tests no trading rule.",
        strategy_id=ID, spec_sha256=s, parameters={"kind": "discovery_signal_screen", "plan_sha256": s, "holm_family": 36, "bootstrap": BOOT},
        instrument="NQ (regular hours); GC", timeframe="5m from 1m",
        partition="consumed: NQ 2019-06-04..2022-10-21 (Candidate B window); GC validation 2019-01-02..2024-10-31",
        status="REGISTERED_BEFORE_BARS", timestamp=datetime.now(timezone.utc).isoformat(), source=str(SPEC.relative_to(ROOT)))
    print("registered" if ok else "not appended")
    return 0


def run() -> int:
    if not _registered():
        raise SystemExit("refused: register before reading bars")
    target = OUT / "RESULT.json"
    if target.exists():
        raise SystemExit("refused: RESULT.json exists; the screen runs once")
    rng = np.random.default_rng(SEED)
    results, frames, rows_by, prov, counts = {}, {}, {}, {}, {}
    for name, loader in (("NQ", load_nq), ("GC", load_gc)):
        frame, analysis, digest = loader()
        sessions = sessions_from_frame(frame)
        rows, cnt = build_rows(sessions, analysis, WINDOWS[name])
        tests, desc = analyse_market(name, rows, rng)
        results[name], prov[name], counts[name] = {"tests": tests, "descriptive": desc}, digest, dict(cnt)
        frames[name], rows_by[name] = frame, rows
    bad = verify(frames, rows_by, rng)
    pvals = {k: v["p"] for r in results.values() for k, v in r["tests"].items()}
    adj = holm(pvals)
    for r in results.values():
        for k, v in r["tests"].items():
            v["p_holm"] = adj[k]
    passing = [k for k, p in adj.items() if p < .05]
    raw_only = [k for k, p in pvals.items() if p < .05 and adj[k] >= .05]
    econ = {}
    for k in passing:
        if "/DIR/" in k:
            name, _, f = k.split("/")
            dev, test = split(rows_by[name])
            sgn = 1 if results[name]["tests"][k]["rho_dev"] >= 0 else -1
            gross = (np.sign(sgn * test[f]) * test["r30"]).mean()
            econ[k] = {"gross_points_per_trade": float(gross), "cost_points": COST_POINTS[name], "net_points": float(gross - COST_POINTS[name])}
    doc = {"id": ID, "stage": "DISCOVERY; consumed windows; validates nothing", "spec_sha256": sha(SPEC), "data_sha256": prov,
           "counts": counts, "results": results, "holm_m": len(pvals), "passing_holm": passing, "raw_only": raw_only,
           "economics": econ or "not attempted: no direction test passed Holm", "verification_mismatches": bad[:20], "n_mismatches": len(bad),
           "written_at": datetime.now(timezone.utc).isoformat()}
    OUT.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(doc, indent=1, default=lambda x: x.item() if hasattr(x, "item") else str(x)) + "\n")
    print("passing Holm:", passing, "| raw only:", raw_only, "| mismatches:", len(bad))
    for name, r in results.items():
        d = r["descriptive"]
        print(name, {k: d[k] for k in ("n_rows", "n_test", "sessions_test", "ev_base_rate", "F1_auc_test")}, "F1 enrich:", d["F1_baseline_enrichment_by_decile"])
        print("  detection:", d["detection_test"])
        for k, v in r["tests"].items():
            extra = {x: (round(v[x], 4) if isinstance(v[x], float) else v[x]) for x in v if x in ("auc_test", "rho_test", "hit_rate_test", "hit_rate_in_events_test", "n", "share_of_test_events_preceded_by_burst", "stat_mean_m30_in_burst_direction")}
            print(f"  {k:<34} dLL={v.get('stat_dll', float('nan')):+.5f} p={v['p']:.4f} holm={v['p_holm']:.3f} {extra}")
    print("sha256", sha(target))
    return 1 if bad else 0


def record() -> int:
    path = OUT / "RESULT.json"
    doc = json.loads(path.read_text())
    name = f"{ID}-RESULT-1"
    event = {"event_id": hashlib.sha256(name.encode()).hexdigest(), "event_type": "research_decision", "name": name,
             "instrument": "NQ (regular hours); GC", "recorded_at": datetime.now(timezone.utc).isoformat(),
             "payload": {"spec_sha256": doc["spec_sha256"], "file": str(path.relative_to(ROOT)), "file_sha256": sha(path),
                         "passing_holm": doc["passing_holm"], "raw_only": doc["raw_only"], "stage": doc["stage"]},
             "source": str(Path(__file__).relative_to(ROOT)), "broker_execution_enabled": False}
    print("appended" if append_event(event) else "already present", name)
    return 0


if __name__ == "__main__":
    steps = {"register": register, "run": run, "record": record}
    step = sys.argv[1] if len(sys.argv) > 1 else ""
    if step not in steps:
        raise SystemExit("usage: " + "|".join(steps))
    raise SystemExit(steps[step]())
