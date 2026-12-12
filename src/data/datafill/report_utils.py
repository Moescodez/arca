"""Shared report helpers for DATAFILL1."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[3]
REPORTS = ROOT / "reports"


def write_report(prefix: str, payload: Dict[str, Any], *, md_lines: List[str]) -> Dict[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    js = REPORTS / f"{prefix}_{ts}.json"
    md = REPORTS / f"{prefix}_{ts}.md"
    js.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    md.write_text("\n".join(md_lines).strip() + "\n", encoding="utf-8")
    return {"json": str(js), "markdown": str(md)}
