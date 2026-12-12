"""Step 4 of CYBORG-LEADER-v1: the discipline journal on made-up trades. No network, no market data."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from src.cyborg import journal as J, rules

CFG = rules.load()
REF = {"NVDA": {"type": "CS", "locale": "us", "name": "Nvidia Corp", "active": True},
       "SOXL": {"type": "ETF", "locale": "us", "name": "Direxion Daily Semiconductor Bull 3X Shares"},
       "SPY": {"type": "CS", "locale": "us", "name": "mislabelled"}}
LEVELS = {"as_of_session": "2026-12-04", "close": 148.0, "prior_day_high": 149.5, "prior_day_low": 146.2, "atr20": 4.0}
NOW = datetime(2026, 12, 7, 15, 5, tzinfo=timezone.utc)                    # Monday 10:05 ET
QUOTE = {"source": "MANUAL_OBSERVATION", "quote_time": "2026-12-07T10:03:00-05:00", "bid": 6.10, "ask": 6.30,
         "open_interest": 12000, "volume": 800, "delta": 0.52}


def after(stamp):
    """The journal's clock a minute after a typed fill time: a fill cannot be recorded before it happens."""
    return datetime.fromisoformat(stamp) + timedelta(minutes=1)


NO_WARNING = {"warning": False, "reason": "earnings expected about 2027-02-24 (SEC rule), after the expiry 2027-01-15"}


def plan(path, **over):
    kw = dict(mode="LIVE", underlying="NVDA", expiry="2027-01-15", strike=150, quote=QUOTE, underlying_price=148.2,
              invalidation_level=143.5, opening_range={"high": 149.1, "low": 146.9, "minutes": 15}, thesis="Leader above a rising 20/50, ORB long.",
              levels=LEVELS, reference=REF, earnings=NO_WARNING, now=NOW, path=path, cfg=CFG)
    kw.update(over)
    return J.plan(**kw)


@pytest.fixture
def path(tmp_path):
    return tmp_path / "journal.jsonl"


def test_a_clean_plan_is_recorded_with_the_guardrails_computed(path):
    row = plan(path)
    p = row["payload"]
    assert row["event_type"] == "PLAN" and row["trade_id"] == "L-0001" and row["config_sha256"] == rules.sha()
    assert p["contract"] == {"occ_symbol": "NVDA270115C00150000", "expiry": "2027-01-15", "strike": 150.0, "right": "call"}
    assert p["gate"] == {"status": "PASSED", "quote_status": "VERIFIED_LIVE", "dte": 39, "reasons": []}
    assert p["guardrails"] == {"invalidation_level": 143.5, "premium_stop_pct": 40.0, "forced_exit_dte": 7, "exit_by": "2027-01-08"}
    assert p["risk"]["premium_cap_usd"] is None and p["quote"]["spread_pct_of_mid"] == 3.23
    assert p["levels"]["atr20"] == 4.0 and p["levels"]["opening_range_high"] == 149.1 and p["evidence_label"] == "RULE_SCREEN_UNTESTED"
    assert J.verify(path)["status"] == "VERIFIED"


