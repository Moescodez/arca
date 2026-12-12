"""Daily forward-paper report for MNQ-C1, built only from the journals' reports, the evaluation and the account view.

Three views that never mix:
- **Strategy**: does C1 show positive expectancy after costs? Primary arm, secondaries, control, stress, and the
  pre-registered verdict (SUPPORTED_EDGE / NO_SUPPORTED_EDGE / INSUFFICIENT_EVIDENCE).
- **Execution**: does the simulation behave? Signals, refusals by reason, cancellations, slippage, partial fills,
  duplicates, risk events, halts, refused sessions, collection lag and backfill.
- **Account**: the same primary trades under Tradeify Select rules (a simulation; a larger allowance is not edge).
Deterministic: the same journals give the same report. Processing wall time lives only in PROCESSING_LOG.jsonl.
"""
from __future__ import annotations

from src.paper_execution.runner import reward_label


def _r_ratio(trades: list[dict]) -> float | None:
    wins = [t["r_multiple_float"] for t in trades if t.get("r_multiple_float") is not None and t["net_cents"] > 0]
    losses = [t["r_multiple_float"] for t in trades if t.get("r_multiple_float") is not None and t["net_cents"] <= 0]
    if not wins or not losses:
        return None
    return round((sum(wins) / len(wins)) / abs(sum(losses) / len(losses)), 3)


def _arm_view(arm: dict) -> dict:
    s = arm["stats"]
    closed = [t for t in arm["trades"] if t["exit_kind"] != "OPEN"]
    return {"trades": s["trades"], "wins": s["wins"], "win_rate": s["win_rate"],
            "gross_usd": (s["net_cents"] + s["fees_cents"]) / 100, "fees_usd": s["fees_cents"] / 100,
            "net_usd": s["net_cents"] / 100, "expectancy_r": s["expectancy_r"], "profit_factor": s["profit_factor"],
            "realised_win_loss_r_ratio": _r_ratio(closed),
            "max_closed_trade_drawdown_usd": s["max_closed_trade_drawdown_cents"] / 100,
            "max_end_of_day_drawdown_usd": arm["daily"]["max_end_of_day_drawdown_cents"] / 100,
            "halted": arm["halted"]}


def build_daily(*, group: str, trials: dict, runs: dict, reports: dict, evaluation: dict, account_view: dict | None,
                summary: dict, session_meta: dict) -> dict:
    """`trials`: trial -> (run, reward); `reports`: run -> (run_id, report)."""
    strategy, execution = {}, {}
    for trial, (run_name, reward) in trials.items():
        run_id, report = reports[run_name]
        strategy[trial] = _arm_view(report["arms"][f"{run_id}:{reward_label(reward)}"])
    for run_name, (run_id, report) in reports.items():
        arms = report["arms"]
        execution[run_name] = {
            "signals": report["signals"], "sessions": report.get("sessions", {}),
            "decisions": {k.rsplit(":", 1)[1]: a["decisions"] for k, a in arms.items()},
            "entry_cancellations": {k.rsplit(":", 1)[1]: a.get("cancellations", {}) for k, a in arms.items()},
            "partial_fills": sum(t.get("partial", False) for a in arms.values() for t in a["trades"]),
            "mean_entry_slippage_ticks": {k.rsplit(":", 1)[1]: a["stats"]["mean_entry_slippage_ticks"] for k, a in arms.items()},
            "mean_exit_slippage_ticks": {k.rsplit(":", 1)[1]: a["stats"]["mean_exit_slippage_ticks"] for k, a in arms.items()},
            "risk_events": {k.rsplit(":", 1)[1]: a["risk_events"] for k, a in arms.items()},
            "halts": {k.rsplit(":", 1)[1]: a["halted"] for k, a in arms.items() if a["halted"]},
            "journal_tip": report["journal"]["tip"]}
    primary, control = strategy["TF-PAPER-MNQ-C1-R2-S1"], strategy["TF-PAPER-MNQ-C1-RANDOM-R2-S1"]
    last = summary["evaluation_sessions"][-1] if summary["evaluation_sessions"] else None
    run_id, primary_report = reports["c1_s1"]
    last_trades = [t for t in primary_report["arms"][f"{run_id}:R2"]["trades"] if t["session"] == last]
    return {
        "group": group, "category": f"{evaluation['category']} (simulated fills, processed after the close)",
        "latest_evaluation_session": last, "evaluation_sessions": len(summary["evaluation_sessions"]),
        "strategy_view": {"verdict": evaluation["verdict"], "label": evaluation["label"],
                          "primary_trades": evaluation["primary_trades"], "H1_mean_net_r": evaluation["H1_mean_net_r"],
                          "H2_vs_control": evaluation["H2_vs_control"], "H3_stress": evaluation["H3_stress"],
                          "arms": strategy,
                          "primary_minus_control_net_usd": round(primary["net_usd"] - control["net_usd"], 2),
                          "latest_session_primary_trades": last_trades},
        "execution_view": execution,
        "data_integrity": {"refused_sessions": summary["refused"],
                           "backfilled_sessions": sorted(d for d, m in session_meta.items() if m.get("backfilled")),
                           "max_collection_lag_hours": max((m["collection_lag_hours"] for m in session_meta.values()), default=None),
                           "journals": {r: summary["runs"][r]["journal_sha256"] for r in summary["runs"]}},
        "account_view": account_view,
        "reading": "Strategy evidence is the verdict alone. Account results are rule simulations on the same trades: "
                   "a bigger drawdown or payout allowance is not a stronger edge."}


