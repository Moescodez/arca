"""Workflow hook for preset TV-ES-MOMVOL-CENSUS-5M-v1 (registered census). See src/research/momvol_census_hooks.py."""
from src.research import momvol_census_hooks as H


def signals_from_export(rows):
    return rows


def compare(rows):
    return H.census(rows)
