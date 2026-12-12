"""Arca Desk v1.2: every v1.1 gap plugged at $0, offline (Yahoo, Finnhub, Alpha Vantage and EDGAR are all faked).

Covers the 09:30-09:35 bar and same-source RVOL, the refetch of an unfinished (pre-09:36) intraday cache, the Yahoo
option chain with Black-Scholes IV/delta, Alpha Vantage revisions, the baseline catalyst grader, the baseline critic
(and that a subagent's critic is moved aside, never lost), the EDGAR retry and the portal's stale pre-market flag.
"""
import functools
import gzip
import http.client
import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))

import arca_desk  # noqa: E402
from src.desk import baseline_agents as B  # noqa: E402
from src.desk import five_agent as A  # noqa: E402
from src.desk import live_fetch as L  # noqa: E402
from test_arca_desk_live_fetch import DAY, KEYS, FakeHttp, FakeYahoo, _epoch, fake_sec, fetcher  # noqa: E402

CFG = A.load(A.CONFIG)
FCFG = A.load(L.FETCH_CONFIG)
BCFG = FCFG["baseline_agents"]
ET = L.ET


def _strong_bar(fx, t):
    """A 09:30 bar that passes the day checks: gap 0.6 ATR, close above the open, 3x volume, levels far away."""
    prior = [b for b in fx.daily_bars(t)["bars"] if b["date"] < DAY.isoformat()]
    pc, a = prior[-1]["c"], A.atr(prior, 14)
    o = pc + 0.6 * a
    return (o, o + 0.3 * a, o - 0.05 * a, o + 0.25 * a, 300000)


# ---------- 1. the 09:30-09:35 bar, same-source RVOL, stale cache refresh
def test_unfinished_bar_is_never_used_and_its_cache_is_refetched_after_0936(tmp_path):
    y = FakeYahoo(today={"NVDA": (100.0, 101.0, 99.5, 100.8, 250000)})
    early = fetcher(tmp_path, yahoo=y, now=datetime(2026, 12, 11, 9, 33, tzinfo=ET))
    a = early.intraday_5m("NVDA")
    assert a["today_first5"] is None and a["today_first5_unfinished"]["v"] == 250000 and not a["first_bar_final"]
    n = len(y.calls)
    late = fetcher(tmp_path, yahoo=y, now=datetime(2026, 12, 11, 9, 40, tzinfo=ET))
    b = late.intraday_5m("NVDA")
    assert len(y.calls) == n + 1                                   # the 09:33 cache was not reused
    assert b["first_bar_final"] and b["today_first5"] == {"o": 100.0, "h": 101.0, "l": 99.5, "c": 100.8, "v": 250000,
                                                          "bar_start_et": "2026-12-11T09:30-05:00"}
    assert b["n"] == 14 and b["avg_vol_5m"] == 100000              # prior sessions' 09:30 bars only, same source
    assert fetcher(tmp_path, yahoo=y, now=datetime(2026, 12, 11, 10, 5, tzinfo=ET)).intraday_5m("NVDA") == b
    assert len(y.calls) == n + 1                                   # a final bar is cached for the day


def test_day_inputs_fill_every_required_field_from_one_source(tmp_path):
    at = datetime(2026, 12, 11, 9, 40, tzinfo=ET)
    probe = fetcher(tmp_path / "p", now=at)
    y = FakeYahoo(today={t: _strong_bar(probe, t) for t in ("NVDA", "SPY", "QQQ")})
    fx = fetcher(tmp_path, yahoo=y, now=at)
    inp = L.build_day_inputs(fx, ["NVDA"], at, 25000)
    s = inp["stocks"][0]
    assert all(s[k] is not None for k in L.DAY_REQUIRED), s
    assert s["open_source"] == "yahoo 09:30 bar" and s["vol_5m"] == 300000 and s["avg_vol_5m_14d"] == 100000
    assert "same source" in s["rvol_source"] and inp["market"]["SPY"]["open_source"] == "yahoo 09:30 bar"
    assert L.missing_fields("day", inp) == []
    assert not any("/range/5/minute/" in u for u, _ in fx.http.calls)    # v1.2 never mixes in the Massive denominator


