"""Phase 9 — format assistant citations."""

from __future__ import annotations

from typing import List

from src.assistant.assistant_schemas import SourceChunk


def format_evidence_list(chunks: List[SourceChunk]) -> str:
    if not chunks:
        return "No local evidence retrieved."
    lines = []
    for i, c in enumerate(chunks[:12], 1):
        lines.append(
            f"{i}. [{c.section}] {c.field_path} — {c.summary[:200]} "
            f"(source: {c.artifact_path}, freshness: {c.freshness})"
        )
    return "\n".join(lines)


def format_answer_console(answer) -> str:
    from src.assistant.assistant_schemas import AssistantAnswer

    a: AssistantAnswer = answer
    lines = [
        "",
        "🧠 THESIS ASSISTANT — rules-only local retrieval",
        "",
        "Direct answer:",
        a.direct_answer,
        "",
        "Evidence used:",
        format_evidence_list(a.evidence),
    ]
    if a.views:
        lines.append("")
        lines.append("Views:")
        for k, v in a.views.items():
            lines.append(f"  · {k}: {v[:300]}")
    if a.missing_data:
        lines.append("")
        lines.append("Missing data:")
        for m in a.missing_data:
            lines.append(f"  · {m}")
    if a.stale_data:
        lines.append("")
        lines.append("Stale data:")
        for s in a.stale_data:
            lines.append(f"  · {s}")
    if a.manual_review_required:
        lines.append("")
        lines.append("⚠️ Manual Review Required — evidence incomplete.")
    if a.suggested_commands:
        lines.append("")
        lines.append("Suggested commands:")
        for cmd in a.suggested_commands:
            lines.append(f"  {cmd}")
    lines.append("")
    return "\n".join(lines)
