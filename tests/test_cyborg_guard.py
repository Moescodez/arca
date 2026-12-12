"""Step 5 of CYBORG-LEADER-v1: the daily guard, the settlement of closed trades and the scorecard, on made-up data."""
from datetime import date, datetime, timedelta, timezone

import pytest

from src.cyborg import exit_trial as X, guard as G, journal as J, rules, screen

CFG = rules.load()
REF = {"NVDA": {"type": "CS", "locale": "us", "name": "Nvidia Corp", "active": True}}
HIST = rules.sessions(date(2026, 11, 2), date(2026, 12, 4), CFG)             # 24 flat sessions before the entry: ATR20 = 4.0
DAYS = rules.sessions(date(2026, 12, 7), date(2027, 1, 20), CFG)
NOW = datetime(2026, 12, 7, 15, 5, tzinfo=timezone.utc)
QUOTE = {"source": "MANUAL_OBSERVATION", "quote_time": "2026-12-07T10:03:00-05:00", "bid": 6.10, "ask": 6.30,
         "open_interest": 12000, "volume": 800, "delta": 0.52}
START, CAP = date(2026, 12, 7), date(2027, 1, 8)


def panel(closes, opens=None, ticker="NVDA", history=False):
    rows = {d: [{"T": ticker, "o": 148.0, "h": 150.0, "l": 146.0, "c": 148.0, "v": 1e7}] for d in HIST} if history else {}
    for i, c in enumerate(closes):
        if c is None:
            rows[DAYS[i]] = []
            continue
        o = (opens or {}).get(i, c)
        rows[DAYS[i]] = [{"T": ticker, "o": o, "h": max(o, c) + 1, "l": min(o, c) - 1, "c": c, "v": 1e7}]
    return screen.panel_from_rows(rows)


def base(p, t, splits=(), ticker="NVDA"):
    return X.baseline(ticker, 100.0, 4.0, 1.5, START, CAP, p, list(splits), t)


def test_baseline_trails_the_highest_close_and_exits_at_the_next_open():
    p = panel([101, 103, 105, 98.5, 97, 96], opens={4: 97.5})
    assert base(p, 5) == {"status": "EXITED", "kind": "TRAIL_STOP", "trigger_session": "2026-12-10", "exit_session": "2026-12-11",
                          "exit_price": 97.5, "stop": 99.0}
    assert base(p, 3) == {"status": "PENDING_NEXT_OPEN", "trigger_session": "2026-12-10", "stop": 99.0}
    assert base(p, 2) == {"status": "ACTIVE"}
    assert base(panel([93.9, 90]), 1)["trigger_session"] == "2026-12-07"      # entry day: stop is entry - 6
    assert base(panel([94.0, 95]), 1) == {"status": "ACTIVE"}                 # a close at the stop is not below it


def test_baseline_uses_the_previous_closes_only_and_never_later_bars():
    closes = [101, 103, 105, 99.5, 104, 110, 120, 113.9, 112]
    p = panel(closes, opens={8: 111.0})
    full = base(p, 8)                                         # 99.5 is above 99.0; 113.9 is below 120 - 6
    assert (full["trigger_session"], full["exit_price"], full["stop"]) == (DAYS[7].isoformat(), 111.0, 114.0)
    for t in range(9):
        cut = panel(closes[:t + 1], opens={8: 111.0} if t >= 8 else None)
        assert base(cut, t) == base(p, t)


