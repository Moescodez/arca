"""ARCA-EDGE-ANATOMY-v1: descriptive audit of saved trade ledgers. Spec: docs/research/edge_anatomy/SPEC_v1.json.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/edge_anatomy.py phase-a      # saved ledgers only, no bars
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/edge_anatomy.py register-b   # registers the bar pass, once
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/edge_anatomy.py phase-b      # excursions on bound NQ bars
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/edge_anatomy.py record       # registry decisions, once

Tests no rule and changes no verdict. Every window it reads is already consumed.
"""
from __future__ import annotations

import csv
import hashlib
import importlib.util
import json
import math
import statistics
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.research.experiment_registry import append_event, read_registry, register_experiment  # noqa: E402

SPEC = ROOT / "docs/research/edge_anatomy/SPEC_v1.json"
OUT = ROOT / "reports/research/edge_anatomy_v1"
ID = "ARCA-EDGE-ANATOMY-v1"
PHASE_B_ID = f"{ID}-PHASE-B"
SEED, DRAWS, TICK = 20261113, 5000, 0.25
FLAT_BAR_ET_MINUTE = 954                       # the 15:54-15:55 bar; its close is the 15:55 flat reference


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_spec() -> tuple[dict, str]:
    return json.loads(SPEC.read_text()), sha(SPEC)


def rel(path: Path) -> str:
    return str(path.relative_to(ROOT))


# ------------------------------------------------------------------ ledgers
def _split(ref: str) -> tuple[Path, str | None]:
    path, _, sel = ref.partition("#")
    return ROOT / path, sel or None


def pe_trades(ref: str) -> tuple[list[dict], dict]:
    """paper_execution report.json -> uniform trade rows. Prices in ticks of 0.25; tick value from the journal."""
    path, reward = _split(ref)
    report = json.loads(path.read_text())
    keys = list(report["arms"])
    key = keys[0] if reward is None else next(k for k in keys if k.endswith(":" + reward))
    if reward is None and len(keys) != 1:
        raise SystemExit(f"{ref}: several arms, name one")
    tick_value, prior5 = None, {}
    with (path.parent / "journal.jsonl").open() as handle:
        for line in handle:
            e = json.loads(line)["event"]
            if e["type"] == "ORDER_SUBMITTED" and tick_value is None:
                tick_value = e["tick_value_cents"]
            elif e["type"] == "SIGNAL":
                prior5[e["signal_id"]] = (e.get("payload") or {}).get("prior5_volume")
    rows = []
    for t in report["arms"][key]["trades"]:
        if t["exit_kind"] == "OPEN":
            continue
        risk = abs(t["entry_fill"] - t["stop"]) * tick_value * t["quantity"] / 100
        rows.append({"session": t["session"], "dir": t["side"], "qty": t["quantity"], "entry_px": t["entry_fill"] * TICK,
                     "stop_px": t["stop"] * TICK, "target_px": None if t["target"] is None else t["target"] * TICK,
                     "exit_px": t["exit_fill"] * TICK, "exit": t["exit_kind"], "entry_ms": t["entry_at_ms"],
                     "exit_ms": t["exit_at_ms"], "gross": t["gross_cents"] / 100, "fees": t["fees_cents"] / 100,
                     "net": t["net_cents"] / 100, "risk": risk, "own_r": t.get("r_multiple_float"),
                     "pv": tick_value * 4 / 100, "prior5": prior5.get(t["client_id"][len(key) + 1:])})
    return rows, {"file": rel(path), "sha256": sha(path), "arm_key": key, "tick_value_cents": tick_value}


def _exit_kind(reason: str) -> str:
    r = reason.upper()
    return "stop" if "STOP" in r else "target" if "TARGET" in r else "flat" if any(k in r for k in ("FLAT", "EOD", "CLOSE", "TIME", "1545", "1555")) else "other:" + reason


