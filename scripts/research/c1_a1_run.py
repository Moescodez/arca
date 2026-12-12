#!/usr/bin/env python3
"""TF-MNQ-C1-INDEPENDENT-01-A1: the frozen independent evaluation of unchanged MNQ-C1, 2023-11-01..2024-10-25.

Owner approval 2026-11-10 ("Approve package"): run A1 as frozen with Databento as its L1 source, accepting that use
ends if the account is terminated (§9.3). Protocol amended_a1/PROTOCOL.json (sha256 e3f160ed...), calendar CALENDAR.csv,
original plan v1/PREREGISTRATION.json (analysis, budgets). Running A1 permanently forecloses the original
TF-MNQ-C1-INDEPENDENT-01 on this window (protocol rule: exactly one of the two may ever run).

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/c1_a1_run.py admit    # RTH adapter, quality gates, binding
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/c1_a1_run.py run      # once: C1 only, 1 and 3 ticks
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/c1_a1_run.py verify   # recompute, arithmetic, IOC entries
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/c1_a1_run.py record   # outcome, gates, disposition

Data adapter (gate G7): native MNQ contracts (Databento GLBX.MDP3 ohlcv-1m), CME trade date (bars from 18:00 ET belong to
the next date), the existing prior-completed-session RTH-volume roll (`futures_acquisition.build_continuous_series`,
called unchanged on per-contract files written in its format), unadjusted prices. Admission: the frozen calendar only;
a regular session needs exactly 390 unique consecutive RTH minutes 09:30-15:59 ET on one contract; early closes and
non-trade dates are never admitted; any bar inside a stated closure makes that date unresolved and blocks the run.
Engine: the frozen `trade_first/v1/engine.py` (IOC), loaded as the micro extension loads it, C1 only.
"""
from __future__ import annotations

import csv
import gzip
import hashlib
import importlib.util
import json
import sys
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from src.backtest import futures_acquisition as fa  # noqa: E402
from src.backtest.gold import registry_events as events  # noqa: E402
from src.research.experiment_registry import _hash, append_event, read_registry, record_spec_experiment_outcome  # noqa: E402

A1 = ROOT / "reports/futures/trade_first/mnq_c1_independent_evaluation/amended_a1"
V1 = ROOT / "reports/futures/trade_first/mnq_c1_independent_evaluation/v1"
MICRO = ROOT / "reports/futures/trade_first/micro_extension_v1"
FROZEN = ROOT / "reports/futures/trade_first/v1"
RAW = ROOT / "data/futures/c1_a1_v1/raw"
OUT = ROOT / "reports/research/c1_a1_run_v1"
ID, ORIGINAL = "TF-MNQ-C1-INDEPENDENT-01-A1", "TF-MNQ-C1-INDEPENDENT-01"
PROTOCOL_SHA = "e3f160edde4c18b8453ffd93d0ea9adc0ebcaa8e05c341bde9d0c0f99d136505"
ACQ = "DATA-DATABENTO-MNQ-C1-A1-v1"
CONTRACTS = {"MNQZ3": date(2023, 12, 15), "MNQH4": date(2024, 3, 15), "MNQM4": date(2024, 6, 21), "MNQU4": date(2024, 9, 20),
             "MNQZ4": date(2024, 12, 20)}
WARMUP, MIN_EVAL, MIN_TRADES, MIN_DATES = 20, 180, 40, 30
APPROVAL = ("Owner 2026-11-10 in Claude Code: 'Approve package' for docs/research/C1_HISTORICAL_EVIDENCE_PROPOSAL.md, including "
            "running A1 as frozen with Databento as its L1 source, accepting that use ends if the account is terminated (§9.3)")
CLOSURE = {"CLOSED": (570, 960), "HALT 12:00 CT": (780, 960), "CLOSE 12:15 CT": (795, 960)}   # ET minutes that must be empty


def sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def load_frozen():
    protocol = json.loads((MICRO / "PROTOCOL.json").read_text())
    for path, digest in protocol["bindings"].items():
        if sha(ROOT / path) != digest:
            raise SystemExit(f"refused: frozen binding changed: {path}")
    spec = importlib.util.spec_from_file_location("frozen_trade_first_engine", FROZEN / "engine.py")
    engine = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = engine
    spec.loader.exec_module(engine)
    engine.PRODUCTS.update({"MNQ": {"tick": .25, "point": 2., "fee": 1.22, "max_qty": 10}})
    return engine, next(c for c in engine.CONFIGS if c["id"] == "C1")


def preflight() -> dict:
    if sha(A1 / "PROTOCOL.json") != PROTOCOL_SHA:
        raise SystemExit("refused: A1 PROTOCOL.json changed")
    protocol = json.loads((A1 / "PROTOCOL.json").read_text())
    if sha(A1 / protocol["calendar"]["file"]) != protocol["calendar"]["sha256"]:
        raise SystemExit("refused: A1 CALENDAR.csv changed")
    rows = read_registry()
    if not [r for r in rows if r.get("event_type") == "experiment_registration" and r.get("strategy_id") == ID]:
        raise SystemExit("refused: A1 is not registered")
    ran = [r for r in rows if r.get("event_type") == "experiment_outcome" and r.get("strategy_id") in (ID, ORIGINAL)]
    if ran:
        raise SystemExit("refused: A1 or the original already has an outcome; exactly one may ever run, once")
    return protocol


def calendar_rows() -> list[dict]:
    with (A1 / "CALENDAR.csv").open(newline="") as fh:
        return list(csv.DictReader(fh))


def raw_bars() -> pd.DataFrame:
    receipts = {r["payload"]["sha256"] for r in read_registry()
                if r.get("event_type") == "dataset_acquisition_receipt" and r.get("payload", {}).get("acquisition") == ACQ}
    files = sorted(RAW.glob("*.csv"))
    if len(files) != 2 or any(sha(p) not in receipts for p in files):
        raise SystemExit("refused: raw files do not match their acquisition receipts")
    df = pd.read_csv(RAW / "ohlcv-1m_2023-11-01_2024-10-26.csv", usecols=["ts_event", "open", "high", "low", "close", "volume", "symbol"])
    df = df[df.symbol.isin(CONTRACTS)].copy()
    ts = pd.to_datetime(df.ts_event, utc=True)
    et = ts.dt.tz_convert("America/New_York")
    trade_date = (et + pd.to_timedelta((et.dt.hour >= 18).astype(int), unit="D")).dt.date.astype(str)
    df = df.assign(timestamp_utc=ts, et_date=et.dt.date.astype(str), et_min=et.dt.hour * 60 + et.dt.minute, session_end_date=trade_date)
    if df.duplicated(["symbol", "timestamp_utc"]).any():
        raise SystemExit("refused: duplicate contract minutes")
    return df


def definitions_check() -> list[str]:
    d = pd.read_csv(RAW / "definition_2023-11-01_2024-10-26.csv", dtype=str)
    issues = []
    for s, exp in CONTRACTS.items():
        r = d[d.raw_symbol == s]
        if r.empty:
            issues.append(f"{s}: no definition")
            continue
        r = r.iloc[0]
        if r.expiration[:10] != exp.isoformat() or float(r.min_price_increment) != .25 or r.instrument_class != "F":
            issues.append(f"{s}: {r.expiration[:10]} {r.min_price_increment} {r.instrument_class}")
    return issues


