"""ALPHA-SCAN v2 engine, admission, code freeze and runner on synthetic data only.

No test opens real market data or the real experiment registry: every registry call goes to an in-memory store, every
layout (PRE-EARN spec, raw files, manifest, run-4 counts, ALPHA-SCAN spec, run folder) lives under pytest's tmp
folders, and git checks run in temporary repositories.
"""
from __future__ import annotations

import copy
import csv
import hashlib
import importlib.util
import io
import json
import math
import os
import random
import shutil
import subprocess
import types
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pytest
from scipy import stats

from src.research import alpha_scan_v2 as AS
from src.research import experiment_registry as REG
from src.research import pre_earn_drift as pe
from src.research import pre_earn_drift_gates as GATES
from src.research.pre_earn_calendar import EARLY_CLOSES, sessions

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"scripts/research/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


RUN = _load("alpha_scan_v2_run")
ADM = _load("alpha_scan_v2_admission")
FRZ = _load("alpha_scan_v2_code_freeze")
APC = _load("alpha_scan_power_counts")
DRAWS = 999                                        # bootstrap draws in the quick study tests (the run uses 9,999)


# ------------------------------------------------------------------------------------------------ synthetic markets


@pytest.fixture(scope="module")
def raw_null():
    return RUN.synthetic_raw(n_firms=420, drift_bps=0.0, seed=11)


@pytest.fixture(scope="module")
def scan_null(raw_null):
    return AS.Scan(RUN.bundle_from_raw(raw_null), counts_only=True)


@pytest.fixture(scope="module")
def study_null(raw_null):
    bundle = RUN.bundle_from_raw(raw_null)
    return AS.study(bundle, n_trials_run=7, n_trials_registration=6, draws=DRAWS,
                    expected_events=RUN.expected_events_of(bundle))


@pytest.fixture(scope="module")
def run4_counts(tmp_path_factory, raw_null):
    """The frozen counts script run on the synthetic market (its bind() and load() pointed at the same data): the
    stand-in for run 4's COUNTS.json. Returns (path, sha256)."""
    tmp = tmp_path_factory.mktemp("apc")
    protocol = tmp / "docs" / "POWER_PROTOCOL_v2.md"
    protocol.parent.mkdir(parents=True)
    protocol.write_text("synthetic protocol\n")

    def load(_files):
        filings, parse_counts, divs = {}, Counter(), []
        lower = pe.et_ms(pe.EDGAR_FROM, 0, 0)

        def subs():
            for cik, payload in sorted(raw_null["submissions"].items()):
                parsed, counts = APC.parse_forms(payload, lower)
                filings[cik] = parsed
                parse_counts.update(counts)
                yield cik, payload

        ds = pe.build_dataset(first=raw_null["first"], last=raw_null["last"],
                              grouped=sorted(raw_null["grouped"].items()), reference=raw_null["reference"],
                              splits=raw_null["splits"], dividends=raw_null["dividends"], submissions=subs(),
                              min_tickers=1)
        return ds, divs, filings, parse_counts

    with pytest.MonkeyPatch.context() as mp:
        for name, value in (("PROTOCOL", protocol), ("ROOT", tmp), ("OUT", tmp / "out"),
                            ("bind", lambda: ("d" * 64, "m" * 64, [])), ("load", load)):
            mp.setattr(APC, name, value)
        assert APC.main() == 0
    path = tmp / "out" / "COUNTS.json"
    return path, GATES.sha_file(path)


def _key(scan: AS.Scan, ev: dict) -> tuple:
    tick = scan.ds.tickers
    return ev["cik"], ev["d0"], ev["z"], ev["in_hold"], tick[ev["j"]], tuple(tick[c] for c in ev["ctl"])


def edgar_cut(raw: dict, day: date) -> dict:
    """The submissions as EDGAR showed them on `day`: every filing with filingDate after it removed."""
    def cut(block: dict) -> dict:
        keep = [i for i, f in enumerate(block.get("filingDate") or []) if f <= day.isoformat()]
        return {k: ([v[i] for i in keep] if isinstance(v, list) else v) for k, v in block.items()}

    return {**raw, "submissions": {c: {**p, "recent": cut(p.get("recent") or {}),
                                       "older": [cut(b) for b in p.get("older") or []]}
                                   for c, p in raw["submissions"].items()}}


# ------------------------------------------------------------------------------------------------ mapping fixtures


def test_acceptance_maps_with_the_1550_cutoff_early_close_holiday_and_weekend():
    cal = pe.Calendar(date(2025, 11, 3), date(2025, 12, 31))
    assert date(2025, 11, 28) in EARLY_CLOSES
    g = {d: i for i, d in enumerate(cal.days)}
    cases = [(date(2025, 11, 26), 15, 49, date(2025, 11, 26)), (date(2025, 11, 26), 15, 50, date(2025, 11, 28)),
             (date(2025, 11, 27), 9, 0, date(2025, 11, 28)),              # Thanksgiving rolls to the next session
             (date(2025, 11, 28), 12, 49, date(2025, 11, 28)), (date(2025, 11, 28), 12, 50, date(2025, 12, 1)),
             (date(2025, 11, 28), 16, 30, date(2025, 12, 1)), (date(2025, 11, 29), 10, 0, date(2025, 12, 1)),
             (date(2025, 11, 30), 18, 0, date(2025, 12, 1)), (date(2025, 12, 5), 16, 30, date(2025, 12, 8))]
    acc = np.array([pe.et_ms(d, h, m) for d, h, m, _ in cases], np.int64)
    got = AS.map_sessions(acc, cal.close_ms, AS.EVENT_CUTOFF_MS)
    assert got.tolist() == [g[want] for *_, want in cases]
    assert got.tolist() == APC.map_sessions(acc, cal.close_ms, APC.EVENT_CUTOFF_MS).tolist()


def test_report_date_rule_forms_and_item_union():
    cal = pe.Calendar(date(2025, 1, 2), date(2025, 6, 30))
    days = cal.data_days()
    data_ord = np.array([d.toordinal() for d in days], np.int64)
    d0 = next(i for i in range(40, 80) if days[i].weekday() == 0)            # a Monday well inside the window
    last_i = len(days) - 1

    def f(day_idx, form="8-K", items=("8.01",), rep: date | None = None, hh=10):
        return (pe.et_ms(days[day_idx], hh, 0), form, frozenset(items), rep.toordinal() if rep else None)

    filings = {
        1: [f(d0, rep=days[d0 - 1])],                                         # report date d0-1: kept
        2: [f(d0, rep=days[d0 - 2])],                                         # d0-2: excluded and counted
        3: [f(d0, rep=days[d0] - timedelta(days=2))],                         # Saturday before Monday d0: kept
        4: [f(d0, rep=None)],                                                 # missing report date: excluded
        5: [f(d0, form="8-K/A", rep=days[d0])],                               # an amendment is no candidate
        6: [f(d0, items=("2.02", "9.01"), rep=days[d0])],                     # earnings 8-K: no candidate
        7: [f(d0, items=("1.01",), rep=days[d0]), f(d0, items=("9.01",), rep=days[d0], hh=12)],   # one event
        8: [f(d0, items=("5.02",), rep=days[d0 - 3])],                        # counted under 1.01 or 5.02 as well
        9: [f(AS.MIN_BARS - 1, rep=days[AS.MIN_BARS - 1]), f(last_i - AS.H, rep=days[last_i - AS.H])],  # outside
    }
    cand, counts = AS.event_candidates(filings, cal.close_ms, cal.off, data_ord, last_i)
    assert set(cand) == {(1, d0), (3, d0), (7, d0)}
    assert cand[(7, d0)] == {"1.01", "9.01"}
    assert counts["filings_report_date_before_d0-1"] == 2 and counts["filings_without_report_date"] == 1
    assert counts["filings_report_date_before_d0-1_items_1.01_or_5.02"] == 1 and counts["candidates_cik_d0"] == 3


def test_parse_forms_fallback_acceptance_dedupe_and_kept_forms():
    payload = {"recent": {"accessionNumber": ["a1", "a1", "a2", "a3", "a4"],
                          "form": ["8-K", "8-K", "8-K", "S-8", "4"],
                          "items": ["1.01, 9.01", "1.01, 9.01", "8.01", "", ""],
                          "acceptanceDateTime": ["2025-03-10T20:05:00.000Z", "2025-03-10T20:05:00.000Z", "",
                                                 "2025-03-11T14:00:00.000Z", "2025-03-11T22:00:00.000Z"],
                          "filingDate": ["2025-03-10", "2025-03-10", "2025-03-12", "2025-03-11", "2025-03-11"],
                          "reportDate": ["2025-03-09", "2025-03-09", "", "", ""]}}
    rows, counts = AS.parse_forms(payload, pe.et_ms(pe.EDGAR_FROM, 0, 0))
    assert [r[1] for r in rows] == ["8-K", "8-K", "4"]                        # S-8 not kept; a1 once
    assert rows[0][2] == frozenset({"1.01", "9.01"}) and rows[0][3] == date(2025, 3, 9).toordinal()
    assert rows[1][0] == pe.et_ms(date(2025, 3, 12), *pe.FALLBACK_ACCEPT_ET) and rows[1][3] is None
    assert counts["acceptance_from_filing_date"] == 1
    assert rows == APC.parse_forms(payload, pe.et_ms(pe.EDGAR_FROM, 0, 0))[0]


# ------------------------------------------------------------------------------------------------ port fidelity


def test_engine_reproduces_every_compared_count_of_the_frozen_counts_script(scan_null, run4_counts):
    ref = json.loads(run4_counts[0].read_text())["AS03"]
    mine = AS.admission_counts(scan_null)
    assert mine["primary_long_events_n"] > 100
    fields = AS.run4_fields_equal(mine, ref)
    assert set(fields) == set(AS.RUN4_COMPARED) and all(fields.values()), fields
    top = list(mine["primary_by_item_top"].items())
    assert len(top) <= 12 and top == sorted(top, key=lambda kv: (-kv[1], kv[0]))           # 8 items here
    assert sum(mine["primary_by_item_all"].values()) >= sum(mine["primary_by_item_top"].values())


def test_run4_top_items_are_checked_against_the_engine_tally_tie_insensitively():
    base = {f"i{k:02d}": 100 - k for k in range(11)}                        # 11 distinct counts above the tie
    tally = {**base, "x": 50, "y": 50, "z": 3}                               # the engine's full tally
    assert AS.top_items_equal({**base, "y": 50}, tally)                      # either tied item may fill place 12
    assert AS.top_items_equal({**base, "x": 50}, tally)
    assert not AS.top_items_equal({**base, "x": 51}, tally)                  # a listed count differs
    assert not AS.top_items_equal({**base, "i03": 96, "x": 50}, tally)       # an item above the 12th differs
    assert not AS.top_items_equal({**base, "w": 50}, tally)                  # a listed item is absent from the engine
    assert not AS.top_items_equal({**base, "z": 3}, tally)                   # z is not among the engine's 12 largest
    assert not AS.top_items_equal({**base, "x": 50, "y": 50}, tally)         # more than 12 listed
    assert not AS.top_items_equal({**base, "y": 50}, {**tally, "v": 60})     # the engine has another item above
    assert AS.top_items_equal({"a": 3}, {"a": 3}) and AS.top_items_equal({}, {})
    assert not AS.top_items_equal({"a": 3}, {"a": 2}) and not AS.top_items_equal({"a": 3}, {"a": 3, "b": 1})
    assert not AS.top_items_equal({"a": 3}, {}) and not AS.top_items_equal({}, {"a": 3})


# ------------------------------------------------------------------------------------------------ look-ahead


def _movers_key(scan: AS.Scan, d0: int) -> list:
    tick = scan.ds.tickers
    return [(m["cik"], tick[m["j"]], m["cell"], tuple(tick[c] for c in m["ctl"])) for m in scan.movers(d0)]


def truncation_check(raw_null, full: AS.Scan, cut: int, mode: str) -> dict:
    """Bars cut at days[cut]; EDGAR whole ("bars"), cut at days[cut] ("bars_and_edgar"), or cut 21 sessions earlier
    at days[cut - 21] ("edgar_before_bars"). Every decision the short history can make must equal the full one up to
    the last session its filings cover. Returns the comparison counts."""
    limit = cut - (AS.H + 1)
    edgar_day = {"bars": None, "bars_and_edgar": cut, "edgar_before_bars": limit}[mode]
    raw = raw_null if edgar_day is None else edgar_cut(raw_null, full.days[edgar_day])
    short = AS.Scan(RUN.bundle_from_raw(raw, last=full.days[cut]), counts_only=True)
    assert short.S == cut + 1 and short.last_i - (AS.H + 1) == limit
    filed = cut if edgar_day is None else edgar_day              # the last session whose filings both scans hold
    for kind in ("long", "bad", "scored"):                       # in_hold and the control tickers included
        a = [_key(short, e) for e in short.events()[kind]]
        b = [_key(full, e) for e in full.events()[kind] if e["d0"] <= limit]
        assert a == b and a, kind
    mover_days = sorted({e["d0"] for e in full.events()["long"] if e["d0"] <= min(limit, filed - 1)})
    for d0 in mover_days:                                        # the news screen runs to 15:45 ET on d0 + 1
        assert _movers_key(short, d0) == _movers_key(full, d0), d0
    panel = sorted({int(c) for c in np.unique(full.ds.cik) if c > 0})
    for c in panel:                                              # every CIK in the panel
        assert np.array_equal(short.twin_screen(c)[:filed + 1], full.twin_screen(c)[:filed + 1]), c
    checked = 0
    for c in sorted({e["cik"] for e in full.events()["long"]})[:40]:
        for s in np.nonzero(short.twin_screen(c)[:limit + 1])[0][::17] + 1:
            if not AS.MIN_BARS + 2 <= s <= limit + 1:
                continue
            a, why_a = short.twin_controls(c, int(s))
            b, why_b = full.twin_controls(c, int(s))
            assert why_a == why_b
            if a is not None:
                assert a["in_hold"] == b["in_hold"]
                assert [short.ds.tickers[j] for j in a["ctl"]] == [full.ds.tickers[j] for j in b["ctl"]]
                checked += 1
    assert checked > 10 and len(mover_days) > 20 and len(panel) > 400
    return {"mover_days": len(mover_days), "ciks": len(panel), "twin_controls": checked}


