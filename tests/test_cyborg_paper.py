"""The paper week of CYBORG-LEADER-v1 (owner, 2026-12-07): the separate paper journal and its scorecard, on made-up
trades and made-up bars. No network, no market data."""
import importlib.util
import json
from datetime import date, datetime, timedelta, timezone

import pytest

from src.cyborg import app, data, guard as G, journal as J, paper, paper_ledger, rules
from tests.test_cyborg_app import ALL, CFG, DAYS, MON, SAT, Client, auth, filings
from tests.test_cyborg_journal import LEVELS, NO_WARNING, NOW, REF, plan

assert filings and DAYS


@pytest.fixture(autouse=True)
def exposure_recorded(monkeypatch):
    monkeypatch.setattr(data, "exposures_missing", lambda *a: [])    # the owner-approved protected.py entries, assumed here


@pytest.fixture
def path(tmp_path):
    return tmp_path / "journal.jsonl"


@pytest.fixture
def book(tmp_path):
    return tmp_path / "journal_paper.jsonl"


@pytest.fixture
def env(tmp_path):
    return dict(root=tmp_path / "store", journal_path=tmp_path / "journal_paper.jsonl", out_dir=tmp_path / "reports", rows=auth(),
                http=filings, ua="Test Person t@example.com", finnhub=lambda s, d: None, sleep=lambda s: None, log=lambda s: None)


def paper_grant(*uses):
    """The owner's paper grant, as scripts/cyborg/paper_records.py writes it."""
    return {"event_type": "research_decision", "name": data.PAPER_USE_RECORD,
            "payload": {"authorization": CFG["data"]["collection_authorization"],
                        "uses": {u: {"owner_statement": f"synthetic: the {u} may read the bars"} for u in uses}}}


def test_paper_trades_live_in_their_own_journal_and_the_two_never_mix(path, book):
    assert (J.book(path), J.book(book), J.book(J.PATH), J.book(J.PAPER_PATH)) == ("LIVE", "PAPER", "LIVE", "PAPER")
    assert J.path_for("PAPER") == J.PAPER_PATH != J.path_for("LIVE") == J.PATH
    with pytest.raises(J.JournalError, match="kept in the paper journal"):
        plan(path, mode="PAPER")
    with pytest.raises(J.JournalError, match="takes paper trades only"):
        plan(book)
    assert not path.exists() and not book.exists()                           # a refused plan leaves no line in either file
    assert plan(book, mode="PAPER")["trade_id"] == "P-0001" and plan(path)["trade_id"] == "L-0001"
    with pytest.raises(J.JournalError, match="P- trades are in the paper journal: add --paper"):
        J.enter(trade_id="P-0001", quantity=1, avg_price=6.3, fill_time=NOW.isoformat(), underlying_at_entry=148.4, now=NOW, path=path, cfg=CFG)
    with pytest.raises(J.JournalError, match="L- trades are in the live journal: drop --paper"):
        J.mark(trade_id="L-0001", bid=5.0, mark_time=NOW.isoformat(), now=NOW, path=book, cfg=CFG)
    assert [r["mode"] for r in J.read(book)] == ["PAPER"] and [r["mode"] for r in J.read(path)] == ["LIVE"]
    assert J.verify(book)["status"] == "VERIFIED" and J.read(book)[0]["config_sha256"] == rules.sha()


