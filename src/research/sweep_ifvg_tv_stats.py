"""Frozen analysis for MNQ-SWEEP-IFVG-v2-TV (docs/research/sweep_ifvg/SPEC_v2_TV.json): account replay + statistics.

Input: the recorder exports (SS, SG, SO for arms; CG, CO for controls) parsed by sweep_ifvg_tv_hooks.parse. The Pine
recorder resolves each order on 5-minute bars independently of any account; this module applies, in time order per
session, the study account (one position at a time, no signal on the bar holding the previous exit, 2 filled trades a
session, -$200 realised lockout, risk cap min($200, $200 + session P&L) incl. costs, <= 50 micros, NQ-notional 1%
volume cap) and MNQ economics ($2/point, $1.22 round trip, 1 or 3 ticks slippage). Pure functions; no data access.
"""
from __future__ import annotations

import math
from collections import defaultdict
from typing import Any

import pandas as pd

from src.research import sweep_ifvg_stats as S

TICK, POINT, FEE = 0.25, 2.0, 1.22
RISK, LOCK, MAXQ, MAXT, RESERVE = 200.0, 200.0, 50, 2, 3
EXIT_REASON = {"T": "TARGET", "S": "STOP", "A": "STOP_AMBIGUOUS", "G": "GAP_STOP", "F": "FORCED_FLAT_1545", "M": "EXIT_DATA_MISSING"}


def _ts(d8: int, minute: int) -> str:
    d = pd.Timestamp(f"{str(d8)[:4]}-{str(d8)[4:6]}-{str(d8)[6:]}", tz="America/New_York") + pd.Timedelta(minutes=int(minute))
    return d.isoformat()


def usable_sessions(records: list[list[str]]) -> set[int]:
    return {int(r[1]) for r in records if r[0] == "SS" and r[2] == "78" and r[4] == "0"}


def arm_signals(records, arm: str, usable: set[int]) -> list[dict]:
    out = []
    for r in records:
        if r[0] == "SG" and r[1] == arm and int(r[2]) in usable:
            out.append({"d8": int(r[2]), "t": int(r[3]), "key": (arm, int(r[2]), int(r[4])), "level": r[5], "stop": float(r[6]),
                        "limit": float(r[7]), "ctx": r[8], "vol": float(r[10])})
    return sorted(out, key=lambda s: (s["d8"], s["t"], s["key"]))


def arm_outcomes(records) -> dict:
    """(arm, d8, seq) -> {exit name or 'ALL': (fk, ft, fref, ek, et, eref)}"""
    o = defaultdict(dict)
    for r in records:
        if r[0] == "SO":
            f = lambda x: None if x == "na" else float(x)
            o[(r[1], int(r[2]), int(r[3]))][r[4]] = (r[5], int(r[6]), f(r[7]), r[8], int(r[9]), f(r[10]))
    return o


def control_signals(records, arm: str, usable: set[int]) -> dict[int, list[dict]]:
    """stream -> signals; CG: arm, stream, d8, t, seq, stop, limit, vol."""
    out = defaultdict(list)
    for r in records:
        if r[0] == "CG" and r[1] == arm and int(r[3]) in usable:
            out[int(r[2])].append({"d8": int(r[3]), "t": int(r[4]), "key": (arm, int(r[2]), int(r[3]), int(r[5])), "stop": float(r[6]),
                                   "limit": float(r[7]), "vol": float(r[8]), "ctx": "CONTROL"})
    return {k: sorted(v, key=lambda s: (s["d8"], s["t"])) for k, v in out.items()}


def control_outcomes(records) -> dict:
    """(arm, stream, d8, seq) -> {'R15': (fk, ft, fref, ek, et, eref)}"""
    f = lambda x: None if x == "na" else float(x)
    return {(r[1], int(r[2]), int(r[3]), int(r[4])): {"ALL" if r[5] == "N" else "R15": (r[5], int(r[6]), f(r[7]), r[8], int(r[9]), f(r[10]))}
            for r in records if r[0] == "CO"}                         # an expired twin (fk N) is keyed like an expired arm order


