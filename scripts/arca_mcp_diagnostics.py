#!/usr/bin/env python3
"""Test Arca's MCP server over real stdio, as a client would. Adds no trial and writes no result.

Checks the handshake, tool schemas, read tools and refusals, then saves the evidence.

    .venv/bin/python scripts/arca_mcp_diagnostics.py
"""
from __future__ import annotations

import asyncio
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from mcp import Client, StdioServerParameters

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "reports/futures/claude_research/mcp_v1/diagnostics"
SAMPLE_RUN = "mnq_htf_v2/TF-CLAUDE-HTF-MNQ-TREND_PULLBACK-15-2R-v2"
OTHER_RUN = "modifications_v1/TF-CLAUDE-HTF-MNQ-TREND_PULLBACK-15-M1_RESTING_LIMIT-m1"
READS = [("arca_status", {}), ("arca_list_markets", {}), ("arca_list_admitted_datasets", {}), ("arca_list_strategies", {"market": "MNQ", "limit": 3}), ("arca_get_strategy", {"strategy_id": "MNQ-C1"}),
         ("arca_get_strategy", {"strategy_id": "TF-CLAUDE-HTF-MNQ-TREND_PULLBACK-15-2R-v2"}), ("arca_get_research_history", {"market": "MNQ", "limit": 2}), ("arca_get_research_report", {"report": "modifications_v1"}),
         ("arca_get_trade_ledger", {"run_ref": SAMPLE_RUN, "limit": 2}), ("arca_get_trade_ledger", {"run_ref": "library/MNQ-C1", "limit": 1}), ("arca_get_risk_report", {"run_ref": SAMPLE_RUN}),
         ("arca_verify_evidence", {"run_ref": SAMPLE_RUN}), ("arca_run_cost_sensitivity", {"run_ref": SAMPLE_RUN}), ("arca_compare_results", {"run_ref_a": SAMPLE_RUN, "run_ref_b": OTHER_RUN})]
NEW = {"market": "MNQ", "family": "TREND_PULLBACK", "timeframe_minutes": 15, "exit_rule": "3R", "entry": "RESTING", "hypothesis": "Diagnostics only: this request must be refused.", "approved": True}
REFUSALS = [("path traversal", "arca_get_trade_ledger", {"run_ref": "../../../.env"}, "INVALID_RUN_REF"), ("absolute path", "arca_verify_evidence", {"run_ref": "/etc/passwd"}, "INVALID_RUN_REF"),
            ("sealed holdout dates", "arca_register_experiment", {**NEW, "market": "M2K", "date_from": "2026-07-01", "date_to": "2026-10-23"}, "RESERVED_DATA"),
            ("reserved C1 dates", "arca_register_experiment", {**NEW, "date_from": "2023-11-01", "date_to": "2024-10-31"}, "RESERVED_DATA"),
            ("after development window", "arca_register_experiment", {**NEW, "date_from": "2026-01-05", "date_to": "2026-03-01"}, "RESERVED_DATA"),   # sealed index validation (2026-11-18)
            ("impossible date", "arca_register_experiment", {**NEW, "date_from": "2025-02-31"}, "INVALID_DATE"), ("no approval", "arca_register_experiment", {**NEW, "approved": False}, "APPROVAL_REQUIRED"),
            ("unlisted market", "arca_register_experiment", {**NEW, "market": "CL"}, ""), ("unlisted timeframe", "arca_register_experiment", {**NEW, "timeframe_minutes": 1}, ""),
            ("completed experiment", "arca_register_experiment", {**NEW, "exit_rule": "2R"}, "DUPLICATE_EXPERIMENT"), ("unknown job", "arca_get_job_status", {"job_id": "0" * 24}, "NOT_FOUND"),
            ("unknown tool", "arca_run_shell", {"command": "ls"}, "")]
FORBIDDEN_WORDS = ("shell", "exec", "sql", "file", "order", "broker", "credential", "secret", "tradingview")


def payload(result):
    if getattr(result, "structured_content", None) is not None:
        return result.structured_content
    text = " ".join(getattr(item, "text", "") for item in result.content)
    try:
        return json.loads(text)
    except ValueError:
        return {"text": text}


async def diagnose():
    python = str(ROOT / ".venv/bin/python")
    params = StdioServerParameters(command=python, args=[str(ROOT / "scripts/arca_mcp_server.py")], env={"PATH": "/usr/bin:/bin"})
    report = {"at": datetime.now(timezone.utc).isoformat(), "command": [python, str(ROOT / "scripts/arca_mcp_server.py")], "transport": "stdio", "api_key_in_environment": False}
    async with Client(params, read_timeout_seconds=120) as client:
        report["protocol_version"] = str(client.protocol_version)
        listed = await client.list_tools()
        schemas = {tool.name: tool for tool in listed.tools}
        report["tools"] = [{"name": t.name, "described": bool(t.description), "parameters": sorted(t.input_schema.get("properties", {})), "read_only": bool(t.annotations and t.annotations.read_only_hint)} for t in listed.tools]
        report["all_tools_described"] = all(t["described"] for t in report["tools"])
        report["forbidden_tool_names"] = [t for t in schemas if any(word in t for word in FORBIDDEN_WORDS)]
        report["reads"], report["refusals"] = [], []
        for name, arguments in READS:
            result = await client.call_tool(name, arguments)
            data = payload(result)
            report["reads"].append({"tool": name, "arguments": arguments, "ok": not result.is_error, "size_bytes": len(json.dumps(data, default=str)), "error": data.get("text") if result.is_error else None})
        for label, name, arguments, code in REFUSALS:
            try:
                result = await client.call_tool(name, arguments)
                message = " ".join(getattr(item, "text", "") for item in result.content)
                refused = result.is_error and (not code or message.startswith(code) or code in message)
            except Exception as exc:
                message, refused = str(exc), True
            report["refusals"].append({"case": label, "tool": name, "expected_code": code or "schema or protocol rejection", "refused": bool(refused), "message": message[:220]})
    report["result"] = "PASSED" if report["all_tools_described"] and not report["forbidden_tool_names"] and all(r["ok"] for r in report["reads"]) and all(r["refused"] for r in report["refusals"]) else "FAILED"
    return report


def main():
    report = asyncio.run(diagnose())
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f"stdio_{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.json"
    path.write_text(json.dumps(report, indent=2, default=str) + "\n")
    print(f"{'✅' if report['result'] == 'PASSED' else '❌'} {report['result']}: protocol {report['protocol_version']}, {len(report['tools'])} tools, "
          f"{sum(r['ok'] for r in report['reads'])}/{len(report['reads'])} reads, {sum(r['refused'] for r in report['refusals'])}/{len(report['refusals'])} refusals")
    for row in report["reads"]:
        if not row["ok"]:
            print(f"⚠️ {row['tool']}: {row['error']}")
    for row in report["refusals"]:
        if not row["refused"]:
            print(f"⚠️ not refused: {row['case']}: {row['message']}")
    print(f"📄 {path.relative_to(ROOT)}")
    return 0 if report["result"] == "PASSED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
