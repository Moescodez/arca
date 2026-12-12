import json

import pandas as pd
import pytest

from src.research import prospective_futures_collector as collector
from src.app import auto_backtest


def test_append_is_restart_safe_and_checksum_chained(tmp_path, monkeypatch):
    monkeypatch.setattr(collector, "BASE", tmp_path)
    monkeypatch.setattr(collector, "LEDGER", tmp_path / "evidence.jsonl")
    event = {"observation_id": "stable-id", "event_type": "test", "value": 1}
    assert collector.append_event(event) is True
    assert collector.append_event(event) is False
    rows = collector.LEDGER.read_text().splitlines()
    assert len(rows) == 1
    parsed = json.loads(rows[0])
    assert parsed["previous_checksum"] == "0" * 64
    assert collector._existing()[0] == {"stable-id"}


def test_checksum_tampering_is_detected(tmp_path, monkeypatch):
    monkeypatch.setattr(collector, "BASE", tmp_path)
    monkeypatch.setattr(collector, "LEDGER", tmp_path / "evidence.jsonl")
    collector.append_event({"observation_id": "one", "event_type": "test"})
    collector.LEDGER.write_text(collector.LEDGER.read_text().replace('"event_type":"test"', '"event_type":"changed"'))
    with pytest.raises(RuntimeError, match="checksum"):
        collector._existing()


def test_pre_cutoff_collection_is_rejected():
    with pytest.raises(ValueError, match="before 2026-10-24"):
        collector.collect_session(None, "NQ", collector.START - collector.timedelta(days=1))


def test_setup_audit_records_each_breakout_during_warmup():
    index = pd.date_range("2026-10-26 09:30", periods=12, freq="5min", tz="America/New_York")
    bars = pd.DataFrame({"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0,
                         "volume": 10.0}, index=index)
    bars["end"] = bars.index + pd.Timedelta(minutes=5)
    bars.loc[index[7], "close"] = 102.0
    bars.loc[index[8], "close"] = 102.5
    rows = collector._setup_audit(bars, [], "NQZ6")
    assert len(rows) == 2
    assert all(row["status"] == "rejected" for row in rows)
    assert all(row["reason"] == "same_contract_volume_warmup" for row in rows)


def test_existing_product_session_skips_provider_request(tmp_path, monkeypatch):
    monkeypatch.setattr(collector, "BASE", tmp_path)
    monkeypatch.setattr(collector, "LEDGER", tmp_path / "evidence.jsonl")
    collector.append_event({"observation_id": "prior", "event_type": "session",
                            "product": "NQ", "session": "2026-10-26"})
    result = collector.collect_session(None, "NQ", collector.date(2026, 10, 26))
    assert result["status"] == "duplicate_skipped"


def test_missing_bars_are_rejected_without_fabrication():
    rows = pd.DataFrame({"window_start": [], "session_end_date": []})
    frame, issues = collector._normalize(rows, "NQZ6", collector.date(2026, 10, 26))
    assert frame is None
    assert issues == ["provider_empty"]


def test_pre_rth_provider_lag_is_reported_as_stale():
    timestamp = pd.Timestamp("2026-10-26 08:34", tz="America/New_York").tz_convert("UTC").value
    rows = pd.DataFrame({
        "window_start": [timestamp], "session_end_date": ["2026-10-26"],
        "ticker": ["NQZ6"], "open": [1.0], "high": [1.0], "low": [1.0],
        "close": [1.0], "volume": [1.0],
    })
    frame, issues = collector._normalize(rows, "NQZ6", collector.date(2026, 10, 26))
    assert frame is None
    assert any(issue.startswith("stale_provider_last_timestamp_et:2026-10-26T08:34") for issue in issues)


def _provider_minutes(session: str, periods: int = 390, ticker: str = "ESZ6") -> pd.DataFrame:
    timestamps = pd.date_range(f"{session} 09:30", periods=periods, freq="min", tz="America/New_York")
    return pd.DataFrame({
        "window_start": [stamp.value for stamp in timestamps.tz_convert("UTC")],
        "session_end_date": session,
        "ticker": ticker,
        "open": 100.0,
        "high": 100.25,
        "low": 99.75,
        "close": 100.0,
        "volume": 1.0,
    })


def test_sparse_deferred_contract_is_volume_usable_but_not_execution_complete():
    rows = _provider_minutes("2026-10-26", periods=43, ticker="ESH7")

    strict_frame, strict_issues = collector._normalize(
        rows, "ESH7", collector.date(2026, 10, 26)
    )
    candidate_frame, candidate_issues = collector._normalize(
        rows, "ESH7", collector.date(2026, 10, 26), require_complete_rth=False
    )

    assert strict_frame is None
    assert "missing_rth_minutes:347" in strict_issues
    assert candidate_frame is not None
    assert len(candidate_frame) == 43
    assert "missing_rth_minutes:347" in candidate_issues


