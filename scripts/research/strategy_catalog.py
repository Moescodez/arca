"""Generate the strategy test catalog as a VIEW of the existing registry, TradingView packages and imported runs.

Writes docs/research/STRATEGY_TEST_CATALOG.md. It creates no registry and rewrites no verdict.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/strategy_catalog.py
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.research.experiment_registry import read_registry  # noqa: E402

OUT = ROOT / "docs/research/STRATEGY_TEST_CATALOG.md"


def main() -> int:
    rows = read_registry()
    regs, verdicts, tv_runs = defaultdict(list), {}, defaultdict(list)
    for r in rows:
        if r.get("event_type") == "experiment_registration":
            regs[str(r.get("strategy_id"))].append(r)
        elif r.get("event_type") == "experiment_disposition":
            d = r.get("disposition") or r.get("status") or (r.get("outcome") or {}).get("status")
            if r.get("strategy_id"):
                verdicts[str(r["strategy_id"])] = str(d)[:60]
        elif r.get("event_type") == "research_decision" and str(r.get("name", "")).startswith("TV-RUN-"):
            tv_runs[(r.get("payload") or {}).get("package")].append(r)
    lines = [f"# Strategy test catalog (generated {datetime.now(timezone.utc).date()} from the registry; a view, not a registry)", "",
             f"Registry: {len(rows)} events, {sum(len(v) for v in regs.values())} registrations, {len(regs)} strategy IDs. "
             "Regenerate with `scripts/research/strategy_catalog.py`. Verdicts are quoted from dispositions; nothing is rewritten.", "",
             "## TradingView packages and imported runs", "",
             "| Package | Strategy | Symbol | TF | Dates | Costs (per side, slippage) | Pine sha | Fingerprint | TradingView status | Trades / net (label) |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for p in sorted((ROOT / "tradingview/packages").glob("*.json")):
        k = json.loads(p.read_text())
        runs = tv_runs.get(k["package_id"], [])
        status = "imported" if runs else "ready for operator (not run)"
        res = "; ".join(f"{(r['payload'] or {}).get('trades')} / ${(r['payload'] or {}).get('net_usd', 0):,.0f}" for r in runs) or "—"
        lines.append(f"| {k['package_id']} | {k['strategy_id']} | {k['symbol'][:40]} | {k['timeframe']} | {k['start']}..{k['end']} | "
                     f"${k['commission_per_contract_per_side']}, {k['slippage_ticks']} tick | `{k['pine_sha256'][:10]}` | `{k['fingerprint'][:10]}` | "
                     f"{status} | {res} |")
    lines += ["", "## Registered studies since 2026-11-01 (most recent first)", "",
              "| Strategy / study ID | Instrument | Timeframe | Partition | Registrations | Disposition |", "|---|---|---|---|---|---|"]
    recent = [(max(str(x.get('recorded_at', '')) for x in v), sid, v) for sid, v in regs.items()]
    for when, sid, v in sorted(recent, reverse=True):
        if when < "2026-11-01":
            continue
        r = v[-1]
        lines.append(f"| {sid} | {str(r.get('instrument'))[:28]} | {r.get('timeframe')} | {str(r.get('dataset_partition'))[:60]} | {len(v)} | "
                     f"{verdicts.get(sid, '—')} |")
    lines += ["", f"Older registrations: {sum(1 for w, _, _ in recent if w < '2026-11-01')} strategy IDs (query the registry)."]
    OUT.write_text("\n".join(lines) + "\n")
    print(OUT.relative_to(ROOT), len(lines), "lines")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
