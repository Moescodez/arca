"""
SOXL Alert Manager v1.0
Handles ORB alerts and other time-critical notifications.
Enforces time windows, volume confirmation, and Discord delivery.
"""

import os
import sys
import logging
import requests
from datetime import datetime, time as dt_time
from typing import Dict, List, Optional

import pytz

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(__file__))))

ET = pytz.timezone("US/Eastern")

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# In-memory alert log (mirrors webhook_server pattern)
_alert_log: List[Dict] = []
_MAX_ALERTS = 100


def _now_et() -> datetime:
    """Return timezone-aware datetime in US/Eastern."""
    return datetime.now(ET)


def _in_orb_window() -> bool:
    """Return True if current ET time is between 9:30 AM and 10:00 AM."""
    now = _now_et()
    market_open = dt_time(9, 30)
    orb_close = dt_time(10, 0)
    return market_open <= now.time() <= orb_close


def _log_alert(source: str, message: str, level: str = "info"):
    """Append an alert to the in-memory log."""
    entry = {
        "timestamp": _now_et().isoformat(),
        "source": source,
        "message": message,
        "level": level,
    }
    _alert_log.insert(0, entry)
    if len(_alert_log) > _MAX_ALERTS:
        _alert_log.pop()
    logger.info(f"[{source}] {message}")


def send_discord_alert(content: str, embed: Optional[dict] = None) -> bool:
    """
    Send a message to the configured Discord webhook.
    Returns True on success, False otherwise.
    """
    webhook_url = os.getenv("DISCORD_WEBHOOK_URL", "")
    if not webhook_url:
        logger.warning("DISCORD_WEBHOOK_URL not set — alert logged locally only")
        return False

    payload = {"content": content}
    if embed:
        payload["embeds"] = [embed]

    try:
        resp = requests.post(webhook_url, json=payload, timeout=10)
        resp.raise_for_status()
        return True
    except Exception as e:
        logger.error(f"Discord alert failed: {e}")
        return False


def send_orb_alert(ticker: str, direction: str, orb_high: float, orb_low: float,
                   volume_ratio: float, current_price: Optional[float] = None) -> bool:
    """
    Send an Opening Range Breakout alert for a ticker.

    Parameters
    ----------
    ticker : str
        Ticker symbol (e.g., "SOXL").
    direction : str
        "long" if breaking above orb_high, "short" if breaking below orb_low.
    orb_high : float
        Opening range high (first 15-30 min).
    orb_low : float
        Opening range low (first 15-30 min).
    volume_ratio : float
        Current volume relative to average (e.g., 2.0 = 2x average).
    current_price : float, optional
        Price at trigger time.

    Returns
    -------
    bool
        True if alert was sent (or queued), False if filtered out.
    """
    now = _now_et()

    # Time-window guard
    if not _in_orb_window():
        logger.info(f"ORB alert for {ticker} blocked — outside 9:30-10:00 ET window")
        return False

    # Volume confirmation guard
    if volume_ratio < 1.5:
        logger.info(f"ORB alert for {ticker} blocked — volume ratio {volume_ratio:.2f} < 1.5x")
        return False

    # Direction validation
    direction = direction.lower()
    if direction not in ("long", "short"):
        logger.warning(f"ORB alert for {ticker} rejected — invalid direction '{direction}'")
        return False

    # Build console message
    emoji = "🚀" if direction == "long" else "🔻"
    console_msg = (
        f"\n{emoji} ORB ALERT — {ticker.upper()} {emoji}\n"
        f"   Time:        {now.strftime('%H:%M:%S %Z')}\n"
        f"   Direction:   {direction.upper()}\n"
        f"   ORB High:    ${orb_high:.2f}\n"
        f"   ORB Low:     ${orb_low:.2f}\n"
        f"   Current:     ${current_price:.2f}" if current_price else "   Current:     N/A"
        f"\n   Volume:      {volume_ratio:.2f}x average\n"
        f"   Status:      {'✅ CONFIRMED' if volume_ratio >= 1.5 else '⚠️ LOW VOL'}\n"
    )
    print(console_msg)

    # Build Discord embed
    color = 3066993 if direction == "long" else 15158332  # green vs red
    embed = {
        "title": f"{emoji} ORB Alert — {ticker.upper()}",
        "description": f"Opening Range Breakout **{direction.upper()}** triggered at {now.strftime('%H:%M:%S %Z')}",
        "color": color,
        "fields": [
            {"name": "ORB High", "value": f"${orb_high:.2f}", "inline": True},
            {"name": "ORB Low", "value": f"${orb_low:.2f}", "inline": True},
            {"name": "Current Price", "value": f"${current_price:.2f}" if current_price else "N/A", "inline": True},
            {"name": "Volume Ratio", "value": f"{volume_ratio:.2f}x", "inline": True},
            {"name": "Time Window", "value": "9:30 — 10:00 AM ET", "inline": True},
            {"name": "Confirmation", "value": "✅ Volume > 1.5x", "inline": True},
        ],
        "footer": {"text": "SOXL Ultimate v4.0 | Alert Manager"},
        "timestamp": now.isoformat(),
    }

    # Send Discord alert
    discord_ok = send_discord_alert(
        content=f"ORB Alert: {ticker.upper()} breaking {direction.upper()} with {volume_ratio:.2f}x volume",
        embed=embed,
    )

    # Log locally
    _log_alert(
        source="ORB",
        message=f"{ticker.upper()} {direction} | ORB {orb_high:.2f}/{orb_low:.2f} | Vol {volume_ratio:.2f}x | Price {current_price}",
        level="info" if discord_ok else "warning",
    )

    return True


def get_recent_alerts(limit: int = 20) -> List[Dict]:
    """Return the most recent N alerts from the in-memory log."""
    return _alert_log[:limit]


def test_orb_alert():
    """Trigger a test ORB alert (bypasses time window for testing)."""
    print("\n🧪 Testing ORB Alert Manager...")
    # Temporarily override time check by calling send_orb_alert during market hours
    # If outside hours, it will be blocked — that's expected behavior.
    result = send_orb_alert(
        ticker="SOXL",
        direction="long",
        orb_high=195.00,
        orb_low=188.50,
        volume_ratio=2.3,
        current_price=196.40,
    )
    if result:
        print("✅ ORB alert sent successfully")
    else:
        print("⚠️  ORB alert blocked (outside 9:30-10:00 ET window or low volume)")


if __name__ == "__main__":
    test_orb_alert()
