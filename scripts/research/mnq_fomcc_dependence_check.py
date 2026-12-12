"""TF-MNQ-FOMCC-v1: supplementary verification of the run's trading economics under within-cycle dependence.

Pre-specified on 2026-11-13 before the run (committed ahead of the 10:30 ET slot). It reads only the run's own outputs
(reports/research/mnq_fomcc_v1/run/*/report.json and RESULT.json); it opens no price data, registers nothing, and never
changes the frozen verdict, which stays the one in RESULT.json (src.paper_execution.forward_stats.evaluate).

What it adds, per arm (PRIMARY = EVEN 1 tick, STRESS = EVEN 3 ticks, CONTROL = ODD, ALL = every eligible session):
1. Rebuild: each trade's gross, net and R from its fills, stop and fees, independent of the engine's report code.
   gross_cents = (exit_fill - entry_fill) * side * tick_value_cents * quantity; net = gross - fees;
   R = net / ((entry_fill - stop) * side * tick_value_cents * quantity). Mismatches are counted and listed.
2. Economics: trades, fills/signals, gross, fees, slippage ticks and dollars, net, expectancy ($ and R), win rate,
   profit factor, max closed-trade drawdown, by year.
3. Benchmark: ALL (same rules, every eligible session) as the intraday beta benchmark; EVEN - ALL and EVEN - ODD.
4. Uncertainty, 20,000 draws, seed 20261113, one-sided 95% (5th percentile):
   a. i.i.d. bootstrap over trades (ignores dependence; shown for comparison only);
   b. CLUSTER bootstrap over FOMC inter-meeting periods (cluster = sessions from statement day k, inclusive,
      to statement day k+1, exclusive) - the pre-specified dependence-robust interval;
   c. cluster bootstrap over ISO weeks;
   d. cluster-robust t (CR1) with G-1 degrees of freedom, as an analytic cross-check;
   e. intra-cluster correlation (one-way ANOVA estimator), mean cluster size, design effect and effective n.
   For the contrast, clusters are resampled jointly for EVEN and ODD (trade-weighted means), plus a paired version:
   the mean over cycles of (mean EVEN - mean ODD within the cycle), using cycles that hold both arms.
5. Supplementary label (does not override the frozen verdict):
   DEPENDENCE_ROBUST if the cycle-cluster 5th percentile of PRIMARY mean net R > 0 AND the cycle-cluster 5th
   percentile of the trade-weighted EVEN - ODD mean net (USD) > 0; otherwise NOT_ROBUST_TO_CYCLE_DEPENDENCE.

Usage: OMP_NUM_THREADS=1 .venv/bin/python scripts/research/mnq_fomcc_dependence_check.py [--run-dir DIR] [--out DIR]
"""
from __future__ import annotations

import argparse
import bisect
import hashlib
import json
import sys
from collections import defaultdict
from datetime import date, datetime, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from fractions import Fraction  # noqa: E402

from src.research import mnq_fomcc as F  # noqa: E402
from src.research.mnq_imom import reward_label  # noqa: E402

DRAWS, SEED, ALPHA = 20_000, 20261113, 0.05
ROLES = {"PRIMARY": "e_even_s1", "STRESS": "e_even_s3", "CONTROL": "e_odd_s1", "ALL": "e_all_s1"}


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def load_trades(run_dir: Path, spec: dict) -> tuple[dict[str, list[dict]], dict[str, dict]]:
    """Closed trades per role from each run's report.json (the arm whose reward matches the trial), plus signal counts."""
    trades, signals = {}, {}
    for role, run_name in ROLES.items():
        trial = f"{spec['id']}-{role}"
        reward = spec["trials"][trial]["reward"]
        report = json.loads((run_dir / run_name / "report.json").read_text())
        arm = report["arms"][f"{spec['id']}:{run_name}:{reward_label(Fraction(reward))}"]
        trades[role] = [t for t in arm["trades"] if t["exit_kind"] != "OPEN"]
        signals[role] = dict(report.get("signals") or {})
    return trades, signals


def rebuild(t: dict, tick_value_cents: int) -> dict:
    q = int(t["quantity"])
    gross = (int(t["exit_fill"]) - int(t["entry_fill"])) * int(t["side"]) * tick_value_cents * q
    net = gross - int(t["fees_cents"])
    risk = (int(t["entry_fill"]) - int(t["stop"])) * int(t["side"]) * tick_value_cents * q
    return {"session": t["session"], "gross_cents": gross, "net_cents": net, "fees_cents": int(t["fees_cents"]),
            "r": net / risk if risk > 0 else float("nan"),
            "ok": gross == int(t["gross_cents"]) and net == int(t["net_cents"])
                  and abs((net / risk if risk > 0 else 0) - float(t.get("r_multiple_float") or 0)) < 1e-3}


