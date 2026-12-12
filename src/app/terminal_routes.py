"""The research terminal: one page, and the status that its Home needs.

Status text is limited to counts and fixed labels. Provider error strings are
never passed through, because older status files can contain a raw API key.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

ROOT = Path(__file__).resolve().parents[2]
BACKUPS = Path.home() / "ThesisForge_Backups"
ICLOUD_BACKUPS = Path.home() / "Library/Mobile Documents/com~apple~CloudDocs/ThesisForge_Isolated_Backups"
DAILY_STATUS = ROOT / "reports/futures/prospective/daily_status.json"
SHADOW_STATUS = ROOT / "reports/futures/prospective/m2k_shadow_status.json"
ADMISSIONS = (
    ("MNQ", ROOT / "reports/futures/trade_first/micro_extension_v1/MNQ_admission.json"),
    ("MES", ROOT / "reports/futures/trade_first/micro_extension_v1/MES_admission.json"),
    ("RTY, M2K", ROOT / "reports/futures/RTY_M2K_stage1_dataset_admission.json"),
)

router = APIRouter()


def _read(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def forward_status() -> dict[str, Any]:
    daily, shadow = _read(DAILY_STATUS), _read(SHADOW_STATUS)
    return {
        "observations": int(daily.get("observation_count") or 0),
        "target_session": str(daily.get("target_session") or "unknown"),
        "shadow_trades": int(shadow.get("completed_simulated_trades") or 0),
        "problems": len(daily.get("unresolved_issues") or []),
        "holdout": str(daily.get("holdout") or "UNKNOWN"),
        "broker_enabled": bool(daily.get("broker_execution_enabled") or shadow.get("broker_execution_enabled")),
    }


def backup_status(root: Path = BACKUPS) -> dict[str, Any]:
    generations = sorted(path for path in root.glob("*") if path.is_dir()) if root.is_dir() else []
    for generation in reversed(generations):
        receipt = _read(generation / "verification.json")
        if receipt.get("status") != "VERIFIED":
            continue
        scope = str(_read(generation / "inventory.json").get("scope", ""))
        return {"status": "VERIFIED", "generation": generation.name, "files": int(receipt.get("files") or 0),
                "covers_evidence": "reports/futures" in scope,
                "cloud_copy": (ICLOUD_BACKUPS / generation.name).is_dir()}
    return {"status": "MISSING"}


def datasets() -> list[dict[str, str]]:
    rows = []
    for markets, path in ADMISSIONS:
        admission = _read(path)
        rows.append({"markets": markets, "window": "2025-03-17 to 2026-01-02",
                     "status": str(admission.get("status") or "UNAVAILABLE").replace("_", " ").capitalize(),
                     "use": "Development only" if admission.get("backtest_permitted") else "Not permitted"})
    bindings = _read(ROOT / "reports/futures/trade_first/v1/DATA_BINDINGS.json")
    if {"NQ", "ES"} <= set(bindings):
        rows.append({"markets": "NQ, ES", "window": "2025-03-17 to 2026-01-02", "status": "Bound to the trade-first study",
                     "use": "Development only; few fills under the fixed risk policy"})
    return rows


@router.get("/terminal", response_class=HTMLResponse)
def page() -> str:
    return (ROOT / "src/ui/terminal.html").read_text(encoding="utf-8")


@router.get("/api/terminal/status")
def status() -> dict[str, Any]:
    return {"forward": forward_status(), "backup": backup_status(), "datasets": datasets()}