@pytest.mark.parametrize("over,needle", [
    (dict(underlying="SPY"), "index instrument or tracker"), (dict(underlying="TQQQ"), "index instrument or tracker"),
    (dict(underlying="SOXL"), "ETF or tracker on the CYBORG ban list"), (dict(underlying="SPXW"), "index instrument or tracker"),
    (dict(underlying="ZZZZ"), "not in the common-stock reference list"),
    (dict(expiry="2026-12-18"), "11 days to expiry"), (dict(expiry="2027-03-19"), "102 days to expiry"),
    (dict(quote={**QUOTE, "bid": 5.0, "ask": 6.3}), "spread 23.0% of mid"),
    (dict(quote={**QUOTE, "open_interest": 40}), "open interest 40 below 100"),
    (dict(quote={**QUOTE, "volume": 3}), "option volume 3 below 25"),
    (dict(quote={**QUOTE, "delta": 0.2}), "delta 0.2 below 0.45"),
    (dict(quote={**QUOTE, "quote_time": "2026-12-07T09:35:00-05:00"}), "observed 30 minutes ago"),
    (dict(quote={**QUOTE, "quote_time": "2026-12-07T10:30:00-05:00"}), "quote_time is in the future"),
    (dict(quote={**QUOTE, "bid": 0}), "one-sided or zero quote"),
    (dict(levels=None), "no ATR and prior-day levels"),
    (dict(earnings={"warning": True, "reason": "earnings expected about 2027-01-12"}), "pre-earnings warning not acknowledged"),
    (dict(earnings=None), "earnings dates were not loaded"),
])
def test_a_plan_that_breaks_a_rule_is_stored_as_rejected_and_takes_no_entry(path, over, needle):
    row = plan(path, **over)
    assert row["event_type"] == "PLAN_REJECTED"
    reasons = row["payload"].get("reasons") or row["payload"]["gate"]["reasons"]
    assert any(needle in r for r in reasons), reasons
    with pytest.raises(J.JournalError, match="rejected at the plan"):
        J.enter(trade_id=row["trade_id"], quantity=1, avg_price=6.2, fill_time="2026-12-07T10:06:00-05:00", underlying_at_entry=148.3, path=path, cfg=CFG)


def test_quotes_outside_the_stock_option_session_are_refused(path):
    late = datetime(2026, 12, 7, 21, 5, tzinfo=timezone.utc)               # 16:05 ET: after the 16:00 close
    row = plan(path, now=late, quote={**QUOTE, "quote_time": "2026-12-07T16:03:00-05:00"})
    assert row["event_type"] == "PLAN_REJECTED" and "outside a regular session" in row["payload"]["gate"]["reasons"][0]
    holiday = datetime(2026, 12, 25, 15, 5, tzinfo=timezone.utc)
    row = plan(path, now=holiday, quote={**QUOTE, "quote_time": "2026-12-25T10:03:00-05:00"}, expiry="2027-01-22")
    assert row["event_type"] == "PLAN_REJECTED" and "outside a regular session" in row["payload"]["gate"]["reasons"][0]
    weekend = datetime(2026, 12, 5, 15, 5, tzinfo=timezone.utc)
    row = plan(path, now=weekend, quote={**QUOTE, "quote_time": "2026-12-05T10:03:00-05:00"})
    assert row["event_type"] == "PLAN_REJECTED" and "CLOSING_SNAPSHOT" in row["payload"]["gate"]["reasons"][0]


def test_an_acknowledged_earnings_warning_passes_and_is_kept_on_the_record(path):
    row = plan(path, earnings={"warning": True, "reason": "earnings expected about 2027-01-12"}, ack_earnings=True)
    assert row["event_type"] == "PLAN" and row["payload"]["earnings"] == {"warning": True, "reason": "earnings expected about 2027-01-12", "acknowledged": True}


@pytest.mark.parametrize("over", [dict(invalidation_level=148.2), dict(invalidation_level=0), dict(opening_range={"high": 146, "low": 147, "minutes": 15}),
                                  dict(opening_range={"high": 149, "low": 147, "minutes": 10}), dict(opening_range=None), dict(thesis="up"),
                                  dict(thesis="call me at someone@example.com about it"), dict(quote={**QUOTE, "source": "TRADINGVIEW_MCP"}),
                                  dict(quote={k: v for k, v in QUOTE.items() if k != "quote_time"}), dict(quote={**QUOTE, "delta": 52}),
                                  dict(quote={**QUOTE, "quote_time": "2026-12-07T10:03:00"}), dict(quote={**QUOTE, "volume": None}),
                                  dict(mode="REAL"), dict(expiry="Jan 15"), dict(strike=-5)])
def test_malformed_input_writes_nothing(path, over):
    with pytest.raises(J.JournalError):
        plan(path, **over)
    assert not path.exists()


