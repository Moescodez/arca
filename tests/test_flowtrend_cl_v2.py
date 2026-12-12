"""FLOWTREND-CL-v2: the three changes from v1 (acquisition, vendor-flagged non-decision dates, identity) and nothing
else. Synthetic bars, temporary folders and fake responses only: no test opens a real price file, the registry or the
network."""
from __future__ import annotations

import ast
import hashlib
import json
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pytest
import test_flowtrend_cl as t1          # v1's helpers: the truncation comparison and the perturbation

from src.research import flowtrend_cl as v1
from src.research import flowtrend_cl_v2 as ft

ROOT = Path(__file__).resolve().parents[1]
SLOTS = v1.PARAMS.slots
V1_SPEC_SHA256 = "73c1edb544b3f1b12ff22d6c59ca45ae852ae6e602dc6729dd3e3954b34a2c5b"
STATE = ("v30", "m30", "limit", "d1", "d4", "D", "r_ticks", "held", "complete", "eia")
SIMULATOR = ("simulate_trade", "simulate_baseline", "run_discovery", "run_neighbours")
TAIL = " See: https://databento.com/docs/api-reference-historical/metadata/metadata-get-dataset-condition"


def quality(days: list[str]) -> str:
    """The vendor's reduced-quality warning as an x-warning header: three days named, the rest abbreviated."""
    return json.dumps([ft.WARNING_PREFIX + ": " + ", ".join(f"{d} (degraded)" for d in days[:3]) + "..." + TAIL])


REAL_2014 = quality(["2014-06-11", "2014-06-12", "2014-06-13", "2014-06-15"])
C2011, C2014, C2021 = ("2011-01-01", "2012-01-01"), ("2014-01-01", "2015-01-01"), ("2021-01-01", "2021-06-30T21:00:00Z")


def both(minute):
    p1, p2 = v1.prepare(minute), ft.prepare(minute)
    return {"minute": minute, "p1": p1, "p2": p2, "a": v1.build_table(p1, t1.eia_rows(p1)), "b": ft.build_table(p2, t1.eia_rows(p2)),
            "idx": [k for k, r in enumerate(p2.reasons) if r == ft.DEGRADED_REASON]}


def build2(minute):
    prep = ft.prepare(minute)
    return ft.build_table(prep, t1.eia_rows(prep))


@pytest.fixture(scope="module")
def flagged14():        # 2014-01-02..2015-04-08: three listed dates in the warm-up, four in the evaluation
    return both(v1.synthetic_minutes(seed=2, sessions=330, start="2014-01-02"))


@pytest.fixture(scope="module")
def flagged17():        # 2016-09-01..2017-12-06: one listed date, late in the evaluation
    return both(v1.synthetic_minutes(seed=2, sessions=330, start="2016-09-01"))


# --- identity: what v2 changes and what stays v1's own object ----------------------------------------------------------

def test_v2_changes_names_and_the_session_calendar_only():
    assert (ft.ID, ft.ACQUISITION, ft.ADOPTED_FROM) == ("FLOWTREND-CL-v2", "DATA-DATABENTO-CL-FLOWTREND-DISC-v2", v1.ACQUISITION)
    assert (ft.STAGE0_EVENT, ft.STAGE0_OWNER_GO) == ("FLOWTREND-CL-v2-STAGE0", "FLOWTREND-CL-v2-STAGE0-OWNER-GO")
    assert ft.SPEC_REL.endswith("SPEC_v2.json") and ft.NORMALISED == (ft.FETCH_REL, v1.FETCH_REL) and ft.FETCH_REL != v1.FETCH_REL
    for name in ("PARAMS", "GATE", "NEIGHBOURS", "EIA_RULE", "build_table", "simulate_trade", "simulate_baseline", "run_neighbours",
                 "twin_candidates", "gate_delta", "gate_verdict", "load_raw", "guard_frame", "lock_simulator", "outcome_blind",
                 "block_bootstrap_t", "eia_fallback_calendar", "calendar_document", "held_contracts", "trend_state"):
        assert getattr(ft, name) is getattr(v1, name), name
    assert (ft.CALENDAR_REL, ft.RAW_REL, ft.DATA_START, ft.DATA_END_EXCLUSIVE, ft.SLEEVE) == (
        v1.CALENDAR_REL, v1.RAW_REL, "2010-06-06", "2021-06-30T21:00:00Z", "B")
    with pytest.raises(AttributeError):
        ft.no_such_name
    assert len(ft.DEGRADED) == 19 == len(set(ft.DEGRADED)) and list(ft.DEGRADED) == sorted(ft.DEGRADED)
    assert ft.LIMITS == {"full_window_usd": 26.50, "delivered_quoted_usd": 7.73, "remaining_usd": 18.77}
    assert round(ft.LIMITS["full_window_usd"] - ft.LIMITS["delivered_quoted_usd"], 2) == ft.LIMITS["remaining_usd"]
    assert list(ft.ADOPTED) == ["2010-06-06", "2011-01-01", "2012-01-01", "2013-01-01"]
    assert all(len(c["sha256"]) == 64 == len(c["v1_receipt_event_id"]) and c["bytes"] > 0 for c in ft.ADOPTED.values())


def test_vendor_flagged_dates_are_the_only_calendar_change():
    start, end = date(2010, 6, 6), date(2021, 6, 30)
    days = [start + timedelta(k) for k in range((end - start).days + 1)]
    changed = [d.isoformat() for d in days if ft.non_decision_reason(d) != v1.non_decision_reason(d)]
    weekdays = [d for d in ft.DEGRADED if date.fromisoformat(d).weekday() < 5]
    assert changed == weekdays and len(weekdays) == 17
    assert all(ft.non_decision_reason(date.fromisoformat(d)) == ft.DEGRADED_REASON for d in weekdays)
    assert ft.non_decision_reason(date(2014, 6, 15)) == ft.non_decision_reason(date(2018, 10, 21)) == "weekend"   # the two Sundays
    assert ft.non_decision_reason(date(2014, 6, 16)) is None and ft.non_decision_reason(date(2020, 4, 21)) == "April 2020 negative-price dates"
    decision = lambda reason: sum(reason(d) is None for d in days)
    assert (decision(v1.non_decision_reason), decision(ft.non_decision_reason)) == (2745, 2728)


# --- the engine on bars that hold listed dates --------------------------------------------------------------------------

