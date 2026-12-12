"""Adversarial engineering tests for MNQ-C1 forward paper (synthetic data only): bad data, calendar edges, contract
rolls, crashes with a position open, corrupted journals, duplicates, run categories and cost accounting."""
import json
from datetime import date, datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from src.paper_execution import forward, ledger
from src.paper_execution import topstep_rules as tr
from src.paper_execution.c1_policy import C1DecisionPolicy
from src.paper_execution.c1_strategy import C1Strategy
from src.paper_execution.report import build
from src.paper_execution.runner import ForwardFeed, PaperRun, minute_frame
from src.research.prospective_futures_collector import _normalize

from test_c1_forward import DAYS, KINDS, bars, events, market, protocol, raw, rebuild, weekdays

ROOT = Path(__file__).resolve().parents[1]


def feed(rows, frames, boundary="2026-08-01T00:00:00+00:00"):
    return ForwardFeed("NQ", datetime.fromisoformat(boundary), rows, lambda c, d: frames[d].copy(), _normalize)


def rows_for(days, recorded=lambda d: f"{d}T23:00:00+00:00"):
    return [{"product": "NQ", "session": d, "contract": "NQZ6", "recorded_at": recorded(d)} for d in days]


# ---- bad data -----------------------------------------------------------------------------------------------------
def test_duplicated_out_of_order_off_grid_and_early_recorded_sessions(tmp_path):
    days = DAYS[:5]
    frames = {d: raw(d, "flat") for d in days}
    frames[days[1]] = pd.concat([frames[days[1]], frames[days[1]].iloc[[50]]])            # one candle twice
    frames[days[2]] = frames[days[2]].sample(frac=1, random_state=3)                     # shuffled rows
    off = frames[days[3]].copy()
    off.loc[100, ["high", "close"]] = off.loc[100, "open"] + 0.13                         # not a 0.25 tick price
    frames[days[3]] = off
    rows = rows_for(days)
    rows[4]["recorded_at"] = f"{days[4]}T19:00:00+00:00"                                 # 15:00 ET: before the close
    f = feed(rows, frames)
    data = f.data()
    refused = dict(f.refused)
    assert "duplicate_timestamps" in refused[days[1]]
    assert "tick" in refused[days[3]] and "before the session closed" in refused[days[4]]   # provider check first
    assert "unordered" in refused[days[2]]                                    # out of order: refused, never re-sorted
    assert sorted(set(data.session)) == [days[0]] and data.n == 390


def test_daylight_saving_change_keeps_et_rules(tmp_path):
    # 2026-11-01 ends US daylight time: sessions before are UTC-4, after UTC-5. Signals stay at 10:00 ET, the
    # forced flat at 15:55 ET, and nothing is shifted by an hour.
    days = weekdays(date(2026, 10, 19), 16)                                              # spans 2026-11-02
    frames = [_normalize(raw(d, KINDS[i % 4]), "NQZ6", date.fromisoformat(d))[0] for i, d in enumerate(days)]
    data = minute_frame(pd.concat(frames, ignore_index=True), "NQ")
    run = PaperRun(run_id="dst", mode="SYNTHETIC", strategy=C1Strategy(days), strategy_config={"id": "C1"},
                   symbol="MNQ", journal_path=tmp_path / "dst.jsonl", calendar=tr.Calendar("synthetic"),
                   kill_path=tmp_path / "KILL", feed={"kind": "synthetic"}, rewards=[2], entry_eligible_bars=5,
                   flat_et_minute=955, policy=C1DecisionPolicy(tick=.25, point_value=2., fee=1.22))
    run.run(data)
    signals = [e for e in events(run.journal.path) if e["type"] == "SIGNAL"]
    offsets = {e["payload"]["signal_time"][10:] for e in signals}
    assert offsets == {"T10:00:00-04:00", "T10:00:00-05:00"}
    report = build(run.journal.path)
    trades = next(iter(report["arms"].values()))["trades"]
    assert trades
    for t in trades:
        for key in ("entry_at_ms", "exit_at_ms"):
            local = datetime.fromtimestamp(t[key] / 1000, tz=timezone.utc).astimezone(ZoneInfo("America/New_York"))
            assert "10:00" <= local.strftime("%H:%M") <= "15:55" and local.date().isoformat() == t["session"]


