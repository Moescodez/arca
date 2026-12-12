"""CLI adapter for the offline, human-operated paper research runtime."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Sequence

from src.research import paper_runtime
from src.research.paper_status import build_paper_status


def _path(value: str) -> Path:
    return Path(value).expanduser()


def _strict_bool(value: str) -> bool:
    normalized = str(value).strip().lower()
    if normalized in {"true", "yes", "1"}:
        return True
    if normalized in {"false", "no", "0"}:
        return False
    raise argparse.ArgumentTypeError("expected true or false")


def _event(parser: argparse.ArgumentParser, *, trade: bool = False) -> None:
    parser.add_argument("--manifest", required=True, type=_path)
    parser.add_argument("--event-id", required=True)
    if trade:
        parser.add_argument("--trade-id", required=True)
    parser.add_argument("--observed-at", required=True)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python main.py paper-research",
        description=(
            "Record human-manual paper research locally. This command has no "
            "network, credential, execution, or account authority."
        ),
    )
    commands = parser.add_subparsers(dest="subcommand", required=True)

    audit = commands.add_parser("audit", help="Audit every local paper ledger")
    audit.add_argument("--paper-root", type=_path, default=paper_runtime.PAPER_ROOT)

    status = commands.add_parser("status", help="Read one manifest or ticker status")
    target = status.add_mutually_exclusive_group(required=True)
    target.add_argument("--manifest", type=_path)
    target.add_argument("--ticker")
    status.add_argument("--paper-root", type=_path, default=paper_runtime.PAPER_ROOT)

    register = commands.add_parser(
        "register", help="Bind an exact completed shadow chain to a new paper ledger"
    )
    register.add_argument("--shadow-manifest", required=True, type=_path)
    register.add_argument("--shadow-ledger", type=_path)
    register.add_argument("--operator-id", required=True)
    register.add_argument("--reason", required=True)
    register.add_argument("--paper-root", type=_path, default=paper_runtime.PAPER_ROOT)
    register.add_argument(
        "--policy", type=_path, default=paper_runtime.DEFAULT_POLICY_PATH
    )

    prepare = commands.add_parser("prepare", help="Append a frozen research decision")
    _event(prepare, trade=True)
    prepare.add_argument("--session-date", required=True)
    prepare.add_argument("--direction", choices=("long", "short"), required=True)
    prepare.add_argument("--regime", required=True)
    prepare.add_argument("--thesis", required=True)
    prepare.add_argument("--signal-snapshot-sha256", required=True)
    prepare.add_argument("--planned-entry", type=float, required=True)
    prepare.add_argument("--invalidation", type=float, required=True)
    prepare.add_argument("--target", type=float, required=True)
    prepare.add_argument("--max-risk-r", type=float, required=True)

    acknowledge = commands.add_parser(
        "acknowledge", help="Append the human operator decision"
    )
    _event(acknowledge, trade=True)
    acknowledge.add_argument("--operator-id", required=True)
    acknowledge.add_argument("--accepted", type=_strict_bool, required=True)
    acknowledge.add_argument(
        "--agrees-with-research", type=_strict_bool, required=True
    )

    fill = commands.add_parser(
        "import-fill", help="Import facts from a human-operated paper simulator"
    )
    _event(fill, trade=True)
    fill.add_argument("--session-date", required=True)
    fill.add_argument("--direction", choices=("long", "short"), required=True)
    fill.add_argument("--regime", required=True)
    fill.add_argument("--price", type=float, required=True)
    fill.add_argument("--expected-price", type=float, required=True)
    fill.add_argument("--quantity", type=float, required=True)
    fill.add_argument("--multiplier", type=float, default=1.0)
    fill.add_argument("--commission", type=float, default=0.0)
    fill.add_argument("--fees", type=float, default=0.0)
    fill.add_argument("--slippage-bps", type=float, required=True)
    fill.add_argument("--source-record-sha256", required=True)

    mark = commands.add_parser("mark", help="Append a paper position mark")
    _event(mark, trade=True)
    mark.add_argument("--session-date", required=True)
    mark.add_argument("--price", type=float, required=True)
    mark.add_argument("--source-record-sha256", required=True)

    exit_parser = commands.add_parser("exit", help="Append a full paper exit")
    _event(exit_parser, trade=True)
    exit_parser.add_argument("--session-date", required=True)
    exit_parser.add_argument("--price", type=float, required=True)
    exit_parser.add_argument("--quantity", type=float, required=True)
    exit_parser.add_argument("--multiplier", type=float, default=1.0)
    exit_parser.add_argument("--commission", type=float, default=0.0)
    exit_parser.add_argument("--fees", type=float, default=0.0)
    exit_parser.add_argument("--realized-r", type=float, required=True)
    exit_parser.add_argument("--exit-reason", required=True)
    exit_parser.add_argument("--source-record-sha256", required=True)

    abstain = commands.add_parser("abstention", help="Record a no-action session")
    _event(abstain)
    abstain.add_argument("--session-date", required=True)
    abstain.add_argument("--reason", required=True)
    abstain.add_argument("--signal-evaluated", type=_strict_bool, default=True)

    outage = commands.add_parser("outage", help="Record an unavailable input session")
    _event(outage)
    outage.add_argument("--session-date", required=True)
    outage.add_argument("--reason", required=True)
    outage.add_argument("--source-name", required=True)

    breach = commands.add_parser("risk-breach", help="Record a paper risk breach")
    _event(breach, trade=True)
    breach.add_argument("--breach-code", required=True)
    breach.add_argument("--limit-value", type=float, required=True)
    breach.add_argument("--observed-value", type=float, required=True)
    breach.add_argument("--action-taken", required=True)

    reconciliation = commands.add_parser(
        "reconciliation-exception", help="Record a paper reconciliation exception"
    )
    _event(reconciliation, trade=True)
    reconciliation.add_argument("--exception-code", required=True)
    reconciliation.add_argument("--expected-value", required=True)
    reconciliation.add_argument("--observed-value", required=True)
    reconciliation.add_argument("--resolution", required=True)

    drill = commands.add_parser("drill", help="Record a paper control drill")
    _event(drill)
    drill.add_argument("--drill-type", required=True)
    drill.add_argument("--passed", type=_strict_bool, required=True)
    drill.add_argument("--notes", required=True)

    review = commands.add_parser("review", help="Record local review evidence")
    _event(review)
    review.add_argument("--review-scope", required=True)
    review.add_argument("--trade-id")
    review.add_argument("--ledger-match", type=_strict_bool, required=True)
    review.add_argument("--independent", type=_strict_bool, required=True)
    review.add_argument("--approved", type=_strict_bool, required=True)
    review.add_argument("--reviewer-id", required=True)
    review.add_argument("--findings", required=True)

    anchor = commands.add_parser(
        "anchor", help="Record an anchor request without self-verifying it"
    )
    _event(anchor)
    anchor.add_argument("--anchor-medium", required=True)
    anchor.add_argument("--anchor-reference-sha256", required=True)
    return parser


def dispatch_paper_research(argv: Sequence[str]) -> dict[str, Any]:
    args = build_parser().parse_args(list(argv))
    values = dict(vars(args))
    command = values.pop("subcommand")

    if command == "audit":
        return paper_runtime.audit_paper_runtime(paper_root=args.paper_root)
    if command == "status":
        if args.manifest is not None:
            return paper_runtime.status_paper_runtime(args.manifest)
        return build_paper_status(args.ticker, paper_root=args.paper_root)
    if command == "register":
        return paper_runtime.register_paper_runtime(
            args.shadow_manifest,
            shadow_ledger_path=args.shadow_ledger,
            operator_id=args.operator_id,
            registration_reason=args.reason,
            paper_root=args.paper_root,
            policy_path=args.policy,
        )

    manifest = args.manifest
    values.pop("paper_root", None)
    values.pop("manifest", None)
    handlers = {
        "prepare": paper_runtime.prepare_research_decision,
        "acknowledge": paper_runtime.acknowledge_operator,
        "import-fill": paper_runtime.import_paper_fill,
        "mark": paper_runtime.record_mark,
        "exit": paper_runtime.record_exit,
        "abstention": paper_runtime.record_abstention,
        "outage": paper_runtime.record_outage,
        "risk-breach": paper_runtime.record_risk_breach,
        "reconciliation-exception": paper_runtime.record_reconciliation_exception,
        "drill": paper_runtime.record_drill,
        "review": paper_runtime.record_review,
        "anchor": paper_runtime.record_anchor,
    }
    return handlers[command](manifest, **values)


def run_paper_research_cli(argv: Sequence[str]) -> dict[str, Any]:
    result = dispatch_paper_research(argv)
    print(json.dumps(result, indent=2, default=str, allow_nan=False))
    return result


__all__ = ["build_parser", "dispatch_paper_research", "run_paper_research_cli"]