def cycle_of(session: str, days: list[str]) -> str | None:
    """Inter-meeting period: the last statement day on or before the session."""
    i = bisect.bisect_right(days, session)
    return days[i - 1] if i > 0 else None


def week_of(session: str) -> str:
    y, w, _ = date.fromisoformat(session).isocalendar()
    return f"{y}-W{w:02d}"


def max_drawdown(values: list[float]) -> float:
    eq = np.cumsum(values) if values else np.array([0.0])
    return float(np.max(np.maximum.accumulate(np.concatenate([[0.0], eq]))[1:] - eq)) if len(values) else 0.0


def economics(rows: list[dict], signals: dict, slip_ticks: int, tick_value_cents: int) -> dict:
    """Slippage is embedded in exit fills (every exit is a market fill; entries are resting limits), so its cost is
    slip_ticks per trade by the spec; the engine's per-trade slippage fields are not used."""
    n = len(rows)
    net = [r["net_cents"] / 100 for r in rows]
    gross = [r["gross_cents"] / 100 for r in rows]
    wins, losses = sum(x for x in net if x > 0), -sum(x for x in net if x < 0)
    by_year = defaultdict(list)
    for r in rows:
        by_year[r["session"][:4]].append(r["net_cents"] / 100)
    traded = signals.get("traded")
    slippage = n * slip_ticks * tick_value_cents / 100
    return {"trades": n, "signals_traded": traded, "fill_rate": (n / traded) if traded else None,
            "gross_before_slippage_usd": round(sum(gross) + slippage, 2), "slippage_usd_by_spec": round(slippage, 2),
            "gross_usd": round(sum(gross), 2), "fees_usd": round(sum(r["fees_cents"] for r in rows) / 100, 2),
            "total_costs_usd": round(slippage + sum(r["fees_cents"] for r in rows) / 100, 2), "net_usd": round(sum(net), 2),
            "mean_gross_usd": float(np.mean(gross)) if n else None, "mean_net_usd": float(np.mean(net)) if n else None,
            "mean_net_r": float(np.nanmean([r["r"] for r in rows])) if n else None,
            "win_rate": float(np.mean([x > 0 for x in net])) if n else None,
            "profit_factor": (wins / losses) if losses else None, "max_closed_trade_drawdown_usd": round(max_drawdown(net), 2),
            "by_year": {y: {"trades": len(v), "net_usd": round(sum(v), 2)} for y, v in sorted(by_year.items())}}


def _clusters(rows: list[dict], key) -> dict[str, list[dict]]:
    out = defaultdict(list)
    for r in rows:
        out[key(r["session"])].append(r)
    return dict(out)


def cluster_boot(rows: list[dict], key, field: str, rng) -> np.ndarray:
    groups = list(_clusters(rows, key).values())
    sums = np.array([sum(r[field] for r in g) for g in groups], dtype=float)
    sizes = np.array([len(g) for g in groups], dtype=float)
    idx = rng.integers(0, len(groups), size=(DRAWS, len(groups)))
    return sums[idx].sum(axis=1) / sizes[idx].sum(axis=1)


def iid_boot(values: list[float], rng) -> np.ndarray:
    v = np.asarray(values, dtype=float)
    return v[rng.integers(0, len(v), size=(DRAWS, len(v)))].mean(axis=1)


def cr1_t(rows: list[dict], key, field: str) -> dict:
    """Cluster-robust standard error of the mean (CR1) and the one-sided lower bound with t(G-1)."""
    from scipy import stats

    groups = list(_clusters(rows, key).values())
    y = np.array([r[field] for r in rows], dtype=float)
    mu, n, g = y.mean(), len(y), len(groups)
    s = np.array([sum(r[field] - mu for r in grp) for grp in groups])
    var = (g / (g - 1)) * (s ** 2).sum() / n ** 2 if g > 1 else float("nan")
    se = float(np.sqrt(var))
    tcrit = float(stats.t.ppf(1 - ALPHA, g - 1)) if g > 1 else float("nan")
    return {"mean": float(mu), "se": se, "clusters": g, "t": float(mu / se) if se else None, "lower_95_one_sided": float(mu - tcrit * se)}


