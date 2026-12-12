"""ARCA OPTIONS scan (research only; no orders).

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/arca_options_scan.py [--tickers XLV NVDA ...] [--journal]

Writes one content-addressed scan receipt under reports/arca_options/scans/. With --journal and a live US options
session, appends every QUALIFIED idea to data/journal/arca_options_ideas.jsonl (hash-chained). With the market closed it
runs in PREPARATORY mode: everything is fetched and checked, nothing can qualify and nothing is journaled.
Rules: src/research/arca_options_scan.py (arca_options_scan_v1). Needs Yahoo hosts reachable.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.research import arca_options_scan as S  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--tickers", nargs="*", default=list(S.UNIVERSE))
    ap.add_argument("--journal", action="store_true", help="append QUALIFIED ideas (live session only)")
    args = ap.parse_args(argv)
    scan = S.run_scan(args.tickers)
    path = S.write_scan(scan)
    journaled = S.journal_qualified(scan) if args.journal and scan["market_session"] == "open" else []
    for ticker, row in scan["tickers"].items():
        d = row["direction"]
        print(f"{ticker:5} {str(d['direction'] or 'none'):8} {'WAIT ' if d['wait'] else ''}{d['reason'][:110]}")
        for horizon, idea in row["ideas"].items():
            p = idea.get("pricing") or {}
            print(f"      {horizon:9} {idea['verdict']:12} {idea.get('expiration', '')} "
                  f"{(idea.get('long') or {}).get('strike', '')}/{(idea.get('short') or {}).get('strike', '')} "
                  f"debit {p.get('natural_debit', '')} maxloss ${p.get('max_loss_usd', '')} maxgain ${p.get('max_gain_usd', '')} | "
                  + "; ".join(idea.get("reasons", []))[:160])
    print(json.dumps({"scan": str(path.relative_to(ROOT)), "mode": scan["mode"], "verdicts": scan["verdict_counts"],
                      "qualified_ranked": scan["qualified_ranked"], "journaled": len(journaled),
                      "journal_chain": S.verify_journal()["status"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
