"""Per-session forward audit (src/paper_execution/session_audit.py, scripts/paper/review_c1_sessions.py).

A genuine synthetic forward run must pass every check; each kind of violation, injected into a copy of its events or
report, must be caught. Synthetic data only."""
import copy
import importlib.util
import json
from datetime import datetime
from pathlib import Path

from src.paper_execution import forward, session_audit
from src.paper_execution.report import build

ROOT = Path(__file__).resolve().parents[1]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


F = load("c1_forward_fixtures_audit", ROOT / "tests/test_c1_forward.py")
CLI = load("review_c1_sessions_cli", ROOT / "scripts/paper/review_c1_sessions.py")


def forward_run(tmp):
    out = F.protocol(tmp)
    F.rebuild(out, 24)
    sessions, _ = F.market(24)
    return out, sessions


def inputs(out, sessions, run="c1_s1"):
    config = json.loads((out / "FORWARD_CONFIG.json").read_text())
    rows = [json.loads(line) for line in (out / run / "journal.jsonl").read_text().splitlines()]
    kw = dict(slip_ticks=forward.RUNS[run]["slip"], config_sha256=forward.sha(out / "FORWARD_CONFIG.json"),
              calendar=forward.load_calendar(out / "CALENDAR.json")["scheduled_sessions"],
              evaluation=session_audit.expected_evaluation(sessions, config))
    return rows, build(out / run / "journal.jsonl"), config, kw


def failed(result):
    return {c["check"] for c in result["checks"] if not c["ok"]}


def test_a_genuine_forward_run_passes_every_check(tmp_path):
    out, sessions = forward_run(tmp_path)
    result = CLI.review(out, sessions)
    assert result["ok"], [(n, failed(r)) for n, r in result["runs"].items()]
    assert result["expected_evaluation_sessions"] == F.DAYS[20:24]
    primary = result["runs"]["c1_s1"]
    assert [d["session"] for d in primary["sessions"]] == F.DAYS[20:24]
    assert sum(a["trades"] for d in primary["sessions"] for a in d["arms"].values()) > 0     # it audited real trades
    assert {c["check"] for c in primary["checks"]} >= {"hash_chain", "report_matches_journal", "header", "sessions",
        "warmup_not_traded", "max_trades_per_session", "risk_cap_and_quantity", "flat_by_close", "fees",
        "entries_follow_accepted_decisions", "no_entries_after_lock_or_halt"}
    assert "ALL CHECKS PASSED" in CLI.render(result)


def test_each_violation_is_caught(tmp_path):
    out, sessions = forward_run(tmp_path)
    rows, report, config, kw = inputs(out, sessions)
    assert session_audit.audit_run(rows, report, config, "c1_s1", **kw)["ok"]
    accepted = [i for i, r in enumerate(rows) if r["event"]["type"] == "DECISION" and r["event"]["accepted"]]
    assert accepted

    def run(r=rows, rep=report, **over):
        return failed(session_audit.audit_run(r, rep, config, "c1_s1", **{**kw, **over}))

    warm = copy.deepcopy(rows)                                         # a decision dated in a warm-up session
    e = warm[accepted[0]]["event"]
    e["signal_id"] = F.DAYS[3] + e["signal_id"][10:]
    assert "warmup_not_traded" in run(warm)

    late = copy.deepcopy(report)                                       # a position held past the 15:55 flatten bar
    t = next(t for a in late["arms"].values() for t in a["trades"])
    t["exit_at_ms"] = int(datetime.fromisoformat(f"{t['session']}T15:58:00-05:00").timestamp() * 1000)
    assert "flat_by_close" in run(rep=late)

    fee = copy.deepcopy(report)                                        # a wrong round-turn fee
    next(t for a in fee["arms"].values() for t in a["trades"])["fees_cents"] += 1
    assert "fees" in run(rep=fee)

    risk = copy.deepcopy(rows)                                         # an entry planned above the $250 risk cap
    risk[accepted[0]]["event"]["policy"]["worst_planned_risk"] = 300.0
    assert "risk_cap_and_quantity" in run(risk)

    locked = copy.deepcopy(rows)                                       # an entry after the day's loss lock
    d = locked[accepted[0]]
    locked.insert(accepted[0], {"at_ms": d["at_ms"] - 60_000, "event": {
        "type": "RISK_EVENT", "account": d["event"]["account"], "rule": "DLL_BREACH",
        "trade_date": d["event"]["signal_id"][:10], "detail": "synthetic"}})
    assert "no_entries_after_lock_or_halt" in run(locked)

    assert "header" in run(config_sha256="0" * 64)                     # a journal from another protocol
    assert "sessions" in run(evaluation=F.DAYS[20:23])                 # sessions differing from the ledger


def test_a_tampered_journal_fails_review_and_the_cli_exits_4(tmp_path, monkeypatch, capsys):
    out, sessions = forward_run(tmp_path)
    journal = out / "c1_s3" / "journal.jsonl"
    text = journal.read_text()
    journal.write_text(text.replace('"quantity": 5', '"quantity": 6', 1) if '"quantity": 5' in text
                       else text.replace('"WARMUP"', '"EVALUATION"', 1))
    result = CLI.review(out, sessions)
    assert not result["ok"] and not result["runs"]["c1_s3"]["ok"] and result["runs"]["c1_s1"]["ok"]
    monkeypatch.setattr(CLI.fv, "folder", lambda group: out)
    monkeypatch.setattr(CLI, "forward_sessions", lambda product: sessions)
    monkeypatch.setattr("sys.argv", ["review_c1_sessions.py"])
    assert CLI.main() == 4 and "CHECK FAILED" in capsys.readouterr().out
    assert json.loads((out / "SESSION_REVIEW.json").read_text())["ok"] is False


def test_nothing_to_review_during_warm_up(tmp_path, monkeypatch, capsys):
    out = F.protocol(tmp_path)                                        # protocol written, no journal yet
    monkeypatch.setattr(CLI.fv, "folder", lambda group: out)
    monkeypatch.setattr("sys.argv", ["review_c1_sessions.py"])
    assert CLI.main() == 0 and json.loads(capsys.readouterr().out)["status"] == "WAITING"
    assert not (out / "SESSION_REVIEW.json").exists()
