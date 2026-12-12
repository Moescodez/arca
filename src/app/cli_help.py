"""
Professional CLI help — categorized commands with examples.
"""

from __future__ import annotations

from typing import List, Tuple

CommandEntry = Tuple[str, str, str]

CATEGORIES: List[Tuple[str, List[CommandEntry]]] = [
    (
        "Daily use",
        [
            ("about", "ThesisIQ product summary and key commands", "python3 main.py about"),
            ("doctor", "Local environment, deps, API key status", "python3 main.py doctor"),
            ("system-check --quick", "Fast health check", "python3 main.py system-check --quick"),
            ("backtest-replay", "Offline replay of sealed backtest input", "python3 main.py backtest-replay --ticker QQQ"),
            ("reliability-audit", "Verify sealed evidence and report all unmet reliability gates", "python3 main.py reliability-audit --ticker QQQ [--as-of 2026-10-20] [--full]"),
            ("relationship-audit", "Source-bound cross-asset association audit; never causality or a forecast", "python3 main.py relationship-audit --ticker QQQ --candidates NVDA --benchmark SPY --as-of 2026-10-20T21:00:00Z"),
            ("knowledge-pack-validate", "Validate an inert NotebookLM knowledge pack against a separate trusted registry", "python3 main.py knowledge-pack-validate --pack tests/fixtures/knowledge_pack/valid_pack.json --registry tests/fixtures/knowledge_pack/trusted_registry.json --as-of 2026-10-20T21:00:00Z"),
            ("review-handoff", "Build a root-verified NOT_READY packet for an external reviewer", "python3 main.py review-handoff --ticker QQQ --as-of 2026-10-20 [--output reports/review_handoffs/qqq.json]"),
            ("prospective-shadow", "Audit/register/observe causal shadow evidence", "python3 main.py prospective-shadow --register --ticker QQQ --reason 'Broad-market pilot; historical failures remain visible' [--supersedes SHA256 --supersession-reason TEXT] | python3 main.py prospective-shadow --observe"),
            ("paper-research", "Audit or record human-manual paper evidence with zero execution authority", "python3 main.py paper-research audit | python3 main.py paper-research status --ticker QQQ | python3 main.py paper-research register --shadow-manifest PATH --operator-id LOCAL_ID --reason 'Begin a separate causal human-manual paper observation stage'"),
            ("continuous-improvement", "Engine-owned bounded maintenance, evidence and knowledge review", "python3 main.py continuous-improvement --status"),
            ("research-evals", "Offline guardrail contracts and frozen packet replay", "python3 main.py research-evals --tickers AMD"),
            ("capability-watch", "Official AI release changes awaiting evaluation", "python3 main.py capability-watch"),
            ("project-status", "Project snapshot and latest artifact paths", "python3 main.py project-status"),
            ("workflow", "Print daily research command list", "python3 main.py workflow"),
            ("daily", "Safe daily workflow (scan, export, session)", "python3 main.py daily --tickers AMD NVDA PLTR"),
            ("scan-universe", "Scan opportunity universe", "python3 main.py scan-universe custom --tickers AMD NVDA PLTR --fast --no-news"),
            ("export-research-board --latest", "Export Research Board CSV/JSON", "python3 main.py export-research-board --latest"),
            ("research-session --latest", "Research session report", "python3 main.py research-session --latest"),
            ("sync-research-board", "Manual Notion sync (not auto on scan)", "python3 main.py sync-research-board --latest --dry-run --dedupe-ticker --limit 1"),
        ],
    ),
    (
        "Full pipeline",
        [
            ("full-cycle-run", "End-to-end research pipeline (datafill → scan → Top 5)", "python3 main.py full-cycle-run --tickers AMD NVDA PLTR --safe --fast"),
            ("connect-research", "Connect all sources + rebuild desks + board", "python3 main.py connect-research --tickers PLTR AMD NVDA --fast"),
            ("datafill-run", "Unified data enrichment (prices, catalysts, earnings history)", "python3 main.py datafill-run --tickers AMD NVDA PLTR --safe"),
            ("refresh-earnings-history", "Refresh past + future quarterly earnings dates", "python3 main.py refresh-earnings-history --tickers PLTR AMD NVDA"),
            ("system-status-report", "Pipeline health and blocker summary", "python3 main.py system-status-report"),
            ("pr-ready-report", "Pre-release readiness check", "python3 main.py pr-ready-report"),
        ],
    ),
    (
        "Supervisor",
        [
            ("supervisor-status", "ThesisIQ ops supervisor snapshot", "python3 main.py supervisor-status"),
            ("supervisor-daily --safe", "Safe daily ops pass (no auto full-cycle)", "python3 main.py supervisor-daily --safe"),
            ("supervisor-review --latest", "Read latest reports and write review", "python3 main.py supervisor-review --latest"),
            ("supervisor-plan", "Prioritized do-now / do-next / later plan", "python3 main.py supervisor-plan"),
            ("ai-upgrade-scout", "AI upgrade scout (Watch/Research default)", "python3 main.py ai-upgrade-scout"),
            ("ship-mode-status", "Timely completion / PR readiness lens", "python3 main.py ship-mode-status"),
        ],
    ),
    (
        "Chart watch",
        [
            ("chart-watch", "Multi-timeframe local chart monitoring", "python3 main.py chart-watch --tickers PLTR AMD NVDA META TSLA --timeframes 45m 1D --safe"),
            ("chart-events", "Recent chart events for a ticker", "python3 main.py chart-events --ticker PLTR"),
            ("chart-patterns", "Pattern candidates by timeframe", "python3 main.py chart-patterns --ticker PLTR --timeframe 45m"),
            ("chart-indicators", "Indicator snapshot by timeframe", "python3 main.py chart-indicators --ticker PLTR --timeframe 45m"),
            ("chart-watch-loop", "Safe polling chart watch loop", "python3 main.py chart-watch-loop --tickers PLTR AMD --timeframes 45m 1D --interval 300 --safe"),
        ],
    ),
    (
        "Earnings research",
        [
            ("earnings-timing", "Next earnings date + thesis window for trade timing", "python3 main.py earnings-timing --ticker PLTR"),
            ("earnings-runup-study", "Historical pre/post earnings behavior (RUNUP1)", "python3 main.py earnings-runup-study --ticker PLTR --benchmark QQQ"),
            ("earnings-runup-conditions", "Conditional earnings edge study (RUNUP2)", "python3 main.py earnings-runup-conditions --ticker PLTR"),
            ("earnings-intelligence-run", "Automated Quartr-shaped catalyst docs", "python3 main.py earnings-intelligence-run --tickers PLTR AMD --rebuild-desks"),
        ],
    ),
    (
        "Research",
        [
            ("deep-dive TICKER", "One-ticker research report", "python3 main.py deep-dive PLTR"),
            ("compare-universes U1 U2", "Compare two universes", "python3 main.py compare-universes custom pltr_drivers"),
            ("pltr-context", "PLTR vs driver universe context", "python3 main.py pltr-context"),
            ("what-changed", "Session-to-session diff", "python3 main.py what-changed"),
            ("dashboard-data --latest", "Dashboard-ready JSON", "python3 main.py dashboard-data --latest"),
        ],
    ),
    (
        "Validation",
        [
            ("cache-ohlcv", "Cache historical OHLCV for reproducible backtests", "python3 main.py cache-ohlcv --tickers AMD NVDA PLTR --period 2y"),
            ("data-status", "OHLCV cache and data source status", "python3 main.py data-status"),
            ("data-sources", "Data source registry and API key status", "python3 main.py data-sources"),
            ("document-status", "Filing and manual document availability", "python3 main.py document-status --tickers AMD NVDA PLTR"),
            ("data-intelligence-report", "Multi-source data quality report", "python3 main.py data-intelligence-report"),
            ("clear-data-cache", "Remove stale OHLCV cache files", "python3 main.py clear-data-cache --older-than 30d"),
            ("backtest-research-board", "Research Board historical backtest", "python3 main.py backtest-research-board --tickers AMD NVDA PLTR --period 1y --fast --no-news"),
            ("walk-forward-validate", "Walk-forward validation", "python3 main.py walk-forward-validate --tickers AMD NVDA PLTR --period 1y --fast"),
            ("strategy-attribution --latest-backtest", "Desk contribution analysis", "python3 main.py strategy-attribution --latest-backtest"),
            ("failure-analysis --latest-backtest", "Failure cause analysis", "python3 main.py failure-analysis --latest-backtest"),
            ("edge-discovery --latest-backtest", "Combination edge discovery", "python3 main.py edge-discovery --latest-backtest"),
            ("improve-research-rules --latest-backtest", "Rule suggestions (human approval)", "python3 main.py improve-research-rules --latest-backtest"),
            ("validation-summary", "Summarize latest validation reports", "python3 main.py validation-summary"),
            ("validation-lab-report", "Full validation lab report", "python3 main.py validation-lab-report"),
            ("cost-model-report --latest-backtest", "Transaction cost / slippage on latest backtest", "python3 main.py cost-model-report --latest-backtest"),
            ("pit-fundamentals-status", "Point-in-time fundamentals disclosure", "python3 main.py pit-fundamentals-status --tickers AMD NVDA PLTR"),
            ("options-realism --ticker PLTR", "Options chain realism checklist", "python3 main.py options-realism --ticker PLTR"),
            ("portfolio-sim --equal-weight", "Portfolio risk simulation", "python3 main.py portfolio-sim --tickers AMD NVDA PLTR --equal-weight"),
            ("regime-diagnostics --latest-backtest", "Regime-aware rule diagnostics", "python3 main.py regime-diagnostics --latest-backtest"),
            ("security-audit", "Secrets and token safety audit", "python3 main.py security-audit"),
            ("professional-release-report", "Final professional release artifact", "python3 main.py professional-release-report"),
            ("weekly-brief", "Weekly market research brief", "python3 main.py weekly-brief --sync-notion --dry-run"),
        ],
    ),
    (
        "Decision journal",
        [
            ("review-decision TICKER", "Log manual research decision", 'python3 main.py review-decision PLTR --status watched --note "manual review"'),
            ("decision-summary", "Summarize decision reviews", "python3 main.py decision-summary"),
        ],
    ),
    (
        "Learning",
        [
            ("log-outcome", "Log manual research outcome", 'python3 main.py log-outcome PLTR "manual note"'),
            ("outcome-summary", "Summarize logged outcomes", "python3 main.py outcome-summary"),
            ("calibration-report", "Outcome calibration", "python3 main.py calibration-report"),
            ("learning-review", "Non-ML learning review", "python3 main.py learning-review"),
            ("rule-suggestions", "V4 rule suggestions (approval only)", "python3 main.py rule-suggestions"),
            ("ml-readiness", "ML readiness audit (no training)", "python3 main.py ml-readiness"),
        ],
    ),
    (
        "Reports",
        [
            ("v1-report", "V1 research-ready report", "python3 main.py v1-report"),
            ("v2-report", "V2 upgrade report", "python3 main.py v2-report"),
            ("v3-report", "V3 intelligence report", "python3 main.py v3-report"),
            ("final-roadmap", "100/10 roadmap report", "python3 main.py final-roadmap"),
            ("final-release-report", "Professional release freeze report", "python3 main.py final-release-report"),
        ],
    ),
    (
        "Notion",
        [
            ("notion-pipeline-audit --latest", "Validate export fill rates vs Notion views", "python3 main.py notion-pipeline-audit --latest"),
            ("notion-status", "Notion sync configuration and last sync", "python3 main.py notion-status"),
            ("validate-notion-sync-schema", "Verify Notion DB schema before live sync", "python3 main.py validate-notion-sync-schema"),
            ("repair-notion-sync-schema", "Add missing properties to existing Notion DB", "python3 main.py repair-notion-sync-schema"),
            ("sync-research-board --dry-run", "Preview Notion sync without writes", "python3 main.py sync-research-board --latest --dry-run --dedupe-ticker"),
        ],
    ),
]


def format_help() -> str:
    lines = [
        "",
        "OPTIONS OPPORTUNITY ENGINE — COMMAND HELP",
        "Research-only | No live execution | Manual review required",
        "",
    ]
    for category, commands in CATEGORIES:
        lines.append(category.upper())
        lines.append("-" * len(category))
        for name, purpose, example in commands:
            lines.append(f"  {name}")
            lines.append(f"    {purpose}")
            lines.append(f"    Example: {example}")
            lines.append("")
    lines.append("More: python3 main.py workflow")
    lines.append(
        "Docs: docs/professional_operations_manual.md | docs/validation_lab.md | docs/final_release.md"
    )
    return "\n".join(lines)