def test_listed_dates_give_no_signal_and_keep_their_bars_in_the_state(flagged14, flagged17):
    for w, dates in ((flagged14, ["2014-06-11", "2014-06-12", "2014-06-13", "2014-09-22", "2014-09-23", "2014-09-24", "2014-09-25"]),
                     (flagged17, ["2017-11-13"])):
        a, b, idx = w["a"], w["b"], w["idx"]
        assert [str(b.dates[k]) for k in idx] == dates and all(a.reasons[k] is None for k in idx)
        assert a.eligible[idx].any() and a.session_ok[idx].all()                     # v1 would have decided on them
        assert not b.eligible[idx].any() and not b.session_ok[idx].any() and not b.signal[idx].any() and not b.clean[idx].any()
        assert (b.cnt_v[idx] == -1).all() and (b.cnt_m[idx] == -1).all()
        assert [r for k, r in enumerate(b.reasons) if k not in idx] == [r for k, r in enumerate(a.reasons) if k not in idx]
        # the bars are kept: every bar, trend, risk-unit and held-contract value is v1's on every date
        for name in STATE:
            assert np.array_equal(getattr(a, name), getattr(b, name), equal_nan=True), name
        assert w["p1"].rolls == w["p2"].rolls and np.array_equal(w["p1"].offset, w["p2"].offset)
        assert all(np.array_equal(x, y) for x, y in zip(w["p1"].h1 + w["p1"].h4, w["p2"].h1 + w["p2"].h4))
        assert set(w["p1"].minutes) == set(w["p2"].minutes)
        # eligible-session counts fall by one for each listed date already passed
        assert np.array_equal(a.prior_ok - b.prior_ok, np.searchsorted(np.array(idx), np.arange(len(a.dates)), side="left"))
    assert flagged17["a"].signal[flagged17["idx"]].sum() == 1                          # a v1 signal that v2 does not take
    s0 = ft.stage0(flagged14["b"], roll_bounds=None)
    assert s0["id"] == ft.ID and s0["sessions"]["non_decision_dates_by_reason"][ft.DEGRADED_REASON] == 7
    assert s0["sessions"]["decision_dates"] == v1.stage0(flagged14["a"], roll_bounds=None)["sessions"]["decision_dates"] - 7


def test_listed_dates_leave_the_rank_history(flagged14):
    a, b, idx = flagged14["a"], flagged14["b"], set(flagged14["idx"])
    checked = 0
    for j in (0, 20, 40, 54):
        e2, e1 = np.flatnonzero(b.eligible[:, j]), np.flatnonzero(a.eligible[:, j])
        for i in e2[(e2 > max(idx)) & (b.cnt_v[e2, j] >= 0)][:25]:
            prev2 = e2[np.searchsorted(e2, i) - 40:np.searchsorted(e2, i)]
            prev1 = e1[np.searchsorted(e1, i) - 40:np.searchsorted(e1, i)]
            assert len(prev2) == 40 and not set(prev2.tolist()) & idx and set(prev1.tolist()) & idx    # v1's window held them
            assert b.cnt_v[i, j] == (b.v30[prev2, j] < b.v30[i, j]).sum()
            assert b.cnt_m[i, j] == (np.abs(b.m30[prev2, j]) < abs(b.m30[i, j])).sum()
            checked += 1
    assert checked == 100


def test_listed_dates_are_never_twins(flagged14, flagged17):
    for w in (flagged14, flagged17):
        idx = set(w["idx"])
        assert sum(1 for v in w["a"].twins.values() if v and set(v) & idx) >= 2       # v1 would have used them
        assert w["b"].twins and not any(set(v) & idx for v in w["b"].twins.values() if v)
        for (i, j), cands in w["b"].twins.items():
            assert cands is None or all(k < i and w["b"].eligible[k, j] and w["b"].D[k, j] == w["b"].D[i, j] for k in cands)
        result = ft.run_discovery(w["p2"], w["b"])
        assert result["id"] == ft.ID and result["counts"]["tested_signals"] == len(ft.tested_signals(w["b"])) > 50
        assert not {x["date_index"] for x in result["ledger"]} & idx


def test_signals_are_v1s_except_where_a_listed_date_is_in_the_history(flagged14, flagged17):
    # before the first listed date nothing differs, signals and twins included
    a, b, first = flagged17["a"], flagged17["b"], flagged17["idx"][0]
    for name in t1.FIELDS + ("prior_ok",):
        assert np.array_equal(getattr(a, name)[:first], getattr(b, name)[:first], equal_nan=True), name
    assert {k: v for k, v in a.twins.items() if k[0] < first} == {k: v for k, v in b.twins.items() if k[0] < first}
    assert a.clean[:first].sum() == 59
    # after it, the 40-session rank windows hold the date for a while, so signals can differ; they are v1's again once
    # every slot's window has passed the last listed date
    a, b, last = flagged14["a"], flagged14["b"], flagged14["idx"][-1]
    settled = 0
    for j in range(len(SLOTS)):
        e = np.flatnonzero(b.eligible[:, j])
        settled = max(settled, int(e[np.searchsorted(e, last + 1) + 40]))
    assert last < settled < len(a.dates) - 40 and (b.prior_ok[settled] >= v1.PARAMS.eval_warmup)
    for name in ("eligible", "cnt_v", "cnt_m", "signal", "clean"):
        assert np.array_equal(getattr(a, name)[settled:], getattr(b, name)[settled:]), name
    assert a.clean[settled:].sum() >= 10
    assert not np.array_equal(a.signal[:settled], b.signal[:settled]) and not np.array_equal(a.cnt_v[:settled], b.cnt_v[:settled])


def test_v2_is_v1_on_bars_with_no_listed_date():
    minute = v1.synthetic_minutes(seed=1, sessions=330)                                # 2012-01-03..2013-04-08
    w = both(minute)
    assert w["idx"] == [] and w["p1"].reasons == w["p2"].reasons
    for name in t1.FIELDS + ("prior_ok", "session_ok"):
        assert np.array_equal(getattr(w["a"], name), getattr(w["b"], name), equal_nan=True), name
    assert w["a"].twins == w["b"].twins and len(v1.tested_signals(w["b"])) == 69
    r1, r2 = v1.run_discovery(w["p1"], w["a"]), ft.run_discovery(w["p2"], w["b"])
    assert (r1.pop("id"), r2.pop("id")) == (v1.ID, ft.ID) and json.dumps(v1.jsonable(r1)) == json.dumps(v1.jsonable(r2))
    s1, s2 = v1.stage0(w["a"], roll_bounds=None), ft.stage0(w["b"], roll_bounds=None)
    assert (s1.pop("id"), s2.pop("id")) == (v1.ID, ft.ID) and s1 == s2


CUTS = [(117, 630), (188, 660), (191, 540), (205, 600), (250, 810)]     # after, on and around the listed dates


@pytest.mark.parametrize("i,slot", CUTS)
def test_no_look_ahead_with_listed_dates_in_the_bars(flagged14, i, slot):
    full = flagged14["b"]
    cut, noisy = t1.cut_and_perturbed(flagged14["minute"], full, i, slot)
    t1.assert_same_up_to(full, build2(cut), i, slot)
    changed = build2(noisy)
    t1.assert_same_up_to(full, changed, i, slot)
    assert not np.array_equal(full.v30[i + 1:], changed.v30[i + 1:]) and not np.array_equal(full.held[i + 1:], changed.held[i + 1:])
    assert [r for r in changed.reasons[:i + 1]] == full.reasons[:i + 1]                 # the calendar reads the date alone


def test_the_look_ahead_test_still_catches_a_planted_leak(flagged14, monkeypatch):
    t1._rank_with_today(monkeypatch)                   # a rank window that slides one session ahead, in v1's code
    full, caught = build2(flagged14["minute"]), 0
    for i, slot in CUTS:
        cut, noisy = t1.cut_and_perturbed(flagged14["minute"], full, i, slot)
        try:
            t1.assert_same_up_to(full, build2(cut), i, slot)
            t1.assert_same_up_to(full, build2(noisy), i, slot)
        except AssertionError:
            caught += 1
    assert caught >= 1


