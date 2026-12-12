"""Arca's local MCP server. Stdio only: no network listener, no shell, no paths.

Stdout carries the protocol, so tool code runs with stdout sent to stderr.
"""
from __future__ import annotations

import contextlib
import logging
import os
import sys
from pathlib import Path
from typing import Annotated, Any, Literal

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
os.chdir(ROOT)
os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

from mcp.server import MCPServer  # noqa: E402
from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402
from mcp.types import ToolAnnotations  # noqa: E402
from pydantic import Field  # noqa: E402

from src.arca_mcp import research_operator, tools  # noqa: E402
from src.utils.log_sanitize import mask_secrets  # noqa: E402

logging.basicConfig(stream=sys.stderr, level=logging.WARNING)

Market = Literal["MNQ", "MES", "M2K", "NQ", "ES"]
RunnableMarket = Literal["MNQ", "MES", "M2K"]
Family = Literal["OR_RETEST", "TREND_PULLBACK", "STRUCTURE_RECLAIM"]
RunRef = Annotated[str, Field(description="'<study>/<preset id>' for mnq_htf_v2, mes_htf_v2, mes_htf_v1 or modifications_v1, or 'mcp/<job id>'. Paths are refused.", max_length=140)]
JobId = Annotated[str, Field(description="The 24-character job_id from arca_register_experiment.", pattern="^[0-9a-f]{24}$")]
Offset = Annotated[int, Field(description="Rows to skip.", ge=0)]
Limit = Annotated[int, Field(description="Rows to return, up to 200.", ge=1, le=200)]
ISODate = Annotated[str | None, Field(description="YYYY-MM-DD inside the admitted development window. Reserved and sealed dates are refused. Omit for the full window.")]

READ = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)
WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False)

server = MCPServer(
    "arca", version="1.0.0",
    instructions=("Arca's quantitative research record and development backtester. Development data only, already studied, so every result is exploratory and simulated. "
                  "No tool can trade, reach TradingView, read arbitrary files or run commands. Check arca_get_research_history before registering, because repeats are refused and every new trial counts. "
                  "Register and run only after the owner has approved that trial."))


def call(function, *args, **kwargs) -> dict[str, Any]:
    """Run a tool with stdout protected, reporting errors with a stable code and no secrets."""
    try:
        with contextlib.redirect_stdout(sys.stderr):
            return function(*args, **kwargs)
    except tools.ArcaToolError as exc:
        raise ToolError(mask_secrets(str(exc))) from exc
    except Exception as exc:
        logging.exception("Tool failed")
        raise ToolError(mask_secrets(f"INTERNAL_ERROR: {type(exc).__name__}. See the server log.")) from exc


@server.tool(annotations=READ)
def arca_status() -> dict[str, Any]:
    """Server scope, registry integrity, study verification, active job and today's trial budget."""
    return call(tools.arca_status)


@server.tool(annotations=READ)
def arca_list_markets() -> dict[str, Any]:
    """Markets with tick, point value, fees and whether backtests are enabled, plus the permitted rule choices."""
    return call(tools.arca_list_markets)


@server.tool(annotations=READ)
def arca_list_admitted_datasets() -> dict[str, Any]:
    """Admitted development datasets, hash-checked, with coverage. Also lists the reserved windows that are never served."""
    return call(tools.arca_list_admitted_datasets)


@server.tool(annotations=READ)
def arca_list_strategies(market: Market | None = None, offset: Offset = 0, limit: Limit = 50) -> dict[str, Any]:
    """Registered strategies from the experiment registry, with counts and latest status."""
    return call(tools.arca_list_strategies, market, offset, limit)


@server.tool(annotations=READ)
def arca_get_strategy(strategy_id: Annotated[str, Field(description="A registered id, or a library id such as MNQ-C1.", max_length=160)]) -> dict[str, Any]:
    """One strategy's rules, configuration, hypothesis and registry events, or its library summary."""
    return call(tools.arca_get_strategy, strategy_id)


@server.tool(annotations=READ)
def arca_get_experiment(experiment_id: Annotated[str, Field(description="64-character experiment id from the registry.", pattern="^[0-9a-f]{64}$")]) -> dict[str, Any]:
    """All registry events for one experiment. Outcomes outside development partitions are withheld."""
    return call(tools.arca_get_experiment, experiment_id)


@server.tool(annotations=READ)
def arca_get_research_history(market: Market | None = None, event_type: Literal["experiment_registration", "experiment_outcome", "experiment_disposition", "experiment_gate_status", "experiment_outcome_correction"] | None = None,
                              strategy_prefix: Annotated[str | None, Field(description="Only ids starting with this text.", max_length=160)] = None, offset: Offset = 0, limit: Limit = 50) -> dict[str, Any]:
    """Registry events, newest first. Use before proposing a trial, so nothing is repeated."""
    return call(tools.arca_get_research_history, market, event_type, strategy_prefix, offset, limit)


@server.tool(annotations=READ)
def arca_get_research_report(report: Literal["mnq_htf_v2", "mes_htf_v2", "mes_htf_v1", "modifications_v1", "trade_first_library", "arca_v1_release", "technical_audit"], offset: Offset = 0) -> dict[str, Any]:
    """Text of one saved research report, 20,000 characters at a time."""
    return call(tools.arca_get_research_report, report, offset)


