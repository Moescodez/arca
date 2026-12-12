"""Legacy Notion sync field helpers (archived — optional Notion export)."""

from src.utils.legacy_shim import load_legacy_module

_mod = load_legacy_module("integrations/notion_sync_fields.py")
derive_notion_sync_status = _mod.derive_notion_sync_status
normalize_manual_review_priority = _mod.normalize_manual_review_priority
resolve_source_confidence_score = _mod.resolve_source_confidence_score

__all__ = [
    "derive_notion_sync_status",
    "normalize_manual_review_priority",
    "resolve_source_confidence_score",
]
