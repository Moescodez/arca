"""Phase 12B — CLI handlers for gate explain and strategy calibration."""

from __future__ import annotations

import argparse
import json
import sys


def _parse_gate_explain_args(argv=None):
    p = argparse.ArgumentParser(prog="gate-explain", add_help=False)
    p.add_argument("--ticker")
    p.add_argument("--tickers", nargs="+")
    p.add_argument("--watchlist")
    p.add_argument("--profile", default="strict")
    p.add_argument("--save-report", action="store_true")
    return p.parse_args(argv)


def _parse_calibration_args(argv=None):
    p = argparse.ArgumentParser(prog="strategy-calibration", add_help=False)
    p.add_argument("--ticker")
    p.add_argument("--tickers", nargs="+")
    p.add_argument("--watchlist")
    p.add_argument("--profile")
    p.add_argument("--save-report", action="store_true")
    return p.parse_args(argv)


def run_gate_explain_cmd(argv=None):
    args = _parse_gate_explain_args(argv)
    from src.research.gate_explain import run_gate_explain

    payload = run_gate_explain(
        ticker=args.ticker,
        tickers=args.tickers,
        watchlist=args.watchlist,
        profile=args.profile,
        save_report=args.save_report,
    )
    print(json.dumps(payload, indent=2, default=str))
    if payload.get("report_paths"):
        print(f"\n📄 Report: {payload['report_paths'].get('markdown')}", file=sys.stderr)


def run_strategy_calibration_cmd(argv=None):
    args = _parse_calibration_args(argv)
    from src.research.strategy_calibration import run_strategy_calibration

    payload = run_strategy_calibration(
        ticker=args.ticker,
        tickers=args.tickers,
        watchlist=args.watchlist,
        profile=args.profile,
        save_report=args.save_report,
    )
    print(json.dumps(payload, indent=2, default=str))
    if payload.get("report_paths"):
        print(f"\n📄 Calibration: {payload['report_paths'].get('markdown')}", file=sys.stderr)
    if payload.get("phase12b_report_paths"):
        print(f"📄 Phase 12B final: {payload['phase12b_report_paths'].get('markdown')}", file=sys.stderr)
    if payload.get("bottleneck_verdict"):
        print(f"\n🔍 {payload['bottleneck_verdict']}", file=sys.stderr)


def run_strategy_gate_audit_cmd(argv=None):
    from src.research.strategy_gate_audit import run_strategy_gate_audit

    payload = run_strategy_gate_audit(save_report=True)
    print(json.dumps(payload, indent=2, default=str))
    if payload.get("report_paths"):
        print(f"\n📄 Audit: {payload['report_paths'].get('markdown')}", file=sys.stderr)