def test_stage0_still_cannot_reach_the_simulator(flagged14, monkeypatch, tmp_path):
    monkeypatch.setattr(v1, "_SIM_LOCKED", False)
    blind = ft.prepare(flagged14["minute"], with_minutes=False)
    table = ft.build_table(blind, t1.eia_rows(blind))
    assert blind.minutes == {} and blind.has_minutes is False and blind.reasons == flagged14["p2"].reasons
    with pytest.raises(v1.OutcomeBlindViolation):
        ft.run_discovery(blind, table)
    reached = []
    for name in SIMULATOR:
        monkeypatch.setattr(v1, name, lambda *a, _n=name, **k: reached.append(_n))
    assert ft.stage0(table, roll_bounds=None) == ft.stage0(flagged14["b"], roll_bounds=None) and reached == []
    monkeypatch.undo()
    monkeypatch.setattr(v1, "_SIM_LOCKED", False)
    with ft.outcome_blind():
        with pytest.raises(v1.OutcomeBlindViolation):
            ft.run_discovery(flagged14["p2"], flagged14["b"])
    # neither stage-0 script names the simulator, and the v2 script is v1's code: it locks before reading anything
    for name in ("flowtrend_cl_v2_stage0", "flowtrend_cl_stage0"):
        names = {n.attr if isinstance(n, ast.Attribute) else getattr(n, "id", None)
                 for n in ast.walk(ast.parse((ROOT / "scripts/research" / f"{name}.py").read_text()))}
        assert not names & set(SIMULATOR)
    stage0 = t1.script("flowtrend_cl_v2_stage0")
    assert stage0.base.ft is ft and stage0.main is stage0.base.main and stage0.base.OUT.name == "STAGE0_v2.json"
    assert stage0.main(["--synthetic", "--out", str(tmp_path / "s0"), "--sessions", "260"]) == 0
    assert json.loads((tmp_path / "s0/STAGE0_SYNTHETIC.json").read_text())["id"] == ft.ID
    with pytest.raises(v1.OutcomeBlindViolation):                                       # the process stays locked
        ft.simulate_trade(t1.mins((600, 1000, 1000, 1000, 1000)), 600, 1, 1000, 50)
    with pytest.raises(v1.OutcomeBlindViolation):
        ft.run_discovery(flagged14["p2"], flagged14["b"])


# --- the warning rule ---------------------------------------------------------------------------------------------------

def test_warning_rule():
    rule = ft.warning_refusal
    assert REAL_2014.startswith('["Warning: The streaming request contained one or more days which have reduced quality: '
                                '2014-06-11 (degraded), 2014-06-12 (degraded), 2014-06-13 (degraded)... See: https://databento.com/docs/api-refer')
    assert rule(200, REAL_2014, *C2014) is None                                         # the answer v1 refused
    assert rule(200, None, *C2014) is None and rule(200, None, *C2011) is None
    assert rule(200, json.dumps([json.loads(REAL_2014)[0], json.loads(quality(["2014-09-22"]))[0]]), *C2014) is None
    assert rule(200, quality(["2020-06-30", "2020-07-01"]), "2020-01-01", "2021-01-01") is None
    assert rule(206, None, *C2014) == "HTTP 206" and rule(206, REAL_2014, *C2014) == "HTTP 206" and rule(500, None, *C2011) == "HTTP 500"
    assert "not the vendor's reduced-quality-days warning" in rule(200, json.dumps(["Warning: partial data"]), *C2014)
    assert "2014-06-16, which is not in the frozen degraded list" in rule(200, quality(["2014-06-11", "2014-06-16"]), *C2014)
    assert "no frozen degraded day" in rule(200, quality(["2014-06-11"]), *C2011)       # a quality warning on the 2011 chunk
    assert "no frozen degraded day" in rule(200, quality(["2020-07-01"]), *C2021)
    assert "2011-03-04, which is not in the frozen degraded list" in rule(200, quality(["2011-03-04"]), *C2011)
    two = json.dumps([json.loads(REAL_2014)[0], "Warning: The request was truncated"])
    assert "not the vendor's reduced-quality-days warning" in rule(200, two, *C2014)    # two warnings, one unknown
    assert "not the vendor's" in rule(200, json.dumps(["Note. " + json.loads(REAL_2014)[0]]), *C2014)   # must BEGIN with the text
    for header in ("", "[]", "Warning: " + ft.WARNING_PREFIX, json.dumps(json.loads(REAL_2014)[0]), json.dumps([1]),
                   json.dumps({"w": json.loads(REAL_2014)[0]}), REAL_2014[:-1]):
        assert rule(200, header, *C2014) == "the x-warning header is not a JSON list of warning texts", header
    assert ft.degraded_days_in(*C2014) == list(ft.DEGRADED[:8]) and ft.degraded_days_in(*C2011) == ft.degraded_days_in(*C2021) == []
    assert ft.degraded_days_in("2018-01-01", "2019-01-01") == ["2018-10-21"]
    assert ft.degraded_days_in("2020-07-01", "2020-07-01T21:00:00Z") == ["2020-07-01"] and ft.degraded_days_in("2020-06-01", "2020-06-30") == []


class FakeResponse:
    def __init__(self, status_code=200, headers=None, body=(b"ts_event,open\n", b"row\n")):
        self.status_code, self.headers, self.body, self.read, self.closed = status_code, headers or {}, body, False, False

    def iter_content(self, size):
        self.read = True
        yield from self.body

    def close(self):
        self.closed = True


def test_download_keeps_a_chunk_only_under_the_warning_rule(tmp_path, monkeypatch):
    fetch = t1.script("flowtrend_cl_v2_fetch")
    monkeypatch.setattr(fetch.requests, "get", lambda *a, **k: (_ for _ in ()).throw(AssertionError("network call")))
    sent, answer = [], {}
    monkeypatch.setattr(fetch.requests, "post", lambda url, **kwargs: sent.append((url, kwargs)) or answer["r"])
    target = tmp_path / "ohlcv-1m_2014-01-01_2015-01-01.csv"
    for response in (FakeResponse(206), FakeResponse(206, {"x-warning": REAL_2014}), FakeResponse(500),
                     FakeResponse(200, {"x-warning": json.dumps(["Warning: partial data"])}),
                     FakeResponse(200, {"x-warning": quality(["2014-06-11", "2014-07-01"])}),
                     FakeResponse(200, {"x-warning": "Warning: not json"})):
        answer["r"] = response
        with pytest.raises(SystemExit, match="nothing was kept"):
            fetch.download_chunk("k", *C2014, target)
        assert response.read is False and response.closed and list(tmp_path.iterdir()) == []      # not a byte written
    answer["r"] = FakeResponse(200, {"x-warning": REAL_2014})
    with pytest.raises(SystemExit, match="no frozen degraded day.*nothing was kept"):
        fetch.download_chunk("k", *C2011, tmp_path / "x.csv")
    answer["r"] = FakeResponse(200, {"x-warning": REAL_2014})
    got = fetch.download_chunk("k", *C2014, target)
    assert target.read_bytes() == b"ts_event,open\nrow\n" and list(tmp_path.iterdir()) == [target]
    assert got == {"bytes": 18, "sha256": hashlib.sha256(target.read_bytes()).hexdigest(), "http_status": 200, "x_warning": REAL_2014}
    url, kwargs = sent[-1]
    assert url.endswith("/timeseries.get_range") and kwargs["stream"] is True
    assert kwargs["data"] == {"dataset": "GLBX.MDP3", "symbols": "CL.v.0,CL.v.1", "schema": "ohlcv-1m", "start": "2014-01-01",
                              "end": "2015-01-01", "stype_in": "continuous", "encoding": "csv", "compression": "none",
                              "pretty_px": "true", "pretty_ts": "true", "map_symbols": "true"}


