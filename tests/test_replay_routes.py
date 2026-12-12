"""Replay on the admitted MNQ snapshot: saved-run reproduction, the API's causal boundary, refusals."""
import ast
import json
import re
import socket
from datetime import datetime
from pathlib import Path

import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.app import replay_routes
from src.backtest import replay_engine as R
from src.backtest import replay_service as service
from src.backtest import research_workbench as w
from src.research import experiment_registry as registry

ROOT = Path(__file__).parents[1]
PRESET = "TF-CLAUDE-HTF-MNQ-TREND_PULLBACK-15-2R-v2"
DAY = "2025-04-25"  # A saved trade: entry 19357.75 at 10:45, flat at 15:45, net $242.28.
HEADERS = {"X-ThesisForge-Request": "1"}

needs_data = pytest.mark.skipif(not (ROOT / "reports/futures/claude_research/mnq_htf_v2/registration.json").exists(),
                                reason="Admitted evidence is gitignored")


@pytest.fixture(scope="module")
def api():
    app = FastAPI()
    app.include_router(replay_routes.router)
    return TestClient(app)


def _create(api, preset=PRESET, day=DAY, slip=1):
    response = api.post(replay_routes.PREFIX + "/sessions", json={"preset": preset, "session": day, "slip": slip}, headers=HEADERS)
    assert response.status_code == 200, response.text
    return response.json()


def _step(api, identity, **body):
    response = api.post(f"{replay_routes.PREFIX}/sessions/{identity}/step", json=body, headers=HEADERS)
    assert response.status_code == 200, response.text
    return response.json()


def _latest_time(payload):
    """The latest New York timestamp anywhere in a response."""
    stamps = re.findall(r"20\d\d-\d\d-\d\dT\d\d:\d\d:\d\d-0[45]:00", json.dumps(payload))
    return max(datetime.fromisoformat(s) for s in stamps) if stamps else None


@needs_data
@pytest.mark.parametrize("slip", [1, 3])
def test_replay_reproduces_every_saved_registered_run_exactly(slip):
    plan, changed = service.study()
    assert changed == []
    assert len(plan["presets"]) == 12
    for preset in plan["presets"]:
        report = service.verify_preset(preset["config"]["id"], slip)
        assert report["identical_to_saved_run"], report["differences"]
        assert report["repeat_chain_identical"]


@needs_data
def test_saved_run_comparison_works_through_the_route(api):
    service._verified.clear()
    response = api.post(replay_routes.PREFIX + "/verify", json={"preset": PRESET, "slip": 1}, headers=HEADERS)
    assert response.status_code == 200, response.text
    report = response.json()
    assert report["identical_to_saved_run"] and report["repeat_chain_identical"] and report["trades"] == 10
    assert report["net_usd"] == pytest.approx(450.42)
    assert api.post(replay_routes.PREFIX + "/verify", json={"preset": PRESET, "slip": 2}, headers=HEADERS).status_code == 422
    assert api.post(replay_routes.PREFIX + "/verify", json={"preset": "TF-NOPE", "slip": 1}, headers=HEADERS).status_code == 409


@needs_data
def test_session_loads_verified_real_candles(api):
    first = _create(api)
    assert first["progress"] == {"minute": 0, "total": 390}
    assert first["setup"]["contract"] == "MNQM5"
    view = _step(api, first["id"], ticks=1)
    frame = pd.read_pickle(ROOT / w.binding()["snapshot"])
    bar = frame[frame.session_end_date.eq(DAY)].iloc[0]
    minute = view["minutes"][0]
    assert minute["et"] == bar.bar_start_et.isoformat() == DAY + "T09:30:00-04:00"
    assert (minute["o"], minute["h"], minute["l"], minute["c"], minute["v"]) == (bar.open, bar.high, bar.low, bar.close, bar.volume)


@needs_data
def test_no_response_ever_holds_data_past_the_clock(api):
    first = _create(api)
    identity = first["id"]
    open_time = datetime.fromisoformat(DAY + "T09:30:00-04:00")
    assert _latest_time(first) <= open_time
    assert all(m["session"] != DAY for m in first["context"]["minutes"])
    frame = pd.read_pickle(ROOT / w.binding()["snapshot"])
    day = frame[frame.session_end_date.eq(DAY)].reset_index(drop=True)
    for ticks in (1, 14, 60, 45, 1, 100):
        view = _step(api, identity, ticks=ticks)
        clock = datetime.fromisoformat(view["state"]["clock_et"])
        assert _latest_time(view) <= clock
        state = api.get(f"{replay_routes.PREFIX}/sessions/{identity}").json()
        assert _latest_time(state) <= clock
        report = api.get(f"{replay_routes.PREFIX}/sessions/{identity}/report.json").json()
        report.pop("created_at")
        assert _latest_time(report) <= clock
        elapsed = view["progress"]["minute"]
        assert [m["c"] for m in state["minutes"]] == day.close.iloc[:elapsed].tolist()
        assert len(state["minutes"]) == elapsed
    service_session = service.get(identity)
    with pytest.raises(R.FutureAccessError):
        service_session.engine.visible_minutes(0, service_session.engine.cursor + 1)


