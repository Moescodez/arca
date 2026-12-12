"""Register QQQ-SUPPORT-BREAK-v1 (one registration per level family x question). Append-only."""
from __future__ import annotations
import argparse, hashlib, json, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.research import experiment_registry as REG  # noqa: E402
SPEC = ROOT / "docs/research/qqq_support_break/SPEC_v2_TV.json"


def main(argv=None):
    ap = argparse.ArgumentParser(); ap.add_argument("--apply", action="store_true"); a = ap.parse_args(argv)
    h = hashlib.sha256(SPEC.read_bytes()).hexdigest()
    if h != (SPEC.parent / "SPEC_v2_TV.sha256").read_text().split()[0]:
        raise SystemExit("spec hash differs")
    spec = json.loads(SPEC.read_text()); have = {r.get("strategy_id") for r in REG.read_registry()}
    rows = []
    for sid in spec["registry_ids"]:
        if sid in have:
            raise SystemExit(f"already registered {sid}")
        rows.append({"hypothesis": spec["question"] + f" Registration {sid.split('TV-')[1]}.", "strategy_id": sid, "spec_sha256": h,
                     "parameters": {"plan_sha256": h, "pre_registration_reads": "QQQ bars read by phases 1-2; no level, touch, feature or outcome computed; VIX flags not yet extracted from TradingView"},
                     "instrument": "QQQ (+ VIX context)", "timeframe": "5m/1h/1D", "status": "REGISTERED_BEFORE_BARS",
                     "partition": "exploration: QQQ 2024-11-04..2026-11-26 (consumed by phases 1-2; 2026 under owner release); model time split at 2026-01-01; proof only forward",
                     "timestamp": "2026-11-29T00:00:00+00:00", "source": "docs/research/qqq_support_break/SPEC_v1.json"})
    if not a.apply:
        print([r["strategy_id"] for r in rows]); return 0
    for r in rows:
        if not REG.register_experiment(**r):
            raise SystemExit("not written")
    print("written", len(rows)); return 0


if __name__ == "__main__":
    raise SystemExit(main())