# --- the fetch: adoption, limits, order of refusals ---------------------------------------------------------------------

def registration(digest="abc", strategy=None):
    return {"event_type": "experiment_registration", "strategy_id": strategy or ft.ID, "spec_sha256": digest}


def decision(name, **payload):
    return {"event_type": "research_decision", "name": name, "payload": payload}


def receipt(acquisition, start, name, sha, size=0, event_id="e"):
    return {"event_type": "dataset_acquisition_receipt", "name": f"{acquisition}-{start}", "event_id": event_id,
            "payload": {"acquisition": acquisition, "file": name, "sha256": sha, "bytes": size}}


class Desk:
    """A fetch script wired to a temporary raw folder, a fake registry, a fake quote and fake vendor answers."""

    def __init__(self, tmp_path, monkeypatch):
        self.fetch = fetch = t1.script("flowtrend_cl_v2_fetch")
        self.folder, self.recorded, self.posts, self.usd = tmp_path / "raw", [], [], {}
        self.folder.mkdir()
        self.chunks = list(fetch.base.CHUNKS)
        self.names = [fetch.base.file_name(s, e) for s, e in self.chunks]
        adopted = {}
        self.rows = [registration(), {"event_type": "dataset_acquisition_registration", "name": ft.ACQUISITION, "event_id": "acq",
                                      "payload": {"spec_sha256": "abc"}}]
        for (start, _), name in zip(self.chunks[:4], self.names):
            body = f"delivered {start}\n".encode()
            (self.folder / name).write_bytes(body)
            adopted[start] = {"file": name, "bytes": len(body), "sha256": hashlib.sha256(body).hexdigest(),
                              "v1_receipt_event_id": f"v1-{start}"}
            self.rows.append(receipt(ft.ADOPTED_FROM, start, name, adopted[start]["sha256"], len(body), f"v1-{start}"))
        self.answers = {s: FakeResponse(200, {"x-warning": quality(ft.degraded_days_in(s, e))} if ft.degraded_days_in(s, e) else None,
                                        body=(f"bars {s}\n".encode(),)) for s, e in self.chunks}
        self.price(1.0, 2.0)
        monkeypatch.setattr(ft, "ADOPTED", adopted)
        monkeypatch.setattr(ft, "verify_pins", lambda root: ({"data": {"chunk_files": self.names}}, "abc"))
        monkeypatch.setattr(fetch, "read_approval", lambda: "Owner: approve the v2 purchase")
        monkeypatch.setattr(fetch, "EVIDENCE", tmp_path / "cost_v2.json")
        monkeypatch.setattr(fetch.base, "key", lambda: "k")
        monkeypatch.setattr(fetch.base, "quote", lambda k: {
            "rows": [{"start": s, "end": e, "usd": self.usd[s], "records": 10} for s, e in self.chunks],
            "total_usd": round(sum(self.usd.values()), 4)})
        monkeypatch.setattr(fetch.requests, "get", lambda *a, **k: (_ for _ in ()).throw(AssertionError("network call")))
        monkeypatch.setattr(fetch.requests, "post", lambda url, **kw: self.posts.append(kw["data"]["start"]) or self.answers[kw["data"]["start"]])

    def price(self, delivered, remaining, last=None):
        self.usd = {s: (delivered if k < 4 else remaining) for k, (s, _) in enumerate(self.chunks)}
        if last is not None:
            self.usd[self.chunks[-1][0]] = last

    def run(self, rows=None):
        return self.fetch.fetch(rows=self.rows if rows is None else rows, folder=self.folder,
                                record=lambda kind, name, payload, source: self.recorded.append((kind, name, payload, source)))

    def quiet(self):
        return self.posts == [] and self.recorded == [] and sorted(f.name for f in self.folder.iterdir()) == self.names[:4]


def test_fetch_refuses_before_any_request_or_registry_write(tmp_path, monkeypatch):
    desk = Desk(tmp_path, monkeypatch)
    fetch = desk.fetch
    assert fetch.PURCHASE_APPROVAL is None and fetch.base.ft is ft and len(desk.chunks) == 12
    with pytest.raises(SystemExit, match="not approved"):                               # the shipped file's own line is None
        fetch.base.read_approval(ROOT / ft.FETCH_REL)
    v1_rows = [registration(strategy=v1.ID), {**desk.rows[1], "name": v1.ACQUISITION}] + desk.rows[2:]
    for rows, message in ((desk.rows[1:], "not registered"), (v1_rows, "not registered"),            # v1's registration is not v2's
                          ([registration("other")] + desk.rows[1:], "not registered"),
                          ([desk.rows[0]] + v1_rows[1:], "acquisition row"),                             # nor is v1's acquisition row
                          ([desk.rows[0], {**desk.rows[1], "payload": {"spec_sha256": "other"}}] + desk.rows[2:], "acquisition row"),
                          (desk.rows[:5], "v1 receipt for the 2013-01-01 chunk"),                        # a v1 receipt is missing
                          (desk.rows[:5] + [{**desk.rows[5], "event_id": "another"}], "v1 receipt for the 2013-01-01 chunk"),
                          (desk.rows[:5] + [receipt(ft.ADOPTED_FROM, "2013-01-01", desk.names[3], "0" * 64, 21, "v1-2013-01-01")],
                           "v1 receipt for the 2013-01-01 chunk"),
                          (desk.rows + [desk.rows[5]], "v1 receipt for the 2013-01-01 chunk")):
        with pytest.raises(SystemExit, match=message):
            desk.run(rows)
        assert desk.quiet()
    monkeypatch.setattr(fetch.base, "CHUNKS", desk.chunks[:-1] + [("2021-01-01", "2021-07-01")])
    with pytest.raises(SystemExit, match="frozen window"):
        desk.run()
    monkeypatch.setattr(fetch.base, "CHUNKS", desk.chunks)
    monkeypatch.setattr(ft, "verify_pins", lambda root: ({"data": {"chunk_files": desk.names[:-1] + ["other.csv"]}}, "abc"))
    with pytest.raises(SystemExit, match="frozen chunk files"):
        desk.run()
    monkeypatch.setattr(ft, "verify_pins", lambda root: (_ for _ in ()).throw(SystemExit("refused: pins")))
    with pytest.raises(SystemExit, match="refused: pins"):
        desk.run()
    monkeypatch.setattr(fetch, "read_approval", lambda: fetch.base.read_approval(ROOT / ft.FETCH_REL))
    with pytest.raises(SystemExit, match="not approved"):
        desk.run()
    assert desk.quiet() and not fetch.EVIDENCE.exists()