@pytest.mark.parametrize("mode", ["bars", "bars_and_edgar", "edgar_before_bars"])
@pytest.mark.parametrize("cut", [150, 260, 330])
def test_truncating_bars_and_edgar_after_a_cut_changes_no_earlier_decision(raw_null, scan_null, cut, mode):
    truncation_check(raw_null, scan_null, cut, mode)


def test_perturbing_every_bar_after_a_decision_changes_no_decision_up_to_it(raw_null, scan_null):
    cut = 230
    rng = np.random.default_rng(5)
    grouped = {}
    for d, payload in raw_null["grouped"].items():
        if d <= scan_null.days[cut]:
            grouped[d] = payload
            continue
        rows = []
        for r in payload["results"]:
            f = float(rng.uniform(0.5, 1.8))
            rows.append({**r, **{k: round(r[k] * f, 4) for k in ("o", "h", "l", "c", "vw")},
                         "v": int(r["v"] * rng.uniform(0.2, 3.0))})
        grouped[d] = {**payload, "results": rows}
    moved = AS.Scan(RUN.bundle_from_raw({**raw_null, "grouped": grouped}), counts_only=True)
    for kind in ("long", "bad", "scored"):
        a = [_key(moved, e) for e in moved.events()[kind] if e["d0"] <= cut]
        b = [_key(scan_null, e) for e in scan_null.events()[kind] if e["d0"] <= cut]
        assert a == b and a, kind


def test_twins_are_causal_and_reproducible(scan_null):
    scan = scan_null
    drawn = 0
    for ev in scan.events()["long"]:
        s_list = scan.draw_twins(ev)
        assert s_list == scan.draw_twins(ev)                                  # keyed seed (cik, d0, 1)
        assert len(s_list) == len(set(s_list)) <= AS.N_TWINS
        for s in s_list:
            assert ev["d0"] + 1 + AS.H + AS.TWIN_GAP <= s <= scan.last_i - AS.H
            assert ev["cik"] in scan.prim[s - 1] and scan.screen[ev["cik"]][s - 1]
            assert not scan.has_in(scan.sess8k, ev["cik"], s - 11, s - 1)
            assert not scan.has_in(scan.sess202, ev["cik"], s - 11, s - 1)
        drawn += len(s_list)
        assert len(s_list) == min(AS.N_TWINS, scan.twin_pool(ev).size)
    assert drawn > 1000
    sel = [scan.select_movers(ev) for ev in scan.events()["long"][:30]]
    assert sel == [scan.select_movers(ev) for ev in scan.events()["long"][:30]]


def test_counts_only_mode_refuses_every_forward_return(scan_null):
    ev = scan_null.events()["long"][0]
    with pytest.raises(RuntimeError, match="counts-only"):
        scan_null.hold(ev["j"], ev["d0"] + 1, ev["d0"] + 21)
    with pytest.raises(RuntimeError, match="counts-only"):
        scan_null.daily(ev["j"], ev["d0"] + 1, ev["d0"] + 21)
    with pytest.raises(RuntimeError, match="counts-only"):
        scan_null.measure([{"j": ev["j"], "entry": ev["d0"] + 1, "exit": ev["d0"] + 21, "ctl": ev["ctl"]}])


# ------------------------------------------------------------------------------------------------ hand-computed returns

MINI = (date(2025, 1, 2), date(2025, 6, 30))
E0 = 30                                    # entry session of the fixed-window fixtures; exit E0 + 20


def mini_raw(series: dict, splits=(), dividends=()) -> dict:
    """A small market: ticker -> {"close": array (NaN = no bar), "high"/"low" (optional), "cik": month -> CIK (0 =
    not in that month's snapshot)}."""
    days = sessions(*MINI)
    months = [i for i, d in enumerate(days) if i == 0 or d.month != days[i - 1].month]
    grouped = {d: {"status": "OK", "adjusted": False, "requested_session": d.isoformat(), "results": []} for d in days}
    reference = {days[m]: [] for m in months}
    for t, spec in series.items():
        close = spec["close"]
        hi, lo = spec.get("high", close), spec.get("low", close)
        for i, d in enumerate(days):
            if np.isfinite(close[i]):
                grouped[d]["results"].append({"T": t, "o": float(close[i]), "h": float(hi[i]), "l": float(lo[i]),
                                              "c": float(close[i]), "v": 1e6})
        for k, m in enumerate(months):
            c = spec["cik"](k)
            if c:
                reference[days[m]].append({"ticker": t, "type": "CS", "primary_exchange": "XNAS", "cik": str(c),
                                           "active": True})
    for payload in grouped.values():
        payload["resultsCount"] = len(payload["results"])
    return {"first": MINI[0], "last": MINI[1], "grouped": grouped, "reference": reference, "splits": list(splits),
            "dividends": list(dividends), "submissions": {}}


@pytest.fixture(scope="module")
def mini():
    days = sessions(*MINI)
    S = len(days)
    months = [i for i, d in enumerate(days) if i == 0 or d.month != days[i - 1].month]
    names = RUN.ticker_names(12)
    T = dict(zip(("split", "divs", "halt", "delist", "reuse", "owner", "walk", "flat", "atr", "vol", "fill"), names))
    px = E0 + 20
    series = {}

    def put(role, close, cik=None, **extra):
        series[T[role]] = {"close": np.asarray(close, float), "cik": cik or (lambda k, _c=900 + len(series): _c),
                           **extra}

    split = np.full(S, 100.0)
    split[E0 + 5:] = 50.0
    split[px] = 55.0
    put("split", split)
    put("divs", np.full(S, 100.0))
    halt = np.full(S, 100.0)
    halt[px:px + 2] = np.nan
    halt[px + 2] = 120.0
    put("halt", halt)
    delist = np.full(S, 100.0)
    delist[px - 5] = 90.0
    delist[px - 4:] = np.nan
    put("delist", delist)
    m4 = months[4]                                                           # reuse: px_r = m4 - 2 < m4 <= next bar
    reuse = np.full(S, 100.0)
    reuse[m4 - 7] = 80.0
    reuse[m4 - 6:m4 + 1] = np.nan
    put("reuse", reuse, cik=lambda k: 701 if k < 4 else 702)
    m5 = months[5]                                                           # owner change at m5, inside the hold
    put("owner", 100.0 + np.arange(S), cik=lambda k: 801 if k < 5 else 802)
    rng = np.random.default_rng(3)
    walk = 100 * np.cumprod(1 + rng.normal(0, 0.02, S))
    walk[E0 + 7:] /= 3.0
    walk[[E0 + 3, E0 + 12]] = np.nan
    put("walk", walk)
    put("flat", np.full(S, 100.0))
    put("atr", np.full(S, 100.0), high=np.full(S, 104.0), low=np.full(S, 96.0))
    put("vol", np.where(np.arange(S) % 2, 103.0, 100.0))
    put("fill", np.full(S, 100.0))
    splits = [{"ticker": T["split"], "execution_date": days[E0 + 5].isoformat(), "split_from": 1, "split_to": 2},
              {"ticker": T["walk"], "execution_date": days[E0 + 7].isoformat(), "split_from": 1, "split_to": 3}]
    div = [(T["split"], E0 + 10, 1.0), (T["divs"], E0, 2.0), (T["divs"], px, 3.0), (T["divs"], px + 1, 5.0)]
    dividends = [{"ticker": t, "ex_dividend_date": days[i].isoformat(), "cash_amount": a, "dividend_type": "CD",
                  "currency": "USD", "frequency": 4} for t, i, a in div]
    raw = mini_raw(series, splits, dividends)
    scan = AS.Scan(RUN.bundle_from_raw(raw), guard=False)
    col = {role: scan.ds.tickers.index(name) for role, name in T.items()}
    return {"scan": scan, "col": col, "px": px, "m4": m4, "m5": m5}


def _hold(mini, role, entry, exit_):
    out = mini["scan"].hold(mini["col"][role], entry, exit_)
    return {k: (v[0].item() if isinstance(v, np.ndarray) else v) for k, v in out.items()}


def test_split_and_post_split_dividend_return_by_hand(mini):
    h = _hold(mini, "split", E0, mini["px"])                     # 100 -> 2:1 -> $1 dividend -> 55
    assert math.isclose(h["gross"], (55 * 2 + 1 * 2) / 100 - 1, abs_tol=1e-9) and math.isclose(h["gross"], 0.12,
                                                                                                abs_tol=1e-9)
    assert h["exit_p"] == mini["px"] and not (h["halt"] or h["delist"])


def test_ex_date_at_entry_is_excluded_and_at_exit_included(mini):
    h = _hold(mini, "divs", E0, mini["px"])                       # $2 at entry out, $3 at exit in, $5 after out
    assert math.isclose(h["gross"], 0.03, abs_tol=1e-9)


def test_halt_exits_at_the_next_bar_of_the_same_issuer(mini):
    h = _hold(mini, "halt", E0, mini["px"])
    assert h["halt"] and not h["delist"] and h["exit_p"] == mini["px"] + 2 and math.isclose(h["gross"], 0.2,
                                                                                            abs_tol=1e-9)


def test_delisting_exits_at_the_last_close(mini):
    h = _hold(mini, "delist", E0, mini["px"])
    assert h["delist"] and h["delist_last_bar"] and not h["halt"] and h["exit_p"] == mini["px"] - 5
    assert math.isclose(h["gross"], -0.1, abs_tol=1e-6)


def test_a_reused_ticker_is_no_halt_exit_but_a_delisting(mini):
    m4 = mini["m4"]
    pxr = m4 - 2
    h = _hold(mini, "reuse", pxr - 20, pxr)                       # next bar at m4 + 1 carries another CIK
    assert h["halt_rejected_other_cik"] and h["delist"] and not h["halt"] and not h["owner_change"]
    assert h["exit_p"] == m4 - 7 and math.isclose(h["gross"], -0.2, abs_tol=1e-6)
    scan = mini["scan"]
    assert scan.next_bar[pxr, mini["col"]["reuse"]] == m4 + 1                # the bar the old rule would have taken


def test_an_issuer_change_inside_the_hold_ends_the_leg_before_it(mini):
    m5 = mini["m5"]
    e = m5 - 10
    h = _hold(mini, "owner", e, e + 20)
    assert h["owner_change"] and h["delist"] and not h["halt"] and h["exit_p"] == m5 - 1
    assert math.isclose(h["gross"], (100 + m5 - 1) / (100 + e) - 1, rel_tol=1e-6)
    scan, j, fill = mini["scan"], mini["col"]["owner"], mini["col"]["fill"]
    pos = [{"j": j, "entry": e, "exit": e + 20, "ctl": [fill]}]
    plain, stressed = scan.measure(pos)[0], scan.measure(pos, stress=True)[0]
    assert plain["owner_change"] and math.isclose(stressed["y_bps"], ((1 + h["gross"]) * 0.7 - 1) * 1e4, rel_tol=1e-9)
    assert math.isclose(plain["y_bps"], h["gross"] * 1e4, rel_tol=1e-9)


def test_an_issuer_change_at_the_entry_session_leaves_the_leg_unfilled(mini):
    m5 = mini["m5"]                                    # the owner column: CIK 801 to m5 - 1, 802 from m5
    h = _hold(mini, "owner", m5, m5 + 10)              # decided at m5 - 1 on 801; 802 at the entry session
    assert h["owner_change_at_entry"] and not h["filled"] and h["exit_p"] == -1 and math.isnan(h["gross"])
    assert not (h["owner_change"] or h["delist"] or h["halt"] or h["halt_rejected_other_cik"] or h["gap"])
    scan, j, fill, flat = mini["scan"], mini["col"]["owner"], mini["col"]["fill"], mini["col"]["flat"]
    pos = [{"j": j, "entry": m5, "exit": m5 + 10, "ctl": [fill]}]
    plain, stressed = scan.measure(pos)[0], scan.measure(pos, stress=True)[0]
    assert plain["owner_change_at_entry"] and not plain["filled"] and not plain["realised"]
    assert math.isnan(plain["y_bps"]) and math.isnan(stressed["y_bps"])            # never realised, outside S8
    assert AS._status(plain) == "owner_change_at_entry"
    legs = AS._leg_counts(scan.measure(pos))
    assert legs["legs_owner_change_at_entry"] == 1 and legs["legs_owner_change"] == legs["legs_delist"] == 0
    both = scan.measure([{"j": flat, "entry": m5, "exit": m5 + 10, "ctl": [j, fill]}])[0]   # a control drops out
    alone = scan.measure([{"j": flat, "entry": m5, "exit": m5 + 10, "ctl": [fill]}])[0]
    assert both["control_owner_changes_at_entry"] == 1 and both["controls_unfilled"] == 1
    assert both["controls_filled"] == 1 and both["control_delists"] == 0 and both["ctl_exit_p"] == [-1, m5 + 10]
    assert both["realised"] and both["y_bps"] == alone["y_bps"]
    later = _hold(mini, "owner", m5 - 10, m5 + 10)     # a change after entry stays a delisting-type exit
    assert later["owner_change"] and later["delist"] and not later["owner_change_at_entry"]