def test_baseline_time_cap_missing_bars_and_splits():
    n = DAYS.index(CAP)
    up = panel([100 + i for i in range(n + 3)])
    assert base(up, n + 2) == {"status": "EXITED", "kind": "TIME_CAP", "trigger_session": "2027-01-08", "exit_session": "2027-01-08",
                               "exit_price": 100.0 + n, "stop": 100.0 + n - 1 - 6}
    assert base(up, n - 1) == {"status": "ACTIVE"}
    gap = base(panel([101, None, 103]), 2)
    assert (gap["status"], gap["missing_session"]) == ("NO_DATA", "2026-12-08") and base(panel([101, 102]), 1, ticker="AMD")["status"] == "NO_DATA"
    split = [{"ticker": "NVDA", "execution_date": DAYS[2].isoformat(), "split_from": 1, "split_to": 4}]
    assert base(panel([101, 102, 25.6, 26]), 3, split)["status"] == "SPLIT_DURING_TRADE"
    assert base(panel([101, 102]), 1, split) == {"status": "ACTIVE"}
    on_entry_day = [{"ticker": "NVDA", "execution_date": DAYS[0].isoformat(), "split_from": 1, "split_to": 4}]
    assert base(panel([101, 102]), 1, on_entry_day)["status"] == "SPLIT_DURING_TRADE"      # the ATR was measured before it


def test_the_trial_atr_equals_the_screen_atr_of_the_session_before_entry_and_ignores_later_bars():
    p = panel([160, 170, 180], history=True)
    i0 = p.index(START)
    assert X.atr_before(p, [], "NVDA", i0, 20) == pytest.approx(4.0)
    assert X.atr_before(p, [], "NVDA", i0, 20) == pytest.approx(float(screen.features(p, i0 - 1, CFG)["atr"][0]))
    assert X.atr_before(panel([160], history=True), [], "NVDA", i0, 20) == X.atr_before(p, [], "NVDA", i0, 20)
    assert X.atr_before(panel([160, 170]), [], "NVDA", 1, 20) is None                       # no full window: no value
    halved = [{"ticker": "NVDA", "execution_date": HIST[-3].isoformat(), "split_from": 1, "split_to": 2}]
    adj = screen.adjust_splits(p, halved, i0 - 1)
    assert X.atr_before(p, halved, "NVDA", i0, 20) == pytest.approx(float(screen.features(adj, i0 - 1, CFG)["atr"][0]))


@pytest.fixture
def path(tmp_path):
    return tmp_path / "journal.jsonl"


def open_trade(path, qty=2, levels_as_of="2026-12-04", plan_atr=4.0):
    row = J.plan(mode="LIVE", underlying="NVDA", expiry="2027-01-15", strike=150, quote=QUOTE, underlying_price=148.2, invalidation_level=143.5,
                 opening_range={"high": 149.1, "low": 146.9, "minutes": 15}, thesis="Leader above a rising 20/50, ORB long.",
                 levels={"as_of_session": levels_as_of, "close": 148.0, "prior_day_high": 149.5, "prior_day_low": 146.2, "atr20": plan_atr},
                 reference=REF, earnings={"warning": False, "reason": "after the expiry"}, now=NOW, path=path, cfg=CFG)
    J.enter(trade_id=row["trade_id"], quantity=qty, avg_price=6.25, fill_time="2026-12-07T10:06:00-05:00", underlying_at_entry=148.4,
            now=NOW, path=path, cfg=CFG)
    return row["trade_id"]


def close_trade(path, tid, day, underlying=153.4, price=7.5, qty=2, reason="reversal_sign"):
    stamp = f"{day}T11:00:00-05:00"
    return J.exit(trade_id=tid, quantity=qty, avg_price=price, fill_time=stamp, underlying_at_exit=underlying, reason=reason,
                  now=datetime.fromisoformat(stamp) + timedelta(minutes=1), path=path, cfg=CFG)


def run(path, closes, opens=None, splits=(), settle=True):
    return G.check(J.state(J.read(path), CFG), panel(closes, opens, history=True), list(splits), CFG, settle=settle)


def apply(path, out):
    for kind, kw in out["events"]:
        (J.violation if kind == "violation" else J.baseline_exit)(path=path, cfg=CFG, **kw)