def test_adoption_is_by_hash_and_sends_no_request(tmp_path, monkeypatch):
    desk = Desk(tmp_path, monkeypatch)
    delivered = desk.folder / desk.names[1]
    original = delivered.read_bytes()
    delivered.write_bytes(original.replace(b"delivered", b"DELIVERED"))                   # same size, another hash
    with pytest.raises(SystemExit, match=f"{desk.names[1]} differs from its v1 receipt"):
        desk.run()
    delivered.write_bytes(original + b"x")
    with pytest.raises(SystemExit, match="differs from its v1 receipt"):
        desk.run()
    delivered.unlink()
    with pytest.raises(SystemExit, match="differs from its v1 receipt"):
        desk.run()
    assert desk.posts == [] and desk.recorded == []
    delivered.write_bytes(original)
    stray = desk.folder / desk.names[6]
    stray.write_bytes(b"no receipt\n")                                                    # a file nobody receipted
    with pytest.raises(SystemExit, match="do not both exist"):
        desk.run()
    stray.unlink()
    with pytest.raises(SystemExit, match="do not both exist"):                           # a v2 receipt without its file
        desk.run(desk.rows + [receipt(ft.ACQUISITION, "2016-01-01", desk.names[6], "0" * 64)])
    assert desk.quiet()
    # the eight other chunks already bought: the four are adopted and nothing is requested
    bought = []
    for (start, _), name in list(zip(desk.chunks, desk.names))[4:]:
        (desk.folder / name).write_bytes(b"bought\n")
        bought.append(receipt(ft.ACQUISITION, start, name, hashlib.sha256(b"bought\n").hexdigest()))
    assert desk.run(desk.rows + bought) == 0 and desk.posts == []
    assert [name for _, name, _, _ in desk.recorded] == [f"{ft.ACQUISITION}-{s}" for s, _ in desk.chunks[:4]]
    for (kind, _, payload, source), (start, frozen) in zip(desk.recorded, ft.ADOPTED.items()):
        assert kind == "dataset_acquisition_receipt" and source == "scripts/research/flowtrend_cl_v2_fetch.py"
        assert payload["adopted_from"] == "DATA-DATABENTO-CL-FLOWTREND-DISC-v1" and payload["downloaded"] is False
        assert (payload["sha256"], payload["bytes"], payload["adopted_receipt_event_id"], payload["file"]) == (
            frozen["sha256"], frozen["bytes"], f"v1-{start}", frozen["file"])
        assert (payload["acquisition"], payload["for"], payload["acquisition_event_id"]) == (ft.ACQUISITION, ft.ID, "acq")
        assert payload["approval"] == "Owner: approve the v2 purchase" and "http_status" not in payload


def test_fetch_limits(tmp_path, monkeypatch):
    desk = Desk(tmp_path, monkeypatch)
    desk.price(1.0, 2.35, last=2.33)                                                     # 7 x 2.35 + 2.33 = 18.78
    with pytest.raises(SystemExit, match=r"eight remaining chunks \$18.78 is above the limit \$18.77"):
        desk.run()
    desk.price(2.5, 2.0, last=2.51)                                                      # 10.00 + 16.51 = 26.51, remaining within
    with pytest.raises(SystemExit, match=r"full-window quote \$26.51 is above the limit \$26.50"):
        desk.run()
    assert desk.quiet() and not desk.fetch.EVIDENCE.exists()
    desk.price(1.9325, 2.35, last=2.32)                                                  # 7.73 + 18.77 = 26.50: at both limits
    assert desk.run() == 0 and len(desk.recorded) == 12 and len(desk.posts) == 8
    saved = json.loads(desk.fetch.EVIDENCE.read_text())
    assert (saved["total_usd"], saved["remaining_usd"], saved["limit_usd"], saved["limit_remaining_usd"]) == (26.5, 18.77, 26.5, 18.77)


def test_fetch_adopts_four_and_downloads_eight(tmp_path, monkeypatch):
    desk = Desk(tmp_path, monkeypatch)
    desk.answers["2016-01-01"] = FakeResponse(200, {"x-warning": quality(["2014-06-11"])})    # a quality warning, no listed day
    with pytest.raises(SystemExit, match="2016-01-01: a reduced-quality warning on a chunk with no frozen degraded day"):
        desk.run()
    assert desk.posts == ["2014-01-01", "2015-01-01", "2016-01-01"] and len(desk.recorded) == 6
    assert sorted(f.name for f in desk.folder.iterdir()) == desk.names[:6]               # nothing kept of the refused chunk
    # the next attempt starts from the registry as it now stands: nothing is adopted or downloaded twice
    rows = desk.rows + [{"event_type": kind, "name": name, "event_id": name, "payload": payload} for kind, name, payload, _ in desk.recorded]
    desk.answers["2016-01-01"] = FakeResponse(200, body=(b"bars 2016-01-01\n",))
    desk.posts.clear()
    assert desk.run(rows) == 0
    assert desk.posts == [s for s, _ in desk.chunks[6:]] and len(desk.recorded) == 12
    assert sorted(f.name for f in desk.folder.iterdir()) == desk.names
    by_start = {payload["start"]: payload for _, _, payload, _ in desk.recorded}
    assert list(by_start) == [s for s, _ in desk.chunks] and [p["downloaded"] for p in by_start.values()] == [False] * 4 + [True] * 8
    warned = {s for s, p in by_start.items() if p.get("x_warning")}
    assert warned == {"2014-01-01", "2017-01-01", "2018-01-01", "2019-01-01", "2020-01-01"}
    for start, payload in list(by_start.items())[4:]:
        body = f"bars {start}\n".encode()
        assert (payload["sha256"], payload["bytes"], payload["http_status"]) == (hashlib.sha256(body).hexdigest(), len(body), 200)
        assert payload["x_warning"] == desk.answers[start].headers.get("x-warning")       # the full warning text, or None
        assert payload["frozen_degraded_days_in_chunk"] == ft.degraded_days_in(payload["start"], payload["end"])
        assert payload["quoted_usd"] == 2.0 and "adopted_from" not in payload
    assert by_start["2014-01-01"]["x_warning"].count("(degraded)") == 3 and len(by_start["2014-01-01"]["frozen_degraded_days_in_chunk"]) == 8
    # the receipts now satisfy the raw check, which v1's receipts alone never do
    root = tmp_path / "root"
    (root / ft.SPEC_REL).parent.mkdir(parents=True)
    (root / ft.SPEC_REL).write_text(json.dumps({"data": {"chunk_files": desk.names}}))
    (root / ft.RAW_REL).parent.mkdir(parents=True)
    desk.folder.rename(root / ft.RAW_REL)
    final = [{"event_type": kind, "name": name, "payload": payload} for kind, name, payload, _ in desk.recorded]
    assert set(ft.verify_raw(root, desk.rows + final)) == set(desk.names)
    with pytest.raises(SystemExit, match="do not match the acquisition receipts"):
        ft.verify_raw(root, desk.rows)


