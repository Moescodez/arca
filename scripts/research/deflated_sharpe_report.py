#!/usr/bin/env python3
"""Deflated Sharpe report for one return series, read-only (src/research/deflated_sharpe.py).

    .venv/bin/python scripts/research/deflated_sharpe_report.py RETURNS_FILE --family-trials 12 [--programme] [--sr-variance V]

RETURNS_FILE: one number per line (per-trade R or per-period returns), or a JSON list, or a JSON object with "returns".
--programme adds the programme-wide count of registered trials (read-only from the registry) as an upper-bound N.
Nothing is written. Existing research reports and frozen protocols are not changed.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.research import deflated_sharpe as D  # noqa: E402


def load_returns(path: Path) -> list:
    text = path.read_text().strip()
    if text.startswith("[") or text.startswith("{"):
        data = json.loads(text)
        data = data["returns"] if isinstance(data, dict) else data
        return [float(x) for x in data]
    return [float(line) for line in text.splitlines() if line.strip()]


def programme_trials() -> int:
    from src.research import experiment_registry as registry   # read-only: counts registrations
    return int(registry.registry_multiple_testing()["registered_trials"])


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("returns", type=Path)
    ap.add_argument("--family-trials", type=int, required=True, help="registered trials in this study's family")
    ap.add_argument("--programme", action="store_true", help="also report at the programme-wide registered count")
    ap.add_argument("--sr-variance", type=float, default=None, help="cross-trial Sharpe variance if measured")
    args = ap.parse_args(argv)
    counts = {"family": args.family_trials}
    if args.programme:
        counts["programme_upper_bound"] = programme_trials()
    print(json.dumps(D.report_at_counts(load_returns(args.returns), counts, args.sr_variance), indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
