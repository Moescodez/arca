"""Raise process open-file limit before large multi-ticker scans."""

from __future__ import annotations

import resource
from typing import Optional, Tuple


def ensure_nofile_limit(*, minimum: int = 4096) -> Tuple[Optional[int], Optional[int]]:
    """
    Best-effort raise of RLIMIT_NOFILE soft limit (macOS/Linux).

    Returns (old_soft, new_soft) or (None, None) if unsupported.
    """
    try:
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    except (AttributeError, ValueError, OSError):
        return None, None

    target = min(max(minimum, soft), hard)
    if target <= soft:
        return soft, soft

    try:
        resource.setrlimit(resource.RLIMIT_NOFILE, (target, hard))
        new_soft, _ = resource.getrlimit(resource.RLIMIT_NOFILE)
        return soft, new_soft
    except (ValueError, OSError):
        return soft, soft
