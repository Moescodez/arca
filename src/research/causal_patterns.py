"""Causal chart-pattern detector for the formations Stage 3 lacks. Version CAUSAL_PATTERNS_V1 (2026-11-16).

These are ARCA's own detections, labelled `source: ARCA_CAUSAL`. They are not TradingView's "All Chart Patterns" output,
whose detection algorithm and historical event feed are not exposed.

Formations covered: rectangle, triple top, triple bottom, rising wedge and falling wedge. Stage 3
(`advanced_price_action/stage3_patterns.py`) already covers double tops/bottoms, head-and-shoulders, triangles, flags
and pennants.

## Causality

- **Bars:** fed one completed bar at a time (`add_bar`). Nothing is ever recomputed over the whole series.
- **Pivots:** a high (low) strictly above (below) the `k` bars on each side. A pivot is usable only from the close of its
  k-th right-hand bar (`known_utc`).
- **Formation detection:** a formation is checked only when a new pivot becomes known. It uses only pivots known at
  that moment.
  - `first_detectable_utc` is that moment: the earliest time a trader could have identified the formation.
- **Confirmation:** a later bar closes beyond the breakout boundary. The boundary for each pattern is:
  - **Rectangle:** the outer high or low.
  - **Triple top/bottom:** the neckline, which is the extreme of the two intermediate pivots.
  - **Wedges:** the trendline through the last two pivots on the breakout side, extrapolated to the bar.
  - `confirmation_utc` is that bar's close. A close beyond the opposite boundary first is recorded as `FAILED_BEFORE_BREAKOUT`.
  - After `max_bars` bars without either, the formation is recorded as `EXPIRED`.
  - Failures and expiries are kept, so pattern success rates are not computed on survivors only.

## Tolerances (frozen; not tuned to outcomes)

- "Equal" highs or lows differ by at most `tol` × the formation height.
- A wedge needs both trendlines sloping the same way and converging.
"""
from __future__ import annotations

VERSION = 'CAUSAL_PATTERNS_V1'
DEFAULTS = {'k': 2, 'tol': 0.15, 'max_bars': 24, 'min_height_ticks': 8, 'tick': .25}


