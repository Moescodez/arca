"""CYBORG-LEADER-v1 end to end on made-up data: collect, screen, tag, plan, guard. No network, no market data."""
import gzip
import json
from datetime import date, datetime, timedelta, timezone

import pytest

from src.cyborg import app, data, exit_trial, journal as J, rules
from src.data_acquisition.forward_collection import AUTH_EVENT, ForwardCollectionRefused, _hash

CFG = rules.load()
DAYS = rules.sessions(date(2026, 8, 26), date(2026, 12, 4), CFG)            # 71 sessions; the window reads the last 70
ALL = rules.sessions(date(2026, 8, 26), date(2027, 1, 29), CFG)             # the made-up market keeps trading after that
SAT = datetime(2026, 12, 5, 14, 0, tzinfo=timezone.utc)                     # Saturday 09:00 ET
MON = datetime(2026, 12, 7, 15, 5, tzinfo=timezone.utc)                     # Monday 10:05 ET
DRIFT = {"LEAD": 0.004, "GOOD": 0.002, "DOWN": -0.003, "SPY": 0.006, "TQQQ": 0.008}


def auth(first="2026-08-26", sealed_words="synthetic: store the warm-up, sealed dates included", trial_use=False):
    """The registry rows the store needs: the data authorization, the exposure record and, on request, the trial's grant."""
    name = CFG["data"]["collection_authorization"]
    p = {"instrument": CFG["data"]["authorization_instrument"], "source": "massive", "partition": "forward", "first_session": first,
         "scope": "screening only (synthetic)", "research_use": "NOT_GRANTED", "owner_statement": "synthetic", "authorized_on": "2026-12-05"}
    rows = [{"event_type": AUTH_EVENT, "name": name, "payload": p, "payload_sha256": _hash(p)},
            {"event_type": "research_decision", "name": data.EXPOSURE_RECORD, "payload": {"owner_statement_on_sealed_dates": sealed_words}}]
    if trial_use:
        rows.append({"event_type": "research_decision", "name": data.TRIAL_USE_RECORD,
                     "payload": {"trial": exit_trial.TRIAL, "authorization": name, "owner_statement": "synthetic: the trial may read the bars"}})
    return rows


def after(stamp):
    return datetime.fromisoformat(stamp) + timedelta(minutes=1)


