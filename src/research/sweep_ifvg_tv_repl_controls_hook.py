"""Workflow hook for registered preset TV-NQ-SX-REPL-CTRL-5M-v2 (MNQ-SWEEP-IFVG-v2-TV, RESEARCH export integrity only). See src/research/sweep_ifvg_tv_hooks.py."""
from src.research import sweep_ifvg_tv_hooks as H


def signals_from_export(rows):
    return rows


def compare(rows):
    return H.research_export(rows, "TV-NQ-SX-REPL-CTRL-5M-v2", "replication", "CONTROLS")
