"""Arca Desk v1.1/v1.2 --fetch: adapter, cache isolation, the share-sized swing fallback, the v1.2 Yahoo bar / chain
fetchers, the baseline catalyst grader and critic, and the stale pre-market refresh (offline: every source is faked)."""
import functools
import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import arca_desk  # noqa: E402
from src.desk import five_agent as A  # noqa: E402
from src.desk import live_fetch as L  # noqa: E402

CFG = A.load(A.CONFIG)
SW = CFG["swing"]
FB = A.load(L.FETCH_CONFIG)["share_fallback"]
DAY = date(2026, 12, 11)
KEYS = {"massive": "MASSIVE-SECRET-123", "finnhub": "FINNHUB-SECRET-456"}


def _sessions(n, end=DAY - timedelta(days=1)):
    out, d = [], end
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d -= timedelta(days=1)
    return out[::-1]


def _uptrend(n=300, base=100.0):
    """Trend PASS shape: steady uptrend, orderly pullback, tight consolidation (as in the v1 trend tests)."""
    c, out = base, []
    for i in range(n - 15):
        c = base * 1.003 ** i
        out.append((c * 1.01, c * 0.99, c))
    for _ in range(10):
        c *= 0.997
        out.append((c * 1.01, c * 0.99, c))
    for _ in range(5):
        out.append((c * 1.003, c * 0.997, c))
    return out


def _index(n=300, last=399.5):
    """A slow index uptrend ending at the quote's prior close (weaker than _uptrend, so RS vs SPY is positive)."""
    return [(c * 1.005, c * 0.995, c) for c in (last / 1.0005 ** (n - 1 - i) for i in range(n))]


def _utc_ms(d):
    """Massive's daily-bar stamp: 00:00 UTC of the session date."""
    return int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp() * 1000)


def _ms(d, hh=0, mm=0):
    return int(datetime(d.year, d.month, d.day, hh, mm, tzinfo=L.ET).timestamp() * 1000)


class FakeHttp:
    def __init__(self, prices=None, fail=()):
        self.calls, self.fail = [], set(fail)
        self.prices = prices or {}

    def __call__(self, url, params):
        self.calls.append((url, dict(params)))
        for f in self.fail:
            if f in url:
                return 403, {"status": "NOT_AUTHORIZED"}
        if "/range/1/day/" in url:
            t = url.split("/ticker/")[1].split("/")[0]
            series = self.prices.get(t) or (_index() if t in ("SPY", "QQQ") else _uptrend())
            days = _sessions(len(series))
            return 200, {"status": "DELAYED", "results": [{"t": _utc_ms(d), "o": c, "h": h, "l": lo, "c": c, "v": 1e6}
                                                         for d, (h, lo, c) in zip(days, series)]}
        if "/range/5/minute/" in url:
            return 200, {"status": "OK", "results": [{"t": _ms(d, 9, 30), "v": 100000} for d in _sessions(16)] +
                         [{"t": _ms(d, 9, 35), "v": 5} for d in _sessions(16)]}
        if url.endswith("/quote"):
            t = params["symbol"]
            last = 400.0 if t in ("SPY", "QQQ") else 140.0
            return 200, {"o": last, "h": last + 1, "l": last - 1, "c": last + 0.5, "pc": last - 0.5,
                         "t": int(datetime(2026, 12, 11, 15, 0, tzinfo=timezone.utc).timestamp())}
        if url.endswith("/company-news"):
            return 200, [{"datetime": 1765450000, "headline": f"{params['symbol']} headline", "source": "x", "summary": "s",
                          "url": "u"}]
        if url.endswith("/calendar/earnings"):
            return 200, {"earningsCalendar": [{"symbol": params["symbol"], "date": "2027-02-25", "hour": "amc"}]}
        return 404, None


def _epoch(d, hh=0, mm=0, tz=L.ET):
    return int(datetime(d.year, d.month, d.day, hh, mm, tzinfo=tz).timestamp())


