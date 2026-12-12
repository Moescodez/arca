"""ARCA-SECTOR-RS-v1, development partition only (owner-approved 2026-11-15). Steps run once, in order:

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/sector_rs_v1.py register|acquire|run|record

register: experiment registration + dataset acquisition registration (before any data).
acquire:  Yahoo adjusted closes 1998-12-01 .. 2014-12-31 only, receipt and admission events (hashes, checks).
run:      the frozen rules in SPEC_v1.json; writes reports/research/sector_rs_v1/RESULT.json exclusively; refuses a rerun.
record:   experiment outcome linked to the spec digest. Nothing here trades; Evaluation A and Recent B are never fetched.
"""
from __future__ import annotations

import hashlib
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.research import sector_rs as S  # noqa: E402
from src.research.experiment_registry import append_event, read_registry, record_spec_experiment_outcome, register_experiment  # noqa: E402

ID = "ARCA-SECTOR-RS-v1"
SPEC = ROOT / "docs/research/sector_relative_strength/SPEC_v1.json"
DATA = ROOT / "data/historical/sector_rs_v1"
OUT = ROOT / "reports/research/sector_rs_v1"
ACQ = "DATA-YAHOO-SECTOR-RS-v1-DEV"
SECTORS = ["XLB", "XLE", "XLF", "XLI", "XLK", "XLP", "XLU", "XLV", "XLY"]
TICKERS = SECTORS + ["SPY", "QQQ", "^IRX"]
START, END_EXCL, DEV_START, DEV_END = "1998-12-01", "2015-01-01", "1999-07-01", "2014-12-31"
HORIZONS, PRIMARY = [1, 4, 8, 12], 4
COSTS = {"base": 0.0002, "stress": 0.0005}
N_RANDOM, SEED_RANDOM, N_BOOT, BLOCK, SEED_BOOT = 2000, 20261115, 5000, 3, 20261116


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _events(kind: str, **match) -> list:
    return [r for r in read_registry() if r.get("event_type") == kind and all(r.get(k) == v for k, v in match.items())]


def _check_spec() -> str:
    spec = json.loads(SPEC.read_text())
    doc = ROOT / spec["document"]
    if sha(doc) != spec["document_sha256"]:
        raise SystemExit("refused: spec document changed after freezing")
    return sha(SPEC)


def register() -> int:
    spec_sha = _check_spec()
    if _events("experiment_registration", strategy_id=ID):
        raise SystemExit("refused: already registered")
    ok = register_experiment(
        hypothesis="Discovery: top-3 sectors by trailing 126/21 return relative to SPY outperform an equal-weight 9-sector basket "
                   "at constant full exposure, beyond random sector selection and absolute momentum (Select Sector SPDRs, development 1999-2014).",
        strategy_id=ID, spec_sha256=spec_sha,
        parameters={"kind": "discovery", "plan_sha256": spec_sha, "holm_family": 4, "random_draws": N_RANDOM, "horizons_weeks": HORIZONS,
                    "primary_weeks": PRIMARY, "costs_per_side": COSTS, "falsification": "F1-F4 in SPEC_v1.json"},
        instrument="Select Sector SPDR ETFs (XLB XLE XLF XLI XLK XLP XLU XLV XLY) vs SPY", timeframe="1D",
        partition="development 1999-07-01..2014-12-31 (XLV/SPY previously examined for single-ETF timing by an external ChatGPT family; "
                  "cross-sectional sector test new to ARCA; 2015+ not fetched)",
        status="REGISTERED_BEFORE_DATA", timestamp=_now(), source=str(SPEC.relative_to(ROOT)))
    payload = {"approval": "Owner 2026-11-15 in Claude Code: 'Approved, register and run the sector RS development partition'",
               "provider": "Yahoo Finance via yfinance (free)", "tickers": TICKERS, "start": START, "end_exclusive": END_EXCL,
               "fields": "adjusted close (auto_adjust=True); ^IRX close", "max_bytes": 5_000_000, "spec_sha256": spec_sha,
               "not_requested": "any date after 2014-12-31"}
    acq = {"event_id": hashlib.sha256(ACQ.encode()).hexdigest(), "event_type": "dataset_acquisition_registration", "name": ACQ,
           "instrument": "Select Sector SPDRs, SPY, QQQ, ^IRX", "recorded_at": _now(), "payload": payload,
           "payload_sha256": hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest(),
           "source": str(Path(__file__).relative_to(ROOT)), "broker_execution_enabled": False}
    print("experiment registered" if ok else "experiment NOT appended", "|", "acquisition registered" if append_event(acq) else "acquisition already present")
    return 0


