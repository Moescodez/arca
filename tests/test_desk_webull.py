import ast
import json
import os
import stat
import subprocess
import sys
import types
from enum import Enum
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from src.desk import webull_bridge as B, webull_fetch as F

ROOT = Path(__file__).resolve().parents[1]
KEYS = {"WEBULL_APP_KEY": "test-app-key-123", "WEBULL_APP_SECRET": "test-app-secret-456"}


# ---------------------------------------------------------------- validation (pure)

@pytest.mark.parametrize("req", [{"action": "stock_snapshot", "symbols": ["QQQ", "tqqq"]},
                                 {"action": "option_contracts", "underlying": "SQQQ", "expiry": "2026-12-18", "option_type": "PUT"},
                                 {"action": "option_snapshot", "symbols": ["TQQQ261218C00080000"]}])
def test_allowed_requests(req):
    assert F.validate(req)["action"] == req["action"]


@pytest.mark.parametrize("req", [{"action": "place_order"}, {"action": "stock_snapshot", "symbols": ["AAPL"]},
                                 {"action": "stock_snapshot", "symbols": ["QQQ"] * 21}, {"action": "option_contracts", "underlying": "QQQ"},
                                 {"action": "option_snapshot", "symbols": ["AAPL261218C00080000"]},
                                 {"action": "option_contracts", "underlying": "TQQQ", "option_type": "STRADDLE"},
                                 {"action": "stock_snapshot", "symbols": ["QQQ"], "environment": "staging"}, "not a dict"])
def test_refused_requests(req):
    with pytest.raises(F.Refused):
        F.validate(req)


# ---------------------------------------------------------------- fetcher against a fake SDK

class _Resp:
    status_code = 200

    def json(self):
        return {"ok": True, "items": [{"symbol": "TQQQ261218C00080000", "bid": 0.4, "ask": 0.42}]}


def fake_sdk(monkeypatch, calls):
    class Category(Enum):
        US_STOCK = 1
        US_OPTION = 2
        US_ETF = 5
        US_FUTURES = 12

    class ApiClient:
        def __init__(self, key, secret, region):
            calls.append(("init", region))
            self.stream = False

        def add_endpoint(self, region, host):
            calls.append(("endpoint", host))

        def set_stream_logger(self, **kw):
            self.stream = True
            calls.append(("stream_logger",))

        def set_token_dir(self, d):
            calls.append(("token_dir", d))

    class Part:
        def __init__(self, name):
            self.name = name

        def __getattr__(self, method):
            def call(*a, **k):
                calls.append((self.name, method, a, k))
                return _Resp()
            return call

    class DataClient:
        def __init__(self, client):
            assert client.stream, "stream logger must be set before DataClient (prevents its default file log)"
            self.market_data, self.instrument, self.option_market_data = Part("market_data"), Part("instrument"), Part("option_market_data")
            self.fundamentals, self.futures_market_data = Part("fundamentals"), Part("futures_market_data")

    mods = {"webull": types.ModuleType("webull"), "webull.core": types.ModuleType("webull.core"),
            "webull.core.client": types.ModuleType("webull.core.client"), "webull.data": types.ModuleType("webull.data"),
            "webull.data.common": types.ModuleType("webull.data.common"),
            "webull.data.common.category": types.ModuleType("webull.data.common.category"),
            "webull.data.data_client": types.ModuleType("webull.data.data_client")}
    mods["webull.core.client"].ApiClient = ApiClient
    mods["webull.data.common.category"].Category = Category
    mods["webull.data.data_client"].DataClient = DataClient
    for name, mod in mods.items():
        monkeypatch.setitem(sys.modules, name, mod)


