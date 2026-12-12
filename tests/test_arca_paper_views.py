"""Trading Desk views (src/arca_intelligence/paper.py): read-only, causal, traceable to the engine's journals.

Runs against the local evidence (gitignored) and skips where it is absent."""
import json
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from src.arca_intelligence import paper
from src.arca_intelligence.server import create_app

ROOT = Path(__file__).resolve().parents[1]
HIST = "historical:v2_slip1"
need_hist = pytest.mark.skipif(not (paper.HISTORICAL / "v2_slip1/journal.jsonl").exists(), reason="reconciliation evidence absent")


def traded_session(run_id: str) -> str:
    run = next(r for r in paper.catalog()["runs"] if r["id"] == run_id)
    return next(s["session"] for s in run["sessions"] if s["traded"])


@need_hist
def test_catalog_lists_only_fixed_journals_with_distinct_mode_labels():
    runs = paper.catalog()["runs"]
    assert {r["mode_label"] for r in runs} <= {"HISTORICAL REPLAY", "SYNTHETIC DEMONSTRATION", "FORWARD PAPER · DELAYED DATA",
                                               "INDEPENDENT HISTORICAL TEST"}
    for r in runs:
        folder = "reports/research/c1_hist_b_v1/runs/" if r["id"].startswith("experiment:") else "reports/paper/"
        assert r["journal"].startswith(folder)
        expected = {"historical": "HISTORICAL REPLAY", "synthetic": "SYNTHETIC DEMONSTRATION", "forward": "FORWARD PAPER · DELAYED DATA",
                    "experiment": "INDEPENDENT HISTORICAL TEST"}
        assert r["mode_label"] == expected[r["id"].split(":")[0]]
    with pytest.raises(paper.PaperRefused):
        paper.frame("historical:../../etc", "2025-04-24")


@need_hist
def test_frames_never_reveal_the_future():
    day = traded_session(HIST)
    first = paper.frame(HIST, day)
    end = first["close_ms"] + 120_000
    for cursor in range(first["open_ms"], end + 1, 7 * 60_000):
        f = paper.frame(HIST, day, cursor)
        cursor_wall = f["cursor_wall"]
        assert all(b["time"] + 60 <= cursor_wall for b in f["bars"])
        assert all(e["visible_ms"] <= f["cursor_ms"] for e in f["events"])
        for e in f["events"]:
            if e["type"] in ("FILL", "ORDER_CANCELLED", "RISK_EVENT", "HALTED"):
                assert e["visible_ms"] == e["at_ms"] + 60_000          # only after the minute it resolved in
        for t in f["trades"]:
            assert t["entry_wall"] + 60 <= cursor_wall
            if t["closed"]:
                assert t["exit_wall"] + 60 <= cursor_wall


@need_hist
def test_final_frame_reconciles_with_the_engine_report_and_the_saved_study():
    day = traded_session(HIST)
    f = paper.frame(HIST, day, 10**15)
    report = json.loads((paper.HISTORICAL / "v2_slip1/report.json").read_text())
    arm = next(iter(report["arms"].values()))
    want = [t for t in arm["trades"] if t["session"] == day]
    assert [(t["client_id"], t["net_cents"]) for t in f["trades"]] == [(t["client_id"], t["net_cents"]) for t in want]
    eod = dict(map(tuple, arm["end_of_day"]))
    assert f["arms"][0]["balance_cents"] == eod[day]                  # the ledger reducer agrees with the engine
    saved = pd.read_csv(ROOT / "reports/futures/trade_first/micro_extension_v1/results/MNQ/C1/slip1/trades.csv")
    saved_day = saved[saved.session == day]
    shared = [t for t in f["trades"] if any(abs(t["entry"] - e) < 1e-9 for e in saved_day.entry)]
    for t in shared:                                                   # same trades as the frozen study, to the cent
        row = saved_day[saved_day.entry == t["entry"]].iloc[0]
        assert round(row.net_pnl * 100) == t["net_cents"]


@need_hist
def test_replay_is_deterministic_and_seeking_equals_stepping():
    day = traded_session(HIST)
    a = paper.frame(HIST, day, None)
    cursor = a["open_ms"] + 75 * 60_000
    stepped = paper.frame(HIST, day, cursor)
    assert stepped == paper.frame(HIST, day, cursor)                   # same cursor, same frame
    jumped = paper.frame(HIST, day, a["open_ms"], until="event")
    assert jumped["cursor_ms"] > a["open_ms"] and len(jumped["events"]) > len(a["events"])
    assert all(e["visible_ms"] <= jumped["cursor_ms"] for e in jumped["events"])