class FakeYahoo:
    """Yahoo chart and options JSON. today: {SYMBOL: (o, h, l, c, v)} for 2026-12-11's 09:30 bar; prior 09:30 bars have
    volume 100000. options: {SYMBOL: payload builder} or None (404, as when the endpoint refuses)."""

    def __init__(self, today=None, options=None, irx=4.0):
        self.calls, self.today, self.options, self.irx = [], today or {}, options, irx

    def __call__(self, url, params):
        self.calls.append((url, dict(params)))
        if "/v8/finance/chart/" in url:
            sym = url.split("/chart/")[1]
            if sym == "%5EIRX":
                return 200, {"chart": {"error": None, "result": [{"meta": {"regularMarketPrice": self.irx,
                                                                           "regularMarketTime": _epoch(DAY, 15)}}]}}
            ts, cols = [], {k: [] for k in ("open", "high", "low", "close", "volume")}
            for d in _sessions(16):
                for mm, v in ((30, 100000), (35, 5)):
                    ts.append(_epoch(d, 9, mm))
                    for k, x in zip(cols, (10.0, 10.0, 10.0, 10.0, v)):
                        cols[k].append(x)
            if sym in self.today:
                ts.append(_epoch(DAY, 9, 30))
                for k, x in zip(cols, self.today[sym]):
                    cols[k].append(x)
            return 200, {"chart": {"error": None, "result": [{"meta": {"exchangeName": "NMS", "regularMarketTime": ts[-1]},
                                                              "timestamp": ts, "indicators": {"quote": [cols]}}]}}
        if "/v7/finance/options/" in url and self.options:
            sym = url.split("/options/")[1]
            return 200, {"optionChain": {"error": None, "result": [self.options[sym](params.get("date"))]}}
        return 404, None


def fake_sec(url, ua):
    if "company_tickers" in url:
        return {"0": {"ticker": "NVDA", "cik_str": 1045810}}
    return {"filings": {"recent": {"form": ["8-K"], "filingDate": ["2026-12-11"], "items": ["8.01"],
                                   "accessionNumber": ["0001-26-000001"], "primaryDocument": ["x.htm"]}}}


def fetcher(tmp_path, http=None, **kw):
    return L.LiveFetcher(DAY, root=tmp_path / "live_cache", http=http or FakeHttp(), sec_http=fake_sec, sec_ua="test ua",
                         keys=KEYS, sleep=lambda s: None, now=kw.pop("now", datetime(2026, 12, 11, 21, 0, tzinfo=timezone.utc)),
                         yahoo=kw.pop("yahoo", None) or FakeYahoo(), **kw)


def _all_text(root):
    return "\n".join(p.read_text() for p in Path(root).rglob("*") if p.is_file())


# ---------- cache isolation
def test_guard_refuses_outside_cache_and_forbidden_paths(tmp_path):
    root = tmp_path / "live_cache"
    assert L.guard_path(root / "2026-12-11/x.json", root) == (root / "2026-12-11/x.json").resolve()
    with pytest.raises(L.CacheViolation):
        L.guard_path(root / "../escape.json", root)
    with pytest.raises(L.CacheViolation):
        L.guard_path(ROOT / "data/historical/x.json", ROOT / "data")
    with pytest.raises(L.CacheViolation):
        L.guard_path(ROOT / "data/historical/x.json", ROOT / "data/historical", ["data/historical"])
    with pytest.raises(L.CacheViolation):
        L.guard_path(ROOT / "src/data_acquisition/protected.py", ROOT / "src", ["src/data_acquisition/protected.py"])
    fx = fetcher(tmp_path)
    with pytest.raises(L.CacheViolation):
        fx.write("../../outside.json", {})


def test_fetch_config_names_the_cache_and_forbidden_paths():
    c = A.load(L.FETCH_CONFIG)
    assert c["live_cache"] == "data/desk/live_cache" and c["paid_endpoints_used"] == []
    assert set(c["forbidden_paths"]) == {"data/historical", "src/data_acquisition/protected.py"}
    assert c["sources"]["option_chain"]["provider"] == "yahoo" and c["version"] == "v1.2"      # v1.2: $0 public JSON
    assert c["sources"]["intraday_5m"]["provider"] == "yahoo" and c["broker_execution_enabled"] is False


