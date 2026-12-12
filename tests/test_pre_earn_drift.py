"""PRE-EARN-DRIFT v1 engine, runner and code freeze. Synthetic data only: nothing here opens
data/research/pre_earn_drift_v1/ or the experiment registry (every registry call goes to an in-memory list, and every
runner path points into a temporary folder)."""
from __future__ import annotations

import copy
import csv
import gzip
import hashlib
import importlib.util
import itertools
import json
import os
import re
import shutil
import signal
import subprocess
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pytest

from src.research import experiment_registry as REG
from src.research import pre_earn_drift as E
from src.research import pre_earn_drift_gates as GATES
from src.research.pre_earn_calendar import sessions

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"scripts/research/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


RUN = _load("pre_earn_drift_run")

# ------------------------------------------------------------------------------------------------ a small hand-made market

FIRST, LAST = date(2025, 1, 2), date(2025, 6, 30)
DAYS = sessions(FIRST, LAST)
ENTRY, EXIT, E_DAY = date(2025, 3, 21), date(2025, 3, 28), date(2025, 3, 31)
PE, PX = DAYS.index(ENTRY), DAYS.index(EXIT)


def utc(day: date, hh: int, mm: int, ss: int = 0) -> str:
    return datetime.fromtimestamp(E.et_ms(day, hh, mm) / 1000 + ss, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def k8(rd: date, hh: int = 16, mm: int = 5, *, ss: int = 0, accepted_on: date | None = None, form: str = "8-K",
       items: str = "2.02,9.01") -> tuple:
    day = accepted_on or rd
    return form, items, rd, utc(day, hh, mm, ss), day


def quarterly(start: date, n: int, step: int = 91) -> list[tuple]:
    return [k8(start + timedelta(days=step * k)) for k in range(n)]


def walk(seed: int, level: float = 50.0) -> np.ndarray:
    return level * np.cumprod(1 + np.random.default_rng(seed).normal(0, 0.01, len(DAYS)))


def mini_raw(stocks: dict, filings: dict, *, splits=(), dividends=(), sic: dict | None = None) -> dict:
    month_first = sorted({min(d for d in DAYS if (d.year, d.month) == (x.year, x.month)) for x in DAYS})
    grouped = {d: {"status": "OK", "adjusted": False, "requested_session": d.isoformat(), "results": []} for d in DAYS}
    reference = {sd: [] for sd in month_first}
    for ticker, s in stocks.items():
        for t, d in enumerate(DAYS):
            if t in s.get("missing", ()):
                continue
            c = float(s["close"][t])
            grouped[d]["results"].append({"T": ticker, "o": c, "h": c * 1.01, "l": c * 0.99, "c": c,
                                          "v": s.get("volume", 200_000), "vw": c, "t": E.et_ms(d, 0, 0), "n": 1})
        for sd in month_first:
            reference[sd].append({"ticker": ticker, "type": s.get("type", "CS"), "primary_exchange": "XNAS",
                                  "cik": str(s["cik"]), "active": True})
    for payload in grouped.values():
        payload["resultsCount"] = len(payload["results"])
    subs = {}
    filings = {**{s["cik"]: [] for s in stocks.values() if s.get("edgar", True)}, **filings}   # EDGAR file per CIK
    for cik, rows in filings.items():
        cols = {k: [] for k in ("accessionNumber", "filingDate", "reportDate", "acceptanceDateTime", "form", "items")}
        for n, (form, items, rd, acc, fdate) in enumerate(rows):
            for key, val in (("accessionNumber", f"{cik}-{n}"), ("filingDate", fdate.isoformat()),
                             ("reportDate", rd.isoformat()), ("acceptanceDateTime", acc), ("form", form), ("items", items)):
                cols[key].append(val)
        subs[cik] = {"cik": f"{cik:010d}", "sic": (sic or {}).get(cik, "3674"), "recent": cols, "older": []}
    return {"first": FIRST, "last": LAST, "grouped": grouped, "reference": reference, "splits": list(splits),
            "dividends": list(dividends), "submissions": subs}


TGT = quarterly(date(2024, 4, 1), 5)        # A = 2024-04-01 gives E 2025-03-31, exit 2025-03-28, entry 2025-03-21
CLEAN = quarterly(date(2024, 5, 15), 5)     # expected dates far from the target window


def base_stocks() -> dict:
    stocks = {"TGT": {"cik": 1, "close": walk(1)}}
    for c in list(range(10, 22)) + list(range(30, 38)) + list(range(100, 300)):   # 100+: fillers with no filings
        stocks[f"C{c}"] = {"cik": c, "close": walk(c)}
    return stocks


def base_filings() -> dict:
    f = {1: list(TGT)}
    for c in range(10, 22):
        f[c] = list(CLEAN)
    f[30] = [k8(date(2024, 3, 8))]          # E 2025-03-07 = entry-10: excluded
    f[31] = [k8(date(2024, 3, 7))]          # E 2025-03-06 = entry-11: kept
    f[32] = [k8(date(2024, 4, 8))]          # E 2025-04-07 = exit+6: excluded
    f[33] = [k8(date(2024, 4, 9))]          # E 2025-04-08 = exit+7: kept
    f[34] = [k8(date(2025, 3, 6), 16, 30)]  # after the close of entry-11: first session entry-10, excluded
    f[35] = [k8(date(2025, 3, 6), 15, 0)]   # during entry-11: kept
    f[36] = [k8(date(2025, 3, 21), 15, 49)]  # before the decision: excluded
    f[37] = [k8(date(2025, 3, 21), 15, 50)]  # at the decision: kept (and announces inside the hold)
    return f


def engine_for(stocks=None, filings=None, **kw) -> E.Engine:
    return E.Engine(RUN.dataset_from_raw(mini_raw(stocks or base_stocks(), filings or base_filings(), **kw)))


def event_row(rows, cik: int, anchor: date) -> dict:
    return next(r for r in rows if r["cik"] == cik and r["anchor"] == anchor.toordinal())


# ------------------------------------------------------------------------------------------------ time and filings


def test_utc_acceptance_converts_to_new_york_and_decision_instants():
    assert E.acceptance_et("2024-05-22T20:21:29.000Z").strftime("%Y-%m-%d %H:%M:%S %Z") == "2024-05-22 16:21:29 EDT"
    assert E.acceptance_et("2025-03-07T20:55:00.000Z").strftime("%H:%M %Z") == "15:55 EST"
    assert E.acceptance_et("2025-03-10T19:55:00.000Z").strftime("%H:%M %Z") == "15:55 EDT"
    cal = E.Calendar(FIRST, LAST)

    def ms(text):
        return int(E.acceptance_utc(text).timestamp() * 1000)

    assert cal.dec_ms[cal.days.index(date(2025, 3, 10))] == ms("2025-03-10T19:50:00Z")   # 15:50 EDT
    assert cal.dec_ms[cal.days.index(date(2025, 3, 7))] == ms("2025-03-07T20:50:00Z")    # 15:50 EST
    assert cal.dec_ms[cal.days.index(date(2025, 11, 28))] == ms("2025-11-28T17:50:00Z")  # 12:50 EST, early close
    rows, counts = E.item202_filings({"recent": {
        "form": ["8-K", "8-K/A", "8-K", "10-Q"], "items": ["2.02,9.01", "2.02", "7.01", ""],
        "reportDate": ["2025-03-10"] * 4, "acceptanceDateTime": ["2025-03-10T19:49:59.000Z"] * 4,
        "filingDate": ["2025-03-10"] * 4, "accessionNumber": ["a", "b", "c", "d"]},
        "older": [{"form": ["8-K"], "items": ["2.02"], "reportDate": [""], "acceptanceDateTime": ["2023-10-02T11:00:00.000Z"],
                   "filingDate": ["2023-10-02"], "accessionNumber": ["e"]}]})
    assert len(rows) == 2 and counts["report_date_from_filing_date"] == 1
    assert rows[0][1] == ms("2025-03-10T19:49:59Z") < cal.dec_ms[cal.days.index(date(2025, 3, 10))]
    assert rows[0][2] == 15 * 60 + 49


def test_anchor_clusters_first_and_last_with_chaining():
    d = date(2024, 1, 10)
    f = E.make_filings([((d + timedelta(days=k)).toordinal(), E.et_ms(d + timedelta(days=k), 16, 5), 965)
                        for k in (0, 10, 25, 60)])
    late = E.INF_MS - 1
    assert [date.fromordinal(int(x)) for x in E.anchors_at(f, late, "first")] == [d, d + timedelta(days=60)]
    assert [date.fromordinal(int(x)) for x in E.anchors_at(f, late, "last")] == [d + timedelta(days=25), d + timedelta(days=60)]


def test_a_late_filing_cannot_move_an_anchor_before_it_is_accepted():
    d = date(2024, 3, 1)
    accepted_late = E.et_ms(d + timedelta(days=200), 10, 0)
    f = E.make_filings([(d.toordinal(), E.et_ms(d, 16, 5), 965), ((d - timedelta(days=5)).toordinal(), accepted_late, 600)])
    before, after = accepted_late - 1, accepted_late + 1
    assert list(E.anchors_at(f, before)) == [d.toordinal()]
    assert list(E.anchors_at(f, after)) == [(d - timedelta(days=5)).toordinal()]


@pytest.mark.parametrize("gaps, expected", [((91, 91, 91), True), ((91, 60, 91), False), ((91, 120, 91), False),
                                            ((70, 115), True)])
def test_regular_reporter_rule(gaps, expected):
    a = date(2024, 3, 1).toordinal()
    anchors = np.cumsum([a, *gaps])
    entry = int(anchors[-1]) + 85
    assert E.is_regular(anchors, entry, a) is (expected and entry - a <= 400)


def test_regular_reporter_needs_three_anchors_and_A_in_the_window():
    a = date(2024, 3, 1).toordinal()
    assert not E.is_regular(np.array([a, a + 91]), a + 360, a)
    assert not E.is_regular(np.array([a, a + 91, a + 182]), a + 401, a)           # A older than 400 days
    assert not E.is_regular(np.array([a, a + 91, a + 182, a + 273]), a + 273, a + 1)  # A not an anchor
    assert not E.is_regular(np.array([a, a + 91, a + 182]), a + 182, a)            # an anchor on the entry day is not before it


# ------------------------------------------------------------------------------------------------ event rules


def test_event_dates_follow_the_fixed_calendar():
    eng = engine_for()
    rows, _ = eng.evaluate(twins=False)
    r = event_row(rows, 1, date(2024, 4, 1))
    assert eng.cal.day(r["E_g"]) == E_DAY and eng.cal.day(r["x_g"]) == EXIT and eng.cal.day(r["e_g"]) == ENTRY
    assert r["status"] == "in_sample" and r["ticker"] == "TGT"
    assert eng.cal.dec_ms[r["e_g"]] == E.et_ms(ENTRY, 15, 50)


@pytest.mark.parametrize("extra, status, contaminated", [
    (k8(date(2025, 3, 20), 15, 49, ss=59, accepted_on=ENTRY), "skipped_known_release", None),   # known at 15:49:59
    (k8(date(2025, 3, 20), 15, 50, accepted_on=ENTRY), "in_sample", True),                     # accepted at the decision
    (k8(date(2025, 1, 20), 9, 0, accepted_on=date(2025, 3, 19)), "in_sample", False),          # report date < A+300
    (k8(date(2025, 3, 29), 9, 0, accepted_on=date(2025, 3, 29)), "in_sample", False),          # after the exit session
])
def test_skip_rule_and_contamination(extra, status, contaminated):
    filings = base_filings()
    filings[1] = filings[1] + [extra]
    rows, _ = engine_for(filings=filings).evaluate(twins=False)
    r = event_row(rows, 1, date(2024, 4, 1))
    assert r["status"] == status
    assert r.get("contaminated") is contaminated


def test_irregular_and_not_in_universe_are_counted_not_traded():
    stocks = base_stocks()
    stocks["CHEAP"] = {"cik": 2, "close": np.full(len(DAYS), 4.0), "volume": 5_000_000}
    filings = base_filings()
    filings[2] = list(TGT)
    filings[3] = [k8(date(2024, 4, 1) + timedelta(days=30 * k)) for k in range(13)]    # monthly: gaps 30
    stocks["MONTHLY"] = {"cik": 3, "close": walk(3)}
    stocks["NOEDGAR"] = {"cik": 4, "close": walk(4), "edgar": False}
    eng = engine_for(stocks, filings)
    rows, _ = eng.evaluate(twins=False)
    assert event_row(rows, 2, date(2024, 4, 1))["status"] == "not_in_universe:price_below_5"
    assert all(r["status"] in ("irregular_reporter", "before_history") for r in rows if r["cik"] == 3)
    u = eng.universe(eng.off + PE)
    assert 4 not in u.pos and u.reasons[4] == "no_edgar_submissions"              # unknown releases: never a control
    assert eng.ds.diagnostics["reference_ciks_without_edgar_file"] == 1


def test_halt_delisting_and_gap_exits():
    stocks = base_stocks()
    px_next = DAYS.index(E_DAY)
    for name, cik, missing in (("HALT", 40, {PX}), ("DLST", 41, set(range(PE + 3, len(DAYS)))), ("GAPX", 43, {PE + 2})):
        stocks[name] = {"cik": cik, "close": walk(cik), "missing": missing}
    filings = base_filings()
    for cik in (40, 41, 43):
        filings[cik] = list(TGT)
    eng = engine_for(stocks, filings)
    rows, _ = eng.evaluate(twins=False)
    c = {n: stocks[n]["close"] for n in ("HALT", "DLST", "GAPX")}
    halt, dlst, gap = (event_row(rows, k, date(2024, 4, 1)) for k in (40, 41, 43))
    assert halt["halt"] and halt["exit_p"] == px_next and halt["gross"] == pytest.approx(c["HALT"][px_next] / c["HALT"][PE] - 1, rel=1e-5)
    assert dlst["delist"] and dlst["exit_p"] == PE + 2 and dlst["gross"] == pytest.approx(c["DLST"][PE + 2] / c["DLST"][PE] - 1, rel=1e-5)
    assert gap["gap"] and not gap["halt"] and gap["exit_p"] == PX
    assert all(r["status"] == "in_sample" for r in (halt, dlst, gap))     # never dropped
    out = E.run_study(eng.ds, mde_bps=49.7, draws=199)
    assert out["result"]["counts"]["halts"] >= 1 and out["result"]["counts"]["delistings"] >= 1
    assert out["result"]["verdict"] == "INSUFFICIENT_SAMPLE"


def test_no_entry_bar_is_unfilled_and_counted():
    stocks = base_stocks()
    stocks["TGT"]["missing"] = {PE}
    rows, _ = engine_for(stocks).evaluate(twins=False)
    r = event_row(rows, 1, date(2024, 4, 1))
    assert r["decision_status"] == "selected" and r["status"] == "no_entry_bar" and not r["filled"]


def test_split_and_dividend_returns():
    close = np.full(len(DAYS), 100.0)
    close[PE + 2:PX] = 50.0
    close[PX:] = 51.0
    stocks = base_stocks()
    stocks["SPLT"] = {"cik": 42, "close": close}
    filings = base_filings()
    filings[42] = list(TGT)
    splits = [{"ticker": "SPLT", "execution_date": DAYS[PE + 2].isoformat(), "split_from": 1, "split_to": 2}]
    divs = [{"ticker": "SPLT", "ex_dividend_date": DAYS[PE + 3].isoformat(), "cash_amount": 0.5, "dividend_type": "CD",
             "currency": "USD"},
            {"ticker": "SPLT", "ex_dividend_date": DAYS[PE].isoformat(), "cash_amount": 9.0, "dividend_type": "CD",
             "currency": "USD"}]                                                     # ex-date = entry: not in (entry, exit]
    eng = engine_for(stocks, filings, splits=splits, dividends=divs)
    rows, _ = eng.evaluate(twins=False)
    r = event_row(rows, 42, date(2024, 4, 1))
    assert r["gross"] == pytest.approx((51.0 * 2 + 0.5 * 2) / 100.0 - 1.0, abs=1e-9)
    j = eng.ds.tickers.index("SPLT")
    assert eng.ret_n(PE + 4, [j], 3)[0] == pytest.approx(0.0, abs=1e-12)            # no jump across the split


def test_dual_class_one_event_per_cik_and_sibling_never_a_control():
    stocks = base_stocks()
    stocks["DUA"] = {"cik": 50, "close": walk(50), "volume": 400_000}
    stocks["DUAB"] = {"cik": 50, "close": walk(51), "volume": 150_000}
    filings = base_filings()
    filings[50] = list(TGT)
    eng = engine_for(stocks, filings)
    rows, _ = eng.evaluate(twins=True)
    dua = [r for r in rows if r["cik"] == 50 and r["status"] == "in_sample"]
    assert dua and all(r["ticker"] == "DUA" for r in dua)
    j_b = eng.ds.tickers.index("DUAB")
    u = eng.universe(eng.off + PE)
    assert j_b not in set(u.j.tolist()) and list(u.cik).count(50) == 1
    for r in rows:
        if "controls" in r:
            assert all(j != j_b for _, j in r["controls"])
            if r["cik"] == 50:
                assert all(c != 50 for c, _ in r["controls"])
        for tw in r.get("twins", []):
            assert 50 not in tw["controls"] or r["cik"] != 50


def test_control_exclusion_windows():
    eng = engine_for()
    g = eng.off + PE
    exp, rec = eng.excl_expected(5, "first")[PE], eng.excl_recent()[PE]
    k = eng.cik_index
    assert exp[k[30]] and exp[k[32]] and not exp[k[31]] and not exp[k[33]]
    assert rec[k[34]] and rec[k[36]] and not rec[k[35]] and not rec[k[37]]
    rows, _ = eng.evaluate(twins=False)
    r = event_row(rows, 1, date(2024, 4, 1))
    assert not {c for c, _ in r["controls"]} & {30, 32, 34, 36, 1}
    assert eng.announced(37, int(eng.cal.dec_ms[g]), r["x_g"])


def test_matching_falls_back_sic2_sic1_none():
    eng = engine_for()
    g = eng.off + 40
    n = 12
    u = E.Universe(g=g, j=np.arange(n), cik=np.arange(100, 100 + n), kidx=np.arange(n),
                   sic2=np.array([36] * 3 + [35] * 4 + [73] * 5), sic1=np.array([3] * 7 + [7] * 5),
                   med=np.ones(n), price=np.ones(n), ret21=np.zeros(n), dvq=np.zeros(n, int), rq=np.zeros(n, int),
                   bp_dv=np.empty(0), bp_ret=np.empty(0), ret252=np.full(n, np.nan), t2_thresholds=None, pos={}, reasons={})
    eng._universes[g] = u
    eng._excl_recent = np.zeros((eng.S, n), bool)
    eng._excl_expected[(5, "first")] = np.zeros((eng.S, n), bool)
    pick, level = eng.select_controls(g, 5, "first", 1, 73, 7, 0, 0, (9, 1))
    assert level == "sic2" and {c for c, _ in pick} == set(range(107, 112))
    pick, level = eng.select_controls(g, 5, "first", 1, 36, 3, 0, 0, (9, 2))
    assert level == "sic1" and len(pick) == 5 and all(c < 107 for c, _ in pick)
    pick, level = eng.select_controls(g, 5, "first", 1, 28, 2, 0, 0, (9, 3))
    assert level == "none" and len(pick) == 5
    eng._excl_recent[g - eng.off, 3:6] = True                                          # sic1-3 cell drops to 4
    pick, level = eng.select_controls(g, 5, "first", 100, 36, 3, 0, 0, (9, 4))
    assert level == "none" and not {100, 103, 104, 105} & {c for c, _ in pick}
    assert eng.select_controls(g, 5, "first", 1, 73, 7, 0, 0, (9, 1)) == eng.select_controls(g, 5, "first", 1, 73, 7, 0, 0, (9, 1))
    eng._excl_recent[g - eng.off, :] = True
    assert eng.select_controls(g, 5, "first", 1, 73, 7, 0, 0, (9, 5)) == ([], "unmatched")
    assert eng.select_controls(g, 5, "first", 1, 73, 7, 1, 0, (9, 6)) == ([], "unmatched")      # empty quintile cell


def test_exit_before_entry_guard():
    eng = engine_for()
    with pytest.raises(ValueError, match="before the exit"):
        eng.candidate_events(lag=0)
    with pytest.raises(ValueError, match="after entry"):
        eng.hold_returns([0], [PE], [PE], [eng.S])
    rows, _ = eng.evaluate(twins=True)
    for r in rows:
        assert r["x_g"] > r["e_g"] and r["x_g"] - r["e_g"] == E.ENTRY_LAG
        if r.get("filled"):
            assert r["exit_p"] > r["e_g"] - eng.off or r["delist"]
        for te in r.get("twin_entries_g", []):
            assert te + E.ENTRY_LAG < r["e_g"]


# ------------------------------------------------------------------------------------------------ statistics


def test_wild_cluster_bootstrap_matches_exact_enumeration_and_cr1():
    y = np.array([0.8, 1.1, -0.2, 0.5, 0.9, -0.4, 1.3, 0.2, 0.7, 0.1, -0.1, 0.6])
    labels = np.repeat(["a", "b", "c", "d"], 3)
    res = E.wild_cluster_bootstrap_p(y, labels, draws=9999, seed=E.SEED)
    codes, G = E.cluster_codes(labels)
    n, mean = len(y), y.mean()
    s = np.array([(y[codes == g] - mean).sum() for g in range(G)])
    assert res["t"] == pytest.approx(mean / (np.sqrt(G / (G - 1) * (s @ s)) / n))
    Y, ng = np.bincount(codes, weights=y), np.bincount(codes)
    hits = 0
    for w in itertools.product(E.WEBB, repeat=G):
        w = np.array(w)
        mu = (w * Y).sum() / n
        sb = w * Y - ng * mu
        se = np.sqrt(G / (G - 1) * (sb @ sb)) / n
        hits += se > 0 and mu / se >= res["t"]
    exact = hits / 6 ** G
    assert abs(res["p"] - exact) < 0.015
    assert E.wild_cluster_bootstrap_p(y, labels)["p"] == res["p"]                    # fixed seed, same p
    assert E.wild_cluster_bootstrap_p(-y, labels)["p"] > 0.9


def test_verdict_rules():
    assert E.verdict(59, 18, 80.0, 0.001, 10.0, True, 49.7)[0] == "INSUFFICIENT_SAMPLE"
    assert E.verdict(600, 9, 80.0, 0.001, 10.0, True, 49.7)[0] == "INSUFFICIENT_SAMPLE"
    assert E.verdict(600, 18, 80.0, 0.001, 10.0, True, 49.7) == ("DISCOVERY_SUPPORTED", [])
    for args in ((80.0, 0.06, 10.0, True), (80.0, 0.001, -1.0, True), (80.0, 0.001, 10.0, False),
                 (-5.0, 0.001, 10.0, True), (80.0, 0.001, None, True)):
        assert E.verdict(600, 18, *args, 49.7) == ("NOT_SUPPORTED", ["UNDERPOWERED"])
    assert E.verdict(600, 18, 80.0, 0.06, 10.0, True, 25.0) == ("NOT_SUPPORTED", [])
    assert not E.season_table([0.01] * 10, ["2025-Q1"] * 10)["passes_two_thirds"]     # no season with 30


# ------------------------------------------------------------------------------------------------ whole pipeline


@pytest.fixture(scope="module")
def planted(tmp_path_factory):
    work = tmp_path_factory.mktemp("planted")
    return work, RUN.selftest(work, n_firms=300, drift_bps=60.0, seed=11)


def test_planted_drift_is_detected(planted):
    work, out = planted
    r = out["result"]
    assert r["verdict"] == "DISCOVERY_SUPPORTED"
    assert r["primary_net_abnormal"]["mean_bps"] > 20 and r["primary_net_abnormal"]["bootstrap_p_one_sided"] < 0.01
    assert 40 < r["gross_abnormal"]["mean_bps"] < 80
    assert r["event_minus_twin"]["mean_bps"] > 0 and r["seasons"]["passes_two_thirds"]
    assert r["primary_net_abnormal"]["n"] >= 1000 and r["primary_net_abnormal"]["entry_month_clusters"] == 18
    saved = json.loads((work / "run_v1" / "RESULT.json").read_text())
    assert saved["verdict"] == r["verdict"] and saved["synthetic"] is True
    ledger = (work / "run_v1" / "EVENT_LEDGER.csv").read_text().splitlines()
    assert ledger[0].split(",")[0] == "status" and len(ledger) == len(out["ledger"]) + 1
    assert (work / "run_v1" / "CONTROLS_TWINS_SUMMARY.json").exists()
    sens = out["sensitivities"]
    saved_sens = json.loads((work / "run_v1" / "SENSITIVITIES.json").read_text())
    result_text = (work / "run_v1" / "RESULT.json").read_text()
    for key in ("actual_release_exit", "entry_lag_3", "entry_lag_10", "anchor_last_in_cluster", "costs_2x",
                "E_close_after_close_anchor", "previous_dollar_volume_25M_plus", "T2_top_quintile_252_session_return"):
        assert key in sens and key in saved_sens
        assert f'"{key}"' not in result_text                                          # RESULT never embeds them
    assert sens["report_only"] is True and saved_sens["synthetic"] is True
    assert isinstance(saved["sensitivities"], str)
    assert set(r["sizing"]) >= {"risk_400", "risk_250", "risk_500", "risk_1000"}
    assert "mean_net_abnormal_usd_per_trade_not_tradable" in r["sizing"]["risk_400"]
    assert "mean_net_abnormal_usd_per_trade" not in r["sizing"]["risk_400"] and r["sizing"]["note_not_tradable"]


def test_zero_edge_is_not_significant(tmp_path):
    r = RUN.selftest(tmp_path, n_firms=300, drift_bps=0.0, seed=11, with_sensitivities=False)["result"]
    assert r["verdict"] == "NOT_SUPPORTED" and r["labels"][0] == "UNDERPOWERED"
    assert r["primary_net_abnormal"]["bootstrap_p_one_sided"] > 0.05
    gross = r["gross_abnormal"]
    assert abs(gross["mean_bps"]) < 3 * gross["se_cr1_bps"]


@pytest.fixture(scope="module")
def lookahead_pair():
    raw = RUN.synthetic_raw(n_firms=120, drift_bps=30.0, seed=5)
    eng = E.Engine(RUN.dataset_from_raw(raw))
    rows, _ = eng.evaluate(twins=True)
    g_cut = eng.off + 200
    cut, t_cut = eng.cal.day(g_cut), int(eng.cal.dec_ms[g_cut])
    eng2 = E.Engine(RUN.dataset_from_raw(_perturb_after(raw, cut, t_cut)))
    rows2, _ = eng2.evaluate(twins=True)
    return eng, rows, eng2, rows2, g_cut


def _perturb_after(raw: dict, cut: date, t_cut: int) -> dict:
    """Change every price, volume, bar, snapshot, split, dividend and filing dated after the decision instant."""
    rng = np.random.default_rng(99)
    new = copy.deepcopy(raw)
    for d, payload in new["grouped"].items():
        if d < cut:
            continue
        keep = []
        for r in payload["results"]:
            if rng.random() < 0.03:
                continue
            f = float(rng.uniform(0.5, 1.6))
            for k in ("o", "h", "l", "c", "vw"):
                r[k] = round(r[k] * f, 4)
            r["v"] = int(r["v"] * rng.uniform(0.1, 5))
            keep.append(r)
        payload["results"], payload["resultsCount"] = keep, len(keep)
    for sd in list(new["reference"]):
        if sd >= cut:
            new["reference"][sd] = [dict(r, type="ETF") if i % 9 == 0 else r
                                    for i, r in enumerate(new["reference"][sd]) if i % 13]
    after = sorted(d for d in new["grouped"] if d >= cut)
    new["splits"].append({"ticker": "S001", "execution_date": after[3].isoformat(), "split_from": 1, "split_to": 3})
    new["dividends"].append({"ticker": "S002", "ex_dividend_date": after[2].isoformat(), "cash_amount": 5.0,
                             "dividend_type": "SC", "currency": "USD"})
    late = datetime.fromtimestamp(t_cut / 1000, timezone.utc)
    for sub in new["submissions"].values():
        cols = sub["recent"]
        for i, text in enumerate(cols["acceptanceDateTime"]):
            when = E.acceptance_utc(text)
            if when.timestamp() * 1000 >= t_cut:
                cols["acceptanceDateTime"][i] = (when + timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
                cols["reportDate"][i] = (date.fromisoformat(cols["reportDate"][i]) - timedelta(days=2)).isoformat()
        for k, shift in enumerate((-20, -3, 2)):
            when = late + timedelta(hours=1 + k)
            for key, val in (("accessionNumber", f"late-{k}"), ("filingDate", when.date().isoformat()),
                             ("reportDate", (cut + timedelta(days=shift)).isoformat()),
                             ("acceptanceDateTime", when.strftime("%Y-%m-%dT%H:%M:%S.000Z")), ("form", "8-K"),
                             ("items", "2.02")):
                cols[key].append(val)
    return new


def test_lookahead_later_prices_and_filings_change_no_decision(lookahead_pair):
    eng, rows, eng2, rows2, g_cut = lookahead_pair
    early = {(r["cik"], r["anchor"]): r for r in rows if r["e_g"] <= g_cut}
    early2 = {(r["cik"], r["anchor"]): r for r in rows2 if r["e_g"] <= g_cut}
    assert early.keys() == early2.keys()
    traded = 0
    for key, a in early.items():
        b = early2[key]
        assert (a["decision_status"], a["e_g"], a["x_g"], a["decision_ms"]) == (b["decision_status"], b["e_g"], b["x_g"], b["decision_ms"])
        if a["decision_status"] != "selected":
            continue
        for field in ("ticker", "cost_bps_side", "dvq", "rq", "sic2", "match_level", "t2", "prev_close", "med20"):
            assert a[field] == b[field], (key, field)
        assert [(c, eng.ds.tickers[j]) for c, j in a["controls"]] == [(c, eng2.ds.tickers[j]) for c, j in b["controls"]]
        assert a["R"] == pytest.approx(b["R"], nan_ok=True)
        assert a.get("twin_entries_g") == b.get("twin_entries_g")
        for ta, tb in zip(a.get("twins", []), b.get("twins", [])):
            assert ta["controls"] == tb["controls"]
            assert ta["abn_net"] == pytest.approx(tb["abn_net"], nan_ok=True)    # twins use pre-entry bars only
        traded += a["status"] == "in_sample"
    assert traded > 100
    later = [r for r in rows if r["e_g"] > g_cut + 5 and r.get("status") == "in_sample"]
    later2 = {(r["cik"], r["anchor"]): r for r in rows2}
    assert any(later2.get((r["cik"], r["anchor"]), {}).get("gross") != r["gross"] for r in later)   # the perturbation bites


def test_twins_come_only_from_before_entry_and_away_from_releases(lookahead_pair):
    eng, rows, _, _, _ = lookahead_pair
    checked = 0
    for r in rows:
        if r.get("status") != "in_sample":
            continue
        f, fd = eng.ds.filings[r["cik"]], eng.fd[r["cik"]]
        known = f.acc < r["decision_ms"]
        expected = np.searchsorted(eng.cal.ord, E.anchors_at(f, r["decision_ms"]) + E.EXPECTED_DAYS, "left")
        releases = np.concatenate([fd["react"][known], fd["rd_sess"][known], expected])
        assert r["E_g"] in set(expected.tolist())
        for te in r["twin_entries_g"]:
            assert eng.off + E.MIN_HISTORY <= te and te + E.ENTRY_LAG < r["e_g"]
            assert not np.any((releases >= te - 10) & (releases <= te + E.ENTRY_LAG + 10))
            checked += 1
        assert len(r["twin_entries_g"]) <= E.N_TWINS
    assert checked > 1000


def test_index_information_rule_suppresses_raw_2026_aggregates(tmp_path):
    raw = RUN.synthetic_raw(n_firms=120, drift_bps=0.0, seed=8, common_2026_bps_per_day=60.0)
    ds = RUN.dataset_from_raw(raw)
    out = E.primary_study(ds, mde_bps=49.7, draws=999)
    eng, rows_all = out.pop("engine"), out.pop("rows")
    sens = E.sensitivities(eng, rows_all, 999)
    ins = [r for r in rows_all if r["status"] == "in_sample"]
    post = [r for r in ins if r["entry_date"] >= E.INDEX_CUTOFF]
    before = [r for r in ins if r["entry_date"] < E.INDEX_CUTOFF]
    straddle = [r for r in before if E.raw_hidden(eng, r, E.INDEX_CUTOFF)]         # entered before, held past (I37)
    assert len(post) > 50 and straddle
    assert all(eng.cal.day(r["last_exit_p"] + eng.off) >= E.INDEX_CUTOFF for r in straddle)

    def mean_bps(rows, key):
        return round(float(np.mean([r[key] for r in rows])) * 1e4, 2)

    forbidden = set()
    groups = [post, ins, straddle, before] + [[r for r in post if E._season(r["entry_date"]) == s]
                                              for s in {E._season(r["entry_date"]) for r in post}]
    for rows in groups:
        for key in ("gross", "net", "control_mean"):
            forbidden.add(mean_bps(rows, key))
    assert mean_bps(post, "control_mean") > 200                                       # the planted market move is large

    def numbers(obj, path=""):
        if isinstance(obj, dict):
            for k, v in obj.items():
                yield from numbers(v, f"{path}/{k}")
        elif isinstance(obj, list):
            for v in obj:
                yield from numbers(v, path)
        elif isinstance(obj, (int, float)) and not isinstance(obj, bool):
            yield path, float(obj)

    shown = (list(numbers(out["result"])) + list(numbers(out["controls_twins"]))
             + list(numbers(sens, "/sensitivities")))
    fractional = np.array([v for _, v in shown if v != round(v)])                    # means carry decimals; counts do not
    for value in forbidden:
        assert not np.any(np.abs(fractional - value) <= 0.015), value
    raw_keys = [p for p, _ in shown if re.search(r"(^|[/_])raw([/_]|$)", p.lower())]
    assert raw_keys and all("/raw_entries_before_2026_01_03/" in p for p in raw_keys)
    block = out["result"]["index_information"]["raw_entries_before_2026_01_03"]
    assert block["n"] == len(before) - len(straddle)
    assert block["n_hidden_entry_before_cutoff_exit_after"] == len(straddle)
    for season, v in out["result"]["seasons"]["by_season_abnormal"].items():
        if season.startswith("2026"):
            assert abs(v["mean_net_abnormal_bps"]) < 150
    # the local ledger and its CSV: no raw (not control-netted) return for entries from the cutoff (B3), nor for holds
    # (the event's or a control's) that end on or after it (I37), and no price level that would rebuild one (I42)
    assert E.INDEX_HIDDEN_LEDGER_COLUMNS == E.RAW_LEDGER_COLUMNS + ("prev_close", "shares_at_400")
    hidden_keys = {(str(r["cik"]), date.fromordinal(r["anchor"]).isoformat()) for r in rows_all
                   if E.raw_hidden(eng, r, E.INDEX_CUTOFF)}
    RUN.write_primary(out, tmp_path, {"synthetic": True})
    with (tmp_path / "EVENT_LEDGER.csv").open(newline="") as handle:
        written = list(csv.DictReader(handle))
    assert len(written) == len(out["ledger"])
    for ledger in (out["ledger"], written):
        late = [r for r in ledger if (str(r["cik"]), r["anchor"]) in hidden_keys]
        late_ins = [r for r in late if r["status"] == "in_sample"]
        shown_ins = [r for r in ledger if (str(r["cik"]), r["anchor"]) not in hidden_keys and r["status"] == "in_sample"]
        assert len(late_ins) == len(post) + len(straddle) and shown_ins
        assert all(r[col] == "" for r in late for col in E.INDEX_HIDDEN_LEDGER_COLUMNS)
        assert all(r[col] != "" for r in shown_ins for col in E.RAW_LEDGER_COLUMNS + ("prev_close",))
        assert all(r["shares_at_400"] != "" for r in shown_ins if r["R"] != "")
        # kept: the abnormal figures, the coarse liquidity measure and the cost tier; R is a volatility, not a price
        assert all(r[col] != "" for r in late_ins for col in ("abnormal_net", "median_dollar_volume_20", "cost_bps_side"))
        assert any(r["R"] != "" for r in late_ins)
    # the same market without the 2026 move: every raw figure still shown, and every abnormal figure of a hold that
    # ends before the cutoff, is unchanged; the move does reach the hidden holds
    quiet = E.primary_study(RUN.dataset_from_raw(RUN.synthetic_raw(n_firms=120, drift_bps=0.0, seed=8)),
                            mde_bps=49.7, draws=99)
    calm_block = quiet["result"]["index_information"]["raw_entries_before_2026_01_03"]
    for key, value in block.items():
        if key != "unmatched_n_entries_from_cutoff":                         # a count of 2026 decisions, not a return
            assert calm_block[key] == value, key
    calm = {(r["cik"], r["anchor"]): r for r in quiet["rows"]}
    assert any(calm[(r["cik"], r["anchor"])]["control_mean"] != r["control_mean"] for r in straddle)
    # the previous closes of 2026 entries carry the planted move (so showing them would leak it); the ledger hides them.
    # The move starts on 2026-01-05, so entries from 2026-01-06 have a moved previous close
    moved = [r for r in post if r["entry_date"] > date(2026, 1, 5)
             and "prev_close" in calm.get((r["cik"], r["anchor"]), {})]
    assert len(moved) > 40 and all(r["prev_close"] > calm[(r["cik"], r["anchor"])]["prev_close"] for r in moved)
    calm_ledger = {(str(r["cik"]), r["anchor"]): r for r in quiet["ledger"]}
    for r in out["ledger"]:
        key = (str(r["cik"]), r["anchor"])
        if key not in hidden_keys:
            assert all(calm_ledger[key][c] == r[c] for c in E.INDEX_HIDDEN_LEDGER_COLUMNS + ("abnormal_net",)), key
    hidden = E.run_study(ds, mde_bps=49.7, draws=99, with_sensitivities=False, index_cutoff=date(2024, 12, 9))
    block = hidden["result"]["index_information"]["raw_entries_before_2026_01_03"]
    assert block["n"] == 0 and block["mean_event_gross_bps"] is None and block["mean_control_bps"] is None
    assert all(r[col] == "" for r in hidden["ledger"] for col in E.INDEX_HIDDEN_LEDGER_COLUMNS)


def test_dataset_admission_stops_on_bad_snapshots():
    raw = mini_raw(base_stocks(), base_filings())
    gone = copy.deepcopy(raw)
    del gone["grouped"][DAYS[10]]
    with pytest.raises(E.DataError, match="not served"):
        RUN.dataset_from_raw(gone)
    adjusted = copy.deepcopy(raw)
    adjusted["grouped"][DAYS[3]]["adjusted"] = True
    with pytest.raises(E.DataError, match="unadjusted"):
        RUN.dataset_from_raw(adjusted)
    no_snap = copy.deepcopy(raw)
    no_snap["reference"].pop(DAYS[0])
    with pytest.raises(E.DataError, match="snapshots"):
        RUN.dataset_from_raw(no_snap)
    with pytest.raises(E.DataError, match="reference snapshot"):                     # 222 CS rows < 5000 / 5
        E.build_dataset(first=FIRST, last=LAST, grouped=sorted(raw["grouped"].items()), reference=raw["reference"],
                        splits=[], dividends=[], submissions=[], min_tickers=E.MIN_TICKERS)


def test_acceptance_hour_profile_counts_only():
    sub = {"recent": {"form": ["8-K", "8-K", "10-Q"], "items": ["2.02,9.01", "2.02", ""],
                      "acceptanceDateTime": ["2025-03-10T20:05:00.000Z", "2025-01-10T21:05:00.000Z", "2025-03-10T20:05:00.000Z"]}}
    prof = E.acceptance_hour_profile([(1, sub)])
    assert prof == {"by_et_hour_reading_utc": {16: 2}, "by_raw_clock_hour": {20: 1, 21: 1}}


# ------------------------------------------------------------------------------------------------ runner gates and code freeze


def _gz(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt") as handle:
        json.dump(payload, handle)


SHORT = (date(2025, 1, 2), date(2025, 6, 30))     # a short synthetic window keeps the full-run tests quick


def fake_registry(monkeypatch, tmp_path) -> list[dict]:
    """An in-memory registry: append_event appends here (refusing a repeated event id). The real file is never used."""
    store: list[dict] = []

    def append(event):
        if any(r.get("event_id") == event["event_id"] for r in store):
            return False
        store.append(event)
        return True

    monkeypatch.setattr(REG, "PATH", tmp_path / "registry_must_stay_unused.jsonl")
    monkeypatch.setattr(REG, "append_event", append)
    monkeypatch.setattr(REG, "read_registry", lambda: list(store))
    return store


def write_manifest(root: Path, data: Path, digest: str) -> Path:
    files = {p.relative_to(root).as_posix(): RUN.sha_file(p) for p in sorted((data / "raw").rglob("*.json.gz"))}
    manifest = data / "MANIFEST.json"
    manifest.write_text(json.dumps({"spec_sha256": digest, "sha256": files}))
    return manifest


def write_layout(root: Path, raw: dict | None = None, *, first: date = date(2024, 12, 9),
                 last: date = date(2026, 6, 30)) -> dict:
    """A frozen test spec, the acquisition layout (two placeholder files, or a synthetic market), MANIFEST.json and the
    registry rows up to the receipt, all under `root`."""
    spec = root / "docs" / "SPEC.json"
    spec.parent.mkdir(parents=True, exist_ok=True)
    spec.write_text(json.dumps({"data": {"first_session": first.isoformat(), "last_session": last.isoformat(),
                                         "index_option": "release"},
                                "power_G3": {"summary": {"release/T1": {"mde_bps_sigma5_rho0.01": 49.7}}}}) + "\n")
    digest = hashlib.sha256(spec.read_bytes()).hexdigest()
    sha = root / "docs" / "SPEC.sha256"
    sha.write_text(f"{digest}  SPEC.json\n")
    data = root / "data" / "research" / "pre_earn_drift_v1"
    if raw is None:
        _gz(data / "raw" / "grouped_daily" / "2024-12-09.json.gz", {"results": []})
        _gz(data / "raw" / "edgar_submissions" / "CIK0000000001.json.gz", {"recent": {}})
    else:
        RUN.write_raw(raw, data / "raw")
    manifest = write_manifest(root, data, digest)
    manifest_sha = RUN.sha_file(manifest)
    rows = [{"event_id": "approval", "event_type": "research_decision", "name": GATES.APPROVAL, "spec_sha256": digest},
            {"event_id": "t1", "event_type": "experiment_registration", "strategy_id": GATES.TRIAL,
             "spec_sha256": digest},
            {"event_id": "acq", "event_type": "dataset_acquisition_registration", "name": GATES.ACQ,
             "payload": {"spec_sha256": digest}},
            {"event_id": "receipt", "event_type": "dataset_acquisition_receipt", "name": GATES.ACQ + "-RECEIPT",
             "payload": {"acquisition": GATES.ACQ, "spec_sha256": digest, "manifest_sha256": manifest_sha}}]
    return {"spec": spec, "sha": sha, "data": data, "raw": data / "raw", "manifest": manifest,
            "manifest_sha": manifest_sha, "digest": digest, "rows": rows}


def point_runner(monkeypatch, root: Path, lay: dict) -> None:
    for name, value in (("ROOT", root), ("SPEC", lay["spec"]), ("SHA", lay["sha"]), ("DATA", lay["data"]),
                        ("RAW", lay["raw"]), ("MANIFEST", lay["manifest"]), ("OUT", root / "reports" / "run_v1")):
        monkeypatch.setattr(RUN, name, value)


def admission_row(digest: str, manifest_sha: str, code: dict | None = None) -> dict:
    code = code or E.code_sha256(ROOT)
    payload = {"spec_sha256": digest, "manifest_sha256": manifest_sha,
               **{key: code[path] for key, path in GATES.ADMISSION_PINS.items()}}
    return {"event_id": "admission-" + GATES.canonical_sha(payload)[:16], "event_type": "research_decision",
            "name": GATES.ADMISSION_PASSED, "spec_sha256": digest, "payload": payload}


def freeze_row(digest: str, admission: dict) -> dict:
    return _load("pre_earn_drift_code_freeze").freeze_event(digest, E.code_sha256(ROOT), "test", admission["event_id"],
                                                            "0" * 40)


# an isolated git identity and configuration for the temporary repositories below (never the user's settings)
GIT_ENV = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": "test",
           "GIT_AUTHOR_EMAIL": "test@example.invalid", "GIT_COMMITTER_NAME": "test",
           "GIT_COMMITTER_EMAIL": "test@example.invalid"}


def git(repo: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=True, timeout=120,
                          env={**os.environ, **GIT_ENV})
    return done.stdout.decode()


def committed_code(dest: Path, append: dict | None = None) -> Path:
    """A temporary git repository holding a copy of every CODE_FILE (with `append`ed bytes per path), committed at
    HEAD: the code freeze's git check passes there. Never the working repository."""
    for rel in E.CODE_FILES:
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((ROOT / rel).read_bytes() + (append or {}).get(rel, b""))
    git(dest, "init", "-q")
    git(dest, "add", "--", *E.CODE_FILES)
    git(dest, "commit", "-q", "--no-verify", "-m", "code")
    return dest


@pytest.fixture()
def gated(tmp_path, monkeypatch):
    store = fake_registry(monkeypatch, tmp_path)
    lay = write_layout(tmp_path)
    point_runner(monkeypatch, tmp_path, lay)
    admission = admission_row(lay["digest"], lay["manifest_sha"])
    return tmp_path, lay["rows"] + [admission, freeze_row(lay["digest"], admission)], store


def test_runner_gate_passes_only_when_everything_matches(gated):
    root, rows, store = gated
    ctx = RUN.gate(rows)
    assert len(ctx["files"]) == 2 and ctx["code_sha256"] == E.code_sha256(ROOT)
    assert ctx["admission_event_id"] == rows[-2]["event_id"] == rows[-1]["payload"]["admission_event_id"]
    assert set(E.CODE_FILES) == set(ctx["code_sha256"]) and len(E.CODE_FILES) == 11
    assert {"src/data_acquisition/protected.py", "src/research/experiment_registry.py",
            "scripts/research/pre_earn_drift_admission.py", "src/research/pre_earn_drift_gates.py",
            "tests/test_pre_earn_drift_admission.py"} <= set(E.CODE_FILES)
    assert store == []                                                                 # a gate check records nothing


def _without(rows, event_type, name=None):
    return [r for r in rows if not (r.get("event_type") == event_type and (name is None or r.get("name") == name))]


@pytest.mark.parametrize("case, message", [
    ("no_freeze", "no PRE-EARN-DRIFT-v1-CODE-FREEZE"), ("stale_code", "code differs"), ("two_freezes", "exactly one"),
    ("no_receipt", "dataset_acquisition_receipt"), ("outcome", "already recorded"), ("run_exists", "runs once"),
    ("tampered", "manifest hash"), ("unlisted", "unlisted"), ("freeze_other_spec", "another spec hash"),
    ("run_started", "RUN-STARTED row exists"), ("run_started_any_type", "RUN-STARTED row exists"),
    ("no_admission", "no PRE-EARN-DRIFT-v1-ADMISSION-PASSED"),
    ("admission_other_manifest", "no PRE-EARN-DRIFT-v1-ADMISSION-PASSED"),
    ("admission_stale_engine", "no PRE-EARN-DRIFT-v1-ADMISSION-PASSED"),
    ("admission_stale_admission_code", "no PRE-EARN-DRIFT-v1-ADMISSION-PASSED"),
    ("admission_stale_calendar", "no PRE-EARN-DRIFT-v1-ADMISSION-PASSED"),
    ("admission_other_spec", "no PRE-EARN-DRIFT-v1-ADMISSION-PASSED"),
    ("freeze_names_other_admission", "another admission event"),
    ("runtime_mismatch", "numpy_version differs"), ("freeze_without_runtime", "python_version differs")])
def test_runner_refuses(gated, monkeypatch, case, message):
    root, rows, store = gated
    admission = rows[-2]
    if case.startswith("admission_"):
        rows[-2] = admission = copy.deepcopy(admission)
    if case == "no_freeze":
        rows = _without(rows, "research_decision", RUN.CODE_FREEZE)
    elif case == "stale_code":
        rows[-1] = copy.deepcopy(rows[-1])
        rows[-1]["payload"]["code_sha256"]["src/research/pre_earn_drift.py"] = "0" * 64
    elif case == "two_freezes":
        rows = rows + [copy.deepcopy(rows[-1])]
    elif case == "no_receipt":
        rows = _without(rows, "dataset_acquisition_receipt")
    elif case == "outcome":
        rows = rows + [{"event_type": "experiment_outcome", "strategy_id": RUN.TRIAL}]
    elif case == "run_exists":
        RUN.OUT.mkdir(parents=True)
    elif case == "tampered":
        _gz(RUN.RAW / "grouped_daily" / "2024-12-09.json.gz", {"results": [{"T": "X"}]})
    elif case == "unlisted":
        _gz(RUN.RAW / "grouped_daily" / "2024-12-10.json.gz", {"results": []})
    elif case == "freeze_other_spec":
        rows[-1] = copy.deepcopy(rows[-1])
        rows[-1]["spec_sha256"] = rows[-1]["payload"]["spec_sha256"] = "f" * 64
    elif case == "run_started":
        rows = rows + [{"event_id": "x", "event_type": "research_decision", "name": GATES.RUN_STARTED}]
    elif case == "run_started_any_type":
        rows = rows + [{"event_id": "y", "name": GATES.RUN_STARTED, "spec_sha256": "0" * 64}]
    elif case == "no_admission":
        rows = _without(rows, "research_decision", GATES.ADMISSION_PASSED)
    elif case == "admission_other_manifest":
        admission["payload"]["manifest_sha256"] = "0" * 64
    elif case == "admission_stale_engine":
        admission["payload"]["engine_sha256"] = "0" * 64
    elif case == "admission_stale_admission_code":
        admission["payload"]["admission_code_sha256"] = "0" * 64
    elif case == "admission_stale_calendar":       # differs from the current file and the CODE-FREEZE pin
        admission["payload"]["calendar_sha256"] = "0" * 64
    elif case == "admission_other_spec":
        admission["spec_sha256"] = "0" * 64
    elif case == "freeze_names_other_admission":
        rows[-1] = copy.deepcopy(rows[-1])
        rows[-1]["payload"]["admission_event_id"] = "another"
    elif case == "runtime_mismatch":               # say the .venv was upgraded after the freeze: other random streams
        frozen = GATES.runtime()
        monkeypatch.setattr(GATES, "runtime", lambda: {**frozen, "numpy_version": "0.0.0"})
    elif case == "freeze_without_runtime":         # a freeze that recorded no versions cannot run
        rows[-1] = copy.deepcopy(rows[-1])
        del rows[-1]["payload"]["python_version"]
    with pytest.raises(SystemExit, match=message):
        RUN.run(rows)
    assert case == "run_exists" or not RUN.OUT.exists()
    assert store == []                                                     # refused before any RUN-STARTED append


@pytest.fixture(scope="module")
def short_raw():
    return RUN.synthetic_raw(n_firms=60, drift_bps=0.0, seed=21, first=SHORT[0], last=SHORT[1])


@pytest.fixture()
def ready(tmp_path, monkeypatch, short_raw):
    """A complete synthetic acquisition with every registry record the run needs; the runner points at it."""
    store = fake_registry(monkeypatch, tmp_path)
    lay = write_layout(tmp_path, short_raw, first=SHORT[0], last=SHORT[1])
    point_runner(monkeypatch, tmp_path, lay)
    monkeypatch.setattr(RUN, "MIN_TICKERS", 1)
    admission = admission_row(lay["digest"], lay["manifest_sha"])
    store.extend(lay["rows"] + [admission, freeze_row(lay["digest"], admission)])
    return store


def test_single_run_records_its_start_writes_the_primary_result_then_the_sensitivities(ready, capsys):
    store = ready
    n = len(store)
    assert RUN.run(store) == 0
    assert [e["name"] for e in store[n:]] == [GATES.RUN_STARTED]
    event = store[n]
    assert event["event_type"] == "research_decision" and event["status"] == "RUN_STARTED"
    assert event["event_id"] == GATES.canonical_sha({"event": "research_decision", "name": GATES.RUN_STARTED,
                                                     "spec": event["spec_sha256"]})
    assert list(event["payload"]) == ["spec_sha256", "trial", "code_freeze_event_id", "admission_event_id",
                                      "manifest_sha256", "python_version", "numpy_version", "platform", "started_utc"]
    assert event["payload"]["admission_event_id"] == store[n - 2]["event_id"]
    assert event["payload"]["code_freeze_event_id"] == store[n - 1]["event_id"]
    for name in ("RUN_STARTED.json", "EVENT_LEDGER.csv", "CONTROLS_TWINS_SUMMARY.json", "RESULT.json",
                 "SENSITIVITIES.json"):
        assert (RUN.OUT / name).exists(), name
    assert not (RUN.OUT / "RUN_FAILED.json").exists() and not list(RUN.OUT.glob(".*.partial"))
    result = json.loads((RUN.OUT / "RESULT.json").read_text())
    sens = json.loads((RUN.OUT / "SENSITIVITIES.json").read_text())
    mirror = json.loads((RUN.OUT / "RUN_STARTED.json").read_text())
    assert result["run_started_event_id"] == sens["run_started_event_id"] == mirror["run_started_event_id"]
    assert result["run_started_event_id"] == event["event_id"] and result["synthetic"] is False
    assert mirror["registry_event"] == event                                   # the row exactly as appended
    assert "entry_lag_3" in sens and '"entry_lag_3"' not in (RUN.OUT / "RESULT.json").read_text()
    assert result["counts"]["in_sample"] > 0                                  # the run measured events
    assert json.loads(capsys.readouterr().out.strip()) == result["headline"]
    with pytest.raises(SystemExit, match="runs once"):
        RUN.run(store)                                                        # the run folder exists
    shutil.rmtree(RUN.OUT)
    with pytest.raises(SystemExit, match="RUN-STARTED row exists"):
        RUN.run(store)                                                        # the registry row alone refuses
    assert len(store) == n + 1


def test_a_refused_start_event_stops_before_any_data_is_read(ready, monkeypatch):
    monkeypatch.setattr(REG, "append_event", lambda event: False)
    monkeypatch.setattr(E, "load_raw_dir", lambda *a, **k: pytest.fail("data were read after a refused start"))
    with pytest.raises(SystemExit, match="not appended"):
        RUN.run(ready)
    assert not RUN.OUT.exists()


def test_a_crash_in_the_sensitivities_keeps_the_primary_result_and_records_the_failure(ready, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("sensitivity failed at -0.0123 and 1.5e-3 on 2026-01-05 (3 events)")

    monkeypatch.setattr(E, "sensitivities", boom)
    with pytest.raises(RuntimeError):
        RUN.run(ready)
    failed = json.loads((RUN.OUT / "RUN_FAILED.json").read_text())
    assert failed["stage"] == "sensitivities" and failed["exception_class"] == "RuntimeError"
    assert failed["message"] == "sensitivity failed at # and # on 2026-01-05 (3 events)"
    for name in ("RUN_STARTED.json", "EVENT_LEDGER.csv", "CONTROLS_TWINS_SUMMARY.json", "RESULT.json"):
        assert (RUN.OUT / name).exists(), name
    assert not (RUN.OUT / "SENSITIVITIES.json").exists()
    assert [e["name"] for e in ready if e.get("name") == GATES.RUN_STARTED] == [GATES.RUN_STARTED]
    with pytest.raises(SystemExit, match="runs once"):
        RUN.run(ready)                                                       # consumed; nothing retries


def test_an_interrupt_while_loading_consumes_the_run_and_records_the_stage(ready, monkeypatch):
    def interrupt(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(E, "load_raw_dir", interrupt)
    with pytest.raises(KeyboardInterrupt):
        RUN.run(ready)
    failed = json.loads((RUN.OUT / "RUN_FAILED.json").read_text())
    assert failed["stage"] == "load_data" and failed["exception_class"] == "KeyboardInterrupt"
    assert not (RUN.OUT / "RESULT.json").exists() and (RUN.OUT / "RUN_STARTED.json").exists()


def test_sigterm_while_loading_consumes_the_run_and_records_the_stage(ready, monkeypatch):
    before = signal.getsignal(signal.SIGTERM)

    def terminate(*args, **kwargs):
        os.kill(os.getpid(), signal.SIGTERM)       # Python's default would end the process with no failure record
        raise AssertionError("SIGTERM did not interrupt the run")

    monkeypatch.setattr(E, "load_raw_dir", terminate)
    with pytest.raises(RUN.Terminated, match="SIGTERM"):
        RUN.run(ready)
    failed = json.loads((RUN.OUT / "RUN_FAILED.json").read_text())
    assert failed["stage"] == "load_data" and failed["exception_class"] == "Terminated"
    assert not (RUN.OUT / "RESULT.json").exists() and (RUN.OUT / "RUN_STARTED.json").exists()
    assert signal.getsignal(signal.SIGTERM) == before                       # the previous handler is back


def test_a_signal_while_the_failure_record_is_written_cannot_stop_it(ready, monkeypatch):
    def fail(*args, **kwargs):
        raise E.DataError("bars for 2026-01-05 malformed")

    real_write = RUN.write_failure

    def write_after_sigterm(path, stage, exc):
        os.kill(os.getpid(), signal.SIGTERM)        # ignored now: the record must still be written
        real_write(path, stage, exc)

    monkeypatch.setattr(E, "load_raw_dir", fail)
    monkeypatch.setattr(RUN, "write_failure", write_after_sigterm)
    with pytest.raises(E.DataError):
        RUN.run(ready)
    failed = json.loads((RUN.OUT / "RUN_FAILED.json").read_text())
    assert failed["stage"] == "load_data" and failed["exception_class"] == "DataError"


def test_sighup_raises_unless_already_ignored_as_under_nohup():
    saved = signal.getsignal(signal.SIGHUP)
    try:
        signal.signal(signal.SIGHUP, signal.SIG_DFL)
        with pytest.raises(RUN.Terminated, match="SIGHUP"):
            with RUN.termination_raises():
                assert signal.getsignal(signal.SIGHUP) is RUN._raise_terminated    # guard: never send it unhandled
                os.kill(os.getpid(), signal.SIGHUP)
        assert signal.getsignal(signal.SIGHUP) == signal.SIG_DFL
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
        with RUN.termination_raises():
            assert signal.getsignal(signal.SIGHUP) == signal.SIG_IGN               # nohup: a closed terminal is no stop
            assert signal.getsignal(signal.SIGTERM) is RUN._raise_terminated
            os.kill(os.getpid(), signal.SIGHUP)                                     # ignored: nothing raised
        assert signal.getsignal(signal.SIGHUP) == signal.SIG_IGN
    finally:
        signal.signal(signal.SIGHUP, saved)


def test_failure_messages_mask_every_decimal_number():
    exc = ValueError("abnormal 0.0153, raw -2.5e-02 and .75; 12 events, nan, 2026-02-03, 1E5")
    assert GATES.safe_message(exc) == "abnormal #, raw # and #; 12 events, #, 2026-02-03, #"
    assert len(GATES.safe_message(ValueError("x" * 999))) == 300


def freeze_setup(tmp_path: Path, monkeypatch):
    """The code-freeze script pointed at a frozen test spec, an in-memory registry holding the T1 registration, and a
    committed copy of the code in a temporary git repository."""
    F = _load("pre_earn_drift_code_freeze")
    spec = tmp_path / "S.json"
    spec.write_text('{"id": "PRE-EARN-DRIFT-v1"}\n')
    digest = hashlib.sha256(spec.read_bytes()).hexdigest()
    (tmp_path / "S.sha256").write_text(f"{digest}  S.json\n")
    monkeypatch.setattr(F, "SPEC", spec)
    monkeypatch.setattr(F, "SHA", tmp_path / "S.sha256")
    monkeypatch.setattr(F, "OUT", tmp_path / "run_v1")
    monkeypatch.setattr(F, "ROOT", committed_code(tmp_path / "code"))
    store = fake_registry(monkeypatch, tmp_path)
    store.append({"event_id": "t1", "event_type": "experiment_registration", "strategy_id": F.TRIAL,
                  "spec_sha256": digest})
    return F, digest, store


def test_code_freeze_needs_a_matching_admission_records_once_and_refuses_another_map(tmp_path, monkeypatch):
    F, digest, store = freeze_setup(tmp_path, monkeypatch)
    manifest = "m" * 64
    code = E.code_sha256(ROOT)
    for missing, row in (
            ("OWNER-APPROVAL", {"event_id": "a", "event_type": "research_decision", "name": F.APPROVAL,
                                "spec_sha256": digest}),
            ("DATA-MASSIVE-EDGAR", {"event_id": "q", "event_type": "dataset_acquisition_registration",
                                    "name": GATES.ACQ, "payload": {"spec_sha256": digest}}),
            ("dataset_acquisition_receipt", {"event_id": "r", "event_type": "dataset_acquisition_receipt",
                                             "name": GATES.ACQ + "-RECEIPT", "payload": {
                                                 "acquisition": GATES.ACQ, "spec_sha256": digest,
                                                 "manifest_sha256": manifest}}),
            ("ADMISSION-PASSED", admission_row(digest, manifest, {**code, GATES.ENGINE_FILE: "0" * 64})),
            ("ADMISSION-PASSED", admission_row(digest, "n" * 64)),
            ("ADMISSION-PASSED", admission_row(digest, manifest, {**code, GATES.CALENDAR_FILE: "0" * 64}))):
        with pytest.raises(SystemExit, match=missing):
            F.record(store)
        store.append(row)
    with pytest.raises(SystemExit, match="ADMISSION-PASSED"):
        F.record(store)                                          # stale and other-manifest admissions never match
    good = admission_row(digest, manifest)
    store.append(good)
    n = len(store)
    assert F.record(store) == 0 and len(store) == n + 1
    freeze = store[-1]
    assert freeze["name"] == GATES.CODE_FREEZE and freeze["spec_sha256"] == digest
    assert freeze["payload"]["code_sha256"] == code and freeze["payload"]["admission_event_id"] == good["event_id"]
    assert {"python_version", "numpy_version", "platform"} <= set(freeze["payload"])
    assert freeze["payload"]["git_commit"] == git(F.ROOT, "rev-parse", "HEAD").strip()
    assert freeze["payload"]["code_files_tracked_clean"] is True
    assert F.record(store) == 0 and len(store) == n + 1                       # the same map again: nothing new
    store[-1] = copy.deepcopy(store[-1])
    store[-1]["payload"]["code_sha256"]["tests/test_pre_earn_drift.py"] = "0" * 64
    with pytest.raises(SystemExit, match="another code map"):
        F.record(store)
    store.pop()
    store.append({"event_id": "s", "event_type": "research_decision", "name": GATES.RUN_STARTED})
    with pytest.raises(SystemExit, match="RUN-STARTED"):
        F.record(store)                                          # the code cannot be frozen after the run started


def test_code_freeze_refuses_code_that_git_cannot_rebuild_and_pins_the_commit(tmp_path, monkeypatch):
    F, digest, store = freeze_setup(tmp_path, monkeypatch)
    manifest = "m" * 64
    store.extend([{"event_id": "a", "event_type": "research_decision", "name": F.APPROVAL, "spec_sha256": digest},
                  {"event_id": "q", "event_type": "dataset_acquisition_registration", "name": GATES.ACQ,
                   "payload": {"spec_sha256": digest}},
                  {"event_id": "r", "event_type": "dataset_acquisition_receipt", "name": GATES.ACQ + "-RECEIPT",
                   "payload": {"acquisition": GATES.ACQ, "spec_sha256": digest, "manifest_sha256": manifest}},
                  admission_row(digest, manifest)])
    repo, rel = F.ROOT, "tests/test_pre_earn_drift.py"          # a CODE_FILE outside the admission pins
    assert F.git_state(repo, E.CODE_FILES, E.code_sha256(repo)) == {
        "git_commit": git(repo, "rev-parse", "HEAD").strip(), "code_files_tracked_clean": True, "untracked": [],
        "uncommitted_changes": [], "committed_bytes_differ": []}
    (repo / rel).write_bytes((repo / rel).read_bytes() + b"# edited\n")
    git(repo, "update-index", "--assume-unchanged", "--", rel)  # git status hides the edit; the committed bytes do not
    with pytest.raises(SystemExit, match="untracked 0, uncommitted changes 0, committed bytes differ 1"):
        F.record(store)
    git(repo, "update-index", "--no-assume-unchanged", "--", rel)
    with pytest.raises(SystemExit, match="untracked 0, uncommitted changes 1, committed bytes differ 1"):
        F.record(store)                                          # an uncommitted change
    git(repo, "add", "--", rel)
    with pytest.raises(SystemExit, match="untracked 0, uncommitted changes 1, committed bytes differ 1"):
        F.record(store)                                          # staged, not committed
    git(repo, "rm", "-q", "--cached", "--", rel)
    git(repo, "commit", "-q", "--no-verify", "-m", "untrack")
    with pytest.raises(SystemExit, match="untracked 1"):
        F.record(store)                                          # not tracked at all
    assert not GATES.named(store, GATES.CODE_FREEZE)
    git(repo, "add", "--", rel)
    git(repo, "commit", "-q", "--no-verify", "-m", "track")
    assert F.record(store) == 0                                  # committed: the freeze records HEAD
    freeze = store[-1]
    assert freeze["name"] == GATES.CODE_FREEZE and freeze["payload"]["code_sha256"] == E.code_sha256(repo)
    assert freeze["payload"]["git_commit"] == git(repo, "rev-parse", "HEAD").strip()
    assert git(repo, "show", f"{freeze['payload']['git_commit']}:{rel}").encode() == (repo / rel).read_bytes()


# ------------------------------------------------------------------------------------------------ pre-freeze fixes


def test_interpretations_are_append_only():
    it = E.INTERPRETATIONS
    assert hashlib.sha256("\n".join(it[:26]).encode()).hexdigest() == (
        "570049983b2778ede464fadf80f50ef9b45387afd9a76f7fc0dde50a1a3186d2")              # I1..I26 as frozen 2026-12-02
    assert [x.split()[0] for x in it] == [f"I{k}" for k in range(1, len(it) + 1)] and len(it) >= 41
    f4 = it[40]                                                      # what the vendor close is (F4), with its sources
    assert f4.startswith("I41 Massive grouped-daily") and "confidence high" in f4 and "after_exit_close" in f4
    assert len(re.findall(r"https://\S+", f4)) == 7 and "no other close field" in f4


def test_primary_result_is_identical_with_and_without_sensitivities():
    raw = RUN.synthetic_raw(n_firms=80, drift_bps=20.0, seed=4, first=SHORT[0], last=SHORT[1])
    ds = RUN.dataset_from_raw(raw)
    with_s = E.run_study(ds, mde_bps=49.7, draws=199)
    without = E.run_study(ds, mde_bps=49.7, draws=199, with_sensitivities=False)
    assert with_s["sensitivities"]["report_only"] is True and without["sensitivities"] is None
    assert with_s["result"]["counts"]["in_sample"] > 20
    for key in ("result", "controls_twins", "ledger"):
        assert RUN._dump(with_s[key]) == RUN._dump(without[key]), key
    primary = E.primary_study(ds, mde_bps=49.7, draws=199)
    before = RUN._dump(primary["ledger"])
    E.sensitivities(primary["engine"], primary["rows"], 199)
    assert RUN._dump(E.ledger_rows(primary["engine"], primary["rows"])) == before    # no primary row is touched


def test_missing_acceptance_reads_1730_et_on_the_filing_date_and_the_edgar_lower_bound_applies():
    rows, counts = E.item202_filings({"recent": {
        "form": ["8-K"] * 6, "items": ["2.02,9.01"] * 6,
        "reportDate": ["2025-03-20", "2023-08-31", "2023-08-31", "2023-09-01", "2023-09-01", "2025-03-19"],
        "acceptanceDateTime": ["", "", "2023-09-01T03:59:59.000Z", "2023-09-01T04:00:00.000Z", "", ""],
        "filingDate": ["2025-03-21", "2023-08-31", "2023-08-31", "2023-09-01", "2023-09-01", ""],
        "accessionNumber": ["a", "b", "c", "d", "e", "f"]}})
    assert counts["accepted_before_edgar_from"] == 2                                 # b (fallback) and c (23:59:59 ET)
    assert counts["acceptance_from_filing_date"] == 2 and counts["item202_8k"] == 3
    assert counts["no_acceptance_no_filing_date"] == 1                               # f: dropped, never dated from 03-19
    assert date(2025, 3, 19).toordinal() not in {row[0] for row in rows}
    assert (date(2025, 3, 20).toordinal(), E.et_ms(date(2025, 3, 21), 17, 30), 17 * 60 + 30, True) in rows
    assert (date(2023, 9, 1).toordinal(), E.et_ms(date(2023, 9, 1), 0, 0), 0, False) in rows    # 00:00 ET is kept
    assert (date(2023, 9, 1).toordinal(), E.et_ms(date(2023, 9, 1), 17, 30), 17 * 60 + 30, True) in rows


@pytest.mark.parametrize("case", ["release_filed_on_the_entry_day", "anchor_without_acceptance"])
def test_fallback_acceptance_is_never_known_early_and_flags_the_event(case):
    filings = base_filings()
    if case == "release_filed_on_the_entry_day":
        # report date >= A+300, filed on the entry day without acceptanceDateTime: 17:30 ET is after the 15:50
        # decision, so the release is not known (no skip; the old 00:00 reading skipped it) and it sets the flag
        filings[1] = filings[1] + [("8-K", "2.02,9.01", date(2025, 3, 20), "", ENTRY)]
    else:
        filings[1] = [(f, i, rd, "" if rd == date(2024, 4, 1) else acc, fd) for f, i, rd, acc, fd in filings[1]]
    out = E.primary_study(engine_for(filings=filings).ds, mde_bps=49.7, draws=99)
    r = event_row(out["rows"], 1, date(2024, 4, 1))
    assert r["status"] == "in_sample" and r["fallback_acceptance_used"] is True
    if case == "release_filed_on_the_entry_day":
        assert r["contaminated"] is True and r["contamination_acceptance"] == "at_or_before_exit_close"
    else:
        assert r["contaminated"] is False
    counts = out["result"]["counts"]
    assert counts["n_filings_fallback"] == 1 and counts["n_events_touched_by_fallback"] == 1
    assert counts["n_in_sample_events_touched_by_fallback"] == 1
    flagged = [x for x in out["ledger"] if x["fallback_acceptance_used"] is True]
    assert [(x["cik"], x["anchor"]) for x in flagged] == [(1, "2024-04-01")]
    assert sum(1 for x in out["ledger"] if x["fallback_acceptance_used"] is False) == len(out["ledger"]) - 1


@pytest.mark.parametrize("extra, split", [
    (k8(date(2025, 3, 20), 15, 50, accepted_on=ENTRY), "at_or_before_exit_close"),
    (k8(EXIT, 15, 59, accepted_on=EXIT), "at_or_before_exit_close"),
    (k8(EXIT, 16, 0, accepted_on=EXIT), "at_or_before_exit_close"),                   # at the close
    (k8(EXIT, 16, 0, ss=1, accepted_on=EXIT), "after_exit_close"),
    (k8(EXIT, 16, 5, accepted_on=EXIT), "after_exit_close"),                          # after the MOC exit
])
def test_contamination_keeps_the_literal_flag_and_splits_by_the_exit_close(extra, split):
    filings = base_filings()
    filings[1] = filings[1] + [extra]
    out = E.primary_study(engine_for(filings=filings).ds, mde_bps=49.7, draws=99)
    r = event_row(out["rows"], 1, date(2024, 4, 1))
    assert r["status"] == "in_sample" and r["contaminated"] is True and r["contamination_acceptance"] == split
    counts = out["result"]["counts"]
    other = "after_exit_close" if split == "at_or_before_exit_close" else "at_or_before_exit_close"
    assert counts[f"contaminated_accepted_{split}"] == 1 and counts[f"contaminated_accepted_{other}"] == 0
    assert counts["contaminated_held_through_release"] == 1
    led = next(x for x in out["ledger"] if x["cik"] == 1 and x["anchor"] == "2024-04-01")
    assert led["contaminated"] is True and led["contamination_acceptance"] == split


def test_ledger_shares_apply_the_dollar_volume_cap(monkeypatch):
    ds = engine_for().ds
    out = E.primary_study(ds, mde_bps=49.7, draws=99)
    by_key = {(r["cik"], date.fromordinal(r["anchor"]).isoformat()): r for r in out["rows"]}
    checked = 0
    for led in out["ledger"]:
        if led["shares_at_400"] == "":
            continue
        r = by_key[(led["cik"], led["anchor"])]
        want = np.floor(400.0 / (r["R"] * r["prev_close"]))
        cap = np.floor(0.01 * r["med20"] / r["prev_close"])
        assert led["shares_at_400"] == int(min(want, cap))
        checked += 1
    assert checked
    monkeypatch.setattr(E, "DOLLAR_VOLUME_CAP", 1e-5)                                 # now the cap binds everywhere
    out = E.primary_study(ds, mde_bps=49.7, draws=99)
    r = event_row(out["rows"], 1, date(2024, 4, 1))
    led = next(x for x in out["ledger"] if x["cik"] == 1 and x["anchor"] == "2024-04-01")
    capped = int(np.floor(1e-5 * r["med20"] / r["prev_close"]))
    assert led["shares_at_400"] == capped < int(np.floor(400.0 / (r["R"] * r["prev_close"])))
    sized = out["result"]["sizing"]
    assert sized["risk_400"]["capped_by_1pct_dollar_volume"] == sized["events_with_R"] > 0


def test_control_cleanliness_and_possible_rename_counts():
    stocks = base_stocks()
    stocks["NOCIK"] = {"cik": 0, "close": walk(77), "edgar": False}                    # a CS row without a CIK
    stocks["OLD"] = {"cik": 60, "close": walk(60), "missing": set(range(PE + 3, len(DAYS)))}
    stocks["NEW"] = {"cik": 60, "close": walk(61), "missing": set(range(0, PE + 3))}   # the same CIK, a new ticker
    filings = base_filings()
    filings[60] = list(TGT)
    eng = engine_for(stocks, filings)
    out = E.primary_study(eng.ds, mde_bps=49.7, draws=99)
    clean = out["controls_twins"]["control_cleanliness_report_only"]
    ins = [r for r in out["rows"] if r["status"] == "in_sample"]
    kept = [c for r in ins for c, _ in r["controls"]]
    never = [c for c in kept if c not in eng.ds.filings]                               # fillers file no item 2.02
    assert clean["kept_controls"] == len(kept) and clean["never_excludable_controls"] == len(never) > 0
    assert clean["never_excludable_share"] == round(len(never) / len(kept), 4)
    assert clean["never_excludable_unique_ciks"] == len(set(never))
    snaps = clean["cs_reference_rows_without_cik_by_snapshot"]
    month_first = sorted({min(d for d in DAYS if (d.year, d.month) == (x.year, x.month)) for x in DAYS})
    assert sorted(snaps) == [d.isoformat() for d in month_first]
    for v in snaps.values():
        assert v["cs_rows_xnys_xnas_xase_without_cik"] == 1 == v["cs_rows_without_cik"]
        assert v["share_without_cik"] == round(1 / v["cs_rows"], 4)
    old = event_row(out["rows"], 60, date(2024, 4, 1))
    assert old["ticker"] == "OLD" and old["status"] == "in_sample" and old["delist"]
    renames = out["controls_twins"]["delisting_renames_report_only"]
    assert renames["delisted_events"] == 1 and renames["possible_renames"] == 1
    assert "control_cleanliness_report_only" not in out["result"]["controls_and_twins"]   # the summary file only
    assert out["result"]["sizing"]["risk_400"]["mean_net_abnormal_usd_per_trade_not_tradable"] is not None


# ------------------------------------------------------------------------------------------------ round-1 repairs


def test_a_control_halted_past_the_cutoff_hides_the_event_raw_figures():
    cutoff = E_DAY                     # the event's entry (03-21) and scheduled exit (03-28) are both before it
    out = E.primary_study(engine_for().ds, mde_bps=49.7, draws=99, index_cutoff=cutoff)
    r = event_row(out["rows"], 1, date(2024, 4, 1))
    led = next(x for x in out["ledger"] if x["cik"] == 1 and x["anchor"] == "2024-04-01")
    assert r["status"] == "in_sample" and r["last_exit_p"] == PX and not E.raw_hidden(out["engine"], r, cutoff)
    assert all(led[c] != "" for c in E.INDEX_HIDDEN_LEDGER_COLUMNS)                # raw returns and price levels
    stocks = base_stocks()
    stocks[out["engine"].ds.tickers[r["controls"][0][1]]]["missing"] = {PX}     # a control without an exit bar
    out2 = E.primary_study(engine_for(stocks).ds, mde_bps=49.7, draws=99, index_cutoff=cutoff)
    r2 = event_row(out2["rows"], 1, date(2024, 4, 1))
    led2 = next(x for x in out2["ledger"] if x["cik"] == 1 and x["anchor"] == "2024-04-01")
    assert r2["controls"] == r["controls"] and r2["exit_p"] == PX and r2["control_flags"]["halt"] == 1
    assert r2["last_exit_p"] == PX + 1 and E.raw_hidden(out2["engine"], r2, cutoff)  # the control exits on 03-31
    assert all(led2[c] == "" for c in E.INDEX_HIDDEN_LEDGER_COLUMNS) and led2["abnormal_net"] != ""
    assert led2["R"] == led["R"] != "" and led2["median_dollar_volume_20"] == led["median_dollar_volume_20"] != ""
    block, block2 = (o["result"]["index_information"]["raw_entries_before_2026_01_03"] for o in (out, out2))
    assert block2["n"] == block["n"] - 1 and block2["n_hidden_entry_before_cutoff_exit_after"] == (
        block["n_hidden_entry_before_cutoff_exit_after"] + 1)


def test_a_filing_without_acceptance_or_filing_date_is_dropped_never_dated_from_its_report_date():
    filings = base_filings()
    filings[1] = filings[1] + [("8-K", "2.02,9.01", date(2025, 3, 20), "", ENTRY)]
    raw = mini_raw(base_stocks(), filings)
    raw["submissions"][1]["recent"]["filingDate"][-1] = ""
    out = E.primary_study(RUN.dataset_from_raw(raw), mde_bps=49.7, draws=99)
    r = event_row(out["rows"], 1, date(2024, 4, 1))
    # read at 17:30 ET on its report date (03-20) it would be known before the 15:50 decision on 03-21 and skip the
    # event, although EDGAR may have accepted it days later; dropped, it changes no decision
    assert r["status"] == "in_sample" and r["fallback_acceptance_used"] is False and r["contaminated"] is False
    counts = out["result"]["counts"]
    assert counts["n_filings_no_acceptance_no_filing_date_dropped"] == 1 and counts["n_filings_fallback"] == 0


def test_a_failing_report_only_block_never_touches_the_primary_result(ready, short_raw, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("report-only block failed at -0.0123 on 2026-01-05 (3 events)")

    slots = {"sizing": ("result", "sizing"),
             "control_cleanliness": ("controls_twins", "control_cleanliness_report_only"),
             "possible_renames": ("controls_twins", "delisting_renames_report_only")}
    ds = RUN.dataset_from_raw(short_raw)
    base = E.primary_study(ds, mde_bps=49.7)
    fields = ("verdict", "labels", "decision_inputs", "counts", "headline", "primary_net_abnormal", "event_minus_twin")
    for name, (part, key) in slots.items():
        with monkeypatch.context() as patch:
            patch.setattr(E, name, boom)
            out = E.primary_study(ds, mde_bps=49.7)
        assert out[part][key] == {"report_only": True, "error_stage": name, "error_class": "RuntimeError"}
        for field in fields:
            assert RUN._dump(out["result"][field]) == RUN._dump(base["result"][field]), (name, field)
        assert RUN._dump(out["ledger"]) == RUN._dump(base["ledger"]), name
        assert RUN._dump(out["controls_twins"]["twins"]) == RUN._dump(base["controls_twins"]["twins"]), name
    for name in slots:                                          # the real runner, with all three failing at once
        monkeypatch.setattr(E, name, boom)
    assert RUN.run(ready) == 0
    for name in ("RUN_STARTED.json", "EVENT_LEDGER.csv", "CONTROLS_TWINS_SUMMARY.json", "RESULT.json",
                 "SENSITIVITIES.json"):
        assert (RUN.OUT / name).exists(), name
    assert not (RUN.OUT / "RUN_FAILED.json").exists()
    text = (RUN.OUT / "RESULT.json").read_text() + (RUN.OUT / "CONTROLS_TWINS_SUMMARY.json").read_text()
    assert "0.0123" not in text and "failed at" not in text                     # no exception message is stored
    result = json.loads((RUN.OUT / "RESULT.json").read_text())
    summary = json.loads((RUN.OUT / "CONTROLS_TWINS_SUMMARY.json").read_text())
    assert result["sizing"]["error_stage"] == "sizing"
    assert summary["control_cleanliness_report_only"]["error_stage"] == "control_cleanliness"
    assert summary["delisting_renames_report_only"]["error_stage"] == "possible_renames"
    expected = json.loads(RUN._dump(base["result"]))
    for field in fields:
        assert result[field] == expected[field], field
