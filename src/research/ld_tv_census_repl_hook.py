"""Workflow hook (preset parity module) for the LEVEL-DEPLETION-TV5-v1 replication census. See src/research/level_depletion_tv_hooks.py."""
from src.research import level_depletion_tv_hooks as H


def signals_from_export(rows):
    return rows


def compare(rows):
    return H.census_replication(rows)