class Client:
    def __init__(self):
        self.calls = []

    def get(self, url, params=None):
        self.calls.append(url)
        if "reference/tickers" in url:
            rows = [{"ticker": "Z" + chr(65 + i // 676 % 26) + chr(65 + i // 26 % 26) + chr(65 + i % 26), "name": "Co", "type": "CS",
                     "locale": "us", "active": True} for i in range(2500)]
            rows += [{"ticker": t, "name": f"{t} Corp", "type": "CS", "locale": "us", "active": True, "cik": str(10 + k)}
                     for k, t in enumerate(("LEAD", "GOOD", "DOWN", "SPY"))]
            return {"status": "OK", "results": rows + [{"ticker": "TQQQ", "name": "ProShares UltraPro QQQ", "type": "ETF", "locale": "us", "active": True}]}
        if "reference/splits" in url:
            return {"status": "OK", "results": []}
        i = ALL.index(date.fromisoformat(url.rsplit("/", 1)[1]))
        return {"status": "OK", "resultsCount": 9000, "results": [
            {"T": t, "o": c * 0.995, "h": c * 1.01, "l": c * 0.985, "c": c, "v": 3e6}
            for t, c in ((t, 100 * (1 + g) ** i) for t, g in DRIFT.items())]}


def filings(url, ua):
    n = int(url.rsplit("CIK", 1)[1][:10])
    rows = {10: [("2026-11-18T21:20:05.000Z", "2026-11-18"), ("2026-08-26T20:21:00.000Z", "2026-08-26"), ("2026-05-27T20:21:00.000Z", "2026-05-27"),
                 ("2026-02-25T21:21:00.000Z", "2026-02-25"), ("2025-11-19T21:21:00.000Z", "2025-11-19")],
            11: [("2026-10-20T11:00:00.000Z", "2026-10-20"), ("2026-07-21T11:00:00.000Z", "2026-07-21"), ("2026-04-21T11:00:00.000Z", "2026-04-21"),
                 ("2026-01-20T12:00:00.000Z", "2026-01-20"), ("2025-10-21T11:00:00.000Z", "2025-10-21")]}.get(n, [])
    return {"filings": {"recent": {"form": ["8-K"] * len(rows), "items": ["2.02,9.01"] * len(rows), "acceptanceDateTime": [r[0] for r in rows],
                                    "filingDate": [r[1] for r in rows], "accessionNumber": [f"{n}-{i}" for i in range(len(rows))]}, "files": []}}


@pytest.fixture(autouse=True)
def exposure_recorded(monkeypatch):
    monkeypatch.setattr(data, "exposures_missing", lambda *a: [])    # the owner-approved protected.py entries, assumed here


@pytest.fixture
def env(tmp_path):
    return dict(root=tmp_path / "store", journal_path=tmp_path / "journal.jsonl", out_dir=tmp_path / "reports", rows=auth(),
                http=filings, ua="Test Person t@example.com", finnhub=lambda s, d: None, sleep=lambda s: None, log=lambda s: None)


def test_morning_run_collects_screens_tags_and_writes_the_report(env):
    cl = Client()
    r = app.morning(CFG, SAT, client=cl, **env)
    assert (r["as_of_session"], r["for_session"], r["sessions_in_window"], r["warmup_complete"]) == ("2026-12-04", "2026-12-07", 70, True)
    assert r["ranking_mode"] == "FULL_63D" and r["full_rule_first_list_for"] is None and r["limits"][0].startswith("An untested screen")
    assert [w["ticker"] for w in r["watchlist"]] == ["LEAD", "GOOD"]              # SPY and TQQQ rise faster and never appear
    assert r["counts"] == {"tickers_in_store": 3, "with_complete_windows": 3, "liquid": 3, "in_uptrend": 2, "shown": 2}
    lead, good = r["watchlist"]
    assert lead["tags"] == ["POST_EARNINGS"] and lead["earnings"]["sessions_since_reaction"] == 11 and lead["earnings"]["expected_next"] == "2027-02-24"
    assert lead["earnings"]["pre_earnings"].startswith("no warning inside 21-45 DTE")
    assert good["tags"] == [] and good["earnings"]["expected_next"] == "2027-01-19" and good["earnings"]["pre_earnings"].startswith("WARNING on expiries from 2027-01-12")
    stored = "".join(gzip.open(p, "rt").read() for p in (env["root"] / "bars").glob("*.gz"))
    assert "SPY" not in stored and "TQQQ" not in stored and len(data.stored_sessions(env["root"])) == 70
    md = (env["out_dir"] / "watchlist_2026-12-07.md").read_text()
    assert "RULE_SCREEN_UNTESTED" in md and "| 1 | LEAD |" in md and "Implied volatility is not measured" in md and "t@example.com" not in md
    assert "Ranking: FULL_63D" in md and "63-session return" in md and "INTERIM" not in md
    n = len(cl.calls)
    again = app.morning(CFG, SAT, client=cl, **env)                               # nothing missing: no request at all
    assert len(cl.calls) == n and again["watchlist"] == r["watchlist"]
    offline = app.morning(CFG, SAT, network=False, **{k: v for k, v in env.items() if k not in ("http", "ua", "finnhub", "sleep", "log")})
    assert [w["ticker"] for w in offline["watchlist"]] == ["LEAD", "GOOD"] and offline["collection"] is None


def test_nothing_is_fetched_or_read_without_the_authorization(env):
    cl = Client()
    with pytest.raises(ForwardCollectionRefused):
        app.morning(CFG, SAT, client=cl, **{**env, "rows": []})
    with pytest.raises(ForwardCollectionRefused):
        app.morning(CFG, SAT, client=cl, **{**env, "rows": auth(first="2026-12-07")})
    assert cl.calls == [] and not (env["root"]).exists()


def test_a_24_session_window_is_ranked_by_the_interim_rule_under_its_own_label(env):
    rows = auth(first="2026-11-02")
    r = app.morning(CFG, SAT, client=Client(), **{**env, "rows": rows})
    assert r["sessions_in_window"] == 24 and r["warmup_complete"] is False
    assert r["ranking_mode"] == "INTERIM_20D_WARMUP" and r["ranking_rule"]["rs_lookback"] == 20
    assert r["full_rule_first_list_for"] == "2027-02-04"                         # the list made from the 64th stored session
    assert [w["ticker"] for w in r["watchlist"]] == ["LEAD", "GOOD"] and "sma10" in r["watchlist"][0]
    assert r["watchlist"][0]["tags"] == ["POST_EARNINGS"] and r["watchlist"][1]["earnings"]["expected_next"] == "2027-01-19"
    assert "INTERIM_20D_WARMUP" in r["limits"][0] and r["evidence_label"] == "RULE_SCREEN_UNTESTED"
    md = (env["out_dir"] / "watchlist_2026-12-07.md").read_text()
    assert md == app.render(r) and "Ranking: INTERIM_20D_WARMUP" in md and "not the full rule" in md and "2027-02-04" in md
    assert "20-session return" in md and "63-session return" not in md and "close > SMA10 > SMA20" in md
    inputs = app.plan_inputs(CFG, MON, "lead", date(2027, 1, 15), **{**{k: env[k] for k in ("root", "out_dir", "http", "ua", "finnhub")}, "rows": rows})
    assert inputs["watchlist_rank"] == 1 and inputs["watchlist_ranking"] == "INTERIM_20D_WARMUP"


def test_under_20_sessions_nothing_is_ranked_and_the_report_says_so(env):
    r = app.morning(CFG, SAT, client=Client(), **{**env, "rows": auth(first="2026-11-16")})
    assert r["sessions_in_window"] == 14 and r["ranking_mode"] == "WARMUP_NO_RANKING" and r["watchlist"] == []
    assert "Warm-up incomplete" in app.render(r) and r["limits"][0].startswith("An untested screen")


def test_plan_inputs_feed_the_journal_and_the_guard_follows_the_trade(env):
    app.morning(CFG, SAT, client=Client(), **env)
    kw = {k: env[k] for k in ("root", "out_dir", "rows", "http", "ua", "finnhub")}
    inputs = app.plan_inputs(CFG, MON, "lead", date(2027, 1, 15), **kw)
    assert inputs["watchlist_rank"] == 1 and inputs["watchlist_ranking"] == "FULL_63D" and inputs["earnings"]["warning"] is False
    c = 100 * 1.004 ** (len(DAYS) - 1)
    assert inputs["levels"]["as_of_session"] == "2026-12-04" and inputs["levels"]["close"] == pytest.approx(c, abs=1e-3)
    quote = {"source": "MANUAL_OBSERVATION", "quote_time": "2026-12-07T10:03:00-05:00", "bid": 6.1, "ask": 6.3, "open_interest": 900, "volume": 60, "delta": 0.5}
    row = J.plan(mode="LIVE", underlying="LEAD", expiry="2027-01-15", strike=135, quote=quote, underlying_price=c + 0.5, invalidation_level=c - 4,
                 opening_range={"high": c + 1, "low": c - 1, "minutes": 15}, thesis="Top of the list, range break.", now=MON,
                 path=env["journal_path"], cfg=CFG, **inputs)
    assert row["event_type"] == "PLAN" and row["payload"]["watchlist_rank"] == 1 and row["payload"]["watchlist_ranking"] == "FULL_63D"
    J.enter(trade_id=row["trade_id"], quantity=3, avg_price=6.2, fill_time="2026-12-07T10:06:00-05:00", underlying_at_entry=c + 0.6,
            now=MON, path=env["journal_path"], cfg=CFG)
    r = app.morning(CFG, MON, network=False, **{k: env[k] for k in ("root", "journal_path", "out_dir", "rows")})
    (o,) = r["open_trades"]
    assert o["trade_id"] == "L-0001" and o["r_usd"] == 1860.0 and o["actions"] == [] and o["exit_by"] == "2027-01-08"
    assert r["scorecard"]["live"] == {"plans": 1, "rejected_plans": 0, "open": 1, "closed": 0}
    banned = app.plan_inputs(CFG, MON, "SPY", date(2027, 1, 15), **kw)
    assert banned["levels"] is None and banned["earnings"] is None
    rej = J.plan(mode="LIVE", underlying="SPY", expiry="2027-01-15", strike=600, quote=quote, underlying_price=600, invalidation_level=590,
                 opening_range={"high": 601, "low": 599, "minutes": 15}, thesis="Index habit, should be refused.", now=MON,
                 path=env["journal_path"], cfg=CFG, **banned)
    assert rej["event_type"] == "PLAN_REJECTED" and "index instrument or tracker" in rej["payload"]["reasons"][0]


def test_a_closed_trade_is_settled_from_the_store_once_the_baseline_has_exited(env):
    cl = Client()
    screening_only = dict(env)
    env = {**env, "rows": auth(trial_use=True)}                                      # the owner let the trial's baseline read the bars
    app.morning(CFG, SAT, client=cl, **env)
    kw = {k: env[k] for k in ("root", "out_dir", "rows", "http", "ua", "finnhub")}
    inputs = app.plan_inputs(CFG, MON, "LEAD", date(2027, 1, 15), **kw)
    c = 100 * 1.004 ** (len(DAYS) - 1)
    quote = {"source": "MANUAL_OBSERVATION", "quote_time": "2026-12-07T10:03:00-05:00", "bid": 6.1, "ask": 6.3, "open_interest": 900, "volume": 60, "delta": 0.5}
    row = J.plan(mode="LIVE", underlying="LEAD", expiry="2027-01-15", strike=135, quote=quote, underlying_price=c + 0.5, invalidation_level=c - 4,
                 opening_range={"high": c + 1, "low": c - 1, "minutes": 15}, thesis="Top of the list, range break.", now=MON,
                 path=env["journal_path"], cfg=CFG, **inputs)
    J.enter(trade_id=row["trade_id"], quantity=3, avg_price=6.2, fill_time="2026-12-07T10:06:00-05:00", underlying_at_entry=c + 0.6,
            now=MON, path=env["journal_path"], cfg=CFG)
    J.exit(trade_id=row["trade_id"], quantity=3, avg_price=7.0, fill_time="2026-12-09T11:00:00-05:00", underlying_at_exit=c + 1.5, reason="target",
           now=after("2026-12-09T11:00:00-05:00"), path=env["journal_path"], cfg=CFG)
    mid = app.morning(CFG, datetime(2026, 12, 19, 14, 0, tzinfo=timezone.utc), client=cl, **env)
    assert mid["scorecard"]["baseline_settled"] == 0 and mid["open_trades"] == []          # the stock kept rising: the trail is still active
    assert mid["scorecard"]["comparison"] == {"label": "PERSONAL_DISCIPLINE_METRIC_NOT_EVIDENCE", "unit": "ATR20 of the underlying",
                                              "settled_trades_used": 0, "not_usable": {"BASELINE_NOT_SETTLED": 1}}
    assert "no closed trade is settled yet" in (env["out_dir"] / "watchlist_2026-12-21.md").read_text()
    assert J.state(J.read(env["journal_path"]), CFG)["L-0001"]["baseline_exit"] is None
    off = app.morning(CFG, datetime(2027, 1, 9, 14, 0, tzinfo=timezone.utc), client=cl, **screening_only)
    assert off["forward_trial_settlement"].startswith("off") and off["scorecard"]["baseline_settled"] == 0   # screening only: no baseline
    assert J.state(J.read(env["journal_path"]), CFG)["L-0001"]["baseline_exit"] is None
    end = app.morning(CFG, datetime(2027, 1, 9, 14, 0, tzinfo=timezone.utc), client=cl, **env)
    assert end["forward_trial_settlement"] == "on"
    b = J.state(J.read(env["journal_path"]), CFG)["L-0001"]["baseline_exit"]
    assert end["scorecard"]["baseline_settled"] == 1 and (b["status"], b["kind"], b["exit_session"]) == ("EXITED", "TIME_CAP", "2027-01-08")
    assert b["atr20"] == pytest.approx(inputs["levels"]["atr20"], abs=1e-4) and b["atr_as_of_session"] == "2026-12-04"
    assert b["exit_price"] == pytest.approx(100 * 1.004 ** ALL.index(date(2027, 1, 8)), abs=1e-3)
    assert b["manual"][0]["stored_close"] == pytest.approx(100 * 1.004 ** ALL.index(date(2026, 12, 9)), abs=1e-3)
    assert b["manual"][0]["underlying_typed"] == pytest.approx(c + 1.5)
    # the owner's running figure (2026-12-06: a personal discipline metric, no registered trial) appears once the trade is settled
    comp = end["scorecard"]["comparison"]
    assert (comp["label"], comp["settled_trades_used"], comp["not_usable"]) == ("PERSONAL_DISCIPLINE_METRIC_NOT_EVIDENCE", 1, {})
    assert comp["mean_manual_atr"] == pytest.approx((c + 1.5 - (c + 0.6)) / b["atr20"], abs=1e-3) and comp["manual_exit_better_in"] == 0
    assert comp["mean_difference_atr"] == pytest.approx(comp["mean_manual_atr"] - comp["mean_baseline_atr"], abs=2e-4)
    assert comp["mean_difference_atr"] < 0                # the stock kept rising after the owner's exit
    assert [(x["trade_id"], x["baseline_exit"]) for x in comp["trades"]] == [("L-0001", "TIME_CAP")]
    md = (env["out_dir"] / "watchlist_2027-01-11.md").read_text()
    assert "Sessions held without a mark 2 of 2" in md and "1 settled trade(s)" in md and "not evidence; no trial is registered" in md
    assert "your exit was better in 0 of 1" in md


def test_a_correction_typed_while_the_morning_run_is_working_postpones_the_frozen_line(env, monkeypatch):
    cl = Client()
    env = {**env, "rows": auth(trial_use=True)}
    app.morning(CFG, SAT, client=cl, **env)
    inputs = app.plan_inputs(CFG, MON, "LEAD", date(2027, 1, 15), **{k: env[k] for k in ("root", "out_dir", "rows", "http", "ua", "finnhub")})
    c = 100 * 1.004 ** (len(DAYS) - 1)
    quote = {"source": "MANUAL_OBSERVATION", "quote_time": "2026-12-07T10:03:00-05:00", "bid": 6.1, "ask": 6.3, "open_interest": 900, "volume": 60, "delta": 0.5}
    jk = dict(path=env["journal_path"], cfg=CFG)
    tid = J.plan(mode="LIVE", underlying="LEAD", expiry="2027-01-15", strike=135, quote=quote, underlying_price=c + 0.5, invalidation_level=c - 4,
                 opening_range={"high": c + 1, "low": c - 1, "minutes": 15}, thesis="Top of the list, range break.", now=MON, **jk, **inputs)["trade_id"]
    J.enter(trade_id=tid, quantity=3, avg_price=6.2, fill_time="2026-12-07T10:06:00-05:00", underlying_at_entry=c + 0.6, now=MON, **jk)
    x = J.exit(trade_id=tid, quantity=3, avg_price=7.0, fill_time="2026-12-09T11:00:00-05:00", underlying_at_exit=c + 1.5, reason="target",
               now=after("2026-12-09T11:00:00-05:00"), **jk)
    saturday, check = datetime(2027, 1, 9, 14, 0, tzinfo=timezone.utc), app.guard.check

    def check_then_a_correction_arrives(*a, **kw):                                   # the owner fixes a typo while the run is working
        out = check(*a, **kw)
        J.correct(trade_id=tid, event_id=x["event_id"], fields={"underlying_at_exit": c + 1.0}, why="read the price again", now=saturday, **jk)
        return out

    monkeypatch.setattr(app.guard, "check", check_then_a_correction_arrives)
    first = app.morning(CFG, saturday, client=cl, **env)
    assert first["scorecard"]["baseline_settled"] == 0                               # the line computed before the correction was not written
    monkeypatch.setattr(app.guard, "check", check)
    app.morning(CFG, saturday + timedelta(hours=1), client=cl, **env)
    t = J.state(J.read(env["journal_path"]), CFG)[tid]
    assert t["baseline_exit"]["manual"][0]["underlying_typed"] == pytest.approx(c + 1.0)      # settled from the lines as they stand
    assert len(t["early_corrections"]) == 1 and t["late_corrections"] == []


def test_the_window_reaches_back_to_cover_a_trade_that_is_not_settled_yet():
    now = datetime(2027, 1, 9, 14, 0, tzinfo=timezone.utc)
    usual, for_session = app.window(CFG, now, rows=auth())
    assert len(usual) == 70 and usual[-1] == date(2027, 1, 8) and for_session == date(2027, 1, 11)
    wide, _ = app.window(CFG, now, rows=auth(), cover_from=date(2026, 10, 1))
    assert wide[-1] == usual[-1] and wide[0] == date(2026, 8, 26) and len(wide) > 70      # back to the first authorized session
    assert app.window(CFG, now, rows=auth(), cover_from=date(2026, 12, 7))[0] == usual
    trades = {"a": {"entry": {"entry_session": "2026-12-07"}, "status": "CLOSED", "baseline_exit": {"status": "EXITED"}},
              "b": {"entry": {"entry_session": "2026-12-14"}, "status": "CLOSED", "baseline_exit": None},
              "c": {"entry": None, "status": "PLANNED", "baseline_exit": None},
              "d": {"entry": {"entry_session": "2026-12-21"}, "status": "OPEN", "baseline_exit": None}}
    assert app.unsettled_from(trades) == date(2026, 12, 14) and app.unsettled_from({}) is None
    assert app.unsettled_from(trades, settling=False) == date(2026, 12, 21)           # screening only: closed trades are not waited for


def test_a_store_that_is_behind_refuses_a_plan(env):
    app.morning(CFG, SAT, client=Client(), **env)
    later = datetime(2026, 12, 8, 15, 5, tzinfo=timezone.utc)                    # Tuesday: Monday's bars are not stored
    with pytest.raises(data.DataError, match="not in the store"):
        app.plan_inputs(CFG, later, "LEAD", date(2027, 1, 15), **{k: env[k] for k in ("root", "out_dir", "rows", "http", "ua", "finnhub")})


def test_cli_time_shorthand():
    import importlib.util
    spec = importlib.util.spec_from_file_location("cyborg_cli", rules.ROOT / "scripts/cyborg/cyborg.py")
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    assert cli.stamp(None, MON) == MON.isoformat()
    assert cli.stamp("10:03", MON) == "2026-12-07T10:03:00-05:00"
    assert cli.stamp("2026-12-07T10:03:00-05:00", MON) == "2026-12-07T10:03:00-05:00"