def g3_trades(ref: str) -> tuple[list[dict], dict]:
    path, sel = _split(ref)
    arm = sel.split("=", 1)[1]
    raw = [r for r in csv.DictReader(path.open()) if r["arm"] == arm]
    pvs = [float(r["gross_pnl"]) / ((float(r["exit"]) - float(r["entry"])) * int(r["direction"]) * int(r["quantity"]))
           for r in raw if abs(float(r["exit"]) - float(r["entry"])) > 1e-9]
    pv = round(statistics.median(pvs), 6)
    rows = []
    for r in raw:
        qty, d = int(r["quantity"]), int(r["direction"])
        rows.append({"session": r["session"], "dir": d, "qty": qty, "entry_px": float(r["entry"]), "stop_px": float(r["initial_stop"]),
                     "target_px": float(r["target"]) if r["target"] else None, "exit_px": float(r["exit"]),
                     "exit": _exit_kind(r["exit_reason"]), "entry_ms": r["entry_time"], "exit_ms": r["exit_time"],
                     "gross": float(r["gross_pnl"]), "fees": float(r["fees"]), "net": float(r["net_pnl"]),
                     "risk": abs(float(r["entry"]) - float(r["initial_stop"])) * pv * qty, "own_r": float(r["net_r"]), "pv": pv,
                     "prior5": None, "mfe_pts": float(r["replay_mfe_points"]), "mae_pts": float(r["replay_mae_points"])})
    return rows, {"file": rel(path), "sha256": sha(path), "arm": arm, "point_value_inferred": pv}


# ------------------------------------------------------------------ statistics
def cluster_bootstrap(rows: list[dict], values: list[float], seed: int = SEED) -> tuple[float, float]:
    by = defaultdict(lambda: [0.0, 0])
    for r, v in zip(rows, values):
        by[r["session"]][0] += v
        by[r["session"]][1] += 1
    sums = np.array([s for s, _ in by.values()])
    counts = np.array([c for _, c in by.values()])
    idx = np.random.default_rng(seed).integers(0, len(sums), size=(DRAWS, len(sums)))
    means = sums[idx].sum(axis=1) / counts[idx].sum(axis=1)
    return float(np.quantile(means, .05)), float(np.quantile(means, .95))


def _year(session: str) -> int:
    return int(session[:4])


def metrics(rows: list[dict]) -> dict:
    n = len(rows)
    rows = sorted(rows, key=lambda r: (r["session"], str(r["entry_ms"])))
    first, last = rows[0]["session"], rows[-1]["session"]
    years = max((date.fromisoformat(last) - date.fromisoformat(first)).days / 365.25, 1 / 252)
    gross_r = [r["gross"] / r["risk"] for r in rows]
    fee_r = [r["fees"] / r["risk"] for r in rows]
    net_r = [r["net"] / r["risk"] for r in rows]
    mean_net, sd = statistics.fmean(net_r), statistics.stdev(net_r)
    gross, net = sum(r["gross"] for r in rows), sum(r["net"] for r in rows)
    wins, losses = [x for x in net_r if x > 0], [x for x in net_r if x <= 0]
    aw, al = (statistics.fmean(wins) if wins else 0.0), (statistics.fmean(losses) if losses else 0.0)
    eq = peak = dd = 0.0
    for r in rows:
        eq += r["net"]
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
    by_year = defaultdict(lambda: [0, 0.0])
    for r in rows:
        by_year[_year(r["session"])][0] += 1
        by_year[_year(r["session"])][1] += r["net"]
    measured = {y: v for y, v in by_year.items() if v[0] >= 20}
    top = sorted((r["net"] for r in rows), reverse=True)[:max(1, math.ceil(.05 * n))]
    lo, hi = cluster_bootstrap(rows, net_r)
    vols = [r["prior5"] for r in rows if r.get("prior5")]
    own = [r["own_r"] for r in rows if r.get("own_r") is not None]
    out = {
        "trades": n, "first_session": first, "last_session": last, "trades_a_year": n / years,
        "mean_risk_usd": statistics.fmean(r["risk"] for r in rows),
        "mean_gross_r": statistics.fmean(gross_r), "mean_fee_r": statistics.fmean(fee_r), "mean_net_r": mean_net,
        "own_mean_net_r": statistics.fmean(own) if own else None,
        "gross_usd": gross, "fees_usd": sum(r["fees"] for r in rows), "net_usd": net,
        "execution_efficiency": net / gross if gross > 0 else None,
        "sd_net_r": sd, "mean_over_sd": mean_net / sd, "trades_for_t2": (2 / (mean_net / sd)) ** 2 if mean_net > 0 else None,
        "net_r_cluster_p5_p95": [lo, hi],
        "win_rate": len(wins) / n, "avg_win_r": aw, "avg_loss_r": al,
        "breakeven_win_rate": abs(al) / (aw + abs(al)) if (aw + abs(al)) > 0 else None,
        "exits": dict(Counter(r["exit"] for r in rows)),
        "max_drawdown_usd": dd, "max_drawdown_r": dd / statistics.fmean(r["risk"] for r in rows),
        "drawdown_over_annual_net": dd / (net / years) if net > 0 else None,
        "years_positive": f"{sum(v[1] > 0 for v in measured.values())}/{len(measured)}",
        "by_year": {str(y): {"trades": v[0], "net_usd": round(v[1], 2)} for y, v in sorted(by_year.items())},
        "best_5pct_share_of_net": sum(top) / net if net > 0 else None, "best_5pct_usd": sum(top),
        "median_prior5_volume": statistics.median(vols) if vols else None,
        "contracts_at_1pct_of_median_volume": math.floor(.01 * statistics.median(vols)) if vols else None,
    }
    g = out["mean_gross_r"]
    out["class"] = ("NO_DIRECTIONAL_EDGE" if g <= .05 else "EDGE_CONSUMED_BY_COSTS" if mean_net <= 0
                    else "THIN_EDGE" if mean_net < .10 else "MEETS_R_THRESHOLD")
    if "mfe_pts" in rows[0]:
        mfe = [r["mfe_pts"] * r["pv"] * r["qty"] / r["risk"] for r in rows]
        mae = [r["mae_pts"] * r["pv"] * r["qty"] / r["risk"] for r in rows]
        out["excursions_replay"] = _excursion_summary(mfe, mae)
    return out