def test_a_paper_entry_is_filled_at_the_ask_and_a_paper_exit_at_the_bid_never_at_a_typed_price(book):
    tid = plan(book, mode="PAPER")["trade_id"]
    kw = dict(trade_id=tid, path=book, cfg=CFG)
    fill = dict(quantity=2, fill_time=NOW.isoformat(), underlying_at_entry=148.4, now=NOW)
    with pytest.raises(J.JournalError, match="filled at the ask you type"):
        J.enter(avg_price=6.2, **fill, **kw)                                 # the mid, or any other typed price
    with pytest.raises(J.JournalError, match="needs the bid and the ask"):
        J.enter(**fill, **kw)
    with pytest.raises(J.JournalError, match="ask is below bid"):
        J.enter(quote={"bid": 6.4, "ask": 6.3}, **fill, **kw)
    with pytest.raises(J.JournalError, match="carries the journal's clock"):   # typed 25 minutes back
        J.enter(quote={"bid": 6.1, "ask": 6.3}, **{**fill, "fill_time": "2026-12-07T09:40:00-05:00"}, **kw)
    for when in (datetime(2026, 12, 7, 22, 0, tzinfo=timezone.utc), datetime(2026, 12, 12, 15, 5, tzinfo=timezone.utc),
                 datetime(2026, 12, 8, 14, 0, tzinfo=timezone.utc)):          # 17:00 ET, a Saturday, 09:00 ET
        with pytest.raises(J.JournalError, match="needs a live quote"):
            J.enter(quote={"bid": 6.1, "ask": 6.3}, **{**fill, "fill_time": when.isoformat(), "now": when}, **kw)
    assert len(J.read(book)) == 1                                            # nothing refused left a line
    e = J.enter(quote={"bid": 6.1, "ask": 6.3}, **fill, **kw)
    raw, d = e["payload"]["raw"], e["payload"]["derived"]
    assert e["mode"] == "PAPER" and raw["avg_price"] == 6.3 and raw["fill_basis"] == "PAPER_AT_ASK"
    assert raw["quote"] == {"bid": 6.1, "ask": 6.3, "mid": 6.2, "spread_pct_of_mid": 3.23, "quote_time": raw["fill_time"],
                            "source": "MANUAL_OBSERVATION", "filled_at": "ask"}
    assert d["r_usd"] == 1260.0 and d["premium_stop"] == 3.78 and d["flags"] == []          # R is the premium at the ask
    later = NOW + timedelta(hours=2)
    out = dict(quantity=2, fill_time=later.isoformat(), underlying_at_exit=152.0, reason="target", now=later)
    with pytest.raises(J.JournalError, match="filled at the bid you type"):
        J.exit(avg_price=7.25, **out, **kw)
    with pytest.raises(J.JournalError, match="bid must be a number above 0"):  # no sale at a zero bid
        J.exit(quote={"bid": 0, "ask": 0.05}, **out, **kw)
    x = J.exit(quote={"bid": 7.1, "ask": 7.4}, **out, **kw)
    assert x["payload"]["raw"]["avg_price"] == 7.1 and x["payload"]["raw"]["fill_basis"] == "PAPER_AT_BID"
    assert x["payload"]["raw"]["quote"]["filled_at"] == "bid" and x["payload"]["derived"]["pnl_usd"] == 160.0
    assert x["payload"]["derived"]["premium_return_pct"] == pytest.approx(100 * (7.1 / 6.3 - 1), abs=0.01)
    t = J.state(J.read(book), CFG)[tid]
    assert t["status"] == "CLOSED" and t["entry"]["flags"] == [] and t["exits"][0]["flags"] == []
    with pytest.raises(J.JournalError, match="fill_time cannot be corrected"):
        J.correct(event_id=e["event_id"], fields={"fill_time": "2026-12-07T09:35:00-05:00"}, why="would back-date the paper fill", now=later, **kw)
    J.correct(event_id=e["event_id"], fields={"avg_price": 6.0}, why="pretend the ask was lower", now=later, **kw)
    t = J.state(J.read(book), CFG)[tid]
    assert t["entry"]["avg_price"] == 6.0 and t["entry"]["quote"]["ask"] == 6.3 and "PAPER_FILL_PRICE_CORRECTED" in t["entry"]["flags"]
    card = G.scorecard(J.state(J.read(book), CFG), CFG, date(2026, 12, 7), "PAPER")
    assert card["outcomes"]["fill_prices_corrected"] == 1 and card["book"] == "PAPER" and "live" not in card


def test_a_paper_trade_that_expires_is_recorded_at_zero_on_the_expiry_date(book):
    tid = plan(book, mode="PAPER")["trade_id"]
    J.enter(trade_id=tid, quantity=1, quote={"bid": 6.1, "ask": 6.3}, fill_time=NOW.isoformat(), underlying_at_entry=148.4, now=NOW, path=book, cfg=CFG)
    after_expiry = datetime(2027, 1, 15, 22, 0, tzinfo=timezone.utc)
    x = J.exit(trade_id=tid, quantity=1, fill_time=after_expiry.isoformat(), underlying_at_exit=140.0, reason="expired", now=after_expiry,
               path=book, cfg=CFG)
    assert x["payload"]["raw"]["avg_price"] == 0 and x["payload"]["derived"]["exit_session"] == "2027-01-15"
    card = G.scorecard(J.state(J.read(book), CFG), CFG, date(2027, 1, 15), "PAPER")
    assert card["expired_worthless"] == 1 and card["outcomes"]["win_rate_pct"] == 0.0 and card["outcomes"]["mean_premium_return_pct"] == -100.0