def test_sparse_deferred_contract_does_not_block_complete_front_month(tmp_path, monkeypatch):
    monkeypatch.setattr(collector, "BASE", tmp_path)
    monkeypatch.setattr(collector, "LEDGER", tmp_path / "evidence.jsonl")
    monkeypatch.setattr(collector, "_select_contract", lambda *_args: ["ESZ6", "ESH7"])
    full = _provider_minutes("2026-10-26")
    sparse = _provider_minutes("2026-10-26", periods=43, ticker="ESH7")

    def fetch(_client, ticker, _session):
        rows = full if ticker == "ESZ6" else sparse
        return rows, {"ticker": ticker, "response_sha256": f"sha-{ticker}"}

    monkeypatch.setattr(collector, "_fetch", fetch)
    monkeypatch.setattr(collector, "_bars5", lambda _minutes: pd.DataFrame())
    monkeypatch.setattr(collector, "_summary", lambda *_args: {"contract": "ESZ6", "slots": {}})
    monkeypatch.setattr(collector, "_setup_audit", lambda *_args: [{"status": "no_signal"}])
    monkeypatch.setattr(collector, "_signal", lambda *_args: (None, "no_signal"))
    monkeypatch.setattr(collector, "build_exploratory_specs", lambda: [{
        "candidate_id": collector.STRATEGY_ID, "spec_sha256": "frozen-spec"
    }])

    result = collector.collect_session(None, "ES", collector.date(2026, 10, 26))

    assert result["event_type"] == "session"
    assert result["contract"] == "ESZ6"
    assert result["issues"] == []
    assert result["candidate_coverage"]["ESZ6"]["complete_for_execution"] is True
    assert result["candidate_coverage"]["ESH7"]["complete_for_execution"] is False
    assert result["candidate_rth_volume"] == {"ESZ6": 390.0, "ESH7": 43.0}
    assert result["admission_policy_version"] == collector.ADMISSION_POLICY_VERSION


def test_incomplete_selected_front_month_is_rejected_even_if_deferred_is_complete(tmp_path, monkeypatch):
    monkeypatch.setattr(collector, "BASE", tmp_path)
    monkeypatch.setattr(collector, "LEDGER", tmp_path / "evidence.jsonl")
    monkeypatch.setattr(collector, "_select_contract", lambda *_args: ["ESZ6", "ESH7"])
    partial_front = _provider_minutes("2026-10-26", periods=61)
    complete_deferred = _provider_minutes("2026-10-26", ticker="ESH7")

    def fetch(_client, ticker, _session):
        rows = partial_front if ticker == "ESZ6" else complete_deferred
        return rows, {"ticker": ticker, "response_sha256": f"sha-{ticker}"}

    monkeypatch.setattr(collector, "_fetch", fetch)
    result = collector.collect_session(None, "ES", collector.date(2026, 10, 26))

    assert result["status"] == "rejected"
    assert result["selected_contract"] == "ESZ6"
    assert "ESZ6:missing_rth_minutes:329" in result["issues"]
    assert result["candidate_coverage"]["ESH7"]["complete_for_execution"] is True


