"""Arca Decision Memory, Research Intelligence and the daily intelligence report, on deterministic synthetic sessions
run through the real frozen C1 forward engine (same fixture pattern as tests/test_c1_forward.py). No market data."""
import fcntl
import hashlib
import importlib.util
import json
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import pytest

from src.paper_execution import decision_memory as dm, forward, research_intelligence as ri
from src.paper_execution.journal import Journal
from src.research.prospective_futures_collector import _normalize

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("c1_intelligence_t", ROOT / "scripts/paper/c1_intelligence.py")
INTEL = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(INTEL)


def weekdays(start: date, n: int) -> list[str]:
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def bars(kind: str, base: float = 20000.0) -> list[tuple]:
    rows = [(base, base + .5, base - .5, base)] * 390
    if kind == "flat":
        return rows
    sign = 1 if kind == "long" else -1
    rows = list(rows)
    o, h, lo, c = rows[27]
    rows[27] = (o, h + 1.0, lo, c) if sign == -1 else (o, h, lo - 1.0, c)
    for i in range(30, 390):
        close = base + sign * 0.25 * (i - 29)
        open_ = close - sign * 0.25
        rows[i] = (open_, max(open_, close) + .25, min(open_, close) - .25, close)
    return rows


def raw(day: str, kind: str, drop: int | None = None) -> pd.DataFrame:
    et = pd.date_range(f"{day} 09:30", periods=390, freq="min", tz="America/New_York")
    b = bars(kind)
    f = pd.DataFrame({"window_start": et.tz_convert("UTC").as_unit("ns").asi8, "open": [x[0] for x in b], "high": [x[1] for x in b],
                      "low": [x[2] for x in b], "close": [x[3] for x in b], "volume": 100, "session_end_date": day, "ticker": "NQZ6",
                      "transactions": 10, "dollar_volume": 1.0})
    return f.drop(index=drop).reset_index(drop=True) if drop is not None else f


KINDS = ["flat", "long", "flat", "short"]
DAYS = weekdays(date(2026, 9, 1), 30)


def build(tmp: Path, n: int = 30, drop: dict | None = None) -> tuple[Path, dict]:
    frames = {d: raw(d, KINDS[i % 4], (drop or {}).get(d)) for i, d in enumerate(DAYS[:n])}
    sessions = [{"product": "NQ", "session": d, "contract": "NQZ6", "recorded_at": f"{d}T23:00:00+00:00", "status": "accepted"} for d in DAYS[:n]]
    cal = tmp / "calendar.json"
    tmp.mkdir(parents=True, exist_ok=True)
    cal.write_text(json.dumps({"source": "synthetic test schedule", "scheduled_sessions": DAYS}))
    regs = [{"event_type": "experiment_registration", "strategy_id": t, "recorded_at": f"{DAYS[15]}T23:30:00+00:00"} for t in forward.TRIALS]
    out = tmp / "fwd"
    forward.init_config(out, registry_rows=regs, calendar_path=cal, seed=20261110, approved="test fixture")
    load = lambda contract, day: frames[day].copy()       # noqa: E731
    forward.rebuild(out, sessions=sessions, load=load, normalize=_normalize, kill_path=tmp / "KILL")

    def bars_for(contract, session):
        df, _ = _normalize(load(contract, session), contract, date.fromisoformat(session))
        return df
    return out, {"group": "TEST-C1", "category": "SYNTHETIC", "folder": out, "bars_for": bars_for, "health": None,
                 "status": lambda: {"collector_state": {"status": "SYNTHETIC"}, "latest_admitted_session": DAYS[n - 1], "fresh": None,
                                    "kill_switch": False, "protocol": True}}


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    out, src = build(tmp_path_factory.mktemp("dm"))
    recs = [r for name in INTEL.RUN_NAMES if (out / name / "journal.jsonl").exists()
            for r in dm.build_run(out / name, category="SYNTHETIC", bars_for=src["bars_for"])]
    assert recs, "the synthetic market must produce decisions"
    return out, src, recs


def test_every_decision_links_to_genuine_journal_events(run):
    out, _, recs = run
    for r in recs:
        rows = {x["seq"]: x for x in Journal(Path(r["source"]["run_dir"]) / "journal.jsonl").rows()}
        for e in r["knew_then"]["evidence"] + r["observed"]["order_events"]:
            assert rows[e["seq"]]["checksum"] == e["checksum"] and rows[e["seq"]]["event_id"] == e["event_id"]
        assert any(e["type"] == "SIGNAL" for e in r["knew_then"]["evidence"]) and any(e["type"] == "DECISION" for e in r["knew_then"]["evidence"])