def test_before_0936_the_fields_stay_missing_and_are_listed(tmp_path):
    at = datetime(2026, 12, 11, 9, 20, tzinfo=ET)
    inp = L.build_day_inputs(fetcher(tmp_path, now=at), ["NVDA"], at, 25000)
    assert inp["stocks"][0]["or5_high"] is None and inp["stocks"][0]["open"] is None
    miss = L.missing_fields("day", inp)
    assert any(m.startswith("NVDA: open, or5_high, or5_close, vol_5m") and "09:36" in m for m in miss)


# ---------- 2. option chain at $0 (Yahoo) with Black-Scholes IV and delta
def test_black_scholes_round_trip_and_refusals():
    p = L.bs_call(100, 90, 0.12, 0.04, 0.35)
    assert abs(L.implied_vol(p, 100, 90, 0.12, 0.04) - 0.35) < 1e-6
    assert 0.5 < L.bs_call_delta(100, 90, 0.12, 0.04, 0.35) < 1
    assert L.implied_vol(9.0, 100, 90, 0.12, 0.04) is None          # below intrinsic: no IV, so no delta is claimed
    assert L.implied_vol(100.0, 100, 90, 0.12, 0.04) is None


def _chain(spot, exps):
    """Yahoo options payload: calls at four strikes per expiry, priced with BS at 35% vol and a 2% spread."""
    def build(date_param):
        e = date_param or exps[0]
        ed = datetime.fromtimestamp(e, timezone.utc).date()
        yrs = (datetime(ed.year, ed.month, ed.day, 16, tzinfo=ET) - datetime.now(timezone.utc)).total_seconds() / (365 * 86400)
        calls = []
        for k in (spot * 0.5, spot * 0.8, spot * 0.9, spot * 0.95, spot * 1.05):
            mid = L.bs_call(spot, k, max(yrs, 1e-4), 0.04, 0.35)
            calls.append({"contractSymbol": f"X{k:.0f}", "strike": round(k, 2), "bid": round(mid * 0.99, 2), "ask": round(mid * 1.01, 2),
                          "openInterest": 500, "volume": 10, "impliedVolatility": 0.36, "lastTradeDate": e})
        calls.append({"contractSymbol": "NOBID", "strike": round(spot * 0.85, 2), "bid": 0, "ask": 1.0, "openInterest": 1})
        return {"expirationDates": exps, "quote": {"regularMarketPrice": spot}, "options": [{"expirationDate": e, "calls": calls}]}
    return build


def test_option_chain_is_fetched_with_computed_greeks_and_feeds_pick_contract(tmp_path):
    d = lambda n: _epoch(DAY + timedelta(days=n), tz=timezone.utc)          # noqa: E731
    y = FakeYahoo(options={"NVDA": _chain(100.0, [d(10), d(45), d(200)])})
    fx = fetcher(tmp_path, yahoo=y)
    ch = fx.option_chain("NVDA", 30, 120)
    assert ch["expiries"] == [(DAY + timedelta(days=45)).isoformat()] and ch["rate"] == 0.04
    assert {c["strike"] for c in ch["calls"]} == {80.0, 90.0, 95.0}       # ITM inside the band; the 50 and OTM 105 left out
    assert ch["skipped"]["no_bid_ask"] == 1 and ch["skipped"]["outside_strike_band"] >= 2
    c90 = next(c for c in ch["calls"] if c["strike"] == 90.0)
    assert abs(c90["iv"] - 0.35) < 0.02 and 0.6 < c90["delta"] < 0.85 and c90["quote_time"] and "Black-Scholes" in c90["greeks_source"]
    pick = A.pick_contract(ch["calls"], DAY, CFG["swing"], 0.30, A.load(A.RISK_CONFIG)["fees"], 25000, 100.0)
    assert pick["contract"]["strike"] == 95.0 and 0.6 <= pick["contract"]["delta"] <= 0.8     # the ~70-delta call
    assert pick["status"] == "REJECTED_OVER_BUDGET" and pick["budget_usd"] == 500.0 and pick["r_per_contract_usd"] > 500   # $500 cap kept
    assert pick["fill_assumption"].startswith("bought at the ask")


