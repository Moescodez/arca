"""Arca's MCP server must stay bounded, development-only and honest about refusals."""
import asyncio
import json
from pathlib import Path

import pytest
from mcp import Client

from src.arca_mcp import server, tools
from src.research import experiment_registry as registry

ROOT = Path(__file__).parents[1]
SPEC = ROOT / "reports/futures/trade_first/mnq_htf_discovery/v1/STRATEGY_SPECIFICATIONS.md"
needs_data = pytest.mark.skipif(not SPEC.exists(), reason="Admitted development evidence is not on this machine")
NEW = dict(market="MNQ", family="TREND_PULLBACK", timeframe_minutes=15, exit_rule="3R", entry="RESTING", hypothesis="A test hypothesis written before results.", approved=True)


def code_of(call, *args, **kwargs):
    with pytest.raises(tools.ArcaToolError) as refused:
        call(*args, **kwargs)
    return refused.value.code


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(registry, "PATH", tmp_path / "registry.jsonl")
    monkeypatch.setattr(tools, "MCP_FOLDER", tmp_path / "reports/futures/claude_research/mcp_v1")
    monkeypatch.setattr(tools, "ROOT", tmp_path)
    return tmp_path


def listed_tools():
    async def fetch():
        async with Client(server.server) as client:
            return (await client.list_tools()).tools
    return asyncio.run(fetch())


def test_every_tool_is_named_described_and_nothing_dangerous_is_exposed():
    found = listed_tools()
    assert len(found) == 20
    for tool in found:
        assert tool.name.startswith("arca_") and tool.description
        assert not any(word in tool.name for word in ("shell", "exec", "sql", "file", "order", "broker", "credential", "tradingview"))
        assert not any(word in tool.input_schema.get("properties", {}) for word in ("path", "command", "query", "sql", "url", "file"))


def test_only_write_tools_are_marked_as_writing():
    writers = {t.name for t in listed_tools() if not t.annotations.read_only_hint}
    assert writers == {"arca_register_experiment", "arca_run_development_backtest", "arca_cancel_research_job", "arca_operator_start", "arca_operator_evaluate"}


def test_schema_limits_markets_and_timeframes():
    schema = next(t for t in listed_tools() if t.name == "arca_register_experiment").input_schema
    text = json.dumps(schema)
    assert all(market in text for market in ("MNQ", "MES", "M2K")) and "CL" not in schema["properties"]["market"].get("enum", [])
    assert schema["properties"]["timeframe_minutes"]["enum"] == [5, 15]


def test_tool_errors_reach_the_client_with_their_code():
    async def call():
        async with Client(server.server) as client:
            return await client.call_tool("arca_get_trade_ledger", {"run_ref": "../../.env"})
    result = asyncio.run(call())
    assert result.is_error and "INVALID_RUN_REF" in result.content[0].text


@pytest.mark.parametrize("reference", ["../../.env", "/etc/passwd", "mnq_htf_v2/../../../.env", "mnq_htf_v2/TF-A/../../x", "unknown_study/TF-A", "mcp/../secret", "mcp/xyz", "", "mnq_htf_v2/TF-A\n"])
def test_run_references_never_become_paths(reference):
    assert code_of(tools._parse_run_ref, reference) in ("INVALID_RUN_REF", "NOT_FOUND")


def test_only_listed_reports_can_be_read():
    assert code_of(tools.arca_get_research_report, "../../.env") == "INVALID_INPUT"
    assert code_of(tools.arca_get_research_report, "logs/automation.log") == "INVALID_INPUT"


def test_page_limits_are_enforced():
    assert code_of(tools.arca_list_strategies, None, 0, 500) == "INVALID_INPUT"
    assert code_of(tools.arca_list_strategies, None, -1, 5) == "INVALID_INPUT"


def test_only_development_partitions_show_outcomes():
    row = {"event_type": "experiment_outcome", "experiment_id": "x", "outcome": {"net_profit": 5.0, "secret_detail": "kept out"}}
    shown = tools._event_view(row, {"x": "development_only_2025"})
    assert shown["outcome"] == {"net_profit": 5.0}
    hidden = tools._event_view(row, {"x": "development+validation; holdout sealed"})
    assert "outcome" not in hidden and "outcome_withheld" in hidden


@needs_data
@pytest.mark.parametrize("changes,code", [
    ({"approved": False}, "APPROVAL_REQUIRED"), ({"market": "CL"}, "INVALID_INPUT"), ({"market": "NQ"}, "INVALID_INPUT"), ({"timeframe_minutes": 1}, "INVALID_INPUT"), ({"family": "ANYTHING"}, "INVALID_INPUT"),
    ({"exit_rule": "TRAIL"}, "INVALID_INPUT"), ({"hypothesis": "short"}, "INVALID_INPUT"), ({"date_from": "2023-12-01", "date_to": "2024-02-01"}, "RESERVED_DATA"), ({"market": "M2K", "date_from": "2026-07-01", "date_to": "2026-10-23"}, "RESERVED_DATA"),
    ({"date_from": "2026-01-05", "date_to": "2026-03-01"}, "RESERVED_DATA"), ({"date_from": "2025-02-31"}, "INVALID_DATE"), ({"date_from": "May 1"}, "INVALID_DATE"), ({"date_from": "2025-09-01", "date_to": "2025-08-01"}, "INVALID_DATE"), ({"date_from": "2025-05-01", "date_to": "2025-05-05"}, "WINDOW_TOO_SHORT"),
])
def test_register_refuses_bad_requests_and_writes_nothing(isolated, changes, code):
    assert code_of(tools.arca_register_experiment, **{**NEW, **changes}) == code
    assert registry.read_registry() == []
    assert not tools.MCP_FOLDER.exists()