def test_a_quiet_open_trade_shows_its_levels_a_mark_reminder_and_nothing_about_the_baseline(path):
    tid = open_trade(path)
    out = run(path, [149.0, 150.0])
    item = out["open"][0]
    assert (out["as_of_session"], out["for_session"]) == ("2026-12-08", "2026-12-09") and out["events"] == []
    assert item["trade_id"] == tid and item["actions"] == [] and item["days_to_expiry"] == 37 and item["exit_by"] == "2027-01-08"
    assert item["last_close"] == 150.0 and item["close_above_invalidation_in_atr"] == 1.62 and item["premium_stop"] == 3.75
    assert item["reminders"] == ["no mark recorded on 2026-12-08: the premium stop 3.75 was not checked that day"]
    assert not any("baseline" in k or "trail" in k or k == "stop" for k in item)
    J.mark(trade_id=tid, bid=6.0, mark_time="2026-12-08T15:50:00-05:00", path=path, cfg=CFG)
    assert run(path, [149.0, 150.0])["open"][0]["reminders"] == [] and run(path, [149.0, 150.0])["open"][0]["last_mark_bid"] == 6.0


def test_a_close_below_the_invalidation_level_asks_for_an_exit_then_becomes_a_violation(path):
    open_trade(path)
    first = run(path, [149.0, 143.0])
    assert first["open"][0]["actions"] == ["EXIT TODAY: NVDA closed below the invalidation level 143.5 on 2026-12-08"] and first["events"] == []
    later = run(path, [149.0, 143.0, 144.0])
    assert later["open"][0]["actions"][0].startswith("EXIT NOW: NVDA closed below")
    assert [(k, e["kind"]) for k, e in later["events"]] == [("violation", "INVALIDATION_UNACTIONED")]


def test_a_marked_stop_breach_left_open_is_a_violation(path):
    tid = open_trade(path)
    J.mark(trade_id=tid, bid=3.6, mark_time="2026-12-08T11:00:00-05:00", path=path, cfg=CFG)
    out = run(path, [149.0, 146.0])
    assert out["open"][0]["actions"] == ["EXIT NOW: the bid was at or below the premium stop 3.75 on 2026-12-08"]
    assert [(k, e["kind"], e["session"]) for k, e in out["events"]] == [("violation", "PREMIUM_STOP_UNACTIONED", "2026-12-08")]
    for kind, kw in out["events"]:
        assert J.violation(path=path, cfg=CFG, **kw)
    assert J.violation(path=path, cfg=CFG, **out["events"][0][1]) is None            # written once


def test_the_seven_dte_floor_asks_first_then_records_the_violation_and_the_expiry(path):
    open_trade(path)
    n = DAYS.index(CAP)
    before = run(path, [150.0] * n)                         # as of 2027-01-07: tomorrow is the exit-by date
    assert before["open"][0]["actions"] == ["EXIT TODAY: 2027-01-08 is the exit-by date (7-DTE floor)"] and before["events"] == []
    after = run(path, [150.0] * (n + 1))
    assert after["open"][0]["actions"][0].startswith("EXIT NOW: the exit-by date 2027-01-08 has passed")
    assert [e["kind"] for _, e in after["events"]] == ["EXIT_BY_DATE_PASSED"]
    expired = run(path, [150.0] * (DAYS.index(date(2027, 1, 15)) + 1))
    assert {e["kind"] for _, e in expired["events"]} == {"EXPIRED_OPEN", "EXIT_BY_DATE_PASSED"}


@pytest.mark.parametrize("exit_day,mark,expected", [
    ("2026-12-09", None, []),                                           # closed below 143.5 on 12-08, out the next session: no breach
    ("2026-12-10", None, ["INVALIDATION_UNACTIONED"]),                  # held through the close of 12-09
    ("2026-12-08", "2026-12-08", []),                                   # stop hit and exited the same session
    ("2026-12-10", "2026-12-08", ["INVALIDATION_UNACTIONED", "PREMIUM_STOP_UNACTIONED"]),
])
def test_breaches_found_after_the_owner_closed_are_still_recorded(path, exit_day, mark, expected):
    tid = open_trade(path)
    if mark:
        J.mark(trade_id=tid, bid=3.6, mark_time=f"{mark}T11:00:00-05:00", path=path, cfg=CFG)
    close_trade(path, tid, exit_day, underlying=142.0, price=3.0)        # no morning run happened while it was open
    out = run(path, [149.0, 143.0, 142.5, 142.0])
    assert sorted(e["kind"] for k, e in out["events"] if k == "violation") == expected and out["open"] == []
    assert all(e["session"] == exit_day for k, e in out["events"] if k == "violation")
    apply(path, out)
    card = G.scorecard(J.state(J.read(path), CFG), CFG, date(2026, 12, 10))
    assert card["violations"] == {k: 1 for k in expected} and card["exits_below_the_premium_stop"] == 1


