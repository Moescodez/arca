"""
Chart generation helpers for the FastAPI dashboard.
Uses matplotlib Agg backend for headless/server environments.
"""

import os
import json
import glob
import io
import base64
from typing import List, Dict, Optional
from datetime import datetime

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


def _get_last_n_backtests(n: int = 5) -> List[Dict]:
    """Read the last N backtest summary JSONs from reports/."""
    pattern = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "reports", "backtest_summary_*.json")
    files = sorted(glob.glob(pattern), reverse=True)
    results = []
    for path in files[:n]:
        try:
            with open(path, "r") as f:
                data = json.load(f)
                data["_filename"] = os.path.basename(path)
                results.append(data)
        except Exception:
            continue
    return list(reversed(results))  # chronological order


def generate_backtest_chart_bytes() -> bytes:
    """Generate a PNG bar chart of the last 5 backtest total returns."""
    backtests = _get_last_n_backtests(5)
    if not backtests:
        fig, ax = plt.subplots(figsize=(8, 4))
        ax.text(0.5, 0.5, "No backtest data available", ha="center", va="center", fontsize=14)
        ax.axis("off")
    else:
        labels = [b.get("run_at", "")[:10] for b in backtests]
        returns = [b.get("metrics", {}).get("total_return", 0) for b in backtests]
        win_rates = [b.get("metrics", {}).get("win_rate", 0) for b in backtests]

        fig, ax1 = plt.subplots(figsize=(8, 4))
        x = np.arange(len(labels))
        width = 0.35

        bars1 = ax1.bar(x - width / 2, returns, width, label="Total Return %", color="#3498db")
        ax1.set_ylabel("Total Return %", color="#3498db")
        ax1.tick_params(axis="y", labelcolor="#3498db")
        ax1.axhline(0, color="gray", linewidth=0.5)

        ax2 = ax1.twinx()
        bars2 = ax2.bar(x + width / 2, win_rates, width, label="Win Rate %", color="#2ecc71")
        ax2.set_ylabel("Win Rate %", color="#2ecc71")
        ax2.tick_params(axis="y", labelcolor="#2ecc71")
        ax2.set_ylim(0, 100)

        ax1.set_xticks(x)
        ax1.set_xticklabels(labels, rotation=15, ha="right")
        ax1.set_title("Last 5 Backtest Results")
        fig.legend(loc="upper right", bbox_to_anchor=(1, 1), bbox_transform=ax1.transAxes)
        fig.tight_layout()

    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=100)
    plt.close(fig)
    buf.seek(0)
    return buf.getvalue()


def generate_feature_importance_chart_bytes() -> bytes:
    """Generate a horizontal bar chart of averaged Random Forest feature importances."""
    fig, ax = plt.subplots(figsize=(8, 4))
    ax.text(0.5, 0.5, "ML models archived (legacy)", ha="center", va="center", fontsize=14)
    ax.axis("off")
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=100)
    plt.close(fig)
    buf.seek(0)
    return buf.getvalue()


def chart_to_base64(png_bytes: bytes) -> str:
    """Convert PNG bytes to base64 data URI."""
    b64 = base64.b64encode(png_bytes).decode("utf-8")
    return f"data:image/png;base64,{b64}"