def replay(signals: list[dict], outcomes: dict, exit_name: str, slip: int, *, risk=RISK, lock=LOCK) -> tuple[list[dict], dict]:
    """Apply the study account in time order. Returns (trades, disposition counts)."""
    trades, disp = [], defaultdict(int)
    day, pnl, n, busy_until = None, 0.0, 0, -1
    s_tick = slip * TICK
    for s in signals:
        if s["d8"] != day:
            day, pnl, n, busy_until = s["d8"], 0.0, 0, -1
        if exit_name == "LIQ" and s["ctx"] != "IN":
            disp["NO_LIQUIDITY_TARGET"] += 1          # v1-style exit exists only when a target sat at 1R-2R
            continue
        if s["t"] <= busy_until:
            disp["POSITION_OPEN_OR_SAME_BAR"] += 1
            continue
        if n >= MAXT:
            disp["DAILY_TRADE_CAP"] += 1
            continue
        if pnl <= -lock + 1e-9:
            disp["DAILY_LOCKOUT"] += 1
            continue
        per = (s["limit"] - s["stop"] + RESERVE * TICK) * POINT + FEE
        cap = min(risk, lock + pnl)
        qty = min(MAXQ, int(max(0.0, cap) // per)) if per > 0 else 0
        if qty < 1:
            disp["RISK_CAP_TOO_SMALL"] += 1
            continue
        if qty / 10 > 0.01 * s["vol"] + 1e-9:
            disp["LIQUIDITY_CAP_REJECTED"] += 1
            continue
        rec = outcomes.get(s["key"], {})                 # the outcome is read only for an order the account submits
        o = rec.get(exit_name)
        expired = "ALL" in rec and rec["ALL"][0] == "N"
        if o is None and not expired:
            disp["NO_OUTCOME_RECORD"] += 1               # integrity: a submitted order without its outcome record
            continue
        if expired:
            disp["LIMIT_EXPIRED"] += 1
            continue
        fk, ft, fref, ek, et, eref = o
        entry = min(fref + s_tick, s["limit"]) if fk == "O" else s["limit"]
        exit_px = eref if ek == "T" else eref - s_tick
        gross = (exit_px - entry) * POINT * qty
        net = gross - FEE * qty
        opening = (entry - s["stop"] + s_tick) * POINT * qty + FEE * qty
        trades.append({"session": f"{str(s['d8'])[:4]}-{str(s['d8'])[4:6]}-{str(s['d8'])[6:]}", "d8": s["d8"], "signal_time": _ts(s["d8"], s["t"] + 5),
                       "entry_time": _ts(s["d8"], ft), "exit_time": _ts(s["d8"], et), "entry": entry, "initial_stop": s["stop"],
                       "exit": exit_px, "exit_reason": EXIT_REASON.get(ek, ek), "quantity": qty, "gross_pnl": gross, "fees": FEE * qty,
                       "net_pnl": net, "initial_risk_usd": opening, "net_r": net / opening, "fill_kind": {"O": "AT_OPEN", "T": "THROUGH"}[fk],
                       "ambiguous_stop_target": 1 if ek == "A" else 0, "level": s.get("level"), "ctx": s["ctx"], "key": s["key"]})
        disp["FILLED"] += 1
        pnl += net
        n += 1
        busy_until = et
    return trades, dict(disp)


def sessions_from(trades: list[dict], usable: set[int]) -> list[dict]:
    by = defaultdict(float)
    for t in trades:
        by[t["d8"]] += t["net_pnl"]
    return [{"session": d, "net_pnl": by.get(d, 0.0)} for d in sorted(usable)]


def run_window(arms_records, ctrl_records, *, slips=(1, 3)) -> dict:
    usable = usable_sessions(arms_records)
    outs, couts = arm_outcomes(arms_records), control_outcomes(ctrl_records)
    res = {"usable_sessions": len(usable), "arms": {}, "controls": {}, "ledgers": {}}
    for arm in ("A", "B"):
        sig = arm_signals(arms_records, arm, usable)
        for exit_name in ("R15", "R1", "R2", "LIQ"):
            for slip in slips:
                tr, disp = replay(sig, outs, exit_name, slip)
                key = f"{arm}_{exit_name}_slip{slip}"
                df = S.rows(tr)
                res["arms"][key] = {"label": "PRIMARY" if exit_name == "R15" else "EXPLORATORY_SENSITIVITY", "signals": len(sig),
                                    "dispositions": disp, "summary": S.summary(df), "mll_fit": S.mll_fit(sessions_from(tr, usable))}
                if slip == 1:
                    res["arms"][key]["fee_x2"] = S.fee_sensitivity(df)
                    res["arms"][key]["by_liquidity_context"] = {c: S.summary(df[df.ctx == c]) for c in sorted(set(df.ctx))} if len(df) else {}
                    res["arms"][key]["by_level"] = {c: S.summary(df[df.level == c]) for c in sorted(set(df.level))} if len(df) else {}
                res["ledgers"][key] = tr
        pooled = []
        streams = control_signals(ctrl_records, arm, usable)
        for st, sigs in sorted(streams.items()):
            tr, _ = replay(sigs, couts, "R15", 1)
            pooled += [dict(t, stream=st) for t in tr]
        res["controls"][f"C_{arm}"] = {"streams": len(streams), "summary": S.summary(S.rows(pooled))}
        res["ledgers"][f"C_{arm}"] = pooled
    return res


def tests(b: pd.DataFrame, a: pd.DataFrame, cb: pd.DataFrame, ca: pd.DataFrame) -> dict:
    """SPEC_v2_TV statistics: H1 sign flip; H2-H4 session-cluster bootstrap of the mean difference; Holm over H1-H4."""
    p1 = S.sign_flip_p(b.net_r.to_numpy(float), b.session.to_numpy(), draws=S.BOOT, seed=7) if len(b) else math.nan
    h2, h3, h4 = S.diff_bootstrap_p(b, cb), S.diff_bootstrap_p(b, a), S.diff_bootstrap_p(a, ca)
    adj = S.holm({"H1": p1, "H2": h2["p"], "H3": h3["p"], "H4": h4["p"]})
    return {"H1": {**adj["H1"], "mean_net_r": float(b.net_r.mean()) if len(b) else None,
                   "cluster_ci95": S.cluster_mean_ci(b.net_r.to_numpy(float), b.session.to_numpy()) if len(b) > 1 else None},
            "H2": {**adj["H2"], "difference": h2["difference"], "ci95": h2["ci95"]},
            "H3": {**adj["H3"], "difference": h3["difference"], "ci95": h3["ci95"]},
            "H4": {**adj["H4"], "difference": h4["difference"], "ci95": h4["ci95"]}}


def analyse(disc_arms, disc_ctrl, repl_arms, repl_ctrl, invalid: list[str]) -> dict[str, Any]:
    d = run_window(disc_arms, disc_ctrl)
    r = run_window(repl_arms, repl_ctrl)
    L = d["ledgers"]
    b, a = S.rows(L["B_R15_slip1"]), S.rows(L["A_R15_slip1"])
    cb, ca = S.rows(L["C_B"]), S.rows(L["C_A"])
    t = tests(b, a, cb, ca)
    years = d["usable_sessions"] / 252
    verdict = S.verdict(invalid=invalid, b_trades=len(b), t=t, b_stress=d["arms"]["B_R15_slip3"]["summary"],
                        b_replication=r["arms"]["B_R15_slip1"]["summary"])
    return {"verdict": verdict, "tests": t, "discovery": {k: v for k, v in d.items() if k != "ledgers"},
            "replication_consumed": {k: v for k, v in r.items() if k != "ledgers"},
            "qualification_B_reported_not_gating": S.qualification(b, S.rows(L["B_R15_slip3"]), years),
            "ledgers": {"discovery": L, "replication": r["ledgers"]}}
