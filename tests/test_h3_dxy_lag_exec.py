import math
from datetime import datetime, timedelta

from src.research.h3_dxy_lag_exec import events, trade


def series(n_bars, start='202503100000'):
    """Gold moves -1 x DXY return each bar (beta = -1). Prices start at 3000; qs fixed at 0.001."""
    t0 = datetime.strptime(start, '%Y%m%d%H%M')
    bars, c = [], 3000.0
    for k in range(n_bars):
        qr = 0.0002 * (1 if k % 2 else -1) * (1 + (k % 5) / 10)
        new_c = c * math.exp(-qr)
        bars.append({'t': (t0 + timedelta(minutes=5 * k)).strftime('%Y%m%d%H%M'), 'o': c, 'h': max(c, new_c) + .2, 'l': min(c, new_c) - .2,
                     'c': new_c, 'a': 1.0, 'qr': qr, 'qs': 0.001})
        c = new_c
    return bars


def shock(bars, i, qr, gold_share):
    """Make bar i a DXY shock with gold moving gold_share of the implied (beta = -1) move."""
    prev = bars[i - 1]['c']
    new_c = prev * math.exp(-qr * gold_share)
    bars[i].update(o=prev, c=new_c, h=max(prev, new_c) + .2, l=min(prev, new_c) - .2, qr=qr)
    for k in range(i + 1, len(bars)):        # rebase later bars so returns stay as built
        r = math.log(bars[k]['c'] / bars[k]['o'])
        o = bars[k - 1]['c']
        c = o * math.exp(r)
        bars[k].update(o=o, c=c, h=max(o, c) + .2, l=min(o, c) - .2)


def test_lag_nolag_cluster_and_trade():
    bars = series(200)                      # 2025-03-10 00:00 ET onward; 08:00 is bar 96
    shock(bars, 100, 0.005, 0.1)            # 08:20: dollar up 5 sigma, gold moved 10% of implied -> LAG short
    shock(bars, 105, 0.005, 1.2)            # inside the 12-bar cluster -> ignored
    shock(bars, 130, -0.005, 1.2)           # 10:50: dollar down, gold already moved 120% -> NOLAG long
    shock(bars, 40, 0.005, 0.1)             # 03:20: outside the window -> ignored
    ev = events(bars, n=20)
    assert [(e['pat'], e['d'], e['i']) for e in ev] == [('LAG', -1, 100), ('NOLAG', 1, 130)]
    assert abs(ev[0]['beta'] + 1) < 1e-6
    r = trade(bars, ev[0])
    entry = bars[101]['o'] - .001
    assert r['entry'] == entry and abs(r['stop'] - round(entry + 2.0, 3)) < 1e-9
    assert r['reason'] == 'TIME' and r['n'] == 3
    assert abs(r['R'] - ((entry - (bars[103]['c'] + .001)) - .30) / abs(entry - r['stop'])) < 1e-9
    assert abs(r['cu'] - (-(bars[103]['c'] - bars[101]['o']))) < 1e-9


def test_stop_and_catch_up_continue_after_exit():
    bars = series(200)
    shock(bars, 100, 0.005, 0.1)
    bars[101]['h'] = bars[101]['o'] + 5.0   # short stopped on the entry bar
    ev = events(bars, n=20)
    r = trade(bars, ev[0])
    assert r['reason'] == 'STOP' and r['n'] == 1 and abs(r['exit'] - (r['stop'] + .001)) < 1e-9
    assert abs(r['cu'] - (-(bars[103]['c'] - bars[101]['o']))) < 1e-9   # catch-up still measured over 3 bars