def test_the_two_legs_are_frozen_only_after_the_owners_exit_and_then_never_change(path):
    tid = open_trade(path, plan_atr=9.9)                                # the plan's ATR is shown, never used by the trial
    closes, opens = [149.0, 151.0, 153.0, 146.0, 145.0, 144.0], {4: 145.5}          # stop 147.0 from the 153 close; 146 triggers
    assert run(path, closes, opens)["events"] == []                                  # still open: nothing computed
    exit_row = close_trade(path, tid, "2026-12-09")
    assert run(path, closes[:2])["events"] == []                                     # the bars have not reached the owner's exit
    assert run(path, closes[:3])["events"] == []                                     # the baseline is still active
    out = run(path, closes, opens)
    (kind, kw), = out["events"]
    b = kw["payload"]
    assert kind == "baseline_exit" and (b["status"], b["kind"], b["exit_price"], b["exit_session"]) == ("EXITED", "TRAIL_STOP", 145.5, "2026-12-11")
    assert (b["atr20"], b["atr_as_of_session"], b["plan_atr20"], b["entry_price"]) == (4.0, "2026-12-04", 9.9, 148.4)
    assert b["manual"] == [{"event_id": exit_row["event_id"], "session": "2026-12-09", "quantity": 2, "reason": "reversal_sign",
                            "underlying_typed": 153.4, "stored_close": 153.0}]
    assert out["open"] == []
    apply(path, out)
    assert run(path, closes, opens)["events"] == []                                  # written once
    J.correct(trade_id=tid, event_id=exit_row["event_id"], fields={"underlying_at_exit": 170.0}, why="pretend typo after settlement", path=path, cfg=CFG)
    trades = J.state(J.read(path), CFG)
    assert trades[tid]["exits"][0]["underlying_at_exit"] == 170.0 and len(trades[tid]["late_corrections"]) == 1
    rows, dropped = X.pairs(trades, 5.0)
    assert not dropped and rows[0]["manual_atr"] == pytest.approx((153.4 - 148.4) / 4) and trades[tid]["early_corrections"] == []
    assert rows[0]["baseline_atr"] == pytest.approx((145.5 * 0.9995 - 148.4) / 4) and rows[0]["entry_week"] == "2026-W50"
    assert (rows[0]["manual_hold_days"], rows[0]["baseline_hold_days"], rows[0]["exit_reason"]) == (2, 4, "reversal_sign")
    close_leg, _ = X.pairs(trades, 5.0, leg="stored_close")
    assert close_leg[0]["manual_atr"] == pytest.approx((153.0 - 148.4) / 4)
    card = G.scorecard(trades, CFG, date(2026, 12, 14))
    assert card["live"] == {"plans": 1, "rejected_plans": 0, "open": 0, "closed": 1} and card["baseline_settled"] == 1
    assert card["realised_pnl_usd"] == 250.0 and card["realised_r"] == 0.2 and card["exit_reasons"] == {"reversal_sign": 1}
    assert (card["sessions_held"], card["sessions_held_without_a_mark"]) == (2, 2) and card["entry_flags"] == {}
    assert card["invalidation_room_in_atr"] == {"median": 0.49, "max": 0.49}
    comp = card["comparison"]                             # the owner's running figure for settled trades: a metric, not a test
    assert (comp["label"], comp["settled_trades_used"], comp["not_usable"]) == (G.METRIC_LABEL, 1, {})
    assert comp["mean_manual_atr"] == pytest.approx(rows[0]["manual_atr"], abs=1e-4) and comp["mean_difference_atr"] == pytest.approx(rows[0]["d"], abs=1e-4)
    assert comp["manual_exit_better_in"] == int(rows[0]["d"] > 0) and "p_two_sided_cluster_sign_flip" not in comp and "p" not in comp
    assert G.scorecard(trades)["comparison"]["settled_trades_used"] is None            # without the rule set nothing is computed
    assert not any(k in card for k in ("mean_d_atr", "rows", "pairs", "d"))