def test_fetch_uses_only_read_calls_and_never_returns_keys(monkeypatch, tmp_path):
    calls = []
    fake_sdk(monkeypatch, calls)
    env = {**KEYS, "ARCA_WEBULL_TOKEN_DIR": str(tmp_path / "tok")}
    out = F.run({"action": "option_snapshot", "symbols": ["TQQQ261218C00080000"]}, environ=env)
    assert out["status_code"] == 200 and out["source"] == "WEBULL_OPENAPI" and out["storage"].startswith("DISPLAY_ONLY")
    assert ("endpoint", "api.sandbox.webull.com") in calls
    assert [c[:2] for c in calls if c[0] == "option_market_data"] == [("option_market_data", "get_option_snapshot")]
    assert stat.S_IMODE(os.stat(tmp_path / "tok").st_mode) == 0o700
    text = json.dumps(out)
    assert KEYS["WEBULL_APP_KEY"] not in text and KEYS["WEBULL_APP_SECRET"] not in text
    F.run({"action": "option_contracts", "underlying": "TQQQ"}, environ=env)
    F.run({"action": "stock_snapshot", "symbols": ["QQQ"]}, environ=env)
    methods = {c[1] for c in calls if c[0] in ("market_data", "instrument", "option_market_data")}
    assert methods == {"get_option_snapshot", "list_option_contracts", "get_snapshot"}


def test_missing_keys_refused_before_any_sdk_import(monkeypatch):
    monkeypatch.setitem(sys.modules, "webull.core.client", None)   # importing it would fail
    with pytest.raises(F.Refused, match="not set"):
        F.run({"action": "stock_snapshot", "symbols": ["QQQ"]}, environ={})


def test_loaded_trade_module_refuses_the_result(monkeypatch, tmp_path):
    fake_sdk(monkeypatch, [])
    monkeypatch.setitem(sys.modules, "webull.trade", types.ModuleType("webull.trade"))
    with pytest.raises(F.Refused, match="trading module"):
        F.run({"action": "stock_snapshot", "symbols": ["QQQ"]}, environ={**KEYS, "ARCA_WEBULL_TOKEN_DIR": str(tmp_path / "t")})


def test_fetcher_source_has_no_trading_streaming_or_posting_calls():
    tree = ast.parse((ROOT / "src/desk/webull_fetch.py").read_text())
    modules = [n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module]
    assert not any("trade" in m for m in modules)
    attrs = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    for banned in ("place_order", "cancel_order", "create_post", "create_comment", "subscribe", "connect_and_loop_forever", "order"):
        assert banned not in attrs


def test_fetcher_main_never_echoes_exceptions(monkeypatch, capsys):
    monkeypatch.setattr(F, "run", lambda req: (_ for _ in ()).throw(RuntimeError("signed header secret")))
    assert F.main(['{"action":"stock_snapshot","symbols":["QQQ"]}']) == 3
    assert "secret" not in capsys.readouterr().out


# ---------------------------------------------------------------- bridge

def write_env(tmp_path):
    env = tmp_path / ".env"
    env.write_text("MASSIVE_API_KEY=do-not-touch-999\nexport WEBULL_APP_KEY=test-app-key-123\nWEBULL_APP_SECRET='test-app-secret-456'\n")
    return env


def cfg(tmp_path, python_exists=True):
    py = tmp_path / "python"
    if python_exists:
        py.write_text("")
    return {**B.load_config(), "python": str(py)}


def test_credentials_reads_only_the_two_webull_keys(tmp_path):
    assert B._credentials(write_env(tmp_path)) == KEYS


def test_status_reports_presence_never_values(tmp_path):
    s = B.status(cfg(tmp_path), write_env(tmp_path))
    assert s == {**s, "environment": "sandbox", "python_found": True, "keys_present": True}
    assert "test-app" not in json.dumps(s)


def test_fetch_runs_isolated_child_with_minimal_env_and_config_environment(tmp_path):
    seen = {}

    def runner(args, **kw):
        seen.update(args=args, **kw)
        return subprocess.CompletedProcess(args, 0, stdout=json.dumps({"status_code": 200, "data": {"x": 1}}) + "\n", stderr="secret stuff")

    out = B.fetch({"action": "stock_snapshot", "symbols": ["QQQ"], "environment": "production"}, cfg(tmp_path), write_env(tmp_path), runner)
    assert out["data"] == {"x": 1} and "stderr" not in out
    assert "-I" in seen["args"] and json.loads(seen["args"][-1])["environment"] == "sandbox"
    assert set(seen["env"]) == {"PATH", "HOME", "WEBULL_APP_KEY", "WEBULL_APP_SECRET"} and seen["timeout"] == 20


