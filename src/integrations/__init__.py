"""
Output, alerts, and webhook integrations (canonical path).

Legacy implementations remain under ``src.output`` and ``src.webhook_server``.
"""

from src.output.excel_reporter import SOXLExcelReporter
from src.output.alert_manager import send_discord_alert
from src.webhook_server import app

__all__ = [
    "SOXLExcelReporter",
    "send_discord_alert",
    "app",
]
