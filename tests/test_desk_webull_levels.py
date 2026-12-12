import sys
import types
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from src.desk import webull_bridge as B, webull_fetch as F, webull_levels as L

ET = ZoneInfo("America/New_York")


def bars_for(day: str, start="09:30", n=10, base=100.0, vol=1000, as_ms=True):
    t0 = datetime.fromisoformat(f"{day}T{start}:00").replace(tzinfo=ET)
    out = []
    for i in range(n):
        t = t0 + timedelta(minutes=5 * i)
        stamp = int(t.timestamp() * 1000) if as_ms else t.isoformat()
        out.append({"time": stamp, "open": base + i, "high": base + i + 1, "low": base + i - 1, "close": base + i + 0.5, "volume": vol})
    return out


def test_parse_time_variants():
    assert L.parse_time(1795467600000).year == 2026 and L.parse_time("1795467600").year == 2026
    assert L.parse_time("2026-11-24T09:30:00-05:00").hour == 9 and L.parse_time(None) is None and L.parse_time(True) is None


@pytest.mark.parametrize("shape", ["nested", "flat"])
def test_extract_bars_handles_nested_and_flat_replies(shape):
    rows = bars_for("2026-11-24")
    data = [{"symbol": "QQQ", "result": rows}, {"symbol": "TQQQ", "result": rows[:2]}] if shape == "nested" else \
        {"data": [{**r, "symbol": "QQQ"} for r in rows]}
    bars = L.extract_bars(data, "QQQ")
    assert len(bars) == 10 and bars[0]["o"] == 100.0 and bars[0]["t"] < bars[-1]["t"]


def test_levels_prior_day_opening_range_vwap_and_rvol():
    prior = bars_for("2026-11-23", n=78, base=90.0, vol=2000)
    today = bars_for("2026-11-24", n=4, base=100.0, vol=1000)        # 09:30..09:45 bars
    out = L.levels(L.extract_bars([{"symbol": "QQQ", "result": prior + today}], "QQQ"))
    o = out["observations"]
    assert o["qqq_prior_high"]["value"] == 90.0 + 77 + 1 and o["qqq_prior_low"]["value"] == 89.0
    assert o["qqq_or_high"]["value"] == 103.0 and o["qqq_or_low"]["value"] == 99.0      # first three bars 09:30-09:40
    assert o["qqq_last"]["value"] == 103.5 and all(v["source"] == "WEBULL_OPENAPI" for v in o.values())
    assert o["qqq_rvol"]["value"] == pytest.approx(4000 / 8000)                           # same-time cumulative volume
    typical = [((100 + i + 1) + (100 + i - 1) + (100 + i + 0.5)) / 3 for i in range(4)]       # equal volumes
    assert o["qqq_vwap"]["value"] == pytest.approx(sum(typical) / 4, abs=1e-4)
    assert out["meta"]["session"] == "2026-11-24" and out["meta"]["prior_session"] == "2026-11-23"


def test_opening_range_not_set_before_the_0940_bar():
    out = L.levels(L.extract_bars([{"symbol": "QQQ", "result": bars_for("2026-11-24", n=2)}], "QQQ"))
    assert "qqq_or_high" not in out["observations"] and "qqq_prior_high" not in out["observations"]


def test_extended_hours_bars_ignored():
    early = bars_for("2026-11-24", start="08:00", n=6)
    out = L.levels(L.extract_bars([{"symbol": "QQQ", "result": early}], "QQQ"))
    assert out["observations"] == {} and out["meta"]["bars_used"] == 0


def test_event_risk_yes_no_and_unknown():
    now = datetime(2026, 11, 24, 13, 25, tzinfo=timezone.utc)                            # 08:25 ET
    soon = {"data": [{"name": "CPI", "release_time": int(datetime(2026, 11, 24, 13, 30, tzinfo=timezone.utc).timestamp() * 1000), "importance": 3}]}
    assert L.event_risk(soon, now)["observation"]["value"] == "yes"
    minor = {"data": [{"name": "Redbook", "release_time": "2026-11-24T08:30:00-05:00", "importance": "low"}]}
    assert L.event_risk(minor, now)["observation"]["value"] == "no"
    later = {"data": [{"name": "FOMC minutes", "time": "2026-11-24T14:00:00-05:00"}]}
    assert L.event_risk(later, now)["observation"]["value"] == "no"
    unreadable = {"data": [{"name": "GDP", "when": "tomorrow"}]}
    r = L.event_risk(unreadable, now)
    assert "observation" not in r and r["events_total"] == 1 and r["events_parsed"] == 0 and r["fields_available"] == ["name", "when"]


