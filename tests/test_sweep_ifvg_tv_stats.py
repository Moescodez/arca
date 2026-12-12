"""Synthetic tests for the frozen MNQ-SWEEP-IFVG-v2-TV account replay and analysis. No market data."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from src.research import sweep_ifvg_tv as X
from src.research import sweep_ifvg_tv_stats as T

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/tradingview"))


def recs(lines):
    return [l.split(",") for l in lines]


SS = ["SS,20120103,78,0,0,1,PDL", "SS,20120104,78,0,1,1,PDL", "SS,20120105,70,0,0,1,PDL"]


def test_usable_sessions_drop_rolls_and_incomplete():
    assert T.usable_sessions(recs(SS)) == {20120103}


def test_replay_sizing_lockout_attempts_and_slippage():
    r = recs(SS + [
        "SG,B,20120103,600,1,PDL,99,101,IN,104,100000,3",      # risk 2 pts -> per 6.72 -> 29 contracts
        "SO,B,20120103,1,R15,O,605,100.5,S,610,99",
        "SG,B,20120103,610,2,PDL,99,101,NONE,na,100000,3",     # on the exit bar -> refused
        "SG,B,20120103,620,3,PDL,99,101,NONE,na,100000,3",     # after a ~-120 loss: cap ~80 -> 11 contracts
        "SO,B,20120103,3,R15,T,625,101,T,630,104",
        "SG,B,20120103,700,4,PDL,99,101,NONE,na,100000,3"])    # third attempt -> cap
    sig = T.arm_signals(r, "B", T.usable_sessions(r))
    trades, disp = T.replay(sig, T.arm_outcomes(r), "R15", 1)
    assert [t["quantity"] for t in trades] == [29, int((200 + trades[0]["net_pnl"]) // 6.72)]
    assert trades[0]["entry"] == 100.75 and trades[0]["exit"] == 98.75            # AT_OPEN +1 tick; stop -1 tick
    assert trades[1]["entry"] == 101 and trades[1]["exit"] == 104                 # THROUGH at the limit; target exact
    assert disp == {"FILLED": 2, "POSITION_OPEN_OR_SAME_BAR": 1, "DAILY_TRADE_CAP": 1}
    worse, _ = T.replay(sig, T.arm_outcomes(r), "R15", 3)
    assert worse[0]["net_pnl"] < trades[0]["net_pnl"]
    liq, d2 = T.replay(sig, T.arm_outcomes(r), "LIQ", 1)
    assert liq == [] and d2.get("NO_LIQUIDITY_TARGET") == 3


def test_daily_lockout_after_a_full_loss():
    r = recs(SS + ["SG,A,20120103,600,1,PDL,90,101,NONE,na,100000,3", "SO,A,20120103,1,R15,O,605,100,G,610,80",
                   "SG,A,20120103,620,2,PDL,99,101,NONE,na,100000,3", "SO,A,20120103,2,R15,O,625,101,T,630,104"])
    trades, disp = T.replay(T.arm_signals(r, "A", {20120103}), T.arm_outcomes(r), "R15", 1)
    assert len(trades) == 1 and trades[0]["net_pnl"] < -200 and disp["DAILY_LOCKOUT"] == 1


def test_end_to_end_on_twin_records():
    import build_sweep_ifvg as B
    import pandas as pd
    log = B.expected(B.synthetic())
    days = sorted({int(x.split(",")[2 if x.startswith(("SG", "SO")) else 3 if x.startswith(("CG", "CO")) else 1]) for x in log})
    real = {d: int((pd.Timestamp("2015-01-05") + pd.offsets.BDay(k)).strftime("%Y%m%d")) for k, d in enumerate(days)}
    def remap(x):
        f = x.split(",")
        i = 2 if f[0] in ("SG", "SO") else 3 if f[0] in ("CG", "CO") else 1
        f[i] = str(real[int(f[i])])
        return f
    r = [remap(l) for l in log]                                                   # synthetic session ids -> real dates
    arms = [x for x in r if x[0] in ("SS", "SG", "SO")]
    ctrl = [x for x in r if x[0] in ("SS", "CG", "CO")]
    out = T.analyse(arms, ctrl, arms, ctrl, invalid=[])
    assert out["discovery"]["arms"]["B_R15_slip1"]["summary"]["trades"] > 0
    assert out["discovery"]["controls"]["C_B"]["summary"]["trades"] > 0
    assert out["verdict"]["verdict"] == "INSUFFICIENT_EVIDENCE"                 # synthetic: far fewer than 60 B trades
    assert set(out["tests"]) == {"H1", "H2", "H3", "H4"}