def test_entry_fixes_r_as_the_premium_paid_with_no_cap_and_computes_the_stop_and_exit_date(path):
    tid = plan(path)["trade_id"]
    row = J.enter(trade_id=tid, quantity=12, avg_price=6.25, fill_time="2026-12-07T10:06:00-05:00", underlying_at_entry=148.4, fees_usd=7.8,
                  now=NOW, path=path, cfg=CFG)
    d = row["payload"]["derived"]
    assert d["premium_paid_usd"] == 7500.0 and d["r_usd"] == 7507.8          # far above the Desk's $400: no cap here
    assert d["premium_stop"] == 3.75 and d["exit_by"] == "2027-01-08" and d["dte_at_fill"] == 39 and d["flags"] == []
    assert d["baseline"] == {"entry_price": 148.4, "atr20": 4.0, "atr_as_of_session": "2026-12-04", "atr_multiple": 1.5}
    t = J.state(J.read(path), CFG)[tid]
    assert t["status"] == "OPEN" and t["open_quantity"] == 12
    with pytest.raises(J.JournalError, match="already has an entry"):
        J.enter(trade_id=tid, quantity=1, avg_price=6.2, fill_time="2026-12-07T10:07:00-05:00", underlying_at_entry=148.3, path=path, cfg=CFG)
    with pytest.raises(J.JournalError):
        J.enter(trade_id="L-0099", quantity=1, avg_price=6.2, fill_time="2026-12-07T10:07:00-05:00", underlying_at_entry=148.3, path=path, cfg=CFG)


def test_entry_flags_what_the_plan_did_not_cover(path):
    tid = plan(path)["trade_id"]
    row = J.enter(trade_id=tid, quantity=1, avg_price=6.25, fill_time="2026-12-07T09:40:00-05:00", underlying_at_entry=143.0, now=NOW, path=path, cfg=CFG)
    assert row["payload"]["derived"]["flags"] == ["FILL_BEFORE_PLAN", "INVALIDATION_NOT_BELOW_ENTRY"]
    tid2 = plan(path, strike=155)["trade_id"]
    row = J.enter(trade_id=tid2, quantity=1, avg_price=6.25, fill_time="2026-12-28T10:00:00-05:00", underlying_at_entry=150,
                  now=after("2026-12-28T10:00:00-05:00"), path=path, cfg=CFG)
    assert row["payload"]["derived"]["flags"] == ["DTE_OUTSIDE_RULE_AT_FILL"] and row["payload"]["derived"]["dte_at_fill"] == 18
    tid3 = plan(path, strike=160)["trade_id"]
    with pytest.raises(J.JournalError, match="not a trading session"):
        J.enter(trade_id=tid3, quantity=1, avg_price=6.25, fill_time="2026-12-12T10:00:00-05:00", underlying_at_entry=150, path=path, cfg=CFG)
    with pytest.raises(J.JournalError, match="not a trading session"):                 # before the calendar this rule set covers
        J.enter(trade_id=tid3, quantity=1, avg_price=6.25, fill_time="2026-07-01T10:00:00-04:00", underlying_at_entry=150, path=path, cfg=CFG)
    with pytest.raises(J.JournalError, match="in the future"):
        J.enter(trade_id=tid3, quantity=1, avg_price=6.25, fill_time="2026-12-08T10:00:00-05:00", underlying_at_entry=150, now=NOW, path=path, cfg=CFG)
    assert J.state(J.read(path), CFG)[tid3]["entry"] is None