def continuous(df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """The existing roll rule, called unchanged, on per-contract files in its own format."""
    with tempfile.TemporaryDirectory(prefix="a1_roll_") as tmp:
        old = fa.NORMALIZED_ROOT
        fa.NORMALIZED_ROOT = Path(tmp)
        try:
            for s in CONTRACTS:
                g = df[df.symbol == s][["timestamp_utc", "open", "high", "low", "close", "volume", "session_end_date"]]
                g.assign(timestamp_utc=g.timestamp_utc.dt.strftime("%Y-%m-%dT%H:%M:%S+00:00")).to_csv(Path(tmp) / f"{s}_1min.csv.gz", index=False, compression="gzip")
            windows = [fa.ContractWindow(ticker=s, product="MNQ", expiry=e, start=date(2023, 11, 1), end=e) for s, e in CONTRACTS.items()]
            fa.build_continuous_series("MNQ", windows)
            cont = pd.read_csv(Path(tmp) / "MNQ_continuous_unadjusted_1min.csv.gz")
            rolls = pd.read_csv(Path(tmp) / "MNQ_roll_calendar.csv")
        finally:
            fa.NORMALIZED_ROOT = old
    cont["timestamp_utc"] = pd.to_datetime(cont.timestamp_utc, utc=True)
    return cont, rolls


def admit() -> int:
    protocol = preflight()
    OUT.mkdir(parents=True, exist_ok=True)
    if (OUT / "ADMISSION.json").exists():
        raise SystemExit("refused: ADMISSION.json exists; written once")
    issues = definitions_check()
    if issues:
        raise SystemExit(f"refused: contract definitions disagree: {issues}")
    df = raw_bars()
    cont, rolls = continuous(df)
    et = cont.timestamp_utc.dt.tz_convert("America/New_York")
    cont = cont.assign(bar_start_et=et, et_min=et.dt.hour * 60 + et.dt.minute)
    rth = cont[(cont.et_min >= 570) & (cont.et_min < 960)]
    cal = calendar_rows()
    quality, admitted, unresolved = [], [], []
    for r in cal:
        day, kind = r["date"], r["schedule_type"]
        state = r["f1_daytime_state"]
        if kind != "regular":                                # a stated closure must hold no bars, in any contract
            window = next((v for k, v in CLOSURE.items() if state.startswith(k)), None)
            if window is None:
                unresolved.append({"date": day, "reason": f"no closure window for state {state!r}"})
                continue
            inside = df[(df.et_date == day) & (df.et_min >= window[0]) & (df.et_min < window[1])]
            if len(inside):
                unresolved.append({"date": day, "reason": f"{len(inside)} vendor bars inside the stated closure ({state})"})
            quality.append({"session": day, "schedule_type": kind, "admitted": False, "reason": kind, "bars_inside_closure": len(inside)})
            continue
        g = rth[rth.session_end_date.astype(str) == day]
        expected = pd.date_range(f"{day} 09:30", f"{day} 15:59", freq="min", tz="America/New_York")
        ok = (len(g) == 390 and g.selected_contract.nunique() == 1 and pd.DatetimeIndex(g.bar_start_et).equals(expected))
        missing = len(expected.difference(pd.DatetimeIndex(g.bar_start_et)))
        quality.append({"session": day, "schedule_type": kind, "admitted": bool(ok), "rth_minutes": len(g), "missing_minutes": missing,
                        "contracts": sorted(g.selected_contract.unique().tolist())})
        if ok:
            admitted.append(day)
    regular = [q for q in quality if q["schedule_type"] == "regular"]
    defective = [q["session"] for q in regular if not q["admitted"]]
    run, worst = 0, 0
    for q in regular:
        run = run + 1 if not q["admitted"] else 0
        worst = max(worst, run)
    scheduled = [r["date"] for r in cal if r["scheduled_session"] == "True"]
    evaluation = admitted[WARMUP:]
    roll_sessions = [d for d in rolls[rolls.rolled.astype(str) == "True"].session_end_date.astype(str) if d in admitted]
    gates = {"G5_quality": {"defective_regular_sessions": defective, "limit": 0.02 * 246, "max_consecutive_defective": worst,
                            "evaluation_sessions": len(evaluation), "minimum": MIN_EVAL,
                            "pass": len(defective) <= 0.02 * 246 and worst <= 2 and len(evaluation) >= MIN_EVAL},
             "calendar_contradictions": unresolved}
    if unresolved or not gates["G5_quality"]["pass"]:
        (OUT / "ADMISSION_BLOCKED.json").write_text(json.dumps({"gates": gates, "quality": quality}, indent=1) + "\n")
        print(json.dumps(gates, indent=1))
        raise SystemExit("BLOCKED before outcomes: see ADMISSION_BLOCKED.json")
    snap = rth[rth.session_end_date.astype(str).isin(admitted)].copy()
    snap = pd.DataFrame({"open": snap.open.astype(float), "high": snap.high.astype(float), "low": snap.low.astype(float),
                         "close": snap.close.astype(float), "volume": snap.volume.astype(float),
                         "session_end_date": snap.session_end_date.astype(str), "selected_contract": snap.selected_contract,
                         "roll_event": snap.roll_event.astype(bool), "bar_start_utc": snap.timestamp_utc,
                         "bar_start_et": snap.bar_start_et, "instrument": "MNQ"}).reset_index(drop=True)
    (OUT / "inputs").mkdir(exist_ok=True)
    snap_path = OUT / "inputs/MNQ_A1.pkl.gz"
    snap.to_pickle(snap_path)
    info = {"product": "MNQ", "scheduled_sessions": scheduled, "admitted_sessions": admitted, "warmup_sessions": admitted[:WARMUP],
            "evaluation_sessions": evaluation, "roll_sessions": roll_sessions, "snapshot": str(snap_path.relative_to(ROOT)),
            "sha256": sha(snap_path), "rows": len(snap), "calendar": str((A1 / "CALENDAR.csv").relative_to(ROOT)),
            "calendar_sha256": protocol["calendar"]["sha256"]}
    binding = {"id": ID, "protocol_sha256": PROTOCOL_SHA, "written_at": datetime.now(timezone.utc).isoformat(), "approval": APPROVAL,
               "label": "Admission binding before any outcome (gates G5, G6, G7).", "info": info, "gates": gates, "quality": quality,
               "roll_calendar": rolls.to_dict("records"), "raw_files": {p.name: sha(p) for p in sorted(RAW.glob("*.csv"))},
               "implementation": {p: sha(ROOT / p) for p in ("scripts/research/c1_a1_run.py", "src/backtest/futures_acquisition.py",
                                                               "reports/futures/trade_first/v1/engine.py", "tests/reference/fill_reference.py")}}
    (OUT / "ADMISSION.json").write_text(json.dumps(binding, indent=1, default=str) + "\n")
    reg = next(r for r in read_registry() if r.get("event_type") == "experiment_registration" and r.get("strategy_id") == ID)
    for gate, status, reason in (("L1_data_licence", "PASS", "Databento GLBX.MDP3; written terms on file (internal use §1.1; use ends at termination §9.3), accepted by the owner 2026-11-10"),
                                 ("G3_native_availability", "PASS", "native MNQZ3/H4/M4/U4/Z4 1-minute bars fetched and receipted"),
                                 ("G5_quality_warmup_sessions", "PASS", f"{len(defective)} defective regular sessions, max {worst} consecutive, {len(evaluation)} evaluation sessions"),
                                 ("G6_dataset_hash_binding", "PASS", f"ADMISSION.json sha256 {sha(OUT / 'ADMISSION.json')}"),
                                 ("G7_execution_definition", "PASS", "RTH adapter in scripts/research/c1_a1_run.py; frozen engine unchanged")):
        event = {"event_type": "experiment_gate_status", "strategy_id": ID, "experiment_id": reg["experiment_id"], "spec_sha256": PROTOCOL_SHA,
                 "gate": gate, "status": status, "reason": reason, "outcomes_generated": False,
                 "recorded_at": datetime.now(timezone.utc).isoformat(), "source": "scripts/research/c1_a1_run.py", "broker_execution_enabled": False}
        event["event_id"] = _hash({"event": "gate", "strategy": ID, "gate": gate, "status": status, "binding": sha(OUT / "ADMISSION.json")})
        append_event(event)
    events.record("dataset_admission", "DATA-DATABENTO-MNQ-C1-A1-v1-ADMISSION",
                  {"instrument": "MNQ", "for": ID, "admission_sha256": sha(OUT / "ADMISSION.json"), "snapshot_sha256": info["sha256"],
                   "admitted_sessions": len(admitted), "evaluation_sessions": len(evaluation), "roll_sessions": roll_sessions},
                  source="scripts/research/c1_a1_run.py")
    print(json.dumps({"admitted": len(admitted), "evaluation": len(evaluation), "defective_regular": defective,
                      "max_consecutive_defective": worst, "roll_sessions": roll_sessions, "snapshot_sha256": info["sha256"]}, indent=1))
    return 0


def bound() -> tuple[dict, dict, pd.DataFrame]:
    binding = json.loads((OUT / "ADMISSION.json").read_text())
    rows = [r for r in read_registry() if r.get("event_type") == "dataset_admission" and r.get("name") == "DATA-DATABENTO-MNQ-C1-A1-v1-ADMISSION"]
    if len(rows) != 1 or rows[0]["payload"]["admission_sha256"] != sha(OUT / "ADMISSION.json"):
        raise SystemExit("refused: ADMISSION.json differs from its registry binding")
    changed = [p for p, h in binding["implementation"].items() if sha(ROOT / p) != h]
    if changed:
        raise SystemExit(f"refused: implementation changed since admission: {changed}")
    info = binding["info"]
    if sha(ROOT / info["snapshot"]) != info["sha256"]:
        raise SystemExit("refused: snapshot changed")
    return binding, info, pd.read_pickle(ROOT / info["snapshot"])


def execute(engine, config, info, minute) -> dict:
    frames = engine.features(minute)
    signals = engine.signals("MNQ", config, minute, frames, info)
    out = {"signals": signals, "scenarios": {}}
    for slip in (1, 3):
        trades, decisions, sessions, equity, account = engine.run_config("MNQ", config, minute, signals, info, slip)
        m = engine.metrics(trades, sessions, equity, account)
        m["chronological_thirds"] = []                      # frozen run_market.py definition
        for part, idx in enumerate(np.array_split(np.arange(len(sessions)), 3), 1):
            sel = [sessions[i] for i in idx]
            days = {x["session"] for x in sel}
            tt = [r for r in trades if r["session"] in days]
            m["chronological_thirds"].append({"third": part, "start": sel[0]["session"], "end": sel[-1]["session"],
                                              "net_profit": sum(r["net_pnl"] for r in tt), "trades": len(tt)})
        m["rejection_counts"] = pd.Series([r["disposition"] for r in decisions], dtype=str).value_counts().to_dict()
        floors = {s["session"]: s["floor_start"] for s in sessions}
        m["minimum_intratrade_mll_buffer"] = min((row["minimum"] - floors[row["session"]] for row in equity), default=None)
        cum, first3000 = 0.0, None
        for r in trades:
            cum += r["net_pnl"]
            if first3000 is None and cum >= 3000:
                first3000 = r["session"]
        m["first_3000_profit_session_descriptive"] = first3000
        out["scenarios"][slip] = {"trades": trades, "decisions": decisions, "sessions": sessions, "metrics": m, "account_status": account.status}
    rng = np.random.default_rng(691)                         # frozen: 20,000 circular 10-session blocks of base daily P&L
    n, draws = len(info["evaluation_sessions"]), 20000
    starts = rng.integers(0, n, size=(draws, int(np.ceil(n / 10))))
    indices = ((starts[:, :, None] + np.arange(10)) % n).reshape(draws, -1)[:, :n]
    daily = np.array([s["net_pnl"] for s in out["scenarios"][1]["sessions"]])
    boot = daily[indices].mean(axis=1)
    out["base_mean_daily_net"] = float(daily.mean())
    out["base_mean_daily_net_ci95"] = [float(x) for x in np.quantile(boot, [.025, .975])]
    return out


def decide(res: dict) -> dict:
    s1, s3 = res["scenarios"][1]["metrics"], res["scenarios"][3]["metrics"]
    sample = all(m["trades"] >= MIN_TRADES and m["distinct_sessions"] >= MIN_DATES for m in (s1, s3))
    breach = any(res["scenarios"][k]["account_status"] != "SURVIVED" for k in (1, 3))
    buffer_ok = all((m["minimum_intratrade_mll_buffer"] or 0) > 0 for m in (s1, s3))
    thirds_ok = all(sum(t["net_profit"] > 0 for t in m["chronological_thirds"]) >= 2 for m in (s1, s3))
    checks = {"sample_minimums": sample, "ci_lower_above_0": res["base_mean_daily_net_ci95"][0] > 0,
              "base_pf_at_least_1_15": (s1["profit_factor"] or 0) >= 1.15, "net_positive_both": s1["net_profit"] > 0 and s3["net_profit"] > 0,
              "no_account_breach": not breach, "positive_intratrade_buffer_both": buffer_ok, "two_of_three_thirds_both": thirds_ok}
    if not sample:
        verdict = "INCONCLUSIVE"
    elif all(checks.values()):
        verdict = "SUPPORTED"
    elif s1["net_profit"] <= 0 or s3["net_profit"] <= 0 or breach:
        verdict = "NOT_SUPPORTED"
    else:
        verdict = "INCONCLUSIVE"
    return {"verdict": verdict, "checks": checks}


def summary(res: dict) -> dict:
    out = {"signals": len(res["signals"]), "base_mean_daily_net": res["base_mean_daily_net"], "base_mean_daily_net_ci95": res["base_mean_daily_net_ci95"]}
    for k, v in res["scenarios"].items():
        m = v["metrics"]
        out[f"slip{k}"] = {x: m[x] for x in ("trades", "distinct_sessions", "evaluated_sessions", "net_profit", "profit_factor", "average_expectancy",
                                             "average_net_r", "closed_trade_max_drawdown", "minute_close_max_drawdown", "intrabar_max_drawdown_upper_bound",
                                             "worst_losing_streak", "fees", "topstep_mll_status", "minimum_intratrade_mll_buffer", "chronological_thirds",
                                             "rejection_counts", "first_3000_profit_session_descriptive", "ambiguous_stop_target_bars")}
    return out


def run() -> int:
    preflight()
    binding, info, minute = bound()
    if (OUT / "RESULT.json").exists() or (OUT / "results").exists():
        raise SystemExit("refused: A1 has already run; it runs once")
    engine, config = load_frozen()
    res = execute(engine, config, info, minute)
    (OUT / "results").mkdir()
    for k, v in res["scenarios"].items():
        for name in ("trades", "decisions", "sessions"):
            pd.DataFrame(v[name]).to_csv(OUT / f"results/slip{k}_{name}.csv", index=False)
    pd.DataFrame(res["signals"]).to_csv(OUT / "results/signals.csv", index=False)
    d = decide(res)
    result = {"id": ID, "protocol_sha256": PROTOCOL_SHA, "admission_sha256": sha(OUT / "ADMISSION.json"), "ran_at": datetime.now(timezone.utc).isoformat(),
              "category": "frozen independent historical evaluation (not forward evidence); simulated IOC fills",
              **d, **summary(res), "files": {p.name: sha(p) for p in sorted((OUT / "results").glob("*.csv"))}}
    (OUT / "RESULT.json").write_text(json.dumps(result, indent=1, default=str) + "\n")
    print(json.dumps({k: result[k] for k in ("verdict", "checks", "base_mean_daily_net", "base_mean_daily_net_ci95")} |
                     {f"slip{k}": {x: result[f"slip{k}"][x] for x in ("trades", "net_profit", "profit_factor", "average_net_r", "topstep_mll_status")} for k in (1, 3)},
                     indent=1, default=str))
    return 0


def verify() -> int:
    binding, info, minute = bound()
    result = json.loads((OUT / "RESULT.json").read_text())
    engine, config = load_frozen()
    again = execute(engine, config, info, minute)
    fresh = json.loads(json.dumps(summary(again), default=str))
    checks = {"recomputed_identical": fresh == {k: result[k] for k in fresh},
              "decision_identical": decide(again)["verdict"] == result["verdict"]}
    for k in (1, 3):
        saved = pd.read_csv(OUT / f"results/slip{k}_trades.csv")
        mine = pd.DataFrame(again["scenarios"][k]["trades"])
        checks[f"slip{k}_trades_identical"] = len(saved) == len(mine) and bool(np.allclose(saved.net_pnl, mine.net_pnl))
    spec = importlib.util.spec_from_file_location("fill_reference", ROOT / "tests/reference/fill_reference.py")
    ref = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("fill_reference", ref)
    spec.loader.exec_module(ref)
    opens = {(r.session_end_date, pd.Timestamp(r.bar_start_et).isoformat()): r.open for r in minute.itertuples()}
    limits = {(s["session"], pd.Timestamp(s["signal_time"]).isoformat()): s["limit"] for s in again["signals"]}
    problems = []
    for k in (1, 3):
        for t in again["scenarios"][k]["trades"]:
            d, q = t["direction"], t["quantity"]
            gross = d * (t["exit"] - t["entry"]) * 2 * q
            if abs(gross - t["gross_pnl"]) > 1e-6 or abs(t["fees"] - 1.22 * q) > 1e-9 or abs(t["net_pnl"] - (gross - 1.22 * q)) > 1e-6:
                problems.append({"slip": k, "trade": t["entry_time"], "problem": "arithmetic"})
            o = opens.get((t["session"], pd.Timestamp(t["entry_time"]).isoformat()))
            if o is None:
                problems.append({"slip": k, "trade": t["entry_time"], "problem": "entry minute not in admitted bars"})
                continue
            limit = limits.get((t["session"], pd.Timestamp(t["signal_time"]).isoformat()))
            if limit is None or pd.Timestamp(t["entry_time"]) != pd.Timestamp(t["signal_time"]):
                problems.append({"slip": k, "trade": t["entry_time"], "problem": "no matching signal or entry not at the signal minute"})
                continue
            price, why = ref.ioc_entry(round(o / .25), d, round(t["initial_stop"] / .25), round(limit / .25), k)
            if price is None or price * .25 != t["entry"]:
                problems.append({"slip": k, "trade": t["entry_time"], "problem": f"IOC entry {price} vs {t['entry']} ({why})"})
    checks["arithmetic_and_ioc_entries"] = not problems
    verdict = "VERIFIED" if all(checks.values()) else "FAILED"
    (OUT / "VERIFICATION.json").write_text(json.dumps({"verdict": verdict, "checks": checks, "problems": problems[:50]}, indent=1) + "\n")
    print(json.dumps({"verdict": verdict, "checks": checks, "problems": problems[:5]}, indent=1))
    return 0 if verdict == "VERIFIED" else 1


def record() -> int:
    result, ver = json.loads((OUT / "RESULT.json").read_text()), json.loads((OUT / "VERIFICATION.json").read_text())
    if ver["verdict"] != "VERIFIED":
        raise SystemExit("refused: verification has not passed")
    record_spec_experiment_outcome(strategy_id=ID, spec_sha256=PROTOCOL_SHA, status="EXECUTED_VERIFIED", source="scripts/research/c1_a1_run.py",
                                   recorded_at=datetime.now(timezone.utc).isoformat(),
                                   outcome={k: result[k] for k in ("verdict", "checks", "base_mean_daily_net", "base_mean_daily_net_ci95", "slip1", "slip3", "signals")}
                                   | {"result_sha256": sha(OUT / "RESULT.json"), "verification_sha256": sha(OUT / "VERIFICATION.json")})
    events.record("research_decision", f"{ID}-DISPOSITION-1",
                  {"instrument": "MNQ", "verdict": result["verdict"], "checks": result["checks"], "result_sha256": sha(OUT / "RESULT.json"),
                   "consequence": f"{ORIGINAL} can never run on this window (protocol rule)"}, source="scripts/research/c1_a1_run.py")
    print("recorded A1 outcome and disposition")
    return 0


if __name__ == "__main__":
    step = sys.argv[1] if len(sys.argv) > 1 else ""
    raise SystemExit({"admit": admit, "run": run, "verify": verify, "record": record}.get(step, lambda: (_ for _ in ()).throw(SystemExit("usage: admit|run|verify|record")))())
