"""Record QQQ-INDICATORS-MTF-v1 outcomes (14 part B rule x side, 1 part A) and the disposition. Append-only.
Owner 2026-11-29: "write the registry entries and commit it"."""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.backtest.gold import registry_events as EV  # noqa: E402
from src.research import experiment_registry as REG  # noqa: E402

RES = ROOT / "reports/research/qqq_indicators_mtf_v1/RESULT.json"
SPEC = ROOT / "docs/research/qqq_indicators_mtf/SPEC_v1.json"
sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
KEYS = ("events", "target_first_rate", "twin_target_first_rate", "mean_net_R", "mean_stress_R", "twin_mean_net_R",
        "excess_net_R", "holm_R", "holm_hit", "verdict", "qualifies_v2_economics")


def main() -> int:
    if not sha(RES).startswith("b500e62c852c129b"):
        raise SystemExit("RESULT.json changed since verification")
    r, h = json.loads(RES.read_text()), sha(SPEC)
    if r["spec_sha256"] != h:
        raise SystemExit("spec mismatch")
    cells = r["cells"]
    for rule in ("VWAP_CROSS", "VWAP_BAND_BREAKOUT", "VWAP_BAND_REENTRY", "SMA20_CROSS", "EMA200_CROSS", "RSI_DIVERGENCE", "VOLUME_SPIKE"):
        for side in ("LONG", "SHORT"):
            prim = {k.split("|")[1]: {x: v.get(x) for x in KEYS} for k, v in cells.items()
                    if k.startswith("2y|") and k.endswith(f"|{rule}|{side}")}
            verdicts = {v["verdict"] for v in prim.values()}
            status = "ACCURACY_ONLY" if "ACCURACY_ONLY" in verdicts else ("NO_INFORMATION" if "NO_INFORMATION" in verdicts else "INSUFFICIENT_SAMPLE")
            REG.record_spec_experiment_outcome(strategy_id=f"QQQ-INDICATORS-MTF-v1-{rule}-{side}", spec_sha256=h,
                outcome={"window": "2y primary", "by_timeframe": prim, "result_sha256": sha(RES)}, status=status,
                source="reports/research/qqq_indicators_mtf_v1/RESULT.json", recorded_at="2026-11-29")
    lead = r["part_a"]["5m|RISING_WEDGE|RSI_DIVERGENCE_ALIGNED"]
    REG.record_spec_experiment_outcome(strategy_id="QQQ-INDICATORS-MTF-v1-PART-A", spec_sha256=h,
        outcome={"pairs_tested": r["holm_family_A"], "holm_survivors": {"5m|RISING_WEDGE|RSI_DIVERGENCE_ALIGNED": lead},
                 "status_note": "descriptive only: phase-1 outcomes were already seen", "result_sha256": sha(RES)},
        status="DESCRIPTIVE_RECORDED", source="reports/research/qqq_indicators_mtf_v1/RESULT.json", recorded_at="2026-11-29")
    EV.record("research_decision", "QQQ-INDICATORS-MTF-v1-DISPOSITION-1", {
        "instrument": "QQQ", "spec_sha256": h, "result_sha256": sha(RES), "freeze_commit": "33c41795",
        "conclusion": "No indicator is a profitable QQQ entry after costs and against matched random entries. 0 CANDIDATE, 7 ACCURACY_ONLY (VWAP band re-entry and VWAP cross on 5m/15m: higher target-first rate than random, net R <= 0). 1h EMA200 and volume-spike shorts were profitable but not better than random shorts. Part A: aligned RSI divergence worsens 5m rising-wedge shorts (descriptive).",
        "consumed": "QQQ 2024-11-04..2026-11-26 for these indicator rules with the 1 ATR / 2 ATR / 24-bar bracket",
        "not_tested": "X Trend (protected; only its 200 EMA tested), Area of Interest Identifier (protected)",
        "not_permitted": "retuning stops, targets, horizons or thresholds on these data",
        "next_optional": "forward shadow on new QQQ sessions from 2026-11-30 for 5m VWAP band re-entry long (needs registration and a forward-data plan)",
        "write_up": "docs/research/qqq_indicators_mtf/RESULT_v1.md", "owner_approval": "2026-11-29: 'write the registry entries and commit it'"},
        source="docs/research/qqq_indicators_mtf/RESULT_v1.md")
    print("written")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
