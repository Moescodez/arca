#!/usr/bin/env python3
"""ARCA-R002 experiment 4, ARCA-GOLD-LBMA-PM-FADE-v1 (spec docs/research/gold_r002/SPEC_E4_LBMA_PM_v1.json, frozen and
registered before any bar was read). Runs once.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/gold_r002_lbma_fade.py
"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, time, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.data_acquisition import protected  # noqa: E402
from src.research.experiment_registry import append_event, read_registry  # noqa: E402

SID = "ARCA-GOLD-LBMA-PM-FADE-v1"
SPEC = ROOT / "docs/research/gold_r002/SPEC_E4_LBMA_PM_v1.json"
OUT = ROOT / "reports/research/gold_r002"
NY, LDN = ZoneInfo("America/New_York"), ZoneInfo("Europe/London")
G0 = 120  # grid starts 02:00 ET; index i = bar starting at 02:00 + i minutes
GN = 12 * 60 + 1
TICK, PV, SEED, BOOT = 0.1, 10.0, 20261116, 2000
COSTS = {"base": (1.92, 1), "stress": (2.50, 2)}


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def grids(df: pd.DataFrame, sessions: set[str]):
    et = pd.to_datetime(df["ts_ns"], utc=True).dt.tz_convert(NY)
    d = df.assign(day=et.dt.strftime("%Y-%m-%d"), mm=et.dt.hour * 60 + et.dt.minute)
    d = d[(d["day"] == d["session"].astype(str)) & d["session"].astype(str).isin(sessions) & (d["mm"] >= G0) & (d["mm"] < G0 + GN)]
    names = sorted(d["session"].astype(str).unique())
    pos = {s: i for i, s in enumerate(names)}
    O, C = np.full((len(names), GN), np.nan), np.full((len(names), GN), np.nan)
    r, c = d["session"].astype(str).map(pos).to_numpy(), (d["mm"] - G0).to_numpy()
    O[r, c], C[r, c] = d["open"].to_numpy(float), d["close"].to_numpy(float)
    fix = np.array([int((datetime.combine(datetime.fromisoformat(s).date(), time(15, 0), LDN).astimezone(NY).hour * 60
                         + datetime.combine(datetime.fromisoformat(s).date(), time(15, 0), LDN).astimezone(NY).minute) - G0)
                    for s in names])
    return names, O, C, fix


def fade(O, C, Cff, at, slip):
    """Vectorised fade at grid minute index `at` (one per session). Returns pre, post, gross points, valid mask."""
    n = np.arange(len(at))
    p_pre, p_fix = C[n, at - 31], C[n, at - 1]
    entry_open = O[n, at]
    exit_close = Cff[n, np.minimum(at + 29, GN - 1)]
    pre, post = p_fix - p_pre, exit_close - p_fix
    d = -np.sign(pre)
    valid = ~np.isnan(p_pre) & ~np.isnan(p_fix) & ~np.isnan(entry_open) & ~np.isnan(exit_close) & (d != 0)
    pts = d * ((exit_close - slip * TICK * d) - (entry_open + slip * TICK * d))
    return pre, post, pts, valid, d, exit_close - entry_open


def study(names, O, C, fix, label):
    Cff = pd.DataFrame(C).ffill(axis=1).to_numpy()
    rng = np.random.default_rng(SEED)
    out: dict = {"sessions": len(names)}
    pre, post, _, valid, d, raw = fade(O, C, Cff, fix, 0)
    x, y = pre[valid], post[valid]
    beta = float(np.polyfit(x, y, 1)[0])
    idx = rng.integers(0, len(x), size=(BOOT, len(x)))
    xb, yb = x[idx], y[idx]
    bb = ((xb - xb.mean(1, keepdims=True)) * (yb - yb.mean(1, keepdims=True))).sum(1) / ((xb - xb.mean(1, keepdims=True)) ** 2).sum(1)
    out["primary"] = {"n": int(valid.sum()), "beta_post_on_pre": beta, "p_one_sided": float((bb >= 0).mean()),
                      "corr": float(np.corrcoef(x, y)[0, 1])}
    med = pd.Series(np.abs(pre)).rolling(60, min_periods=30).median().shift(1).to_numpy()
    for cname, (fee, slip) in COSTS.items():
        _, _, pts, v, _, _ = fade(O, C, Cff, fix, slip)
        usd = pts[v] * PV - fee
        bt = rng.integers(0, len(usd), size=(BOOT, len(usd)))
        out[cname] = {"trades": int(v.sum()), "mean_usd": float(usd.mean()), "mean_points": float(pts[v].mean()),
                      "ci95_usd": [float(np.quantile(usd[bt].mean(1), .025)), float(np.quantile(usd[bt].mean(1), .975))],
                      "win_rate": float((usd > 0).mean()), "total_usd": float(usd.sum()),
                      "mean_r_proxy": float(np.nanmean(pts[v] / med[v]))}
    fee, slip = COSTS["stress"]
    _, _, pts_rule, v_rule, _, _ = fade(O, C, Cff, fix, slip)
    rule_mean = float((pts_rule[v_rule] * PV - fee).mean())
    lo, hi = 3 * 60 - G0 + 31, 13 * 60 - G0
    reps = np.empty(BOOT)
    for b in range(BOOT):
        at = rng.integers(lo, hi + 1, size=len(names))
        clash = np.abs(at - fix) <= 30
        at[clash] = np.where(at[clash] + 61 <= hi, at[clash] + 61, at[clash] - 61)
        _, _, pts_r, v_r, _, _ = fade(O, C, Cff, at, slip)
        reps[b] = (pts_r[v_r] * PV - fee).mean()
    out["random_clock_benchmark"] = {"mean_usd": float(reps.mean()), "p": float((reps >= rule_mean).mean())}
    long_pts = raw[valid] - 2 * slip * TICK
    out["always_long_stress_mean_usd"] = float((long_pts * PV - fee).mean())
    out["always_short_stress_mean_usd"] = float(((-raw[valid] - 2 * slip * TICK) * PV - fee).mean())
    out["continuation_stress_mean_usd"] = float(((-pts_rule[v_rule] - 4 * slip * TICK) * PV - fee).mean())
    years = np.array([s[:4] for s in names])
    usd_s = np.full(len(names), np.nan)
    usd_s[v_rule] = pts_rule[v_rule] * PV - fee
    out["by_year_stress_mean_usd"] = pd.Series(usd_s).groupby(years).agg(["count", "mean"]).round(2).to_dict()
    out["fix_minutes_et"] = pd.Series(fix + G0).map(lambda m: f"{m // 60:02d}:{m % 60:02d}").value_counts().to_dict()
    s = out["stress"]
    out["passes"] = bool(beta < 0 and out["primary"]["p_one_sided"] < .05 and s["mean_usd"] > 0 and s["ci95_usd"][0] > 0
                         and out["random_clock_benchmark"]["p"] < .05 and s["trades"] >= 500)
    print(label, json.dumps({k: out[k] for k in ("sessions", "primary", "base", "stress", "random_clock_benchmark", "passes")}, default=str))
    return out


def main() -> int:
    if not [r for r in read_registry() if r.get("event_type") == "experiment_registration" and r.get("strategy_id") == SID]:
        raise SystemExit("refused: register before reading bars")
    target = OUT / "E4_RESULT.json"
    if target.exists():
        raise SystemExit("refused: E4 has run; it runs once")
    from src.backtest.gold import registry_events as events
    adm = events.require("dataset_admission", "GOLD-GC-HIST-ADMISSION-v1-history")["payload"]
    snap = ROOT / adm["snapshot"]
    if sha(snap) != adm["snapshot_sha256"]:
        raise SystemExit("refused: GC snapshot differs from its admission")
    protected.assert_permitted("GC", datetime(2019, 1, 2).date(), datetime(2024, 10, 31).date())
    gc = pd.read_csv(snap)
    gc_sessions = {s for s in gc["session"].astype(str).unique() if "2019-01-02" <= s <= "2024-10-31"}
    primary = study(*grids(gc, gc_sessions), "GC")
    del gc
    sys.path.insert(0, str(ROOT / "scripts/gold"))
    import run_gold_sessions as batch
    madm, _, evaluation, _ = batch.load()
    mgc = pd.read_csv(ROOT / madm["snapshot"])
    secondary = study(*grids(mgc, set(evaluation)), "MGC2025")
    doc = {"id": SID, "spec_sha256": sha(SPEC), "data": {"gc_sha256": adm["snapshot_sha256"], "mgc_sha256": madm["snapshot_sha256"]},
           "gc_2019_2024": primary, "mgc_2025_secondary": secondary,
           "verdict": "FURTHER_TESTING_JUSTIFIED (development only)" if primary["passes"] else "NO_SUPPORTED_EDGE",
           "written_at": datetime.now(timezone.utc).isoformat()}
    OUT.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(doc, indent=1, default=lambda x: x.item() if hasattr(x, "item") else str(x)) + "\n")
    ev = f"{SID}-RESULT-1"
    append_event({"event_id": hashlib.sha256(ev.encode()).hexdigest(), "event_type": "research_decision", "name": ev, "instrument": "GC/MGC",
                  "recorded_at": datetime.now(timezone.utc).isoformat(),
                  "payload": {"spec_sha256": doc["spec_sha256"], "file": str(target.relative_to(ROOT)), "file_sha256": sha(target),
                              "verdict": doc["verdict"], "campaign": "ARCA-R002"},
                  "source": str(Path(__file__).relative_to(ROOT)), "broker_execution_enabled": False})
    print("verdict", doc["verdict"], "sha256", sha(target))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
