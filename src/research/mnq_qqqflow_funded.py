"""MNQ-QQQFLOW-SUPPORT-v1 funded-account lifecycle with a risk-fraction denominator (Amendment 2, draft).

Why this module exists: commit 7d21ae2e added `risk_fraction_den` to
`src.paper_execution.account_sim.lifecycle`. That file is pinned by the MNQ-C1 v2 forward
protocol (sha256 fde09741...), so the edit blocked C1's forward runs. account_sim.py was restored
to its pinned bytes on 2026-12-01 and the parameterised lifecycle lives here instead.

The function body is the 7d21ae2e version of `lifecycle`, unchanged. `Account` and `size` come from
the pinned account_sim, whose `size()` already accepted `risk_fraction_den`. With the default
denominator of 8 the result equals `account_sim.lifecycle` plus the `risk_fraction_den` key.
"""
from __future__ import annotations

from src.paper_execution.account_sim import Account, TradeUnit, size


def lifecycle(sessions: list[str], trades: list[TradeUnit], rules: dict, *, size_label: str, policy: str, mode: str,
              extra_slip_ticks: int = 0, risk_fraction_den: int = 8) -> dict:
    """Evaluation -> funded (policy) -> on failure buy again, across the whole sequence. Costs and payouts in cents."""
    profiles = rules["profiles"]
    ev, fu = profiles[f"SELECT_{size_label}_EVAL"], profiles[f"SELECT_{size_label}_{policy}"]
    commission = rules["common"]["commission_cents_round_turn"]["MNQ"]
    by_session: dict[str, list[TradeUnit]] = {}
    for t in trades:
        by_session.setdefault(t.session, []).append(t)
    cost = ev["price_cents"]
    purchases, resets, evals_failed, funded_failed, passes = 1, 0, 0, 0, []
    account = Account(ev, commission_cents=commission, extra_slip_ticks=extra_slip_ticks)
    phase, sessions_in_eval, payouts, taken, refused, util = "EVAL", 0, [], 0, {}, 0.0
    first_pass = None
    for i, day in enumerate(sessions):
        account.open_session(day)
        if phase == "EVAL":
            sessions_in_eval += 1
        for unit in by_session.get(day, []):
            result = account.trade(unit, size(unit, account, mode, risk_fraction_den))
            if result["taken"]:
                taken += 1
            else:
                refused[result["reason"]] = refused.get(result["reason"], 0) + 1
        events = account.close_session()
        util = max(util, account.worst_utilisation)
        payouts += [dict(e, phase=phase) for e in events if e["event"] == "PAYOUT"]
        if account.status == "PASSED":
            passes.append({"session": day, "sessions_in_evaluation": sessions_in_eval})
            first_pass = first_pass or i + 1
            account, phase, sessions_in_eval = Account(fu, commission_cents=commission, extra_slip_ticks=extra_slip_ticks), "FUNDED", 0
        elif account.status == "FAILED":
            if phase == "EVAL":
                evals_failed += 1
                if ev["reset_cents"] is not None:
                    cost += ev["reset_cents"]
                    resets += 1
                else:
                    cost += ev["price_cents"]
                    purchases += 1
            else:
                funded_failed += 1
                cost += ev["price_cents"]
                purchases += 1
            account, phase, sessions_in_eval = Account(ev, commission_cents=commission, extra_slip_ticks=extra_slip_ticks), "EVAL", 0
    trader = sum(p["trader_cents"] for p in payouts)
    unwithdrawn = account.balance - account.start if phase == "FUNDED" else 0
    return {"size": size_label, "policy": policy, "mode": mode, "risk_fraction_den": risk_fraction_den,
            "sessions": len(sessions), "trades_taken": taken,
            "trades_refused": refused, "evaluations_passed": len(passes), "first_pass_session_index": first_pass,
            "evaluations_failed": evals_failed, "funded_failures": funded_failed, "purchases": purchases,
            "resets": resets, "cost_cents": cost, "payouts": len(payouts), "withdrawn_cents": sum(p["withdrawn_cents"] for p in payouts),
            "trader_received_cents": trader, "net_cash_cents": trader - cost, "final_phase": phase,
            "unwithdrawn_funded_profit_cents": unwithdrawn, "max_drawdown_utilisation": round(util, 4)}