def test_marks_exits_and_the_closed_trade(path):
    tid = plan(path)["trade_id"]
    J.enter(trade_id=tid, quantity=4, avg_price=6.25, fill_time="2026-12-07T10:06:00-05:00", underlying_at_entry=148.4, fees_usd=2.6, now=NOW, path=path, cfg=CFG)
    ok = J.mark(trade_id=tid, bid=5.9, mark_time="2026-12-08T15:55:00-05:00", underlying=147.9, path=path, cfg=CFG)
    hit = J.mark(trade_id=tid, bid=3.75, mark_time="2026-12-09T15:55:00-05:00", path=path, cfg=CFG)
    assert ok["payload"]["stop_breached"] is False and hit["payload"]["stop_breached"] is True and hit["payload"]["premium_stop"] == 3.75
    with pytest.raises(J.JournalError, match="in the future"):                         # an exit cannot be dated ahead of the clock
        J.exit(trade_id=tid, quantity=1, avg_price=8.0, fill_time="2026-12-10T11:00:00-05:00", underlying_at_exit=153.0, reason="reversal_sign",
               now=after("2026-12-09T15:55:00-05:00"), path=path, cfg=CFG)
    with pytest.raises(J.JournalError, match="not a trading session"):
        J.exit(trade_id=tid, quantity=1, avg_price=8.0, fill_time="2026-12-12T11:00:00-05:00", underlying_at_exit=153.0, reason="reversal_sign",
               now=after("2026-12-12T11:00:00-05:00"), path=path, cfg=CFG)
    a = J.exit(trade_id=tid, quantity=1, avg_price=8.0, fill_time="2026-12-10T11:00:00-05:00", underlying_at_exit=153.0, reason="reversal_sign",
               fees_usd=0.65, now=after("2026-12-10T11:00:00-05:00"), path=path, cfg=CFG)
    assert a["payload"]["derived"] == {"exit_session": "2026-12-10", "pnl_usd": 173.7, "r_multiple": 0.2776, "premium_return_pct": 28.0, "flags": []}
    with pytest.raises(J.JournalError, match="3 contract"):
        J.exit(trade_id=tid, quantity=4, avg_price=8.0, fill_time="2026-12-10T11:01:00-05:00", underlying_at_exit=153.0, reason="target", path=path, cfg=CFG)
    with pytest.raises(J.JournalError):
        J.exit(trade_id=tid, quantity=1, avg_price=8.0, fill_time="2026-12-10T11:01:00-05:00", underlying_at_exit=153.0, reason="felt like it", path=path, cfg=CFG)
    with pytest.raises(J.JournalError, match="before the entry"):
        J.exit(trade_id=tid, quantity=1, avg_price=8.0, fill_time="2026-12-07T09:00:00-05:00", underlying_at_exit=153.0, reason="target", path=path, cfg=CFG)
    late = J.exit(trade_id=tid, quantity=2, avg_price=2.0, fill_time="2027-01-11T10:00:00-05:00", underlying_at_exit=141.0, reason="time_floor",
                  now=after("2027-01-11T10:00:00-05:00"), path=path, cfg=CFG)
    assert late["payload"]["derived"]["flags"] == ["EXIT_AFTER_EXIT_BY_DATE"]
    with pytest.raises(J.JournalError, match="above 0"):
        J.exit(trade_id=tid, quantity=1, avg_price=0, fill_time="2027-01-15T16:00:00-05:00", underlying_at_exit=140.0, reason="other", path=path, cfg=CFG)
    dead = J.exit(trade_id=tid, quantity=1, avg_price=0, fill_time="2027-01-15T16:00:00-05:00", underlying_at_exit=140.0, reason="expired",
                  now=after("2027-01-15T16:00:00-05:00"), path=path, cfg=CFG)
    assert dead["payload"]["derived"]["flags"] == ["EXIT_AFTER_EXIT_BY_DATE", "EXPIRED"] and dead["payload"]["derived"]["r_multiple"] == -1.0
    t = J.state(J.read(path), CFG)[tid]
    assert t["status"] == "CLOSED" and t["open_quantity"] == 0 and t["closed_session"] == "2027-01-15"
    assert t["pnl_usd"] == pytest.approx(173.7 + (400 - 1250 - 1.3) + (0 - 625 - 0.65), abs=0.01)
    assert t["r_multiple"] == pytest.approx(t["pnl_usd"] / 2502.6, abs=1e-4)
    with pytest.raises(J.JournalError, match="CLOSED"):
        J.mark(trade_id=tid, bid=1, mark_time="2027-01-15T16:00:00-05:00", path=path, cfg=CFG)