@needs_data
def test_hindsight_field_stays_empty_until_the_session_closes(api):
    first = _create(api)
    view = _step(api, first["id"], ticks=376)
    assert view["trades"][-1]["exit_reason"] == "FORCED_FLAT_1545"
    assert view["trades"][-1]["session_available_mfe_points"] is None
    view = _step(api, first["id"], ticks=14)
    assert view["done"] and view["trades"][-1]["session_available_mfe_points"] == 196.75


@needs_data
def test_higher_timeframe_context_only_changes_on_completed_bars(api):
    first = _create(api)
    identity = first["id"]
    seen = []
    for _ in range(130):
        view = _step(api, identity, ticks=1)
        clock = datetime.fromisoformat(view["state"]["clock_et"])
        hour = view["state"]["hour"]
        assert datetime.fromisoformat(hour["source_end"]) <= clock
        structure = view["state"]["structure"]
        assert datetime.fromisoformat(structure["source_end"]) <= clock
        if view["state"]["hour"]["source_end"].startswith(DAY) and hour["source_end"] not in seen:
            seen.append(hour["source_end"])
            assert hour["source_end"] == view["state"]["clock_et"]
    assert seen == [DAY + "T10:30:00-04:00", DAY + "T11:30:00-04:00"]


@needs_data
def test_decisions_orders_and_markers_come_from_the_engine(api):
    first = _create(api)
    identity = first["id"]
    signal = _step(api, identity, ticks=390, until="event")
    assert signal["state"]["clock_et"] == DAY + "T10:45:00-04:00"
    assert [e["type"] for e in signal["events"] if e["type"] in ("SIGNAL", "DECISION", "ORDER_SUBMITTED")] == ["SIGNAL", "DECISION", "ORDER_SUBMITTED"]
    assert signal["state"]["pending_order"]["quantity"] == 1 and signal["state"]["position"] is None
    filled = _step(api, identity, ticks=1)
    assert filled["state"]["position"]["entry"] == 19357.75 and filled["state"]["pending_order"] is None
    assert next(e for e in filled["events"] if e["type"] == "ORDER_FILLED")["at"] == DAY + "T10:45:00-04:00"
    done = _step(api, identity, ticks=390)
    saved = w.read(service.STUDY / "runs" / PRESET / "base.json")["trades"]
    trade = done["trades"][-1]
    match = next(t for t in saved if t["session"] == DAY)
    for field in ("entry", "exit", "initial_stop", "target", "entry_time", "exit_time", "exit_reason", "quantity", "net_pnl"):
        assert trade[field] == match[field]


@needs_data
def test_playback_batches_and_reset_do_not_change_results(api):
    first = _create(api)
    identity = first["id"]
    for ticks, until in ((1, None), (3, None), (390, "event"), (7, "bar"), (2, None), (50, None), (390, "event")):
        _step(api, identity, ticks=ticks, until=until)
    check = api.post(f"{replay_routes.PREFIX}/sessions/{identity}/verify", json={}, headers=HEADERS).json()
    assert check["identical"] and check["playback_chain"] == check["headless_chain"] and len(check["distinct_step_sizes"]) > 1
    end_a = _step(api, identity, ticks=390)["state"]["chain_hash"]
    again = api.post(f"{replay_routes.PREFIX}/sessions/{identity}/reset", json={}, headers=HEADERS).json()
    assert again["progress"]["minute"] == 0 and again["minutes"] == []
    end_b = _step(api, identity, ticks=390)["state"]["chain_hash"]
    assert end_a == end_b
    other = _create(api)
    while True:
        view = _step(api, other["id"], ticks=11)
        if view["done"]:
            break
    assert view["state"]["chain_hash"] == end_a


@needs_data
def test_cost_scenario_and_preset_change_the_chain(api):
    base = _step(api, _create(api)["id"], ticks=390)["state"]["chain_hash"]
    assert _step(api, _create(api, slip=3)["id"], ticks=390)["state"]["chain_hash"] != base


@needs_data
@pytest.mark.parametrize("cfg_id", [PRESET, "TF-CLAUDE-HTF-MNQ-OR_RETEST-5-2R-v2"])
def test_real_event_sequence_passes_the_causal_audit(cfg_id):
    preset, _ = service._config(cfg_id)
    data, info = service.dataset()
    engine = R.ReplayEngine(data, preset["config"], info, retain_events=True).run()
    assert R.audit_events(engine.events, preset["config"]["tf"]) == []


