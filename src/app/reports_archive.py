"""
Reports archive organizer — local filesystem + Notion dashboard (no permanent deletes).

Moves older duplicate report files into reports/archive/ subfolders.
Keeps the newest file of each report type in reports/ root for CLI glob compatibility.
"""

from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"
ARCHIVE_ROOT = REPORTS / "archive"


def _rel_path(path: Path) -> str:
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)

# Newest-of-type stays in reports/ root (flat) — required by find_latest_* helpers.
ACTIVE_SINGLE_PREFIXES: Tuple[str, ...] = (
    "research_board_export_",
    "research_session_",
    "professional_validation_lab_report_",
    "data_intelligence_report_",
    "security_audit_",
    "professional_release_report_",
    "final_release_report_",
    "validation_dashboard_latest",
)

MILESTONE_KEEP_ROOT: Tuple[str, ...] = (
    "professional_release_report_",
    "final_release_report_",
)

WEEKLY_PREFIXES: Tuple[str, ...] = (
    "validation_summary_",
    "professional_validation_lab_report_",
    "research_board_backtest_",
    "cost_model_report_",
    "regime_diagnostics_",
    "edge_discovery_",
    "failure_analysis_",
    "research_rule_improvement_suggestions_",
    "strategy_attribution_",
    "walk_forward_validation_",
)

SYSTEM_PREFIXES: Tuple[str, ...] = (
    "system_health_",
    "data_intelligence_report_",
    "security_audit_",
    "data_status_",
    "doctor_",
    "project_status_",
)

OLD_PREFIXES: Tuple[str, ...] = (
    "v1_",
    "v2_",
    "v3_",
    "v4_",
    "master_",
    "final_100_",
    "final_roadmap_",
    "backend_lock_",
    "release_",
)

DO_NOT_TOUCH_LOCAL_PATTERNS: Tuple[str, ...] = (
    "reports_index",
    "reports_organization",
    "notion_organize_manifest",
    "archive",
)

SECTION_FOLDERS = {
    "active": REPORTS,  # latest remain in root
    "weekly": ARCHIVE_ROOT / "weekly_validation",
    "system": ARCHIVE_ROOT / "system_operations",
    "old": ARCHIVE_ROOT / "old_archived",
    "review": ARCHIVE_ROOT / "review_before_deletion",
}


@dataclass
class FileAction:
    path: str
    action: str  # keep_root | archive | review
    section: str
    reason: str
    group: str = ""


@dataclass
class LocalOrganizeResult:
    dry_run: bool
    kept_in_root: List[str] = field(default_factory=list)
    archived: List[FileAction] = field(default_factory=list)
    review: List[FileAction] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "dry_run": self.dry_run,
            "kept_in_root": self.kept_in_root,
            "archived": [a.__dict__ for a in self.archived],
            "review": [a.__dict__ for a in self.review],
            "errors": self.errors,
        }


def _report_group(filename: str) -> str:
    name = filename.lower()
    for prefix in ACTIVE_SINGLE_PREFIXES + WEEKLY_PREFIXES + SYSTEM_PREFIXES + OLD_PREFIXES:
        if name.startswith(prefix) or name == prefix or name.startswith(prefix.replace("_", "")):
            return prefix.rstrip("_")
    if "research_board" in name:
        return "research_board"
    if "system_health" in name:
        return "system_health"
    stem = name.split("_")[0] if "_" in name else name
    return stem


def _classify_archive_section(filename: str, *, age_days: int, is_newest_in_group: bool) -> Tuple[str, str]:
    """Return (section_key, reason)."""
    lower = filename.lower()
    if any(lower.startswith(p) for p in DO_NOT_TOUCH_LOCAL_PATTERNS):
        return "active", "index or archive path"

    if is_newest_in_group and any(lower.startswith(p) for p in ACTIVE_SINGLE_PREFIXES):
        return "active", "latest active report for type"

    if any(lower.startswith(p) for p in MILESTONE_KEEP_ROOT) and is_newest_in_group:
        return "active", "milestone release — keep latest in root"

    if any(lower.startswith(p) for p in OLD_PREFIXES):
        return "old", "legacy v1/v2/v3/master report"

    if any(lower.startswith(p) for p in WEEKLY_PREFIXES):
        if is_newest_in_group and age_days <= 30:
            return "active", "current-month weekly report (newest)"
        return "weekly", "weekly validation artifact"

    if any(lower.startswith(p) for p in SYSTEM_PREFIXES):
        if lower.startswith("system_health_"):
            if is_newest_in_group:
                return "active", "latest system health"
            return "system", "older system_health duplicate"
        if is_newest_in_group and age_days <= 30:
            return "active", "latest system/ops report"
        return "system", "system/operations report"

    if "research_board_export_" in lower or "research_board_full_" in lower:
        if is_newest_in_group:
            return "active", "latest research board export"
        return "old", "older research board export duplicate"

    if age_days > 30:
        return "old", "older than 30 days"
    if not is_newest_in_group:
        return "old", "duplicate (not newest in group)"
    return "review", "unclassified — review before deletion"


