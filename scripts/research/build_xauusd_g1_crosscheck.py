#!/usr/bin/env python3
"""Build TV-XAUUSD-G1-CROSSCHECK-v1 (registered 2026-11-16 before any XAUUSD signal): the ARCA reference from the
verified G1 logic on DATA-MASSIVE_FX-XAUUSD-v2, and the TradingView Pine derived from the MGC G1 template.

    .venv/bin/python scripts/research/build_xauusd_g1_crosscheck.py

Rows dated after 2025-12-31 are dropped while reading; no 2026 price is used. Exploratory, signals only.
"""
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import pandas as pd  # noqa: E402
from src.research import g1_parity as gp  # noqa: E402
from src.backtest.gold.session_engine import ET, at  # noqa: E402

SPEC = ROOT/'src/research/pine/tv_xauusd_g1_crosscheck_v1.spec.json'
DATA = ROOT/'data/historical/massive_fx/XAUUSD/derived/XAUUSD_1m.csv.gz'
DATA_SHA = '1a51a93e3def32f2c88772bd62b82842dd7eb04103cb401c78c060c954eb94d3'
TEMPLATE = ROOT/'src/research/pine/arca_g1_tv_parity_v1.template.pine'
PINE = ROOT/'src/research/pine/arca_g1_xauusd_crosscheck_v1.pine'
REF = ROOT/'src/research/pine/arca_g1_xauusd_crosscheck_v1.reference.json'
LAST = '2025-12-31'
MIN = 60_000


def gap_ok(ts: list[int], a: int, b: int) -> bool:
    """session_engine.Market.coverage_ok on ms timestamps: >= 98% of minutes in [a, b) and no gap > 5 minutes."""
    inside = [t for t in ts if a <= t < b]
    expected = (b - a) // MIN
    if expected <= 0 or len(inside) / expected < 0.98:
        return False
    edges = [a - MIN, *inside, b]
    return max((y - x) // MIN - 1 for x, y in zip(edges, edges[1:])) <= 5


def main() -> int:
    if hashlib.sha256(DATA.read_bytes()).hexdigest() != DATA_SHA:
        raise SystemExit('XAUUSD dataset differs from its admission')
    spec_sha = hashlib.sha256(SPEC.read_bytes()).hexdigest()
    parts = [c[c.session <= LAST] for c in pd.read_csv(DATA, usecols=['session', 'ts_ms', 'high', 'low', 'close'], chunksize=200_000)]
    frame = pd.concat(parts).rename(columns={'ts_ms': 'ms'})
    frame = frame[frame.session >= '2024-11-11']
    eligible, excluded = [], []
    for s, g in frame.groupby('session', sort=True):
        if s < '2025-01-01':
            continue
        a, b = at(s, '18:00', ET, -1) // 10**6, at(s, '08:15', ET) // 10**6
        (eligible if gap_ok(sorted(g.ms.tolist()), a, b) else excluded).append(s)
    out = gp.run_logic(frame, set(eligible), spot=True)
    counts = {}
    for v in out['decisions'].values():
        counts[v] = counts.get(v, 0) + 1
    ref = {'id': 'TV-XAUUSD-G1-CROSSCHECK-v1', 'kind': 'research_trial', 'spec_sha256': spec_sha, 'data_sha256': DATA_SHA,
           'last_session_read': LAST, 'eligible_sessions': eligible, 'gap_rule_excluded': excluded, 'arca_decisions': counts,
           'signals': [{k: v for k, v in x.items() if k != 'causal'} | {'causal': x['causal']} for x in out['signals']],
           'causal_problems': gp.causal_check(out['signals'])}
    t = TEMPLATE.read_text()
    swaps = [
        ('// TV-MGC-G1-PARITY-v1. ENGINEERING VERIFICATION ONLY, not a strategy trial: G1 stays CLOSED_NO_TIMING_EDGE.',
         '// TV-XAUUSD-G1-CROSSCHECK-v1. EXPLORATORY CROSS-CHECK, signals only (registered trial): G1 stays CLOSED_NO_TIMING_EDGE;\n'
         '// spot XAUUSD is not a substitute for MGC. Same G1 logic as TV-MGC-G1-PARITY-v1 (tick 0.10 in price terms).'),
        ('strategy("ARCA G1 TV parity v1"', 'strategy("ARCA G1 XAUUSD crosscheck v1"'),
        ('commission_type=strategy.commission.cash_per_contract, commission_value=0.96,', 'commission_type=strategy.commission.cash_per_contract, commission_value=0,'),
        ('// ARCA\'s G1 sessions for 2025 minus its GAP_RULE exclusions (roll and early-close sessions were never eligible).',
         '// ARCA\'s XAUUSD 2025 sessions passing the G1 gap rule on DATA-MASSIVE_FX-XAUUSD-v2 minutes.'),
        ('bool validChart = syminfo.root == "MGC" and', 'bool validChart = syminfo.ticker == "XAUUSD" and'),
        ('        // session_engine._atr: true range uses the prior session\'s last close only when both share a contract.\n'
         '        bool same = not na(prevClose) and prevContract != "" and prevContract == sContract',
         '        // Spot has no contracts: the prior session\'s last close always counts in the true range.\n'
         '        bool same = not na(prevClose)'),
    ]
    for a, b in swaps:
        if t.count(a) != 1:
            raise SystemExit(f'template changed; cannot derive: {a[:50]}')
        t = t.replace(a, b)
    PINE.write_text(t.replace('/*ELIGIBLE*/', ', '.join(s.replace('-', '') for s in eligible)).replace('/*COUNT*/', str(len(eligible))))
    ref['pine_sha256'] = hashlib.sha256(PINE.read_bytes()).hexdigest()
    REF.write_text(json.dumps(ref, indent=1))
    print(json.dumps({'eligible': len(eligible), 'gap_excluded': len(excluded), 'decisions': counts, 'signals': len(out['signals']),
                      'causal_problems': len(ref['causal_problems']), 'pine_sha256': ref['pine_sha256']}))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
