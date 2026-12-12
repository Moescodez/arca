"""Register QQQ-PATTERNS-MTF-v1 (one registration per timeframe; each covers its pattern cells). Append-only.

    .venv/bin/python scripts/research/qqq_patterns_mtf_register.py [--apply]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.research import experiment_registry as REG  # noqa: E402

SPEC = ROOT / "docs/research/qqq_patterns_mtf/SPEC_v1.json"


def entries():
    h = hashlib.sha256(SPEC.read_bytes()).hexdigest()
    if h != (SPEC.parent / "SPEC_v1.sha256").read_text().split()[0]:
        raise SystemExit("spec hash differs")
    spec = json.loads(SPEC.read_text())
    out = []
    for tf in spec["timeframes"]:
        out.append({"hypothesis": f"{spec['question']} Timeframe {tf}; one cell per pattern; primary window 2y; Holm across all primary cells x 2 tests.",
                    "strategy_id": f"QQQ-PATTERNS-MTF-v1-{tf}", "spec_sha256": h,
                    "parameters": {"timeframe": tf, "patterns": spec["patterns"], "windows": spec["windows"], "plan_sha256": h,
                                   "pre_registration_reads": "none for this study (QQQ bars not opened; 2026 not yet downloaded)"},
                    "instrument": "QQQ", "timeframe": tf,
                    "partition": "development/exploration: QQQ 2024-11-04..2026-01-02 consumed (index); 2026-01-05..2026-11-26 released by owner for QQQ pattern exploration (QQQ-2026-PATTERN-EXPLORATION-RELEASE-1)",
                    "status": "REGISTERED_BEFORE_BARS", "timestamp": "2026-11-28T00:00:00+00:00", "source": "docs/research/qqq_patterns_mtf/SPEC_v1.json"})
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(); ap.add_argument("--apply", action="store_true"); a = ap.parse_args(argv)
    rows = entries()
    have = {r.get("strategy_id") for r in REG.read_registry()}
    if any(e["strategy_id"] in have for e in rows):
        raise SystemExit("already registered")
    if not a.apply:
        print(json.dumps([{k: e[k] for k in ("strategy_id", "status", "partition")} for e in rows], indent=1)); return 0
    for e in rows:
        if not REG.register_experiment(**e):
            raise SystemExit(f"not written: {e['strategy_id']}")
    print("written", [e["strategy_id"] for e in rows]); return 0


if __name__ == "__main__":
    raise SystemExit(main())