def test_fetch_discards_any_response_containing_a_credential(tmp_path):
    leak = lambda args, **kw: subprocess.CompletedProcess(args, 0, stdout=json.dumps({"echo": "test-app-secret-456"}), stderr="")  # noqa: E731
    assert "discarded" in B.fetch({"action": "stock_snapshot", "symbols": ["QQQ"]}, cfg(tmp_path), write_env(tmp_path), leak)["error"]


def test_token_setup_waits_longer(tmp_path):
    seen = {}

    def runner(args, **kw):
        seen.update(kw)
        return subprocess.CompletedProcess(args, 0, stdout='{"status_code": 200}', stderr="")
    B.fetch({"action": "stock_snapshot", "symbols": ["QQQ"]}, cfg(tmp_path), write_env(tmp_path), runner, timeout=B.TOKEN_SETUP_TIMEOUT)
    assert seen["timeout"] == 330


def test_fetch_unavailable_and_refused_cases(tmp_path):
    env = write_env(tmp_path)
    assert "unavailable" in B.fetch({"action": "stock_snapshot", "symbols": ["QQQ"]}, cfg(tmp_path, python_exists=False), env)
    assert "unavailable" in B.fetch({"action": "stock_snapshot", "symbols": ["QQQ"]}, cfg(tmp_path), tmp_path / "missing.env")
    assert "refused" in B.fetch({"action": "place_order"}, cfg(tmp_path), env)

    def slow(args, **kw):
        raise subprocess.TimeoutExpired(args, kw["timeout"])
    assert "did not answer" in B.fetch({"action": "stock_snapshot", "symbols": ["QQQ"]}, cfg(tmp_path), env, slow)["unavailable"]


def test_near_the_money_picks_nearest_expiry_then_closest_strikes():
    data = {"data": [{"symbol": f"TQQQ{e}C{s}", "expiration_date": d, "strike_price": str(k)}
                     for e, d in (("261127", "2026-11-27"), ("261204", "2026-12-04"), ("270115", "2027-01-15"))
                     for s, k in (("00045000", 45), ("00049000", 49), ("00050000", 50), ("00060000", 60))]}
    picked = B.near_the_money(data, 49.1, today="2026-11-23", count=3)
    assert picked == ["TQQQ261204C00049000", "TQQQ261204C00050000", "TQQQ261204C00045000"]   # 11-27 is under 7 days away
    assert B.near_the_money({"data": []}, 49.1, today="2026-11-23") == []


def test_compact_view_lists_fields_and_rows():
    res = {"status_code": 200, "data": [{"symbol": "TQQQ", "price": "49.10", "bid": "48.83", "extra": 1}]}
    c = B.compact(res, ("symbol", "bid"))
    assert c["rows"] == [{"symbol": "TQQQ", "bid": "48.83"}] and "extra" in c["fields_available"] and c["row_count"] == 1
    assert B.compact({"unavailable": "x"}, ("symbol",)) == {"unavailable": "x"}


