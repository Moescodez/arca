"""Compatibility path for the archived optional Notion integration."""
from legacy_archive.src.integrations import notion_agent_handoff as _impl
import sys
sys.modules[__name__] = _impl