def test_live_fetch_never_imports_protected_or_paid_sources():
    src = (ROOT / "src/desk/live_fetch.py").read_text()
    for name in ("protected", "databento", "data_acquisition", "webull", "tradingview"):
        assert f"import {name}" not in src and f"from src.{name}" not in src


# ---------- adapter
def test_session_date_handles_utc_and_et_midnight_stamps():
    d = date(2026, 12, 10)
    assert L.session_date(_utc_ms(d)) == d and L.session_date(_ms(d)) == d


def test_daily_bars_cached_paced_and_keys_never_written(tmp_path):
    http, slept = FakeHttp(), []
    fx = fetcher(tmp_path, http=http)
    fx.sleep = slept.append
    d = fx.daily_bars("nvda")
    assert d["vendor_status"] == "DELAYED" and len(d["bars"]) == 300 and d["bars"][-1]["date"] == "2026-12-10"
    fx.daily_bars("AVGO")
    assert slept and slept[0] > 0                         # second Massive request waited for the pace
    n = len(http.calls)
    assert fx.daily_bars("NVDA") == d and len(http.calls) == n          # cached: no new request
    text = _all_text(tmp_path)
    assert "SECRET" not in text and "SECRET" not in repr(fx.keys) and "SECRET" not in json.dumps(fx.log)
    assert all(p.resolve().is_relative_to((tmp_path / "live_cache").resolve()) for p in tmp_path.rglob("*"))


def test_morning_cache_is_refetched_after_the_close(tmp_path):
    http = FakeHttp()
    L.LiveFetcher(DAY, root=tmp_path / "live_cache", http=http, keys=KEYS, sleep=lambda s: None,
                  now=datetime(2026, 12, 11, 1, 0, tzinfo=L.ET)).daily_bars("NVDA")          # bars end 12-10
    evening = L.LiveFetcher(DAY, root=tmp_path / "live_cache", http=http, keys=KEYS, sleep=lambda s: None,
                            now=datetime(2026, 12, 11, 19, 0, tzinfo=L.ET))
    n = len(http.calls)
    evening.daily_bars("NVDA")
    assert len(http.calls) == n + 1                            # 12-11's bar is due after 17:00 ET: refetched
    assert L.last_finished_session(datetime(2026, 12, 12, 10, 0, tzinfo=L.ET)) == date(2026, 12, 11)   # Saturday -> Friday
    assert L.last_finished_session(datetime(2026, 12, 14, 9, 0, tzinfo=L.ET)) == date(2026, 12, 11)    # Monday a.m. -> Friday


def test_source_errors_are_logged_without_the_request(tmp_path):
    fx = fetcher(tmp_path, http=FakeHttp(fail=["/range/1/day/"]))
    assert fx.daily_bars("NVDA") is None
    err = L.request_summary(fx.log)["errors"][0]
    assert "403" in err and "SECRET" not in err and "apiKey" not in err
    assert not (fx.dir / "raw/massive_daily_NVDA.json").exists()


def test_quotes_always_refresh_and_first5_average(tmp_path):
    http = FakeHttp()
    fx = fetcher(tmp_path, http=http)
    fx.quote("SPY")
    fx.quote("SPY")
    assert sum(u.endswith("/quote") for u, _ in http.calls) == 2
    f5 = fx.first5_avg_volume("NVDA")
    assert f5["n"] == 14 and f5["avg_vol_5m"] == 100000


def test_hv20_and_macro_calendar():
    assert L.hv20([100.0] * 10) is None
    assert L.hv20([100 * 1.01 ** i for i in range(30)]) == 0.0
    cal = {"rules": {"FOMC": {"time_et": "14:00", "blocks_day_trades": True, "why": "w"},
                     "CPI": {"time_et": "08:30", "blocks_day_trades": False, "why": "w"}},
           "events": [{"kind": "FOMC", "date": "2027-01-27"}, {"kind": "CPI", "date": "2027-01-27"}]}
    am = L.macro_events(date(2027, 1, 27), datetime(2027, 1, 27, 9, 35, tzinfo=L.ET), cal)
    assert [(e["name"], e["released"], e["blocking"]) for e in am] == [("FOMC", False, True), ("CPI", True, False)]
    assert L.macro_events(date(2027, 1, 28), datetime(2027, 1, 28, 9, 35, tzinfo=L.ET), cal) == []
    real = A.load(L.MACRO_CONFIG)
    assert all(e["kind"] in real["rules"] for e in real["events"])


