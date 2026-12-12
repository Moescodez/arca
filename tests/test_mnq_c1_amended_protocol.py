"""Amended protocol A1 must apply its own evidence rules and keep C1's previous-session logic intact."""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location("freeze_a1", ROOT / "scripts/freeze_mnq_c1_amended_protocol.py")
a1 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(a1)


def tiers(**overrides):
    found = {key: {"tier": tier} for key, (_, tier, _) in a1.SOURCES.items()}
    for key, tier in overrides.items():
        found[key]["tier"] = tier
    return found


def test_every_exception_meets_its_admission_rule():
    assert a1.check_exceptions(tiers()) == []


def test_one_broker_alone_cannot_establish_a_schedule():
    problems = a1.check_exceptions(tiers(KIBOT_CALENDAR="X"))
    assert any(p.startswith("2024-01-15") for p in problems)


def test_a_retrospective_pair_is_not_enough():
    assert any(p.startswith("2024-05-27") for p in a1.check_exceptions(tiers(PGM_MEMORIAL="T3r")))


def test_trade_date_identity_needs_exchange_evidence():
    assert any("F2" in p for p in a1.check_exceptions(tiers(CME_MSN12_04_23="T3r")))


def test_calendar_shape_and_previous_sessions():
    rows = {r["date"]: r for r in a1.build_calendar()}
    assert len(rows) == 258
    assert sum(r["schedule_type"] == "regular" for r in rows.values()) == 246
    assert rows["2024-03-29"]["scheduled_session"] is False
    assert rows["2024-04-01"]["previous_scheduled_session"] == "2024-03-28"
    assert rows["2024-01-16"]["previous_scheduled_session"] == "2024-01-12"
    assert rows["2024-07-05"]["previous_scheduled_session"] == "2024-07-03"
    assert rows["2024-07-03"]["expected_rth_minutes"] == 225 and rows["2024-07-03"]["rth_interval_et"] == "09:30-13:14 starts"
    assert all(r["expected_rth_minutes"] == 0 for r in rows.values() if not r["scheduled_session"])