def icc(rows: list[dict], key, field: str) -> dict:
    groups = [np.array([r[field] for r in g], dtype=float) for g in _clusters(rows, key).values()]
    k, n = len(groups), sum(len(g) for g in groups)
    if k < 2 or n <= k:
        return {"icc": None}
    grand = np.concatenate(groups).mean()
    msb = sum(len(g) * (g.mean() - grand) ** 2 for g in groups) / (k - 1)
    msw = sum(((g - g.mean()) ** 2).sum() for g in groups) / (n - k)
    m0 = (n - sum(len(g) ** 2 for g in groups) / n) / (k - 1)
    rho = float((msb - msw) / (msb + (m0 - 1) * msw)) if (msb + (m0 - 1) * msw) else None
    mbar = n / k
    deff = 1 + (mbar - 1) * rho if rho is not None else None
    return {"icc": rho, "clusters": k, "mean_cluster_size": mbar, "design_effect": deff,
            "effective_n": (n / deff) if deff and deff > 0 else None}


def pct(a: np.ndarray, q: float) -> float:
    return float(np.nanpercentile(a, q))


def uncertainty(rows: list[dict], days: list[str], seed_offset: int) -> dict:
    out = {}
    for field, label in (("net_usd", "mean_net_usd"), ("r", "mean_net_r")):
        rr = [{**r, "net_usd": r["net_cents"] / 100} for r in rows]
        rng = np.random.default_rng(SEED + seed_offset)
        iid = iid_boot([r[field] for r in rr], rng)
        cyc = cluster_boot(rr, lambda s: cycle_of(s, days), field, rng)
        wk = cluster_boot(rr, week_of, field, rng)
        out[label] = {"iid_p5": pct(iid, 5), "cycle_cluster_p5": pct(cyc, 5), "cycle_cluster_ci90": [pct(cyc, 5), pct(cyc, 95)],
                      "week_cluster_p5": pct(wk, 5), "cr1_cycle": cr1_t(rr, lambda s: cycle_of(s, days), field),
                      "cr1_week": cr1_t(rr, week_of, field)}
    rr = [{**r, "net_usd": r["net_cents"] / 100} for r in rows]
    out["icc_cycle"] = icc(rr, lambda s: cycle_of(s, days), "net_usd")
    out["icc_week"] = icc(rr, week_of, "net_usd")
    return out