def test_assess_options_runs_gate_and_live_risk_on_real_shaped_rows():
    from datetime import datetime, timezone
    snap = {"fetched_at": "2026-11-23T21:50:00Z", "data": [
        {"symbol": "TQQQ261130C00050000", "bid": "2.00", "ask": "2.25", "price": "2.19", "delta": "0.462", "imp_vol": "0.71",
         "open_interest": "800", "volume": "1824", "quote_time": 1795467600000, "delay_minutes": "0"},
        {"symbol": "TQQQ261130P00030000", "bid": "0.40", "ask": "0.42", "open_interest": "500", "quote_time": 1795467600000}]}
    rows = B.assess_options(snap, now=datetime(2026, 11, 23, 21, 50, tzinfo=timezone.utc))
    call, put = rows
    assert call["right"] == "call" and call["spread_pct_of_mid"] == pytest.approx(11.76, abs=0.01)
    assert call["risk_verdict"] == "REJECTED_OVER_BUDGET" and call["max_loss_per_contract_usd"] == 225.09     # $2.25 x 100 + fees
    assert call["quote_gate"] == "REJECTED"                                                                     # spread over 10%
    assert call["vendor_greeks"]["delta"] == 0.462 and "not a forecast" in call["vendor_label"]
    assert call["quote_time"].startswith("2026-11-23T21:00")
    assert put["right"] == "put" and put["risk_verdict"] == "REJECTED_OVER_BUDGET" and put["max_contracts"] == 0   # $42.09 > $5 live


# ---------------------------------------------------------------- server

def test_server_webull_routes(tmp_path, monkeypatch):
    from src.desk import server as S
    monkeypatch.setattr(B, "fetch", lambda body: {"echo": body, "storage": "DISPLAY_ONLY: not stored"})
    c = TestClient(S.app)
    assert c.post("/api/desk/v1/webull/fetch", json={"action": "stock_snapshot", "symbols": ["QQQ"]}).status_code == 403
    ok = c.post("/api/desk/v1/webull/fetch", json={"action": "stock_snapshot", "symbols": ["QQQ"]}, headers={"X-Desk-Request": "1"})
    assert ok.status_code == 200 and ok.json()["echo"]["action"] == "stock_snapshot"
    assert c.post("/api/desk/v1/webull/fetch", json={"action": "stock_snapshot", "app_key": "x"}, headers={"X-Desk-Request": "1"}).status_code == 422
    s = c.get("/api/desk/v1/webull/status").json()
    assert set(s) >= {"environment", "python_found", "keys_present"} and "WEBULL_APP" not in json.dumps(s)


# ---------------------------------------------------------------- order flow (2026-11-24)

@pytest.mark.parametrize("req", [{"action": "footprint", "symbols": ["QQQ"], "timespan": "M5", "count": 1200},
                                 {"action": "trade_ticks", "symbol": "tqqq", "count": 1000},
                                 {"action": "capital_flow", "symbol": "QQQ"},
                                 {"action": "auction_imbalance", "symbol": "QQQ", "auction": "PRE_OPEN", "kind": "bars"},
                                 {"action": "futures_footprint", "symbols": ["MNQZ6", "MGCG7"], "session": "ATH"},
                                 {"action": "futures_depth", "symbol": "NQZ6", "depth": 20},
                                 {"action": "futures_ticks", "symbol": "ESZ26", "count": 1200}])
def test_order_flow_requests_allowed(req):
    assert F.validate(req)["action"] == req["action"]


@pytest.mark.parametrize("req", [{"action": "footprint", "symbols": ["AAPL"]}, {"action": "footprint", "symbols": ["QQQ"], "timespan": "D"},
                                 {"action": "footprint", "symbols": ["QQQ"], "count": 1201},
                                 {"action": "footprint", "symbols": ["QQQ"], "session": "ALL"},
                                 {"action": "trade_ticks", "symbol": "QQQ", "count": 1001}, {"action": "capital_flow", "symbol": "QQQ", "count": 6},
                                 {"action": "auction_imbalance", "symbol": "QQQ", "auction": "MIDDAY"},
                                 {"action": "futures_footprint", "symbols": ["CLZ6"]}, {"action": "futures_depth", "symbol": "QQQ"},
                                 {"action": "futures_ticks", "symbol": "MNQZ6", "count": True}])
def test_order_flow_requests_refused(req):
    with pytest.raises(F.Refused):
        F.validate(req)


