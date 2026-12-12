"""Phase G — weekly learning review generator."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from configs.branding import ENGINE_NAME, WEEKLY_REVIEW_PREFIX


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def generate_weekly_review(
    *,
    observations: List[Dict[str, Any]],
    ideas: List[Dict[str, Any]],
    recurring_notes: List[Dict[str, Any]],
    days: int = 7,
) -> Dict[str, Any]:
    now = datetime.now(timezone.utc)
    period_start = (now - timedelta(days=days)).replace(microsecond=0).isoformat()
    period_end = now.replace(microsecond=0).isoformat()

    obs_counts: Dict[str, int] = {}
    for obs in observations:
        key = obs.get("observation_type") or "unknown"
        obs_counts[key] = obs_counts.get(key, 0) + 1

    top_ideas = ideas[:10]
    pattern_weaknesses = [n for n in recurring_notes if n.get("note_type") == "avoid_pattern"]
    sector_strength = [n for n in recurring_notes if n.get("note_type") == "watch_sector"]
    tier_improvements = [o for o in observations if o.get("observation_type") == "ticker_tier_improved"]

    recommended_focus: List[str] = []
    for note in sector_strength[:3]:
        recommended_focus.append(note.get("message") or str(note.get("subject")))
    for idea in top_ideas[:3]:
        recommended_focus.append(f"{idea.get('ticker')}: {idea.get('idea_type')} — {idea.get('recommended_next_action')}")

    summary_parts = [
        f"{len(observations)} observations in the last {days} days",
        f"{len(ideas)} ideas in bank",
        f"{len(recurring_notes)} recurring notes",
    ]
    if pattern_weaknesses:
        summary_parts.append(f"{len(pattern_weaknesses)} weak pattern alert(s)")
    if sector_strength:
        summary_parts.append(f"{len(sector_strength)} sector strength alert(s)")

    return {
        "generated_at": period_end,
        "engine": ENGINE_NAME,
        "period_start": period_start,
        "period_end": period_end,
        "days": days,
        "summary": "; ".join(summary_parts),
        "observation_counts": obs_counts,
        "top_ideas": top_ideas,
        "pattern_weaknesses": pattern_weaknesses,
        "sector_strength": sector_strength,
        "tier_improvements": tier_improvements,
        "recurring_notes": recurring_notes,
        "recommended_focus": recommended_focus,
    }


def format_weekly_review_markdown(review: Dict[str, Any]) -> str:
    lines = [
        f"# Weekly Learning Review (manual research review only) — {review.get('engine', ENGINE_NAME)}",
        "",
        f"- Period: {review.get('period_start')} → {review.get('period_end')}",
        f"- Summary: {review.get('summary')}",
        "",
        "## Recommended focus",
    ]
    focus = review.get("recommended_focus") or []
    if not focus:
        lines.append("- No recurring themes yet — keep scanning")
    else:
        for item in focus:
            lines.append(f"- {item}")

    lines.extend(["", "## Top ideas"])
    ideas = review.get("top_ideas") or []
    if not ideas:
        lines.append("- none")
    else:
        for idea in ideas:
            lines.append(
                f"- **{idea.get('ticker') or idea.get('sector')}** — "
                f"{idea.get('idea_type')}: {idea.get('recommended_next_action')}"
            )

    lines.extend(["", "## Recurring notes"])
    for note in review.get("recurring_notes") or []:
        lines.append(f"- {note.get('message')}")

    lines.extend(["", "## Pattern weaknesses"])
    for note in review.get("pattern_weaknesses") or []:
        lines.append(f"- {note.get('message')}")

    lines.extend(["", "## Sector strength"])
    for note in review.get("sector_strength") or []:
        lines.append(f"- {note.get('message')}")

    return "\n".join(lines) + "\n"


def write_weekly_review(
    review: Dict[str, Any],
    *,
    reports_dir: Optional[Path] = None,
) -> Dict[str, str]:
    root = Path(reports_dir or _repo_root() / "reports")
    root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d")
    json_path = root / f"{WEEKLY_REVIEW_PREFIX}_{stamp}.json"
    md_path = root / f"{WEEKLY_REVIEW_PREFIX}_{stamp}.md"
    json_path.write_text(json.dumps(review, indent=2, default=str), encoding="utf-8")
    md_path.write_text(format_weekly_review_markdown(review), encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}