# --- real paths: registration, pins, receipts and stage 0 under the v2 names ---------------------------------------------

def test_real_paths_refuse_without_v2_registration_pins_receipts_or_stage0(tmp_path, monkeypatch):
    import src.research.experiment_registry as registry
    monkeypatch.setattr(v1, "_SIM_LOCKED", False)
    stage0, run = t1.script("flowtrend_cl_v2_stage0"), t1.script("flowtrend_cl_v2_run")
    assert run.base.ft is ft and run.base.OUT.name == "run_v2" and run.base.SOURCE.endswith("flowtrend_cl_v2_run.py")
    for module in (stage0, run):                       # nothing below may touch the repository's own folders
        monkeypatch.setattr(module.base, "ROOT", tmp_path)
        monkeypatch.setattr(module.base, "OUT", tmp_path / "out" / module.base.OUT.name)
    opened = []

    class Reached(Exception):
        pass

    def load_raw(*a, **k):
        opened.append(a)
        raise Reached
    monkeypatch.setattr(ft, "load_raw", load_raw)
    monkeypatch.setattr(registry, "read_registry", lambda: (_ for _ in ()).throw(AssertionError("registry read")))
    # 1. no frozen v2 spec
    for module in (stage0, run):
        with pytest.raises(SystemExit, match="SPEC_v2.json does not exist"):
            module.real()
    # 2. pins fine; v1's registration, or v2 against another spec hash, is not a v2 registration
    monkeypatch.setattr(ft, "verify_pins", lambda root: ({"calendar": {"sha256": "c"}}, "abc"))
    for rows in ([], [registration(strategy=v1.ID)], [registration("other")]):
        monkeypatch.setattr(registry, "read_registry", lambda rows=rows: rows)
        for module in (stage0, run):
            with pytest.raises(SystemExit, match="FLOWTREND-CL-v2 is not registered"):
                module.real()
    # 3. the run needs a recorded v2 stage-0 result that permits it; v1's names do not count
    for extra, message in (([], "no recorded stage-0 result"),
                           ([decision(v1.STAGE0_EVENT, verdict="RUN")], r"no recorded stage-0 result \(FLOWTREND-CL-v2-STAGE0\)"),
                           ([decision(ft.STAGE0_EVENT, verdict="WITHDRAW")], "not permitted"),
                           ([decision(ft.STAGE0_EVENT, verdict="STOP_ROLL_COUNT_OUT_OF_RANGE")], "not permitted"),
                           ([decision(ft.STAGE0_EVENT, verdict="OWNER_DECIDES")], "not permitted"),
                           ([decision(ft.STAGE0_EVENT, verdict="OWNER_DECIDES"), decision(v1.STAGE0_OWNER_GO)], "not permitted")):
        monkeypatch.setattr(registry, "read_registry", lambda rows=[registration(), *extra]: rows)
        with pytest.raises(SystemExit, match=message):
            run.real()
    assert ft.run_permitted([decision(ft.STAGE0_EVENT, verdict="RUN")])["payload"]["verdict"] == "RUN"
    assert ft.run_permitted([decision(ft.STAGE0_EVENT, verdict="OWNER_DECIDES"), decision(ft.STAGE0_OWNER_GO)])
    # 4. stage 0 is recorded once
    monkeypatch.setattr(registry, "read_registry", lambda: [registration(), decision(ft.STAGE0_EVENT, verdict="RUN")])
    with pytest.raises(SystemExit, match="already recorded"):
        stage0.real()
    # 5. every frozen chunk needs its v2 receipt and its file
    names = [f"ohlcv-1m_{y}.csv" for y in range(2010, 2022)]
    raw, shas = tmp_path / ft.RAW_REL, {}
    raw.mkdir(parents=True)
    for name in names:
        (raw / name).write_bytes(name.encode())
        shas[name] = hashlib.sha256(name.encode()).hexdigest()
    state = {"rows": [registration()]}
    monkeypatch.setattr(registry, "read_registry", lambda: state["rows"])
    with pytest.raises(SystemExit, match="SPEC_v2.json does not exist"):
        stage0.real()
    (tmp_path / ft.SPEC_REL).parent.mkdir(parents=True)
    (tmp_path / ft.SPEC_REL).write_text(json.dumps({"data": {"chunk_files": names}}))
    v2 = [receipt(ft.ACQUISITION, name[9:13], name, shas[name]) for name in names]
    hashed = []
    monkeypatch.setattr(v1, "sha", lambda path: hashed.append(Path(path).name) or hashlib.sha256(Path(path).read_bytes()).hexdigest())
    for rows, message in (([], "12 files, 0 v2 receipts, 12 frozen chunks"),
                          ([receipt(v1.ACQUISITION, n[9:13], n, shas[n]) for n in names], "12 files, 0 v2 receipts"),   # v1's receipts
                          (v2[:4], "12 files, 4 v2 receipts"), (v2[:-1], "12 files, 11 v2 receipts"),
                          (v2 + [receipt(ft.ACQUISITION, "2022", "ohlcv-1m_2022.csv", "0" * 64)], "13 v2 receipts")):
        state["rows"] = [registration(), *rows]
        with pytest.raises(SystemExit, match=message):
            stage0.real()
    (raw / names[-1]).unlink()
    state["rows"] = [registration(), *v2]
    with pytest.raises(SystemExit, match="11 files, 12 v2 receipts"):                    # a partly bought window
        stage0.real()
    assert hashed == []                                                                  # a refusal on names reads no file
    (raw / names[-1]).write_bytes(b"changed")
    with pytest.raises(SystemExit, match="differs from its v2 acquisition receipt"):
        stage0.real()
    assert opened == []
    (raw / names[-1]).write_bytes(names[-1].encode())
    with pytest.raises(Reached):                                                         # only now are the bars loaded
        stage0.real()
    assert len(opened) == 1 and opened[0] == (tmp_path / ft.RAW_REL,) and not (tmp_path / "out").exists()


