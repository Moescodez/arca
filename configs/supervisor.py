"""SUPERVISOR1 — ThesisIQ supervisor paths and defaults."""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SUPERVISOR_DATA_DIR = REPO_ROOT / "data" / "supervisor"
SUPERVISOR_STATE_PATH = SUPERVISOR_DATA_DIR / "supervisor_state.json"
ROADMAP_PATH = SUPERVISOR_DATA_DIR / "roadmap.json"
DECISION_LOG_PATH = SUPERVISOR_DATA_DIR / "decision_log.jsonl"
ACTION_QUEUE_PATH = SUPERVISOR_DATA_DIR / "action_queue.json"
UPGRADE_WATCHLIST_PATH = SUPERVISOR_DATA_DIR / "upgrade_watchlist.json"
UPGRADE_PROPOSALS_PATH = SUPERVISOR_DATA_DIR / "upgrade_proposals.json"
IMPROVEMENT_CYCLE_PATH = SUPERVISOR_DATA_DIR / "improvement_cycle_latest.json"
OWNER_PROFILE_PATH = REPO_ROOT / "configs" / "project_owner_profile.yaml"
REPORTS_DIR = REPO_ROOT / "reports"

PROJECT_NAME = "ThesisIQ"
CURRENT_PHASE = "SUPERVISOR1"

COMPLETED_PHASES = (
    "CHART-WATCHER1-MVP",
    "EARNINGS-INTELLIGENCE",
    "FULL-CYCLE1",
    "AI-RESEARCH-EVALUATOR",
)

PAUSED_PHASES = (
    "ADVANCED-CHART-PATTERNS",
    "AUTO-IMPLEMENTATION",
)

LATER_PHASES = (
    "ADVANCED-WEDGE-BACKTEST",
    "ANCHORED-VWAP",
    "BROKER-INTEGRATION",
)

BLOCKED_PHASES = (
    "BROKER-EXECUTION",
    "LIVE-TRADING-AUTOMATION",
)

RESEARCH_ONLY_NOTE = (
    "ThesisIQ supervisor is research operations only — not financial advice, "
    "not trade execution, and not an evidence-gate override."
)

UPGRADE_LABELS = (
    "Ignore",
    "Watch",
    "Research",
    "Prototype",
    "Implement Later",
    "Implement Now",
)

PROPOSAL_STATUSES = (
    "proposed",
    "approved",
    "rejected",
    "prototyping",
    "implemented",
    "deferred",
)
