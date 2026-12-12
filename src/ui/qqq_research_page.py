"""Backward-compatible QQQ research page — delegates to ticker_manifest_page."""

from src.ui.ticker_manifest_page import (  # noqa: F401
    build_qqq_page_payload,
    load_ticker_artifacts as load_qqq_artifacts,
    render_qqq_empty_page,
    render_qqq_research_page,
    render_qqq_static_page,
)

__all__ = [
    "build_qqq_page_payload",
    "load_qqq_artifacts",
    "render_qqq_empty_page",
    "render_qqq_research_page",
    "render_qqq_static_page",
]