def _file_age_days(path: Path) -> int:
    mtime = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
    return (datetime.now(timezone.utc) - mtime).days


def organize_local_reports(
    *,
    dry_run: bool = True,
    retention_days: int = 30,
) -> LocalOrganizeResult:
    """Move older report files into archive subfolders; never delete."""
    result = LocalOrganizeResult(dry_run=dry_run)
    if not REPORTS.exists():
        result.errors.append("reports/ directory not found")
        return result

    candidates: List[Path] = []
    for path in REPORTS.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(REPORTS)
        if rel.parts and rel.parts[0] == "archive":
            continue
        if path.suffix.lower() not in (".md", ".json", ".csv", ".xlsx"):
            continue
        lower_name = path.name.lower()
        if lower_name.startswith("reports_index") or lower_name.startswith("notion_organize_manifest"):
            continue
        candidates.append(path)

    groups: Dict[str, List[Path]] = {}
    for path in candidates:
        key = _report_group(path.name)
        groups.setdefault(key, []).append(path)

    newest_by_group: Dict[str, Path] = {}
    for key, paths in groups.items():
        newest_by_group[key] = max(paths, key=lambda p: p.stat().st_mtime)

    for path in sorted(candidates, key=lambda p: p.name):
        group = _report_group(path.name)
        is_newest = newest_by_group.get(group) == path
        age = _file_age_days(path)
        section, reason = _classify_archive_section(
            path.name, age_days=age, is_newest_in_group=is_newest
        )

        if section == "active":
            result.kept_in_root.append(_rel_path(path))
            continue

        dest_dir = SECTION_FOLDERS.get(section, SECTION_FOLDERS["old"])
        dest = dest_dir / path.name
        action = FileAction(
            path=_rel_path(path),
            action="archive",
            section=section,
            reason=reason,
            group=group,
        )
        if section == "review":
            result.review.append(action)
        else:
            result.archived.append(action)

        if dry_run:
            continue
        try:
            dest_dir.mkdir(parents=True, exist_ok=True)
            if dest.exists():
                dest = dest_dir / f"{path.stem}_dup{path.suffix}"
            shutil.move(str(path), str(dest))
        except Exception as exc:
            result.errors.append(f"{path.name}: {exc}")

    return result


def write_reports_index(*, local_result: Optional[LocalOrganizeResult] = None) -> Path:
    """Write REPORTS_INDEX.json + markdown for dashboard reference."""
    from src.integrations.notion_research_board_sync import find_latest_research_board_csv

    def latest(pattern: str) -> Optional[str]:
        files = sorted(REPORTS.glob(pattern), key=lambda p: p.stat().st_mtime, reverse=True)
        return _rel_path(files[0]) if files else None

    index = {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "sections": {
            "current_active": {
                "research_board_export": latest("research_board_export_*.csv"),
                "research_session": latest("research_session_*.md")
                or latest("research_session_*.json"),
                "validation_lab": latest("professional_validation_lab_report_*.md"),
                "data_intelligence": latest("data_intelligence_report_*.md"),
                "security_audit": latest("security_audit_*.md"),
                "professional_release": latest("professional_release_report_*.md"),
                "final_release": latest("final_release_report_*.md"),
            },
            "archive_roots": {
                "weekly": _rel_path(ARCHIVE_ROOT / "weekly_validation"),
                "system": _rel_path(ARCHIVE_ROOT / "system_operations"),
                "old": _rel_path(ARCHIVE_ROOT / "old_archived"),
                "review": _rel_path(ARCHIVE_ROOT / "review_before_deletion"),
            },
        },
        "retention_rule": (
            "Keep latest 1 of each type in reports/ root. "
            "Archive duplicates and files older than 30 days (except milestones). "
            "Never delete without explicit approval."
        ),
        "last_organize": local_result.to_dict() if local_result else None,
    }
    json_path = REPORTS / "REPORTS_INDEX.json"
    json_path.write_text(json.dumps(index, indent=2), encoding="utf-8")

    md_lines = [
        "# Reports Index",
        "",
        f"Generated: {index['generated_at']}",
        "",
        "## Current / Active (latest paths)",
        "",
    ]
    for label, path in index["sections"]["current_active"].items():
        md_lines.append(f"- **{label}**: `{path or 'none'}`")
    md_lines.extend(["", "## Archive folders", ""])
    for label, path in index["sections"]["archive_roots"].items():
        md_lines.append(f"- **{label}**: `{path}`")
    md_lines.extend(["", "## Retention rule", "", index["retention_rule"], ""])
    md_path = REPORTS / "REPORTS_INDEX.md"
    md_path.write_text("\n".join(md_lines), encoding="utf-8")
    return json_path
