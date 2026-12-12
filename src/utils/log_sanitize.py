"""
Mask API keys and tokens in log/exception strings.
"""

from __future__ import annotations

import re
from typing import Any

_REDACTED = "***REDACTED***"

# Query params: token=, apiKey=, api_key=
_QUERY_SECRET = re.compile(
    r"([?&](?:token|apiKey|apikey|api_key)=)([^&\s\"']+)",
    re.IGNORECASE,
)

# Long alphanumeric tokens often seen in Finnhub/Polygon keys (20+ chars).
_LONG_TOKEN = re.compile(r"\b([a-z0-9]{20,})\b", re.IGNORECASE)


def mask_secrets(text: Any) -> str:
    """Return text with secrets replaced by ***REDACTED***."""
    if text is None:
        return ""
    out = str(text)
    out = _QUERY_SECRET.sub(rf"\1{_REDACTED}", out)
    # Only redact long tokens when they appear in URL-like or key-bearing context.
    if any(marker in out.lower() for marker in ("token", "apikey", "api_key", "finnhub", "polygon", "newsapi")):
        out = _LONG_TOKEN.sub(_REDACTED, out)
    return out


def safe_log_message(message: str) -> str:
    """Alias for mask_secrets — use before logger.warning/error."""
    return mask_secrets(message)