def _excursion_summary(mfe: list[float], mae: list[float]) -> dict:
    return {"mean_mfe_r": statistics.fmean(mfe), "median_mfe_r": statistics.median(mfe),
            "mean_mae_r": statistics.fmean(mae), "median_mae_r": statistics.median(mae),
            "share_mfe_ge": {k: sum(x >= v for x in mfe) / len(mfe) for k, v in (("0.5R", .5), ("1R", 1.0), ("2R", 2.0))}}


# ------------------------------------------------------------------ checks against the saved reports
def _close(a: float, b: float) -> bool:
    return abs(a - b) < 0.006


def saved_checks(results: dict) -> list[str]:
    bad = []
    desc = json.loads((ROOT / "reports/research/c1_hist_b_v1/runs/descriptive.json").read_text())
    for arm, key in {"PRIMARY": "Q-R2-S1", "STRESS": "Q-R2-S3", "CONTROL": "CONTROL-Q-R2-S1", "SECONDARY_R1.5": "Q-R3_2-S1",
                     "SECONDARY_R2.5": "Q-R5_2-S1"}.items():
        d, m = desc[f"TF-MNQ-C1-INDEPENDENT-02-{key}"], results["C1B"][arm]
        if d["trades"] != m["trades"] or not _close(d["net_usd"], m["net_usd"]):
            bad.append(f"C1B {arm}: saved {d['trades']} / {d['net_usd']}, rebuilt {m['trades']} / {m['net_usd']:.2f}")
    res = json.loads((ROOT / "reports/research/mnq_fomcc_v1/run/RESULT.json").read_text())["descriptive"]
    for arm in ("PRIMARY", "STRESS", "CONTROL", "ALL"):
        d, m = res[f"TF-MNQ-FOMCC-v1-{arm}"], results["FOMCC"][arm]
        if d["trades"] != m["trades"] or not _close(d["net_usd"], m["net_usd"]):
            bad.append(f"FOMCC {arm}")
    st = json.loads((ROOT / "reports/research/mnq_imom_v2/stage_d/STAGE_D.json").read_text())["descriptive"]
    for arm in ("MNQ", "MES"):
        d, m = st[arm][f"TF-MNQ-IMOM-v2-D-{arm}"], results["IMOM2"][arm]
        if d["trades"] != m["trades"] or not _close(d["net_usd"], m["net_usd"]):
            bad.append(f"IMOM2 {arm}: saved {d['trades']} / {d['net_usd']}, rebuilt {m['trades']} / {m['net_usd']:.2f}")
    return bad


