"""Broker-independent paper runner: R:R arms side by side, full records, one mode per journal, forward-only feed,
reproducible reports, and existing strategies plugged in unchanged. Synthetic prices only."""
import hashlib
from datetime import date, datetime, timezone
from fractions import Fraction
from pathlib import Path

import pandas as pd
import pytest

import src.backtest.replay_engine as replay_engine
from src.paper_execution import ledger
from src.paper_execution import topstep_rules as tr
from src.paper_execution.report import build
from src.paper_execution.runner import ForwardFeed, PaperRun, minute_frame
from src.research.prospective_futures_collector import _normalize

CAL = tr.Calendar("synthetic test calendar")
DAYS = ("2026-11-02", "2026-11-03")


class StepStrategy:
    """A test strategy: one filtered candidate at 10:00 and one long signal at the 10:01 close each session."""

    def on_minute(self, m, emit):
        if m.et_minute == 600:
            emit("RULE_EVAL", result="FILTERED", candidate=-1, blockers=["Hourly trend does not agree"], bar_end=m.iso_end_et)
        if m.et_minute == 601:
            return {"direction": 1, "limit": m.close + 0.25, "stop": m.close - 2.5, "signal_time": m.iso_end_et}
        return None


def provider_rows(day: str, base=20000.0, contract="NQZ6") -> pd.DataFrame:
    """One regular session in the provider's raw format: flat until 10:02, then up a tick a minute."""
    et = pd.date_range(f"{day} 09:30", periods=390, freq="min", tz="America/New_York")
    closes = [base + 0.25 * max(0, i - 32) for i in range(390)]
    opens = [base] + closes[:-1]
    return pd.DataFrame({"window_start": et.tz_convert("UTC").as_unit("ns").asi8, "open": opens,
                         "high": [max(o, c) + 0.25 for o, c in zip(opens, closes)],
                         "low": [min(o, c) for o, c in zip(opens, closes)], "close": closes, "volume": 100,
                         "session_end_date": day, "ticker": contract, "transactions": 10, "dollar_volume": 1.0})


def synthetic_data(days=DAYS):
    frames = [_normalize(provider_rows(d), "NQZ6", date.fromisoformat(d))[0] for d in days]
    return minute_frame(pd.concat(frames, ignore_index=True), "NQ")


def paper_run(tmp_path, name="run", mode="SYNTHETIC", strategy=None, journal=None, **kw):
    return PaperRun(run_id=name, mode=mode, strategy=strategy or StepStrategy(), strategy_config={"id": "step-test"},
                    symbol="MNQ", journal_path=tmp_path / f"{journal or name}.jsonl", calendar=CAL, kill_path=tmp_path / "KILL",
                    feed={"kind": "synthetic", "sessions": list(DAYS)}, flat_et_minute=945, **kw)


def test_rr_arms_run_side_by_side_with_full_records(tmp_path):
    run = paper_run(tmp_path)
    run.run(synthetic_data())
    report = build(run.journal.path)
    assert report["mode"] == "SYNTHETIC" and report["label"].startswith("SYNTHETIC")
    assert report["signals"] == {"traded": 2, "duplicates_ignored": 0, "filtered": 2, "warmup_not_traded": 0}
    assert len(report["arms"]) == 4
    for name, arm in report["arms"].items():
        reward = Fraction(arm["reward"])
        assert arm["decisions"] == {"ACCEPTED": 2} and arm["stats"]["trades"] == 2 and arm["halted"] is None
        for t in arm["trades"]:
            risk = t["entry_fill"] - t["stop"]                          # 11 ticks: fill one tick above the close
            assert risk == 11 and t["target"] - t["entry_fill"] == int(reward * risk)   # rounded toward the entry
            assert t["exit_kind"] == "target" and t["quantity"] == 10 and t["fees_cents"] == 122 * 10
            assert t["entry_slippage_ticks"] == 0 and t["exit_slippage_ticks"] == 0
            assert t["r_multiple_float"] == round((int(reward * risk) * 500 - 1220) / (risk * 500), 4)
        assert [d for d, _ in arm["end_of_day"]] == list(DAYS)
    nets = {Fraction(a["reward"]): a["stats"]["net_cents"] for a in report["arms"].values()}
    assert nets[Fraction(3)] > nets[Fraction(5, 2)] > nets[Fraction(2)] > nets[Fraction(3, 2)]


def test_report_is_reproducible(tmp_path):
    reports = []
    for sub in ("a", "b"):
        (tmp_path / sub).mkdir()
        run = paper_run(tmp_path / sub)
        run.run(synthetic_data())
        reports.append(build(run.journal.path))
    assert reports[0]["report_sha256"] == reports[1]["report_sha256"]
    assert reports[0]["journal"]["tip"] == reports[1]["journal"]["tip"]


