"""The long-side B3 test must bind its calendar from metadata alone, stay outside reserved windows, and decide by its frozen rule."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import run_b3_long_earlier_window as study  # noqa: E402


def test_calendar_comes_from_admission_metadata():
    cal = study.binding()
    assert len(cal["scheduled_sessions"]) == 90 and len(cal["admitted_sessions"]) == 83
    assert cal["warmup_sessions"][-1] == "2024-12-02" and cal["evaluation_sessions"][0] == "2024-12-03"
    assert len(cal["evaluation_sessions"]) == 63 and cal["roll_sessions"] == ["2024-12-17"]
    assert {"2025-01-30", "2025-01-31", "2024-11-29"} <= {x["session"] for x in cal["excluded_sessions"]}
    assert "2025-01-09" in cal["closed_sessions"] and "2025-01-09" not in cal["scheduled_sessions"]


def test_window_avoids_reserved_and_development_partitions():
    days = study.binding()["scheduled_sessions"]
    assert days[0] > "2024-10-25"  # MNQ-C1's reserved window, MNQ and MES, ends 2024-10-25
    assert days[-1] < "2025-03-17"  # MES-B3's development binding starts 2025-03-17


def test_decision_rule():
    assert study.decide({"trades": 14, "net": 900.0}, 0.01) == "INSUFFICIENT_SAMPLE"
    assert study.decide({"trades": 21, "net": 900.0}, 0.05) == "SUPPORTED"
    assert study.decide({"trades": 21, "net": 900.0}, 0.051) == "NOT_SUPPORTED"
    assert study.decide({"trades": 21, "net": -10.0}, 0.01) == "NOT_SUPPORTED"  # beating random while losing money is not support


def test_spec_is_stable_and_serialisable():
    assert json.dumps(study.spec()) == json.dumps(study.spec())
    assert study.spec()["null"]["matching"]["direction"] == "long"