# ---------- share-sized swing fallback
def test_share_fallback_stop_basis_cap_and_refusal():
    s = A.size_shares_swing(100.0, 90.0, 2.0, SW, FB, 25000)          # 50-DMA 10 below: basis 50-DMA
    assert s["status"] == "SIZED" and s["stop_basis"] == "50-DMA" and s["shares"] == 50 and s["position_risk_usd"] == 500
    t = A.size_shares_swing(100.0, 99.5, 2.0, SW, FB, 25000)          # 50-DMA too close: 1 x ATR floor, notional cap
    assert t["stop_basis"].endswith("ATR14 floor") and t["shares"] == 50 and t["capped_by_notional"]   # 20% of 25k / 100
    assert A.size_shares_swing(100.0, 100.0, 2.0, SW, FB, 25000)["status"] == "REJECTED_BELOW_50DMA"
    with pytest.raises(ValueError):
        A.size_shares_swing(100.0, 90.0, 0.0, SW, FB, 25000)


def test_large_cap_does_not_dead_end_at_zero_contracts(tmp_path, monkeypatch):
    monkeypatch.setattr(A, "latest_cyborg", lambda: None)
    fx = fetcher(tmp_path)
    universe, cy_rows = L.swing_universe(None, {"core_leaders": ["NVDA"]})
    q = "2026-12-11T15:30-05:00"
    inp = L.build_swing_inputs(fx, universe, cy_rows, 25000, {"NVDA": [
        {"expiry": "2027-01-22", "strike": 1300, "right": "C", "bid": 300.0, "ask": 302.0, "delta": 0.70,
         "open_interest": 900, "quote_time": q}]})
    close = inp["tickers"]["NVDA"]["bars"][-1]["c"]
    inp["tickers"]["NVDA"]["chain"][0].update(strike=round(close * 0.9), ask=close * 0.12, bid=close * 0.118)
    assert len(inp["spy_closes"]) == 300 and inp["tickers"]["NVDA"]["next_earnings"] == "2027-02-25"
    res = arca_desk.run_swing(inp, CFG, {"core_leaders": ["NVDA"], "sectors": {}}, tmp_path / "j.jsonl")
    row = res["tickers"][0]
    assert row["agent2"]["status"] == "PASS", row["agent2"]
    assert row["agent3"]["status"] == "REJECTED_OVER_BUDGET" and row["agent3"]["contracts"] == 0
    assert row["status"].startswith("SETUP_SHARES") and row["agent3_shares"]["shares"] > 0
    no_chain = arca_desk.run_swing({**inp, "tickers": {"NVDA": {**inp["tickers"]["NVDA"], "chain": []}}}, CFG,
                                   {"core_leaders": ["NVDA"], "sectors": {}}, tmp_path / "j.jsonl")
    assert no_chain["tickers"][0]["status"] == "SETUP_SHARES (option leg NEEDS_QUOTES)"


# ---------- day mode
def test_day_premarket_pending_then_candidate_after_manual_fields(tmp_path):
    fx = fetcher(tmp_path, now=datetime(2026, 12, 11, 9, 0, tzinfo=L.ET))
    inp = L.build_day_inputs(fx, ["NVDA"], datetime(2026, 12, 11, 9, 0, tzinfo=L.ET), 25000)
    s = inp["stocks"][0]
    assert s["open"] is None and s["avg_vol_5m_14d"] == 100000 and s["atr14"] > 0 and s["resistance_levels"]
    res = arca_desk.run_day(inp, CFG)
    assert res["gate"]["verdict"] == "PENDING_OPEN" and res["stocks"][0]["status"].startswith("NEEDS_INPUT")
    assert "agent3_preview" in res["stocks"][0]
    at935 = datetime(2026, 12, 11, 9, 36, tzinfo=L.ET)
    inp = L.build_day_inputs(fetcher(tmp_path, now=at935), ["NVDA"], at935, 25000,
                             {"NVDA": {"type": "earnings_beat_raise", "confirmed_source": True, "fresh": True}})
    pc, atr = inp["stocks"][0]["prev_close"], inp["stocks"][0]["atr14"]
    sets = [f"NVDA.open={pc + atr}", f"NVDA.or5_high={pc + atr * 1.2}", f"NVDA.or5_close={pc + atr * 1.1}",
            "NVDA.vol_5m=300000", "NVDA.resistance_levels=[]"]
    assert L.apply_overrides(inp, sets) == ["NVDA.open", "NVDA.or5_high", "NVDA.or5_close", "NVDA.vol_5m", "NVDA.resistance_levels"]
    res = arca_desk.run_day(inp, CFG)
    assert res["gate"]["verdict"] == "TRADE_DAY", res["gate"]
    assert res["stocks"][0]["status"] == "CANDIDATE" and res["stocks"][0]["agent3"]["shares"] > 0
    with pytest.raises(ValueError):
        L.apply_overrides(inp, ["ZZZZ.open=1"])
    with pytest.raises(ValueError):
        L.apply_overrides(inp, ["open=1"])