class CausalPatternDetector:
    def __init__(self, **cfg):
        self.cfg = {**DEFAULTS, **cfg}
        self.bars: list[dict] = []
        self.pivots: list[dict] = []
        self.armed: list[dict] = []
        self.events: list[dict] = []
        self._seen: set = set()

    # --- pivots -----------------------------------------------------------------------------------------------
    def _update_pivots(self):
        k, n = self.cfg['k'], len(self.bars)
        if n < 2 * k + 1:
            return []
        w = self.bars[n - 2 * k - 1:]
        mid, others = w[k], w[:k] + w[k + 1:]
        new = []
        if all(mid['high'] > o['high'] for o in others):
            new.append({'kind': 'H', 'price': mid['high'], 'i': n - k - 1, 'formed_utc': mid['end_utc'], 'known_utc': w[-1]['end_utc']})
        if all(mid['low'] < o['low'] for o in others):
            new.append({'kind': 'L', 'price': mid['low'], 'i': n - k - 1, 'formed_utc': mid['end_utc'], 'known_utc': w[-1]['end_utc']})
        self.pivots.extend(new)
        if len(self.pivots) > 200:
            del self.pivots[:100]
        return new

    def _alternating(self, count):
        """The last `count` pivots in alternating H/L order (the more extreme pivot wins a same-kind run)."""
        seq: list[dict] = []
        for p in self.pivots:
            if seq and seq[-1]['kind'] == p['kind']:
                better = p['price'] > seq[-1]['price'] if p['kind'] == 'H' else p['price'] < seq[-1]['price']
                if better:
                    seq[-1] = p
                continue
            seq.append(p)
        return seq[-count:] if len(seq) >= count else None

    # --- formations -------------------------------------------------------------------------------------------
    def _detect(self, now_utc):
        tick, tol, found = self.cfg['tick'], self.cfg['tol'], []
        s4, s5 = self._alternating(4), self._alternating(5)
        if s4:
            hs = [p['price'] for p in s4 if p['kind'] == 'H']
            ls = [p['price'] for p in s4 if p['kind'] == 'L']
            top, bot = max(hs), min(ls)
            h = top - bot
            if h >= self.cfg['min_height_ticks'] * tick and max(hs) - min(hs) <= tol * h and max(ls) - min(ls) <= tol * h:
                found.append(self._formation('RECTANGLE', s4, now_utc, up=top, down=bot, direction=0, height=h))
        if s5:
            for kind, name in (('H', 'TRIPLE_TOP'), ('L', 'TRIPLE_BOTTOM')):
                if s5[0]['kind'] != kind:
                    continue
                ext = [p['price'] for p in s5 if p['kind'] == kind]
                mid = [p['price'] for p in s5 if p['kind'] != kind]
                if kind == 'H':
                    neck, h = min(mid), max(ext) - min(mid)
                    ok = max(ext) - min(ext) <= tol * h
                    f = self._formation(name, s5, now_utc, up=max(ext), down=neck, direction=-1, height=h)
                else:
                    neck, h = max(mid), max(mid) - min(ext)
                    ok = max(ext) - min(ext) <= tol * h
                    f = self._formation(name, s5, now_utc, up=neck, down=min(ext), direction=1, height=h)
                if ok and h >= self.cfg['min_height_ticks'] * tick:
                    found.append(f)
            hp = [p for p in s5 if p['kind'] == 'H'][-2:]
            lp = [p for p in s5 if p['kind'] == 'L'][-2:]
            if len(hp) == 2 and len(lp) == 2:
                sh = (hp[1]['price'] - hp[0]['price']) / max(1, hp[1]['i'] - hp[0]['i'])
                sl = (lp[1]['price'] - lp[0]['price']) / max(1, lp[1]['i'] - lp[0]['i'])
                h = max(p['price'] for p in hp) - min(p['price'] for p in lp)
                if h >= self.cfg['min_height_ticks'] * tick:
                    if sh > 0 and sl > 0 and sl > sh:
                        found.append(self._formation('RISING_WEDGE', s5, now_utc, lines=(hp, lp), direction=-1, height=h))
                    if sh < 0 and sl < 0 and sh < sl:
                        found.append(self._formation('FALLING_WEDGE', s5, now_utc, lines=(hp, lp), direction=1, height=h))
        return found

    def _formation(self, name, pivots, now_utc, up=None, down=None, lines=None, direction=0, height=0.):
        return {'pattern': name, 'direction_bias': direction, 'pivots': [dict(p) for p in pivots], 'formation_start_utc': pivots[0]['formed_utc'],
                'first_detectable_utc': now_utc, 'last_pivot_known_utc': pivots[-1]['known_utc'], 'up': up, 'down': down, 'lines': lines,
                'height': height, 'armed_bars': 0}

    def _boundaries(self, f, i):
        if f['lines'] is None:
            return f['up'], f['down']
        (h0, h1), (l0, l1) = f['lines']
        line = lambda a, b: a['price'] + (b['price'] - a['price']) / max(1, b['i'] - a['i']) * (i - a['i'])
        return line(h0, h1), line(l0, l1)

    # --- driver -----------------------------------------------------------------------------------------------
    def add_bar(self, bar):
        """`bar` needs end_utc, high, low, close. Returns events completed at this bar's close."""
        self.bars.append(bar)
        i = len(self.bars) - 1
        out = []
        for f in list(self.armed):
            f['armed_bars'] += 1
            up, down = self._boundaries(f, i)
            c = bar['close']
            side = 1 if c > up + 1e-9 else -1 if c < down - 1e-9 else 0
            status = None
            if side and (f['direction_bias'] in (0, side)):
                status = 'CONFIRMED'
            elif side:
                status = 'FAILED_BEFORE_BREAKOUT'
            elif f['armed_bars'] >= self.cfg['max_bars']:
                status = 'EXPIRED'
            if status:
                self.armed.remove(f)
                d = side if status == 'CONFIRMED' else 0
                out.append({'source': 'ARCA_CAUSAL', 'version': VERSION, 'pattern': f['pattern'], 'status': status, 'direction': d,
                            'formation_start_utc': f['formation_start_utc'], 'first_detectable_utc': f['first_detectable_utc'],
                            'confirmation_utc': bar['end_utc'] if status == 'CONFIRMED' else None, 'resolved_utc': bar['end_utc'],
                            'breakout_level': (up if d == 1 else down) if d else None,
                            'invalidation_level': (down if d == 1 else up) if d else None,
                            'measured_target': ((up + f['height']) if d == 1 else (down - f['height'])) if d else None,
                            'height': f['height'], 'pivot_prices': [p['price'] for p in f['pivots']]})
        if self._update_pivots():
            for f in self._detect(bar['end_utc']):
                key = (f['pattern'], tuple(p['formed_utc'] for p in f['pivots']))
                if key not in self._seen:
                    self._seen.add(key)
                    self.armed.append(f)
        self.events.extend(out)
        return out


def forward_outcome(event, later_bars, cost_points=0.0):
    """Evaluation only, after the fact: the path after confirmation. Never fed back into detection.

    The result is whether the measured target or the invalidation level was reached first, and the MFE/MAE in points.
    A bar that reaches both counts as invalidation first (conservative). `later_bars` must start after
    `confirmation_utc`.
    """
    if event['status'] != 'CONFIRMED':
        return None
    d, entry = event['direction'], event['breakout_level']
    mfe = mae = 0.0
    first = 'NEITHER'
    for b in later_bars:
        if b['end_utc'] <= event['confirmation_utc']:
            raise ValueError('later_bars must start after confirmation')
        fav, adv = d * ((b['high'] if d == 1 else b['low']) - entry), -d * ((b['low'] if d == 1 else b['high']) - entry)
        mfe, mae = max(mfe, fav), max(mae, adv)
        hit_inv = d * ((b['low'] if d == 1 else b['high']) - event['invalidation_level']) <= 0
        hit_tgt = d * ((b['high'] if d == 1 else b['low']) - event['measured_target']) >= 0
        if hit_inv or hit_tgt:
            first = 'INVALIDATION' if hit_inv else 'TARGET'
            break
    risk = abs(entry - event['invalidation_level'])
    result = {'TARGET': abs(event['measured_target'] - entry), 'INVALIDATION': -risk}.get(first)
    return {'first': first, 'mfe_points': mfe, 'mae_points': mae,
            'net_r': ((result - cost_points) / risk) if result is not None and risk > 0 else None}
