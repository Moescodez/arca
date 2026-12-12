"""Legacy import path — canonical implementation is ``src.app.auto_backtest``."""

from src.app.auto_backtest import (
    run_daemon,
    run_all_once,
    create_stop_flag,
    clear_stop_flag,
    nightly_backtest,
    weekly_retrain,
    premarket_brief,
    health_check,
    main,
)

__all__ = [
    "run_daemon",
    "run_all_once",
    "create_stop_flag",
    "clear_stop_flag",
    "nightly_backtest",
    "weekly_retrain",
    "premarket_brief",
    "health_check",
    "main",
]

if __name__ == "__main__":
    main()