def test_violations_are_written_once_and_the_baseline_only_after_the_owners_exit(path):
    tid = plan(path)["trade_id"]
    J.enter(trade_id=tid, quantity=1, avg_price=6.25, fill_time="2026-12-07T10:06:00-05:00", underlying_at_entry=148.4, now=NOW, path=path, cfg=CFG)
    assert J.violation(trade_id=tid, kind="PREMIUM_STOP_UNACTIONED", detail="bid 3.70 on 12-09, still open on 12-10", session="2026-12-10", path=path, cfg=CFG)
    assert J.violation(trade_id=tid, kind="PREMIUM_STOP_UNACTIONED", detail="again", session="2026-12-11", path=path, cfg=CFG) is None
    with pytest.raises(J.JournalError):
        J.violation(trade_id=tid, kind="MADE_UP", detail="x", session="2026-12-10", path=path, cfg=CFG)
    with pytest.raises(J.JournalError, match="only after the owner's own exit"):
        J.baseline_exit(trade_id=tid, payload={"exit_session": "2026-12-09"}, path=path, cfg=CFG)
    J.exit(trade_id=tid, quantity=1, avg_price=3.0, fill_time="2026-12-10T10:00:00-05:00", underlying_at_exit=142.0, reason="premium_stop",
           now=after("2026-12-10T10:00:00-05:00"), path=path, cfg=CFG)
    assert J.baseline_exit(trade_id=tid, payload={"exit_session": "2026-12-09", "exit_price": 143.0}, path=path, cfg=CFG)
    assert J.baseline_exit(trade_id=tid, payload={"exit_session": "2026-12-10", "exit_price": 1.0}, path=path, cfg=CFG) is None
    t = J.state(J.read(path), CFG)[tid]
    assert [v["kind"] for v in t["violations"]] == ["PREMIUM_STOP_UNACTIONED"] and t["baseline_exit"]["exit_price"] == 143.0
    J.note(trade_id=tid, text="Held through the stop hoping for a bounce.", path=path, cfg=CFG)
    assert J.state(J.read(path), CFG)[tid]["notes"][0]["text"].startswith("Held")


def test_a_correction_keeps_the_original_line_and_recomputes_the_trade(path):
    tid = plan(path)["trade_id"]
    e = J.enter(trade_id=tid, quantity=1, avg_price=62.5, fill_time="2026-12-07T10:06:00-05:00", underlying_at_entry=148.4, now=NOW, path=path, cfg=CFG)
    J.correct(trade_id=tid, event_id=e["event_id"], fields={"avg_price": 6.25, "quantity": 2}, why="typed 62.5 for 6.25", path=path, cfg=CFG)
    t = J.state(J.read(path), CFG)[tid]
    assert t["entry"]["avg_price"] == 6.25 and t["entry"]["r_usd"] == 1250.0 and t["entry"]["premium_stop"] == 3.75 and t["open_quantity"] == 2
    assert J.read(path)[1]["payload"]["raw"]["avg_price"] == 62.5
    for bad in (dict(fields={"strike": 1}), dict(fields={}), dict(fields={"avg_price": -1}), dict(fields={"avg_price": 6}, why="x"),
                dict(event_id="nope")):
        with pytest.raises(J.JournalError):
            J.correct(**{**dict(trade_id=tid, event_id=e["event_id"], fields={"avg_price": 6.3}, why="typo again", path=path, cfg=CFG), **bad})


