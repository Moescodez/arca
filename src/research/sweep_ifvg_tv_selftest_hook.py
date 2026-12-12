"""Workflow hook for preset TV-NQ-SX-SELFTEST-v2 (MNQ-SWEEP-IFVG-v2-TV). See src/research/sweep_ifvg_tv_hooks.py."""
from src.research import sweep_ifvg_tv_hooks as H


def signals_from_export(rows):
    return rows


def compare(rows):
    return H.selftest(rows)
