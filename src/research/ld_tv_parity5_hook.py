"""Workflow hook (preset parity module) for LEVEL-DEPLETION TradingView run 'parity5'. See src/research/level_depletion_tv_hooks.py."""
from src.research import level_depletion_tv_hooks as H


def signals_from_export(rows):
    return rows


def compare(rows):
    return H.parity(rows, 5)
