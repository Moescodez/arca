"""Research files whose originals were overwritten and cannot be recovered (configs/integrity_limited_files.json).

Anything read from a listed file carries an INTEGRITY_LIMITED label and cannot support validation or promotion.
Nothing here regenerates or replaces the files.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "configs" / "integrity_limited_files.json"


@lru_cache(maxsize=1)
def _files() -> dict[str, Any]:
    try:
        return json.loads(MANIFEST.read_text(encoding="utf-8")).get("files", {})
    except (OSError, json.JSONDecodeError):
        return {}


def integrity_limit(path: Path | str) -> dict[str, Any] | None:
    """The label for a listed file, or None if the file is not listed."""
    p = Path(path)
    rel = str(p.resolve().relative_to(ROOT)) if p.is_absolute() else str(p)
    entry = _files().get(rel)
    if entry is None:
        return None
    return {"status": entry["status"], "file": rel, "replacement": entry["replacement"],
            "note": "Original overwritten by a test run and unrecoverable; may not support validation or promotion."}
