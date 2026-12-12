"""ARCA-NQ-REGIME-CONTINUATION-v1 (discovery): does NQ's intraday follow-through depend on the volatility regime?

Spec: docs/research/nq_regime_continuation/SPEC_v1.json. Tests no trading rule; the window is consumed.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/nq_regime_continuation.py register   # once, before any bar
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/nq_regime_continuation.py run        # once
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/nq_regime_continuation.py record     # registry decision, once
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

SPEC = ROOT / "docs/research/nq_regime_continuation/SPEC_v1.json"
OUT = ROOT / "reports/research/nq_regime_continuation_v1"
ID = "ARCA-NQ-REGIME-CONTINUATION-v1"
OPEN_START = 570                                         # the 09:30-09:31 bar (start minute, ET)
CHECKPOINTS = {"10:00": 600, "11:00": 660, "13:00": 780}  # bar-end minutes, ET
CLOSE_END = 955                                          # the bar ending 15:55
HORIZONS = ("60m", "close")
REGIMES = ("QUIET", "NORMAL", "VOLATILE")
REPS, BOOT, SEED = 2000, 5000, 20261113
MIN_PRIOR, MAX_PRIOR = 60, 250
COST_USD, POINT_USD = 2.22, 2.0


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ------------------------------------------------------------------ core (pure functions; tested on synthetic bars)
def session_table(frame: pd.DataFrame, early_close: set[str]) -> pd.DataFrame:
    """One row per session: open, high, low, and closes at every bar-end minute the study needs."""
    ws = pd.to_datetime(frame["window_start"], utc=True).dt.tz_convert("America/New_York")
    f = pd.DataFrame({"session": frame["session_end_date"].astype(str).str[:10], "start": ws.dt.hour * 60 + ws.dt.minute,
                      "open": frame["open"].astype(float), "high": frame["high"].astype(float),
                      "low": frame["low"].astype(float), "close": frame["close"].astype(float)})
    f = f[~f["session"].isin(early_close)]
    f["end"] = f["start"] + 1
    t = f.groupby("session").agg(high=("high", "max"), low=("low", "min"))
    t["open"] = f[f["start"] == OPEN_START].groupby("session")["open"].first()
    needed = sorted(set(CHECKPOINTS.values()) | {m + 60 for m in CHECKPOINTS.values()} | {CLOSE_END})
    closes = f[f["end"].isin(needed)].pivot_table(index="session", columns="end", values="close", aggfunc="first")
    for m in needed:
        t[f"c{m}"] = closes[m] if m in closes.columns else np.nan
    return t.sort_index()


def assign_regimes(t: pd.DataFrame) -> pd.DataFrame:
    """Causal HAR forecast of the log range and its percentile among prior forecasts. Uses prior sessions only."""
    t = t.copy()
    r = np.log(t["high"].to_numpy() / t["low"].to_numpy())
    n = len(r)
    fc = np.full(n, np.nan)
    for i in range(22, n):
        fc[i] = (r[i - 1] + r[i - 5:i].mean() + r[i - 22:i].mean()) / 3
    pct = np.full(n, np.nan)
    for i in range(n):
        prior = fc[max(0, i - MAX_PRIOR):i]
        prior = prior[~np.isnan(prior)]
        if np.isnan(fc[i]) or len(prior) < MIN_PRIOR:
            continue
        pct[i] = ((prior < fc[i]).sum() + .5 * (prior == fc[i]).sum()) / len(prior)
    t["forecast"], t["percentile"] = fc, pct
    t["regime"] = np.where(np.isnan(pct), None, np.where(pct <= 1 / 3, "QUIET", np.where(pct > 2 / 3, "VOLATILE", "NORMAL")))
    return t


def cell_rows(t: pd.DataFrame, regime: str, checkpoint: str, horizon: str) -> pd.DataFrame:
    cp = CHECKPOINTS[checkpoint]
    hcol = f"c{cp + 60}" if horizon == "60m" else f"c{CLOSE_END}"
    d = t[(t["regime"] == regime)].copy()
    d["s"] = np.sign(d[f"c{cp}"] - d["open"])
    d["unit"] = .25 * d["forecast"] * d["open"]
    d["move"] = (d[hcol] - d[f"c{cp}"]) / d["unit"]
    d = d[d["s"].notna() & (d["s"] != 0) & d["move"].notna()]
    d["y"] = d["s"] * d["move"]
    return d


def permutation_means(s: np.ndarray, move: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    perm = rng.permuted(np.tile(s, (REPS, 1)), axis=1)
    return (perm * move).mean(axis=1)


def holm(pvals: dict[str, float]) -> dict[str, float]:
    items = sorted(pvals.items(), key=lambda kv: kv[1])
    m, running, out = len(items), 0.0, {}
    for rank, (key, p) in enumerate(items):
        running = max(running, min(1.0, (m - rank) * p))
        out[key] = running
    return out


def analyse(t: pd.DataFrame) -> dict:
    rng = np.random.default_rng(SEED)
    boot_rng = np.random.default_rng(SEED)
    cells, pvals, nulls = {}, {}, {}
    for cp in CHECKPOINTS:
        for h in HORIZONS:
            for reg in REGIMES:
                d = cell_rows(t, reg, cp, h)
                y = d["y"].to_numpy()
                b = boot_rng.integers(0, len(y), size=(BOOT, len(y)))
                key = f"{reg}/{cp}/{h}"
                cells[key] = {"n": int(len(y)), "mean_r": float(y.mean()), "sd_r": float(y.std(ddof=1)),
                              "share_positive": float((y > 0).mean()), "share_up_moves": float((d["s"] > 0).mean()),
                              "ci90": [float(np.quantile(y[b].mean(axis=1), .05)), float(np.quantile(y[b].mean(axis=1), .95))],
                              "cost_reference_r": float((COST_USD / (d["unit"] * POINT_USD)).mean())}
                nulls[key] = permutation_means(d["s"].to_numpy(), d["move"].to_numpy(), rng)
                cells[key]["null_mean_r"] = float(nulls[key].mean())
            v, q = f"VOLATILE/{cp}/{h}", f"QUIET/{cp}/{h}"
            ov, oq = cells[v]["mean_r"], cells[q]["mean_r"]
            pvals[f"H_VOL/{cp}/{h}"] = float((1 + (nulls[v] >= ov).sum()) / (REPS + 1))
            pvals[f"H_QUIET/{cp}/{h}"] = float((1 + (nulls[q] <= oq).sum()) / (REPS + 1))
            pvals[f"H_DIFF/{cp}/{h}"] = float((1 + ((nulls[v] - nulls[q]) >= ov - oq).sum()) / (REPS + 1))
    adj = holm(pvals)
    tests = {k: {"p": p, "p_holm": adj[k]} for k, p in pvals.items()}
    lead = [k for k, x in tests.items() if not k.startswith("H_DIFF") and x["p_holm"] < .05
            and abs(cells[("VOLATILE/" if k.startswith("H_VOL") else "QUIET/") + k.split("/", 1)[1]]["mean_r"]) >= .15]
    dep = [k for k, x in tests.items() if k.startswith("H_DIFF") and x["p_holm"] < .05]
    label = "TRADEABLE_LEAD" if lead else "REGIME_DEPENDENCE_ONLY" if dep else "NO_REGIME_DEPENDENCE"
    detail = {}
    for k in lead + dep:
        _, cp, h = k.split("/")
        for reg in (("VOLATILE",) if k.startswith("H_VOL") else ("QUIET",) if k.startswith("H_QUIET") else ("VOLATILE", "QUIET")):
            d = cell_rows(t, reg, cp, h)
            yr = d.groupby(d.index.str[:4])["y"].agg(["count", "mean"])
            detail[f"{reg}/{cp}/{h}"] = {"by_year": {y: {"n": int(r["count"]), "mean_r": float(r["mean"])} for y, r in yr.iterrows()},
                                         "mean_r_without_2020": float(d[~d.index.str.startswith("2020")]["y"].mean())}
    return {"cells": cells, "tests": tests, "label": label, "passing": {"lead": lead, "regime_dependence": dep}, "detail": detail}


def verify_cells(frame: pd.DataFrame, early_close: set[str], t: pd.DataFrame, cells: dict) -> list[str]:
    """Independent path: per-session dictionaries built row by row from the raw bars, then the same arithmetic."""
    ws = pd.to_datetime(frame["window_start"], utc=True).dt.tz_convert("America/New_York")
    start = (ws.dt.hour * 60 + ws.dt.minute).to_numpy()
    sess = frame["session_end_date"].astype(str).str[:10].to_numpy()
    o, c = frame["open"].to_numpy(float), frame["close"].to_numpy(float)
    opens, closes = {}, {}
    for i in range(len(start)):
        if sess[i] in early_close:
            continue
        if start[i] == OPEN_START:
            opens[sess[i]] = o[i]
        closes[(sess[i], int(start[i]) + 1)] = c[i]
    bad = []
    for key, cell in cells.items():
        reg, cp, h = key.split("/")
        m = CHECKPOINTS[cp]
        hm = m + 60 if h == "60m" else CLOSE_END
        ys = []
        for s, row in t[t["regime"] == reg].iterrows():
            if s not in opens or (s, m) not in closes or (s, hm) not in closes:
                continue
            sign = np.sign(closes[(s, m)] - opens[s])
            if sign == 0:
                continue
            ys.append(sign * (closes[(s, hm)] - closes[(s, m)]) / (.25 * row["forecast"] * opens[s]))
        if len(ys) != cell["n"] or abs(float(np.mean(ys)) - cell["mean_r"]) > 1e-9:
            bad.append(f"{key}: independent {len(ys)} / {np.mean(ys) if ys else None}, main {cell['n']} / {cell['mean_r']}")
    return bad


# ------------------------------------------------------------------ steps
def _registered() -> list[dict]:
    return [r for r in read_registry() if r.get("event_type") == "experiment_registration" and r.get("strategy_id") == ID]


def register() -> int:
    if _registered():
        raise SystemExit("refused: already registered")
    spec_sha = sha(SPEC)
    ok = register_experiment(
        hypothesis="Discovery: NQ intraday follow-through after 10:00, 11:00 and 13:00 continues on volatile days and reverts on "
                   "quiet days (causal HAR range terciles), measured against sign-permutation nulls. Tests no trading rule.",
        strategy_id=ID, spec_sha256=spec_sha,
        parameters={"kind": "discovery_descriptive", "plan_sha256": spec_sha, "holm_family": 18, "replications": REPS},
        instrument="MNQ (NQ bars)", timeframe="1m",
        partition="development_reused_window_2019-06-04_2022-10-21 (consumed: Candidate B's independent window)",
        status="REGISTERED_BEFORE_BARS", timestamp=datetime.now(timezone.utc).isoformat(), source=str(SPEC.relative_to(ROOT)))
    print("registered" if ok else "not appended")
    return 0


def _load():
    spec = importlib.util.spec_from_file_location("fomcc_runner", ROOT / "scripts/research/mnq_fomcc.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    fspec, _ = mod.F.load_spec(mod.F.SPEC)
    return mod._bars(fspec)                                     # re-verifies the canonical sha256


def run() -> int:
    if not _registered():
        raise SystemExit("refused: register before reading bars")
    target = OUT / "RESULT.json"
    if target.exists():
        raise SystemExit("refused: RESULT.json exists; the study runs once")
    frame, frame_sha, evaluation, calendar = _load()
    early = {d.isoformat() for d in getattr(calendar, "early_close", {})}
    t = assign_regimes(session_table(frame, early))
    ev = t[t.index.isin(evaluation)]
    counts = {"evaluation_sessions": len(evaluation), "early_close_excluded": len(set(evaluation) & early),
              "without_regime_history": int(ev["regime"].isna().sum()),
              "by_regime": {r: int((ev["regime"] == r).sum()) for r in REGIMES}}
    res = analyse(ev)
    bad = verify_cells(frame, early, ev, res["cells"])
    doc = {"id": ID, "stage": "DISCOVERY; consumed window; validates nothing", "spec_sha256": sha(SPEC),
           "canonical_bars_sha256": frame_sha, "counts": counts, **res, "verification_mismatches": bad,
           "written_at": datetime.now(timezone.utc).isoformat()}
    OUT.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(doc, indent=1) + "\n")
    print(json.dumps(counts), "| label:", res["label"], "| verification mismatches:", bad)
    for cp in CHECKPOINTS:
        for h in HORIZONS:
            row = "  ".join(f"{r[:3]} n={res['cells'][f'{r}/{cp}/{h}']['n']} {res['cells'][f'{r}/{cp}/{h}']['mean_r']:+.3f}R"
                            f" [{res['cells'][f'{r}/{cp}/{h}']['ci90'][0]:+.2f},{res['cells'][f'{r}/{cp}/{h}']['ci90'][1]:+.2f}]"
                            for r in REGIMES)
            tv, tq, td = (res["tests"][f"{k}/{cp}/{h}"] for k in ("H_VOL", "H_QUIET", "H_DIFF"))
            print(f"{cp} {h:>5} | {row} | p VOL {tv['p']:.3f}/{tv['p_holm']:.3f} QUIET {tq['p']:.3f}/{tq['p_holm']:.3f} "
                  f"DIFF {td['p']:.3f}/{td['p_holm']:.3f} | cost {res['cells'][f'VOLATILE/{cp}/{h}']['cost_reference_r']:.3f}R")
    print("detail:", json.dumps(res["detail"]))
    print("sha256", sha(target))
    return 1 if bad else 0


def record() -> int:
    path = OUT / "RESULT.json"
    doc = json.loads(path.read_text())
    name = f"{ID}-RESULT-1"
    event = {"event_id": hashlib.sha256(name.encode()).hexdigest(), "event_type": "research_decision", "name": name,
             "instrument": "MNQ (NQ bars)", "recorded_at": datetime.now(timezone.utc).isoformat(),
             "payload": {"spec_sha256": doc["spec_sha256"], "file": str(path.relative_to(ROOT)), "file_sha256": sha(path),
                         "label": doc["label"], "passing": doc["passing"], "counts": doc["counts"],
                         "stage": "DISCOVERY on a consumed window; validates nothing"},
             "source": str(Path(__file__).relative_to(ROOT)), "broker_execution_enabled": False}
    print("appended" if append_event(event) else "already present", name)
    return 0


if __name__ == "__main__":
    steps = {"register": register, "run": run, "record": record}
    step = sys.argv[1] if len(sys.argv) > 1 else ""
    if step not in steps:
        raise SystemExit("usage: " + "|".join(steps))
    raise SystemExit(steps[step]())