def acquire() -> int:
    _check_spec()
    if not _events("experiment_registration", strategy_id=ID) or not _events("dataset_acquisition_registration", name=ACQ):
        raise SystemExit("refused: register before acquiring")
    if DATA.exists() and any(DATA.iterdir()):
        raise SystemExit("refused: data already acquired")
    from src.research import storage_guard
    storage_guard.check(5, destination=DATA.parent)
    import yfinance as yf
    DATA.mkdir(parents=True, exist_ok=True)
    files = {}
    for t in TICKERS:
        h = yf.Ticker(t).history(start=START, end=END_EXCL, auto_adjust=True)
        if h.empty:
            raise SystemExit(f"acquisition failed: no rows for {t}")
        frame = pd.DataFrame({"date": [d.strftime("%Y-%m-%d") for d in h.index], "close": h["Close"].to_numpy()})
        if frame["date"].max() > DEV_END:
            raise SystemExit(f"refused: provider returned dates after {DEV_END} for {t}")
        path = DATA / f"{t.replace('^', '')}.csv"
        frame.to_csv(path, index=False, float_format="%.10g")
        files[t] = {"file": str(path.relative_to(ROOT)), "sha256": sha(path), "bytes": path.stat().st_size, "rows": len(frame),
                    "first": frame["date"].iloc[0], "last": frame["date"].iloc[-1]}
    payload = {"acquisition": ACQ, "files": files, "acquired_at": _now(), "total_bytes": sum(f["bytes"] for f in files.values())}
    receipt = {"event_id": hashlib.sha256(f"{ACQ}-receipt".encode()).hexdigest(), "event_type": "dataset_acquisition_receipt",
               "name": f"{ACQ}-receipt", "instrument": "Select Sector SPDRs, SPY, QQQ, ^IRX", "recorded_at": _now(), "payload": payload,
               "payload_sha256": hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest(),
               "source": str(Path(__file__).relative_to(ROOT)), "broker_execution_enabled": False}
    append_event(receipt)
    prices, checks = load(admit=True)
    adm = {"checks": checks, "status": "ADMITTED" if all(c["ok"] for c in checks) else "REJECTED", "files": {t: f["sha256"] for t, f in files.items()}}
    event = {"event_id": hashlib.sha256(f"{ACQ}-admission".encode()).hexdigest(), "event_type": "dataset_admission",
             "name": f"{ACQ}-ADMISSION", "instrument": "Select Sector SPDRs, SPY, QQQ, ^IRX", "recorded_at": _now(), "payload": adm,
             "payload_sha256": hashlib.sha256(json.dumps(adm, sort_keys=True).encode()).hexdigest(),
             "source": str(Path(__file__).relative_to(ROOT)), "broker_execution_enabled": False}
    append_event(event)
    for t, f in files.items():
        print(f"{t:5} rows {f['rows']:5} {f['first']}..{f['last']} {f['bytes']} B")
    print("admission:", adm["status"], [c["check"] for c in checks if not c["ok"]])
    return 0 if adm["status"] == "ADMITTED" else 1


