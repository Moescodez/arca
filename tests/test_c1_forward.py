"""C1 paper readiness on synthetic data: order lifecycle, partial fills, strategy sizing under hard limits, the
random control, causality, and the forward protocol (warm-up, boundary, determinism, refusals, crash recovery)."""
import json
import os
import signal
import subprocess
import sys
import time
from datetime import date, datetime, timedelta, timezone
from fractions import Fraction
from pathlib import Path

import pandas as pd
import pytest

from src.paper_execution import forward, ledger
from src.paper_execution import topstep_rules as tr
from src.paper_execution.c1_policy import ArmHistory, C1DecisionPolicy, C1Rules
from src.paper_execution.c1_random_control import C1RandomControl
from src.paper_execution.c1_strategy import C1Strategy
from src.paper_execution.controller import AccountController, Signal
from src.paper_execution.fake_adapter import Bar, Bracket, FakeVenue, JournalingClient
from src.paper_execution.journal import Journal
from src.paper_execution.profiles import ResearchProfile, research_account
from src.paper_execution.report import build
from src.paper_execution.runner import minute_frame
from src.research.prospective_futures_collector import _normalize

ROOT = Path(__file__).resolve().parents[1]
MIN = 60_000


# ---- synthetic sessions ------------------------------------------------------------------------------------------
def weekdays(start: date, n: int) -> list[str]:
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def bars(kind: str, base: float = 20000.0) -> list[tuple]:
    """(open, high, low, close) x 390. flat: range base +/- 0.5. long/short: a sweep of the prior flat day's low/high
    at 09:57 that closes back inside at 10:00, then a steady move (up for 'long', down for 'short')."""
    rows = [(base, base + .5, base - .5, base)] * 390
    if kind == "flat":
        return rows
    sign = 1 if kind == "long" else -1
    rows = list(rows)
    o, h, lo, c = rows[27]
    rows[27] = (o, h + 1.0, lo, c) if sign == -1 else (o, h, lo - 1.0, c)
    for i in range(30, 390):
        close = base + sign * 0.25 * (i - 29)
        open_ = close - sign * 0.25
        rows[i] = (open_, max(open_, close) + .25, min(open_, close) - .25, close)
    return rows


def raw(day: str, kind: str, contract="NQZ6", drop: int | None = None) -> pd.DataFrame:
    et = pd.date_range(f"{day} 09:30", periods=390, freq="min", tz="America/New_York")
    b = bars(kind)
    frame = pd.DataFrame({"window_start": et.tz_convert("UTC").as_unit("ns").asi8, "open": [x[0] for x in b],
                          "high": [x[1] for x in b], "low": [x[2] for x in b], "close": [x[3] for x in b],
                          "volume": 100, "session_end_date": day, "ticker": contract, "transactions": 10,
                          "dollar_volume": 1.0})
    return frame.drop(index=drop).reset_index(drop=True) if drop is not None else frame


KINDS = ["flat", "long", "flat", "short"]
DAYS = weekdays(date(2026, 9, 1), 26)


def market(n: int, drop: dict | None = None):
    days = DAYS[:n]
    frames = {d: raw(d, KINDS[i % 4], drop=(drop or {}).get(d)) for i, d in enumerate(days)}
    sessions = [{"product": "NQ", "session": d, "contract": "NQZ6", "recorded_at": f"{d}T23:00:00+00:00",
                 "status": "accepted"} for d in days]
    return sessions, (lambda contract, day: frames[day].copy())


def protocol(tmp: Path, *, boundary_index=15, calendar_days=None) -> Path:
    out = tmp / "fwd"
    tmp.mkdir(parents=True, exist_ok=True)
    cal = tmp / "calendar.json"
    cal.write_text(json.dumps({"source": "synthetic test schedule", "scheduled_sessions": calendar_days or DAYS}))
    at = f"{DAYS[boundary_index]}T23:30:00+00:00"
    regs = [{"event_type": "experiment_registration", "strategy_id": t, "recorded_at": at} for t in forward.TRIALS]
    forward.init_config(out, registry_rows=regs, calendar_path=cal, seed=20261110, approved="test fixture")
    return out


def rebuild(out: Path, n: int, kill=None, **kw):
    sessions, load = market(n, **kw)
    return forward.rebuild(out, sessions=sessions, load=load, normalize=_normalize,
                           kill_path=kill or out.parent / "KILL")


def events(path: Path) -> list[dict]:
    return [json.loads(line)["event"] for line in path.read_text().splitlines()]