def test_a_window_spanning_a_reserved_period_is_refused(monkeypatch):
    info = {"evaluation_sessions": ["2022-01-03", "2027-01-04"]}
    monkeypatch.setattr(tools, "_load_binding", lambda market: info)
    assert code_of(tools._validated_window, "M2K", "2026-06-01", "2026-11-01") == "RESERVED_DATA"
    assert code_of(tools._validated_window, "MNQ", "2023-01-01", "2023-02-01") == "RESERVED_DATA"


def registration(market="MNQ", config=None, strategy="TF-X-v2"):
    return {"event_type": "experiment_registration", "instrument": market, "strategy_id": strategy, "parameters": {"config": config or {}}}


def test_prior_studies_count_as_duplicates_by_rules_not_by_name():
    rows = [registration(config={"family": "OR_RETEST", "tf": 5, "exit": "2R"}), registration(config={"family": "TREND_PULLBACK", "tf": 15, "exit": "2R", "modification": "M1_RESTING_LIMIT"}, strategy="TF-Y-m1"),
            registration(config={"family": "TREND_PULLBACK", "tf": 5, "exit": "2R", "modification": "M2_TRAIL_EXIT"}, strategy="TF-Z-m1"), registration(config={"family": "STRUCTURE_RECLAIM", "tf": 5, "exit": "2R"}, strategy="TF-OLD-v1")]
    assert tools._prior_equivalent(rows, "MNQ", "OR_RETEST", 5, "2R", "IOC") == "TF-X-v2"
    assert tools._prior_equivalent(rows, "MNQ", "TREND_PULLBACK", 15, "2R", "RESTING") == "TF-Y-m1"
    assert tools._prior_equivalent(rows, "MES", "OR_RETEST", 5, "2R", "IOC") is None
    assert tools._prior_equivalent(rows, "MNQ", "OR_RETEST", 5, "2R", "RESTING") is None
    assert tools._prior_equivalent(rows, "MNQ", "TREND_PULLBACK", 5, "2R", "IOC") is None
    assert tools._prior_equivalent(rows, "MNQ", "STRUCTURE_RECLAIM", 5, "2R", "IOC") is None


def test_daily_trial_budget_counts_only_mcp_registrations_for_that_day():
    rows = [{"event_type": "experiment_registration", "source": "reports/futures/claude_research/mcp_v1/a", "recorded_at": "2026-11-02T01:00:00+00:00"},
            {"event_type": "experiment_registration", "source": "reports/futures/claude_research/mcp_v1/b", "recorded_at": "2026-11-01T01:00:00+00:00"},
            {"event_type": "experiment_registration", "source": "arca_controller", "recorded_at": "2026-11-02T01:00:00+00:00"}]
    assert tools._trials_on(rows, "2026-11-02") == 1


def test_unknown_job_ids_are_refused():
    assert code_of(tools.arca_get_job_status, "../../x") == "INVALID_INPUT"
    assert code_of(tools.arca_get_job_status, "0" * 24) == "NOT_FOUND"
    assert code_of(tools.arca_cancel_research_job, "not-a-job") == "INVALID_INPUT"


def test_altered_evidence_is_refused(tmp_path, monkeypatch):
    folder = tmp_path / "abc"
    folder.mkdir()
    (folder / "job.json").write_text("{}")
    for name in ("base.json", "stress_3_tick.json", "card.json"):
        (folder / name).write_text("{}")
    (folder / "verification.json").write_text(json.dumps({"verification": "PASSED"}))
    (folder / "CHECKSUMS.json").write_text(json.dumps({name: tools._sha(folder / name) for name in ("base.json", "stress_3_tick.json", "card.json")}))
    monkeypatch.setattr(tools, "_parse_run_ref", lambda ref: (folder, "abc", None))
    (folder / "base.json").write_text('{"edited": true}')
    assert code_of(tools._load_run, "mcp/abc") == "EVIDENCE_INTEGRITY_FAILED"
    (folder / "verification.json").write_text(json.dumps({"verification": "FAILED"}))
    assert code_of(tools._load_run, "mcp/abc") == "NOT_VERIFIED"


def test_stdout_is_protected_while_a_tool_runs(capsys):
    server.call(lambda: print("noise") or {"ok": True})
    captured = capsys.readouterr()
    assert captured.out == "" and "noise" in captured.err


def test_unexpected_errors_do_not_leak_details():
    def fails():
        raise RuntimeError("apiKey=abcdefghijklmnopqrstuvwxyz123456")
    with pytest.raises(server.ToolError) as raised:
        server.call(fails)
    assert "abcdefghijkl" not in str(raised.value) and "INTERNAL_ERROR" in str(raised.value)