def load(admit: bool = False):
    """Load the admitted files; with admit=True return the checks instead of enforcing a prior admission."""
    if not admit:
        receipt = _events("dataset_acquisition_receipt", name=f"{ACQ}-receipt")
        adm = _events("dataset_admission", name=f"{ACQ}-ADMISSION")
        if not receipt or not adm or adm[-1]["payload"]["status"] != "ADMITTED":
            raise SystemExit("refused: data not admitted")
        for t, f in receipt[-1]["payload"]["files"].items():
            if sha(ROOT / f["file"]) != f["sha256"]:
                raise SystemExit(f"refused: {t} changed since receipt")
    series = {t: pd.read_csv(DATA / f"{t.replace('^', '')}.csv", parse_dates=["date"]).set_index("date")["close"] for t in TICKERS}
    core = SECTORS + ["SPY"]
    first = max(series[t].index[0] for t in core)
    common = series["SPY"].index[series["SPY"].index >= first]
    checks = []
    same = all(series[t][series[t].index >= first].index.equals(common) for t in core)
    checks.append({"check": "9 sectors and SPY share one trading-date set from the latest first date", "ok": bool(same), "first": str(first.date()), "days": len(common)})
    finite = all(np.isfinite(series[t]).all() and (series[t] > 0).all() and series[t].index.is_monotonic_increasing and series[t].index.is_unique for t in TICKERS if t != "^IRX")
    checks.append({"check": "finite positive closes, unique ascending dates", "ok": bool(finite)})
    checks.append({"check": f"no date after {DEV_END}", "ok": all(series[t].index.max() <= pd.Timestamp(DEV_END) for t in TICKERS)})
    irx = series["^IRX"].reindex(common).ffill(limit=5)
    checks.append({"check": "^IRX covers every ETF date after forward-fill (max 5 days)", "ok": bool(irx.notna().all()), "missing": int(irx.isna().sum())})
    prices = pd.DataFrame({t: series[t].reindex(common) for t in core + ["QQQ"]})
    prices["CASH_IRX"] = irx
    return prices, checks