# ---- order lifecycle -----------------------------------------------------------------------------------------------
def venue_with(tmp_path, bracket: Bracket):
    venue, journal = FakeVenue(slip_ticks=1), Journal(tmp_path / "j.jsonl")
    journal.append("open", {"type": "ACCOUNT_OPENED", "account": "a", "starting_balance_cents": 0}, at_ms=0)
    client = JournalingClient(venue, journal)
    venue.submit(bracket, at_ms=MIN)
    return venue, journal, client


def bracket(**kw):
    base = dict(client_id="a:1", account="a", symbol="MNQ", side=1, quantity=5, stop_ticks=90, tick_value_cents=50,
                round_trip_fee_cents=122, limit_ticks=102, reward_r=2, eligible_bars=1, entry_kind="IOC")
    return Bracket(**{**base, **kw})


def test_ioc_fills_at_the_open_plus_slippage_or_refuses_like_the_frozen_engine(tmp_path):
    venue, journal, client = venue_with(tmp_path, bracket())
    venue.on_bar(Bar(2 * MIN, 100, 101, 99, 100))
    client.sync()
    fill = next(e for e in events(journal.path) if e["type"] == "FILL")
    assert fill["price_ticks"] == 101 and fill["quantity"] == 5                       # open + 1 tick
    for open_, reason in ((102, "IOC_PRICE_LIMIT_NOT_FILLED"), (89, "GAP_INVALIDATED_STOP")):
        (tmp_path / reason).mkdir()
        venue, journal, client = venue_with(tmp_path / reason, bracket())
        venue.on_bar(Bar(2 * MIN, open_, open_ + 1, open_ - 1, open_))
        client.sync()
        assert [e["reason"] for e in events(journal.path) if e["type"] == "ORDER_CANCELLED"] == [reason]
        assert not any(e["type"] == "FILL" for e in events(journal.path))


def test_ioc_exits_use_the_frozen_precedence_stop_before_an_open_through_target(tmp_path):
    # Entry 101, stop 90, target 101 + 2 x 11 = 123. Next minute opens through the target and trades through the stop.
    results = {}
    for kind in ("IOC", "LIMIT"):
        (tmp_path / kind).mkdir()
        venue, journal, client = venue_with(tmp_path / kind, bracket(entry_kind=kind))
        venue.on_bar(Bar(2 * MIN, 100, 101, 99, 100))
        venue.on_bar(Bar(3 * MIN, 130, 131, 85, 100))
        client.sync()
        results[kind] = [e["order_id"].rsplit(":", 1)[1] for e in events(journal.path) if e["type"] == "FILL"][1]
    assert results == {"IOC": "stop", "LIMIT": "target"}   # the frozen engine checks the stop first


def test_an_ioc_entry_has_exactly_one_eligible_bar():
    with pytest.raises(ValueError, match="one eligible bar"):
        bracket(eligible_bars=5).validate()


def test_partial_fill_trades_the_filled_quantity_and_reconciles(tmp_path):
    venue, journal = FakeVenue(slip_ticks=1), Journal(tmp_path / "p.jsonl")
    journal.append("open", {"type": "ACCOUNT_OPENED", "account": "a", "starting_balance_cents": 0}, at_ms=0)
    client = JournalingClient(venue, journal)
    venue.partial_fill_next(3)
    venue.submit(bracket(entry_kind="LIMIT"), at_ms=MIN)
    venue.on_bar(Bar(2 * MIN, 100, 101, 99, 100))
    venue.on_bar(Bar(3 * MIN, 100, 130, 99, 125))                           # target 123 traded through
    client.sync()
    ev = events(journal.path)
    assert [e["quantity"] for e in ev if e["type"] == "FILL"] == [3, 3]
    assert {e["reason"] for e in ev if e["type"] == "ORDER_CANCELLED"} >= {"PARTIAL_REMAINDER_CANCELLED"}
    assert all(e["quantity"] == 3 for e in ev if e["type"] == "ORDER_SUBMITTED" and e["reduce_only"])
    ok, _ = client.reconcile()
    state = journal.state()
    assert ok and ledger.position(state, "a", "MNQ") == 0 and ledger.open_orders(state, "a") == []
    assert ledger.cash_cents(state, "a") == (123 - 101) * 50 * 3 - 61 * 3 * 2