@server.tool(annotations=READ)
def arca_get_trade_ledger(run_ref: Annotated[str, Field(description="A run reference as in the other tools, or 'library/<id>' such as library/MNQ-C1.", max_length=140)], offset: Offset = 0, limit: Limit = 50) -> dict[str, Any]:
    """Simulated trades of one verified run. Altered or unverified evidence is refused."""
    return call(tools.arca_get_trade_ledger, run_ref, offset, limit)


@server.tool(annotations=READ)
def arca_get_risk_report(run_ref: RunRef) -> dict[str, Any]:
    """Replay a verified run through Arca's funded-account model at base and 3-tick costs."""
    return call(tools.arca_get_risk_report, run_ref)


@server.tool(annotations=READ)
def arca_verify_evidence(run_ref: RunRef) -> dict[str, Any]:
    """Recheck a saved run's checksums, fill arithmetic, risk replay and registry link."""
    return call(tools.arca_verify_evidence, run_ref)


@server.tool(annotations=READ)
def arca_run_cost_sensitivity(run_ref: RunRef) -> dict[str, Any]:
    """Reprice a run's saved fills at 0 to 3 extra ticks per side. Runs no backtest and adds no trial."""
    return call(tools.arca_run_cost_sensitivity, run_ref)


@server.tool(annotations=READ)
def arca_compare_results(run_ref_a: RunRef, run_ref_b: RunRef) -> dict[str, Any]:
    """Compare two verified runs on the same market and sessions, with paired daily P&L and attribution. Adds no trial."""
    return call(tools.arca_compare_results, run_ref_a, run_ref_b)


@server.tool(annotations=WRITE)
def arca_register_experiment(market: RunnableMarket, family: Family, timeframe_minutes: Annotated[Literal[5, 15], Field(description="Entry timeframe. 1-hour trend and 15-minute structure always apply.")], exit_rule: Literal["2R", "3R"], entry: Literal["IOC", "RESTING"],
                             hypothesis: Annotated[str, Field(description="What this trial tests and why, written before results.", min_length=10, max_length=500)], approved: Annotated[bool, Field(description="True only after the owner approved this trial.")],
                             date_from: ISODate = None, date_to: ISODate = None) -> dict[str, Any]:
    """Register one development trial before any data opens. Duplicates, reserved dates and more than 12 new trials a day are refused."""
    return call(tools.arca_register_experiment, market, family, timeframe_minutes, exit_rule, entry, hypothesis, approved, date_from, date_to)


@server.tool(annotations=WRITE)
def arca_run_development_backtest(job_id: JobId, approved: Annotated[bool, Field(description="True only after the owner approved this run.")], max_seconds: Annotated[int, Field(description="Time limit, 30 to 600 seconds.", ge=30, le=600)] = 300) -> dict[str, Any]:
    """Start a registered trial in the background on admitted data. One job at a time, and a completed plan cannot repeat. No orders are possible."""
    return call(tools.arca_run_development_backtest, job_id, approved, max_seconds)


@server.tool(annotations=READ)
def arca_get_job_status(job_id: JobId) -> dict[str, Any]:
    """State of a job and, once complete and verified, its net result."""
    return call(tools.arca_get_job_status, job_id)


@server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=False))
def arca_cancel_research_job(job_id: JobId) -> dict[str, Any]:
    """Stop a running MCP job. Its registered trial stays counted."""
    return call(tools.arca_cancel_research_job, job_id)


@server.tool(annotations=WRITE)
def arca_operator_start(market: RunnableMarket, family: Family, timeframe_minutes: Annotated[Literal[5, 15], Field(description="Entry timeframe. 1-hour trend and 15-minute structure always apply.")], exit_rule: Literal["2R", "3R"], entry: Literal["IOC", "RESTING"],
                        hypothesis: Annotated[str, Field(description="What this trial tests and why, written before results.", min_length=10, max_length=500)], approved: Annotated[bool, Field(description="True only after the owner approved this trial.")],
                        date_from: ISODate = None, date_to: ISODate = None, max_seconds: Annotated[int, Field(description="Time limit, 30 to 600 seconds.", ge=30, le=600)] = 300) -> dict[str, Any]:
    """Run the whole workflow's first half: check the engine and data records, register the trial, start the worker. A failed check registers nothing."""
    return call(research_operator.arca_operator_start, market, family, timeframe_minutes, exit_rule, entry, hypothesis, approved, date_from, date_to, max_seconds)


@server.tool(annotations=READ)
def arca_operator_inspect(job_id: JobId) -> dict[str, Any]:
    """Workflow steps, job state, bar coverage and, for a failed job, the failure with a masked log tail. Stop a job with arca_cancel_research_job."""
    return call(research_operator.arca_operator_inspect, job_id)


@server.tool(annotations=WRITE)
def arca_operator_evaluate(job_id: JobId) -> dict[str, Any]:
    """After completion: recheck the evidence, apply the decision rule, write the report and record the conclusion in the registry. Safe to repeat. Runs no backtest and adds no trial."""
    return call(research_operator.arca_operator_evaluate, job_id)


def main() -> None:
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