def test_swing_fetch_needs_no_chain_file_and_keeps_the_share_fallback(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(A, "latest_cyborg", lambda: None)
    d = lambda n: _epoch(DAY + timedelta(days=n), tz=timezone.utc)          # noqa: E731
    probe = fetcher(tmp_path / "p")
    spot = probe.daily_bars("NVDA")["bars"][-1]["c"]
    y = FakeYahoo(options={t: _chain(spot, [d(45)]) for t in ("NVDA", "MSFT", "AVGO", "META", "AMZN")})
    monkeypatch.setattr(L, "LiveFetcher", functools.partial(L.LiveFetcher, root=tmp_path / "live_cache", http=FakeHttp(),
                                                             sec_http=fake_sec, sec_ua="test ua", keys=KEYS, sleep=lambda s: None, yahoo=y))
    assert arca_desk.main(["--mode", "swing", "--fetch", "--journal", str(tmp_path / "live_cache/j.jsonl")]) == 0
    day_dir = next(p for p in (tmp_path / "live_cache").iterdir() if p.is_dir())
    res = json.loads(next(day_dir.glob("swing_20*.json")).read_text())
    row = next(t for t in res["tickers"] if t["ticker"] == "NVDA")
    assert row["agent3"] and row["agent3"]["status"] in ("SIZED", "REJECTED_OVER_BUDGET", "NO_CONTRACT")   # evaluated, no --chain
    assert "NEEDS_QUOTES" not in row["status"]
    assert row["status"].startswith("SETUP") and row["agent3_shares"]["budget_usd"] == 500.0
    inp = json.loads((day_dir / "swing_inputs.json").read_text())
    assert inp["tickers"]["NVDA"]["chain_source"].startswith("yahoo options")
    assert row["agent1"]["catalyst_grade"]["author"] == B.AUTHOR
    critic = json.loads((day_dir / "critic_swing.json").read_text())
    assert critic["_author"] == B.AUTHOR and all(len(critic[t["ticker"]]) == 3 for t in res["tickers"])


# ---------- 3. Alpha Vantage revisions (free tier)
class AVHttp(FakeHttp):
    def __init__(self, now_, ago):
        super().__init__()
        self.est = {"estimates": [{"date": "2027-01-31", "horizon": "next fiscal quarter", "eps_estimate_average": str(now_),
                                   "eps_estimate_average_30_days_ago": str(ago)}]}

    def __call__(self, url, params):
        if "alphavantage" in url:
            self.calls.append((url, dict(params)))
            return 200, self.est
        return super().__call__(url, params)


def test_estimate_revisions_direction_band_and_missing_key(tmp_path):
    keys = {**KEYS, "alphavantage": "AV-SECRET-789"}
    up = L.LiveFetcher(DAY, root=tmp_path / "a", http=AVHttp(1.05, 1.0), keys=keys, yahoo=FakeYahoo()).estimate_revisions("NVDA")
    assert up["direction"] == "up" and up["change_pct"] == 5.0
    assert L.LiveFetcher(DAY, root=tmp_path / "b", http=AVHttp(1.005, 1.0), keys=keys, yahoo=FakeYahoo()).estimate_revisions("NVDA")["direction"] == "flat"
    assert L.LiveFetcher(DAY, root=tmp_path / "c", http=AVHttp(0.9, 1.0), keys=keys, yahoo=FakeYahoo()).estimate_revisions("NVDA")["direction"] == "down"
    fx = fetcher(tmp_path / "d")                                           # no Alpha Vantage key
    assert fx.estimate_revisions("NVDA") is None and "ALPHA_VANTAGE_API_KEY" in L.request_summary(fx.log)["errors"][0]
    assert "AV-SECRET" not in "".join(p.read_text() for p in (tmp_path / "a").rglob("*.json"))


# ---------- 4. baseline catalyst grader
NOW = datetime(2026, 12, 11, 10, 0, tzinfo=ET)


def _news(h, t="2026-12-10T16:30-05:00", src="Yahoo"):
    return {"time_et": t, "headline": h, "source": src}


def _grade(news=(), filings=(), earnings=None, gap=0.5, names=("nvidia",)):
    c = B.baseline_catalyst("NVDA", news=list(news), filings=list(filings), earnings=earnings, now=NOW, day=DAY, mode="day",
                            names=list(names), gap_atr=gap, cfg=BCFG)
    return c, A.grade_catalyst(c)


def test_baseline_catalyst_earnings_actual_vs_estimate_with_8k():
    k8 = [{"ticker": "NVDA", "filing_date": "2026-12-10", "items": [{"item": "2.02"}]}]
    rep = [{"date": "2026-12-10", "hour": "amc", "eps_actual": 1.30, "eps_estimate": 1.10}]
    c, g = _grade([_news("Nvidia beats estimates and raises guidance for Q1")], k8, rep)
    assert c["type"] == "earnings_beat_raise" and c["confirmed_source"] and c["large_surprise"] and g["grade"] == "A+"
    assert c["evidence"]["eps_surprise_pct"] == 18.18 and c["author"] == B.AUTHOR
    miss, gm = _grade([], k8, [{**rep[0], "eps_actual": 1.0}])
    assert miss["type"] == "earnings_miss" and gm["bearish_type"]
    old, _ = _grade([], k8, [{**rep[0], "date": "2026-12-08"}])            # reported before the prior close: not today's catalyst
    assert old["type"] == "none"


def test_baseline_catalyst_headline_rules_relevance_and_window():
    assert _grade([_news("Broadcom beats estimates", )])[0]["type"] == "none"                 # not about NVDA
    assert _grade([_news("Nvidia beats estimates", t="2026-12-09T12:00-05:00")])[0]["type"] == "none"   # before the window
    up, gu = _grade([_news("Analyst upgrades NVDA to buy")])
    assert up["type"] == "upgrade" and not up["confirmed_source"] and gu["grade"] == "C+"      # unconfirmed second-tier news
    bear, _ = _grade([_news("Nvidia upgraded at X"), _news("Nvidia prices $2 billion stock offering")])
    assert bear["type"] == "offering"                                      # a bearish match wins (long-only)
    tgt, _ = _grade([_news("Acme agrees to acquire Nvidia in $5 trillion deal", src="Business Wire")])
    acq, _ = _grade([_news("Nvidia to acquire Acme for $1 billion")])
    assert tgt["type"] == "ma_target" and tgt["confirmed_source"] and acq["type"] != "ma_target"
    assert _grade([_news("Nvidia wins $2 billion contract from the Army")])[0]["type"] == "contract_win"
    assert _grade([_news("Ex-CEO's startup lands massive Nvidia chip deal")])[0]["type"] == "none"   # Nvidia is the customer
    assert _grade([_news("Startup launches rival to Nvidia")])[0]["type"] == "none"
    assert _grade([_news("Nvidia Just Signed a Deal for Over 70 Rocket Launches")])[0]["type"] == "none"   # noun, far from the subject
    assert _grade([_news("Nvidia quietly launches new AI chip")])[0]["type"] == "product_launch"
    assert _grade([_news("Brand X Makes Its Nvidia Debut")])[0]["type"] == "none"
    priced, _ = _grade([_news("Nvidia beats estimates")], gap=3.4)
    assert priced["already_priced"]
    assert _grade([_news("Nvidia beats estimates")]) == _grade([_news("Nvidia beats estimates")])      # deterministic


# ---------- 5. baseline critic and the end-to-end day fetch (zero NEEDS_INPUT, zero ungraded, critic saved)
class FixedNow(datetime):
    @classmethod
    def now(cls, tz=None):
        t = datetime(2026, 12, 11, 10, 0, tzinfo=ET)
        return t.astimezone(tz) if tz else t.replace(tzinfo=None)


class DayHttp(FakeHttp):
    def __call__(self, url, params):
        if url.endswith("/calendar/earnings") and params.get("from") == "2026-12-10":
            return 200, {"earningsCalendar": [{"symbol": params["symbol"], "date": "2026-12-10", "hour": "amc",
                                               "epsActual": 1.3, "epsEstimate": 1.1}]} if params["symbol"] == "NVDA" else {"earningsCalendar": []}
        if url.endswith("/company-news"):
            h = "Nvidia beats estimates and raises guidance" if params["symbol"] == "NVDA" else f"{params['symbol']} shares drift"
            return 200, [{"datetime": int(datetime(2026, 12, 10, 16, 30, tzinfo=ET).timestamp()), "headline": h,
                          "source": "Business Wire", "summary": "", "url": "u"}]
        return super().__call__(url, params)


def test_main_day_fetch_after_0936_has_no_needs_input_no_ungraded_and_a_critic(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(arca_desk, "datetime", FixedNow)
    at = datetime(2026, 12, 11, 10, 0, tzinfo=ET)
    probe = fetcher(tmp_path / "p", now=at)
    tickers = ["NVDA", "MSFT"]
    y = FakeYahoo(today={t: _strong_bar(probe, t) for t in (*tickers, "SPY", "QQQ")})
    monkeypatch.setattr(L, "LiveFetcher", functools.partial(L.LiveFetcher, root=tmp_path / "live_cache", http=DayHttp(),
                                                             sec_http=fake_sec, sec_ua="test ua", keys=KEYS, sleep=lambda s: None, yahoo=y))
    (tmp_path / "live_cache/2026-12-11").mkdir(parents=True)
    (tmp_path / "live_cache/2026-12-11/critic_day.json").write_text(json.dumps({"NVDA": ["subagent 1", "2", "3"]}))
    assert arca_desk.main(["--mode", "day", "--fetch", "--tickers", *tickers]) == 0
    day_dir = tmp_path / "live_cache/2026-12-11"
    res = json.loads((day_dir / "day_2026-12-11.json").read_text())
    assert res["gate"]["verdict"] != "PENDING_OPEN" and res["fetch"]["gaps"] == []
    assert not any(s["status"].startswith("NEEDS") for s in res["stocks"]), [s["status"] for s in res["stocks"]]
    assert all((s.get("agent1") or {}).get("grade") for s in res["stocks"])
    assert all(s.get("agent2") and s["agent2"]["rvol_5m"] == 3.0 for s in res["stocks"])      # measured even when skipped
    nv, ms = res["stocks"]
    assert nv["agent1"]["type"] == "earnings_beat_raise" and nv["agent1"]["grade"] == "A+" and nv["agent1"]["author"] == B.AUTHOR
    assert nv["status"] == "CANDIDATE" or nv["status"] == f"SKIP: {res['gate']['verdict']}"
    assert ms["agent1"]["type"] == "none" and ms["status"].startswith("SKIP: catalyst")
    critic = json.loads((day_dir / "critic_day.json").read_text())
    assert critic["_author"] == B.AUTHOR and all(len(critic[t]) == 3 and all(isinstance(b, str) and b for b in critic[t]) for t in tickers)
    assert json.loads((day_dir / "critic_day.prev.json").read_text())["NVDA"][0] == "subagent 1"   # moved aside, not lost
    files = [p for p in tmp_path.rglob("*") if p.is_file() and not p.is_relative_to(tmp_path / "p")]
    assert all(p.is_relative_to(tmp_path / "live_cache") for p in files)


def test_baseline_critic_blocks_first_and_skipped_rows_get_reasons():
    res = {"mode": "day", "date": "2026-12-11", "gate": {"verdict": "NO_TRADE_DAY", "reasons": ["blocking macro event: FOMC 14:00"]},
           "stocks": [{"ticker": "X", "status": "SKIP: catalyst C- below B-", "agent1": {"grade": "C-", "type": "none", "headline": "none"},
                       "agent2": {"gap_atr": 0.4, "rvol_5m": 1.1, "room_to_level_atr": 2.0, "fails": ["5-minute RVOL 1.1 below 1.5"], "flags": []}}]}
    out = B.baseline_critic(res, CFG)
    assert out["X"][0].startswith("BLOCK: gate NO_TRADE_DAY") and out["X"][1] == "SKIP: catalyst C- below B-" and len(out["X"]) == 3
    res["gate"]["reasons"] = ["no stock passed agents 1-2"]                 # a consequence, not a cause: no BLOCK bullet
    again = B.baseline_critic(res, CFG)["X"]
    assert again[0] == "SKIP: catalyst C- below B-" and "RVOL 1.1" in again[2]


# ---------- EDGAR retry and the portal's stale flag
def test_sec_reader_retries_one_truncated_body(monkeypatch):
    from src.desk import sec_events
    calls = []

    class Resp:
        headers = {"Content-Encoding": "gzip"}

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            calls.append(1)
            if len(calls) == 1:
                raise http.client.IncompleteRead(b"{")
            return gzip.compress(b'{"ok": 1}')        # v1.2 asks for gzip: the uncompressed chunked reply was truncated
    import urllib.request
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout: Resp())
    monkeypatch.setattr(sec_events.time, "sleep", lambda s: None)
    assert sec_events._http_json("https://example.invalid/x.json", "ua") == {"ok": 1} and len(calls) == 2
    seen = []
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout: seen.append(req.get_header("Accept-encoding")) or Resp())
    calls.clear()
    calls.append(1)                                     # next read succeeds at once
    assert sec_events._http_json("https://example.invalid/y.json", "ua") == {"ok": 1} and seen == ["gzip"]