def test_contract_roll_and_holiday_follow_the_frozen_prior_session_rule():
    # Roll: the first session on a new contract has no prior on that contract, so no signal, and the policy marks it.
    days = DAYS[:8]
    frames = []
    for i, d in enumerate(days):
        contract = "NQZ6" if i < 5 else "NQH7"
        frames.append(_normalize(raw(d, KINDS[i % 4], contract=contract), contract, date.fromisoformat(d))[0])
    data = minute_frame(pd.concat(frames, ignore_index=True), "NQ")
    strategy, policy = C1Strategy(days), C1DecisionPolicy(tick=.25, point_value=2., fee=1.22)
    signals = []
    for i in range(data.n):
        m = data.bar(i)
        policy.observe(m)
        s = strategy.on_minute(m, lambda *a, **k: None)
        if s:
            signals.append(s["session"])
    assert days[5] in policy.roll_sessions and days[5] not in signals          # day 5 is a sweep day on a new contract
    assert days[1] in signals                                                  # the same pattern before the roll trades
    # Holiday: a weekday absent from the schedule is skipped, so the next session's prior is the last scheduled one.
    holiday = [d for i, d in enumerate(days) if i != 4]                       # day 4 is closed
    flat_then_sweep = [_normalize(raw(d, k), "NQZ6", date.fromisoformat(d))[0]
                       for d, k in zip(holiday[:5], ["flat", "flat", "flat", "flat", "long"])]
    data = minute_frame(pd.concat(flat_then_sweep, ignore_index=True), "NQ")

    def sessions_with_signals(calendar):
        strategy = C1Strategy(calendar)
        return [s["session"] for s in (strategy.on_minute(data.bar(i), lambda *a, **k: None) for i in range(data.n)) if s]
    assert sessions_with_signals(holiday) == [holiday[4]]                      # prior = the session before the holiday
    assert sessions_with_signals(days) == []                                   # a calendar missing the holiday: prior unseen


# ---- crashes, corruption, duplicates -------------------------------------------------------------------------------
def test_a_crash_with_a_position_open_leaves_yesterday_intact_and_recovers(tmp_path, monkeypatch):
    out, clean = protocol(tmp_path / "crash"), protocol(tmp_path / "clean")
    rebuild(out, 22)
    yesterday = {r: (out / r / "journal.jsonl").read_bytes() for r in forward.RUNS}
    original = PaperRun.on_minute
    seen = {"open": False}

    def crashing(self, m):
        fired = original(self, m)
        view = self.journal.view()
        if m.session >= DAYS[23] and any(ledger.position(view, a, "MNQ") for a in view["accounts"]):
            seen["open"] = True
            raise SystemExit("simulated process death with a position open")
        return fired
    monkeypatch.setattr(PaperRun, "on_minute", crashing)
    with pytest.raises(SystemExit):
        rebuild(out, 24)
    monkeypatch.setattr(PaperRun, "on_minute", original)
    assert seen["open"]
    assert all((out / r / "journal.jsonl").read_bytes() == yesterday[r] for r in forward.RUNS)
    rebuild(out, 24)
    rebuild(clean, 24)
    assert all((out / r / "journal.jsonl").read_bytes() == (clean / r / "journal.jsonl").read_bytes() for r in forward.RUNS)


def test_corrupted_journal_is_detected_refused_and_recovered_by_quarantine(tmp_path):
    out = protocol(tmp_path)
    rebuild(out, 22)
    sessions, load = market(22)
    assert forward.verify(out, sessions=sessions, load=load, normalize=_normalize)["verdict"] == "VERIFIED"
    journal = out / "c1_s1" / "journal.jsonl"
    good = journal.read_bytes()
    lines = good.splitlines(keepends=True)
    i = lines[5].index(b'"checksum"') + 14
    lines[5] = lines[5][:i] + (b"0" if lines[5][i:i + 1] != b"0" else b"1") + lines[5][i + 1:]
    journal.write_bytes(b"".join(lines))
    check = forward.verify(out, sessions=sessions, load=load, normalize=_normalize)
    assert check["verdict"] == "FAILED" and check["chains"]["c1_s1"].startswith("CORRUPT")
    with pytest.raises(forward.ForwardRefused, match="does not extend"):
        rebuild(out, 22)
    journal.rename(journal.with_name("journal.corrupt-quarantined.jsonl"))          # the operator's recovery step
    rebuild(out, 22)
    assert journal.read_bytes() == good                                              # rebuilt exactly from the data


class Repeating:
    """A defective strategy: returns the same signal twice."""

    def __init__(self):
        self.sent = 0

    def on_minute(self, m, emit):
        if m.et_minute in (601, 603) and self.sent < 2:
            self.sent += 1
            t = f"{m.session}T10:02:00-05:00"
            return {"direction": 1, "limit": 20000.25, "stop": 19998.0, "signal_time": t, "prior5_volume": 1e4,
                    "session": m.session, "signal_eligible": True}
        return None


def test_duplicate_signals_are_recorded_once_and_traded_once(tmp_path):
    data = minute_frame(_normalize(raw("2026-11-03", "flat"), "NQZ6", date(2026, 11, 3))[0], "NQ")
    run = PaperRun(run_id="dup", mode="SYNTHETIC", strategy=Repeating(), strategy_config={"id": "dup"}, symbol="MNQ",
                   journal_path=tmp_path / "d.jsonl", calendar=tr.Calendar("synthetic"), kill_path=tmp_path / "K",
                   feed={"kind": "synthetic"}, rewards=[2], flat_et_minute=955)
    run.run(data)
    ev = events(run.journal.path)
    assert [e["payload"].get("result") for e in ev if e["type"] == "SIGNAL"] == [None, "DUPLICATE_IGNORED"]
    assert sum(e["type"] == "DECISION" for e in ev) == 1
    assert build(run.journal.path)["signals"]["duplicates_ignored"] == 1


