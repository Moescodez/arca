#!/usr/bin/env python3
"""ORB owner Pine parity check: engineering verification, not a trial (owner-approved 2026-11-17).

    .venv/bin/python scripts/tradingview/orb_owner_parity.py reference          # writes the reference from saved results
    .venv/bin/python scripts/tradingview/orb_owner_parity.py compare EXPORT.csv  # reconciles an owner-exported List of trades

- **The reference** is T3_ORB_OWNER_A's saved Mode A ledger (campaign ARCA-STRATEGY-INTEL-20261116, 28 trades). It is
  read from disk; no new Python backtest is run.
- **The export** is TradingView's Strategy Tester "List of trades" CSV for `tradingview/pine/arca_orb_owner_v1.pine` on
  CME_MINI:MNQ1!, 5m, RTH, 2025-03-17..2026-01-02, with the chart timezone set to America/New_York.
- **Reconciliation order:**
  1. signals (decision time, direction, stop, target);
  2. fills (entry and exit price and reason);
  3. economics (per-trade P&L).

  A difference is reported, never "fixed" by changing either strategy.
"""
from __future__ import annotations

import csv
import hashlib
import json
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SAVED = ROOT/'reports/futures/claude_research/strategy_intel_20261116/T3_ORB_OWNER_A/results.json'
OUT = ROOT/'reports/tradingview_packets/orb_owner_parity_v1'
PINE = ROOT/'tradingview/pine/arca_orb_owner_v1.pine'
RECEIPT = re.compile(r'^ORBO (?P<side>[LS])\|sig=(?P<sig>\d{12})\|stop=(?P<stop>[-\d.]+)\|tgt=(?P<tgt>[-\d.]+)\|rr=(?P<rr>[-\d.]+)\|touch=(?P<touch>\d+)$')
TOL = 1e-6


def sig_key(iso: str) -> str:
    return datetime.fromisoformat(iso).strftime('%Y%m%d%H%M')


def reference() -> dict:
    r = json.loads(SAVED.read_text())
    sigs = [{'sig': sig_key(d['signal_time']), 'direction': d['direction'], 'stop': d['stop'], 'limit': d['limit'], 'target': d['target_price'],
             'rr': d['initial_rr'], 'touches': d.get('retest_touches'), 'disposition': d['disposition']} for d in r['decisions_mode_a']]
    trades = [{'sig': sig_key(t['signal_time']), 'direction': t['direction'], 'entry_time': t['entry_time'], 'entry': t['entry'],
               'exit_time': t['exit_time'], 'exit': t['exit'], 'exit_reason': t['exit_reason'], 'net_pnl': t['net_pnl']} for t in r['ledger_mode_a']]
    ref = {'source': str(SAVED.relative_to(ROOT)), 'source_sha256': hashlib.sha256(SAVED.read_bytes()).hexdigest(),
           'pine_sha256': hashlib.sha256(PINE.read_bytes()).hexdigest(), 'signals': sigs, 'trades': trades,
           'no_trade_counts': r.get('no_trade_setups'), 'kind': 'ENGINEERING_PARITY_NOT_A_TRIAL'}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT/'reference.json').write_text(json.dumps(ref, indent=1))
    return ref


def parse_export(path: Path) -> list[dict]:
    rows = list(csv.DictReader(path.open(encoding='utf-8-sig')))
    need = {'Trade number', 'Type', 'Date and time', 'Signal', 'Price USD', 'Net PnL USD'}
    missing = need - set(rows[0] if rows else [])
    if missing:
        raise SystemExit(f'Export lacks columns {sorted(missing)}; nothing compared')
    by = {}
    for row in rows:
        by.setdefault(row['Trade number'], []).append(row)
    out = []
    for n, rs in by.items():
        entry = next(x for x in rs if x['Type'].lower().startswith('entry'))
        exit_ = next((x for x in rs if x['Type'].lower().startswith('exit')), None)
        m = RECEIPT.match(entry['Signal'].strip())
        if not m:
            raise SystemExit(f'Trade {n}: entry comment is not an ORBO receipt: {entry["Signal"]!r}')
        out.append({'trade': int(n), 'sig': m['sig'], 'direction': 1 if m['side'] == 'L' else -1, 'stop': float(m['stop']), 'target': float(m['tgt']),
                    'rr': float(m['rr']), 'entry_time': entry['Date and time'], 'entry': float(entry['Price USD']),
                    'exit_time': exit_['Date and time'] if exit_ else None, 'exit': float(exit_['Price USD']) if exit_ else None,
                    'exit_reason': exit_['Signal'] if exit_ else None, 'net_pnl': float(exit_['Net PnL USD']) if exit_ else None})
    return sorted(out, key=lambda x: x['sig'])