def _panel(cik, has, adj=None, div=None) -> AS.Scan:
    """A Scan holding only what hold() reads, on a hand or generated panel (sessions x columns)."""
    cik, has = np.asarray(cik, np.int64), np.asarray(has, bool)
    if cik.ndim == 1:
        cik, has = cik[:, None], has[:, None]
    S, J = cik.shape
    adj = 100.0 + np.arange(S, dtype=float)[:, None] * np.ones(J) if adj is None else np.asarray(adj, float)
    scan = object.__new__(AS.Scan)
    scan.counts_only, scan.S, scan.has = False, S, has
    scan.adj = np.where(has, adj, np.nan)
    scan.ds = types.SimpleNamespace(cik=cik, div_cum=np.zeros((S, J)) if div is None else np.asarray(div, float))
    scan.prev_bar, scan.next_bar, scan.cum = AS.bar_index(has)
    return scan


def hold_reference(cik, has, adj, div, j: int, pe_: int, px: int) -> dict:
    """A26 as a plain loop over sessions, written from the interpretation text (entry >= 1)."""
    S = has.shape[0]
    if not has[pe_, j]:
        return {"filled": False, "exit_p": -1, "kind": "unfilled", "gap": False, "gross": math.nan}
    c0 = cik[pe_ - 1, j] if cik[pe_ - 1, j] > 0 else cik[pe_, j]           # the issuer at the decision
    if cik[pe_, j] != 0 and cik[pe_, j] != c0:                             # the decision issuer cannot be bought
        return {"filled": False, "exit_p": -1, "kind": "owner_change_at_entry", "gap": False, "gross": math.nan}
    kind = exit_ = None
    for t in range(pe_ + 1, px + 1):
        if cik[t, j] != 0 and cik[t, j] != c0:
            kind = "owner_change"
            exit_ = max(u for u in range(pe_, t) if has[u, j])
            break
    if kind is None and has[px, j]:
        kind, exit_ = "plain", px
    elif kind is None:
        later = next((u for u in range(px + 1, S) if has[u, j]), None)
        if later is not None and c0 > 0 and cik[later, j] == c0:
            kind, exit_ = "halt", later
        else:
            kind = "delist_last_bar" if later is None else "halt_rejected_other_cik"
            exit_ = max(u for u in range(pe_, px + 1) if has[u, j])
    gap = kind == "plain" and not all(has[u, j] for u in range(pe_, px + 1))
    gross = (adj[exit_, j] + div[exit_, j] - div[pe_, j]) / adj[pe_, j] - 1.0
    return {"filled": True, "exit_p": exit_, "kind": kind, "gap": gap, "gross": gross}


HOLD_FLAGS = ("filled", "halt", "delist", "delist_last_bar", "halt_rejected_other_cik", "owner_change",
              "owner_change_at_entry", "gap")


def _reference_flags(ref: dict) -> dict:
    kind = ref["kind"]
    return {"filled": ref["filled"], "halt": kind == "halt", "gap": ref["gap"],
            "delist": kind in ("delist_last_bar", "halt_rejected_other_cik", "owner_change"),
            "delist_last_bar": kind == "delist_last_bar", "halt_rejected_other_cik": kind == "halt_rejected_other_cik",
            "owner_change": kind == "owner_change", "owner_change_at_entry": kind == "owner_change_at_entry"}