def test_a_live_trade_still_takes_the_typed_fill_and_refuses_a_quote(path):
    tid = plan(path)["trade_id"]
    kw = dict(trade_id=tid, quantity=1, fill_time="2026-12-07T10:06:00-05:00", underlying_at_entry=148.4, now=NOW, path=path, cfg=CFG)
    for bad in (dict(quote={"bid": 6.1, "ask": 6.3}), dict(avg_price=6.25, quote={"bid": 6.1, "ask": 6.3}), {}):
        with pytest.raises(J.JournalError, match="a live entry records the fill you made at the broker"):
            J.enter(**bad, **kw)
    e = J.enter(avg_price=6.25, **kw)
    assert e["payload"]["raw"]["avg_price"] == 6.25 and "fill_basis" not in e["payload"]["raw"]
    out = dict(trade_id=tid, quantity=1, fill_time="2026-12-07T11:00:00-05:00", underlying_at_exit=150.0, reason="target",
               now=datetime(2026, 12, 7, 16, 1, tzinfo=timezone.utc), path=path, cfg=CFG)
    with pytest.raises(J.JournalError, match="a live exit records the fill you made at the broker"):
        J.exit(quote={"bid": 7.0, "ask": 7.2}, **out)
    assert J.exit(avg_price=7.0, **out)["payload"]["raw"]["avg_price"] == 7.0
    card = G.scorecard(J.state(J.read(path), CFG), CFG, date(2026, 12, 7))
    assert card["book"] == "LIVE" and card["live"] == card["counts"] and card["outcomes"]["trades"][0]["filled_at"] == "typed price"
    assert G.scorecard(J.state(J.read(path), CFG), CFG, date(2026, 12, 7), "PAPER")["counts"]["plans"] == 0