def test_a_correction_cannot_move_a_fill_off_a_session_into_the_future_or_out_of_order_and_writes_nothing_when_refused(path):
    tid = plan(path)["trade_id"]
    e = J.enter(trade_id=tid, quantity=2, avg_price=6.25, fill_time="2026-12-07T10:06:00-05:00", underlying_at_entry=148.4, now=NOW, path=path, cfg=CFG)
    x = J.exit(trade_id=tid, quantity=2, avg_price=7.0, fill_time="2026-12-09T11:00:00-05:00", underlying_at_exit=151.0, reason="target",
               now=after("2026-12-09T11:00:00-05:00"), path=path, cfg=CFG)
    later = after("2026-12-10T12:00:00-05:00")
    n = len(J.read(path))
    kw = dict(trade_id=tid, why="moving the date", now=later, path=path, cfg=CFG)
    for event, fields, needle in (
            (e, {"fill_time": "2026-12-06T10:06:00-05:00"}, "not a trading session"),      # a Sunday
            (e, {"fill_time": "2026-07-01T10:06:00-04:00"}, "not a trading session"),      # before the calendar and the store
            (e, {"fill_time": "2026-12-25T10:06:00-05:00"}, "not a trading session"),      # a holiday
            (x, {"fill_time": "2026-12-11T11:00:00-05:00"}, "in the future"),
            (e, {"fill_time": "2026-12-10T10:06:00-05:00"}, "before the entry fill"),      # the entry after its own exit
            (x, {"fill_time": "2026-12-04T11:00:00-05:00"}, "before the entry fill"),
            (x, {"quantity": 3}, "more contracts exited than entered")):
        with pytest.raises(J.JournalError, match=needle):
            J.correct(event_id=event["event_id"], fields=fields, **kw)
    assert len(J.read(path)) == n                                                       # a refused correction leaves no line
    J.correct(event_id=x["event_id"], fields={"fill_time": "2026-12-08T11:00:00-05:00", "underlying_at_exit": 150.0}, **kw)
    t = J.state(J.read(path), CFG)[tid]
    assert t["closed_session"] == "2026-12-08" and [c["fields"] for c in t["early_corrections"]] == [["fill_time", "underlying_at_exit"]]
    assert t["late_corrections"] == []
    J.baseline_exit(trade_id=tid, payload={"status": "EXITED"}, now=later, path=path, cfg=CFG)
    J.correct(event_id=x["event_id"], fields={"underlying_at_exit": 150.5}, **kw)
    t = J.state(J.read(path), CFG)[tid]
    assert len(t["early_corrections"]) == 1 and [c["fields"] for c in t["late_corrections"]] == [["underlying_at_exit"]]


def test_an_edited_journal_is_detected_and_refuses_further_writes(path):
    plan(path)
    plan(path, strike=155)
    assert [r["trade_id"] for r in J.read(path)] == ["L-0001", "L-0002"]
    lines = path.read_text().splitlines()
    row = json.loads(lines[0])
    row["payload"]["guardrails"]["invalidation_level"] = 100.0
    path.write_text("\n".join([json.dumps(row, sort_keys=True, separators=(",", ":"))] + lines[1:]) + "\n")
    assert J.verify(path)["status"] == "BROKEN"
    with pytest.raises(J.JournalError, match="hash mismatch"):
        plan(path)


def test_state_carries_the_journal_lines_clock_and_rule_set_hash_the_forward_trial_reads(path):
    tid = plan(path)["trade_id"]
    late = datetime(2026, 12, 7, 16, 30, tzinfo=timezone.utc)                # journaled 84 minutes after the fill
    J.enter(trade_id=tid, quantity=1, avg_price=6.2, fill_time="2026-12-07T10:06:00-05:00", underlying_at_entry=148.3, now=late, path=path, cfg=CFG)
    t = J.state(J.read(path), CFG)[tid]
    assert (t["entry"]["seq"], t["entry"]["recorded_at"], t["config_sha256"]) == (2, "2026-12-07T16:30:00Z", rules.sha())
    assert t["entry"]["flags"] == [] and t["baseline_seq"] is None and t["late_corrections"] == [] == t["early_corrections"]
    same_day = plan(path, strike=155, levels={**LEVELS, "as_of_session": "2026-12-07"})["trade_id"]
    J.enter(trade_id=same_day, quantity=1, avg_price=6.2, fill_time="2026-12-07T10:06:00-05:00", underlying_at_entry=148.3, now=NOW, path=path, cfg=CFG)
    assert J.state(J.read(path), CFG)[same_day]["entry"]["flags"] == ["PLAN_LEVELS_NOT_BEFORE_ENTRY"]


