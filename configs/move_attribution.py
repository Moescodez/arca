"""
Phase K — Move attribution labels and detection thresholds.
"""

from __future__ import annotations

MOVE_DRIVER_LABELS = (
    "Earnings-driven",
    "Guidance-driven",
    "Sector-driven",
    "Momentum/volume-driven",
    "News-driven",
    "Technical-only",
    "Mixed",
    "Unknown",
)

VOLUME_CONFIRMATION_LABELS = (
    "Confirmed",
    "Not confirmed",
    "Missing",
)

# Days to look back for move-start swing detection.
MOVE_LOOKBACK_DAYS = 20

# Minimum |move %| from swing start to treat as an active move leg.
MOVE_LEG_MIN_PCT = 2.0

# Recent earnings window (aligns with catalyst recency).
EARNINGS_EVENT_DAYS = 12

# Volume vs 20d average for "Confirmed".
VOLUME_CONFIRM_RATIO = 1.35

# Volume change label when comparing post-start vs pre-start average.
VOLUME_CHANGE_MIN_PCT = 15.0
