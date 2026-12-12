"""Read-only view of the latest market investigation, for the Strategies section.

Serves saved files only and runs nothing. A summary or chart that fails its checksum
is refused rather than shown.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

ROOT = Path(__file__).resolve().parents[2]
FOLDER = ROOT / "reports/futures/claude_research/investigation_v1"

router = APIRouter()


def load_summary() -> dict:
    path = FOLDER / "summary.json"
    checksum = FOLDER / "summary.sha256"
    if not path.exists() or not checksum.exists():
        raise HTTPException(404, "No saved investigation")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != checksum.read_text().strip():
        raise HTTPException(409, "Investigation failed its integrity check")
    return json.loads(raw)


@router.get("/api/research-investigation")
def investigation() -> dict:
    return load_summary()


@router.get("/api/research-investigation/chart/{name}")
def chart(name: str) -> FileResponse:
    entry = next((e for e in load_summary()["examples"] if e["chart"] == name), None)
    if entry is None:
        raise HTTPException(404, "Unknown chart")
    path = FOLDER / "charts" / entry["chart"]
    if hashlib.sha256(path.read_bytes()).hexdigest() != entry["chart_sha256"]:
        raise HTTPException(409, "Chart failed its integrity check")
    return FileResponse(path, media_type="image/png")
