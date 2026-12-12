"""Workflow hook for the VOLMAN census_w1 preset. See src/research/volman_tv_hooks.py."""
from src.research import volman_tv_hooks as H


def signals_from_export(rows):
    return rows


def compare(rows):
    return H.census(rows, "W1")