def test_ungraded_catalyst_waits_for_a_grade():
    s = {"ticker": "X", "open": 52, "prev_close": 50, "atr14": 2, "or5_high": 53, "or5_close": 52.8, "vol_5m": 300000,
         "avg_vol_5m_14d": 100000, "resistance_levels": [60], "catalyst": None}
    mkt = {"SPY": {"prev_close": 100, "open": 100.5, "last": 101, "atr14": 2}, "QQQ": {"prev_close": 100, "open": 100.2, "last": 100.1}}
    res = arca_desk.run_day({"date": "2026-12-11", "account": {"equity": 25000}, "market": mkt, "stocks": [s]}, CFG)
    assert res["stocks"][0]["status"] == "NEEDS_CATALYST_GRADE: technical checks pass"
    bad = arca_desk.run_day({"date": "2026-12-11", "account": {"equity": 25000}, "market": mkt,
                             "stocks": [{**s, "catalyst": {"type": "moonshot"}}]}, CFG)
    assert bad["stocks"][0]["status"].startswith("NEEDS_CATALYST_GRADE: unknown catalyst type")


# ---------- end to end through main(): everything lands in the cache
def test_main_swing_fetch_writes_only_to_the_live_cache(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(A, "latest_cyborg", lambda: {"watchlist": [{"ticker": "AMD", "earnings": {"expected_next": "2027-02-03"}}],
                                                     "_file": "x", "evidence_label": "RULE_SCREEN_UNTESTED", "warmup_complete": True})
    monkeypatch.setattr(L, "LiveFetcher", functools.partial(L.LiveFetcher, root=tmp_path / "live_cache", http=FakeHttp(),
                                                             sec_http=fake_sec, sec_ua="test ua", keys=KEYS, sleep=lambda s: None,
                                                             yahoo=FakeYahoo()))
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    assert arca_desk.main(["--mode", "swing", "--fetch", "--journal", str(tmp_path / "live_cache/j.jsonl")]) == 0
    out = capsys.readouterr().out
    assert "SETUP_SHARES" in out and "Missing after every source" in out and "SECRET" not in out
    files = [p for p in tmp_path.rglob("*") if p.is_file()]
    assert files and all(p.is_relative_to(tmp_path / "live_cache") for p in files)
    day_dir = next((tmp_path / "live_cache").iterdir())
    names = {p.name for p in day_dir.iterdir()}
    assert {"swing_inputs.json", "candidates_swing.json"} <= names and any(n.startswith("swing_20") for n in names)
    cand = json.loads((day_dir / "candidates_swing.json").read_text())
    assert cand["candidates"] and all(c["status"].startswith("SETUP") for c in cand["candidates"])
    assert cand["candidates"][0]["news"] and "SECRET" not in _all_text(tmp_path)


def test_main_refuses_fetch_with_inputs_and_set_outside_day(tmp_path):
    with pytest.raises(SystemExit):
        arca_desk.main(["--mode", "swing", "--fetch", "--inputs", str(tmp_path / "x.json")])
    with pytest.raises(SystemExit):
        arca_desk.main(["--mode", "day"])