def test_daily_status_reports_missing_credentials(tmp_path, monkeypatch):
    monkeypatch.setattr(collector, "BASE", tmp_path / "prospective")
    monkeypatch.setattr(collector, "LEDGER", tmp_path / "prospective/evidence.jsonl")
    monkeypatch.setattr(collector, "STATE", tmp_path / "prospective/state.json")
    monkeypatch.setattr(collector, "REPORT", tmp_path / "daily.json")
    monkeypatch.setattr(collector, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.delenv("MASSIVE_API_KEY", raising=False)
    monkeypatch.delenv("POLYGON_API_KEY", raising=False)
    monkeypatch.setattr("src.research.experiment_registry.PATH", tmp_path / "registry.jsonl")
    result = collector.daily_collect(collector.date(2026, 10, 26))
    assert result["new_results"][0]["status"] == "provider_failure"
    assert "missing_massive_api_key" in result["unresolved_issues"]


def test_scheduler_collects_same_weekday_after_close():
    now = collector.datetime(2026, 10, 26, 18, 30)
    assert collector._latest_complete_session(now) == collector.date(2026, 10, 26)
    before_close = collector.datetime(2026, 10, 26, 15, 0)
    assert collector._latest_complete_session(before_close) == collector.date(2026, 10, 23)


def test_atomic_append_preserves_prior_ledger_on_interrupted_replace(tmp_path, monkeypatch):
    monkeypatch.setattr(collector, "BASE", tmp_path)
    monkeypatch.setattr(collector, "LEDGER", tmp_path / "evidence.jsonl")
    assert collector.append_event({"observation_id": "one", "event_type": "test"})
    prior = collector.LEDGER.read_bytes()
    real_replace = collector.os.replace

    def interrupted(source, destination):
        if collector.Path(destination) == collector.LEDGER:
            raise OSError("simulated interruption")
        return real_replace(source, destination)

    monkeypatch.setattr(collector.os, "replace", interrupted)
    with pytest.raises(OSError, match="simulated interruption"):
        collector.append_event({"observation_id": "two", "event_type": "test"})
    assert collector.LEDGER.read_bytes() == prior
    assert collector._existing()[0] == {"one"}


def test_running_state_is_reported_as_recovered_after_restart(tmp_path, monkeypatch):
    monkeypatch.setattr(collector, "BASE", tmp_path / "prospective")
    monkeypatch.setattr(collector, "LEDGER", tmp_path / "prospective/evidence.jsonl")
    monkeypatch.setattr(collector, "STATE", tmp_path / "prospective/state.json")
    monkeypatch.setattr(collector, "REPORT", tmp_path / "daily.json")
    monkeypatch.setattr(collector, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.delenv("MASSIVE_API_KEY", raising=False)
    monkeypatch.delenv("POLYGON_API_KEY", raising=False)
    monkeypatch.setattr("src.research.experiment_registry.PATH", tmp_path / "registry.jsonl")
    collector.STATE.parent.mkdir(parents=True, exist_ok=True)
    collector.STATE.write_text('{"status":"RUNNING","run_id":"interrupted"}\n')

    result = collector.daily_collect(collector.date(2026, 10, 26))

    assert result["recovered_interrupted_run"] is True
    assert json.loads(collector.STATE.read_text())["status"] == "COMPLETED"


def test_catchup_enumerates_all_weekday_sessions_in_order():
    sessions = collector._catchup_sessions(collector.date(2026, 11, 9))
    assert sessions[0] == collector.date(2026, 10, 26)
    assert sessions[-1] == collector.date(2026, 11, 9)
    assert sessions == sorted(sessions)


def test_scheduler_runs_es_nq_then_m2k_shadow(monkeypatch):
    commands = []
    monkeypatch.setattr(auto_backtest, "_run_command", lambda command: commands.append(command) or True)
    assert auto_backtest.prospective_futures_collect() is True
    assert commands == [
        [auto_backtest.sys.executable, "-m", "src.research.prospective_futures_collector"],
        [auto_backtest.sys.executable, "-m", "src.research.m2k_shadow_pipeline"],
    ]


def test_scheduler_reports_failure_if_either_stage_fails(monkeypatch):
    outcomes = iter((True, False))
    monkeypatch.setattr(auto_backtest, "_run_command", lambda _command: next(outcomes))
    assert auto_backtest.prospective_futures_collect() is False


def test_changed_provider_response_is_versioned_without_overwrite(tmp_path, monkeypatch):
    monkeypatch.setattr(collector, "RAW", tmp_path / "raw")

    class Client:
        def __init__(self):
            self.count = 0
            self.calls = []

        def get(self, *args, **kwargs):
            self.count += 1
            self.calls.append((args, kwargs))
            return {"request_id": str(self.count), "status": "OK", "results": [{"value": self.count}]}

    client = Client()
    session = collector.date(2026, 10, 26)
    _, first = collector._fetch(client, "ESZ6", session)
    original = collector.Path(first["raw_path"])
    if not original.is_absolute():
        original = collector.ROOT / original
    original_bytes = original.read_bytes()
    _, second = collector._fetch(client, "ESZ6", session)
    versioned = collector.Path(second["raw_path"])
    if not versioned.is_absolute():
        versioned = collector.ROOT / versioned

    assert original.read_bytes() == original_bytes
    assert versioned != original
    assert versioned.exists()
    assert first["request_path"] == "/futures/v1/aggs/ESZ6"
    assert first["request_params"] == {
        "resolution": "1min", "window_start.gte": "2026-10-26",
        "window_start.lt": "2026-10-27", "limit": 50000, "sort": "window_start.asc",
    }
    assert "apiKey" not in first["request_params"]
    assert first["response_status"] == "OK"
    assert first["raw_result_count"] == 1
    assert first["next_url_present"] is False


def test_cli_returns_nonzero_when_collection_has_unresolved_issues(monkeypatch):
    monkeypatch.setattr(collector, "daily_collect", lambda _date=None: {"unresolved_issues": ["provider_failure"]})
    monkeypatch.setattr(collector.argparse.ArgumentParser, "parse_args", lambda _self: type("Args", (), {"date": None})())
    with pytest.raises(SystemExit) as exc:
        collector.main()
    assert exc.value.code == 2