def test_v2_pins_cover_both_fetch_scripts_and_v1s_calendar(tmp_path):
    files = {"src/research/flowtrend_cl.py": "engine\n", "src/research/flowtrend_cl_v2.py": "engine v2\n",
             v1.FETCH_REL: "a = 1\nPURCHASE_APPROVAL = 'Owner: approved the v1 purchase'\nb = 2\n",
             ft.FETCH_REL: "a = 1\nPURCHASE_APPROVAL = None\nb = 2\n", v1.CALENDAR_REL: "{}\n"}
    for rel, text in files.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text)
    with pytest.raises(SystemExit, match="SPEC_v2.json does not exist"):
        ft.verify_pins(tmp_path)
    pins = {rel: (v1.approval_normalised_sha(tmp_path / rel) if rel in ft.NORMALISED else v1.sha(tmp_path / rel))
            for rel in files if rel != v1.CALENDAR_REL}
    spec_path = tmp_path / ft.SPEC_REL
    spec_path.parent.mkdir(parents=True)
    spec_path.write_text(json.dumps({"code_sha256": pins, "calendar": {"sha256": v1.sha(tmp_path / v1.CALENDAR_REL)}}))
    spec_path.with_suffix(".sha256").write_text(f"{v1.sha(spec_path)}  SPEC_v2.json\n")
    assert ft.verify_pins(tmp_path)[1] == v1.sha(spec_path)
    for rel in ft.NORMALISED:                                   # the approval line of either fetch script may change, alone
        (tmp_path / rel).write_text("a = 1\nPURCHASE_APPROVAL = \"Owner 2026-12-09: 'approve'\"\nb = 2\n")
        assert ft.verify_pins(tmp_path)[1] == v1.sha(spec_path)
        (tmp_path / rel).write_text("a = 1\nPURCHASE_APPROVAL = None\nb = 3\n")
        with pytest.raises(SystemExit, match=f"{Path(rel).name} differs"):
            ft.verify_pins(tmp_path)
        (tmp_path / rel).write_text(files[rel])
    for rel in ("src/research/flowtrend_cl.py", "src/research/flowtrend_cl_v2.py"):
        (tmp_path / rel).write_text("changed\n")
        with pytest.raises(SystemExit, match=f"{rel} differs"):                          # v1's engine is pinned by v2 too
            ft.verify_pins(tmp_path)
        (tmp_path / rel).write_text(files[rel])
    (tmp_path / v1.CALENDAR_REL).write_text("{\"rows\": []}\n")
    with pytest.raises(SystemExit, match="calendar differs"):
        ft.verify_pins(tmp_path)
    (tmp_path / v1.CALENDAR_REL).write_text("{}\n")
    spec_path.write_text(json.dumps({"code_sha256": pins, "calendar": {"sha256": "x"}, "x": 1}))
    with pytest.raises(SystemExit, match="SPEC_v2.sha256"):
        ft.verify_pins(tmp_path)