def test_a_plan_needs_an_expiry_that_is_a_trading_session(path):
    for bad in ("2027-01-16", "2027-03-26", "2028-03-17"):                   # a Saturday, Good Friday, beyond the calendar
        with pytest.raises(J.JournalError, match="not a trading session"):
            plan(path, expiry=bad)
    assert not path.exists()
    assert plan(path, expiry="2027-01-08")["event_type"] == "PLAN"           # a weekly expiry on a Friday session


def test_one_contract_holds_one_open_trade_at_a_time(path):
    first = plan(path)["trade_id"]
    e = J.enter(trade_id=first, quantity=1, avg_price=6.25, fill_time="2026-12-07T10:06:00-05:00", underlying_at_entry=148.4, now=NOW, path=path, cfg=CFG)
    again = plan(path)["trade_id"]
    n = len(J.read(path))
    kw = dict(quantity=1, avg_price=6.0, fill_time="2026-12-07T10:07:00-05:00", underlying_at_entry=148.0, now=NOW, path=path, cfg=CFG)
    with pytest.raises(J.JournalError, match="L-0001 is already open on NVDA270115C00150000: a scale-in is one trade"):
        J.enter(trade_id=again, **kw)
    assert len(J.read(path)) == n                                            # the refused entry left no line
    J.correct(trade_id=first, event_id=e["event_id"], fields={"quantity": 2, "avg_price": 6.125}, why="scaled in: one more at 6.00", now=NOW, path=path, cfg=CFG)
    assert J.state(J.read(path), CFG)[first]["open_quantity"] == 2
    book = path.with_name("journal_paper.jsonl")                             # a paper trade is not a position at the broker:
    paper = plan(book, mode="PAPER")["trade_id"]                             # it lives in the paper journal, on the same contract
    assert J.enter(trade_id=paper, quantity=1, quote={"bid": 6.1, "ask": 6.3}, fill_time=NOW.isoformat(), underlying_at_entry=148.0,
                   now=NOW, path=book, cfg=CFG)["event_type"] == "ENTRY"
    other = plan(path, strike=155)["trade_id"]                               # another contract is another position
    assert J.enter(trade_id=other, **kw)["event_type"] == "ENTRY"
    x = J.exit(trade_id=first, quantity=2, avg_price=7.0, fill_time="2026-12-07T11:00:00-05:00", underlying_at_exit=150.0, reason="target",
               now=after("2026-12-07T11:00:00-05:00"), path=path, cfg=CFG)
    later = after("2026-12-07T11:30:00-05:00")                               # sold and bought again the same day: a new trade
    assert J.enter(trade_id=again, quantity=1, avg_price=6.4, fill_time="2026-12-07T11:20:00-05:00", underlying_at_entry=149.5, now=later,
                   path=path, cfg=CFG)["event_type"] == "ENTRY"
    with pytest.raises(J.JournalError, match="would reopen L-0001 while L-0002 is open"):
        J.correct(trade_id=first, event_id=x["event_id"], fields={"quantity": 1}, why="only one was sold", now=later, path=path, cfg=CFG)


