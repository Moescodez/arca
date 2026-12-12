"""Workflow hook for TV-NQ-LD-DISCOVERY-5M-v1 (research trial): export integrity only. See src/research/level_depletion_tv_hooks.py."""
from src.research import level_depletion_tv_hooks as H


def signals_from_export(rows):
    return rows


def compare(rows):
    return H.discovery_export_check(rows)