def analyse(prices: pd.DataFrame) -> dict:
    dates = prices.index
    sec = prices[SECTORS].to_numpy()
    irx = prices["CASH_IRX"]
    result = {"horizons": {}}
    for h in HORIZONS:
        sched = S.schedule(dates, DEV_START, DEV_END, h)
        P = len(sched)
        rets = np.array([[sec[x, i] / sec[e, i] - 1 for i in range(9)] + [irx_ret] for (j, e, x), irx_ret
                         in ((s, S.cash_return(irx, s[1], s[2])) for s in sched)])          # (P, 10): 9 sectors + cash
        w_top, w_ew, w_abs, rs_pair = [], [], [], []
        for (j, e, x) in sched:
            rs, own = S.relative_strength(prices, SECTORS, j)
            w_top.append(np.append(S.top_k(rs), 0.0))
            w_ew.append(np.append(np.full(9, 1 / 9), 0.0))
            pos = (own > 0).astype(float) / 9
            w_abs.append(np.append(pos, 1 - pos.sum()))
            rs_pair.append(rs[SECTORS.index("XLV")] - rs[SECTORS.index("XLK")])
        mask = np.append(np.ones(9), 0.0)
        rng = np.random.default_rng(SEED_RANDOM)  # spec: seed 20261115
        w_rand = np.zeros((P, N_RANDOM, 10))
        for p in range(P):
            picks = np.argsort(rng.random((N_RANDOM, 9)), axis=1)[:, :3]
            np.put_along_axis(w_rand[p], picks, 1 / 3, axis=1)
        spy = np.array([prices["SPY"].iloc[x] / prices["SPY"].iloc[e] - 1 for (j, e, x) in sched])
        qqq = np.array([prices["QQQ"].iloc[x] / prices["QQQ"].iloc[e] - 1 for (j, e, x) in sched])
        xlv = rets[:, SECTORS.index("XLV")]
        cell = {"periods": P, "first_signal": str(dates[sched[0][0]].date()), "last_exit": str(dates[sched[-1][2]].date()), "costs": {}}
        for name, c in COSTS.items():
            top = S.run_portfolios(np.array(w_top)[:, None, :], rets, c, mask)[:, 0]
            ew = S.run_portfolios(np.array(w_ew)[:, None, :], rets, c, mask)[:, 0]
            ab = S.run_portfolios(np.array(w_abs)[:, None, :], rets, c, mask)[:, 0]
            rand = S.run_portfolios(w_rand, rets, c, mask)
            ex = top - ew
            rand_ex = (rand - ew[:, None]).mean(axis=0)
            k = int((rand_ex >= ex.mean() - 1e-15).sum())
            per_year = 52 / h
            cell["costs"][name] = {
                "mean_top3": float(top.mean()), "mean_ew": float(ew.mean()), "mean_excess": float(ex.mean()),
                "excess_annualized_pct": float(ex.mean() * per_year * 100), "hit_rate": float((ex > 0).mean()),
                "t_naive": float(ex.mean() / (ex.std(ddof=1) / math.sqrt(P))), "tracking_error_per_period": float(ex.std(ddof=1)),
                "bootstrap": S.stationary_bootstrap_ci(ex, BLOCK, N_BOOT, SEED_BOOT),
                "random": {"mean_excess_mean": float(rand_ex.mean()), "median": float(np.median(rand_ex)), "p95": float(np.quantile(rand_ex, .95)),
                           "at_least_actual": k, "p": (1 + k) / (N_RANDOM + 1)},
                "mean_absmom": float(ab.mean()), "top3_minus_absmom": float((top - ab).mean()),
                "top3_annualized_pct": float(top.mean() * per_year * 100), "ew_annualized_pct": float(ew.mean() * per_year * 100)}
        pair = np.sign(np.array(rs_pair)) * (rets[:, SECTORS.index("XLV")] - rets[:, SECTORS.index("XLK")])
        cell["benchmarks_gross"] = {"spy_mean": float(spy.mean()), "qqq_mean": float(np.nanmean(qqq)), "xlv_mean": float(xlv.mean())}
        cell["secondary_xlv_xlk_exploratory"] = {"mean": float(pair.mean()), "hit_rate": float((pair > 0).mean()),
                                                 "bootstrap": S.stationary_bootstrap_ci(pair, BLOCK, N_BOOT, SEED_BOOT)}
        cell["_series"] = {"top_base": S.run_portfolios(np.array(w_top)[:, None, :], rets, COSTS["base"], mask)[:, 0].tolist(),
                           "ew_base": S.run_portfolios(np.array(w_ew)[:, None, :], rets, COSTS["base"], mask)[:, 0].tolist(),
                           "w_top": [list(map(float, w)) for w in w_top]}
        result["horizons"][str(h)] = cell
    holm = S.holm({h: result["horizons"][h]["costs"]["stress"]["random"]["p"] for h in result["horizons"]})
    for h, v in holm.items():
        result["horizons"][h]["holm_p_stress"] = v
    pc = result["horizons"][str(PRIMARY)]
    f = {"F1": pc["costs"]["base"]["mean_excess"] <= 0, "F2": pc["holm_p_stress"] > 0.05,
         "F3": pc["costs"]["base"]["top3_minus_absmom"] <= 0, "F4": pc["costs"]["stress"]["mean_excess"] <= 0}
    result["falsification"] = f
    result["verdict"] = "DEVELOPMENT FAIL" if any(f.values()) else "DEVELOPMENT PASS (exploratory discovery; Evaluation A requires owner review)"
    return result


def independent_check(prices: pd.DataFrame, cell: dict) -> list:
    """Recompute the primary top-3 and EW base-cost series with plain Python loops; compare."""
    dates = prices.index
    sched = S.schedule(dates, DEV_START, DEV_END, PRIMARY)
    held, top_net, ew_net = {}, [], []
    held_ew = {}
    for (j, e, x) in sched:
        own = {t: prices[t].iloc[j - 21] / prices[t].iloc[j - 147] - 1 for t in SECTORS}
        chosen = sorted(SECTORS, key=lambda t: (-own[t], SECTORS.index(t)))[:3]
        r = {t: prices[t].iloc[x] / prices[t].iloc[e] - 1 for t in SECTORS}
        for target, store, out in (({t: 1 / 3 for t in chosen}, held, top_net), ({t: 1 / 9 for t in SECTORS}, held_ew, ew_net)):
            turnover = sum(abs(target.get(t, 0) - store.get(t, 0)) for t in SECTORS)
            gross = sum(target.get(t, 0) * r[t] for t in SECTORS)
            out.append(gross - COSTS["base"] * turnover)
            store.clear()
            store.update({t: target.get(t, 0) * (1 + r[t]) / (1 + gross) for t in SECTORS})
    bad = []
    if len(top_net) != len(cell["_series"]["top_base"]) or max(abs(a - b) for a, b in zip(top_net, cell["_series"]["top_base"])) > 1e-12:
        bad.append("top3 base series differs")
    if max(abs(a - b) for a, b in zip(ew_net, cell["_series"]["ew_base"])) > 1e-12:
        bad.append("EW base series differs")
    return bad


