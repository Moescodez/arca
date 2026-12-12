"""scripts/gold/imom_v1.py end to end on synthetic minutes: engines, analysis, run bookkeeping and verification.

No market data, registry write or evidence directory is touched: inputs, the output directory and the registry calls
are replaced for the test.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/gold"))

import imom_v1 as runner  # noqa: E402
from src.backtest.gold.session_engine import ET, at, ticks  # noqa: E402

SESSIONS = ([d.date().isoformat() for d in pd.bdate_range("2019-01-02", "2019-02-12")] +
            [d.date().isoformat() for d in pd.bdate_range("2021-01-04", "2021-02-12")])


def synthetic(contract_prefix, seed, vol=400.0):
    rng = np.random.default_rng(seed)
    rows, price = [], 1500.0
    for s in SESSIONS:
        for k in range(8 * 60, 14 * 60):
            hhmm = f"{k // 60:02d}:{k % 60:02d}"
            o = price
            price = max(100.0, price + rng.normal(0, 0.6))
            rows.append({"ts_ns": at(s, hhmm, ET), "session": s, "contract": f"{contract_prefix}G9", "open": ticks(o),
                         "high": ticks(max(o, price) + 0.1), "low": ticks(min(o, price) - 0.1), "close": ticks(price), "volume": vol})
    frame = pd.DataFrame(rows)
    table = pd.DataFrame({"session": SESSIONS, "contract": f"{contract_prefix}G9", "roll_event": False, "early_close": False})
    return frame, table


def test_runner_end_to_end_on_synthetic_minutes(tmp_path, monkeypatch):
    gc, mgc = synthetic("GC", 1), synthetic("MGC", 1)                 # same path: MGC tracks GC
    out = {"gc": gc, "mgc": mgc}
    excluded = set(runner.ir.ImomRule().excluded)
    evaluation = [s for s in SESSIONS if s not in excluded and s != SESSIONS[0]]
    monkeypatch.setattr(runner, "OUT", tmp_path)
    monkeypatch.setattr(runner, "ROOT", tmp_path.parent)
    monkeypatch.setattr(runner, "inputs", lambda: (out, evaluation))
    plan = {"synthetic": True}
    monkeypatch.setattr(runner, "build_plan", lambda: plan)
    recorded = []
    monkeypatch.setattr(runner.registry, "record_experiment_outcome", lambda **kw: recorded.append(kw))
    monkeypatch.setattr(runner.registry, "read_registry", lambda: [])
    (tmp_path / "registration.json").write_text(json.dumps(plan))
    (tmp_path / "registration.sha256").write_text(runner.sha(tmp_path / "registration.json") + "\n")

    runner.run("2026-11-06")
    res = json.loads((tmp_path / "results.json").read_text())
    assert res["stage_R"]["eligible"] > 0 and res["stage_P"]["eligible"] > 0
    assert res["stage_P"]["executed"] > 0 and res["stage_P"]["verdict"] in ("INSUFFICIENT_SAMPLE", "INSUFFICIENT_EXECUTION")
    assert res["stage_R"]["verdict"] == "INSUFFICIENT_SAMPLE"
    assert set(res["secondary"]) >= {"S1_slope_P", "S2_eta_gross_P", "S3_strict_post_online", "holm_S1_S3", "S9_gc_mgc_sign_agreement"}
    assert res["secondary"]["S9_gc_mgc_sign_agreement"]["agree"] == res["secondary"]["S9_gc_mgc_sign_agreement"]["sessions"]
    assert recorded and recorded[0]["strategy_id"] == runner.spec.TRIAL
    trades = pd.read_csv(tmp_path / "trades.csv")
    assert set(trades.arm) == {"A_proxy", "B_mgc", "B_frozen"} and (trades.quantity == 1).all()

    assert runner.verify() == 0
    assert json.loads((tmp_path / "verification.json").read_text())["verified"]


def test_wrapper_normalizes_only_the_plan_types():
    import imom_v1_run as wrapper
    plan = runner.build_plan()
    assert plan != json.loads(json.dumps(plan, sort_keys=True, default=str))          # the registered defect: tuples vs lists
    assert wrapper.normalized(plan) == json.loads(json.dumps(plan, sort_keys=True, default=str))
    assert wrapper.normalized(wrapper.normalized(plan)) == wrapper.normalized(plan)
