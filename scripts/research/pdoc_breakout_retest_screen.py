"""ARCA-PDOC-BRT-SCREEN-v1: previous-day open/close breakout, retest and failure, against causal random entries.

Spec: docs/research/pdoc_breakout_retest/SPEC_v1.json. Discovery; tests no frozen trading rule; the window is consumed.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/pdoc_breakout_retest_screen.py register   # once, before any bar
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/pdoc_breakout_retest_screen.py run        # once
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/pdoc_breakout_retest_screen.py record     # registry decision, once
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import math
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.research.experiment_registry import append_event, read_registry, register_experiment  # noqa: E402

SPEC = ROOT / "docs/research/pdoc_breakout_retest/SPEC_v1.json"
OUT = ROOT / "reports/research/pdoc_breakout_retest_v1"
ID = "ARCA-PDOC-BRT-SCREEN-v1"
K, RT, TICK = .05, .05, .25
FIRST_END, CUTOFF, FLAT_END = 575, 900, 955
RETEST_BARS, CONFIRM_BARS, FAIL_BARS = 12, 6, 12
ATR_N = 14
ENTRIES = ("E1_BREAKOUT", "E2_RETEST", "E3_FAILED")
H_MIN = {"30m": 30, "60m": 60}
KEYS = ("30m", "60m", "close")
TESTED = ("60m", "close")
REPS_B, REPS_CTRL, BOOT = 1000, 20, 10_000
SEED_A, SEED_B, SEED_C = 20261113, 20261114, 20261115
MODELS = ("A_STRUCTURAL", "B_ATR", "C_WIDE", "D_NO_PRICE_STOP", "E_TRAILING")
BUDGET, TICK_USD, FEE, SLIP_TICKS, STRESS_TICKS, RESERVE = 1000.0, .5, 1.22, 1, 2, 2


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ------------------------------------------------------------------ sessions, levels, events (pure; tested on synthetic bars)
class Session:
    def __init__(self, name, start, o, h, l, c, contract):
        self.name, self.contract = name, contract
        self.start, self.o, self.h, self.l, self.c = start, o, h, l, c          # one-minute arrays, sorted by start minute
        self.open, self.close = o[0], c[-1]
        self.high, self.low = h.max(), l.min()
        self.by_end = {int(m) + 1: i for i, m in enumerate(start)}             # bar-end minute -> index
        b = (start - 570) // 5
        self.bars5 = []                                                        # (end, o, h, l, c, last one-minute index)
        for k in np.unique(b):
            idx = np.flatnonzero(b == k)
            end = 570 + 5 * (int(k) + 1)
            if start[idx[-1]] + 1 != end:                                      # incomplete bucket: not a completed bar
                continue
            self.bars5.append((end, o[idx[0]], h[idx].max(), l[idx].min(), c[idx[-1]], int(idx[-1])))

    def price_at(self, end_minute: int):
        i = self.by_end.get(end_minute)
        return None if i is None else self.c[i]


def build_sessions(frame: pd.DataFrame) -> list[Session]:
    ws = pd.to_datetime(frame["window_start"], utc=True).dt.tz_convert("America/New_York")
    f = pd.DataFrame({"s": frame["session_end_date"].astype(str).str[:10], "m": ws.dt.hour * 60 + ws.dt.minute,
                      "o": frame["open"].astype(float), "h": frame["high"].astype(float), "l": frame["low"].astype(float),
                      "c": frame["close"].astype(float),
                      "k": frame["selected_contract"].astype(str) if "selected_contract" in frame else ""})
    f = f[(f["m"] >= 570) & (f["m"] < 960)].sort_values(["s", "m"])
    out = []
    for name, g in f.groupby("s", sort=True):
        if g["m"].iloc[0] != 570:
            continue
        out.append(Session(name, g["m"].to_numpy(), g["o"].to_numpy(), g["h"].to_numpy(), g["l"].to_numpy(),
                           g["c"].to_numpy(), g["k"].iloc[0]))
    return out


def levels(sessions: list[Session]) -> dict[str, dict]:
    """Previous-session open and close and a 14-session ATR, from prior sessions only."""
    out = {}
    for i in range(ATR_N + 1, len(sessions)):
        s, prev = sessions[i], sessions[i - 1]
        trs = [max(sessions[j].high, sessions[j - 1].close) - min(sessions[j].low, sessions[j - 1].close)
               for j in range(i - ATR_N, i)]
        out[s.name] = {"PO": prev.open, "PC": prev.close, "PH": prev.high, "PL": prev.low, "ATR": float(np.mean(trs)),
                       "roll": s.contract != prev.contract}
    return out


def detect(s: Session, level_name: str, L: float, atr: float) -> tuple[list[dict], str | None]:
    if s.open < L:
        d = 1
    elif s.open > L:
        d = -1
    else:
        return [], "open_at_level"
    thr, bars = K * atr, s.bars5
    ib = next((i for i, b in enumerate(bars) if FIRST_END <= b[0] <= CUTOFF and d * (b[4] - L) > thr), None)
    if ib is None:
        return [], "no_breakout"
    end_b = bars[ib][0]
    window = "EARLY" if end_b <= 600 else "LATER"
    base = {"session": s.name, "level": level_name, "L": L, "atr": atr, "window": window, "breakout_end": end_b}
    out = [{**base, "entry": "E1_BREAKOUT", "dir": d, "end": end_b, "px": bars[ib][4], "struct_stop": L - d * thr - d * TICK}]
    retest, e2_open, e3_done = None, True, False
    extreme = bars[ib][2] if d == 1 else bars[ib][3]
    for j in range(ib + 1, min(ib + 1 + RETEST_BARS + CONFIRM_BARS, len(bars))):
        end, o, h, l, c, _ = bars[j]
        if end > CUTOFF:
            break
        back = d * (c - L) < -thr
        if back:
            e2_open = False
            if not e3_done and j <= ib + FAIL_BARS and d * (c - o) < 0:
                out.append({**base, "entry": "E3_FAILED", "dir": -d, "end": end, "px": c,
                            "struct_stop": (max(extreme, h) + TICK) if d == 1 else (min(extreme, l) - TICK)})
                e3_done = True
        elif e2_open:
            if retest is None:
                if j <= ib + RETEST_BARS and ((d == 1 and l <= L + RT * atr) or (d == -1 and h >= L - RT * atr)):
                    retest = j
                elif j > ib + RETEST_BARS:
                    e2_open = False
            elif j <= retest + CONFIRM_BARS:
                rb = bars[retest]
                if (d == 1 and c > rb[2]) or (d == -1 and c < rb[3]):
                    out.append({**base, "entry": "E2_RETEST", "dir": d, "end": end, "px": c,
                                "struct_stop": (rb[3] - TICK) if d == 1 else (rb[2] + TICK)})
                    e2_open = False
            else:
                e2_open = False
        extreme = max(extreme, h) if d == 1 else min(extreme, l)
        if not e2_open and (e3_done or j >= ib + FAIL_BARS):
            break
    return out, None


# ------------------------------------------------------------------ outcomes
def forward(s: Session, end: int, px: float, d: int, unit: float) -> dict:
    out = {}
    for k in KEYS:
        target = FLAT_END if k == "close" else end + H_MIN[k]
        p = s.price_at(target) if target <= FLAT_END else None
        out[k] = None if p is None else d * (p - px) / unit
    return out


def exit_path(s: Session, end: int, px: float, d: int, dist: float, trail: bool) -> dict | None:
    i0, iflat = s.by_end.get(end), s.by_end.get(FLAT_END)
    if i0 is None or iflat is None or iflat <= i0:
        return None
    o, h, l, c = (x[i0 + 1:iflat + 1] for x in (s.o, s.h, s.l, s.c))
    fav, adv = (h, l) if d == 1 else (l, h)
    if trail:
        best = np.concatenate(([px], (np.maximum.accumulate(h) if d == 1 else np.minimum.accumulate(l))[:-1]))
        best = np.maximum(best, px) if d == 1 else np.minimum(best, px)
        stop = best - d * dist
    else:
        stop = np.full(len(o), px - d * dist)
    gap = d * (o - stop) <= 0
    touch = d * (adv - stop) <= 0
    hit = gap | touch
    if hit.any():
        k = int(np.argmax(hit))
        xp = o[k] if gap[k] else stop[k]
        kind = "stop"
    else:
        k, xp, kind = len(o) - 1, c[-1], "flat"
    mfe = max(0.0, float(d * (np.max(fav[:k]) - px)) if d == 1 and k else float(d * (np.min(fav[:k]) - px)) if k else 0.0)
    mae_bars = float(d * (px - (np.min(adv[:k]) if d == 1 else np.max(adv[:k])))) if k else 0.0
    mae = max(0.0, mae_bars, float(d * (px - xp)) if kind == "stop" else 0.0)
    return {"r": d * (xp - px) / dist, "kind": kind, "hold": k + 1, "mfe": mfe / dist, "mae": mae / dist}


def model_dist(e: dict, model: str) -> float:
    atr = e["atr"]
    if model == "A_STRUCTURAL":
        return max(abs(e["px"] - e["struct_stop"]), .05 * atr)
    return {"B_ATR": .5, "C_WIDE": 1.0, "D_NO_PRICE_STOP": 2.0, "E_TRAILING": .5}[model] * atr


def costs_r(dist: float) -> tuple[float, float, int]:
    ticks = dist / TICK
    q = math.floor(BUDGET / ((ticks + RESERVE) * TICK_USD + FEE))
    risk = ticks * TICK_USD
    return (FEE + 2 * SLIP_TICKS * TICK_USD) / risk, (FEE + 2 * (SLIP_TICKS + STRESS_TICKS) * TICK_USD) / risk, q


def summarise_model(rows: list[dict]) -> dict:
    rows = [r for r in rows if r is not None]
    if not rows:
        return {"n": 0}
    rows.sort(key=lambda r: (r["session"], r["end"]))
    net = np.array([r["net"] for r in rows])
    eq = np.cumsum(net)
    dd = float(np.max(np.maximum.accumulate(np.concatenate(([0], eq)))[1:] - eq)) if len(eq) else 0.0
    streak = run = 0
    for x in net:
        run = run + 1 if x < 0 else 0
        streak = max(streak, run)
    pos, neg = net[net > 0].sum(), -net[net < 0].sum()
    worst = np.sort(net)[:max(1, len(net) // 20)]
    return {"n": len(rows), "executable_at_1000": sum(r["q"] > 0 for r in rows),
            "mean_r_frictionless": float(np.mean([r["r"] for r in rows])), "mean_r_net": float(net.mean()),
            "mean_r_stressed": float(np.mean([r["stress"] for r in rows])),
            "mfe_r": float(np.mean([r["mfe"] for r in rows])), "mae_r": float(np.mean([r["mae"] for r in rows])),
            "hold_minutes": float(np.mean([r["hold"] for r in rows])),
            "stopped_share": float(np.mean([r["kind"] == "stop" for r in rows])),
            "profit_factor_net": float(pos / neg) if neg > 0 else None, "worst_5pct_mean_r": float(worst.mean()),
            "max_drawdown_r": dd, "worst_losing_streak": streak, "cost_r_mean": float(np.mean([r["cost"] for r in rows]))}


def cluster_boot(sessions: list[str], vals: np.ndarray) -> np.ndarray:
    by = defaultdict(lambda: [0.0, 0])
    for s, v in zip(sessions, vals):
        by[s][0] += float(v)
        by[s][1] += 1
    sums, cnt = np.array([x[0] for x in by.values()]), np.array([x[1] for x in by.values()])
    idx = np.random.default_rng(SEED_A).integers(0, len(sums), size=(BOOT, len(sums)))
    return sums[idx].sum(axis=1) / cnt[idx].sum(axis=1)


def holm(p: dict[str, float]) -> dict[str, float]:
    items, out, run = sorted(p.items(), key=lambda kv: kv[1]), {}, 0.0
    for rank, (k, v) in enumerate(items):
        run = max(run, min(1.0, (len(items) - rank) * v))
        out[k] = run
    return out


def analyse(sessions: list[Session], lv: dict[str, dict], evaluation: set[str]) -> dict:
    counts, entries = Counter(), []
    byname = {s.name: s for s in sessions}
    for s in sessions:
        if s.name not in evaluation:
            continue
        x = lv.get(s.name)
        if x is None:
            counts["no_level_history"] += 1
            continue
        if x["roll"]:
            counts["roll_excluded"] += 1
            continue
        counts["sessions_used"] += 1
        for name in ("PO", "PC"):
            ev, why = detect(s, name, x[name], x["ATR"])
            if why:
                counts[f"{name}_{why}"] += 1
            entries.extend(ev)
    counts.update(f"entries_{e['entry']}" for e in entries)
    rng_b, rng_c = np.random.default_rng(SEED_B), np.random.default_rng(SEED_C)
    info, ctrl_rows = defaultdict(list), defaultdict(list)
    model_rows = defaultdict(list)
    for e in entries:
        s = byname[e["session"]]
        unit = .25 * e["atr"]
        fw = forward(s, e["end"], e["px"], e["dir"], unit)
        cands = [b[0] for b in s.bars5 if e["end"] <= b[0] <= CUTOFF]
        pc = np.array([s.price_at(t) for t in cands])
        deltas = np.full((len(cands), len(KEYS)), np.nan)
        for j, t in enumerate(cands):
            for k_i, k in enumerate(KEYS):
                target = FLAT_END if k == "close" else t + H_MIN[k]
                p = s.price_at(target) if target <= FLAT_END else None
                if p is not None:
                    deltas[j, k_i] = p - pc[j]
        draws = rng_b.integers(0, len(cands), size=REPS_B)
        info[e["entry"]].append({"session": e["session"], "fw": fw, "null": e["dir"] * deltas[draws] / unit, "e": e})
        for m in MODELS:
            dist = model_dist(e, m)
            c_net, c_str, q = costs_r(dist)
            res = exit_path(s, e["end"], e["px"], e["dir"], dist, trail=(m == "E_TRAILING"))
            if res:
                model_rows[(e["entry"], m)].append({**res, "session": e["session"], "end": e["end"], "q": q, "cost": c_net,
                                                    "net": res["r"] - c_net, "stress": res["r"] - c_str})
            for t_idx in rng_c.integers(0, len(cands), size=REPS_CTRL):
                t = cands[int(t_idx)]
                rr = exit_path(s, t, s.price_at(t), e["dir"], dist, trail=(m == "E_TRAILING"))
                if rr:
                    ctrl_rows[(e["entry"], m)].append(rr["r"] - c_net)
    tests, cells = {}, {}
    for ent in ENTRIES:
        rows = info[ent]
        for k_i, k in enumerate(KEYS):
            ok = [r for r in rows if r["fw"][k] is not None]
            if not ok:
                continue
            a = np.array([r["fw"][k] for r in ok])
            null_means = np.nanmean(np.stack([r["null"][:, k_i] for r in ok]), axis=0)
            boot = cluster_boot([r["session"] for r in ok], a)
            cell = {"n": len(a), "mean_u": float(a.mean()), "sd_u": float(a.std(ddof=1)), "share_positive": float((a > 0).mean()),
                    "ci90": [float(np.quantile(boot, .05)), float(np.quantile(boot, .95))],
                    "A_p": float((boot <= 0).mean()), "null_mean_u": float(null_means.mean()),
                    "B_p": float((1 + (null_means >= a.mean()).sum()) / (1 + REPS_B))}
            split = defaultdict(list)
            for r in ok:
                for key in (f"level={r['e']['level']}", f"side={'long' if r['e']['dir'] == 1 else 'short'}", f"window={r['e']['window']}"):
                    split[key].append(r["fw"][k])
            cell["splits"] = {key: {"n": len(v), "mean_u": float(np.mean(v))} for key, v in sorted(split.items())}
            cells[f"{ent}/{k}"] = cell
            if k in TESTED:
                tests[f"A/{ent}/{k}"], tests[f"B/{ent}/{k}"] = cell["A_p"], cell["B_p"]
    adj = holm(tests)
    labels = {}
    for ent in ENTRIES:
        hs = [cells[f"{ent}/{k}"] for k in TESTED if f"{ent}/{k}" in cells]
        for k in TESTED:
            if f"{ent}/{k}" in cells:
                cells[f"{ent}/{k}"]["A_p_holm"], cells[f"{ent}/{k}"]["B_p_holm"] = adj[f"A/{ent}/{k}"], adj[f"B/{ent}/{k}"]
        labels[ent] = ("INFORMATION" if any(h["mean_u"] >= .15 and h["A_p_holm"] < .05 and h["B_p_holm"] < .05 for h in hs)
                       else "WEAK" if any(h["mean_u"] >= .05 and h["B_p"] < .05 for h in hs) else "NONE")
    exits = {f"{ent}/{m}": {**summarise_model(model_rows[(ent, m)]),
                            "control_mean_r_net": float(np.mean(ctrl_rows[(ent, m)])) if ctrl_rows[(ent, m)] else None}
             for ent in ENTRIES for m in MODELS}
    return {"counts": dict(counts), "cells": cells, "labels": labels, "holm_m": len(tests), "exits": exits,
            "entries": [{k: v for k, v in e.items()} for e in entries]}


def verify(frame: pd.DataFrame, entries: list[dict], cells: dict) -> list[str]:
    """Independent path for the tested horizons: row-by-row close lookup from the raw bars."""
    ws = pd.to_datetime(frame["window_start"], utc=True).dt.tz_convert("America/New_York")
    end = (ws.dt.hour * 60 + ws.dt.minute + 1).to_numpy()
    sess = frame["session_end_date"].astype(str).str[:10].to_numpy()
    close = frame["close"].to_numpy(float)
    px = {(sess[i], int(end[i])): close[i] for i in range(len(end))}
    bad = []
    for ent in ENTRIES:
        for k in TESTED:
            vals = []
            for e in (x for x in entries if x["entry"] == ent):
                t = FLAT_END if k == "close" else e["end"] + H_MIN[k]
                p0, p1 = px.get((e["session"], e["end"])), px.get((e["session"], t)) if t <= FLAT_END else None
                if p0 is None or p1 is None:
                    continue
                if abs(p0 - e["px"]) > 1e-9:
                    bad.append(f"{ent} {e['session']} {e['end']}: entry price differs")
                vals.append(e["dir"] * (p1 - p0) / (.25 * e["atr"]))
            c = cells.get(f"{ent}/{k}")
            if c and (len(vals) != c["n"] or abs(float(np.mean(vals)) - c["mean_u"]) > 1e-9):
                bad.append(f"{ent}/{k}: independent {len(vals)} / {np.mean(vals):.6f}, main {c['n']} / {c['mean_u']:.6f}")
    return bad


# ------------------------------------------------------------------ steps
def _registered() -> list[dict]:
    return [r for r in read_registry() if r.get("event_type") == "experiment_registration" and r.get("strategy_id") == ID]


def register() -> int:
    if _registered():
        raise SystemExit("refused: already registered")
    spec_sha = sha(SPEC)
    ok = register_experiment(
        hypothesis="Discovery: breakouts of the previous session's regular-hours open and close on NQ, their retests "
                   "(continuation) and failures (reversal) carry directional information beyond causal random entries; "
                   "descriptive exit diagnostics. Tests no frozen trading rule.",
        strategy_id=ID, spec_sha256=spec_sha,
        parameters={"kind": "discovery_signal_screen", "plan_sha256": spec_sha, "holm_family": 12, "replications": REPS_B},
        instrument="MNQ (NQ bars)", timeframe="1m/5m",
        partition="development_reused_window_2019-06-04_2022-10-21 (consumed: Candidate B's independent window)",
        status="REGISTERED_BEFORE_BARS", timestamp=datetime.now(timezone.utc).isoformat(), source=str(SPEC.relative_to(ROOT)))
    print("registered" if ok else "not appended")
    return 0


def _load():
    spec = importlib.util.spec_from_file_location("fomcc_runner", ROOT / "scripts/research/mnq_fomcc.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    fspec, _ = mod.F.load_spec(mod.F.SPEC)
    return mod._bars(fspec)


def run() -> int:
    if not _registered():
        raise SystemExit("refused: register before reading bars")
    target = OUT / "RESULT.json"
    if target.exists():
        raise SystemExit("refused: RESULT.json exists; the screen runs once")
    frame, frame_sha, evaluation, _ = _load()
    sessions = build_sessions(frame)
    res = analyse(sessions, levels(sessions), set(evaluation))
    bad = verify(frame, res["entries"], res["cells"])
    doc = {"id": ID, "stage": "DISCOVERY; consumed window; validates nothing", "spec_sha256": sha(SPEC),
           "canonical_bars_sha256": frame_sha, **res, "verification_mismatches": bad,
           "written_at": datetime.now(timezone.utc).isoformat()}
    OUT.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(doc, indent=1, default=lambda x: x.item() if hasattr(x, "item") else str(x)) + "\n")
    print(json.dumps(res["counts"]), "| labels:", res["labels"], "| mismatches:", bad[:3], len(bad))
    for key, c in res["cells"].items():
        hp = f" holm A {c['A_p_holm']:.3f} B {c['B_p_holm']:.3f}" if "A_p_holm" in c else ""
        print(f"{key:<18} n={c['n']:>4} mean={c['mean_u']:+.3f}U [{c['ci90'][0]:+.3f},{c['ci90'][1]:+.3f}] pos={c['share_positive']:.2f} "
              f"null={c['null_mean_u']:+.3f} A p={c['A_p']:.3f} B p={c['B_p']:.3f}{hp}")
    for key, x in res["exits"].items():
        if x.get("n"):
            print(f"{key:<30} n={x['n']} exec@1000={x['executable_at_1000']} R0={x['mean_r_frictionless']:+.3f} net={x['mean_r_net']:+.3f} "
                  f"str={x['mean_r_stressed']:+.3f} ctrl={x['control_mean_r_net']:+.3f} stop%={x['stopped_share']:.2f} "
                  f"PF={x['profit_factor_net'] or 0:.2f} mfe={x['mfe_r']:.2f} mae={x['mae_r']:.2f} hold={x['hold_minutes']:.0f} "
                  f"tail={x['worst_5pct_mean_r']:+.2f} DD={x['max_drawdown_r']:.1f}R streak={x['worst_losing_streak']} cost={x['cost_r_mean']:.3f}")
    print("sha256", sha(target))
    return 1 if bad else 0


def record() -> int:
    path = OUT / "RESULT.json"
    doc = json.loads(path.read_text())
    name = f"{ID}-RESULT-1"
    event = {"event_id": hashlib.sha256(name.encode()).hexdigest(), "event_type": "research_decision", "name": name,
             "instrument": "MNQ (NQ bars)", "recorded_at": datetime.now(timezone.utc).isoformat(),
             "payload": {"spec_sha256": doc["spec_sha256"], "file": str(path.relative_to(ROOT)), "file_sha256": sha(path),
                         "labels": doc["labels"], "counts": doc["counts"],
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