def test_an_expiry_is_dated_by_the_contract_never_typed(path):
    tid = plan(path)["trade_id"]
    J.enter(trade_id=tid, quantity=2, avg_price=6.25, fill_time="2026-12-07T10:06:00-05:00", underlying_at_entry=148.4, now=NOW, path=path, cfg=CFG)
    monday = datetime(2027, 1, 19, 14, 0, tzinfo=timezone.utc)               # the Tuesday after a holiday weekend, in fact
    kw = dict(trade_id=tid, underlying_at_exit=140.0, reason="expired", path=path, cfg=CFG)
    with pytest.raises(J.JournalError, match="expires on 2027-01-15: an expiry is recorded after it has happened"):
        J.exit(quantity=2, avg_price=0, fill_time="2027-01-14T16:00:00-05:00", now=after("2027-01-14T16:00:00-05:00"), **kw)
    for quantity, price in ((1, 0), (2, 0.05)):
        with pytest.raises(J.JournalError, match="every open contract \\(2\\) at price 0"):
            J.exit(quantity=quantity, avg_price=price, fill_time=monday.isoformat(), now=monday, **kw)
    row = J.exit(quantity=2, avg_price=0, fill_time=monday.isoformat(), now=monday, **kw)      # typed as today: dated on the expiry
    assert row["payload"]["raw"]["fill_time"] == "2027-01-15T21:00:00Z" and row["payload"]["derived"]["exit_session"] == "2027-01-15"
    assert row["payload"]["derived"]["flags"] == ["EXIT_AFTER_EXIT_BY_DATE", "EXPIRED"] and row["recorded_at"] == "2027-01-19T14:00:00Z"
    with pytest.raises(J.JournalError, match="dated on the contract's expiry date"):
        J.correct(trade_id=tid, event_id=row["event_id"], fields={"fill_time": "2027-01-14T15:00:00-05:00"}, why="it was sold the day before",
                  now=monday, path=path, cfg=CFG)
    J.correct(trade_id=tid, event_id=row["event_id"], fields={"fill_time": "2027-01-14T15:00:00-05:00", "reason": "other", "avg_price": 0.05},
              why="it was sold the day before, for a nickel", now=monday, path=path, cfg=CFG)
    assert J.state(J.read(path), CFG)[tid]["closed_session"] == "2027-01-14"
    with pytest.raises(J.JournalError, match="dated on the contract's expiry date"):
        J.correct(trade_id=tid, event_id=row["event_id"], fields={"reason": "expired"}, why="no, it expired", now=monday, path=path, cfg=CFG)


def test_the_frozen_line_is_not_written_over_a_fill_or_a_correction_that_arrived_meanwhile(path):
    tid = plan(path)["trade_id"]
    J.enter(trade_id=tid, quantity=1, avg_price=6.25, fill_time="2026-12-07T10:06:00-05:00", underlying_at_entry=148.4, now=NOW, path=path, cfg=CFG)
    x = J.exit(trade_id=tid, quantity=1, avg_price=7.0, fill_time="2026-12-09T11:00:00-05:00", underlying_at_exit=151.0, reason="target",
               now=after("2026-12-09T11:00:00-05:00"), path=path, cfg=CFG)
    seen, later = len(J.read(path)), after("2026-12-10T12:00:00-05:00")       # the morning run read the journal here...
    J.note(trade_id=tid, text="A note changes nothing the trial reads.", now=later, path=path, cfg=CFG)
    J.correct(trade_id=tid, event_id=x["event_id"], fields={"underlying_at_exit": 150.0}, why="read the price again", now=later, path=path, cfg=CFG)
    stale = {"status": "EXITED", "computed_from": "the exit price before the correction"}
    assert J.baseline_exit(trade_id=tid, payload=stale, seen=seen, now=later, path=path, cfg=CFG) is None       # ...so its line is not written
    assert J.state(J.read(path), CFG)[tid]["baseline_exit"] is None
    row = J.baseline_exit(trade_id=tid, payload={"status": "EXITED"}, seen=len(J.read(path)), now=later, path=path, cfg=CFG)
    assert row["event_type"] == "BASELINE_EXIT" and J.state(J.read(path), CFG)[tid]["early_corrections"][0]["fields"] == ["underlying_at_exit"]