def timing_nulls(files: list[str]) -> dict:
    out = {}
    for res_path, rep_path in zip(files[0::2], files[1::2]):
        res = json.loads((ROOT / res_path).read_text())
        reps = defaultdict(list)
        for r in csv.DictReader((ROOT / rep_path).open()):
            reps[(r["null"], r["slip"])].append(float(r["mean"]))
        name = Path(res_path).parent.name
        out[name] = {"actual": {s: {k: res["actual"][s][k] for k in ("trades", "net", "mean")} for s in res["actual"]},
                     "nulls": {f"{nl}_slip{s}": {"replications": len(v), "mean_of_means": statistics.fmean(v),
                                                 "p5": float(np.quantile(v, .05)), "p95": float(np.quantile(v, .95)),
                                                 "p_one_sided_recorded": res["nulls"][nl][f"slip{s}"].get("p_one_sided")}
                               for (nl, s), v in sorted(reps.items())},
                     "inputs": {res_path: sha(ROOT / res_path), rep_path: sha(ROOT / rep_path)}}
    return out


def phase_a() -> int:
    spec, spec_sha = load_spec()
    target = OUT / "PHASE_A.json"
    if target.exists():
        raise SystemExit("refused: PHASE_A.json exists; phase A runs once")
    results, inputs = defaultdict(dict), {}
    for src, s in spec["sources"].items():
        if src == "TIMING_NULLS":
            continue
        for arm, ref in s["arms"].items():
            rows, meta = (g3_trades if s["format"].startswith("trades.csv") else pe_trades)(ref)
            results[src][arm] = metrics(rows)
            inputs[f"{src}/{arm}"] = meta
    bad = saved_checks(results)
    out = {"id": ID, "phase": "A (saved ledgers only; bars_read 0)", "spec_sha256": spec_sha, "results": results,
           "timing_nulls": timing_nulls(spec["sources"]["TIMING_NULLS"]["files"]), "inputs": inputs,
           "saved_report_mismatches": bad, "written_at": datetime.now(timezone.utc).isoformat()}
    OUT.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(out, indent=1) + "\n")
    print("mismatches:", bad)
    keys = ("trades", "trades_a_year", "mean_risk_usd", "mean_gross_r", "mean_fee_r", "mean_net_r", "own_mean_net_r",
            "net_r_cluster_p5_p95", "execution_efficiency", "mean_over_sd", "trades_for_t2", "win_rate", "avg_win_r",
            "avg_loss_r", "breakeven_win_rate", "exits", "max_drawdown_r", "drawdown_over_annual_net", "years_positive",
            "best_5pct_share_of_net", "median_prior5_volume", "excursions_replay", "class")
    for src, arms in results.items():
        for arm, m in arms.items():
            print(src, arm, json.dumps({k: (round(v, 4) if isinstance(v, float) else v) for k, v in m.items() if k in keys}))
    print(json.dumps(out["timing_nulls"], indent=None)[:3000])
    print("sha256", sha(target))
    return 1 if bad else 0


# ------------------------------------------------------------------ phase B
def _registered_b() -> list[dict]:
    return [r for r in read_registry() if r.get("event_type") == "experiment_registration" and r.get("strategy_id") == PHASE_B_ID]


def register_b() -> int:
    spec, spec_sha = load_spec()
    if _registered_b():
        raise SystemExit("refused: phase B is already registered")
    ok = register_experiment(
        hypothesis="Descriptive excursion pass over saved C1B and FOMCC trades on Candidate B's canonical NQ 2019-2022 bars; "
                   "tests no rule, generates hypotheses only.",
        strategy_id=PHASE_B_ID, spec_sha256=spec_sha,
        parameters={"kind": "descriptive_excursions", "plan_sha256": spec_sha, "sources": ["C1B", "FOMCC"],
                    "bars": "TF-MNQ-FOMCC-v1 binding loader; canonical sha256 782f710dcc958366e3aee85f5a6a3053b602eaf82c56fac4a1883e57341bee5b"},
        instrument="MNQ (NQ bars)", timeframe="1m",
        partition="development_reused_window_2019-06-04_2022-10-21 (consumed: Candidate B's independent window, then FOMCC)",
        status="REGISTERED_BEFORE_BARS", timestamp=datetime.now(timezone.utc).isoformat(), source=rel(SPEC))
    print("registered" if ok else "not appended")
    return 0


def _jsonable(x):
    return x.item() if hasattr(x, "item") else str(x)