def test_the_pre_decision_record_never_contains_later_information(run):
    _, _, recs = run
    for r in recs:
        rows = Journal(Path(r["source"]["run_dir"]) / "journal.jsonl").rows()
        cut = r["knew_then"]["knowledge_cutoff_seq"]
        assert dm.knew_then(rows[:cut], r["knew_then"]["signal"]["signal_id"], r["knew_then"]["risk"]["account"]) == r["knew_then"]
        assert all(e["seq"] <= cut for e in r["knew_then"]["evidence"])
        assert all(e["seq"] > cut for e in r["observed"]["order_events"])


def test_stored_records_are_immutable_and_tampering_is_detected(run, tmp_path):
    _, _, recs = run
    path = tmp_path / dm.STORE_NAME
    assert dm.store(path, recs)["added"] == len(recs)
    assert dm.store(path, recs) == {"path": str(path), "added": 0, "unchanged": len(recs), "total": len(recs)}
    changed = json.loads(json.dumps(recs[0]))
    changed["classification"] = "STRATEGY_WIN" if changed["classification"] != "STRATEGY_WIN" else "STRATEGY_LOSS"
    with pytest.raises(dm.MemoryConflict, match="never rewritten"):
        dm.store(path, [changed])
    lines = path.read_text().splitlines()
    row = json.loads(lines[0])
    row["record"]["knew_then"]["signal"]["stop"] = 1.0                    # edit a pre-decision fact in place
    path.write_text("\n".join([json.dumps(row)] + lines[1:]) + "\n")
    with pytest.raises(dm.MemoryConflict):
        dm.read_store(path)


def test_risk_and_cost_accounting_reconcile_with_the_journal_and_report(run):
    _, _, recs = run
    trades = [r for r in recs if r["learned_afterward"].get("exit_reason")]
    assert trades
    for r in trades:
        a = r["learned_afterward"]
        assert all(a["journal_reconciled"].values())
        assert round(a["gross_usd"] - a["fees_usd"], 2) == round(a["net_usd"], 2)
        assert abs(r["observed"]["fees_usd"] - a["fees_usd"]) < 0.01
        assert r["knew_then"]["risk"]["worst_planned_risk_usd"] <= r["knew_then"]["risk"]["risk_cap_usd"] + 1e-9
        assert r["classification"] in ("STRATEGY_WIN", "STRATEGY_LOSS")


def test_rejections_carry_the_engines_own_reasons(run):
    out, _, recs = run
    by_id = {}
    for name in INTEL.RUN_NAMES:
        p = out / name / "journal.jsonl"
        if p.exists():
            for row in Journal(p).rows():
                e = row["event"]
                if e["type"] == "DECISION":
                    by_id[f"{e['account']}|{e['signal_id']}"] = e
    for r in recs:
        e = by_id[r["decision_id"]]
        assert r["knew_then"]["decision"]["accepted"] == bool(e["accepted"]) and r["knew_then"]["decision"]["reasons"] == (e.get("reasons") or [])
        if not e["accepted"]:
            assert r["classification"] == "REJECTED" and r["learned_afterward"]["trade"] is None


def test_warmup_sessions_never_carry_a_trade(run):
    _, _, recs = run
    assert all(r["knew_then"]["session_role"] != "WARMUP" or not r["learned_afterward"].get("exit_reason") for r in recs)
    assert all(r["compliance"]["warmup_not_traded"] for r in recs)


def test_a_data_interruption_is_never_filled_in(tmp_path):
    out, src = build(tmp_path, drop={DAYS[25]: 100})                     # a missing minute on an evaluation day
    recs = [r for name in INTEL.RUN_NAMES if (out / name / "journal.jsonl").exists()
            for r in dm.build_run(out / name, category="SYNTHETIC", bars_for=src["bars_for"])]
    assert not [r for r in recs if r["knew_then"]["session"] == DAYS[25]]


