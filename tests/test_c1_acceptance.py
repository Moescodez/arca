"""End-to-end acceptance on a deterministic synthetic stream, with failures injected:

market data -> C1 signal -> risk approval -> simulated order -> fill or refusal -> exit -> account update -> journal
-> evaluation -> daily report (strategy, execution, account views) -> independent verification.

Injected: a session with a missing minute, a session with a corrupted price, a provenance failure, a crash with a
position open and a restart, a gap far through the stop that breaches the daily loss limit, duplicate session rows,
a corrupted journal, and late (backfilled) collection. Synthetic prices only."""
import json
from pathlib import Path

import pandas as pd
import pytest

from src.paper_execution import forward, ledger
from src.paper_execution.runner import PaperRun
from src.research.prospective_futures_collector import _normalize

from test_c1_forward import DAYS, KINDS, bars, events, protocol, raw

N = 26


def crash_day(day: str) -> pd.DataFrame:
    """A long sweep at 10:00 that fills, then a 200-point gap down at 10:10: a gap stop far beyond the plan."""
    frame = raw(day, "long")
    late = frame.index >= 40                                          # 10:10 onwards
    for col in ("open", "high", "low", "close"):
        frame.loc[late, col] = frame.loc[late, col] - 200.0
    return frame


def stream(*, corrupt=None, missing=None, unreceipted=None, late=None):
    frames = {}
    for i, d in enumerate(DAYS[:N]):
        frames[d] = crash_day(d) if d == DAYS[23] else raw(d, KINDS[i % 4], drop=100 if d == missing else None)
        if d == corrupt:
            frames[d].loc[200, ["high", "close"]] = frames[d].loc[200, "open"] + 0.13
    rows = [{"product": "NQ", "session": d, "contract": "NQZ6", "status": "accepted",
             "recorded_at": f"{d}T23:00:00+00:00" if d != late else "2026-12-01T12:00:00+00:00"} for d in DAYS[:N]]

    def load(contract, day):
        if day == unreceipted:
            raise ValueError("provenance: raw file does not match its receipt")
        return frames[day].copy()
    return rows, load


def run(out, **kw):
    rows, load = stream(**kw)
    return forward.rebuild(out, sessions=rows, load=load, normalize=_normalize, kill_path=out.parent / "KILL")


