from datetime import datetime, timedelta

from src.research.h1_gap_exec import candidates, sessions, twin


def day(d8, base, rng=20.0, first=None, ov=100.0):
    """81 cash bars (closes 09:35..16:15). Flat at `base` with high/low +-rng/2, except overrides in `first`."""
    t0 = datetime.strptime(d8 + '0935', '%Y%m%d%H%M')
    out = []
    for k in range(81):
        b = {'t': (t0 + timedelta(minutes=5 * k)).strftime('%Y%m%d%H%M'), 'o': base, 'h': base + rng / 2, 'l': base - rng / 2, 'c': base, 'v': ov}
        if first and k in first:
            b.update(first[k])
        out.append(b)
    return out


def history(n=15):
    bars, d = [], datetime(2025, 3, 3)
    while len({b['t'][:8] for b in bars}) < n:
        if d.weekday() < 5:
            bars += day(d.strftime('%Y%m%d'), 100.0)
        d += timedelta(days=1)
    return bars, d


def test_eligibility_and_gap():
    bars, d = history(15)
    d8 = d.strftime('%Y%m%d') if d.weekday() < 5 else (d + timedelta(days=2)).strftime('%Y%m%d')
    bars += day(d8, 110.0)
    info = sessions(bars, set())[d8]
    assert info['elig'] == 'OK' and abs(info['atr'] - 20.0) < 1e-9 and abs(info['g'] - 0.5) < 1e-9


def test_today_not_full_and_warmup():
    bars, d = history(5)
    d8 = (d + timedelta(days=7)).strftime('%Y%m%d')
    bars += day(d8, 110.0)
    assert sessions(bars, set())[d8]['elig'] == 'WARMUP'
    assert sessions(bars, {d8})[d8]['elig'] == 'TODAY_NOT_FULL'


def gap_session(first):
    bars, d = history(15)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    d8 = d.strftime('%Y%m%d')
    bars += day(d8, 110.0, first=first)
    return bars, sessions(bars, set())[d8]


def test_fade_target_and_follow_stop():
    # gap up to 110 (prior close 100); OR15 110+-10 -> fade short stop 120.25, follow long stop 99.75 (touched? low 100 >= pc? low=100 touches pc)
    first = {k: {'o': 112.0, 'h': 115.0, 'l': 105.0, 'c': 112.0} for k in range(3)}
    first[3] = {'o': 112.0, 'h': 113.0, 'l': 99.0, 'c': 100.0}            # 09:45 bar trades through the prior close
    bars, info = gap_session(first)
    res = {c['pat']: c for c in candidates(bars, info)}
    f = res['FADE']
    assert f['entry'] == 111.75 and f['stop'] == 115.25 and f['reason'] == 'TARGET' and f['exit'] == 100.0
    fo = res['FOLLOW']
    assert fo['entry'] == 112.25 and fo['stop'] == 104.75 and fo['reason'] == 'STOP' and fo['exit'] == 104.5


def test_filled_skip():
    first = {0: {'o': 110.0, 'h': 111.0, 'l': 99.0, 'c': 110.0}}
    bars, info = gap_session(first)
    assert {c['reason'] for c in candidates(bars, info)} == {'SKIP_FILLED'}


def test_twin_time_exit():
    bars, _ = history(15)
    j = next(i for i, b in enumerate(bars) if b['t'].endswith('1000'))       # bar starting 09:55 of day 1
    r = twin(bars, j, 1, 50.0, 50.0)
    assert r['reason'] == 'TIME' and r['xt'].endswith('1200') and abs(r['R'] - ((-0.25 - 0.25) - 0.225) / 50.0) < 1e-12