def run() -> int:
    spec_sha = _check_spec()
    if not _events("experiment_registration", strategy_id=ID):
        raise SystemExit("refused: register before reading data")
    target = OUT / "RESULT.json"
    if target.exists():
        raise SystemExit("refused: RESULT.json exists; the development partition runs once")
    prices, _ = load()
    res = analyse(prices)
    mismatches = independent_check(prices, res["horizons"][str(PRIMARY)])
    for cell in res["horizons"].values():
        cell.pop("_series")
    receipt = _events("dataset_acquisition_receipt", name=f"{ACQ}-receipt")[-1]
    doc = {"id": ID, "stage": "DEVELOPMENT partition, discovery; validates nothing", "spec_sha256": spec_sha,
           "data_receipt_event": receipt["event_id"], "partition": f"{DEV_START}..{DEV_END}", **res,
           "independent_check_mismatches": mismatches, "written_at": _now()}
    from src.research import storage_guard
    storage_guard.check(.05, destination=OUT)
    OUT.mkdir(parents=True, exist_ok=True)
    with target.open("x", encoding="utf-8") as fh:
        fh.write(json.dumps(doc, indent=1) + "\n")
    for h, cell in res["horizons"].items():
        for name, c in cell["costs"].items():
            print(f"h={h:>2}w {name:6} n={cell['periods']:4} excess {c['mean_excess'] * 100:+.3f}%/period ({c['excess_annualized_pct']:+.2f}%/yr) "
                  f"hit {c['hit_rate']:.2f} CI90 [{c['bootstrap']['ci90'][0] * 100:+.3f},{c['bootstrap']['ci90'][1] * 100:+.3f}] "
                  f"random p {c['random']['p']:.3f} | top3-absmom {c['top3_minus_absmom'] * 100:+.3f}%")
        print(f"       Holm p (stress) {cell['holm_p_stress']:.3f} | XLV-XLK pair (exploratory) {cell['secondary_xlv_xlk_exploratory']['mean'] * 100:+.3f}%/period")
    print("falsification:", res["falsification"], "| verdict:", res["verdict"], "| independent check:", mismatches or "match")
    print("sha256", sha(target))
    return 1 if mismatches else 0


def record() -> int:
    spec_sha = _check_spec()
    path = OUT / "RESULT.json"
    doc = json.loads(path.read_text())
    pc = doc["horizons"][str(PRIMARY)]
    outcome = {"file": str(path.relative_to(ROOT)), "file_sha256": sha(path), "verdict": doc["verdict"], "falsification": doc["falsification"],
               "primary_4w": {"periods": pc["periods"], "excess_base": pc["costs"]["base"]["mean_excess"],
                              "excess_stress": pc["costs"]["stress"]["mean_excess"], "random_p_stress": pc["costs"]["stress"]["random"]["p"],
                              "holm_p_stress": pc["holm_p_stress"], "top3_minus_absmom_base": pc["costs"]["base"]["top3_minus_absmom"]},
               "stage": "development partition; discovery; validates nothing"}
    ok = record_spec_experiment_outcome(strategy_id=ID, spec_sha256=spec_sha, outcome=outcome,
                                        status=doc["verdict"].split(" (")[0].replace(" ", "_"), source=str(Path(__file__).relative_to(ROOT)), recorded_at=_now())
    print("outcome appended" if ok else "outcome already present")
    return 0


if __name__ == "__main__":
    steps = {"register": register, "acquire": acquire, "run": run, "record": record}
    if len(sys.argv) != 2 or sys.argv[1] not in steps:
        raise SystemExit(__doc__)
    raise SystemExit(steps[sys.argv[1]]())
