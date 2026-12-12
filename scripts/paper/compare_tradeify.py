#!/usr/bin/env python3
"""Compare Tradeify Select 50K / 100K / 300K (Flex and Daily) on one Arca paper-trade sequence. Offline; no account.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/paper/compare_tradeify.py \
        --journal reports/paper/c1_trade_reconciliation_v3/v2_slip1/journal.jsonl

The journal's own trades (entries, stops, exits, quantities) run unchanged through each account, in fixed-contract
and account-scaled modes, reported separately. Excursions come from the journal's own bar source: the hash-checked
development binding for a historical journal, the receipted collector bars for a forward one. A block bootstrap of
whole session blocks gives uncertainty. Output: <out>/RESULT.json and REPORT.md. Everything is a SIMULATION of rules
on paper trades; a historical sequence is consumed development data, never validation.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from src.backtest.replay_engine import MinuteData  # noqa: E402
from src.paper_execution import account_sim as sim  # noqa: E402
from src.paper_execution.report import build  # noqa: E402

SIZES, POLICIES, MODES = ("50K", "100K", "300K"), ("FLEX", "DAILY"), ("fixed", "scaled")
TICK = 0.25


def sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def bars_for(start: dict) -> dict[int, tuple[int, int]]:
    feed = start["feed"]
    if feed.get("kind") == "development_snapshot":
        path = ROOT / feed["snapshot"]
        if sha(path) != feed["sha256"]:
            raise SystemExit("development snapshot hash mismatch: refusing")
        data = MinuteData(pd.read_pickle(path))
    elif feed.get("kind") == "prospective_collector":
        sys.path.insert(0, str(ROOT / "scripts" / "paper"))
        from forward_eod import forward_sessions, load_raw  # noqa: E402
        from src.paper_execution.runner import minute_frame  # noqa: E402
        from src.research.prospective_futures_collector import _normalize  # noqa: E402
        from datetime import date
        frames = [_normalize(load_raw(r["contract"], r["session"]), r["contract"], date.fromisoformat(r["session"]))[0]
                  for r in forward_sessions(feed["product"])]
        data = minute_frame(pd.concat([f for f in frames if f is not None], ignore_index=True), feed["product"])
    else:
        raise SystemExit(f"refused: feed {feed.get('kind')!r} is not real market data")
    out = {}
    for i in range(data.n):
        m = data.bar(i)
        out[m.start_utc * 1000] = (round(m.high / TICK), round(m.low / TICK))
    return out


def summarise(results: list[dict]) -> dict:
    net = np.array([r["net_cash_cents"] for r in results]) / 100
    passed = [r for r in results if r["evaluations_passed"]]
    first = [r["first_pass_session_index"] for r in passed]
    return {"draws": len(results), "p_pass_any": round(len(passed) / len(results), 3),
            "median_sessions_to_first_pass": float(np.median(first)) if first else None,
            "p_any_payout": round(sum(r["payouts"] > 0 for r in results) / len(results), 3),
            "mean_cost_usd": round(float(np.mean([r["cost_cents"] for r in results])) / 100, 2),
            "mean_net_cash_usd": round(float(net.mean()), 2),
            "net_cash_usd_p5_p50_p95": [round(float(x), 2) for x in np.percentile(net, [5, 50, 95])],
            "p_net_cash_positive": round(float((net > 0).mean()), 3),
            "mean_failed_evaluations": round(float(np.mean([r["evaluations_failed"] for r in results])), 2),
            "mean_funded_failures": round(float(np.mean([r["funded_failures"] for r in results])), 2)}


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--journal", default="reports/paper/c1_trade_reconciliation_v3/v2_slip1/journal.jsonl")
    p.add_argument("--rules", default="configs/tradeify/select_rules_2026-11-10.json")
    p.add_argument("--out", default="reports/paper/tradeify_comparison_v1")
    p.add_argument("--draws", type=int, default=1000)
    p.add_argument("--block", type=int, default=5)
    p.add_argument("--seed", type=int, default=20261110)
    p.add_argument("--extra-slip-ticks", type=int, default=0)
    a = p.parse_args()
    journal, rules_path, out = ROOT / a.journal, ROOT / a.rules, ROOT / a.out
    report = build(journal)
    rows = [json.loads(line)["event"] for line in journal.read_text().splitlines()]
    start = next(e for e in rows if e["type"] == "RUN_STARTED")
    arm = next(iter(report["arms"]))
    roles = {e["session"]: e["role"] for e in rows if e["type"] == "SESSION"}
    sessions = sorted(d for d, r in roles.items() if r == "EVALUATION") or sorted(d for d, _ in report["arms"][arm]["end_of_day"])
    rules = sim.load_rules(rules_path)
    units = sim.units_from_journal(report, rows, arm, bars_for(start))
    result = {"label": "SIMULATION of Tradeify Select rules on Arca paper trades. Not validation, not a forecast.",
              "trade_source": {"journal": a.journal, "journal_sha256": sha(journal), "mode": report["mode"],
                               "category": report["category"], "arm": arm, "sessions": len(sessions),
                               "trades": len(units), "strategy_net_usd_at_arca_costs": report["arms"][arm]["stats"]["net_cents"] / 100},
              "rules": {"file": a.rules, "sha256": sha(rules_path), "retrieved": rules["retrieved"]},
              "settings": {"draws": a.draws, "block_sessions": a.block, "seed": a.seed,
                           "extra_slip_ticks": a.extra_slip_ticks, "scaled_risk": "max drawdown / 8 per trade",
                           "commission_cents_round_turn": rules["common"]["commission_cents_round_turn"]["MNQ"],
                           "payout_policy": "withdraw the maximum allowed at each eligible end of day"},
              "observed_path": {}, "resampled": {}}
    for mode in MODES:
        for size in SIZES:
            for policy in POLICIES:
                key = f"{mode}:{size}:{policy}"
                result["observed_path"][key] = sim.lifecycle(sessions, units, rules, size_label=size, policy=policy,
                                                             mode=mode, extra_slip_ticks=a.extra_slip_ticks)
                runs = [sim.lifecycle(s, t, rules, size_label=size, policy=policy, mode=mode,
                                      extra_slip_ticks=a.extra_slip_ticks)
                        for s, t in sim.block_resample(sessions, units, block=a.block, seed=a.seed, draws=a.draws)]
                result["resampled"][key] = summarise(runs)
                print(key, result["resampled"][key]["p_pass_any"], result["resampled"][key]["mean_net_cash_usd"], flush=True)
    out.mkdir(parents=True, exist_ok=True)
    (out / "RESULT.json").write_text(json.dumps(result, indent=2) + "\n")
    lines = [f"# Tradeify Select comparison: {result['label']}", "",
             f"Trades: {len(units)} from `{a.journal}` ({report['category']}), {len(sessions)} sessions. "
             f"Rules retrieved {rules['retrieved']}. {a.draws} block-bootstrap draws of {a.block}-session blocks, seed {a.seed}.", ""]
    for mode in MODES:
        lines += [f"## {mode} contracts", "",
                  "| Account | Observed: passes / evals failed / funded failures / payouts | Observed net cash | P(pass) | Median sessions to pass | P(any payout) | Mean net cash | Net cash p5 / p50 / p95 | P(net > 0) | Max DD use |",
                  "|---|---|---|---|---|---|---|---|---|---|"]
        for size in SIZES:
            for policy in POLICIES:
                o, r = result["observed_path"][f"{mode}:{size}:{policy}"], result["resampled"][f"{mode}:{size}:{policy}"]
                lines.append(f"| {size} {policy} | {o['evaluations_passed']} / {o['evaluations_failed']} / {o['funded_failures']} / {o['payouts']} "
                             f"| ${o['net_cash_cents'] / 100:,.2f} | {r['p_pass_any']} | {r['median_sessions_to_first_pass']} "
                             f"| {r['p_any_payout']} | ${r['mean_net_cash_usd']:,.2f} | {' / '.join(f'${x:,.0f}' for x in r['net_cash_usd_p5_p50_p95'])} "
                             f"| {r['p_net_cash_positive']} | {o['max_drawdown_utilisation']} |")
        lines.append("")
    (out / "REPORT.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
