"""Preregister the frozen 30-cell native M2K sizing experiment."""

from __future__ import annotations

from src.backtest.tradingview_m2k_sizing_spec import DEVELOPMENT_PARTITION, build_specs
from src.research.experiment_registry import register_experiment


def register() -> dict[str, int]:
    specs = build_specs()
    added = 0
    for spec in specs:
        added += register_experiment(
            hypothesis=(
                "Native M2K sizing may improve account survival for the two frozen RTY ORB15 "
                "entry methods without changing their signals or exits"
            ),
            strategy_id=spec["strategy_id"],
            spec_sha256=spec["spec_sha256"],
            parameters=spec,
            instrument="M2K",
            timeframe=f"{spec['entry_timeframe_minutes']}min",
            partition=DEVELOPMENT_PARTITION,
            status="PREREGISTERED_DEVELOPMENT_SIZING",
            timestamp=spec["frozen_at"],
            outcome=None,
            source="tradingview/pine/thesisforge_m2k_sizing_v1.pine",
        )
    return {"declared": len(specs), "added": added}


if __name__ == "__main__":
    print(register())