def random_panel(seed: int = 20261204, S: int = 120, J: int = 400):
    """CIK runs with zeros, other issuers and returns to the first one (changes on and off month starts), about 15%
    missing bars, listings that end inside the panel, split-adjusted prices and cash dividends."""
    rng = np.random.default_rng(seed)
    cik = np.zeros((S, J), np.int64)
    for j in range(J):
        starts = np.flatnonzero(rng.random(S) < 0.06)
        starts = np.unique(np.concatenate([[0], starts, np.arange(0, S, 20)[rng.random(S // 20) < 0.3]]))
        for a, b in zip(starts, list(starts[1:]) + [S]):
            u = rng.random()
            cik[a:b, j] = 1000 + j if u < 0.55 else (0 if u < 0.72 else (2000 + j if u < 0.9 else 3000 + j))
    has = rng.random((S, J)) > 0.15
    for j in np.flatnonzero(rng.random(J) < 0.12):
        has[rng.integers(20, S):, j] = False
    adj = 50.0 * np.exp(np.cumsum(rng.normal(0, 0.02, (S, J)), axis=0))
    div = np.cumsum(np.where(rng.random((S, J)) < 0.03, rng.uniform(0.1, 1.0, (S, J)), 0.0), axis=0)
    return cik, has, adj, div


def test_vectorised_hold_equals_the_plain_loop_reference_on_a_random_panel():
    cik, has, adj, div = random_panel()
    S, J = cik.shape
    rng = np.random.default_rng(7)
    n = 6000
    j = rng.integers(0, J, n)
    pe_ = rng.integers(1, S - 1, n)
    px = np.minimum(pe_ + rng.integers(1, 46, n), S - 1)                    # holds of 1-45 sessions
    out = _panel(cik, has, adj, div).hold(j, pe_, px)
    adj_bars = np.where(has, adj, np.nan)
    kinds, mismatches = Counter(), []
    for i in range(n):
        ref = hold_reference(cik, has, adj_bars, div, int(j[i]), int(pe_[i]), int(px[i]))
        kinds[ref["kind"]] += 1
        want = {**_reference_flags(ref), "exit_p": ref["exit_p"]}
        got = {**{k: bool(out[k][i]) for k in HOLD_FLAGS}, "exit_p": int(out["exit_p"][i])}
        same_gross = (math.isnan(ref["gross"]) and math.isnan(out["gross"][i])) or ref["gross"] == out["gross"][i]
        if got != want or not same_gross:
            mismatches.append((i, want, got))
    assert not mismatches, mismatches[:3]
    for kind in ("plain", "halt", "halt_rejected_other_cik", "delist_last_bar", "owner_change", "owner_change_at_entry",
                 "unfilled"):
        assert kinds[kind] >= 50, kinds                                     # every branch is exercised
    assert int(out["gap"].sum()) >= 50
    zero_decision = (cik[pe_ - 1, j] == 0) & has[pe_, j]
    zero_entry = (cik[pe_, j] == 0) & (cik[pe_ - 1, j] > 0) & has[pe_, j]
    assert zero_decision.sum() >= 50 and zero_entry.sum() >= 25


C7, C8 = 7, 8


@pytest.mark.parametrize("case", ["entry_snapshot_absent_halt", "zero_month_inside", "halt_bar_in_zero_month",
                                  "change_at_exit_bar_missing", "missing_bar_before_change", "change_at_entry",
                                  "decision_month_absent"])
def test_issuer_identity_cases_by_hand(case):
    S = 10
    has = np.ones(S, bool)
    if case == "entry_snapshot_absent_halt":         # (i) CIK 0 from entry; the exit bar missing; next bar on the issuer
        cik, (pe_, px) = [C7] * 3 + [0] * 4 + [C7] * 3, (3, 5)
        has[[5, 6]] = False
        want = {"halt": True, "delist": False, "exit_p": 7}
    elif case == "zero_month_inside":                # (ii) a month with CIK 0 inside the hold is no change
        cik, (pe_, px) = [C7] * 3 + [0] * 3 + [C7] * 4, (1, 8)
        want = {"owner_change": False, "delist": False, "exit_p": 8}
    elif case == "halt_bar_in_zero_month":           # (iii) the next bar falls in a CIK-0 month: no halt
        cik, (pe_, px) = [C7] * 5 + [0] * 3 + [C7] * 2, (1, 4)
        has[4] = False
        want = {"halt": False, "halt_rejected_other_cik": True, "delist": True, "exit_p": 3}
    elif case == "change_at_exit_bar_missing":       # (iv) another issuer exactly at the scheduled exit
        cik, (pe_, px) = [C7] * 5 + [C8] * 5, (1, 5)
        has[5] = False
        want = {"owner_change": True, "halt_rejected_other_cik": False, "delist": True, "exit_p": 4}
    elif case == "missing_bar_before_change":        # (v) no bar at t* - 1: the exit is the bar before it
        cik, (pe_, px) = [C7] * 6 + [C8] * 4, (1, 8)
        has[5] = False
        want = {"owner_change": True, "delist": True, "exit_p": 4}
    elif case == "change_at_entry":                  # (vi) decided on 7, entry session on 8: unfilled (A5)
        cik, (pe_, px) = [C7] * 3 + [C8] * 7, (3, 8)
        want = {"filled": False, "owner_change_at_entry": True, "owner_change": False, "delist": False, "exit_p": -1}
    else:                                            # the decision month lacks the ticker: the entry CIK is used
        cik, (pe_, px) = [0] * 3 + [C8] * 7, (3, 8)
        want = {"owner_change": False, "delist": False, "exit_p": 8}
    h = _panel(cik, has).hold(0, pe_, px)
    got = {k: (v[0].item() if isinstance(v, np.ndarray) else v) for k, v in h.items()}
    assert {k: got[k] for k in want} == want
    ref = hold_reference(np.asarray(cik)[:, None], has[:, None], np.where(has, 100.0 + np.arange(S), np.nan)[:, None],
                         np.zeros((S, 1)), 0, pe_, px)
    assert ref["exit_p"] == got["exit_p"] and _reference_flags(ref) == {k: got[k] for k in HOLD_FLAGS}


@pytest.mark.parametrize("role", ["walk", "halt", "split"])
def test_compounded_daily_legs_equal_the_hold_return(mini, role):
    scan, j = mini["scan"], mini["col"][role]
    h = scan.hold(j, E0, mini["px"])
    daily = scan.daily(j, E0, int(h["exit_p"][0]))
    if role == "split":                    # cash dividends: the daily series reinvests them, the hold adds them in cash
        assert not math.isclose(np.prod(1 + daily) - 1, h["gross"][0], abs_tol=1e-12)
        return
    assert abs((np.prod(1 + daily) - 1) - h["gross"][0]) < 1e-12


def test_sigma_hold_floors(mini):
    scan, d0, root = mini["scan"], 40, math.sqrt(AS.H)
    assert math.isclose(scan.sigma_hold(d0, mini["col"]["flat"]), 0.01 * root, rel_tol=1e-9)       # 1% floor
    assert math.isclose(scan.sigma_hold(d0, mini["col"]["atr"]), 0.25 * 8 / 100 * root, rel_tol=1e-6)  # ATR floor
    j = mini["col"]["vol"]
    sig = float(scan.sig20[d0, j])
    assert sig > 0.02 and math.isclose(scan.sigma_hold(d0, j), sig * root, rel_tol=1e-9)


def test_h_opt_matches_the_v1_worked_example():
    days = sessions(date(2025, 3, 3), date(2025, 4, 30))
    hold_days = (days[20] - days[0]).days                                 # 20 sessions
    h = AS.h_opt_bps(0.40, hold_days, 50e6)                               # middle tier, sigma 40%
    assert 210 <= h <= 230                                                # v1 §3.7: "about 220 bps over 20 days"


# ------------------------------------------------------------------------------------------------ planted and zero edge


def test_a_planted_300_bps_drift_is_detected_and_shortlisted(tmp_path):
    out = RUN.selftest(tmp_path, n_firms=420, drift_bps=300.0, seed=7, draws=DRAWS)
    res = out["result"]
    di = res["decision_inputs"]
    assert res["label"] == "SHORTLIST_FOR_FORWARD"
    assert di["p_one_sided"] <= AS.ALPHA and di["mean_y_bps"] > 150 and di["net_mean_bps"] > 0
    assert di["event_minus_twin_unpaired_bps"] > 150 and di["event_minus_mover_bps"] > 150
    assert di["kill_p_one_sided"] > 0.5
    assert out["output_scan"]["pass"] and json.loads((tmp_path / "run_v1" / "OUTPUT_SCAN.json").read_text())["pass"]


def test_zero_edge_market_is_not_shortlisted_and_its_mean_is_noise(study_null):
    res = study_null["result"]
    assert res["label"] != "SHORTLIST_FOR_FORWARD"
    assert abs(res["primary"]["hac"]["t"]) < 3 and abs(res["primary"]["cr1"]["t"]) < 3
    assert res["counts"]["realised"] > 300
    di = res["decision_inputs"]
    assert di["kill_p_one_sided"] == max(di["kill_p_bootstrap"], di["kill_p_hac"])


def test_a_planted_negative_drift_is_killed_on_cost_minus_y_over_the_realised_events(monkeypatch):
    bundle = RUN.bundle_from_raw(RUN.synthetic_raw(n_firms=420, drift_bps=-600.0, seed=7))
    calls, real_test = [], AS.primary_test

    def spy(*args, **kwargs):
        calls.append((np.array(args[0], float), np.array(args[1])))
        return real_test(*args, **kwargs)

    monkeypatch.setattr(AS, "primary_test", spy)
    out = AS.study(bundle, n_trials_run=1, n_trials_registration=1, draws=DRAWS,
                   expected_events=RUN.expected_events_of(bundle))
    di = out["result"]["decision_inputs"]
    assert out["result"]["label"] == "KILLED_ECONOMIC"
    assert di["kill_p_one_sided"] <= AS.ALPHA_KILL < AS.ALPHA < di["p_one_sided"]
    assert len(calls) == 2
    (y_seen, blocks), (x_seen, kill_blocks) = calls
    scan = AS.Scan(bundle)                                  # the realised primary events, measured independently
    events = scan.events()["long"]
    real = [m for m in scan.measure([{"j": e["j"], "entry": e["d0"] + 1, "exit": e["d0"] + 1 + AS.H, "ctl": e["ctl"]}
                                     for e in events]) if m["realised"]]
    y = np.array([m["y_bps"] for m in real])
    x = np.array([2.0 * m["cost_bps_side"] for m in real]) - y
    assert len(x) == di["realised_events"] and np.array_equal(y_seen, y) and np.array_equal(x_seen, x)
    assert np.array_equal(blocks, kill_blocks)
    assert math.isclose(-x_seen.mean(), di["net_mean_bps"], abs_tol=0.005)
    assert math.isclose(x.mean(), di["mean_round_trip_cost_bps"] - di["mean_y_bps"], abs_tol=0.01)


def test_study_refuses_without_the_admitted_event_set_and_stops_before_any_return(raw_null, monkeypatch):
    bundle = RUN.bundle_from_raw(raw_null)
    n, blocks = RUN.expected_events_of(bundle)
    with pytest.raises(ValueError, match="expected_events"):
        AS.study(bundle, n_trials_run=1, draws=DRAWS)
    for name in ("hold", "measure", "daily"):
        monkeypatch.setattr(AS.Scan, name, lambda *a, **k: pytest.fail("a forward return was computed"))
    with pytest.raises(AS.EventSetMismatch, match="event_set_mismatch: observed n"):
        AS.study(bundle, n_trials_run=1, draws=DRAWS, expected_events=(n + 1, blocks))
    with pytest.raises(AS.EventSetMismatch):
        AS.study(bundle, n_trials_run=1, draws=DRAWS, expected_events=(n, blocks[::-1]))


def test_null_rejection_rate_is_near_alpha_and_the_conjunction_is_stricter():
    out = AS.conjunction_power((0.0,), n_sims=400, draws=199)
    row = out["by_effect_bps"]["0"]
    assert 0.05 <= row["power_p_condition_only"] <= 0.17                   # alpha 0.10 (simulation SE 0.015)
    assert row["power_shortlist_conjunction"] <= row["power_p_condition_only"]
    assert {"rate_p_bootstrap_alone_le_alpha", "rate_p_hac_alone_le_alpha"} <= set(row)


def test_conjunction_power_structure_kill_rates_and_monotonicity():
    out = AS.conjunction_power((0.0, AS.CONJ_COST_BPS, 289.0), n_sims=300, draws=99)
    assert AS.CONJ_EFFECTS == (0.0, 15.5, 50.0, 100.0, 150.0, 200.0, 289.0)
    assert out["n_events"] == AS.EXPECTED_N == sum(out["block_counts"]) == sum(out["quarters"].values())
    assert out["twins"] == {"events_with_20": 476, "events_with_10": 48, "events_with_none": 61}
    lo, at_cost, hi = (out["by_effect_bps"][k] for k in ("0", "15.5", "289"))
    assert hi["power_shortlist_conjunction"] > 0.6 > 0.2 > lo["power_shortlist_conjunction"]
    assert 0.01 <= at_cost["killed_economic_rate"] <= 0.15                  # mean(cost - y) = 0: about the 5% size
    assert lo["killed_economic_rate"] >= at_cost["killed_economic_rate"] and hi["killed_economic_rate"] == 0
    assert out == AS.conjunction_power((0.0, AS.CONJ_COST_BPS, 289.0), n_sims=300, draws=99)          # seeded


def test_kill_rule_hand_example():
    rng = np.random.default_rng(8)
    blocks = np.repeat(np.arange(12), 5)
    y = rng.normal(-150.0, 60.0, 60)
    cost_rt = np.where(np.arange(60) % 3, 6.0, 14.0)
    x = cost_rt - y
    out = AS.primary_test(x, blocks, draws=DRAWS)
    e = np.array([(x[blocks == g] - x.mean()).sum() for g in range(12)])
    var = (e @ e + 2 * (e[:-1] @ e[1:])) / 60 ** 2
    var = var if var > 0 else (e @ e + e[:-1] @ e[1:]) / 60 ** 2
    assert math.isclose(out["p_hac"], stats.t.sf(x.mean() / math.sqrt(var), 11), rel_tol=1e-9)
    assert out["p_one_sided"] == max(out["p_bootstrap"], out["p_hac"]) <= AS.ALPHA_KILL
    base = {**GOOD, "p": 0.9, "net_mean_bps": float(np.mean(y - cost_rt))}
    assert AS.decide(**{**base, "kill_p": out["p_one_sided"]}) == "KILLED_ECONOMIC"
    near = AS.primary_test(cost_rt - (cost_rt + rng.normal(0, 60, 60)), blocks, draws=DRAWS)   # y at the cost
    assert near["p_one_sided"] > AS.ALPHA_KILL and AS.decide(**{**base, "kill_p": near["p_one_sided"]}) == "UNRESOLVED"


# ------------------------------------------------------------------------------------------------ D1: sentinel and scanner


def test_sentinel_allows_the_whitelist_and_trips_on_wide_or_market_aggregates_in_scope():
    s = AS.Sentinel(cut_idx=100)
    s.check("control_mean_5", 5, 300)
    s.check("quintile_breakpoints", 4000, 300)
    s.check("universe_mean", 3000, 99)                                    # before the D1 boundary
    s.check("portfolio_mean", 6, 99)
    with pytest.raises(AS.SentinelTripped):
        s.check("control_mean_5", 6, 10)                                  # the whitelist caps 5 stocks on any date
    with pytest.raises(AS.SentinelTripped):
        s.check("universe_mean", 2, 100)
    with pytest.raises(AS.SentinelTripped):
        s.check("long_leg", 1, 150)
    with pytest.raises(AS.SentinelTripped):
        s.check("portfolio_mean", 6, 100)
    assert s.summary()["calls"] == {"control_mean_5": 2, "long_leg": 1, "portfolio_mean": 2,
                                    "quintile_breakpoints": 1, "universe_mean": 2}


def test_the_measurement_path_routes_through_the_sentinel(raw_null, study_null):
    calls = study_null["result"]["sentinel_D1"]["calls"]
    assert set(calls) == {"control_mean_5", "quintile_breakpoints"} and calls["control_mean_5"] > 1000
    scan = AS.Scan(RUN.bundle_from_raw(raw_null))
    ev = next(e for e in reversed(scan.events()["long"]) if scan.has[e["d0"] + 1, e["j"]])
    entry = ev["d0"] + 1
    six = np.array([c for c in range(scan.J) if scan.has[entry, c] and c != ev["j"]][:6], np.int64)
    out = scan.measure([{"j": ev["j"], "entry": entry, "exit": entry + AS.H, "ctl": six[:5]}])
    assert out[0]["controls_filled"] == 5                                   # five filled controls pass
    with pytest.raises(AS.SentinelTripped):
        scan.measure([{"j": ev["j"], "entry": entry, "exit": entry + AS.H, "ctl": six}])


@pytest.mark.parametrize("name, text, flagged", [
    ("A.csv", "date,positions\n2025-12-31,3\n", False),
    ("A.csv", "date,positions\n2026-01-05,3\n", True),
    ("A.csv", "cik,close_price\n1,2\n", True),
    ("A.csv", "cik,y_bps,net_bps,quarter\n1,2,3,2026-Q1\n", False),
    ("A.json", '{"a": {"2026-02-01": 1}}', True),
    ("A.json", '{"recorded_at": "2026-12-04T10:00:00+00:00", "last_session": "2026-06-30"}', False),
    ("A.json", '{"exit_date": "2026-01-05"}', True),
    ("A.json", '{"rows": ["2026-03-02"]}', True),
    ("A.json", '{"returns": 1}', True),
    ("A.json", '{"leg_ret": 1}', True),
    ("A.json", '{"event_minus_twin_unpaired_bps": 3, "openness": 1}', False),
    ("A.json", '{"twins_drawn": 3, "bootstrap_draws": 9999}', False),
    ("A.json", '{"raw_y": 1}', True),
    ("A.json", '{"skipped_open_position": 4}', False),
    ("A.json", '{"open": 4}', True),
    ("A.json", '{"bars": [{"c": 4}]}', True),
    ("A.json", '{"high_price": 4}', True),
    ("A.csv", "cik,adj_close\n1,2\n", True),
    ("A.txt", "not json", True)])
def test_output_scanner(name, text, flagged):
    assert bool(AS.scan_text(name, text)) is flagged


def test_folder_scan_skips_finder_metadata_and_flags_unexpected_or_unreadable_files(tmp_path):
    (tmp_path / "RESULT.json").write_text('{"y_bps": 1}')
    (tmp_path / ".DS_Store").write_bytes(b"\x00\x00\x00\x01Bud1\xff\xfe")
    (tmp_path / "._RESULT.json").write_bytes(b"\x00\x05\x16\x07\xff")
    out = AS.scan_dir(tmp_path)
    assert out["pass"] and out["files"] == 1 and out["ignored_os_metadata"] == [".DS_Store", "._RESULT.json"]
    (tmp_path / "notes.txt").write_text("hello")
    (tmp_path / "EVENT_LEDGER.csv").write_bytes(b"cik\n\xff\xfe\n")
    out = AS.scan_dir(tmp_path)
    assert not out["pass"] and out["unexpected"] == ["notes.txt"]
    assert any("not UTF-8" in p for p in out["problems"]) and any("unexpected" in p for p in out["problems"])


def test_a_finder_file_in_the_run_folder_does_not_fail_the_written_outputs(tmp_path, study_null):
    folder = tmp_path / "run_v1"
    folder.mkdir()
    (folder / ".DS_Store").write_bytes(b"\x00\x00\x00\x01Bud1\xff")
    check = RUN.write_outputs(study_null, folder, {"synthetic": True})
    assert check["pass"] and check["ignored_os_metadata"] == [".DS_Store"] and check["files"] == 4


def test_a_failing_artefact_is_never_written(tmp_path):
    with pytest.raises(RUN.OutputScanError):
        RUN.scanned_write(tmp_path / "X.csv", "cik,close\n1,2\n")
    assert not list(tmp_path.iterdir())


def test_persisted_rows_follow_the_2026_rule(study_null, scan_null):
    ledger = study_null["ledger"]
    flags = [r["in_2026_scope"] for r in ledger]
    first_scoped = flags.index(True)
    assert not any(flags[:first_scoped]) and all(flags[first_scoped:])        # every dated row first
    assert 0 < first_scoped < len(ledger)
    scoped = ledger[first_scoped:]
    assert scoped == sorted(scoped, key=AS._scope_sort_key)
    for r in scoped:
        assert all(r[c] == "" for c in AS.LEDGER_COLUMNS if c not in AS.SCOPE_COLUMNS)
    for r in ledger[:first_scoped]:
        assert r["exit_date"] < AS.CUT_2026.isoformat() and r["actual_exit_date"] < AS.CUT_2026.isoformat()
        assert r["movers_realised_before_scope"] == r["movers_realised"]   # an out-of-scope row's movers are too
        assert r["twins_realised_before_scope"] <= r["twins_realised"]
    res = study_null["result"]
    assert res["twins"]["in_2026_scope_aggregate_only"] > 0 and res["twins"]["rows_of_in_scope_events_aggregate_only"] > 0
    limit = res["calendar_time"]["daily_rows_written_before_session_index"]
    days = [c["date"] for c in study_null["calendar_rows"]]
    assert days == sorted(days) and limit < scan_null.cut_idx               # an in-scope event entered in 2025
    assert len(days) == limit - scan_null.first_entry and days[-1] == scan_null.days[limit - 1].isoformat()
    for name, rows, cols in (("EVENT_LEDGER.csv", ledger, AS.LEDGER_COLUMNS),
                             ("TWIN_LEDGER.csv", study_null["twin_ledger"], AS.TWIN_COLUMNS),
                             ("CALENDAR_DAILY.csv", study_null["calendar_rows"], AS.CALENDAR_COLUMNS)):
        assert AS.scan_text(name, RUN._csv(rows, cols)) == [], name
    assert AS.scan_text("RESULT.json", RUN._dump(res)) == []


class _FakeScan:
    def __init__(self, n_days: int = 400):
        self.days = [date(2024, 12, 9) + timedelta(days=k) for k in range(n_days)]
        self.ds = type("D", (), {"tickers": [f"T{k}" for k in range(50)]})()
        self.cut_idx = 300


def _fake_rows(n: int, seed: int) -> list[dict]:
    rng = random.Random(seed)
    rows = []
    for k in range(n):
        d0 = 30 + 5 * k
        realised = rng.random() > 0.1
        y = rng.uniform(-300, 300)
        rows.append({"cik": 100 + rng.randrange(8), "j": rng.randrange(50), "d0": d0, "entry": d0 + 1,
                     "exit": d0 + 21, "exit_p": d0 + 21, "quarter": f"2026-Q{1 + (k % 2)}" if d0 > 250 else "2025-Q3",
                     "realised": realised, "filled": True, "y_bps": y if realised else float("nan"),
                     "net_bps": y - 6 if realised else float("nan"), "in_hold": rng.random() > 0.5, "halt": False,
                     "delist": False, "gap": False, "z": 2.5, "items": frozenset({"8.01"}), "tier": "dv20_ge_100M",
                     "cost_bps_side": 3.0, "controls_filled": 5, "sigma_hold": 0.1, "in_scope": d0 + 21 >= 300})
    return rows


def test_in_scope_ledger_order_carries_no_time_information():
    scan, rows = _FakeScan(), _fake_rows(60, 1)
    out = AS.ledger_rows(scan, rows)
    n_out = sum(not r["in_scope"] for r in rows)
    assert [r["in_2026_scope"] for r in out] == [False] * n_out + [True] * (len(rows) - n_out)
    assert [r["d0_date"] for r in out[:n_out]] == [scan.days[r["d0"]].isoformat() for r in rows if not r["in_scope"]]
    scoped = [r for r in rows if r["in_scope"]]
    for seed in range(5):                    # shuffle the in-scope rows and re-date them: the written block is unchanged
        rng = random.Random(seed)
        shuffled = scoped[:]
        rng.shuffle(shuffled)
        redated = [{**r, "d0": 300 + rng.randrange(60), "entry": 0, "exit": 0, "exit_p": 0} for r in shuffled]
        again = AS.ledger_rows(scan, [r for r in rows if not r["in_scope"]] + redated)
        assert again == out


def test_twin_rows_of_in_scope_events_are_never_written():
    scan = _FakeScan()
    twins = [{"event_cik": 1, "event_d0": 10, "s": 40, "exit_p": 60, "quarter": "2025-Q1", "y_bps": 5.0,
              "net_bps": 4.0, "in_scope": False, "event_key": (1, 10)},
             {"event_cik": 2, "event_d0": 250, "s": 280, "exit_p": 299, "quarter": "2025-Q4", "y_bps": 7.0,
              "net_bps": 6.0, "in_scope": False, "event_key": (2, 250)},
             {"event_cik": 3, "event_d0": 20, "s": 290, "exit_p": 310, "quarter": "2026-Q1", "y_bps": 9.0,
              "net_bps": 8.0, "in_scope": True, "event_key": (3, 20)}]
    out = AS.twin_ledger_rows(scan, twins, {(2, 250)})
    assert [r["event_cik"] for r in out] == [1]
    changed = [dict(t, y_bps=-999.0) if t["event_key"] == (2, 250) else t for t in twins]
    assert AS.twin_ledger_rows(scan, changed, {(2, 250)}) == out           # in-scope events' twins never leak


def test_daily_rows_end_before_the_first_in_scope_entry_and_do_not_depend_on_in_scope_events(raw_null):
    scan = AS.Scan(RUN.bundle_from_raw(raw_null))
    rows = []
    for e, m in zip(scan.events()["long"], scan.measure(
            [{"j": e["j"], "entry": e["d0"] + 1, "exit": e["d0"] + 21, "ctl": e["ctl"]} for e in scan.events()["long"]])):
        if m["realised"]:
            rows.append({**e, **m, "entry": e["d0"] + 1, "in_scope": max(m["last_session"], e["d0"] + 21) >= scan.cut_idx})
    limit = min([scan.cut_idx] + [r["entry"] for r in rows if r["in_scope"]])
    assert limit < scan.cut_idx                                             # in-scope events entered in 2025
    every = AS.calendar_rows(scan, AS._calendar(scan, rows), limit)
    dated_only = AS.calendar_rows(scan, AS._calendar(scan, [r for r in rows if not r["in_scope"]]), limit)
    assert every == dated_only and every
    assert (AS.calendar_rows(scan, AS._calendar(scan, rows), scan.cut_idx)
            != AS.calendar_rows(scan, AS._calendar(scan, [r for r in rows if not r["in_scope"]]), scan.cut_idx))


def test_the_row_scope_covers_movers_and_their_controls(raw_null, study_null):
    scan = AS.Scan(RUN.bundle_from_raw(raw_null))
    events = scan.events()["long"]
    meas = scan.measure([{"j": e["j"], "entry": e["d0"] + 1, "exit": e["d0"] + 21, "ctl": e["ctl"]} for e in events])
    own = with_movers = 0
    for e, m in zip(events, meas):
        scope = max(m["last_session"], e["d0"] + 21) >= scan.cut_idx
        own += scope
        sel, _ = scan.select_movers({**e, "entry": e["d0"] + 1})
        mm = scan.measure([{"j": mv["j"], "entry": e["d0"] + 1, "exit": e["d0"] + 21, "ctl": mv["ctl"]} for mv in sel])
        with_movers += scope or any(x["last_session"] >= scan.cut_idx for x in mm)
    assert study_null["result"]["counts"]["events_in_2026_scope"] == with_movers >= own


class _Marked(list):
    """A selected mover's control list; the measured legs carrying it are made to end on the D1 boundary."""


def test_an_event_whose_mover_control_reaches_the_boundary_is_written_in_scope(raw_null, study_null, monkeypatch):
    dated = [r for r in study_null["ledger"] if not r["in_2026_scope"] and r["status"] == "realised"
             and r["movers_realised"] and r["twins_realised_before_scope"]]
    target = dated[0]                                       # the earliest such event (dated rows keep the d0 order)
    key = (target["cik"], target["d0_date"])

    def twins_of(out):
        return [t for t in out["twin_ledger"] if (t["event_cik"], t["event_d0_date"]) == key]

    assert twins_of(study_null)                             # written while the event was out of scope
    select, measure, seen = AS.Scan.select_movers, AS.Scan.measure, {}

    def select_marked(self, ev):
        sel, match = select(self, ev)
        if (ev["cik"], self.days[ev["d0"]].isoformat()) == key:
            assert sel
            seen["entry"] = ev["entry"]
            sel = [{**sel[0], "ctl": _Marked(sel[0]["ctl"])}] + sel[1:]
        return sel, match

    def measure_marked(self, positions, *, stress=False):
        out = measure(self, positions, stress=stress)
        for p, m in zip(positions, out):
            if isinstance(p["ctl"], _Marked):
                assert m["last_session"] < self.cut_idx     # the real legs end before the boundary
                m["last_session"] = self.cut_idx            # one control leg of the mover is made to reach it
        return out

    monkeypatch.setattr(AS.Scan, "select_movers", select_marked)
    monkeypatch.setattr(AS.Scan, "measure", measure_marked)
    bundle = RUN.bundle_from_raw(raw_null)
    out = AS.study(bundle, n_trials_run=7, n_trials_registration=6, draws=DRAWS,
                   expected_events=RUN.expected_events_of(bundle))
    res, before = out["result"], study_null["result"]
    assert res["counts"]["events_in_2026_scope"] == before["counts"]["events_in_2026_scope"] + 1
    assert not [r for r in out["ledger"] if (r["cik"], r["d0_date"]) == key]          # no dated row
    scoped = [r for r in out["ledger"] if r["in_2026_scope"] and r["cik"] == target["cik"]
              and r["y_bps"] == target["y_bps"]]
    assert len(scoped) == 1
    assert all(scoped[0][c] == "" for c in AS.LEDGER_COLUMNS if c not in AS.SCOPE_COLUMNS)   # no dates, twins, movers
    assert not twins_of(out)
    limit = res["calendar_time"]["daily_rows_written_before_session_index"]
    assert limit <= seen["entry"]
    entry_day = bundle.ds.cal.data_days()[seen["entry"]].isoformat()
    assert all(c["date"] < entry_day for c in out["calendar_rows"])


# ------------------------------------------------------------------------------------------------ statistics


def test_block_hac_hand_examples():
    out = AS.block_hac([1, 2, 3, 4, 5, 6], [0, 0, 1, 1, 2, 2])               # e = (-4, 0, 4): lag-1 terms vanish
    assert out["kernel"] == "uniform_lag1" and out["df"] == 2
    assert math.isclose(out["se"], math.sqrt(32 / 36)) and math.isclose(out["t"], 3.5 / math.sqrt(32 / 36))
    out = AS.block_hac([1, 2, 3, 4], [0, 0, 2, 2])                           # empty block 1 breaks adjacency
    assert math.isclose(out["se"], math.sqrt(8 / 16)) and out["kernel"] == "uniform_lag1"
    out = AS.block_hac([1, 2, 3, 4], [0, 0, 1, 1])                           # e = (-2, 2): (8 - 8)/16 = 0
    assert out["kernel"] == "bartlett_0.5_fallback" and math.isclose(out["se"], math.sqrt((8 - 4) / 16))
    out = AS.block_hac([1, -1, 1, -1], [0, 1, 2, 3])                         # (4 - 6)/16 < 0: fallback (4 - 3)/16
    assert out["kernel"] == "bartlett_0.5_fallback" and math.isclose(out["se"], 0.25) and out["t"] == 0
    assert AS.block_hac([5.0], [0])["se"] is None


def test_primary_p_is_the_larger_of_the_bootstrap_and_hac_p():
    rng = np.random.default_rng(3)
    y = rng.normal(40, 300, 400)
    blocks = np.repeat(np.arange(16), 25)
    out = AS.primary_test(y, blocks, draws=DRAWS)
    assert out["p_one_sided"] == max(out["p_bootstrap"], out["p_hac"])
    assert out["cr1"]["clusters"] == 16 and out["hac"]["df"] == 15


def test_stacked_contrast_is_the_difference_in_means():
    rng = np.random.default_rng(4)
    a, b = rng.normal(100, 50, 60), rng.normal(20, 50, 300)
    ga, gb = np.arange(60) % 6, np.arange(300) % 6
    out = AS.stacked_contrast(a, ga, b, gb)
    assert math.isclose(out["diff_bps"], a.mean() - b.mean()) and out["clusters"] == 6 and out["se_bps"] > 0
    assert AS.stacked_contrast(a, ga, [], [])["diff_bps"] is None


def test_quarter_rule_needs_two_thirds_of_qualifying_quarters():
    y = [1.0] * 30 + [1.0] * 30 + [-1.0] * 30 + [5.0] * 29
    q = ["2025-Q1"] * 30 + ["2025-Q2"] * 30 + ["2025-Q3"] * 30 + ["2025-Q4"] * 29
    out = AS.quarter_table(y, q)
    assert out["quarters_with_30_plus"] == 3 and out["positive_of_those"] == 2 and out["passes_two_thirds"]
    out = AS.quarter_table(y[:60] + [-1.0] * 60, q[:60] + ["2025-Q3"] * 30 + ["2025-Q4"] * 30)
    assert out["positive_of_those"] == 2 and not out["passes_two_thirds"]           # 2 of 4 < two thirds
    out = AS.quarter_table([1.0] * 30 + [-1.0] * 60, ["a"] * 30 + ["b"] * 30 + ["c"] * 30)
    assert not out["passes_two_thirds"]


GOOD = {"n_realised": 585, "quarters_30": 6, "p": 0.05, "net_mean_bps": 40.0, "twin_contrast_bps": 30.0,
        "mover_contrast_bps": 10.0, "quarter_pass": True, "kill_p": 0.9}


@pytest.mark.parametrize("change, label", [
    ({}, "SHORTLIST_FOR_FORWARD"),
    ({"n_realised": 59}, "INSUFFICIENT_SAMPLE"),
    ({"quarters_30": 3}, "INSUFFICIENT_SAMPLE"),
    ({"n_realised": 59, "kill_p": 0.001}, "INSUFFICIENT_SAMPLE"),
    ({"p": 0.1}, "SHORTLIST_FOR_FORWARD"),
    ({"p": 0.1001}, "UNRESOLVED"),
    ({"p": None}, "UNRESOLVED"),
    ({"net_mean_bps": 0.0}, "UNRESOLVED"),
    ({"twin_contrast_bps": -1.0}, "UNRESOLVED"),
    ({"mover_contrast_bps": None}, "UNRESOLVED"),
    ({"mover_contrast_bps": float("nan")}, "UNRESOLVED"),
    ({"quarter_pass": False}, "UNRESOLVED"),
    ({"p": 0.4, "net_mean_bps": -10.0, "kill_p": 0.05}, "KILLED_ECONOMIC"),
    ({"p": 0.4, "net_mean_bps": -10.0, "kill_p": 0.0501}, "UNRESOLVED"),
    ({"p": 0.4, "kill_p": None}, "UNRESOLVED"),
    ({"p": 0.4, "kill_p": float("nan")}, "UNRESOLVED"),
    ({"kill_p": 0.001}, "SHORTLIST_FOR_FORWARD")])                       # fail-closed order of spec §6
def test_label_decision_table(change, label):
    assert AS.decide(**{**GOOD, **change}) == label


def test_tradable_version_takes_ten_slots_first_come():
    rows = [{"d0": 10 + (i // 3), "z": float(i), "cik": i, "entry": 11 + (i // 3), "exit_p": 40, "sigma_hold": 0.1,
             "net_bps": 100.0} for i in range(14)]
    out = AS._tradable(rows)
    assert out["events_taken"] == 10
    assert out["risk_400"]["mean_notional_usd"] == 2500.0 and out["risk_250"]["mean_notional_usd"] == 2500.0
    rows = [{**r, "sigma_hold": 0.5} for r in rows]
    assert AS._tradable(rows)["risk_400"]["mean_notional_usd"] == 800.0


def test_admission_mde_and_verdict_match_the_protocol():
    counts = {"primary_long_events_n": AS.EXPECTED_N, "block_counts_20_sessions": list(AS.EXPECTED_BLOCKS),
              "mde_primary": AS.event_mde(AS.EXPECTED_N, AS.EXPECTED_BLOCKS)}
    mde = counts["mde_primary"]
    assert mde["G"] == 18 and mde["uses"] == "DEFF_HAC" and mde["MDE_bps"] == 289.0
    assert mde == APC.event_mde(AS.EXPECTED_N, list(AS.EXPECTED_BLOCKS), APC.SIGMA_SESSION * math.sqrt(20), AS.RHO)
    ref = {k: counts.get(k) for k in AS.RUN4_COMPARED}
    assert AS.admission_verdict(counts, AS.EXPECTED_N, AS.EXPECTED_BLOCKS, ref)["passed"]
    assert not AS.admission_verdict(counts, AS.EXPECTED_N, AS.EXPECTED_BLOCKS, None)["passed"]   # no run-4 counts
    assert not AS.admission_verdict(counts, AS.EXPECTED_N, AS.EXPECTED_BLOCKS,
                                    {**ref, "scored": 1})["checks"]["reproduces_run4_all_fields"]
    assert not AS.admission_verdict({**counts, "primary_long_events_n": 584}, AS.EXPECTED_N, AS.EXPECTED_BLOCKS,
                                    ref)["checks"]["reproduces_run4_n"]
    assert AS.event_mde(AS.EXPECTED_N, AS.EXPECTED_BLOCKS, m=1, q=AS.ALPHA)["MDE_bps"] == 224.9


def test_code_files_and_interpretations():
    assert set(AS.CODE_FILES) >= {AS.ENGINE_FILE, AS.ADMISSION_FILE, AS.FREEZE_FILE, AS.RUNNER_FILE,
                                  "src/research/pre_earn_drift.py", "src/research/pre_earn_calendar.py",
                                  "src/data_acquisition/protected.py", "src/research/experiment_registry.py",
                                  "src/research/deflated_sharpe.py", "src/research/family_tests.py",
                                  "tests/test_alpha_scan_v2.py"}
    assert set(AS.code_sha256(ROOT)) == set(AS.CODE_FILES)
    assert [t.split()[0] for t in AS.INTERPRETATIONS] == [f"A{i}" for i in range(1, 27)]


def test_registration_counts_cover_the_run_and_the_trial_registration():
    rows = [{"event_type": "experiment_registration", "strategy_id": "X"},
            {"event_type": "research_decision"},
            {"event_type": "experiment_registration", "strategy_id": AS.TRIAL},
            {"event_type": "experiment_registration", "strategy_id": "Y"}]
    assert AS.registration_counts(rows) == (3, 2)
    assert AS.registration_counts(rows[:2]) == (1, None)


def test_study_dsr_uses_both_trial_counts_with_registration_primary(study_null):
    dsr = study_null["result"]["calendar_time"]["dsr"]
    assert dsr["primary"].startswith("at_registration")
    assert dsr["run_time_registrations"]["n_trials"] == 7 and dsr["at_registration"]["n_trials"] == 6
    assert dsr["effective_n_320_report_only"]["n_trials"] == 320
    cal = study_null["result"]["calendar_time"]
    assert cal["cost_fragile"] == study_null["result"]["flags"]["cost_fragile"]


def test_delisting_and_halt_counts_are_reported_for_every_leg_type(study_null):
    res = study_null["result"]
    for key in ("delistings_no_later_bar", "halts_rejected_other_cik", "owner_changes", "owner_changes_at_entry_unfilled"):
        assert key in res["counts"]
    assert {"halts_rejected_other_cik", "owner_changes", "owner_changes_at_entry_unfilled"} <= set(res["counts"]["controls"])
    c = res["counts"]
    assert c["filled"] + c["no_entry_bar"] + c["owner_changes_at_entry_unfilled"] == c["primary_events"]
    for block in (res["twins"]["counts"], res["no_news_movers"]["counts"]):
        assert {"legs_halt_rejected_other_cik", "legs_owner_change", "legs_owner_change_at_entry", "control_owner_changes",
                "control_owner_changes_at_entry", "control_halts_rejected_other_cik"} <= set(block)
    split = res["report_only"]["delisting_split_event_legs"]
    assert split["possible_rename"] + split["merger_completion"] + split["other"] == res["counts"]["delistings"]


# ------------------------------------------------------------------------------------------------ registry and layouts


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


def _freeze_file(path: Path, value: dict) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=1) + "\n")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    path.with_suffix(".sha256").write_text(f"{digest}  {path.name}\n")
    return digest


def pe_layout(root: Path, raw: dict | None = None) -> dict:
    """A frozen stand-in PRE-EARN spec, the acquisition layout (placeholders or a synthetic market), MANIFEST.json
    and the acquisition receipt row."""
    pe_spec = root / "docs" / "pe" / "SPEC_PRE_EARN.json"
    pe_digest = _freeze_file(pe_spec, {"id": "PRE-EARN stand-in"})
    data = root / "data" / "research" / "pre_earn_drift_v1"
    if raw is None:
        RUN._write_gz(data / "raw" / "grouped_daily" / "2024-12-09.json.gz", {"results": []})
        RUN._write_gz(data / "raw" / "edgar_submissions" / "CIK0000000001.json.gz", {"recent": {}})
    else:
        RUN.write_raw(raw, data / "raw")
    files = {p.relative_to(root).as_posix(): GATES.sha_file(p) for p in sorted((data / "raw").rglob("*.json.gz"))}
    manifest = data / "MANIFEST.json"
    manifest.write_text(json.dumps({"spec_sha256": pe_digest, "sha256": files}))
    manifest_sha = GATES.sha_file(manifest)
    receipt = {"event_id": "receipt", "event_type": "dataset_acquisition_receipt", "name": GATES.ACQ + "-RECEIPT",
               "payload": {"acquisition": GATES.ACQ, "spec_sha256": pe_digest, "manifest_sha256": manifest_sha}}
    return {"pe_spec": pe_spec, "pe_sha": pe_spec.with_suffix(".sha256"), "pe_digest": pe_digest, "data": data,
            "raw": data / "raw", "manifest": manifest, "manifest_sha": manifest_sha, "receipt": receipt}


def admission_row(manifest_sha: str, code: dict, expected=(585, list(AS.EXPECTED_BLOCKS))) -> dict:
    payload = {"manifest_sha256": manifest_sha, "sleeve": "A", "code_sha256": code,
               "engine_sha256": code[AS.ENGINE_FILE], "n": int(expected[0]),
               "block_counts": [int(x) for x in expected[1]], **GATES.runtime()}
    return {"event_id": "admission-" + GATES.canonical_sha(payload)[:16], "event_type": "research_decision",
            "name": AS.ADMISSION_PASSED, "strategy_id": AS.STUDY, "payload": payload}


def alpha_spec(pe_digest: str, manifest_sha: str, admission_id: str) -> dict:
    return {"study": AS.STUDY, "trial": AS.TRIAL, "statistics": {"alpha_one_sided": AS.ALPHA},
            "parameters": {"seed": AS.SEED, "hold_sessions": AS.H, "z_trigger": AS.Z_TRIGGER,
                           "n_controls": AS.N_CONTROLS, "n_twins": AS.N_TWINS, "block_sessions": AS.BLOCK},
            "data": {"pre_earn_spec_sha256": pe_digest, "manifest_sha256": manifest_sha,
                     "first_session": AS.FIRST.isoformat(), "last_session": AS.LAST.isoformat()},
            "admission": {"event_id": admission_id}}


def world(root: Path, *, raw: dict | None = None, code: dict | None = None, spec_change=None, expected=None) -> dict:
    """PRE-EARN layout, the admission decision for the given code map, the frozen ALPHA-SCAN spec naming it, and the
    registry rows up to the trial registration."""
    lay = pe_layout(root, raw)
    code = code or AS.code_sha256(ROOT)
    admission = admission_row(lay["manifest_sha"], code, *(() if expected is None else (expected,)))
    spec = alpha_spec(lay["pe_digest"], lay["manifest_sha"], admission["event_id"])
    if spec_change:
        spec_change(spec)
    spec_path = root / "docs" / "alpha" / "SPEC_ALPHA_SCAN_v2.json"
    digest = _freeze_file(spec_path, spec)
    rows = [{"event_id": "approval", "event_type": "research_decision", "name": AS.APPROVAL, "spec_sha256": digest},
            {"event_id": "trial", "event_type": "experiment_registration", "strategy_id": AS.TRIAL,
             "spec_sha256": digest},
            lay["receipt"], admission]
    return {**lay, "spec": spec_path, "sha": spec_path.with_suffix(".sha256"), "digest": digest, "code": code,
            "admission": admission, "rows": rows}


def _without(rows, *, name=None, event_type=None):
    return [r for r in rows if not ((name is None or r.get("name") == name)
                                    and (event_type is None or r.get("event_type") == event_type))]


def _replace_admission(rows: list[dict], change) -> list[dict]:
    out = []
    for r in rows:
        if r.get("name") == AS.ADMISSION_PASSED:
            r = copy.deepcopy(r)
            change(r["payload"])
        out.append(r)
    return out


# ------------------------------------------------------------------------------------------------ admission


@pytest.fixture(scope="module")
def adm_layout(tmp_path_factory, raw_null, scan_null):
    root = tmp_path_factory.mktemp("adm")
    lay = pe_layout(root, raw_null)
    counts = AS.admission_counts(scan_null)
    return root, lay, counts


@pytest.fixture()
def admission_ready(adm_layout, raw_null, run4_counts, tmp_path, monkeypatch):
    root, lay, counts = adm_layout
    store = fake_registry(monkeypatch, tmp_path)
    store.append(lay["receipt"])
    for name, value in (("ROOT", root), ("PE_SPEC", lay["pe_spec"]), ("PE_SHA", lay["pe_sha"]), ("DATA", lay["data"]),
                        ("RAW", lay["raw"]), ("MANIFEST", lay["manifest"]), ("OUT", tmp_path / "admission_v1"),
                        ("SPEC", tmp_path / "docs" / "SPEC_ALPHA_SCAN_v2.json"),
                        ("COUNTS", run4_counts[0]), ("COUNTS_SHA", run4_counts[1]), ("MIN_TICKERS", 1),
                        ("EXPECTED_N", counts["primary_long_events_n"]),
                        ("EXPECTED_BLOCKS", tuple(counts["block_counts_20_sessions"]))):
        monkeypatch.setattr(ADM, name, value)
    return store, lay, counts, raw_null


def test_admission_records_once_with_the_code_manifest_runtime_and_event_set(admission_ready):
    store, lay, counts, raw = admission_ready
    assert ADM.record(store) == 0
    assert [r["name"] for r in store[1:]] == [AS.ADMISSION_PASSED]
    event = store[-1]
    p = event["payload"]
    assert p["sleeve"] == "A" and p["trial"] == AS.TRIAL
    assert p["manifest_sha256"] == lay["manifest_sha"] and p["pre_earn_spec_sha256"] == lay["pe_digest"]
    assert p["code_sha256"] == AS.code_sha256(ROOT) and p["engine_sha256"] == p["code_sha256"][AS.ENGINE_FILE]
    assert p["runner_sha256"] == p["code_sha256"][AS.RUNNER_FILE]
    assert p["admission_code_sha256"] == p["code_sha256"][AS.ADMISSION_FILE]
    assert p["n"] == counts["primary_long_events_n"] and p["block_counts"] == counts["block_counts_20_sessions"]
    assert {"mde_bps", "mde_alpha_0_10_bps", "platform"} <= set(p)
    assert (p["python_version"], p["numpy_version"]) == (GATES.runtime()["python_version"],
                                                         GATES.runtime()["numpy_version"])
    assert event["event_id"] == ADM.event_id({"manifest_sha256": lay["manifest_sha"], "code": AS.code_sha256(ROOT)})
    report = (ADM.OUT / ADM.REPORT_NAME).read_text()
    assert GATES.sha_file(ADM.OUT / ADM.REPORT_NAME) == p["report_sha256"]
    tickers = {r["T"] for payload in raw["grouped"].values() for r in payload["results"]}
    assert not any(f'"{t}"' in report for t in tickers)                     # no ticker in the report
    doc = json.loads(report)
    assert doc["passed"] is True and all(doc["run4_comparison"]["fields_equal"].values())
    assert doc["checks"]["reproduces_run4_all_fields"] is True
    assert ADM.record(store) == 0 and len(store) == 2                       # unchanged: nothing new


def test_admission_report_is_deterministic(admission_ready):
    ctx = ADM.gate(admission_ready[0])
    first = ADM.write_report(ADM.admit(ctx))[1]
    assert ADM.write_report(ADM.admit(ctx))[1] == first


def test_a_dry_run_after_the_admission_never_overwrites_the_recorded_report(admission_ready, capsys):
    store = admission_ready[0]
    report, dry = ADM.OUT / ADM.REPORT_NAME, ADM.OUT / ADM.DRYRUN_NAME
    assert ADM.dry_run(store) == 0 and report.exists() and not dry.exists()   # before the admission: ADMISSION.json
    assert ADM.record(store) == 0 and len(store) == 2
    recorded_sha = store[-1]["payload"]["report_sha256"]
    before = (report.read_bytes(), report.stat().st_mtime_ns, report.stat().st_ino)
    capsys.readouterr()
    assert ADM.dry_run(store) == 0 and len(store) == 2
    assert (report.read_bytes(), report.stat().st_mtime_ns, report.stat().st_ino) == before
    assert GATES.sha_file(report) == recorded_sha == GATES.sha_file(dry)     # the report is deterministic
    out = capsys.readouterr().out
    assert "(this code map)" in out and "left as recorded" in out and "equals its report_sha256" in out


def test_any_admission_for_the_manifest_protects_the_report_whatever_its_code_map(admission_ready, capsys):
    store, lay = admission_ready[0], admission_ready[1]
    report, dry = ADM.OUT / ADM.REPORT_NAME, ADM.OUT / ADM.DRYRUN_NAME

    def old_admission(manifest: str, event: str) -> dict:
        return {"event_id": event, "event_type": "research_decision", "name": AS.ADMISSION_PASSED,
                "payload": {"manifest_sha256": manifest, "code_sha256": {AS.ENGINE_FILE: "0" * 64},
                            "report_sha256": "1" * 64}}

    store.append(old_admission("f" * 64, "admission-other-manifest"))          # another manifest: no protection
    assert ADM.dry_run(store) == 0 and report.exists() and not dry.exists()
    store.append(old_admission(lay["manifest_sha"], "admission-old-code"))      # this manifest, another code map
    before = (report.read_bytes(), report.stat().st_mtime_ns, report.stat().st_ino)
    capsys.readouterr()
    assert ADM.dry_run(store) == 0 and dry.exists()
    assert (report.read_bytes(), report.stat().st_mtime_ns, report.stat().st_ino) == before
    io_ = capsys.readouterr()
    assert "admission-old-code exists for this manifest (another code map)" in io_.out and "DIFFERS FROM" in io_.out
    assert "WARNING" in io_.err                                              # the file on disk is not that row's report
    assert len(store) == 3


@pytest.mark.parametrize("damage", ["changed", "missing"])
def test_a_repeated_record_warns_when_the_report_on_disk_is_not_the_recorded_one(admission_ready, capsys, damage):
    store = admission_ready[0]
    report = ADM.OUT / ADM.REPORT_NAME
    assert ADM.record(store) == 0
    capsys.readouterr()
    assert ADM.record(store) == 0 and "matches the recorded report_sha256" in capsys.readouterr().out
    if damage == "changed":
        report.write_text(report.read_text() + " ")
    else:
        report.unlink()
    damaged = report.read_bytes() if report.exists() else None
    assert ADM.record(store) == 0 and len(store) == 2
    err = capsys.readouterr().err
    assert "WARNING" in err and ("is missing" if damage == "missing" else "not the recorded report_sha256") in err
    assert ADM.dry_run(store) == 0 and "WARNING" in capsys.readouterr().err
    assert (report.read_bytes() if report.exists() else None) == damaged      # neither run rewrote it


@pytest.mark.parametrize("field", ["EXPECTED_N", "EXPECTED_BLOCKS", "run4_field", "run4_top_items"])
def test_admission_mismatch_records_nothing(admission_ready, monkeypatch, tmp_path, field):
    store, _, counts, _ = admission_ready
    if field == "EXPECTED_N":
        monkeypatch.setattr(ADM, "EXPECTED_N", counts["primary_long_events_n"] + 1)
    elif field == "EXPECTED_BLOCKS":
        monkeypatch.setattr(ADM, "EXPECTED_BLOCKS", tuple(counts["block_counts_20_sessions"][::-1]))
    else:
        doc = json.loads(ADM.COUNTS.read_text())
        if field == "run4_field":
            doc["AS03"]["exclusions"] = {**doc["AS03"]["exclusions"], "event_not_screenable": -1}
        else:
            top = dict(doc["AS03"]["primary_by_item_top"])
            first = next(iter(top))
            top[first] += 1                                                 # an item above the 12th place differs
            doc["AS03"]["primary_by_item_top"] = top
        other = tmp_path / "COUNTS.json"
        other.write_text(json.dumps(doc))
        monkeypatch.setattr(ADM, "COUNTS", other)
        monkeypatch.setattr(ADM, "COUNTS_SHA", GATES.sha_file(other))
    with pytest.raises(SystemExit, match="not recorded: the admission failed"):
        ADM.record(store)
    assert len(store) == 1


@pytest.mark.parametrize("case, message", [
    ("code_freeze", "CODE-FREEZE row exists"), ("run_started", "RUN-STARTED row exists"),
    ("approval", "OWNER-APPROVAL row exists"), ("registration", "is registered"),
    ("spec_exists", "SPEC_ALPHA_SCAN_v2.json exists"), ("counts_missing", "COUNTS.json is missing"),
    ("counts_tampered", "COUNTS.json is missing or differs"),
    ("no_receipt", "dataset_acquisition_receipt"), ("tampered_manifest", "differs from the acquisition receipt"),
    ("pe_spec_changed", "spec hash differs")])
def test_admission_refuses_before_reading_data(admission_ready, monkeypatch, tmp_path, case, message):
    store, lay, _, _ = admission_ready
    monkeypatch.setattr(AS, "load_raw_dir", lambda *a, **k: pytest.fail("data were read"))
    if case == "code_freeze":
        store.append({"event_id": "f", "event_type": "research_decision", "name": AS.CODE_FREEZE})
    elif case == "run_started":
        store.append({"event_id": "s", "name": AS.RUN_STARTED})
    elif case == "approval":
        store.append({"event_id": "a", "event_type": "research_decision", "name": AS.APPROVAL})
    elif case == "registration":
        store.append({"event_id": "t", "event_type": "experiment_registration", "strategy_id": AS.TRIAL})
    elif case == "spec_exists":
        ADM.SPEC.parent.mkdir(parents=True, exist_ok=True)
        ADM.SPEC.write_text("{}")
    elif case == "counts_missing":
        monkeypatch.setattr(ADM, "COUNTS", tmp_path / "absent.json")
    elif case == "counts_tampered":
        monkeypatch.setattr(ADM, "COUNTS_SHA", "0" * 64)
    elif case == "no_receipt":
        store.clear()
    elif case == "tampered_manifest":
        copy_ = tmp_path / "MANIFEST_copy.json"
        copy_.write_text(lay["manifest"].read_text() + " ")
        monkeypatch.setattr(ADM, "MANIFEST", copy_)
    elif case == "pe_spec_changed":
        sha = tmp_path / "other.sha256"
        sha.write_text("0" * 64 + "  x\n")
        monkeypatch.setattr(ADM, "PE_SHA", sha)
    n = len(store)
    with pytest.raises(SystemExit, match=message):
        ADM.record(store)
    assert len(store) == n and not ADM.OUT.exists()


# ------------------------------------------------------------------------------------------------ code freeze


GIT_ENV = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": "test",
           "GIT_AUTHOR_EMAIL": "test@example.invalid", "GIT_COMMITTER_NAME": "test",
           "GIT_COMMITTER_EMAIL": "test@example.invalid"}


def git(repo: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=True, timeout=120,
                          env={**os.environ, **GIT_ENV})
    return done.stdout.decode()


def committed_code(dest: Path) -> Path:
    """A temporary git repository holding a copy of every CODE_FILE committed at HEAD. Never the working repository."""
    for rel in AS.CODE_FILES:
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((ROOT / rel).read_bytes())
    git(dest, "init", "-q")
    git(dest, "add", "--", *AS.CODE_FILES)
    git(dest, "commit", "-q", "--no-verify", "-m", "code")
    return dest


@pytest.fixture(scope="module")
def code_repo(tmp_path_factory):
    return committed_code(tmp_path_factory.mktemp("repo"))


def point_freeze(monkeypatch, w: dict, repo: Path, out: Path) -> None:
    for name, value in (("CODE_ROOT", repo), ("SPEC", w["spec"]), ("SHA", w["sha"]), ("PE_SPEC", w["pe_spec"]),
                        ("PE_SHA", w["pe_sha"]), ("OUT", out)):
        monkeypatch.setattr(FRZ, name, value)


@pytest.fixture()
def freeze_ready(tmp_path, monkeypatch, code_repo):
    store = fake_registry(monkeypatch, tmp_path)
    w = world(tmp_path, code=AS.code_sha256(code_repo))
    point_freeze(monkeypatch, w, code_repo, tmp_path / "run_v1")
    store.extend(w["rows"])
    return store, w, code_repo


def test_code_freeze_records_once_with_runtime_commit_and_admission(freeze_ready):
    store, w, repo = freeze_ready
    n = len(store)
    assert FRZ.record(store) == 0 and len(store) == n + 1
    event = store[-1]
    p = event["payload"]
    assert event["name"] == AS.CODE_FREEZE and event["spec_sha256"] == w["digest"] == p["spec_sha256"]
    assert p["sleeve"] == "A" and p["code_sha256"] == w["code"]
    assert p["admission_event_id"] == w["admission"]["event_id"]
    assert {"python_version", "numpy_version", "platform"} <= set(p)
    assert p["git_commit"] == git(repo, "rev-parse", "HEAD").strip() and p["code_files_tracked_clean"] is True
    assert FRZ.record(store) == 0 and len(store) == n + 1                      # the same map again: nothing new
    store[-1] = copy.deepcopy(store[-1])
    store[-1]["payload"]["code_sha256"][AS.ENGINE_FILE] = "0" * 64
    with pytest.raises(SystemExit, match="another code map"):
        FRZ.record(store)


@pytest.mark.parametrize("case, message", [
    ("no_approval", "no ALPHA-SCAN-v2-OWNER-APPROVAL"), ("no_trial", "is not registered"),
    ("trial_other_spec", "is not registered"), ("spec_edited", "spec hash differs"),
    ("no_receipt", "dataset_acquisition_receipt"), ("no_admission", "no ALPHA-SCAN-v2-ADMISSION-PASSED"),
    ("admission_stale_code", "no ALPHA-SCAN-v2-ADMISSION-PASSED"),
    ("admission_other_manifest", "no ALPHA-SCAN-v2-ADMISSION-PASSED"),
    ("admission_numpy", "numpy_version differs from ALPHA-SCAN-v2-ADMISSION-PASSED"),
    ("admission_python", "python_version differs from ALPHA-SCAN-v2-ADMISSION-PASSED"),
    ("spec_names_other_admission", "another admission event"), ("spec_parameter", "frozen parameter seed"),
    ("spec_binding", "frozen data binding"), ("spec_window", "frozen window"), ("spec_alpha", "frozen alpha"),
    ("run_output", "run output exists"), ("run_started", "RUN-STARTED row exists")])
def test_code_freeze_refuses(freeze_ready, tmp_path, monkeypatch, code_repo, case, message):
    store, w, _ = freeze_ready
    rows = list(store)
    if case == "no_approval":
        rows = _without(rows, name=AS.APPROVAL)
    elif case == "no_trial":
        rows = _without(rows, event_type="experiment_registration")
    elif case == "trial_other_spec":
        rows.append({"event_id": "t2", "event_type": "experiment_registration", "strategy_id": AS.TRIAL,
                     "spec_sha256": "0" * 64})
    elif case == "spec_edited":
        w["spec"].write_text(w["spec"].read_text() + " ")
    elif case == "no_receipt":
        rows = _without(rows, event_type="dataset_acquisition_receipt")
    elif case == "no_admission":
        rows = _without(rows, name=AS.ADMISSION_PASSED)
    elif case == "admission_stale_code":
        rows = _replace_admission(rows, lambda p: p["code_sha256"].__setitem__("src/research/pre_earn_drift.py",
                                                                                "0" * 64))
    elif case == "admission_other_manifest":
        rows = _replace_admission(rows, lambda p: p.__setitem__("manifest_sha256", "0" * 64))
    elif case == "admission_numpy":
        rows = _replace_admission(rows, lambda p: p.__setitem__("numpy_version", "0.0.0"))
    elif case == "admission_python":
        rows = _replace_admission(rows, lambda p: p.pop("python_version"))
    elif case.startswith("spec_"):
        def change(spec):
            if case == "spec_names_other_admission":
                spec["admission"]["event_id"] = "another"
            elif case == "spec_parameter":
                spec["parameters"]["seed"] = 1
            elif case == "spec_binding":
                spec["data"]["manifest_sha256"] = "0" * 64
            elif case == "spec_window":
                spec["data"]["last_session"] = "2026-03-31"
            elif case == "spec_alpha":
                spec["statistics"]["alpha_one_sided"] = 0.05
        other = world(tmp_path / "other", code=w["code"], spec_change=change)
        point_freeze(monkeypatch, other, code_repo, tmp_path / "run_v1")
        rows = other["rows"]
    elif case == "run_output":
        FRZ.OUT.mkdir(parents=True)
    elif case == "run_started":
        rows.append({"event_id": "s", "event_type": "research_decision", "name": AS.RUN_STARTED})
    n = len(rows)
    with pytest.raises(SystemExit, match=message):
        FRZ.record(rows)
    assert len(rows) == n and not AS.named(rows, AS.CODE_FREEZE)


def test_code_freeze_refuses_code_that_git_cannot_rebuild(tmp_path, monkeypatch):
    repo = committed_code(tmp_path / "repo")
    store = fake_registry(monkeypatch, tmp_path)
    rel = "tests/test_alpha_scan_v2.py"

    def ready_world(sub: str) -> None:
        w = world(tmp_path / sub, code=AS.code_sha256(repo))
        point_freeze(monkeypatch, w, repo, tmp_path / "run_v1")
        store[:] = w["rows"]

    ready_world("w0")
    assert FRZ.git_state(repo, AS.CODE_FILES, AS.code_sha256(repo)) == {
        "git_commit": git(repo, "rev-parse", "HEAD").strip(), "code_files_tracked_clean": True, "untracked": [],
        "uncommitted_changes": [], "committed_bytes_differ": []}
    (repo / rel).write_bytes((repo / rel).read_bytes() + b"# edited\n")
    ready_world("w1")                                                       # admission pinned on the edited bytes
    git(repo, "update-index", "--assume-unchanged", "--", rel)              # git status hides the edit
    with pytest.raises(SystemExit, match="untracked 0, uncommitted changes 0, committed bytes differ 1"):
        FRZ.record(store)
    git(repo, "update-index", "--no-assume-unchanged", "--", rel)
    with pytest.raises(SystemExit, match="untracked 0, uncommitted changes 1, committed bytes differ 1"):
        FRZ.record(store)
    git(repo, "add", "--", rel)
    with pytest.raises(SystemExit, match="untracked 0, uncommitted changes 1, committed bytes differ 1"):
        FRZ.record(store)                                                  # staged, not committed
    git(repo, "rm", "-q", "--cached", "--", rel)
    git(repo, "commit", "-q", "--no-verify", "-m", "untrack")
    with pytest.raises(SystemExit, match="untracked 1"):
        FRZ.record(store)
    assert not AS.named(store, AS.CODE_FREEZE)
    git(repo, "add", "--", rel)
    git(repo, "commit", "-q", "--no-verify", "-m", "track")
    assert FRZ.record(store) == 0
    freeze = store[-1]
    assert freeze["payload"]["git_commit"] == git(repo, "rev-parse", "HEAD").strip()
    assert git(repo, "show", f"HEAD:{rel}").encode() == (repo / rel).read_bytes()


# ------------------------------------------------------------------------------------------------ runner


def point_runner(monkeypatch, root: Path, w: dict) -> None:
    for name, value in (("ROOT", root), ("SPEC", w["spec"]), ("SHA", w["sha"]), ("PE_SPEC", w["pe_spec"]),
                        ("PE_SHA", w["pe_sha"]), ("DATA", w["data"]), ("RAW", w["raw"]), ("MANIFEST", w["manifest"]),
                        ("OUT", root / "reports" / "run_v1")):
        monkeypatch.setattr(RUN, name, value)


def freeze_row(w: dict) -> dict:
    return FRZ.freeze_event(w["digest"], w["code"], "test", w["admission"]["event_id"], "0" * 40)


@pytest.fixture()
def gated(tmp_path, monkeypatch):
    store = fake_registry(monkeypatch, tmp_path)
    w = world(tmp_path)
    point_runner(monkeypatch, tmp_path, w)
    return w, w["rows"] + [freeze_row(w)], store


def test_runner_gate_passes_only_when_everything_matches(gated):
    w, rows, store = gated
    ctx = RUN.gate(rows)
    assert len(ctx["files"]) == 2 and ctx["code_sha256"] == AS.code_sha256(ROOT)
    assert ctx["admission_event_id"] == w["admission"]["event_id"] and ctx["manifest_sha256"] == w["manifest_sha"]
    assert (ctx["n_trials_run"], ctx["n_trials_registration"]) == (1, 1) and ctx["sr_var"] is None
    assert ctx["expected_events"] == (585, list(AS.EXPECTED_BLOCKS))
    assert store == []


@pytest.mark.parametrize("case, message", [
    ("no_freeze", "no ALPHA-SCAN-v2-CODE-FREEZE"), ("two_freezes", "exactly one"), ("stale_code", "code differs"),
    ("freeze_other_spec", "another spec hash"), ("no_receipt", "dataset_acquisition_receipt"),
    ("outcome", "already recorded"), ("disposition", "already recorded"), ("run_exists", "runs once"),
    ("tampered", "manifest hash"), ("unlisted", "unlisted"), ("run_started", "RUN-STARTED row exists"),
    ("run_started_any_type", "RUN-STARTED row exists"), ("no_admission", "no ALPHA-SCAN-v2-ADMISSION-PASSED"),
    ("admission_other_manifest", "no ALPHA-SCAN-v2-ADMISSION-PASSED"),
    ("admission_stale_code", "no ALPHA-SCAN-v2-ADMISSION-PASSED"),
    ("admission_numpy", "numpy_version differs from ALPHA-SCAN-v2-ADMISSION-PASSED"),
    ("admission_without_event_set", "carries no admitted n"),
    ("freeze_names_other_admission", "names another admission event"),
    ("runtime_mismatch", "numpy_version differs from ALPHA-SCAN-v2-CODE-FREEZE"),
    ("freeze_without_runtime", "python_version differs"),
    ("no_approval", "OWNER-APPROVAL"), ("trial_other_spec", "is not registered"),
    ("spec_edited", "spec hash differs")])
def test_runner_refuses(gated, monkeypatch, case, message):
    w, rows, store = gated
    if case == "no_freeze":
        rows = _without(rows, name=AS.CODE_FREEZE)
    elif case == "two_freezes":
        rows = rows + [{**copy.deepcopy(rows[-1]), "event_id": "another"}]
    elif case == "stale_code":
        rows[-1] = copy.deepcopy(rows[-1])
        rows[-1]["payload"]["code_sha256"][AS.ENGINE_FILE] = "0" * 64
    elif case == "freeze_other_spec":
        rows[-1] = copy.deepcopy(rows[-1])
        rows[-1]["spec_sha256"] = rows[-1]["payload"]["spec_sha256"] = "f" * 64
    elif case == "no_receipt":
        rows = _without(rows, event_type="dataset_acquisition_receipt")
    elif case == "outcome":
        rows = rows + [{"event_type": "experiment_outcome", "strategy_id": AS.TRIAL}]
    elif case == "disposition":
        rows = rows + [{"event_type": "experiment_disposition", "strategy_id": AS.TRIAL}]
    elif case == "run_exists":
        RUN.OUT.mkdir(parents=True)
    elif case == "tampered":
        RUN._write_gz(RUN.RAW / "grouped_daily" / "2024-12-09.json.gz", {"results": [{"T": "X"}]})
    elif case == "unlisted":
        RUN._write_gz(RUN.RAW / "grouped_daily" / "2024-12-10.json.gz", {"results": []})
    elif case == "run_started":
        rows = rows + [{"event_id": "x", "event_type": "research_decision", "name": AS.RUN_STARTED}]
    elif case == "run_started_any_type":
        rows = rows + [{"event_id": "y", "name": AS.RUN_STARTED}]
    elif case == "no_admission":
        rows = _without(rows, name=AS.ADMISSION_PASSED)
    elif case == "admission_other_manifest":
        rows = _replace_admission(rows, lambda p: p.__setitem__("manifest_sha256", "0" * 64))
    elif case == "admission_stale_code":
        rows = _replace_admission(rows, lambda p: p["code_sha256"].__setitem__(AS.RUNNER_FILE, "0" * 64))
    elif case == "admission_numpy":
        rows = _replace_admission(rows, lambda p: p.__setitem__("numpy_version", "0.0.0"))
    elif case == "admission_without_event_set":
        rows = _replace_admission(rows, lambda p: p.pop("block_counts"))
    elif case == "freeze_names_other_admission":
        rows[-1] = copy.deepcopy(rows[-1])
        rows[-1]["payload"]["admission_event_id"] = "another"
    elif case == "runtime_mismatch":                    # an upgraded .venv: other random streams
        frozen = GATES.runtime()
        monkeypatch.setattr(GATES, "runtime", lambda: {**frozen, "numpy_version": "0.0.0"})
    elif case == "freeze_without_runtime":
        rows[-1] = copy.deepcopy(rows[-1])
        del rows[-1]["payload"]["python_version"]
    elif case == "no_approval":
        rows = _without(rows, name=AS.APPROVAL)
    elif case == "trial_other_spec":
        rows = rows + [{"event_id": "t2", "event_type": "experiment_registration", "strategy_id": AS.TRIAL,
                        "spec_sha256": "0" * 64}]
    elif case == "spec_edited":
        w["spec"].write_text(w["spec"].read_text() + " ")
    with pytest.raises(SystemExit, match=message):
        RUN.run(rows)
    assert case == "run_exists" or not RUN.OUT.exists()
    assert store == []


def test_runner_refuses_a_spec_that_names_another_admission(tmp_path, monkeypatch):
    store = fake_registry(monkeypatch, tmp_path)

    def change(spec):
        spec["admission"]["event_id"] = "another"

    w = world(tmp_path, spec_change=change)
    point_runner(monkeypatch, tmp_path, w)
    with pytest.raises(SystemExit, match="frozen spec names another admission event"):
        RUN.run(w["rows"] + [freeze_row(w)])
    assert store == [] and not RUN.OUT.exists()


@pytest.fixture(scope="module")
def raw_planted():
    return RUN.synthetic_raw(n_firms=420, drift_bps=300.0, seed=7)


@pytest.fixture(scope="module")
def planted_events(raw_planted):
    return RUN.expected_events_of(RUN.bundle_from_raw(raw_planted))


@pytest.fixture()
def ready(tmp_path, monkeypatch, raw_planted, planted_events):
    store = fake_registry(monkeypatch, tmp_path)
    w = world(tmp_path, raw=raw_planted, expected=planted_events)
    point_runner(monkeypatch, tmp_path, w)
    monkeypatch.setattr(RUN, "MIN_TICKERS", 1)
    store.extend(w["rows"] + [freeze_row(w)])
    return store


def test_single_run_records_its_start_and_writes_scanned_outputs(ready, capsys):
    store = ready
    n = len(store)
    assert RUN.run(store) == 0
    assert [e["name"] for e in store[n:]] == [AS.RUN_STARTED]
    event = store[n]
    assert event["status"] == "RUN_STARTED" and event["event_id"] == GATES.canonical_sha(
        {"event": "research_decision", "name": AS.RUN_STARTED, "spec": event["spec_sha256"]})
    assert event["payload"]["sleeve"] == "A"
    assert event["payload"]["code_freeze_event_id"] == store[n - 1]["event_id"]
    assert event["payload"]["admission_event_id"] == store[n - 2]["event_id"]
    for name in ("RUN_STARTED.json", "EVENT_LEDGER.csv", "TWIN_LEDGER.csv", "CALENDAR_DAILY.csv", "RESULT.json",
                 "OUTPUT_SCAN.json"):
        assert (RUN.OUT / name).exists(), name
    assert not (RUN.OUT / "RUN_FAILED.json").exists() and not list(RUN.OUT.glob(".*.partial"))
    assert json.loads((RUN.OUT / "OUTPUT_SCAN.json").read_text())["pass"] is True
    result = json.loads((RUN.OUT / "RESULT.json").read_text())
    assert result["run_started_event_id"] == event["event_id"] and result["synthetic"] is False
    assert result["label"] == "SHORTLIST_FOR_FORWARD" and result["primary"]["bootstrap_draws"] == AS.BOOT_DRAWS
    assert result["calendar_time"]["dsr"]["run_time_registrations"]["n_trials"] == 1
    assert json.loads(capsys.readouterr().out.strip()) == result["headline"]
    ledger = list(csv.DictReader(io.StringIO((RUN.OUT / "EVENT_LEDGER.csv").read_text())))
    assert len(ledger) == result["counts"]["primary_events"]
    with pytest.raises(SystemExit, match="runs once"):
        RUN.run(store)
    shutil.rmtree(RUN.OUT)
    with pytest.raises(SystemExit, match="RUN-STARTED row exists"):
        RUN.run(store)
    assert len(store) == n + 1


def test_a_different_event_set_stops_the_run_before_any_forward_return(ready, monkeypatch):
    store = _replace_admission(ready, lambda p: p.__setitem__("n", p["n"] + 1))
    ready[:] = store
    for name in ("hold", "measure", "daily"):
        monkeypatch.setattr(AS.Scan, name, lambda *a, **k: pytest.fail("a forward return was computed"))
    with pytest.raises(AS.EventSetMismatch):
        RUN.run(store)
    failed = json.loads((RUN.OUT / "RUN_FAILED.json").read_text())
    assert failed["stage"] == "event_set_check" and failed["exception_class"] == "EventSetMismatch"
    assert not (RUN.OUT / "RESULT.json").exists()
    assert [e["name"] for e in ready if e.get("name") == AS.RUN_STARTED] == [AS.RUN_STARTED]   # consumed


def test_a_refused_start_event_stops_before_any_data_is_read(ready, monkeypatch):
    monkeypatch.setattr(REG, "append_event", lambda event: False)
    monkeypatch.setattr(AS, "load_raw_dir", lambda *a, **k: pytest.fail("data were read after a refused start"))
    with pytest.raises(SystemExit, match="not appended"):
        RUN.run(ready)
    assert not RUN.OUT.exists()


def test_a_crash_in_the_evaluation_consumes_the_run_and_records_the_stage(ready, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("evaluation failed at -0.0123 on 2026-01-05")

    monkeypatch.setattr(AS, "study", boom)
    with pytest.raises(RuntimeError):
        RUN.run(ready)
    failed = json.loads((RUN.OUT / "RUN_FAILED.json").read_text())
    assert failed["stage"] == "evaluation" and failed["exception_class"] == "RuntimeError"
    assert "0.0123" not in failed["message"]
    assert not (RUN.OUT / "RESULT.json").exists() and (RUN.OUT / "RUN_STARTED.json").exists()
    with pytest.raises(SystemExit, match="runs once"):
        RUN.run(ready)


def test_an_output_that_fails_the_scan_is_not_written_and_consumes_the_run(ready, monkeypatch):
    def leaky(*args, **kwargs):
        return {"result": {"headline": {}, "close": 1.0}, "ledger": [], "twin_ledger": [], "calendar_rows": []}

    monkeypatch.setattr(AS, "study", leaky)
    with pytest.raises(RUN.OutputScanError):
        RUN.run(ready)
    assert not (RUN.OUT / "RESULT.json").exists()
    assert json.loads((RUN.OUT / "RUN_FAILED.json").read_text())["stage"] == "write_outputs"