def test_resting_limit_expires_at_its_last_eligible_close_so_a_new_signal_can_replace_it(tmp_path):
    venue, journal, client = venue_with(tmp_path, bracket(entry_kind="LIMIT", eligible_bars=2, limit_ticks=95))
    venue.on_bar(Bar(2 * MIN, 100, 101, 99, 100))                           # not reached
    assert venue.expire_due(at_ms=3 * MIN) == []                           # one eligible bar left
    venue.on_bar(Bar(3 * MIN, 100, 101, 99, 100))
    assert venue.expire_due(at_ms=4 * MIN) == ["a:1"]                      # expired at that close, recorded first
    venue.submit(bracket(client_id="a:2", entry_kind="LIMIT"), at_ms=4 * MIN)   # the replacement is accepted
    client.sync()
    reasons = [e.get("reason") for e in events(journal.path) if e["type"] == "ORDER_CANCELLED"]
    assert reasons == ["LIMIT_EXPIRED"]


def test_strategy_sizing_is_kept_unless_the_hard_loss_limits_need_less(tmp_path):
    venue, journal = FakeVenue(slip_ticks=1), Journal(tmp_path / "c.jsonl")
    ctl = AccountController("acct", research_account(), journal, venue, tr.Calendar("synthetic"), [],
                            kill_path=tmp_path / "KILL", profile=ResearchProfile())
    at = int(datetime(2026, 11, 3, 15, 0, tzinfo=timezone.utc).timestamp() * 1000)
    # 40-tick stop: the controller's own $250 budget would size (40 + 2 + 8) x 50c + 122c = $26.22 a contract -> 9.
    ok = ctl.propose(Signal("s1", "MNQ", 1, 80_000, 79_960, 2, quantity=10), at_ms=at)
    assert ok.accepted and ok.quantity == 10 and ok.reasons == ()          # the strategy's sizing is kept
    ctl.exit_all(at)                                                       # cancel the pending entry
    big = ctl.propose(Signal("s2", "MNQ", 1, 80_000, 79_700, 2, quantity=10), at_ms=at)
    # 300-tick stop: (300 + 2 slippage + 8 gap) x 50c + 122c = $156.22 a contract; $1,000 daily headroom -> 6.
    assert big.accepted and big.quantity == 6 and big.reasons[0].startswith("REDUCED_TO_HARD_LIMIT")


# ---- decision policy edges not reachable in the frozen oracle -------------------------------------------------------
def test_same_bar_reentry_rule_and_causal_roll_detection():
    h = ArmHistory("a", tick=.25, point_value=2., fee=1.22, trailing=2000.)
    signal_ms = int(datetime(2026, 11, 3, 15, 5, tzinfo=timezone.utc).timestamp() * 1000)   # 10:05 ET bar end
    h.last_exit_ms = signal_ms - 3 * MIN                                   # an exit inside the 10:00-10:05 bar
    sig = {"session": "2026-11-03", "direction": 1, "limit": 100.25, "stop": 99.0, "prior5_volume": 500.,
           "signal_eligible": True}
    frozen = C1DecisionPolicy(tick=.25, point_value=2., fee=1.22)
    v2 = C1DecisionPolicy(tick=.25, point_value=2., fee=1.22, rules=C1Rules(same_bar_reentry_block=True))
    assert frozen.decide(sig, h, at_ms=signal_ms, halted=None, active=False).reason is None
    assert v2.decide(sig, h, at_ms=signal_ms, halted=None, active=False).reason == "SAME_BAR_REENTRY_BLOCKED"

    class M:
        def __init__(self, session, contract):
            self.session, self.contract = session, contract
    for m in (M("2026-11-02", "NQZ6"), M("2026-11-03", "NQZ6"), M("2026-11-04", "NQH7"), M("2026-11-05", "NQH7")):
        frozen.observe(m)
    assert frozen.roll_sessions == {"2026-11-04"}


# ---- random control and causality -----------------------------------------------------------------------------------
def minutes(n_days: int):
    sessions, load = market(n_days)
    frames = [_normalize(load("NQZ6", s["session"]), "NQZ6", date.fromisoformat(s["session"]))[0] for s in sessions]
    return minute_frame(pd.concat(frames, ignore_index=True), "NQ")


def stream(strategy, data, upto=None):
    out = []
    for i in range(data.n if upto is None else upto):
        s = strategy.on_minute(data.bar(i), lambda *a, **k: None)
        if s:
            out.append(s)
    return out


def test_random_control_is_seeded_causal_matched_and_never_trades_warmup():
    data = minutes(12)
    days = DAYS[:12]
    c1 = stream(C1Strategy(days, evaluation_sessions=days[4:]), data)
    a = stream(C1RandomControl(days, seed=7, evaluation_sessions=days[4:]), data)
    b = stream(C1RandomControl(days, seed=7, evaluation_sessions=days[4:]), data)
    assert c1 and a == b                                                   # same seed, same draws: replayable
    other = stream(C1RandomControl(days, seed=8, evaluation_sessions=days[4:]), data)
    assert [(s["direction"], s["signal_time"]) for s in other] != [(s["direction"], s["signal_time"]) for s in a]
    by_time = {s["signal_time"]: s for s in c1}
    for s in a:
        matched = by_time[s["matched_signal_time"]]
        assert s["session"] == matched["session"] and s["session"] in days[4:]            # never in warm-up
        assert s["signal_time"] >= matched["signal_time"]                                   # never before its trigger
        assert s["signal_time"][11:16] <= "11:30"
        assert abs(abs(s["signal_close"] - s["stop"]) - abs(matched["signal_close"] - matched["stop"])) <= .25