def test_order_flow_calls_only_read_methods(monkeypatch, tmp_path):
    calls = []
    fake_sdk(monkeypatch, calls)
    env = {**KEYS, "ARCA_WEBULL_TOKEN_DIR": str(tmp_path / "tok")}
    for req in ({"action": "footprint", "symbols": ["QQQ"]}, {"action": "trade_ticks", "symbol": "QQQ"},
                {"action": "capital_flow", "symbol": "QQQ"}, {"action": "auction_imbalance", "symbol": "QQQ"},
                {"action": "auction_imbalance", "symbol": "QQQ", "kind": "bars"},
                {"action": "futures_footprint", "symbols": ["MNQZ6"]}, {"action": "futures_depth", "symbol": "MNQZ6"},
                {"action": "futures_ticks", "symbol": "MNQZ6"}):
        out = F.run(req, environ=env)
        assert out["storage"].startswith("DISPLAY_ONLY") and out["action"] == req["action"]
    got = {c[1] for c in calls if len(c) > 2}
    assert got == {"get_footprint", "get_tick", "get_capital_flow", "get_noii_snapshot", "get_noii_bars",
                   "get_futures_footprint", "get_futures_depth", "get_futures_tick"}
    assert all(not m.startswith(("place", "cancel", "subscribe")) for m in got)


def test_config_allows_order_flow_actions_and_fetcher_agrees():
    cfg = B.load_config()
    assert set(cfg["actions"]) == set(F.ACTIONS) and "display only" in cfg["order_flow_note"].lower()


def test_footprint_summary_from_bar_totals_and_levels():
    from src.desk import webull_orderflow as O
    data = {"data": [{"symbol": "QQQ", "bars": [
        {"time": "1795000000000", "buy_volume": 600, "sell_volume": 400},
        {"time": "1795000060000", "price_levels": [{"price": 500.1, "ask_volume": 100, "bid_volume": 300},
                                                    {"price": 500.2, "ask_volume": 50, "bid_volume": 10}]},
        {"time": "1795000120000", "volume": 999}]}]}
    out = O.summarize({"action": "footprint", "data": data})
    assert out["bars_returned"] == 3 and out["bars_with_buy_sell"] == 2
    b1, b2, b3 = out["bars"]
    assert b1["delta"] == 200 and b2["buy_volume"] == 150 and b2["sell_volume"] == 310 and b2["cumulative_delta"] == 40
    assert b2["point_of_control"] == 500.1 and "delta" not in b3                  # no buy/sell fields: not guessed
    assert out["totals"] == {"buy_volume": 750, "sell_volume": 710, "delta": 40, "buy_share": round(750 / 1460, 4)}
    assert out["storage"].startswith("DISPLAY_ONLY") and "Not a signal" in out["reading"]


def test_tick_summary_never_assigns_unknown_sides():
    from src.desk import webull_orderflow as O
    out = O.summarize({"action": "trade_ticks", "data": {"data": [{"side": "B", "volume": 10}, {"side": "S", "volume": 4},
                                                                  {"side": "N", "volume": 7}, {"volume": 3}]}})
    assert (out["buy_volume"], out["sell_volume"], out["neutral_volume"], out["unclassified_volume"], out["delta"]) == (10, 4, 7, 3, 6)


def test_unrecognised_layouts_are_reported_not_guessed():
    from src.desk import webull_orderflow as O
    out = O.summarize({"action": "footprint", "data": {"data": [{"symbol": "QQQ", "foo": 1}]}})
    assert out["bars_with_buy_sell"] == 0 and "no buy/sell" in out["note"] and "foo" in out["fields_available"]
    assert O.summarize({"action": "stock_snapshot", "data": {}}) is None
    assert O.summarize({"action": "footprint", "refused": "x"}) is None
    weird = O.summarize({"action": "capital_flow", "data": "not json"})
    assert weird["row_count"] == 0


