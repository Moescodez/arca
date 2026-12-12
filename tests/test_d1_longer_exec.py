from datetime import date, timedelta

from src.research.d1_longer_exec import indicators, simulate, twin


def days(n, start=date(2001, 1, 1)):
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.strftime('%Y%m%d'))
        d += timedelta(days=1)
    return out


def flat(n, p=100.0, rng=2.0):
    return [{'d': k, 'o': p, 'h': p + rng / 2, 'l': p - rng / 2, 'c': p, 'rc': p - 50} for k in days(n)]


def test_h4_breakout_entry_stop_and_channel_exit():
    bars = flat(130, rng=6.0)
    # bar 100 closes above the 55-day high (103): H4N20 and H4N55 go long at bar 101's open (stop about 2 x 6 below)
    bars[100].update(h=107.0, c=106.0)
    for k in range(101, 106):
        bars[k].update(o=106.0, h=107.0, l=105.0, c=106.0)
    bars[106].update(o=106.0, h=106.5, l=95.0, c=96.0)      # close below the 10-day low (97), above the stop -> exit next open
    for b in bars:
        b['rc'] = b['c'] - 50                                # no roll: raw minus adjusted constant
    out = simulate(bars, market='GC', frm=20010101, to=20991231, tick=.1, cost=.045, roll_cost=.245)
    h20 = next(t for t in out if t['pat'] == 'H4N20')
    atr = indicators(bars, .1)['atr'][100]
    assert h20['d'] == 1 and h20['en'] == bars[101]['d'] and abs(h20['entry'] - 106.1) < 1e-9
    assert abs(h20['stop'] - round(106.1 - 2 * atr, 1)) < 1e-9
    assert h20['reason'] == 'CHANNEL' and h20['xd'] == bars[107]['d'] and abs(h20['exit'] - (bars[107]['o'] - .1)) < 1e-9
    assert h20['rolls'] == 0
    assert abs(h20['R'] - ((h20['exit'] - h20['entry']) - .045) / (h20['entry'] - h20['stop'])) < 1e-9


def test_rolls_are_charged_and_h6_schedule():
    bars = flat(130)
    for k in range(110, 130):
        bars[k]['rc'] = bars[k]['c'] - 40               # raw-minus-adjusted spread changes at bar 110: a roll
    tom = {bars[108]['d']: bars[112]['d']}
    out = simulate(bars, market='NQ', frm=20010101, to=20991231, tick=.25, cost=.225, roll_cost=.725, settle=4.0, tom=tom)
    h6 = next(t for t in out if t['pat'] == 'H6')
    assert h6['en'] == bars[108]['d'] and h6['xd'] == bars[112]['d'] and h6['reason'] == 'TOM_EXIT' and h6['rolls'] == 1
    assert abs(h6['exit'] - (bars[112]['c'] - .25 - 4.0)) < 1e-9
    assert abs(h6['R'] - ((h6['exit'] - h6['entry']) - .225 - .725) / (h6['entry'] - h6['stop'])) < 1e-9
    tw = twin(bars, 120, 'H6', 1, to=20991231, tick=.25, cost=.225, roll_cost=.725, settle=4.0, exit_d=bars[123]['d'])
    assert tw['reason'] == 'TOM_EXIT' and tw['rolls'] == 0