def render(daily: dict) -> str:
    s, lines = daily["strategy_view"], []
    lines += [f"# MNQ-C1 forward paper: {daily['latest_evaluation_session']}", "",
              f"{daily['category']}. Evaluation sessions so far: {daily['evaluation_sessions']}.", "",
              f"## Strategy view: verdict **{s['verdict']}** ({s['label']}), {s['primary_trades']} primary trades", "",
              "| Trial | Trades | Win rate | Gross | Fees | Net | Expectancy R | PF | Win/loss R | Max EOD DD | Halted |",
              "|---|---|---|---|---|---|---|---|---|---|---|"]
    for trial, a in s["arms"].items():
        lines.append(f"| {trial} | {a['trades']} | {a['win_rate']} | ${a['gross_usd']:,.2f} | ${a['fees_usd']:,.2f} | "
                     f"${a['net_usd']:,.2f} | {a['expectancy_r']} | {a['profit_factor']} | {a['realised_win_loss_r_ratio']} | "
                     f"${a['max_end_of_day_drawdown_usd']:,.2f} | {a['halted'] or ''} |")
    h1, h2 = s["H1_mean_net_r"], s["H2_vs_control"]
    lines += ["", f"H1 mean net R {h1.get('mean_net_r')} (95% lower bound {h1.get('lower_95')}); "
                  f"H2 primary minus control per session {h2.get('mean_diff_cents')} cents (lower bound {h2.get('lower_95')}); "
                  f"H3 stress net {s['H3_stress']['net_cents'] / 100:,.2f} USD. Primary minus control net: "
                  f"${s['primary_minus_control_net_usd']:,.2f}.", "", "## Execution view", ""]
    for run, e in daily["execution_view"].items():
        lines.append(f"- **{run}**: signals {e['signals']}; decisions {e['decisions']}; entry cancellations "
                     f"{e['entry_cancellations']}; partial fills {e['partial_fills']}; risk events {e['risk_events']}; "
                     f"halts {e['halts'] or 'none'}")
    d = daily["data_integrity"]
    lines += ["", "## Data integrity", "", f"Refused sessions: {d['refused_sessions'] or 'none'}. Backfilled: "
              f"{d['backfilled_sessions'] or 'none'}. Max collection lag: {d['max_collection_lag_hours']} h.", ""]
    if daily["account_view"]:
        lines += ["## Account view (simulation; not edge)", "", "| Mode | Account | Passes | Evals failed | Funded failures | Payouts | Net cash | Max DD use |",
                  "|---|---|---|---|---|---|---|---|"]
        for key, r in daily["account_view"]["observed_path"].items():
            lines.append(f"| {r['mode']} | {r['size']} {r['policy']} | {r['evaluations_passed']} | {r['evaluations_failed']} | "
                         f"{r['funded_failures']} | {r['payouts']} | ${r['net_cash_cents'] / 100:,.2f} | {r['max_drawdown_utilisation']} |")
    lines += ["", daily["reading"]]
    return "\n".join(lines) + "\n"