def test_signals_depend_only_on_past_minutes():
    data = minutes(12)
    days = DAYS[:12]
    full = stream(C1Strategy(days), data)
    control_full = stream(C1RandomControl(days, seed=3), data)
    for cut in (390 * 5 + 40, 390 * 9 + 100):
        assert stream(C1Strategy(days), data, upto=cut) == [s for s in full if s["signal_time"] <= data.bar(cut - 1).iso_end_et]
        assert stream(C1RandomControl(days, seed=3), data, upto=cut) == \
            [s for s in control_full if s["signal_time"] <= data.bar(cut - 1).iso_end_et]


# ---- forward protocol -----------------------------------------------------------------------------------------------
def test_protocol_needs_all_six_registrations_and_is_written_once(tmp_path):
    cal = tmp_path / "c.json"
    cal.write_text(json.dumps({"source": "s", "scheduled_sessions": DAYS}))
    regs = [{"event_type": "experiment_registration", "strategy_id": t, "recorded_at": "2026-09-20T00:00:00+00:00"}
            for t in list(forward.TRIALS)[:5]]
    with pytest.raises(forward.ForwardRefused, match="not registered"):
        forward.init_config(tmp_path / "o", registry_rows=regs, calendar_path=cal, seed=1, approved="x")
    protocol(tmp_path)
    with pytest.raises(forward.ForwardRefused, match="written once"):
        protocol(tmp_path)


def test_warmup_never_trades_and_only_post_boundary_sessions_are_evaluated(tmp_path):
    out = protocol(tmp_path, boundary_index=15)
    with pytest.raises(forward.ForwardRefused, match="nothing to evaluate"):
        rebuild(out, 20)                                                   # 20 sessions: all warm-up
    summary = rebuild(out, 24)
    assert summary["evaluation_sessions"] == DAYS[20:24] and summary["warmup"] == DAYS[:20]
    for run in forward.RUNS:
        ev = events(out / run / "journal.jsonl")
        roles = {e["session"]: e["role"] for e in ev if e["type"] == "SESSION"}
        assert [d for d, r in roles.items() if r == "WARMUP"] == DAYS[:20]
        assert all(e["signal_id"][:10] in DAYS[20:] for e in ev if e["type"] in ("DECISION",))
        assert all(e["signal_id"][:10] in DAYS[20:] for e in ev if e["type"] == "SIGNAL"
                   and e["payload"].get("result") != "FILTERED")
        start = next(e for e in ev if e["type"] == "RUN_STARTED")
        assert start["mode"] == "FORWARD_EOD" and start["evaluation_sessions"]["rule"]["warmup_sessions"] == 20
    report = json.loads((out / "c1_s1" / "report.json").read_text())
    assert report["label"].startswith("REGISTERED FORWARD PAPER") and len(report["arms"]) == 4
    assert report["category"] == "registered forward evaluation"
    assert json.loads((out / "evaluation.json").read_text())["label"].startswith("INSUFFICIENT_SAMPLE")
    assert sum(a["stats"]["trades"] for a in report["arms"].values()) > 0          # the protocol does trade


def test_rebuilds_extend_the_journal_and_are_byte_identical_across_builds(tmp_path):
    a, b = protocol(tmp_path / "a"), protocol(tmp_path / "b")
    rebuild(a, 22)
    before = {r: (a / r / "journal.jsonl").read_bytes() for r in forward.RUNS}
    first = rebuild(a, 24)
    second = rebuild(b, 24)                                                # independent build, same inputs
    for r in forward.RUNS:
        after = (a / r / "journal.jsonl").read_bytes()
        assert after.startswith(before[r]) and len(after) > len(before[r])
        assert after == (b / r / "journal.jsonl").read_bytes()
        assert first["runs"][r]["report_sha256"] == second["runs"][r]["report_sha256"]