@need_hist
def test_explanations_come_from_event_fields_only():
    day = traded_session(HIST)
    f = paper.frame(HIST, day, 10**15)
    kinds = {e["type"] for e in f["events"]}
    assert {"SIGNAL", "DECISION", "FILL"} <= kinds
    for e in f["events"]:
        assert e["event_id"] and e["seq"] > 0 and "%" not in e["text"]   # no invented confidence figures


def test_synthetic_runs_never_read_forward_bars(monkeypatch):
    synth = [r for r in paper.catalog()["runs"] if r["id"].startswith("synthetic:")]
    if not synth:
        pytest.skip("no rehearsal evidence")
    import sys
    sys.path.insert(0, str(ROOT / "scripts" / "paper"))
    import forward_eod

    def refuse(*a, **k):
        raise AssertionError("a synthetic journal tried to read forward bars")
    monkeypatch.setattr(forward_eod, "load_raw", refuse)
    run = synth[0]
    day = next(s["session"] for s in run["sessions"] if s["traded"])
    f = paper.frame(run["id"], day, 10**15)
    assert f["mode_label"] == "SYNTHETIC DEMONSTRATION" and f["bars"]


def test_forward_state_is_honest(monkeypatch, tmp_path):
    monkeypatch.setattr(paper, "FORWARD", tmp_path / "missing")
    assert paper.forward_state()["status"] == "NOT_ACTIVATED"
    monkeypatch.undo()
    if not (paper.FORWARD / "FORWARD_CONFIG.json").exists():
        pytest.skip("no forward protocol")
    s = paper.forward_state()
    assert s["mode_label"] == "FORWARD PAPER · DELAYED DATA" and "nothing on this screen is live" in s["market"]["note"]
    assert s["data"]["kind"] == "delayed" and "not real-time paper trading" in s["data"]["note"]
    assert s["progress"]["trades_for_a_verdict"] == 250 and s["progress"]["warmup_required"] == 20
    assert s["status"] in ("WARM_UP", "WAITING_FOR_FIRST_RUN", "EVALUATING")
    if not any(s["journals"].values()):
        assert s["evaluation"] is None and s["last_processed"] is None


def test_delayed_and_realtime_forward_labels_are_distinct():
    assert paper.MODE_LABEL["FORWARD_EOD"] != paper.MODE_LABEL["FORWARD_LIVE"]
    assert "DELAYED" in paper.MODE_LABEL["FORWARD_EOD"] and "REAL-TIME" in paper.MODE_LABEL["FORWARD_LIVE"]
    assert set(paper.MODE_LABEL.values()) <= set(paper.EVIDENCE_NOTE)        # every label states what it can support


def test_health_route_is_read_only(tmp_path, monkeypatch):
    from src.paper_execution import health
    written = paper.FORWARD.parent / "HEALTH.json"
    before = written.read_bytes() if written.exists() else None
    out = TestClient(create_app()).get("/api/arca/v1/paper/health").json()
    assert out["schema"] == "arca_paper_health_v1" and isinstance(out["run_allowed"], bool)
    assert not any(i["check"].startswith("agent:") for i in out["items"])     # the API never shells out to launchd
    assert (written.read_bytes() if written.exists() else None) == before    # the API never writes the gate's file


def test_account_traces_end_where_the_saved_simulation_ends():
    if not paper.TRADEIFY.exists():
        pytest.skip("no account comparison")
    view = paper.accounts()
    for key, life in view["observed_path"].items():
        last = view["traces"][key][-1]
        assert last["cost_cents"] == life["cost_cents"] and last["trader_received_cents"] == life["trader_received_cents"], key


def test_routes_are_read_only_and_validate_inputs():
    app = create_app()
    writes = [(r.path, m) for r in app.routes if getattr(r, "path", "").startswith("/api/arca/v1/paper") for m in r.methods if m not in ("GET", "HEAD")]
    assert writes == []
    client = TestClient(app)
    assert client.get("/api/arca/v1/paper/frame", params={"run": "../x", "session": "2025-01-01"}).status_code == 422
    assert client.get("/api/arca/v1/paper/frame", params={"run": "historical:nope", "session": "2025-01-01"}).status_code == 404
