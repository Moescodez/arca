"""Trading Desk Experiments view (src/arca_intelligence/experiments.py): read-only, bound, traceable, causal.

Runs against the local Candidate B evidence (gitignored) and skips where it is absent. Nothing here runs an experiment."""
import gzip
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from src.arca_intelligence import experiments as ex
from src.arca_intelligence import paper
from src.arca_intelligence.server import create_app

KEY = "c1_independent_02"
B = ex.EXPERIMENTS[KEY]
need_b = pytest.mark.skipif(not (B["dir"] / "RESULT.json").exists(), reason="Candidate B evidence absent")
need_bars = pytest.mark.skipif(not B["bars"].exists(), reason="Candidate B bars not exported")


@need_b
def test_status_is_preliminary_until_an_owner_recorded_external_audit(monkeypatch):
    spec, sha = ex._spec(B)
    assert ex._status(B, spec, sha)["label"] == "PRELIMINARY"
    rows = ex.read_registry()
    fake = rows + [{"event_type": "research_decision", "name": f"{spec['id']}-EXTERNAL-AUDIT-COMPLETE-1"}]
    monkeypatch.setattr(ex, "read_registry", lambda: fake)
    assert ex._status(B, spec, sha)["label"] == "AUDITED"


@need_b
def test_summary_reports_the_registered_figures_from_the_saved_reports():
    s = ex.summary(KEY)
    assert s["id"] == "TF-MNQ-C1-INDEPENDENT-02" and s["verdict"]["verdict"] == "NO_SUPPORTED_EDGE"
    p = s["trials"]["Q-R2-S1"]["stats"]
    assert p["trades"] == s["verdict"]["primary_trades"] == 526
    assert p["net_cents"] == -198710
    assert abs(p["mean_net_r"] - s["verdict"]["H1"]["mean_net_r"]) < 1e-12        # same denominator as forward_stats
    assert s["trials"]["ACCT-R2-S1"]["stats"]["decisions"]["RISK_OR_LIQUIDITY_CAP"] == 226
    assert set(s["trials"]) == {"Q-R2-S1", "Q-R3_2-S1", "Q-R5_2-S1", "Q-R2-S3", "CONTROL-Q-R2-S1", "ACCT-R2-S1"}
    assert sum(v["trades"] for v in s["trials"]["Q-R2-S1"]["by_year"].values()) == 526


@need_b
def test_trades_and_equity_reconcile_with_the_report():
    out = ex.trades(KEY, "Q-R2-S1")
    t = out["trades"]
    assert len(t) == 526 and t[-1]["cumulative_cents"] == sum(x["net_cents"] for x in t) == -198710
    assert all(x["net_cents"] == x["gross_cents"] - x["fees_cents"] for x in t)
    assert all(x["signal_time"].startswith(x["session"]) for x in t)


@need_b
def test_unknown_experiment_or_trial_is_refused():
    with pytest.raises(ex.ExperimentsRefused):
        ex.summary("../reports")
    with pytest.raises(ex.ExperimentsRefused):
        ex.trades(KEY, "Q-R9-S1")


@need_b
@need_bars
def test_trace_ties_a_trade_to_its_journal_rows_and_an_independent_rederivation():
    t = ex.trades(KEY, "Q-R2-S1")["trades"]
    for pick in (next(x for x in t if x["net_cents"] > 0), next(x for x in t if x["net_cents"] < 0)):
        tr = ex.trace(KEY, "Q-R2-S1", pick["client_id"])
        assert tr["all_checks_pass"], tr["checks"]
        types = [r["type"] for r in tr["rows"]]
        assert "SIGNAL" in types and "DECISION" in types and types.count("FILL") == 2
        assert tr["replay"]["session"] == pick["session"] and tr["replay"]["run"] == "experiment:c1_independent_02:q_s1"


@need_b
def test_tampered_bars_are_refused(tmp_path, monkeypatch):
    bad = tmp_path / "canonical_bars.csv.gz"
    bad.write_bytes(gzip.compress(b"window_start,open\n1,2\n"))
    monkeypatch.setitem(ex.EXPERIMENTS, KEY, {**B, "bars": bad})
    ex._bars_cache.clear()
    with pytest.raises(ex.ExperimentsRefused, match="do not match"):
        ex.bars(KEY)
    ex._bars_cache.clear()


@need_b
@need_bars
def test_experiment_runs_replay_causally_with_their_own_label():
    run = next(r for r in paper.catalog()["runs"] if r["id"] == "experiment:c1_independent_02:q_s1")
    assert run["mode_label"] == "INDEPENDENT HISTORICAL TEST"
    day = next(s["session"] for s in run["sessions"] if s["traded"])
    first = paper.frame(run["id"], day)
    cursor = first["open_ms"] + 75 * 60_000
    f = paper.frame(run["id"], day, cursor)
    assert f["mode_label"] == "INDEPENDENT HISTORICAL TEST"
    assert all(b["time"] <= paper._wall(cursor) - 60 for b in f["bars"])          # only complete candles
    assert all(e["visible_ms"] <= cursor for e in f["events"])
    end = paper.frame(run["id"], day, first["close_ms"] + 120_000)
    assert len(end["bars"]) == 390 and end["progress"]["total"] == 390


@need_b
def test_routes_validate_inputs_and_are_read_only():
    client = TestClient(create_app())
    assert client.get("/api/arca/v1/experiments/list").json()["experiments"][0]["key"] == KEY
    assert client.get("/api/arca/v1/experiments/summary", params={"key": "../x"}).status_code == 422
    assert client.get("/api/arca/v1/experiments/trades", params={"key": KEY, "trial": "Q R2"}).status_code == 422
    assert client.get("/api/arca/v1/experiments/summary", params={"key": "nope"}).status_code == 404
    assert client.post("/api/arca/v1/experiments/list").status_code == 405