def contrast(even: list[dict], odd: list[dict], days: list[str]) -> dict:
    key = lambda s: cycle_of(s, days)  # noqa: E731
    ce, co = _clusters(even, key), _clusters(odd, key)
    cycles = sorted(set(ce) | set(co))
    se = np.array([sum(r["net_cents"] for r in ce.get(c, [])) / 100 for c in cycles])
    ne = np.array([len(ce.get(c, [])) for c in cycles], dtype=float)
    so = np.array([sum(r["net_cents"] for r in co.get(c, [])) / 100 for c in cycles])
    no = np.array([len(co.get(c, [])) for c in cycles], dtype=float)
    rng = np.random.default_rng(SEED + 99)
    idx = rng.integers(0, len(cycles), size=(DRAWS, len(cycles)))
    with np.errstate(invalid="ignore", divide="ignore"):
        boot = se[idx].sum(1) / ne[idx].sum(1) - so[idx].sum(1) / no[idx].sum(1)
    both = [c for c in cycles if c in ce and c in co]
    d = np.array([np.mean([r["net_cents"] / 100 for r in ce[c]]) - np.mean([r["net_cents"] / 100 for r in co[c]]) for c in both])
    pb = d[rng.integers(0, len(d), size=(DRAWS, len(d)))].mean(1) if len(d) else np.array([np.nan])
    point = float(se.sum() / ne.sum() - so.sum() / no.sum()) if ne.sum() and no.sum() else None
    wk = lambda s: week_of(s)  # noqa: E731
    we, wo = _clusters(even, wk), _clusters(odd, wk)
    weeks = sorted(set(we) | set(wo))
    wse = np.array([sum(r["net_cents"] for r in we.get(w, [])) / 100 for w in weeks]); wne = np.array([len(we.get(w, [])) for w in weeks], float)
    wso = np.array([sum(r["net_cents"] for r in wo.get(w, [])) / 100 for w in weeks]); wno = np.array([len(wo.get(w, [])) for w in weeks], float)
    widx = rng.integers(0, len(weeks), size=(DRAWS, len(weeks)))
    with np.errstate(invalid="ignore", divide="ignore"):
        wboot = wse[widx].sum(1) / wne[widx].sum(1) - wso[widx].sum(1) / wno[widx].sum(1)
    return {"even_minus_odd_mean_net_usd": point, "cycles": len(cycles), "cycle_cluster_p5": pct(boot, 5),
            "cycle_cluster_ci90": [pct(boot, 5), pct(boot, 95)], "week_cluster_p5": pct(wboot, 5),
            "paired_within_cycle": {"cycles_with_both": len(both), "mean_difference_usd": float(d.mean()) if len(d) else None,
                                    "p5": pct(pb, 5)}}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-dir", default=str(ROOT / "reports/research/mnq_fomcc_v1/run"))
    ap.add_argument("--out", default=str(ROOT / "reports/research/mnq_fomcc_v1"))
    a = ap.parse_args(argv)
    run_dir, out = Path(a.run_dir), Path(a.out)
    result_path = run_dir / "RESULT.json"
    spec, spec_sha = F.load_spec(F.SPEC)
    days = F.statement_days()
    tv = spec["data"]["stage_E"]["economics"]["tick_value_cents"]
    raw, signals = load_trades(run_dir, spec)
    rebuilt = {role: [rebuild(t, tv) for t in ts] for role, ts in raw.items()}
    mismatches = {role: [r["session"] for r in rows if not r["ok"]] for role, rows in rebuilt.items()}
    econ = {role: economics(rows, signals[role], int(spec["runs"][ROLES[role]]["slip"]), tv) for role, rows in rebuilt.items()}
    # empirical slippage check: same sessions, STRESS (3 ticks) against PRIMARY (1 tick); expected 2 ticks worse per exit
    p_by = {t["session"]: t for t in raw["PRIMARY"]}
    gaps = [(int(p_by[t["session"]]["exit_fill"]) - int(t["exit_fill"])) * int(t["side"]) for t in raw["STRESS"]
            if t["session"] in p_by and t["exit_kind"] == p_by[t["session"]]["exit_kind"]]
    slippage_check = {"matched_trades": len(gaps), "mean_extra_ticks_stress_vs_primary": float(np.mean(gaps)) if gaps else None,
                      "expected": int(spec["runs"][ROLES["STRESS"]]["slip"]) - int(spec["runs"][ROLES["PRIMARY"]]["slip"])}
    unc = {role: uncertainty(rows, days, k) for k, (role, rows) in enumerate(rebuilt.items()) if rows}
    con = contrast(rebuilt["PRIMARY"], rebuilt["CONTROL"], days)
    primary_r_p5 = unc.get("PRIMARY", {}).get("mean_net_r", {}).get("cycle_cluster_p5")
    robust = (primary_r_p5 is not None and primary_r_p5 > 0 and con["cycle_cluster_p5"] is not None and con["cycle_cluster_p5"] > 0)
    frozen = json.loads(result_path.read_text()) if result_path.exists() else None
    body = {
        "id": spec["id"], "kind": "SUPPLEMENTARY_DEPENDENCE_CHECK (pre-specified; does not change the frozen verdict)",
        "script_sha256": _sha(Path(__file__)), "spec_sha256": spec_sha,
        "result_sha256": _sha(result_path) if result_path.exists() else None,
        "frozen_verdict": (frozen or {}).get("verdict"), "frozen_label": (frozen or {}).get("label"),
        "data_class": (frozen or {}).get("class"), "rebuild_mismatches": mismatches,
        "economics": econ, "slippage_check": slippage_check,
        "benchmark": {"even_minus_all_mean_net_usd": (econ["PRIMARY"]["mean_net_usd"] or 0) - (econ["ALL"]["mean_net_usd"] or 0)
                      if econ["PRIMARY"]["trades"] and econ["ALL"]["trades"] else None},
        "uncertainty": unc, "contrast": con,
        "supplementary_label": "DEPENDENCE_ROBUST" if robust else "NOT_ROBUST_TO_CYCLE_DEPENDENCE",
        "written_at": datetime.now(timezone.utc).isoformat(),
    }
    out.mkdir(parents=True, exist_ok=True)
    target = out / "DEPENDENCE_CHECK.json"
    target.write_text(json.dumps(body, indent=1, default=str) + "\n")
    print(json.dumps({"frozen_verdict": body["frozen_verdict"], "supplementary_label": body["supplementary_label"],
                      "rebuild_mismatches": {k: len(v) for k, v in mismatches.items()},
                      "primary": {k: econ["PRIMARY"][k] for k in ("trades", "net_usd", "mean_net_usd", "mean_net_r")},
                      "contrast": {k: con[k] for k in ("even_minus_odd_mean_net_usd", "cycle_cluster_p5")},
                      "written": str(target), "sha256": _sha(target)}, indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