def test_portal_flags_a_pre_market_day_run_as_stale_after_0936():
    from src.portal.collect import stale_premarket
    pre = {"date": "2026-12-11", "as_of_et": "2026-12-11T01:22-05:00", "fetch": {}}
    assert stale_premarket(pre, "day", datetime(2026, 12, 11, 14, 8, tzinfo=ET))
    assert not stale_premarket(pre, "day", datetime(2026, 12, 11, 9, 0, tzinfo=ET))          # before the bar is final
    assert not stale_premarket({**pre, "as_of_et": "2026-12-11T10:00-05:00"}, "day", datetime(2026, 12, 11, 14, 8, tzinfo=ET))
    assert not stale_premarket(pre, "day", datetime(2026, 12, 12, 10, 0, tzinfo=ET))         # another day's file
    assert not stale_premarket(pre, "swing", datetime(2026, 12, 11, 14, 8, tzinfo=ET))
    assert stale_premarket({"date": "2026-12-11", "fetch": {}}, "day", datetime(2026, 12, 11, 14, 8, tzinfo=ET))   # v1.1 file: no time
    assert date(2026, 12, 11).weekday() == 4


def test_yahoo_session_gets_a_crumb_without_a_json_only_accept_header(monkeypatch):
    """Live 2026-12-11: getcrumb answered 406 to 'Accept: application/json', so the options call went out crumbless (401)."""
    import requests
    seen = []

    class R:
        def __init__(self, status, text="", j=None):
            self.status_code, self.text, self._j = status, text, j

        def json(self):
            return self._j

    class Sess:
        def __init__(self):
            self.headers = {}

        def get(self, url, params=None, timeout=None):
            seen.append((url, dict(params or {})))
            if "getcrumb" in url:
                return R(406) if self.headers.get("Accept") == "application/json" else R(200, "CRUMB123")
            if "fc.yahoo.com" in url:
                return R(404)
            return R(200 if (params or {}).get("crumb") == "CRUMB123" else 401, j={"optionChain": {"result": []}})
    monkeypatch.setattr(requests, "Session", Sess)
    y = L.YahooHttp()
    assert y("https://query1.finance.yahoo.com/v7/finance/options/NVDA", {})[0] == 200
    assert y("https://query1.finance.yahoo.com/v7/finance/options/MSFT", {})[0] == 200
    assert sum("getcrumb" in u for u, _ in seen) == 1                       # one crumb per run