def test_v2_scripts_on_synthetic_bars_give_v1s_figures(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(v1, "_SIM_LOCKED", False)
    args = ["--seed", "2", "--sessions", "260"]
    assert t1.script("flowtrend_cl_v2_run").main(["--synthetic", "--out", str(tmp_path / "v2"), *args]) == 0
    assert capsys.readouterr().out.startswith("Fills: ")
    assert t1.script("flowtrend_cl_run").main(["--synthetic", "--out", str(tmp_path / "v1"), *args]) == 0
    r1, r2 = (json.loads((tmp_path / v / "RESULT.json").read_text()) for v in ("v1", "v2"))
    assert (r1.pop("id"), r2.pop("id")) == (v1.ID, ft.ID) and r1 == r2 and r2["counts"]["filled"] > 0      # 2012-2013: no listed date
    assert (tmp_path / "v1/ledger.csv").read_bytes() == (tmp_path / "v2/ledger.csv").read_bytes()
    for name in ("flowtrend_cl_v2_run", "flowtrend_cl_v2_stage0"):
        with pytest.raises(SystemExit, match="outside the repository"):
            t1.script(name).main(["--synthetic", "--out", str(ROOT / "reports/research/flowtrend_cl/x")])


# --- the freeze ---------------------------------------------------------------------------------------------------------

RULE = ("sleeve", "partition", "hypothesis", "clock", "held_contract", "bars", "decision_slots", "ranks", "trend_D", "risk_unit",
        "spacing", "execution", "costs", "twins", "statistic", "baseline", "verdict", "run_report", "neighbours_report_only",
        "params", "n_trials", "calendar", "design_sources", "broker_execution_enabled")


def test_freeze_spec_is_v1s_rule_with_the_three_changes():
    freeze = t1.script("flowtrend_cl_v2_freeze")
    spec = json.loads(json.dumps(freeze.build_spec()))
    old = json.loads((ROOT / v1.SPEC_REL).read_text())
    assert v1.sha(ROOT / v1.SPEC_REL) == V1_SPEC_SHA256 == freeze.V1["spec_sha256"]
    # the research rule is v1's text, word for word
    for key in RULE:
        if key == "design_sources":
            assert spec[key][:len(old[key])] == old[key] and len(spec[key]) == len(old[key]) + 2
        else:
            assert spec[key] == old[key], key
    assert {k: v for k, v in spec["eia_fallback"].items() if k != "calendar_arithmetic"} == {
        k: v for k, v in old["eia_fallback"].items() if k != "calendar_arithmetic"}
    assert {**spec["stage0"], "record": None} == {**old["stage0"], "record": None}
    for key in ("per_trade_sd_R_assumed", "t_required", "even_chance_at_0_20R", "run_requirement", "superseded", "label", "gates_v3_G3"):
        assert spec["power"][key] == old["power"][key], key
    for key in ("vendor", "dataset", "schema", "symbols", "stype_in", "start", "end_exclusive", "folder", "format"):
        assert spec["data"][key] == old["data"][key], key
    assert spec["calendar"] == {"file": v1.CALENDAR_REL, "sha256": "1d281f2d5a8c6064b70d97b2bc08284c160aeb578f90a3a21dc3e5fc421059d7"}
    carried = lambda points: [p for k, p in enumerate(points[:18]) if k not in (12, 14)]      # 12 and 14 name the version
    assert carried(spec["open_points"]) == carried(old["open_points"]) and len(old["open_points"]) == 18 == len(spec["open_points"]) - 10
    assert all(p.startswith("v2: ") for p in spec["open_points"][18:]) and "forces a new version" in spec["open_points"][12]
    assert not any("FLOWTREND-CL-v1-STAGE0" in p for p in spec["open_points"]) and any(ft.STAGE0_OWNER_GO in p for p in spec["open_points"])
    # 3. identity
    assert (spec["id"], spec["version"], spec["registry_ids"]) == ("FLOWTREND-CL-v2", 2, ["FLOWTREND-CL-v2"])
    assert spec["stage0"]["record"] == "research_decision FLOWTREND-CL-v2-STAGE0" and spec["data"]["acquisition_id"] == ft.ACQUISITION
    assert "unregistered draft" in spec["status"] and "NOT approved" in spec["status"] and "has not approved v2" in spec["owner_instruction"]
    sup = spec["supersedes"]
    assert (sup["id"], sup["spec_sha256"]) == ("FLOWTREND-CL-v1", V1_SPEC_SHA256) and sup["registered"].startswith("2026-12-08")
    assert sup["run"].startswith("never") and "zero outcome trials" in sup["run"] and sup["to_be_recorded"].startswith("WITHDRAWN, NOT TESTED")
    assert "any x-warning header" in sup["reason"] and "reduced quality: 2014-06-11 (degraded)" in sup["reason"]
    assert sup["experiment_event_id"].startswith("f53abb58") and sup["acquisition_event_id"].startswith("2b22da6f")
    assert spec["red_team_review"]["reviewed_spec_sha256"] == old["red_team_review"]["reviewed_spec_sha256"]
    assert "red_team_review_v2_diff" not in spec and "not reviewed in this spec" in spec["red_team_review"]["scope"]
    assert set(spec["code_sha256"]) == set(freeze.CODE) and len(freeze.CODE) == 12
    assert {"src/research/flowtrend_cl.py", "src/research/flowtrend_cl_v2.py", "tests/test_flowtrend_cl.py", "tests/test_flowtrend_cl_v2.py",
            *(f"scripts/research/flowtrend_cl{v}_{s}.py" for v in ("", "_v2") for s in ("freeze", "fetch", "stage0", "run"))} == set(freeze.CODE)
    assert spec["code_sha256"]["src/research/flowtrend_cl.py"] == old["code_sha256"]["src/research/flowtrend_cl.py"]
    assert spec["code_sha256"][v1.FETCH_REL] == old["code_sha256"][v1.FETCH_REL]
    # 2. session calendar and the recomputed calendar-only arithmetic
    flagged = spec["session_calendar"]["vendor_degraded"]
    assert flagged["dates"] == list(ft.DEGRADED) and (flagged["count"], flagged["weekdays"], flagged["decision_dates_removed"]) == (19, 17, 17)
    assert flagged["already_non_decision"] == ["2014-06-15", "2018-10-21"]
    assert flagged["source"]["sha256"] == ft.CONDITION_SHA256 and flagged["source"]["queried"] == "2026-12-08"
    assert flagged["source"]["counts"] == {"available": 3447, "degraded": 19}
    assert "before any bar was read by the engine" in flagged["label"] and "Outcome-blind" in flagged["label"]
    assert "NOT excluded" in flagged["limit"] and "next trade date" in flagged["limit"]
    assert spec["session_calendar"]["not_decision_sessions"][:-1] == old["session_calendar"]["not_decision_sessions"]
    assert spec["session_calendar"]["note"] == old["session_calendar"]["note"]
    exact = spec["power"]["calendar_exact"]
    assert exact == spec["eia_fallback"]["calendar_arithmetic"] and old["power"]["calendar_exact"]["decision_dates_by_rule"] == 2745
    literal, wide = exact["variants"]["literal"], exact["variants"]["wide"]
    assert (exact["decision_dates_by_rule"], exact["decision_bars"], exact["expected_signals_before_eia"]) == (2728, 150_040, 602)
    assert (literal["decision_bars_removed"], literal["share_removed"], literal["expected_signals"], literal["expected_trades_at_80pct_fill"]) == (
        17_442, 0.1162, 532, 426)
    assert (wide["decision_bars_removed"], wide["expected_signals"], wide["expected_trades_at_80pct_fill"]) == (24_468, 504, 403)
    assert literal["holiday_week_thursdays_on_decision_dates"] == 82
    assert "2,728 decision dates by rule - 120 = 2,608 x 0.231 = 602 signals; 532 after the frozen (literal) EIA rule" in spec["power"]["expected"]
    assert "426 trades" in spec["power"]["expected"] and "429 trades" in spec["power"]["v1_calendar_exact"]
    # 1. acquisition
    data = spec["data"]
    assert data["adoption"]["chunks"] == ft.ADOPTED and data["adoption"]["adopted_from"] == v1.ACQUISITION
    assert len(data["chunk_files"]) == 12 and data["chunk_files"][:4] == [c["file"] for c in ft.ADOPTED.values()]
    assert data["chunk_files"][-1] == "ohlcv-1m_2021-01-01_2021-06-30T210000Z.csv"
    assert [c["source"] for c in data["chunks"]] == ["adopted from v1 by hash"] * 4 + ["to download"] * 8
    assert [c["start"] for c in data["chunks"] if c["frozen_degraded_days"]] == ["2014-01-01", "2017-01-01", "2018-01-01", "2019-01-01", "2020-01-01"]
    assert sum(len(c["frozen_degraded_days"]) for c in data["chunks"]) == 19
    purchase = data["purchase"]
    assert purchase["approved"] is False and purchase["limits"]["remaining_usd"] == 18.77 and purchase["limits"]["full_window_usd"] == 26.50
    assert purchase["chunk_kept_only_if"]["prefix"] == ft.WARNING_PREFIX and purchase["chunk_kept_only_if"]["http_status"] == 200
    assert "chunk_refused_on" not in purchase and "compression=none" in purchase["request"] and "unsent" in purchase["licence"]
    assert "twelve frozen chunk files" in data["guards"][2] and data["guards"][:2] + data["guards"][3:] == old["data"]["guards"][:2] + old["data"]["guards"][3:]
    assert data["labels"][:-1] == old["data"]["labels"] and "degraded" in data["labels"][-1]
    payload = freeze.acquisition_payload("abc")
    assert (payload["for"], payload["limit_usd"], payload["limit_remaining_usd"], payload["supersedes"]) == (ft.ID, 26.50, 18.77, v1.ACQUISITION)
    assert payload["adopted_chunks"] == ft.ADOPTED and "NOT approved" in payload["purchase"] and "flowtrend_cl_v2_fetch.py" in payload["purchase"]
    assert payload["end_exclusive"] == ft.DATA_END_EXCLUSIVE and "unsent" in payload["licence"]


def test_register_writes_two_rows_and_can_carry_the_diff_review(monkeypatch):
    import src.research.experiment_registry as registry
    from src.backtest.gold import registry_events as events
    freeze = t1.script("flowtrend_cl_v2_freeze")
    spec = json.loads(json.dumps(freeze.build_spec()))
    written = []
    monkeypatch.setattr(ft, "verify_pins", lambda root: (spec, "abc"))
    monkeypatch.setattr(registry, "register_experiment", lambda **kw: written.append(("experiment_registration", kw)) or True)
    monkeypatch.setattr(events, "record", lambda kind, name, payload, source: written.append((kind, name, payload)) or {"event_id": "e" * 64})
    monkeypatch.setattr(registry, "read_registry", lambda: [registration()])
    with pytest.raises(SystemExit, match="already registered"):
        freeze.register(None)
    monkeypatch.setattr(registry, "read_registry", lambda: [registration(strategy=v1.ID)])       # v1's registration does not block v2
    assert freeze.register(None) == 0 and len(written) == 2
    row = written[0][1]
    assert (row["strategy_id"], row["spec_sha256"], row["status"]) == (ft.ID, "abc", "registered")
    assert row["parameters"]["supersedes"] == v1.ID and row["parameters"]["acquisition"] == ft.ACQUISITION
    assert row["parameters"]["vendor_degraded_dates"] == list(ft.DEGRADED) and "red_team_review_v2_diff" not in row["parameters"]
    assert written[1][:2] == ("dataset_acquisition_registration", ft.ACQUISITION) and written[1][2]["spec_sha256"] == "abc"
    written.clear()
    assert freeze.register(str(ROOT / v1.SPEC_REL)) == 0                                  # any file in the repository stands in
    assert written[0][1]["parameters"]["red_team_review_v2_diff"] == {"file": v1.SPEC_REL, "sha256": V1_SPEC_SHA256}


def test_frozen_pins_of_both_versions_verify():
    spec, digest = v1.verify_pins(ROOT)                                                  # v2 edits no v1 file
    assert spec["id"] == v1.ID and digest == V1_SPEC_SHA256
    if (ROOT / ft.SPEC_REL).exists():
        frozen, digest2 = ft.verify_pins(ROOT)
        assert frozen["id"] == ft.ID and digest2 == (ROOT / ft.SPEC_REL).with_suffix(".sha256").read_text().split()[0]
        assert frozen["supersedes"]["spec_sha256"] == digest and frozen["calendar"] == spec["calendar"]