# ---- categories and costs ------------------------------------------------------------------------------------------
def test_run_categories_cannot_be_mislabelled(tmp_path):
    def start(mode, registration=None, name="r"):
        return PaperRun(run_id=name, mode=mode, strategy=Repeating(), strategy_config={"id": "x"}, symbol="MNQ",
                        journal_path=tmp_path / f"{name}.jsonl", calendar=tr.Calendar("s"), kill_path=tmp_path / "K",
                        feed={"kind": "synthetic"}, rewards=[2], registration=registration)
    with pytest.raises(ledger.LedgerError, match="unregistered by definition"):
        start("FORWARD_OBSERVATION", registration="REG", name="obs")
    with pytest.raises(ledger.LedgerError, match="must name its registration"):
        start("FORWARD_EOD", name="fwd")
    labels = {}
    for mode in ("SYNTHETIC", "HISTORICAL_REPLAY", "HISTORICAL_REPRODUCTION", "FORWARD_OBSERVATION"):
        start(mode, name=mode.lower())
        labels[mode] = build(tmp_path / f"{mode.lower()}.jsonl")
    assert labels["HISTORICAL_REPRODUCTION"]["category"] == "historical reproduction"
    assert labels["FORWARD_OBSERVATION"]["label"].startswith("UNREGISTERED") and "Not evidence" in labels["FORWARD_OBSERVATION"]["label"]
    assert labels["HISTORICAL_REPLAY"]["category"] == "historical development"


def test_costs_are_charged_exactly_and_an_unaffordable_ioc_is_refused(tmp_path):
    # One long C1 signal at 10:00, limit 20000.25. At 1 tick the IOC fills at the open + 1 = the limit and rises to the
    # 2R target; at 3 ticks open + 3 is beyond the limit, so the frozen IOC refuses it.
    days = DAYS[:2]
    frames = [_normalize(raw(d, k), "NQZ6", date.fromisoformat(d))[0] for d, k in zip(days, ["flat", "long"])]
    data = minute_frame(pd.concat(frames, ignore_index=True), "NQ")
    trades = {}
    for slip in (1, 3):
        run = PaperRun(run_id=f"cost{slip}", mode="SYNTHETIC", strategy=C1Strategy(days), strategy_config={"id": "C1"},
                       symbol="MNQ", journal_path=tmp_path / f"c{slip}.jsonl", calendar=tr.Calendar("s"),
                       kill_path=tmp_path / "K", feed={"kind": "synthetic"}, rewards=[2], slip_ticks=slip,
                       entry_eligible_bars=1, flat_et_minute=955, entry_kind="IOC",
                       policy=C1DecisionPolicy(tick=.25, point_value=2., fee=1.22))
        run.run(data)
        report = build(run.journal.path)
        arm = next(iter(report["arms"].values()))
        trades[slip] = (arm, events(run.journal.path))
    arm, _ = trades[1]
    (t,) = arm["trades"]
    assert t["entry_fill"] * 0.25 == 20000.25 and t["exit_kind"] == "target" and t["quantity"] == 5
    assert t["target"] - t["entry_fill"] == 2 * (t["entry_fill"] - t["stop"])
    assert t["fees_cents"] == 122 * 5 and t["net_cents"] == t["gross_cents"] - t["fees_cents"]
    assert t["gross_cents"] == (t["exit_fill"] - t["entry_fill"]) * 50 * 5
    assert arm["stats"]["fees_cents"] == 610 and arm["daily"]["sessions"][-1]["net_cents"] == t["net_cents"]
    arm3, ev3 = trades[3]
    assert arm3["trades"] == [] and arm3["stats"]["fees_cents"] == 0
    assert [e["reason"] for e in ev3 if e["type"] == "ORDER_CANCELLED"] == ["IOC_PRICE_LIMIT_NOT_FILLED"]


def test_raw_bars_are_read_only_through_their_verified_receipt(tmp_path):
    import sys
    sys.path.insert(0, str(ROOT / "scripts" / "paper"))
    from forward_eod import receipted_payload
    from src.research.prospective_futures_collector import _hash
    payload = {"request_id": "r1", "status": "OK", "results": [{"window_start": 1, "open": 1.0}]}
    path = tmp_path / "NQZ6.abc.json"
    path.write_text(json.dumps(payload))
    assert receipted_payload(path, _hash(payload)) == payload
    path.write_text(json.dumps({**payload, "results": [{"window_start": 1, "open": 2.0}]}))   # altered after receipt
    with pytest.raises(ValueError, match="provenance"):
        receipted_payload(path, _hash(payload))


def test_a_session_whose_load_fails_is_refused_not_substituted():
    days = DAYS[:3]
    frames = {d: raw(d, "flat") for d in days}

    def load(contract, day):
        if day == days[1]:
            raise ValueError("provenance: file does not match its receipt")
        return frames[day].copy()
    f = ForwardFeed("NQ", datetime.fromisoformat("2026-08-01T00:00:00+00:00"), rows_for(days), load, _normalize)
    data = f.data()
    assert dict(f.refused)[days[1]].startswith("load failed: provenance") and sorted(set(data.session)) == [days[0], days[2]]
