"""Workflow hook for the LEVEL-DEPLETION v2 (placebo) selftest preset (TV5-v1 §F step 2). See src/research/level_depletion_tv_hooks.py."""
from src.research import level_depletion_tv_hooks as H


def signals_from_export(rows):
    return rows


def compare(rows):
    return H.selftest(rows, "SELFTEST_v2.json")
