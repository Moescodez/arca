"""Load modules archived under ``legacy_archive/src/`` without moving them back."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

_LEGACY_SRC = Path(__file__).resolve().parents[2] / "legacy_archive" / "src"
_loaded: dict[str, ModuleType] = {}


def load_legacy_module(relative_path: str) -> ModuleType:
    """Load ``legacy_archive/src/{relative_path}`` as a standalone module."""
    key = relative_path.replace("/", ".")
    cached = _loaded.get(key)
    if cached is not None:
        return cached

    path = _LEGACY_SRC / relative_path
    if not path.is_file():
        raise ModuleNotFoundError(f"Legacy module not found: {relative_path}")

    mod_name = f"_legacy_archive.{key}"
    spec = importlib.util.spec_from_file_location(mod_name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load legacy module: {relative_path}")

    module = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = module
    _loaded[key] = module
    spec.loader.exec_module(module)
    return module
