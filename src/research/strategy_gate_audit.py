"""Phase 12B — strategy gate audit report generator."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.research.strategy_gate_registry import gate_registry

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"


def build_audit_markdown() -> str:
    rules = gate_registry()
    lines = [
        "# Strategy Gate Audit",
        "",
        f"Generated: {datetime.now(timezone.utc).replace(microsecond=0).isoformat()}",
        "",
        "Research-only audit of thresholds across rules grader, confluence, risk plan,",
        "options, pattern QA, evidence gates, and dashboard classification.",
        "",
        "## Summary",
        "",
        f"- Total rules documented: {len(rules)}",
        f"- Data-related gates: {sum(1 for r in rules if r.get('category') == 'data')}",
        f"- Strategy-related gates: {sum(1 for r in rules if r.get('category') == 'strategy')}",
        "",
        "## Rule Registry",
        "",
        "| Rule | Threshold | Code | Blocks | Category | Missing data | User label |",
        "|------|-----------|------|--------|----------|--------------|------------|",
    ]
    for r in rules:
        lines.append(
            "| {rule_name} | {threshold} | `{code_path}` | {blocks} | {category} | {missing_data} | {user_label} |".format(
                **r
            )
        )

    lines.extend(
        [
            "",
            "## Classification labels (Phase 12B)",
            "",
            "- **Research Candidate** — all strict gates passed; manual review still required",
            "- **Watchlist Candidate** — partial alignment; confirmation needed",
            "- **Study Candidate** — discovery profile only; weak evidence surfaced for research",
            "- **Blocked Candidate** — strategy/evidence rejection with sufficient data to evaluate",
            "- **Data Missing / Not Evaluated** — artifacts or price data insufficient; not conflated with rejection",
            "- **Manual Review Required** — ambiguous state",
            "",
            "## Strictness profiles",
            "",
            "See `configs/strategy_gate_profiles.yaml` and `docs/STRATEGY_RULES.md`.",
            "",
            "Research-only — no broker execution, no buy/sell language.",
        ]
    )
    return "\n".join(lines)


def run_strategy_gate_audit(*, save_report: bool = True) -> Dict[str, Any]:
    md = build_audit_markdown()
    payload = {
        "title": "Strategy Gate Audit",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "rules": gate_registry(),
        "rule_count": len(gate_registry()),
        "research_only": True,
    }
    paths: Dict[str, str] = {}
    if save_report:
        REPORTS.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        md_path = REPORTS / f"strategy_gate_audit_{ts}.md"
        json_path = REPORTS / f"strategy_gate_audit_{ts}.json"
        md_path.write_text(md, encoding="utf-8")
        json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
        paths = {"markdown": str(md_path), "json": str(json_path)}
    payload["report_paths"] = paths
    payload["markdown_preview"] = md[:2000]
    return payload