def _load_runner():
    spec = importlib.util.spec_from_file_location("fomcc_runner", ROOT / "scripts/research/mnq_fomcc.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def phase_b() -> int:
    import pandas as pd

    spec, spec_sha = load_spec()
    if not _registered_b():
        raise SystemExit("refused: register phase B before reading bars")
    target = OUT / "PHASE_B.json"
    if target.exists():
        raise SystemExit("refused: PHASE_B.json exists; phase B runs once")
    runner = _load_runner()
    fspec, _ = runner.F.load_spec(runner.F.SPEC)
    frame, frame_sha, _, _ = runner._bars(fspec)                        # re-verifies the canonical sha256
    ws = pd.to_datetime(frame["window_start"], utc=True)
    et = ws.dt.tz_convert("America/New_York")
    ms = (ws.astype("int64") // 1_000_000).to_numpy()
    order = np.argsort(ms, kind="stable")
    ms = ms[order]
    o, h, l, c = (frame[k].to_numpy(dtype=float)[order] for k in ("open", "high", "low", "close"))
    etm = (et.dt.hour * 60 + et.dt.minute).to_numpy()[order]
    sess = frame["session_end_date"].astype(str).str[:10].to_numpy()[order]
    flat_idx, last_idx = {}, {}
    for i in range(len(ms)):
        s = sess[i]
        if etm[i] <= FLAT_BAR_ET_MINUTE:
            last_idx[s] = i
        if etm[i] == FLAT_BAR_ET_MINUTE:
            flat_idx[s] = i
    out, problems = {}, Counter()
    for src, arms in (("C1B", ("PRIMARY", "CONTROL", "SECONDARY_R1.5", "SECONDARY_R2.5")), ("FOMCC", ("PRIMARY", "CONTROL", "ALL"))):
        for arm in arms:
            ref = spec["sources"][src]["arms"][arm]
            rows, meta = pe_trades(ref)
            slip = 1                                                     # every arm in phase B is a 1-tick arm
            mfe, mae, cap, stop_eff, stop_rows, recov, reach_t, tgt_eff, tgt_rows = [], [], [], [], [], 0, 0, [], []
            for r in rows:
                i0 = int(np.searchsorted(ms, r["entry_ms"]))
                i1 = int(np.searchsorted(ms, r["exit_ms"]))
                if i0 >= len(ms) or ms[i0] != r["entry_ms"] or i1 >= len(ms) or ms[i1] != r["exit_ms"]:
                    problems[f"{src}/{arm}: entry or exit bar missing"] += 1
                    continue
                d, unit = r["dir"], r["pv"] * r["qty"] / r["risk"]
                hi = max(h[i0:i1].max(initial=-np.inf), o[i1]) if i1 > i0 else h[i0]
                lo = min(l[i0:i1].min(initial=np.inf), o[i1]) if i1 > i0 else l[i0]
                fav = (hi - r["entry_px"]) if d == 1 else (r["entry_px"] - lo)
                adv = (r["entry_px"] - lo) if d == 1 else (hi - r["entry_px"])
                mfe.append(float(max(fav, 0) * unit))
                mae.append(float(max(adv, 0) * unit))
                g_r = r["gross"] / r["risk"]
                if r["exit"] == "flat" and mfe[-1] > 0:
                    cap.append(g_r / mfe[-1])
                if r["exit"] in ("stop", "target"):
                    s = r["session"]
                    j = flat_idx.get(s)
                    if j is None:
                        j = last_idx.get(s)
                        problems[f"{src}/{arm}: no 15:54 bar, last bar used"] += 1
                    if j is None or j < i1:
                        problems[f"{src}/{arm}: exit after the flat reference"] += 1
                        continue
                    held = float(d * (c[j] - d * slip * TICK - r["entry_px"]) * unit)
                    if r["exit"] == "stop":
                        stop_eff.append(held - g_r)
                        stop_rows.append(r)
                        recov += int(held > 0)
                        if r["target_px"] is not None and j >= i1:
                            seg_h, seg_l = h[i1:j + 1].max(), l[i1:j + 1].min()
                            reach_t += int((seg_h >= r["target_px"] + TICK) if d == 1 else (seg_l <= r["target_px"] - TICK))
                    else:
                        tgt_eff.append(held - g_r)
                        tgt_rows.append(r)
            m = {"trades": len(rows), "measured": len(mfe), **_excursion_summary(mfe, mae),
                 "flat_exits_capture_mean": statistics.fmean(cap) if cap else None,
                 "flat_exits_capture_median": statistics.median(cap) if cap else None}
            if stop_eff:
                m["stopped"] = {"trades": len(stop_eff), "mean_held_minus_realised_r": statistics.fmean(stop_eff),
                                "cluster_p5_p95": list(cluster_bootstrap(stop_rows, stop_eff)),
                                "share_recovering_to_entry": recov / len(stop_eff),
                                "share_reaching_own_target_after_stop": reach_t / len(stop_eff)}
            if tgt_eff:
                m["target_exits"] = {"trades": len(tgt_eff), "mean_flat_minus_realised_r": statistics.fmean(tgt_eff),
                                     "cluster_p5_p95": list(cluster_bootstrap(tgt_rows, tgt_eff))}
            m["mean_gross_r"] = statistics.fmean(r["gross"] / r["risk"] for r in rows)
            st, tg = m.get("stopped"), m.get("target_exits")
            m["flags"] = {
                "STOPS_CUT_WINNERS": bool(st and st["mean_held_minus_realised_r"] > .10 and st["cluster_p5_p95"][0] > 0),
                "TARGETS_CAP_WINNERS": bool(tg and tg["mean_flat_minus_realised_r"] > .10 and tg["cluster_p5_p95"][0] > 0),
                "OPPORTUNITY_TOO_SMALL": bool(m["median_mfe_r"] < .5),
                "NO_DIRECTION": bool(m["mean_gross_r"] <= .05 and abs(m["mean_mfe_r"] - m["mean_mae_r"]) < .10)}
            m["input"] = meta
            out[f"{src}/{arm}"] = m
            print(src, arm, json.dumps({k: v for k, v in m.items() if k != "input"}, default=_jsonable)[:900])
    doc = {"id": ID, "phase": "B (excursions on bound NQ 2019-2022 bars)", "spec_sha256": spec_sha,
           "canonical_bars_sha256": frame_sha, "results": out, "problems": dict(problems),
           "attempt": 2, "attempt_1": "2026-11-13: crashed on JSON serialisation of a numpy bool at the first print, before any result was printed or written; fixed by casting to Python types, logic unchanged",
           "written_at": datetime.now(timezone.utc).isoformat()}
    target.write_text(json.dumps(doc, indent=1, default=_jsonable) + "\n")
    print("problems:", dict(problems))
    print("sha256", sha(target))
    return 0


def record() -> int:
    spec, spec_sha = load_spec()
    appended = 0
    for phase, fname, bars in (("A", "PHASE_A.json", 0), ("B", "PHASE_B.json", None)):
        path = OUT / fname
        if not path.exists():
            continue
        doc = json.loads(path.read_text())
        name = f"{ID}-PHASE-{phase}-1"
        if phase == "A":
            summary = {src: {arm: {x: m[x] for x in ("trades", "mean_gross_r", "mean_net_r", "class")} for arm, m in arms.items()}
                       for src, arms in doc["results"].items()}
        else:
            summary = {key: m["flags"] for key, m in doc["results"].items()}
        event = {"event_id": hashlib.sha256(name.encode()).hexdigest(), "event_type": "research_decision", "name": name,
                 "instrument": "MNQ (NQ bars), MES, GC/MGC" if phase == "A" else "MNQ (NQ bars)",
                 "recorded_at": datetime.now(timezone.utc).isoformat(),
                 "payload": {"spec_sha256": spec_sha, "file": rel(path), "file_sha256": sha(path), "bars_read": bars if bars == 0 else "bound NQ 2019-2022",
                             "summary": summary, "label": "DESCRIPTIVE on consumed windows. Validates nothing; changes no verdict."},
                 "source": rel(Path(__file__)), "broker_execution_enabled": False}
        if append_event(event):
            appended += 1
            print("appended", name)
        else:
            print("already present", name)
    return 0


if __name__ == "__main__":
    steps = {"phase-a": phase_a, "register-b": register_b, "phase-b": phase_b, "record": record}
    step = sys.argv[1] if len(sys.argv) > 1 else ""
    if step not in steps:
        raise SystemExit("usage: " + "|".join(steps))
    raise SystemExit(steps[step]())
