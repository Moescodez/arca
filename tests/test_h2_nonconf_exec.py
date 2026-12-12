from datetime import datetime, timedelta

from src.research.h2_nonconf_exec import events, trade


def day(d, p=100.0, q=50.0, over=None):
    t0 = datetime.strptime(d + '0935', '%Y%m%d%H%M')
    out = []
    for k in range(81):
        b = {'t': (t0 + timedelta(minutes=5 * k)).strftime('%Y%m%d%H%M'), 'o': p, 'h': p + 5, 'l': p - 5, 'c': p, 'qh': q + 2, 'ql': q - 2}
        if over and k in over:
            b.update(over[k])
        out.append(b)
    return out


def history(n=15):
    bars, d = [], datetime(2025, 3, 3)
    while len({b['t'][:8] for b in bars}) < n:
        if d.weekday() < 5:
            bars += day(d.strftime('%Y%m%d'))
        d += timedelta(days=1)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return bars, d.strftime('%Y%m%d')


def test_nc_and_cf_events_and_trade():
    bars, d8 = history()
    # k=6 is the 10:00 bar (start 10:00): NQ new high 110, ES stays 2 below its high (ATR(ES) = 4 -> 0.5 ATR short): NC short
    # k=8: NQ new low 89 and ES new low 47: CF long
    over = {6: {'h': 110.0, 'c': 108.0, 'qh': 50.0}, 7: {'o': 107.0, 'h': 108.0, 'l': 100.0, 'c': 101.0},
            8: {'l': 89.0, 'ql': 47.0}}
    bars += day(d8, over=over)
    ev = [e for e in events(bars, 'index') if e['key'] == d8]
    kinds = {(e['pat'], e['d']) for e in ev}
    assert kinds == {('NC', -1), ('CF', 1)}
    nc = next(e for e in ev if e['pat'] == 'NC')
    assert nc['stop'] == 111.0                                # 110 + 0.1 x ATR(10)
    r = trade(bars, nc, 'index')
    # entry 107 - 0.25 = 106.75; risk 4.25; target 106.75 - 6.375 -> 100.375 rounds to 100.5 (tick .25); low 100 <= 100.25 -> TARGET
    assert r['entry'] == 106.75 and r['tgt'] == 100.5 and r['reason'] == 'TARGET'
    assert abs(r['R'] - ((106.75 - 100.5) - .225) / 4.25) < 1e-12


def test_no_events_before_1000_or_without_warmup():
    bars, d8 = history(5)
    bars += day(d8, over={6: {'h': 110.0, 'qh': 50.0}})
    assert events(bars, 'index') == []
