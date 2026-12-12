"""GOLD-IMOM-SPEC-v1 draft: consistency with the frozen partitions, calendar and costs. Reads no bars."""

from __future__ import annotations

import math

import pandas as pd

from src.backtest.gold import hist_specs, imom_spec as m
from src.backtest.gold.hist_calendar import excluded_sessions
from src.backtest.gold.registry_events import digest
from src.backtest.gold.specs import COSTS
from src.research import experiment_registry as registry


def test_approved_content_is_the_draft():
    assert m.STATUS == "APPROVED" and m.SPEC["status"] == "APPROVED"
    assert m.SPEC["broker_execution_enabled"] is False
    draft = {**m.SPEC, "status": m.DRAFT_STATUS}
    assert digest({"source": m.SOURCE, "spec": draft}) == m.DRAFT_SHA256


def test_registered_at_most_once():
    regs = [r for r in registry.read_registry() if r.get("event_type") == "experiment_registration" and r.get("strategy_id") == m.TRIAL]
    assert len(regs) <= 1


def test_stages_sit_inside_the_validation_partition_and_never_2026():
    lo, hi = hist_specs.PARTITIONS["validation"]
    for a, b in list(m.STAGES.values()) + list(m.STAGE_R_SPLIT.values()) + [m.STRICT_POST_ONLINE]:
        assert lo <= a <= b <= hi and not b.startswith("2026")
    assert m.STAGES["R_replication"][1] < m.STAGES["P_post_publication"][0]
    assert m.STAGE_R_SPLIT["inside_paper_sample"][1] == "2020-05-01"          # the paper's last observation
    assert m.STRICT_POST_ONLINE[0] == "2021-05-04"                            # the article's online date


def test_calendar_counts_match_the_holiday_rule():
    def eligible(a, b):
        return len(pd.bdate_range(a, b)) - len(excluded_sessions(a, b))
    assert eligible(*m.STAGES["R_replication"]) == 495
    assert eligible(*m.STAGE_R_SPLIT["inside_paper_sample"]) == 331
    assert eligible(*m.STAGE_R_SPLIT["after_paper_sample"]) == 164
    assert eligible(*m.STAGES["P_post_publication"]) == 952
    assert eligible(*m.STRICT_POST_ONLINE) == 869


def test_costs_match_the_frozen_table():
    base = COSTS["round_turn_usd"]["base"] + 2 * COSTS["slippage_ticks_per_side"]["base"] * 1.0
    stress = COSTS["round_turn_usd"]["stress"] + 2 * COSTS["slippage_ticks_per_side"]["stress"] * 1.0
    assert (round(base, 2), round(stress, 2)) == (3.92, 6.50)
    assert round(stress - base, 2) == 2.58                                    # the STRESS_PER_CONTRACT used by earlier gold runs


def test_break_even_ranges_follow_from_the_stated_inputs():
    prices, moves_bp = (1393, 1770, 1799, 1800, 1941, 2386), (7, 10, 14)
    pts = [p * b / 1e4 for p in prices for b in moves_bp]
    rho_base = [3.92 / (10 * e) for e in pts]
    rho_stress = [6.50 / (10 * e) for e in pts]
    gross = [10 * r * e for e in pts for r in (0.05, math.sqrt(0.0008))]
    assert (round(min(rho_base), 2), round(max(rho_base), 2)) == (0.12, 0.40)
    assert (round(min(rho_stress), 2), round(max(rho_stress), 2)) == (0.19, 0.67)
    assert round(min(gross), 2) == 0.28 and round(max(gross), 2) == 1.67 and max(gross) < COSTS["round_turn_usd"]["base"]


def test_stop_keeps_one_contract_under_the_frozen_cap_through_2024_prices():
    for price in (1250, 1800, 2400, 2800):
        assert m.STOP_FRACTION * price * 10 + 3.92 <= 250


def test_spec_hash_is_stable():
    assert m.spec_sha256() == m.spec_sha256() and len(m.spec_sha256()) == 64