def test_one_mode_per_journal_and_forward_runs_need_a_registration(tmp_path):
    paper_run(tmp_path).run(synthetic_data(DAYS[:1]))
    with pytest.raises(ledger.LedgerError, match="one run mode"):
        paper_run(tmp_path, name="run2", journal="run", mode="FORWARD_EOD", registration="REG-1", rewards=[2])
    with pytest.raises(ledger.LedgerError, match="registration"):
        paper_run(tmp_path, name="fwd", mode="FORWARD_EOD")


def test_forward_feed_only_evaluates_sessions_collected_after_registration(tmp_path):
    registered = datetime(2026, 11, 2, 18, 0, tzinfo=timezone.utc)
    sessions = [{"product": "NQ", "session": "2026-11-02", "contract": "NQZ6", "recorded_at": "2026-11-02T23:00:00+00:00"},
                {"product": "NQ", "session": "2026-11-03", "contract": "NQZ6", "recorded_at": "2026-11-03T23:00:00+00:00"},
                {"product": "ES", "session": "2026-11-03", "contract": "ESZ6", "recorded_at": "2026-11-03T23:00:00+00:00"}]
    feed = ForwardFeed("NQ", registered, sessions, lambda contract, day: provider_rows(day, contract=contract), _normalize)
    assert feed.evaluation_sessions == ["2026-11-03"]                   # 11-02 began before the registration
    assert [s["session"] for s in feed.warmup] == ["2026-11-02"] and feed.refused == []
    data = feed.data()                                                   # default: forward sessions only
    assert set(data.session) == {"2026-11-03"} and data.n == 390
    assert set(feed.data(include_warmup=True).session) == set(DAYS)
    run = paper_run(tmp_path, name="fwd", mode="FORWARD_EOD", registration="REG-TEST-1")
    run.run(data)
    report = build(run.journal.path)
    assert report["mode"] == "FORWARD_EOD" and report["runs"]["fwd"]["registration"] == "REG-TEST-1"


def test_existing_registered_rules_plug_in_unchanged(tmp_path):
    strategy = replay_engine.RegisteredRules({"id": "OR_RETEST-5-2R", "family": "OR_RETEST", "tf": 5}, list(DAYS[1:]))
    run = paper_run(tmp_path, name="preset", strategy=strategy, entry_eligible_bars=5)
    run.run(synthetic_data())
    start = run.journal.rows()[[r["event"]["type"] for r in run.journal.rows()].index("RUN_STARTED")]["event"]
    assert start["strategy"]["class"] == "RegisteredRules"
    assert start["strategy"]["source_sha256"] == hashlib.sha256(Path(replay_engine.__file__).read_bytes()).hexdigest()
    report = build(run.journal.path)
    assert all(a["halted"] is None and len(a["end_of_day"]) == 2 for a in report["arms"].values())


def test_warmup_sessions_feed_the_strategy_but_never_trade(tmp_path):
    registered = datetime(2026, 11, 2, 18, 0, tzinfo=timezone.utc)
    sessions = [{"product": "NQ", "session": d, "contract": "NQZ6", "recorded_at": f"{d}T23:00:00+00:00"} for d in DAYS]
    feed = ForwardFeed("NQ", registered, sessions, lambda contract, day: provider_rows(day, contract=contract), _normalize)
    seen = []

    class Recording(StepStrategy):
        def on_minute(self, m, emit):
            seen.append(m.session)
            return super().on_minute(m, emit)

    run = paper_run(tmp_path, name="fwd", mode="FORWARD_EOD", registration="REG-TEST-1", strategy=Recording(),
                    evaluation_sessions=feed.evaluation_sessions)
    run.run(feed.data(include_warmup=True))
    assert set(seen) == set(DAYS)                                        # the warm-up day reached the strategy
    rows = [r["event"] for r in run.journal.rows()]
    start = next(e for e in rows if e["type"] == "RUN_STARTED")
    assert start["evaluation_sessions"] == ["2026-11-03"]
    warm = [e for e in rows if e["type"] == "SIGNAL" and e["payload"].get("result") == "WARMUP_NOT_TRADED"]
    assert [e["signal_id"].split(":")[0] for e in warm] == ["2026-11-02"]
    decided = {e["signal_id"].split(":")[0] for e in rows if e["type"] == "DECISION"}
    assert decided == {"2026-11-03"}                                     # no arm ever saw the warm-up signal
    report = build(run.journal.path)
    assert report["signals"] == {"traded": 1, "duplicates_ignored": 0, "filtered": 2, "warmup_not_traded": 1}
    assert all(a["stats"]["trades"] == 1 for a in report["arms"].values())
