"""Synthetic tests for scripts/research/alpha_scan_v2_record.py: the refusals, the dry run and the two appended rows.

No registry, result or spec file is read or written: every path points under tmp_path and the registry is in memory.
All figures are made up.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec_ = importlib.util.spec_from_file_location("as2_record", ROOT / "scripts" / "research" / "alpha_scan_v2_record.py")
REC = importlib.util.module_from_spec(spec_)
spec_.loader.exec_module(REC)

from src.research import experiment_registry  # noqa: E402

WORDS = "2026-12-04: 'approve the AS03 records'"
DSR = {"n_trials": 9, "deflated_sharpe_ratio": 0.01}


def result(spec_sha: str) -> dict:
    head = {"label": "UNRESOLVED", "realised_events": 98, "no_entry_bar": 2, "halts": 0, "delistings": 3,
            "mean_y_bps": -1.0, "net_mean_bps": -2.0, "mean_round_trip_cost_bps": 1.0, "p_one_sided": 0.6,
            "p_bootstrap": 0.6, "p_hac": 0.5, "event_minus_twin_unpaired_bps": -3.0, "event_minus_mover_bps": -0.5,
            "kill_p_one_sided": 0.2, "kill_p_bootstrap": 0.1, "kill_p_hac": 0.2,
            "upper95_gross_bps_hac_report_only": 5.0, "sharpe_annual_net_1x_2x": [-0.5, -0.6]}
    risk = {"total_usd": -1.0, "max_drawdown_usd": 2.0, "longest_losing_streak": 3, "capped_at_notional_cap": 4}
    return {"synthetic": False, "label": "UNRESOLVED", "headline": head, "spec_sha256": spec_sha, "trial": REC.TRIAL,
            "sleeve": "A", "sentinel_D1": {"tripped": 0}, "flags": {"cost_fragile": True, "concentrated": False},
            "alpha_one_sided": 0.1, "admission_event_id": "adm", "code_freeze_event_id": "frz",
            "run_started_event_id": "run", "started_utc": "t0", "written_utc": "t1", "python_version": "3.x",
            "numpy_version": "9.9",
            "counts": {"primary_events": 100, "filled": 98, "controls": {"chosen": 500, "unfilled": 1}},
            "primary": {"cr1": {"clusters": 18, "se_bps": 1.5}, "hac": {"se": 1.7}},
            "quarters": {"positive_of_those": 2, "quarters_with_30_plus": 6,
                         "by_quarter": {"2025-Q1": {"mean_y_bps": -1.0}}},
            "twins": {"realised": 900, "counts": {"drawn": 950}}, "no_news_movers": {"realised_selections": 200},
            "calendar_time": {"sharpe_annual_gross": -0.4,
                              "dsr": {"at_registration": DSR, "effective_n_320_report_only": DSR,
                                      "effective_n_520_report_only": DSR}},
            "report_only": {"R_units": {"mean_y_R": -0.01, "mean_net_R": -0.02},
                            "event_minus_twin_paired": {"mean_bps": -2.5},
                            "tradable_version": {"events_taken": 30, "realised_events": 98, "risk_250": risk,
                                                 "risk_400": risk, "risk_500": risk, "risk_1000": risk}}}


class FakeRegistry:
    def __init__(self, rows):
        self.rows = list(rows)

    def read_registry(self):
        return list(self.rows)

    def append_event(self, event):
        if any(r["event_id"] == event["event_id"] for r in self.rows):
            return False
        self.rows.append(dict(event))
        return True


@pytest.fixture
def env(tmp_path, monkeypatch):
    """A synthetic run folder, spec and documents under tmp_path, and an in-memory registry holding the chain."""
    run = tmp_path / REC.RUN
    run.mkdir(parents=True)
    spec_path = tmp_path / REC.SPEC_FILE
    spec_path.parent.mkdir(parents=True)
    spec_path.write_text('{"synthetic spec": 1}\n')
    spec_sha = hashlib.sha256(spec_path.read_bytes()).hexdigest()
    for doc in (REC.WRITE_UP, REC.REVIEW_DOC):
        (tmp_path / doc).write_text("synthetic\n")
    (run / "RESULT.json").write_text(json.dumps(result(spec_sha)))
    (run / "OUTPUT_SCAN.json").write_text(json.dumps({"pass": True, "problems": [], "unexpected": []}))
    for name in ("EVENT_LEDGER.csv", "TWIN_LEDGER.csv", "CALENDAR_DAILY.csv", "RUN_STARTED.json"):
        (run / name).write_text(name)
    monkeypatch.setattr(REC, "ROOT", tmp_path)
    monkeypatch.setattr(REC, "SPEC", spec_sha)
    monkeypatch.setattr(REC, "PINNED", {p: REC.sha(p) for p in REC.PINNED})
    reg = FakeRegistry([
        {"event_id": "adm", "event_type": "research_decision", "name": "ALPHA-SCAN-v2-ADMISSION-PASSED"},
        {"event_id": "reg", "event_type": "experiment_registration", "strategy_id": REC.TRIAL,
         "spec_sha256": spec_sha, "experiment_id": "exp-1"},
        {"event_id": "frz", "event_type": "research_decision", "name": "ALPHA-SCAN-v2-CODE-FREEZE"},
        {"event_id": "run", "event_type": "research_decision", "name": REC.RUN_STARTED}])
    for name in ("read_registry", "append_event"):
        monkeypatch.setattr(experiment_registry, name, getattr(reg, name))
    return reg


def test_dry_run_prints_two_events_and_writes_nothing(env, capsys):
    assert REC.main([]) == 0
    out = capsys.readouterr().out
    events = json.loads(out[:out.rindex("DRY RUN")])
    assert [e["event_type"] for e in events] == ["experiment_outcome", "research_decision"]
    assert events[1]["name"] == REC.DISPOSITION and events[1]["payload"]["forward_choice"] == "no-forward"
    assert events[1]["payload"]["outcome_event_id"] == events[0]["event_id"]
    assert len(env.rows) == 4


def test_apply_writes_the_outcome_then_the_disposition_and_is_idempotent(env):
    assert REC.main(["--apply", "--forward", "no-forward", "--owner-approval", WORDS]) == 0
    outcome, disposition = env.rows[4], env.rows[5]
    assert outcome["event_type"] == "experiment_outcome" and outcome["status"] == "UNRESOLVED"
    assert outcome["experiment_id"] == "exp-1" and outcome["outcome"]["sleeve"] == "A"
    assert disposition["name"] == REC.DISPOSITION and disposition["sleeve"] == "A"
    assert disposition["payload"]["outcome_event_id"] == outcome["event_id"]
    assert disposition["payload"]["owner_approval"] == WORDS and disposition["payload"]["sleeve"] == "A"
    assert disposition["payload_sha256"] == REC.canonical_sha(disposition["payload"])
    assert REC.main(["--apply", "--forward", "no-forward", "--owner-approval", WORDS]) == 0
    assert len(env.rows) == 6


def test_a_changed_disposition_under_the_same_name_is_refused(env):
    assert REC.main(["--apply", "--forward", "no-forward", "--owner-approval", WORDS]) == 0
    with pytest.raises(SystemExit):
        REC.main(["--apply", "--forward", "forward-paper", "--owner-approval", WORDS])
    assert len(env.rows) == 6


@pytest.mark.parametrize("argv", [["--apply"], ["--apply", "--forward", "no-forward"],
                                  ["--apply", "--owner-approval", WORDS],
                                  ["--apply", "--forward", "no-forward", "--owner-approval", "ok"]])
def test_apply_needs_the_forward_choice_and_the_owners_words(env, argv):
    with pytest.raises(SystemExit):
        REC.main(argv)
    assert len(env.rows) == 4


@pytest.mark.parametrize("case", ["result_changed", "ledger_changed", "spec_changed", "write_up_missing",
                                  "not_registered", "other_run_started", "label", "scan_failed", "other_outcome"])
def test_refusals_write_nothing(env, monkeypatch, case):
    run = REC.ROOT / REC.RUN
    if case == "result_changed":
        (run / "RESULT.json").write_text(json.dumps({**result(REC.SPEC), "label": "SHORTLIST_FOR_FORWARD"}))
    elif case == "ledger_changed":
        (run / "EVENT_LEDGER.csv").write_text("edited")
    elif case == "spec_changed":
        (REC.ROOT / REC.SPEC_FILE).write_text("edited")
    elif case == "write_up_missing":
        (REC.ROOT / REC.WRITE_UP).unlink()
    elif case == "not_registered":
        env.rows = [r for r in env.rows if r["event_id"] != "reg"]
    elif case == "other_run_started":
        env.rows = [{**r, "event_id": "run-2"} if r["event_id"] == "run" else r for r in env.rows]
    elif case in ("label", "scan_failed"):
        if case == "label":
            (run / "RESULT.json").write_text(json.dumps({**result(REC.SPEC), "label": "KILLED_ECONOMIC"}))
        else:
            (run / "OUTPUT_SCAN.json").write_text(json.dumps({"pass": False, "problems": ["x"], "unexpected": []}))
        monkeypatch.setattr(REC, "PINNED", {p: REC.sha(p) for p in REC.PINNED})
    elif case == "other_outcome":
        env.rows.append({"event_id": "out-0", "event_type": "experiment_outcome", "strategy_id": REC.TRIAL})
    n = len(env.rows)
    with pytest.raises(SystemExit):
        REC.main(["--apply", "--forward", "no-forward", "--owner-approval", WORDS])
    assert len(env.rows) == n