def test_the_paper_book_is_checked_and_settled_only_on_the_owners_paper_grant(env, tmp_path):
    cl = Client()
    book = env["journal_path"]
    granted = {**env, "rows": auth() + [paper_grant("paper_exit_comparison")]}
    assert data.paper_use_granted("paper_exit_comparison", CFG, granted["rows"]) and not data.paper_use_granted("paper_tracker", CFG, granted["rows"])
    assert not data.paper_use_granted("paper_exit_comparison", CFG, auth(trial_use=True))
    with pytest.raises(ValueError):
        data.paper_use_granted("anything_else", CFG, granted["rows"])
    app.morning(CFG, SAT, client=cl, **granted)
    kw = {k: granted[k] for k in ("root", "out_dir", "rows", "http", "ua", "finnhub")}
    inputs = app.plan_inputs(CFG, MON, "LEAD", date(2027, 1, 15), **kw)
    c = 100 * 1.004 ** (len(DAYS) - 1)
    quote = {"source": "MANUAL_OBSERVATION", "quote_time": "2026-12-07T10:03:00-05:00", "bid": 6.1, "ask": 6.3, "open_interest": 900, "volume": 60, "delta": 0.5}
    row = J.plan(mode="PAPER", underlying="LEAD", expiry="2027-01-15", strike=135, quote=quote, underlying_price=c + 0.5, invalidation_level=c - 4,
                 opening_range={"high": c + 1, "low": c - 1, "minutes": 15}, thesis="Top of the list, range break.", now=MON, path=book, cfg=CFG, **inputs)
    assert row["trade_id"] == "P-0001"
    J.enter(trade_id="P-0001", quantity=3, quote={"bid": 6.1, "ask": 6.3}, fill_time=MON.isoformat(), underlying_at_entry=c + 0.6, now=MON, path=book, cfg=CFG)
    open_run = app.morning(CFG, MON, network=False, **{k: granted[k] for k in ("root", "journal_path", "out_dir", "rows")})
    assert open_run["book"] == "PAPER" and [o["trade_id"] for o in open_run["open_trades"]] == ["P-0001"]
    wed = datetime(2026, 12, 9, 16, 0, tzinfo=timezone.utc)                           # Wednesday 11:00 ET
    J.exit(trade_id="P-0001", quantity=3, quote={"bid": 7.0, "ask": 7.2}, fill_time=wed.isoformat(), underlying_at_exit=c + 1.5, reason="target",
           now=wed, path=book, cfg=CFG)
    end_of_trail = datetime(2027, 1, 9, 14, 0, tzinfo=timezone.utc)
    off = app.morning(CFG, end_of_trail, client=cl, **{**granted, "rows": auth(trial_use=True)})    # the live grant does not cover paper trades
    assert off["forward_trial_settlement"].startswith("off") and off["scorecard"]["baseline_settled"] == 0
    end = app.morning(CFG, end_of_trail, client=cl, **granted)
    s = end["scorecard"]
    assert end["forward_trial_settlement"] == "on" and s["baseline_settled"] == 1 and s["book"] == "PAPER" and "live" not in s
    assert (s["comparison"]["label"], s["comparison"]["settled_trades_used"]) == ("PAPER_PERSONAL_DISCIPLINE_METRIC_NOT_EVIDENCE", 1)
    b = J.state(J.read(book), CFG)["P-0001"]["baseline_exit"]
    assert (b["status"], b["kind"], b["exit_session"]) == ("EXITED", "TIME_CAP", "2027-01-08")
    assert b["exit_price"] == pytest.approx(100 * 1.004 ** ALL.index(date(2027, 1, 8)), abs=1e-3)
    o = s["outcomes"]
    assert (o["closed"], o["wins"], o["win_rate_pct"]) == (1, 1, 100.0) and o["mean_premium_return_pct"] == pytest.approx(100 * (7.0 / 6.3 - 1), abs=0.01)
    assert o["trades"][0]["filled_at"] == "ask" and o["trades"][0]["exit_price"] == 7.0 and o["trades"][0]["pnl_usd"] == 210.0
    md = (env["out_dir"] / "watchlist_2027-01-11.md").read_text()
    assert "Discipline scorecard (paper trades)" in md and "Open trades (paper journal)" in md and "1 settled trade(s)" in md
    live = app.morning(CFG, end_of_trail, client=cl, **{**granted, "journal_path": tmp_path / "journal.jsonl", "other_journal": book})
    assert live["book"] == "LIVE" and live["scorecard"]["counts"] == {"plans": 0, "rejected_plans": 0, "open": 0, "closed": 0}
    assert not (tmp_path / "journal.jsonl").exists()                                  # the live journal was only read
    # the paper scorecard: the tracker's section (off here: it is not registered in these rows), then the owner's option paper trades
    r = paper.scorecard(CFG, end_of_trail, journal_path=book, root=env["root"], out_dir=env["out_dir"], rows=granted["rows"])
    assert r["tracker"] == {"status": "OFF", "reason": "CYBORG-PAPER-TRACKER-v1 is not registered"}
    text = (env["out_dir"] / "paper_scorecard_2027-01-09.md").read_text()
    assert text == paper.render(r) and r["book"] == "PAPER" and r["as_of_session"] == "2027-01-08" and r["journal"]["status"] == "VERIFIED"
    assert "## A. Auto-paper tracker" in text and "Off: CYBORG-PAPER-TRACKER-v1 is not registered." in text
    assert "| P-0001 | LEAD270115C00135000 | 3 | 2026-12-07 | 6.30 | 2026-12-09 | 7.00 | +11.1% | $210.00 | +0.11 | target | - |" in text
    assert "1 of 1 closed trades made money (100%)" in text and "filled at the ask you typed" in text and "a record, not a rate" in text
    assert "your exit was better in 0 of 1" in text and "PAPER_PERSONAL_DISCIPLINE_METRIC_NOT_EVIDENCE" in text
    assert json.loads((env["out_dir"] / "paper_scorecard_2027-01-09.json").read_text())["options"]["outcomes"]["closed"] == 1


