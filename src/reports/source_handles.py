"""
Short source handles for report files — readable references in Notion dossier pages.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, Optional

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"
LOGS = ROOT / "logs"

HANDLE_SPECS: Dict[str, tuple[str, ...]] = {
    "@ResearchBoardJSON": ("research_board_full_*.json",),
    "@ResearchBoardCSV": ("research_board_export_*.csv",),
    "@ResearchSession": ("research_session_*.md", "research_session_*.json"),
    "@ValidationLab": ("professional_validation_lab_report_*.md", "professional_validation_lab_report_*.json"),
    "@DataIntelligence": ("data_intelligence_report_*.md", "data_intelligence_report_*.json"),
    "@WeeklyBrief": ("weekly_research_brief_*.md", "weekly_research_brief_*.json"),
    "@AnalystAudit": ("analyst_execution_audit_*.md", "analyst_execution_audit_*.json"),
    "@Top5Dashboard": ("top5_research_candidates_*.md", "top5_research_candidates_*.json"),
    "@BacktestReport": ("research_board_backtest_*.md", "research_board_backtest_*.json", "pattern_accuracy_*.json"),
    "@QuartrNotes": ("quartr_notes_*.csv", "quartr_notes_*.json"),
    "@ManualReview": ("research_session_*.md", "research_session_*.json"),
    "@NotionSyncLog": (),
}

SECRET_PATTERNS = (
    re.compile(r"ntn_[a-zA-Z0-9]+"),
    re.compile(r"sk-[a-zA-Z0-9]+"),
    re.compile(r"NOTION_API_KEY\s*=\s*\S+"),
)


def _repo_relative(path: Path) -> str:
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def _latest_file(directory: Path, patterns: tuple[str, ...]) -> Optional[Path]:
    if not directory.exists():
        return None
    best: Optional[Path] = None
    best_mtime = 0.0
    for pattern in patterns:
        for candidate in directory.glob(pattern):
            if candidate.is_file():
                mtime = candidate.stat().st_mtime
                if mtime > best_mtime:
                    best = candidate
                    best_mtime = mtime
    return best


def _notion_sync_log_path() -> Optional[Path]:
    latest = LOGS / "notion_sync" / "latest_sync.json"
    if latest.exists():
        return latest
    return _latest_file(LOGS / "notion_sync", ("sync_*.json",))


def build_source_handles(*, reports_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Return handle → relative path mapping; missing files use null."""
    base = reports_dir or REPORTS
    handles: Dict[str, Optional[str]] = {}

    for handle, patterns in HANDLE_SPECS.items():
        if handle == "@NotionSyncLog":
            path = _notion_sync_log_path()
            handles[handle] = _repo_relative(path) if path else None
            continue
        path = _latest_file(base, patterns)
        handles[handle] = _repo_relative(path) if path else None

    return {
        "generated_at": __import__("datetime").datetime.now(
            __import__("datetime").timezone.utc
        ).replace(microsecond=0).isoformat(),
        "handles": handles,
        "missing_handles": [k for k, v in handles.items() if not v],
    }


def format_source_handles_console(payload: Dict[str, Any]) -> str:
    lines = [
        "",
        "SOURCE HANDLES",
        "=" * 40,
    ]
    for handle, path in (payload.get("handles") or {}).items():
        status = path or "(missing)"
        lines.append(f"  {handle}: {status}")
    missing = payload.get("missing_handles") or []
    if missing:
        lines.append("")
        lines.append(f"Missing ({len(missing)}): {', '.join(missing)}")
    return "\n".join(lines)


def redact_secrets(text: str) -> str:
    out = text
    for pattern in SECRET_PATTERNS:
        out = pattern.sub("[REDACTED]", out)
    return out


def write_source_handles_report(
    *,
    output_dir: Optional[Path] = None,
) -> tuple[str, str, Dict[str, Any]]:
    """Write JSON snapshot of latest handles (for audit trails)."""
    payload = build_source_handles()
    out = output_dir or REPORTS
    out.mkdir(parents=True, exist_ok=True)
    ts = __import__("datetime").datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = out / f"source_handles_{ts}.json"
    json_path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return str(json_path), format_source_handles_console(payload), payload