def test_daily_processing_is_idempotent_locked_and_consistent_with_the_desk(run, tmp_path, monkeypatch):
    _, src, recs = run
    monkeypatch.setattr(INTEL, "INTEL", tmp_path)
    first = INTEL.daily(src)
    again = INTEL.daily(src)
    assert first["memory"]["added"] == len(recs) and again["memory"]["added"] == 0 and again["memory"]["unchanged"] == len(recs)
    assert INTEL.verify(src) == 0
    with open(tmp_path / "TEST-C1" / ".lock", "a+") as held:                # a second writer is refused while one runs
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(BlockingIOError):
            INTEL.daily(src)
    from fastapi.testclient import TestClient
    from src.arca_intelligence import decisions
    from src.arca_intelligence.server import app
    monkeypatch.setattr(decisions, "INTEL", tmp_path)
    monkeypatch.setitem(decisions.SOURCES, "synthetic", {**decisions.SOURCES["synthetic"], "group": "TEST-C1"})
    c = TestClient(app)
    listed = c.get("/api/arca/v1/decisions/list", params={"source": "synthetic"}).json()
    report = c.get("/api/arca/v1/decisions/report", params={"source": "synthetic"}).json()
    assert listed["total"] == len(recs)
    assert report["trading_activity"]["decisions"] == sum(r["session"] == report["session"] for r in listed["records"])
    one = c.get("/api/arca/v1/decisions/record", params={"source": "synthetic", "id": listed["records"][0]["decision_id"]}).json()
    assert one["evidence_all_match"] is True


def test_intelligence_never_touches_the_production_lane_or_the_frozen_sources(run):
    out, _, recs = run
    before = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in out.rglob("*") if p.is_file()}
    notes = ri.analyze(recs, None, registry_trials=1)
    assert notes["observations"]["decisions"] == len(recs)
    assert {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in out.rglob("*") if p.is_file()} == before
    protocol = json.loads((ROOT / "docs/research/c1_forward/FORWARD_PROTOCOL_v2.json").read_text())
    pinned = sorted({k for k in json.dumps(protocol).split('"') if k.startswith(("src/", "scripts/")) and k.endswith(".py")})
    assert pinned and not any(x in pinned for x in ("src/paper_execution/decision_memory.py", "src/paper_execution/research_intelligence.py",
                                                    "scripts/paper/c1_intelligence.py"))
    for f in pinned:                                                     # no frozen module imports the intelligence lane
        text = (ROOT / f).read_text() if (ROOT / f).exists() else ""
        assert "decision_memory" not in text and "research_intelligence" not in text and "c1_intelligence" not in text


def test_small_samples_are_flagged_and_nothing_is_promoted(run):
    _, _, recs = run
    trades = [r for r in recs if r["learned_afterward"].get("exit_reason")]
    small = ri.analyze(trades[:10], None, registry_trials=756)
    assert "can be told apart from chance" in small["observations"]["sample_warning"]
    classes = {p["id"]: p["classification"] for p in small["proposals"]}
    assert "READY FOR PREREGISTRATION" not in classes.values() and "HYPOTHESIS" not in classes.values()
    full = {p["id"]: p["classification"] for p in ri.analyze(recs, None, registry_trials=756)["proposals"]}
    assert full["P-LOWER-R"] == "REJECTED"                             # the registered arms already measure it
    assert "READY FOR PREREGISTRATION" not in full.values()            # never promoted automatically, at any sample size


def test_no_confidence_scores_or_invented_inputs(run):
    _, _, recs = run

    def keys(x):
        if isinstance(x, dict):
            for k, v in x.items():
                yield k
                yield from keys(v)
        elif isinstance(x, list):
            for v in x:
                yield from keys(v)
    banned = ("confidence", "probability", "score", "conviction", "sentiment")
    assert not [k for r in recs for k in keys(r) if any(b in str(k).lower() for b in banned)]
    assert all(r["knew_then"]["rule_basis"].startswith("Frozen C1 rule outputs") for r in recs)
    assert all(r["timing"] == dm.TIMING["SYNTHETIC"] for r in recs)


def test_the_daily_wrapper_locks_and_runs_intelligence_after_the_forward_stage():
    text = (ROOT / "scripts/mac/arca_paper_c1_daily.sh").read_text()
    assert 'mkdir "$lockdir"' in text and "kill -0" in text and "trap 'rm -rf \"$lockdir\"' EXIT" in text
    assert text.index("forward_c1.py --run") < text.index("c1_intelligence.py --daily") < text.index("c1_intelligence.py --verify")
    assert text.index("health_c1.py") < text.index('mkdir "$lockdir"') or text.index('mkdir "$lockdir"') < text.index("health_c1.py")