def test_end_to_end_with_failures_injected(tmp_path, monkeypatch):
    # Faults on 21, 24 and 25; day 22 (the gap day's prior) arrives weeks late; day 23 is the gap day.
    faults = dict(corrupt=DAYS[21], missing=DAYS[24], unreceipted=DAYS[25], late=DAYS[22])
    out, clean = protocol(tmp_path / "live"), protocol(tmp_path / "clean")

    # 1. A crash with a position open mid-run: nothing is replaced; the restart completes the same journals.
    original, state = PaperRun.on_minute, {"crashed": False}

    def crash(self, m):
        fired = original(self, m)
        view = self.journal.view()
        if not state["crashed"] and m.session == DAYS[23] and any(ledger.position(view, a, "MNQ") for a in view["accounts"]):
            state["crashed"] = True
            raise SystemExit("power loss")
        return fired
    monkeypatch.setattr(PaperRun, "on_minute", crash)
    with pytest.raises(SystemExit):
        run(out, **faults)
    monkeypatch.setattr(PaperRun, "on_minute", original)
    assert state["crashed"] and not (out / "c1_s1" / "journal.jsonl").exists()
    summary = run(out, **faults)
    run(clean, **faults)
    for r in forward.RUNS:
        assert (out / r / "journal.jsonl").read_bytes() == (clean / r / "journal.jsonl").read_bytes()

    # 2. Data faults are refused per session, never substituted; late collection is flagged, still forward.
    refused = dict(summary["refused"])
    assert set(refused) == {DAYS[21], DAYS[24], DAYS[25]}
    assert "tick" in refused[DAYS[21]] and "rth" in refused[DAYS[24]] and "provenance" in refused[DAYS[25]]
    assert summary["evaluation_sessions"] == [DAYS[20], DAYS[22], DAYS[23]]
    daily = json.loads((out / "DAILY_REPORT.json").read_text())
    assert daily["data_integrity"]["backfilled_sessions"] == [DAYS[22]]
    sessions = {e["session"]: e for e in events(out / "c1_s1" / "journal.jsonl") if e["type"] == "SESSION"}
    assert sessions[DAYS[22]]["backfilled"] and not sessions[DAYS[23]]["backfilled"]

    # 3. The gap day: the trade exits far beyond its plan; the daily loss limit fires; costs are exact.
    report = json.loads((out / "c1_s1" / "report.json").read_text())
    primary = report["arms"]["TF-PAPER-MNQ-C1-v1:c1_s1:R2"]
    gap = [t for t in primary["trades"] if t["session"] == DAYS[23]]
    assert len(gap) == 1 and gap[0]["exit_tag"] == "GAP_STOP" and gap[0]["net_cents"] < -100_000
    assert primary["risk_events"].get("DLL_BREACH") or primary["risk_events"].get("SOFT_DAILY_STOP")
    for t in primary["trades"]:
        assert t["fees_cents"] == 122 * t["quantity"] and t["net_cents"] == t["gross_cents"] - t["fees_cents"]

    # 4. No trade in warm-up; every decision is in an evaluation session; the verdict makes no claim yet.
    assert all(t["session"] in summary["evaluation_sessions"] for a in report["arms"].values() for t in a["trades"])
    evaluation = json.loads((out / "evaluation.json").read_text())
    assert evaluation["verdict"] == "INSUFFICIENT_EVIDENCE"

    # 5. Three separate views; the account view uses Tradeify's own commission and is labelled a simulation.
    assert {"strategy_view", "execution_view", "account_view", "data_integrity"} <= set(daily)
    assert daily["strategy_view"]["verdict"] == "INSUFFICIENT_EVIDENCE"
    assert "SIMULATION" in daily["account_view"]["label"] and len(daily["account_view"]["observed_path"]) == 12
    assert "# MNQ-C1 forward paper" in (out / "DAILY_REPORT.md").read_text()
    log = [json.loads(x) for x in (out / "PROCESSING_LOG.jsonl").read_text().splitlines()]
    assert len(log) == 1 and log[0]["verdict"] == "INSUFFICIENT_EVIDENCE"      # only completed runs are logged

    # 6. Independent verification passes; then a corrupted journal is detected, refused, and rebuilt by quarantine.
    rows, load = stream(**faults)
    assert forward.verify(out, sessions=rows, load=load, normalize=_normalize)["verdict"] == "VERIFIED"
    journal = out / "control_s1" / "journal.jsonl"
    good = journal.read_bytes()
    journal.write_bytes(good[:300] + bytes([good[300] ^ 1]) + good[301:])
    assert forward.verify(out, sessions=rows, load=load, normalize=_normalize)["verdict"] == "FAILED"
    with pytest.raises(forward.ForwardRefused, match="does not extend"):
        run(out, **faults)
    journal.rename(journal.with_name("journal.quarantined.jsonl"))
    run(out, **faults)
    assert journal.read_bytes() == good

    # 7. Duplicate session rows and an active kill switch are refused before anything is written.
    dup_rows, load = stream(**faults)
    with pytest.raises(forward.ForwardRefused, match="duplicate session"):
        forward.rebuild(out, sessions=dup_rows + dup_rows[-1:], load=load, normalize=_normalize, kill_path=tmp_path / "none")
    before = {r: (out / r / "journal.jsonl").read_bytes() for r in forward.RUNS}
    (out.parent / "KILL").write_text("stop")                           # the kill path the runs are given
    with pytest.raises(forward.ForwardRefused, match="global kill"):
        run(out, **faults)
    assert all((out / r / "journal.jsonl").read_bytes() == before[r] for r in forward.RUNS)