def test_a_correction_made_before_settlement_is_what_gets_frozen(path):
    tid = open_trade(path)
    exit_row = close_trade(path, tid, "2026-12-09", underlying=1534.0)                # a slip of the finger
    J.correct(trade_id=tid, event_id=exit_row["event_id"], fields={"underlying_at_exit": 153.4}, why="typed one digit too many", path=path, cfg=CFG)
    out = run(path, [149.0, 151.0, 153.0, 146.0, 145.0], {4: 145.5})
    assert out["events"][0][1]["payload"]["manual"][0]["underlying_typed"] == 153.4
    apply(path, out)
    t = J.state(J.read(path), CFG)[tid]
    assert t["late_corrections"] == [] and [c["fields"] for c in t["early_corrections"]] == [["underlying_at_exit"]]


def test_no_baseline_is_computed_and_no_trade_settled_unless_the_data_authorization_names_the_trial(path):
    tid = open_trade(path)
    close_trade(path, tid, "2026-12-10", underlying=142.0, price=3.0)
    closes, opens = [149.0, 143.0, 142.5, 142.0, 141.0, 140.0], {4: 141.5}
    assert [k for k, _ in G.check(J.state(J.read(path), CFG), panel(closes, opens, history=True), [], CFG)["events"]] == ["violation"]
    off = run(path, closes, opens, settle=False)                        # screening only: the guard checks still run
    assert [(k, e.get("kind")) for k, e in off["events"]] == [("violation", "INVALIDATION_UNACTIONED")]
    on = run(path, closes, opens)
    assert [k for k, _ in on["events"]] == ["violation", "baseline_exit"]


def test_a_split_before_the_later_exit_and_a_missing_bar_end_the_comparison_for_that_trade(path):
    tid = open_trade(path)
    close_trade(path, tid, "2026-12-16", underlying=38.0, price=1.0)                  # the owner is out after the baseline, and after a split
    closes, opens = [149.0, 151.0, 153.0, 146.0, 145.0, 144.0, 36.0, 37.0], {4: 145.5}
    split = [{"ticker": "NVDA", "execution_date": "2026-12-15", "split_from": 1, "split_to": 4}]
    payload = run(path, closes, opens, split)["events"][-1][1]["payload"]
    assert payload["status"] == "SPLIT_DURING_TRADE" and "2026-12-16" in payload["detail"]
    assert run(path, closes, opens)["events"][-1][1]["payload"]["status"] == "EXITED"  # the same bars without the split


def test_a_missing_bar_is_given_five_sessions_before_the_trade_is_written_off(path):
    tid = open_trade(path)
    close_trade(path, tid, "2026-12-09")
    gap = [149.0, 151.0, 153.0, None, 150.0, 150.0, 150.0, 150.0]                     # no bar on 12-10
    assert [k for k, _ in run(path, gap)["events"]] == []                             # 4 sessions later: still waiting
    out = run(path, gap + [150.0])
    assert out["events"][0][1]["payload"]["status"] == "NO_DATA" and out["events"][0][1]["payload"]["missing_session"] == "2026-12-10"


def test_scorecard_counts_late_levels_and_unmarked_sessions(path):
    tid = open_trade(path, levels_as_of="2026-12-07")                                 # the plan's levels already held the entry day
    J.mark(trade_id=tid, bid=6.0, mark_time="2026-12-08T15:50:00-05:00", path=path, cfg=CFG)
    card = G.scorecard(J.state(J.read(path), CFG), CFG, date(2026, 12, 9))
    assert card["entry_flags"] == {"PLAN_LEVELS_NOT_BEFORE_ENTRY": 1}
    assert (card["sessions_held"], card["sessions_held_without_a_mark"]) == (3, 2)
    assert G.scorecard(J.state(J.read(path), CFG))["sessions_held_without_a_mark"] is None
