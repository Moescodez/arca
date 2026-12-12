"""Workflow hook for preset TV-NQ-SX-CENSUS-5M-v2 (MNQ-SWEEP-IFVG-v2-TV, outcome-blind). See src/research/sweep_ifvg_tv_hooks.py."""
from src.research import sweep_ifvg_tv_hooks as H


def signals_from_export(rows):
    return rows


def compare(rows):
    return H.census(rows)