def compare(path: Path) -> dict:
    ref = reference()
    tv = parse_export(path)
    rs = {s['sig']: s for s in ref['signals']}
    rt = {t['sig']: t for t in ref['trades']}
    ts = {t['sig']: t for t in tv}
    sig_rows, fill_rows = [], []
    for k in sorted(set(rs) | set(ts)):
        a, b = rs.get(k), ts.get(k)
        if a and b:
            same = a['direction'] == b['direction'] and abs(a['stop'] - b['stop']) < TOL and abs(a['target'] - b['target']) < TOL
            sig_rows.append({'sig': k, 'status': 'MATCH' if same else 'LEVEL_DIFF', 'arca': a, 'tv': {x: b[x] for x in ('direction', 'stop', 'target', 'rr')}})
            ta = rt.get(k)
            if ta:
                fill_rows.append({'sig': k, 'entry_diff': b['entry'] - ta['entry'], 'exit_diff': (b['exit'] - ta['exit']) if b['exit'] is not None else None,
                                  'reason': [ta['exit_reason'], b['exit_reason']], 'net_diff': (b['net_pnl'] - ta['net_pnl']) if b['net_pnl'] is not None else None})
        else:
            sig_rows.append({'sig': k, 'status': 'ARCA_ONLY' if a else 'TV_ONLY', 'arca': a, 'tv': b and {x: b[x] for x in ('direction', 'stop', 'target', 'rr')}})
    count = lambda s: sum(r['status'] == s for r in sig_rows)
    rep = {'kind': 'ENGINEERING_PARITY_NOT_A_TRIAL', 'export': str(path), 'export_sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
           'pine_sha256': ref['pine_sha256'], 'arca_signals': len(rs), 'tv_trades': len(tv),
           'signals': {'match': count('MATCH'), 'level_diff': count('LEVEL_DIFF'), 'arca_only': count('ARCA_ONLY'), 'tv_only': count('TV_ONLY')},
           'fills_exact_entry': sum(abs(f['entry_diff']) < TOL for f in fill_rows), 'fills_same_reason': sum(f['reason'][0].split('_')[0] == (f['reason'][1] or '').split('_')[0] for f in fill_rows),
           'arca_net': round(sum(t['net_pnl'] for t in ref['trades']), 2), 'tv_net': round(sum(t['net_pnl'] or 0 for t in tv), 2),
           'signal_rows': sig_rows, 'fill_rows': fill_rows,
           'note': 'Signals reconcile first; fills and economics are read only for matched signals. No profitability claim.'}
    (OUT/'comparison.json').write_text(json.dumps(rep, indent=1, default=str))
    return rep


if __name__ == '__main__':
    if len(sys.argv) >= 2 and sys.argv[1] == 'reference':
        r = reference()
        print(f"Reference: {len(r['signals'])} signals, {len(r['trades'])} trades; written to {OUT.relative_to(ROOT)}/reference.json")
    elif len(sys.argv) == 3 and sys.argv[1] == 'compare':
        r = compare(Path(sys.argv[2]))
        print(json.dumps({k: r[k] for k in ('arca_signals', 'tv_trades', 'signals', 'fills_exact_entry', 'fills_same_reason', 'arca_net', 'tv_net')}, indent=1))
    else:
        raise SystemExit(__doc__)