def test_server_adds_order_flow_summary(monkeypatch):
    from src.desk import server as S
    monkeypatch.setattr(B, "fetch", lambda body: {"action": body["action"], "data": {"data": [{"buy_volume": 5, "sell_volume": 2}]},
                                                  "storage": "DISPLAY_ONLY: not stored"})
    c = TestClient(S.app)
    r = c.post("/api/desk/v1/webull/fetch", json={"action": "footprint", "symbols": ["QQQ"], "timespan": "M1", "count": 50, "session": "RTH"},
               headers={"X-Desk-Request": "1"})
    assert r.status_code == 200 and r.json()["order_flow"]["totals"]["delta"] == 3
    assert c.post("/api/desk/v1/webull/fetch", json={"action": "footprint", "app_secret": "x"}, headers={"X-Desk-Request": "1"}).status_code == 422


def test_check_flow_probes_every_order_flow_read_without_storing():
    seen = []

    def fake(req):
        seen.append(req["action"])
        if req["action"] == "capital_flow":
            return {"action": req["action"], "status_code": 403, "data": {"code": "NO_PERMISSION", "msg": "subscribe"}}
        return {"action": req["action"], "status_code": 200, "data": {"data": [{"buy_volume": 3, "sell_volume": 1, "side": "B", "volume": 3}]}}
    out = B.check_flow("MNQZ6", fetcher=fake)
    assert set(seen) == {"footprint", "trade_ticks", "capital_flow", "auction_imbalance", "futures_footprint", "futures_depth", "futures_ticks"}
    assert out["probes"]["footprint QQQ M1"]["parsed"]["totals"]["delta"] == 2
    assert out["probes"]["capital flow QQQ"]["webull_message"] == {"code": "NO_PERMISSION", "msg": "subscribe"}
    assert out["storage"].startswith("DISPLAY_ONLY")


def test_capital_flow_summary_uses_webull_fields():
    from src.desk import webull_orderflow as O
    data = {"data": [{"date": "2026-11-24", "large_in": 100, "large_out": 60, "medium_in": 20, "medium_out": 30, "small_in": 5, "small_out": 15},
                     {"date": "2026-11-23", "large_in": 10, "large_out": 30, "medium_in": 0, "medium_out": 0, "small_in": 0, "small_out": 0}]}
    out = O.summarize({"action": "capital_flow", "data": data})
    d0 = out["days"][0]
    assert (d0["large_net"], d0["medium_net"], d0["small_net"], d0["net"]) == (40, -10, -10, 20)
    assert d0["large_share_of_gross"] == round(160 / 230, 4)
    assert out["totals"] == {"large_net": 20, "medium_net": -10, "small_net": -10, "net": 0}


def test_tick_summary_lists_side_values_seen():
    from src.desk import webull_orderflow as O
    out = O.summarize({"action": "trade_ticks", "data": {"data": [{"side": "B", "volume": 2}, {"side": "N", "volume": 5}, {"volume": 1}]}})
    assert out["volume_by_side_value"] == {"B": 2, "N": 5, "(none)": 1}


def test_fetcher_reports_webull_server_error_fields_only(monkeypatch, capsys):
    class ServerException(Exception):
        def __init__(self):
            self.error_code, self.error_msg, self.http_status, self.request_id = "NO_PERMISSION", "market data not subscribed", 403, "rid-1"

    def boom(request, environ=os.environ):
        raise ServerException()
    monkeypatch.setattr(F, "run", boom)
    assert F.main(['{"action": "footprint", "symbols": ["QQQ"]}']) == 3
    out = json.loads(capsys.readouterr().out)
    assert out == {"error": "ServerException", "webull_error": {"http_status": 403, "code": "NO_PERMISSION", "message": "market data not subscribed"}}


def test_tick_sides_follow_the_sdk_direction_codes():
    from src.desk import webull_orderflow as O
    sample = {"N": 294, "S": 21, "B": 62, "L": 34, "G": 15}        # the owner's QQQ probe, 2026-11-24
    out = O.summarize({"action": "trade_ticks", "data": {"data": [{"side": k, "volume": v} for k, v in sample.items()]}})
    assert (out["buy_volume"], out["sell_volume"], out["neutral_volume"], out["unclassified_volume"], out["delta"]) == (77, 55, 294, 0, 22)
