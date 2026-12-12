#!/usr/bin/env python3
"""M1-M2 attribution and benchmark-coverage report over saved closed studies (owner approved 2026-11-17). Read-only.

    .venv/bin/python scripts/research/attribution_report.py

Uses each study's own loader and trial selection (so windows, integrity checks and variant rules are exactly the ones
its verdict used) and src/research/alpha_attribution.py. Reads only exports already on disk; writes only
reports/research/attribution_v1/. No trial, no registry write, no price data.
"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT/'scripts/research'))
sys.path.insert(0, str(ROOT/'scripts/tradingview'))
from src.research.alpha_attribution import attribute  # noqa: E402

OUT = ROOT/'reports/research/attribution_v1'
R = ROOT/'reports/research'


def risk(c):
    return abs(c['entry'] - c['stop'])


def _trades(cands, key=lambda c: c.get('pair')):
    return [{**c, 'key': key(c)} for c in cands if c.get('R') is not None]


def _twins(recs, keep, key=lambda r: r.get('pair')):
    return {key(r): r['R'] for r in recs if r['kind'] == 'T' and r.get('R') is not None and keep(r)}


def d1_rows(path, window, market, label, pats):
    import d1_longer_horizon_v1 as D
    recs, _ = D.load(Path(path), window)
    fee, roll = D.COST[market]
    drift = {r['y']: (r['c'] - r['o']) / max(r['b'], 1) for r in recs if r['kind'] == 'Y'}
    out = {}
    for pat in pats:
        key = (lambda r: r['en'][:6]) if pat == 'H6' else (lambda r: r['pair'])
        tr = _trades([r for r in recs if r['kind'] == 'C' and r['pat'] == pat], key)
        tw = _twins(recs, lambda r: r['pat'] == pat, key)
        out[f'{label} {pat}'] = attribute(tr, tw, cost_r=lambda c: (fee + c['rolls'] * roll) / risk(c),
                                          drift_r=lambda c: c['d'] * c['n'] * drift[c['en'][:4]] / risk(c) if c['en'][:4] in drift else None)
    return out


def main():
    rows, sources = {}, {}
    # D1 discovery (H4, H5, H6) and the H5-NQ validation
    rows.update(d1_rows(R/'d1_longer_horizon_v1/export_NQ-D1-DISC.csv', ('19990701', '20121228'), 'NQ', 'D1 disc NQ', ('H4N20', 'H4N55', 'H5', 'H6')))
    rows.update(d1_rows(R/'d1_longer_horizon_v1/export_GC-D1-DISC.csv', ('19900101', '20071228'), 'GC', 'D1 disc GC', ('H4N20', 'H4N55', 'H5')))
    rows.update(d1_rows(R/'d1_h5_validation_v1/export_NQ-D1-H5-VAL.csv', ('20130102', '20221028'), 'NQ', 'D1 VALIDATION NQ', ('H5',)))
    # H2 non-confirmation discovery
    import h2_nonconfirmation_v1 as H2
    for mk, (parts, cost, _) in H2.MARKETS.items():
        recs = []
        for p in parts:
            recs += H2.load(R/f"h2_nonconfirmation_v1/export_{'NQ-H2-DISC-A' if p == 'NQ_A' else 'NQ-H2-DISC-B' if p == 'NQ_B' else 'XAU-H2-DISC'}.csv", H2.WINDOWS[p])[0]
        for pat in ('NC', 'CF'):
            tr = _trades([r for r in recs if r['kind'] == 'C' and r['pat'] == pat])
            rows[f'H2 disc {mk} {pat}'] = attribute(tr, _twins(recs, lambda r: True), cost_r=lambda c, k=cost: k / risk(c))
    # H3 gold-dollar lag discovery
    import h3_gold_dxy_lag_v1 as H3
    recs, _ = H3.load(R/'h3_gold_dxy_lag_v1/export_XAU-H3-DISC.csv')
    for pat in ('LAG', 'NOLAG', 'MID'):
        tr = _trades([r for r in recs if r['kind'] == 'C' and r['pat'] == pat])
        rows[f'H3 disc XAU {pat}'] = attribute(tr, _twins(recs, lambda r: True), cost_r=lambda c: H3.COST / risk(c))
    # H1 overnight gap: discovery (A + B) and validation
    import h1_overnight_gap_v1 as H1
    recs = []
    for (k, w), f in zip(H1.WINDOWS.items(), ('export_A.csv', 'export_B.csv')):
        recs += H1.load(R/f'h1_overnight_gap_v1/{f}', w)[0]
    tw = _twins(recs, lambda r: True)
    for v in H1.VARIANTS:
        rows[f'H1 disc NQ {v}'] = attribute(_trades([c for c in recs if c['kind'] == 'C' and H1.select(c, v)]), tw, cost_r=lambda c: H1.COST / risk(c))
    import h1_overnight_gap_validation_v1 as H1V
    recs, _ = H1.load(R/'h1_overnight_gap_v1/export_validation.csv', H1V.WINDOW)
    tw = _twins(recs, lambda r: True)
    for v in H1V.VARIANTS:
        rows[f'H1 VALIDATION NQ {v}'] = attribute(_trades([c for c in recs if c['kind'] == 'C' and H1.select(c, v)]), tw, cost_r=lambda c: H1V.COST / risk(c))
    for f in sorted(R.glob('*/export*.csv')):
        sources[str(f.relative_to(ROOT))] = hashlib.sha256(f.read_bytes()).hexdigest()
    OUT.mkdir(parents=True, exist_ok=True)
    rep = {'kind': 'READ_ONLY_ATTRIBUTION_NOT_A_TRIAL', 'module_sha256': hashlib.sha256((ROOT/'src/research/alpha_attribution.py').read_bytes()).hexdigest(),
           'sources': sources, 'rows': rows, 'generated_at': datetime.now(timezone.utc).isoformat()}
    (OUT/'attribution.json').write_text(json.dumps(rep, indent=1, default=str))
    f = lambda x: '' if x is None else f'{x:+.3f}'
    lines = ['# Attribution and benchmark coverage of closed studies (read-only, M1-M2)', '',
             'Net/gross mean R per trade; random-timing twins have the same direction and exits. Fair increment = all trades minus all completed twins; '
             'paired increment = over trades whose twin completed. Coverage status per `src/research/alpha_attribution.py`. Direction-only = the market\'s '
             'average move over the same days in the trade direction (daily studies only).', '',
             '| Study / trial | n | Net R | Gross R | Twin R | Fair incr. | Paired incr. | Coverage | Unpaired n (mean) | Status | Direction-only R | Long n (R) | Short n (R) |',
             '|---|---|---|---|---|---|---|---|---|---|---|---|---|']
    for k, v in rows.items():
        t, s = v['twins'], v['by_side']
        cov = '' if t['coverage'] is None else f"{t['coverage']:.0%}"
        lines.append(f"| {k} | {v['n']} | {f(v['mean_r'])} | {f(v.get('gross_mean_r'))} | {f(t['twin_mean_r'])} | {f(t['increment_fair'])} | {f(t['increment_paired'])} | {cov} | "
                     f"{t['unpaired_n']} ({f(t['unpaired_mean_r'])}) | {t['status']} | {f((v.get('direction_only') or {}).get('mean_r'))} | "
                     f"{s['1']['n']} ({f(s['1']['mean_r'])}) | {s['-1']['n']} ({f(s['-1']['mean_r'])}) |")
    (OUT/'ATTRIBUTION.md').write_text('\n'.join(lines) + '\n')
    print('\n'.join(lines))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