def test_event_risk_with_webulls_real_fields_filters_by_name_and_fed_flag():
    now = datetime(2026, 11, 24, 16, 40, tzinfo=timezone.utc)                            # 11:40 ET
    at = "2026-11-24T11:30:00-05:00"
    cal = {"data": [{"event_name": "4-Week Bill Auction", "publish_time": at, "is_fed_related": False},
                    {"event_name": "Richmond Fed Manufacturing Index", "publish_time": at, "is_fed_related": False},
                    {"event_name": "Fed Governor Speech", "publish_time": at, "is_fed_related": True},
                    {"event_name": "Core CPI MoM", "publish_time": "2026-11-24T08:30:00-05:00", "is_fed_related": False}]}
    r = L.event_risk(cal, now, keywords=["CPI", "FOMC", "Powell"])
    assert r["observation"]["value"] == "yes"
    assert [e["name"] for e in r["near"]] == ["Fed Governor Speech"]                       # Fed-related flag
    assert {e["name"] for e in r["near_but_not_high_impact"]} == {"4-Week Bill Auction", "Richmond Fed Manufacturing Index"}
    quiet = {"data": [e for e in cal["data"] if e["event_name"] != "Fed Governor Speech"]}
    assert L.event_risk(quiet, now, keywords=["CPI", "FOMC", "Powell"])["observation"]["value"] == "no"   # CPI was at 08:30


def test_raw_bar_fields_reports_nested_bar_keys():
    assert L.raw_bar_fields([{"symbol": "QQQ", "result": bars_for("2026-11-24", n=1)}]) == ["close", "high", "low", "open", "time", "volume"]


@pytest.mark.parametrize("req", [{"action": "stock_bars", "symbols": ["QQQ"], "timespan": "M5", "count": 1200},
                                 {"action": "economic_calendar", "start_date": "2026-11-24", "end_date": "2026-11-26"}])
def test_new_actions_allowed(req):
    assert F.validate(req)["action"] == req["action"]


@pytest.mark.parametrize("req", [{"action": "stock_bars", "symbols": ["AAPL"]}, {"action": "stock_bars", "symbols": ["QQQ"], "count": 5000},
                                 {"action": "stock_bars", "symbols": ["QQQ"], "timespan": "S5"},
                                 {"action": "economic_calendar", "start_date": "2026-11-01", "end_date": "2026-11-30"}])
def test_new_actions_bounded(req):
    with pytest.raises(F.Refused):
        F.validate(req)


def test_auto_observations_merges_bars_snapshot_and_calendar(monkeypatch):
    prior, today = bars_for("2026-11-23", n=78, base=90.0), bars_for("2026-11-24", n=4, base=100.0)
    replies = {"stock_bars": {"status_code": 200, "data": [{"symbol": "QQQ", "result": prior + today}]},
               "stock_snapshot": {"status_code": 200, "data": [{"symbol": "QQQ", "price": "104.20", "quote_time": 1795530000000}]},
               "economic_calendar": {"status_code": 200, "data": {"data": [{"name": "CPI", "release_time": "2026-11-24T08:30:00-05:00", "importance": 3}]}}}
    monkeypatch.setattr(B, "fetch", lambda req, **kw: replies[req["action"]])
    out = B.auto_observations(now=datetime(2026, 11, 24, 14, 50, tzinfo=timezone.utc))      # 09:50 ET, no event near
    o = out["observations"]
    assert o["qqq_last"]["value"] == 104.2 and o["event_within_block"]["value"] == "no" and "qqq_or_high" in o
    assert out["storage"].startswith("DISPLAY_ONLY")


def test_auto_observations_survive_unavailable_webull(monkeypatch):
    monkeypatch.setattr(B, "fetch", lambda req, **kw: {"unavailable": "keys not set"})
    out = B.auto_observations(now=datetime(2026, 11, 24, 15, 0, tzinfo=timezone.utc))
    assert out["observations"] == {} and "error" in out["event_risk"]


def test_webull_values_are_evaluable_but_never_storable(tmp_path):
    from src.desk import journal as J, setup_checklist as S
    now = datetime(2026, 11, 24, 16, 0, tzinfo=timezone.utc)
    ev = S.evaluate(underlying="TQQQ", structure="long_call", now=now,
                    observations={"qqq_last": {"value": 510.0, "observed_at": now.isoformat(), "source": "WEBULL_OPENAPI"}})
    assert ev["observations"]["qqq_last"]["status"] == "FRESH"
    with pytest.raises(J.JournalError, match="never stored"):
        J.observe(key="qqq_last", value=510.0, observed_at=now.isoformat(), source="WEBULL_OPENAPI", path=tmp_path / "j.jsonl")


def test_server_webull_checklist_route(monkeypatch, tmp_path):
    from src.desk import journal as J, server as S
    monkeypatch.setattr(J, "PATH", tmp_path / "j.jsonl")
    now = datetime.now(timezone.utc).isoformat()
    monkeypatch.setattr(B, "auto_observations", lambda **kw: {
        "observations": {"qqq_last": {"value": 510.0, "observed_at": now, "source": "WEBULL_OPENAPI"}},
        "levels_meta": {}, "event_risk": {}, "diagnostics": {}, "storage": "DISPLAY_ONLY: not stored"})
    c = TestClient(S.app)
    r = c.post("/api/desk/v1/webull/checklist", json={"underlying": "TQQQ", "structure": "long_call"}, headers={"X-Desk-Request": "1"})
    assert r.status_code == 200 and r.json()["observations"]["qqq_last"]["status"] == "FRESH" and "webull" in r.json()
    assert c.post("/api/desk/v1/webull/checklist", json={"underlying": "TQQQ"}).status_code == 403