@needs_data
def test_real_data_passes_the_prefix_audit():
    preset, _ = service._config(PRESET)
    _, info = service.dataset()
    frame = pd.read_pickle(ROOT / info["snapshot"])
    day_start = frame.index[frame.session_end_date.eq(DAY)][0]
    assert R.prefix_audit(frame, preset["config"], info, [day_start + 75, day_start + 76, day_start + 200, day_start + 376]) == []


@needs_data
@pytest.mark.parametrize("body,fragment", [
    ({"preset": "TF-NOT-REGISTERED", "session": DAY}, "registered presets"),
    ({"preset": PRESET, "session": "2025-03-17"}, "evaluation session"),      # Warm-up
    ({"preset": PRESET, "session": "2025-07-03"}, "evaluation session"),      # Excluded early close
    ({"preset": PRESET, "session": "2026-07-15"}, "evaluation session"),      # Not in this binding
])
def test_refuses_anything_outside_admitted_registered_scope(api, body, fragment):
    response = api.post(replay_routes.PREFIX + "/sessions", json=body, headers=HEADERS)
    assert response.status_code == 409 and fragment in response.json()["detail"]


def test_writes_need_the_app_header_and_a_known_session(api):
    response = api.post(replay_routes.PREFIX + "/sessions", json={"preset": PRESET, "session": DAY})
    assert response.status_code == 403
    assert api.post(replay_routes.PREFIX + "/sessions/" + "0" * 32 + "/step", json={}, headers=HEADERS).status_code == 404
    bad = api.post(replay_routes.PREFIX + "/sessions", json={"preset": PRESET, "session": DAY, "seek": 200}, headers=HEADERS)
    assert bad.status_code == 422


@needs_data
def test_no_input_can_seek_past_the_clock(api):
    identity = _create(api)["id"]
    assert api.post(f"{replay_routes.PREFIX}/sessions/{identity}/step", json={"ticks": 391}, headers=HEADERS).status_code == 422
    assert api.post(f"{replay_routes.PREFIX}/sessions/{identity}/step", json={"ticks": 1, "cursor": 999}, headers=HEADERS).status_code == 422
    view = _step(api, identity, ticks=390)
    assert view["done"] and view["progress"]["minute"] == 390
    assert _step(api, identity, ticks=5)["moved"] == 0


@needs_data
def test_reproduction_leaves_registry_and_saved_evidence_untouched():
    before = len(registry.read_registry())
    seals = w.read(service.STUDY / "CHECKSUMS.json")
    service._verified.clear()
    service.verify_preset(PRESET, 1)
    assert len(registry.read_registry()) == before
    assert w.sha(service.STUDY / "runs" / PRESET / "base.json") == seals[f"runs/{PRESET}/base.json"]


@needs_data
def test_replay_opens_no_network_connection(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("Replay tried to open a connection")
    monkeypatch.setattr(socket.socket, "connect", refuse)
    service._verified.clear()
    assert service.verify_preset(PRESET, 1)["identical_to_saved_run"]


FORBIDDEN = re.compile(r"broker|tradovate|ninjatrader|rithmic|ibapi|alpaca|tradingview_desktop|tradingview_workflow|requests|httpx|urllib|socket|subprocess|pyautogui|selenium|playwright|openai|anthropic", re.I)


@pytest.mark.parametrize("module", ["src/backtest/replay_engine.py", "src/backtest/replay_service.py", "src/app/replay_routes.py"])
def test_replay_modules_import_no_route_to_a_broker_or_tradingview(module):
    tree = ast.parse((ROOT / module).read_text())
    names = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names += [alias.name for alias in node.names]
        if isinstance(node, ast.ImportFrom):
            names.append(node.module or "")
            names += [alias.name for alias in node.names]
    assert [n for n in names if FORBIDDEN.search(n)] == []


def test_replay_routes_offer_no_order_route():
    paths = [route.path for route in replay_routes.router.routes]
    assert not [p for p in paths if re.search("order|broker|live|tradingview", p, re.I)]


def test_page_is_served_by_the_real_app_and_linked_from_the_research_pages():
    from starlette.routing import Match
    from src.webhook_server import app
    # Newer FastAPI wraps included routers in objects without .path, so ask the app to match instead.
    scope = {"type": "http", "path": "/research/futures/replay", "method": "GET", "root_path": "",
             "headers": [], "query_string": b""}
    assert any(route.matches(scope)[0] == Match.FULL for route in app.routes)
    assert '/research/futures/replay' in (ROOT / "src/ui/terminal.html").read_text()
    assert '/research/futures/replay' in (ROOT / "src/ui/futures_research.html").read_text()


def test_page_script_makes_no_outside_requests():
    page = (ROOT / "static/replay.js").read_text()
    assert "http://" not in page and "https://" not in page
    assert re.findall(r"fetch\(([^)]*)\)", page) == ["API + path, options"]
    library = (ROOT / "static/vendor/lightweight-charts-5.0.9/lightweight-charts.standalone.production.js").read_text()
    assert "XMLHttpRequest" not in library and "fetch(" not in library and "WebSocket" not in library
