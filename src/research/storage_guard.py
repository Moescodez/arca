"""Storage guard for research writes (configs/research_storage_v1.json). Fails safely; never deletes anything."""
from __future__ import annotations

import json
import math
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
POLICY = ROOT / "configs" / "research_storage_v1.json"


class StorageRefused(RuntimeError):
    pass


def tree_mb(path: Path) -> float:
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file()) / 1e6 if path.exists() else 0.0


def check(incoming_mb: float, *, destination: Path | str | None = None, policy: dict | None = None, free_bytes: int | None = None, used_mb: float | None = None) -> dict:
    """Raise StorageRefused if writing `incoming_mb` would break the policy; otherwise return the measurements."""
    p = policy or json.loads(POLICY.read_text())
    if isinstance(incoming_mb, bool) or not math.isfinite(incoming_mb) or incoming_mb < 0:
        raise StorageRefused("Incoming size must be finite and nonnegative")
    canonical = (ROOT / p["research_tree"]).resolve()
    target = Path(destination).resolve() if destination is not None else canonical
    existing = target
    while not existing.exists():
        existing = existing.parent
    # Check the actual destination volume AND retain the collector's local reserve.
    free = min(shutil.disk_usage(ROOT).free, shutil.disk_usage(existing).free) if free_bytes is None else free_bytes
    if used_mb is None:
        if target.is_relative_to(canonical):
            used = tree_mb(canonical)
        elif canonical.is_relative_to(target):
            used = tree_mb(target)
        else:
            used = tree_mb(canonical) + tree_mb(target)
    else:
        used = used_mb
    free_gb = free / 1e9
    reasons = []
    if free_gb - incoming_mb / 1e3 < p["min_free_gb"]:
        reasons.append(f"free space {free_gb:.1f} GB would fall below {p['min_free_gb']} GB")
    if incoming_mb > p["per_run_max_mb"]:
        reasons.append(f"{incoming_mb:.1f} MB exceeds the per-run limit of {p['per_run_max_mb']} MB")
    if used + incoming_mb > p["research_budget_mb"]:
        reasons.append(f"research tree would reach {used + incoming_mb:.0f} MB, above the {p['research_budget_mb']} MB budget")
    if reasons:
        raise StorageRefused("; ".join(reasons))
    return {"free_gb": round(free_gb, 2), "research_mb": round(used, 1), "incoming_mb": round(incoming_mb, 3), "destination": str(target)}