def test_tampering_kill_duplicates_calendar_and_code_changes_are_refused(tmp_path):
    out = protocol(tmp_path)
    rebuild(out, 22)
    journal = out / "c1_s1" / "journal.jsonl"
    good = journal.read_bytes()
    journal.write_bytes(good[:200] + bytes([good[200] ^ 1]) + good[201:])   # one flipped bit, history rewritten
    tampered = journal.read_bytes()
    with pytest.raises(forward.ForwardRefused, match="does not extend"):
        rebuild(out, 23)
    assert journal.read_bytes() == tampered and (out / "c1_s1" / "journal.rebuild.diverged").exists()
    journal.write_bytes(good)
    (tmp_path / "KILL").write_text("stop")
    with pytest.raises(forward.ForwardRefused, match="global kill"):
        rebuild(out, 23, kill=tmp_path / "KILL")
    assert journal.read_bytes() == good
    (tmp_path / "KILL").rename(tmp_path / "KILL.cleared")
    sessions, load = market(23)
    with pytest.raises(forward.ForwardRefused, match="duplicate session"):
        forward.rebuild(out, sessions=sessions + sessions[-1:], load=load, normalize=_normalize,
                        kill_path=tmp_path / "none")
    narrow = protocol(tmp_path / "narrow", calendar_days=DAYS[:21])
    with pytest.raises(forward.ForwardRefused, match="missing from the bound calendar"):
        rebuild(narrow, 23)
    config = json.loads((out / "FORWARD_CONFIG.json").read_text())
    config["sources"]["src/paper_execution/c1_policy.py"] = "0" * 64
    (out / "FORWARD_CONFIG.json").write_text(json.dumps(config))
    with pytest.raises(forward.ForwardRefused, match="source changed"):
        rebuild(out, 23)


def test_a_session_with_a_missing_minute_is_refused_and_breaks_the_next_prior(tmp_path):
    out = protocol(tmp_path)
    summary = rebuild(out, 24, drop={DAYS[20]: 100})                       # 20 is a flat day before a sweep day
    assert [r[0] for r in summary["refused"]] == [DAYS[20]]
    ev = events(out / "c1_s1" / "journal.jsonl")
    assert not any(e["type"] == "SESSION" and e["session"] == DAYS[20] for e in ev)
    # 21's prior scheduled session (20) was not admitted, so the frozen rule gives no signal on 21.
    assert not any(e["type"] == "SIGNAL" and e["signal_id"].startswith(DAYS[21]) for e in ev)


CHILD = """
import json, sys
from pathlib import Path
sys.path.insert(0, {root!r})
import pandas as pd
from src.paper_execution import forward
from src.research.prospective_futures_collector import _normalize
d = Path({data!r})
sessions = json.loads((d / "sessions.json").read_text())
load = lambda contract, day: pd.read_json(d / f"{{day}}.json", orient="split", convert_dates=False)
forward.rebuild(Path({out!r}), sessions=sessions, load=load, normalize=_normalize, kill_path=d / "KILL")
"""


def test_a_killed_rebuild_leaves_the_last_journal_and_a_rerun_matches_an_uninterrupted_one(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    sessions, load = market(24)
    for s in sessions:
        load("NQZ6", s["session"]).to_json(data / f"{s['session']}.json", orient="split")
    out, clean = protocol(tmp_path / "crash"), protocol(tmp_path / "clean")
    (data / "sessions.json").write_text(json.dumps(sessions[:22]))
    subprocess.run([sys.executable, "-c", CHILD.format(root=str(ROOT), data=str(data), out=str(out))], check=True)
    yesterday = {r: (out / r / "journal.jsonl").read_bytes() for r in forward.RUNS}
    (data / "sessions.json").write_text(json.dumps(sessions))
    child = subprocess.Popen([sys.executable, "-c", CHILD.format(root=str(ROOT), data=str(data), out=str(out))])
    staging = out / "c1_s3" / "journal.rebuild.jsonl"                       # second run: the first is already replaced
    deadline = time.time() + 120
    while not (staging.exists() and staging.stat().st_size > 4_000) and child.poll() is None and time.time() < deadline:
        time.sleep(0.01)
    assert child.poll() is None, "the child finished before it could be killed"
    os.kill(child.pid, signal.SIGKILL)
    child.wait()
    assert (out / "c1_s3" / "journal.jsonl").read_bytes() == yesterday["c1_s3"]        # untouched by the crash
    assert (out / "control_s1" / "journal.jsonl").read_bytes() == yesterday["control_s1"]
    rebuild(out, 24)                                                       # rerun after the crash
    rebuild(clean, 24)                                                     # never interrupted
    assert list((out / "c1_s3").glob("journal.rebuild.*.interrupted"))
    for r in forward.RUNS:
        assert (out / r / "journal.jsonl").read_bytes() == (clean / r / "journal.jsonl").read_bytes()
