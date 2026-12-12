"""MNQ-QQQFLOW-SUPPORT-v1 analysis on synthetic TradingView exports only (no market data)."""
from __future__ import annotations

import json
import random
from pathlib import Path

import pytest

from src.research import mnq_qqqflow_analysis as A

ROOT = Path(__file__).resolve().parents[1]


def _row(n, kind, signal, price="100", when="2016-03-01 10:00", dd="0"):
    return {"Trade number": str(n), "Type": kind, "Signal": signal, "Date and time": when, "Price USD": price,
            "Drawdown USD": dd}


def _event_rows(spec):
    rows = []
    for n, (drt, b, f, drb, e1, tw, rb, cab, ctx) in enumerate(spec, 1):
        ent = (f"T|lv=SSL|L=100|a=2|nx=96|sy=0|drt={drt}|cd6=-0.1|rt=-0.5|cab={cab}|s20={ctx}|e200={ctx}|rv15={ctx}"
               f"|d=20160301|m=600")
        ex = f"X|b={b}|bp=3|f={f}|drb={drb}|rb={rb}"
        if b == "B":
            ex += f"|e1={e1}|e1s={e1 - 0.05}|o=99|sa=0.8|ta=1.5|tw={tw}|tws={tw - 0.05}|tn=100"
        rows += [_row(n, "Entry long", ent), _row(n, "Exit long", ex)]
    return rows


def test_parse_pairs_entry_and_exit_and_skips_non_markers():
    rows = _event_rows([(-0.9, "B", "R", -0.8, 1.0, 0.1, -1.2, "0", "1")])
    rows += [_row(99, "Entry long", "CENSUS|m=201601"), _row(99, "Exit long", "M_EXIT")]
    evs = A.events_from_export(rows)
    assert len(evs) == 1 and evs[0]["b"] == "B" and evs[0]["f"] == "R" and evs[0]["e1"] == 1.0 and evs[0]["tw"] == 0.1


def test_statistics_helpers():
    assert A.two_prop(60, 100, 40, 100) < 0.01
    assert A.two_prop(50, 100, 50, 100) == pytest.approx(1.0)
    assert A.cmh([(30, 50, 20, 50), (30, 50, 20, 50)]) < 0.05
    adj = A.holm({"a": 0.01, "b": 0.04, "c": None})
    assert adj["a"] == pytest.approx(0.02) and adj["b"] == pytest.approx(0.04) and adj["c"] is None


def test_analysis_detects_a_planted_flow_effect_and_applies_marks():
    rnd = random.Random(5)
    spec = []
    for _ in range(400):
        flagged = rnd.random() < 0.35
        drt = -0.9 if flagged else -0.2
        b = "B" if rnd.random() < (0.75 if flagged else 0.45) else "R"
        drb = -0.8 if flagged else -0.1
        f = "R" if rnd.random() < (0.7 if flagged else 0.35) else "C"
        e1 = 1.2 if (b == "B" and f == "R") else -1.0
        spec.append((drt, b, f, drb, e1, -0.05, rnd.uniform(-2, 0), "0", "1"))
    out = A.analyse_events(A.events_from_export(_event_rows(spec)))
    h = out["hypotheses"]
    assert h["H1"]["break_rate_flagged"] > h["H1"]["break_rate_other"]
    assert h["H2"]["follow_rate_flagged"] > h["H2"]["follow_rate_other"]
    assert out["p_holm"]["H1"] < 0.05 and out["p_holm"]["H2"] < 0.05 and out["p_holm"]["H6"] < 0.05
    assert h["H3"]["n"] > 0 and h["H3"]["mean_net_R"] is not None
    assert set(out["p_holm"]) == {"H1", "H2", "H3", "H4", "H5", "H6"}


def test_h3_needs_every_mark():
    spec = [(-0.9, "B", "C", -0.8, -1.0, 0.1, -1.0, "0", "1")] * 150
    out = A.analyse_events(A.events_from_export(_event_rows(spec)))
    assert out["H3_meets_marks"] is False


def test_stop_floor_excludes_tiny_risk_trades():
    rows = _event_rows([(-0.9, "B", "R", -0.8, 1.0, 0.1, -1.2, "0", "1")])
    rows[1]["Signal"] = rows[1]["Signal"].replace("|sa=0.8|", "|sa=0.1|")
    assert A.h3_rows(A.events_from_export(rows)) == []


def _e1_rows(results):
    rows = []
    for n, (fill, exit_px, stop) in enumerate(results, 1):
        rows += [_row(n, "Entry short", f"E1|L=100|a=4|st={stop}|tg=90|drb=-0.8|lv=SSL", price=str(fill),
                      when=f"2016-03-{n:02d} 10:00"),
                 _row(n, "Exit short", "TGT" if exit_px < fill else "STOP", price=str(exit_px), when=f"2016-03-{n:02d} 11:00",
                      dd="50")]
    return rows


def test_e1_units_and_zero_edge_shift():
    rows = _e1_rows([(100.0, 96.0, 102.0), (100.0, 102.25, 102.0)])
    u = A.units_from_e1(rows)
    assert [x.side for x in u] == [-1, -1] and u[0].stop_ticks == 8 and u[0].gross_ticks == 16 and u[1].gross_ticks == -9
    shifted = A.units_from_e1(rows, shift_R=0.5)
    assert shifted[0].gross_ticks == 12 and shifted[1].gross_ticks == -13


def test_funded_grid_runs_on_current_tradeify_rules_and_choice_is_median_based():
    from src.paper_execution.account_sim import load_rules

    rules = load_rules(ROOT / "configs/tradeify/select_rules_2026-11-30.json")
    sessions = [f"2016-03-{d:02d}" for d in range(1, 29)]
    rows = _e1_rows([(100.0, 96.0, 102.0) if i % 3 else (100.0, 102.25, 102.0) for i in range(1, 29)])
    grid = A.funded_grid(sessions, A.units_from_e1(rows), rules, draws=5)
    assert len(grid) == 12 and {g["risk"] for g in grid} == {"DD/16", "DD/12", "DD/8"}
    best = A.choose_account(grid)
    assert best["median_net_usd"] == max(g["median_net_usd"] for g in grid)
    assert A.g8({"p_pass": 0.6}, {"p_pass": 0.4})["passes"] and not A.g8({"p_pass": 0.5}, {"p_pass": 0.4})["passes"]