def test_the_command_line_routes_paper_trades_to_their_own_file(tmp_path, monkeypatch, capsys):
    spec = importlib.util.spec_from_file_location("cyborg_cli_paper", rules.ROOT / "scripts/cyborg/cyborg.py")
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    live_file, paper_file = tmp_path / "live.jsonl", tmp_path / "book_paper.jsonl"
    monkeypatch.setattr(J, "PATH", live_file)
    monkeypatch.setattr(J, "PAPER_PATH", paper_file)
    monkeypatch.setattr(paper, "REPORTS", tmp_path / "reports")
    monkeypatch.setattr(paper_ledger, "ready", lambda *a, **k: (False, "not registered (synthetic)"))    # never the real registry or ledger
    monkeypatch.setattr(data, "stored_sessions", lambda *a, **k: [date(2026, 12, 4)])
    monkeypatch.setattr(app, "plan_inputs", lambda cfg, now, ticker, expiry, **k: {
        "reference": REF, "levels": LEVELS, "earnings": NO_WARNING, "watchlist_rank": 1, "watchlist_ranking": "INTERIM_20D_WARMUP"})
    plan_args = ["plan", "--ticker", "NVDA", "--expiry", "2027-01-15", "--strike", "150", "--bid", "6.10", "--ask", "6.30", "--oi", "12000",
                 "--volume", "800", "--delta", "0.52", "--underlying", "148.2", "--invalidation", "143.5", "--or-high", "149.1",
                 "--or-low", "146.9", "--thesis", "Leader above a rising 20/50, ORB long."]
    assert cli.main(plan_args + ["--paper"], now=NOW) == 0 and "P-0001 PAPER PLAN recorded" in capsys.readouterr().out
    enter = ["enter", "--trade", "P-0001", "--contracts", "2", "--underlying", "148.4"]
    assert cli.main(enter + ["--paper", "--price", "6.2"], now=NOW) == 1 and "never at a typed price" in capsys.readouterr().err
    assert cli.main(enter + ["--paper", "--bid", "6.1", "--ask", "6.3", "--time", "09:45"], now=NOW) == 1
    assert "--time is not taken with --paper" in capsys.readouterr().err
    assert cli.main(enter + ["--price", "6.3"], now=NOW) == 1 and "add --paper" in capsys.readouterr().err      # the live journal has no P-0001
    assert cli.main(enter + ["--paper", "--bid", "6.1", "--ask", "6.3"], now=NOW) == 0
    assert "P-0001 PAPER ENTRY recorded at the ask 6.3 (bid 6.1; mid 6.2 for reference only). R (premium paid) $1,260.00" in capsys.readouterr().out
    later = NOW + timedelta(hours=1)
    assert cli.main(["mark", "--paper", "--trade", "P-0001", "--bid", "5.9"], now=later) == 0
    assert cli.main(["exit", "--paper", "--trade", "P-0001", "--contracts", "2", "--bid", "7.1", "--ask", "7.4", "--underlying", "152",
                     "--reason", "target"], now=later) == 0
    assert "P-0001 PAPER EXIT recorded for 2026-12-07 at the bid 7.1 (ask 7.4): $160.00 (+0.13R, premium +12.7%)" in capsys.readouterr().out
    rows = J.read(paper_file)
    assert [r["event_type"] for r in rows] == ["PLAN", "ENTRY", "MARK", "EXIT"] and {r["mode"] for r in rows} == {"PAPER"}
    assert not live_file.exists()
    assert cli.main(["scorecard", "--paper"], now=later) == 0
    out = capsys.readouterr().out
    assert "B. Your option paper trades (paper journal)" in out
    assert "| P-0001 | NVDA270115C00150000 | 2 | 2026-12-07 | 6.30 | 2026-12-07 | 7.10 | +12.7% | $160.00 | +0.13 | target | - |" in out
    assert (tmp_path / "reports" / "paper_scorecard_2026-12-07.md").exists()
    assert cli.main(["status", "--paper"], now=later) == 0 and json.loads(capsys.readouterr().out)["book"] == "PAPER"
    assert cli.main(plan_args, now=NOW) == 0 and "L-0001 PLAN recorded" in capsys.readouterr().out             # a live plan is untouched
    assert [r["trade_id"] for r in J.read(live_file)] == ["L-0001"] and len(J.read(paper_file)) == 4
    assert cli.main(["status"], now=later) == 0 and json.loads(capsys.readouterr().out)["scorecard"]["live"]["plans"] == 1
