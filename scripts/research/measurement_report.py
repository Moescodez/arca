"""B1–B6 read-only measurement report. It uses saved ledgers only, opens no market data, makes no registry write and
runs no new trial.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/measurement_report.py [--no-backfill]

Writes reports/research/measurement_v1/REPORT.json.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

from src.research import deflated_sharpe as DS  # noqa: E402
from src.research import e_process as E  # noqa: E402
from src.research import effective_trials as N  # noqa: E402
from src.research import family_tests as F  # noqa: E402
from src.research import prop_pass_sim as P  # noqa: E402
from src.research import trial_returns as T  # noqa: E402
from src.research.experiment_registry import registry_multiple_testing  # noqa: E402

OUT = ROOT / "reports/research/measurement_v1/REPORT.json"
NOT_TRIALS = ("sample_ledgers", "trade_examples", "stress", "slip3", "controller/", "workbench/", "mcp_v1",
              "native_reconciliation", "diagnostics_v1", "equity")
MIN_TRADES = 20
# Families whose configurations were all run over one documented window (PROJECT_MAP data table).
KNOWN_WINDOWS = {"futures/trade_first/micro_extension_v1": ("2025-03-17", "2026-01-02"),
                 "futures/trade_first/v1": ("2025-03-17", "2026-01-02")}
C1_DEV = "reports/futures/trade_first/micro_extension_v1/results/MNQ/C1/slip1/trades.csv"
NOISEBAND_T1 = ("reports/research/noise_band_v1/RESULT.json", ".arms.T1.trades")


def primary_series(idx):
    """One entry per unique series: base-cost trial ledgers with at least MIN_TRADES trades."""
    seen, out = set(), []
    for e in idx["entries"]:
        tag = (e["source"] + " " + (e.get("json_path") or "")).lower()
        if any(x in tag for x in NOT_TRIALS) or e["trades"] < MIN_TRADES or e["series_sha256"] in seen:
            continue
        seen.add(e["series_sha256"])
        out.append(e)
    return out


def sharpe(xs):
    a = np.asarray(xs, float)
    return float(a.mean() / a.std(ddof=1)) if len(a) > 2 and a.std(ddof=1) > 0 else float("nan")


def find(idx, source, jpath=None):
    for e in idx["entries"]:
        if e["source"] == source and (jpath is None or e.get("json_path") == jpath):
            return e
    return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-backfill", action="store_true")
    args = ap.parse_args(argv)
    rep = {"created_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "label": "Read-only measurement on saved ledgers. No new trial, no market data, no registry write."}
    programme = int(registry_multiple_testing()["registered_trials"])

    # B1
    rep["B1_store"] = T.backfill() if not args.no_backfill else T.load_index()["summary"]
    idx = T.load_index()
    prim = primary_series(idx)
    fam = defaultdict(list)
    for e in prim:
        fam[e["family"]].append(e)
    rep["B1_store"].update({"primary_series": len(prim), "primary_families": len(fam), "registered_trials": programme,
                            "coverage_note": "Series are not one-to-one with registrations. Native TradingView runs, "
                                             "dollar-only ledgers (no R) and unsaved signal lists are gaps."})

    # B2
    shas = [e["series_sha256"] for e in prim]
    _, m = T.daily_matrix(shas)
    eff = N.effective_n(m)
    rep["B2_effective_n"] = {"all_primary": eff,
                             "programme_scaled_estimate": {
                                 "eigen": N.scaled_programme_n(programme, eff["n_trials"], eff["eigen_participation"]),
                                 "clusters": N.scaled_programme_n(programme, eff["n_trials"], eff["clusters_rho_0_5"])},
                             "by_family": {}}
    for f, es in sorted(fam.items()):
        if len(es) >= 2:
            _, fm = T.daily_matrix([e["series_sha256"] for e in es])
            rep["B2_effective_n"]["by_family"][f] = N.effective_n(fm)

    targets = {"MNQ-C1 development (2025, slip 1)": find(idx, C1_DEV),
               "NOISEBAND-NQ-v1 T1": find(idx, *NOISEBAND_T1)}
    for gf in ("futures/claude_research/gold_sessions_v1", "futures/claude_research/gold_mgc_phase1_v1",
               "futures/claude_research/gold_round_r1_v1"):
        es = [e for e in idx["entries"] if e["family"] == gf and not any(x in e["source"] for x in ("stress",))]
        if es:
            best = max(es, key=lambda e: sharpe([x for _, x in T.load_series(e["series_sha256"])]))
            targets[f"best of {gf.split('/')[-1]} ({len(es)} series)"] = best
    dsr = {}
    for name, e in targets.items():
        if not e:
            dsr[name] = {"note": "ledger not found in the store"}
            continue
        xs = [x for _, x in T.load_series(e["series_sha256"])]
        fam_es = fam.get(e["family"], [])
        fam_eff = rep["B2_effective_n"]["by_family"].get(e["family"], {})
        counts = {"family_stored_series": max(1, len(fam_es)),
                  "family_effective_eigen": max(1, round(fam_eff.get("eigen_participation", 1))),
                  "programme_effective_estimate": max(1, round(rep["B2_effective_n"]["programme_scaled_estimate"]["eigen"] or 1)),
                  "programme_registered": programme}
        r = DS.report_at_counts(xs, counts) if len(xs) >= 3 else {"note": "fewer than 3 trades"}
        dsr[name] = {"source": e["source"], "trades": len(xs), "mean_R": float(np.mean(xs)), "sharpe_per_trade": sharpe(xs),
                     "counts": counts, "dsr": {k: (v.get("deflated_sharpe_ratio") if isinstance(v, dict) else v)
                                               for k, v in r.items()} if isinstance(r, dict) else r}
    dsr["NOISEBAND-NQ-v1 T1"]["warning"] = "R unit ill-conditioned (RESULT_v1.md); Sharpe in R is not interpretable"
    dsr["MNQ-C1 development (2025, slip 1)"]["warning"] = ("in-sample: the ledger that selected C1; its independent NQ "
                                                           "2019-22 check gave -0.05R on 526 trades")
    rep["B2_dsr"] = dsr

    # B3
    b3 = {}
    for f, es in sorted(fam.items()):
        if len(es) < 4:
            continue
        dates, fm = T.daily_matrix([e["series_sha256"] for e in es])
        # A family is tested only if its configurations ran over one window: the overlap of their first-to-last trade
        # spans must cover at least half of the union span. Then NaN (no trade yet / any more) counts as flat (0).
        firsts, lasts = [e["first"] for e in es], [e["last"] for e in es]
        inter = [d for d in dates if max(firsts) <= d <= min(lasts)]
        known = KNOWN_WINDOWS.get(f)
        if known:
            keep = [known[0] <= d <= known[1] for d in dates]
            fm, dates = fm[keep], [d for d, k in zip(dates, keep) if k]
        elif len(inter) < 0.5 * len(dates):
            b3[f] = {"note": f"mixed windows: spans overlap on {len(inter)} of {len(dates)} trade dates; not one selection set"}
            continue
        if len(dates) < 120:
            b3[f] = {"note": f"only {len(dates)} trade dates"}
            continue
        try:
            b3[f] = {"configs": len(es), "dates": len(dates), "pbo": F.cscv_pbo(fm, s=16 if len(dates) >= 320 else 12),
                     "spa": F.reality_check_spa(fm, reps=1000), "stepm": F.stepm(fm, reps=1000)}
        except ValueError as exc:
            b3[f] = {"note": str(exc)}
    rep["B3_family_tests"] = b3

    # B5
    fwd = []
    try:
        from src.arca_intelligence import paper as PA
        jp = PA.FORWARD / "c1_s1" / "journal.jsonl"
        if jp.exists():
            for line in jp.read_text().splitlines():
                ev = json.loads(line).get("event", {})
                for k in ("net_r", "net_R", "r_multiple"):
                    if isinstance(ev.get(k), (int, float)):
                        fwd.append(float(ev[k]))
    except Exception as exc:  # never print forward files; report the class only
        rep["B5_error"] = type(exc).__name__
    rep["B5_shadow"] = {"MNQ-C1 forward v2 (c1_s1)": E.monitor(fwd),
                        "illustration_only: MNQ-C1 2025 development ledger replayed as if forward":
                            E.monitor([x for _, x in T.load_series(targets["MNQ-C1 development (2025, slip 1)"]["series_sha256"])])
                            if targets["MNQ-C1 development (2025, slip 1)"] else None,
                        "gold_F1_replay": "not wired: F1 is a magnitude forecast; bernoulli_e_process applies once its frozen hit definition is mapped"}

    # B6
    b6 = {}
    # NOISEBAND is excluded: its frozen R unit is ill-conditioned (RESULT_v1.md), so R x $risk has no meaning there.
    for name in ("MNQ-C1 development (2025, slip 1)",):
        e = targets.get(name)
        if e:
            b6[name] = P.with_baseline(T.load_series(e["series_sha256"]), sims=3000)
            b6[name]["warning"] = "in-sample development ledger; a pass rate here is an upper bound, not a forecast"
    rep["B6_prop_pass"] = b6

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(rep, indent=1, default=float))
    print(f"saved {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
