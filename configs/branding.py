"""
Product branding — ARCA (consolidated 2026-11-13; formerly ThesisIQ / ThesisForge, STABILIZE-PR1).

Internal package paths may still use legacy names; user-facing output uses these constants.
"""

ENGINE_NAME = "ARCA"
ENGINE_SHORT_NAME = "ARCA"
PRODUCT_SUBTITLE = "Company Research Command Center"
ENGINE_TAGLINE = (
    "AI-assisted company research, evidence gates, risk plans, and thesis evaluation"
)
ENGINE_FOOTER = "Research-only | Source-aware | Backtest-supported | No live execution"
ENGINE_VERSION = "1.0"
# Earlier product names, kept as provenance: paths, launchd labels, headers and historical records still use them.
LEGACY_PRODUCT_NAMES = ("ThesisIQ", "ThesisForge", "SOXL Ultimate", "Options Opportunity Engine")
DASHBOARD_TITLE = "ARCA Research Command Center"
DASHBOARD_SUBTITLE = (
    "Company research, market data, evidence gates, chart monitoring, AI review, "
    "and outcome tracking."
)
RESEARCH_ONLY_DISCLAIMER = (
    "Research-only decision support — not financial advice, not trade execution, "
    "and not a broker."
)
# Legacy tickers remain in universes; do not print watchlist disclaimer on every CLI startup.
LEGACY_PRODUCT_NOTE = ""

# Report / export filenames (legacy prefixes kept to avoid breaking existing scripts/paths)
DASHBOARD_REPORT_PREFIX = "Opportunity_Engine_Dashboard"
CATEGORY_REPORT_PREFIX = "Opportunity_Categories"
WATCHLIST_JSON_PREFIX = "opportunity_watchlist"
SYSTEM_HEALTH_PREFIX = "system_health"
WEEKLY_REVIEW_PREFIX = "weekly_review"

DEFAULT_DASHBOARD_URL = "http://localhost:8000/research"
DEFAULT_SUPERVISOR_URL = "http://localhost:8000/research/supervisor"

KEY_COMMANDS = [
    "python main.py supervisor-daily --safe",
    "python main.py scan-universe custom --tickers PLTR AMD NVDA --fast --no-news",
    "python main.py chart-watch --tickers PLTR AMD NVDA META TSLA --timeframes 45m 1D --safe",
    "python main.py full-cycle-run --tickers PLTR AMD NVDA --safe --fast",
    "python main.py server",
]
