"""
DATAFILL1 — Provider registry wiring capability matrix to fetch modules.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from configs.data_source_capabilities import build_source_capability_matrix, capability_summary
from src.data.provider_interface import BaseDataProvider, ProviderResponse, make_response


class ProviderRegistry:
    """Lookup providers by category or name."""

    def __init__(self) -> None:
        self._capabilities = build_source_capability_matrix()

    def list_capabilities(self) -> List[Dict[str, Any]]:
        return [c.to_dict() for c in self._capabilities]

    def by_category(self, category: str) -> List[Dict[str, Any]]:
        return [c.to_dict() for c in self._capabilities if c.category == category]

    def summary(self) -> Dict[str, Any]:
        return capability_summary()

    def available_for_category(self, category: str) -> List[str]:
        return [
            c.source_name
            for c in self._capabilities
            if c.category == category and c.implemented and c.health_status in ("AVAILABLE", "ENABLED", "KEY_MISSING")
        ]


_registry: Optional[ProviderRegistry] = None


def get_provider_registry() -> ProviderRegistry:
    global _registry
    if _registry is None:
        _registry = ProviderRegistry()
    return _registry
