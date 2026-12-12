"""Compatibility shim for the canonical automation scheduler module."""

from src.app.auto_backtest import create_stop_flag, run_all_once, run_daemon

__all__ = ["create_stop_flag", "run_all_once", "run_daemon"]
