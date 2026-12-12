import os
import json
import time
from datetime import datetime
from typing import Dict, Optional

"""
Archived Model Versioning Registry for SOXL Ultimate Prediction Engine.

This compatibility module is candidate-only. Automatic promotion was retired;
the active implementation lives in ``src/ml/model_registry.py``.
"""

MODELS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "models")
REGISTRY_PATH = os.path.join(MODELS_DIR, "model_registry.json")


def _load_registry() -> Dict:
    """Load registry JSON or return default structure."""
    if os.path.exists(REGISTRY_PATH):
        try:
            with open(REGISTRY_PATH, "r") as f:
                return json.load(f)
        except Exception:
            pass
    return {
        "production": None,
        "candidates": [],
        "metrics": {},
        "history": [],
    }


def _save_registry(registry: Dict):
    """Save registry JSON atomically."""
    os.makedirs(MODELS_DIR, exist_ok=True)
    tmp_path = REGISTRY_PATH + ".tmp"
    with open(tmp_path, "w") as f:
        json.dump(registry, f, indent=2)
    os.replace(tmp_path, REGISTRY_PATH)


def register_model(model_path: str, metrics: Dict):
    """Register a candidate without changing the production pointer."""
    registry = _load_registry()
    filename = os.path.basename(model_path)
    entry = {
        "filename": filename,
        "path": model_path,
        "created_at": datetime.now().isoformat(),
        "metrics": metrics,
    }
    registry["candidates"].append(entry)
    registry["history"].append(entry)

    prod_name = registry.get("production")
    registry["metrics"][filename] = metrics
    print(
        f"   📊 Candidate {filename} registered. Automatic promotion is disabled; "
        f"production remains {prod_name}."
    )

    _save_registry(registry)
    return False


def get_production_model_path() -> Optional[str]:
    """Return absolute path to the current production model, or None."""
    registry = _load_registry()
    prod = registry.get("production")
    if not prod:
        return None
    return os.path.join(MODELS_DIR, prod)


def list_candidates() -> list:
    """Return list of candidate model entries."""
    registry = _load_registry()
    return registry.get("candidates", [])
