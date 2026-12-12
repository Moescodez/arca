"""G1 to G6 as frozen in session_specs.HYPOTHESES. Each returns (reason, Signal | None) for one session.

Literal reading of the frozen windows: "first 5m bar ending in (A, B]" uses bars whose end is after A
and at most B, so the bar ending exactly at A is excluded. Gap rule windows are checked before any
signal is searched. Only closed minutes are used.
"""

from __future__ import annotations

from src.backtest.gold.session_engine import ET, LON, MIN, TICK, Market, Signal, at, away, ticks, toward


def r_target(R):
    return lambda entry, stop: toward(entry + (R * (entry - stop)), entry)


def first_close_beyond(bars, hi, lo, after, until):
    for b in bars:
        if after < b["end"] <= until:
            if b["close"] >= hi + TICK - 1e-9:
                return 1, b
            if b["close"] <= lo - TICK + 1e-9:
                return -1, b
    return 0, None


def gap_ok(m: Market, windows):
    return all(m.coverage_ok(s, a, b) for s, a, b in windows)


def common_skip(m: Market, s: str):
    if m.atr20.get(s) is None:
        return "ATR_UNAVAILABLE"
    return None


class G1:
    ID = "G1"

    @staticmethod
    def signal(m, s):
        if (r := common_skip(m, s)):
            return r, None
        so, a07, a08, a10, x = at(s, "18:00", ET, -1), at(s, "07:00", LON), at(s, "08:00", LON), at(s, "10:00", LON), at(s, "08:15", ET)
        if not gap_ok(m, [(s, so, x)]):
            return "GAP_RULE", None
        hi, lo = m.hilo(s, so, a07)
        if hi is None:
            return "NO_ASIA_RANGE", None
        hours = (a07 - so) / (60 * MIN)
        if hi - lo > 1.5 * m.atr20[s] * hours / 23:
            return "FILTER_WIDE_ASIA", None
        d, b = first_close_beyond(m.bars5(s, a08, a10), hi, lo, a08 + 5 * MIN, a10)
        if not d:
            return "NO_SIGNAL", None
        mid = (hi + lo) / 2
        return "SIGNAL", Signal(d, b["end"], ticks(b["close"] + d * TICK), lambda e, mid=mid: away(mid, e), r_target(2), x, b["volume"],
                                {"asia_high": hi, "asia_low": lo})


class G2:
    ID = "G2"

    @staticmethod
    def signal(m, s):
        if (r := common_skip(m, s)):
            return r, None
        so, a07, a10, x = at(s, "18:00", ET, -1), at(s, "07:00", LON), at(s, "10:00", LON), at(s, "08:15", ET)
        if not gap_ok(m, [(s, so, x)]):
            return "GAP_RULE", None
        hi, lo = m.hilo(s, so, a07)
        if hi is None:
            return "NO_ASIA_RANGE", None
        reach = 0.10 * m.atr20[s]
        d = m.data[s]
        i, j = m.window(s, a07, a10)
        sweep = None
        for k in range(i, j):
            up, down = d["high"][k] >= hi + reach - 1e-9, d["low"][k] <= lo - reach + 1e-9
            if up and down:
                return "AMBIGUOUS_SWEEP", None
            if up or down:
                sweep = (int(d["ts_ns"][k]), -1 if up else 1)
                break
        if sweep is None:
            return "NO_SWEEP", None
        t0, direction = sweep
        bars = m.bars5(s, t0 - t0 % (5 * MIN), x)
        for b in bars:
            if not (t0 < b["end"] <= t0 + 60 * MIN):
                continue
            inside = b["close"] <= hi - TICK + 1e-9 if direction == -1 else b["close"] >= lo + TICK - 1e-9
            if inside and lo < b["close"] < hi:
                ii, jj = m.window(s, t0, b["end"])
                extreme = float(d["high"][ii:jj].max()) if direction == -1 else float(d["low"][ii:jj].min())
                stop = ticks(extreme - direction * TICK)
                mid = (hi + lo) / 2

                def target(e, st, mid=mid, direction=direction):
                    two = toward(e + 2 * (e - st), e)
                    m_t = toward(mid, e)
                    if direction * (m_t - e) <= 0:
                        return two
                    return m_t if abs(m_t - e) < abs(two - e) else two
                return "SIGNAL", Signal(direction, b["end"], ticks(b["close"] + direction * TICK), stop, target, x, b["volume"],
                                        {"asia_high": hi, "asia_low": lo, "sweep_time_utc_ns": t0})
        return "NO_RECLAIM", None


class G3:
    ID = "G3"

    @staticmethod
    def signal(m, s):
        if (r := common_skip(m, s)):
            return r, None
        o, c, a, b_end, x = at(s, "08:20", ET), at(s, "08:50", ET), at(s, "08:55", ET), at(s, "10:30", ET), at(s, "11:30", ET)
        if not gap_ok(m, [(s, o, x)]):
            return "GAP_RULE", None
        hi, lo = m.hilo(s, o, c)
        if hi is None:
            return "NO_RANGE", None
        d, b = first_close_beyond(m.bars5(s, c, b_end), hi, lo, a, b_end)
        if not d:
            return "NO_SIGNAL", None
        mid = (hi + lo) / 2
        return "SIGNAL", Signal(d, b["end"], ticks(b["close"] + d * TICK), lambda e, mid=mid: away(mid, e), r_target(2), x, b["volume"],
                                {"range_high": hi, "range_low": lo})


class G4:
    ID = "G4"

    @staticmethod
    def signal(m, s):
        if (r := common_skip(m, s)):
            return r, None
        p = m.prior(s)
        if p is None or m.data[p]["contract"] != m.data[s]["contract"]:
            return "PRIOR_SESSION_OTHER_CONTRACT", None
        x = at(s, "11:00", ET)
        if not gap_ok(m, [(s, at(s, "08:16", ET), x)]):
            return "GAP_RULE", None
        k_ref, k_sig = m.minute(p, at(p, "13:29", ET)), m.minute(s, at(s, "08:20", ET))
        if k_ref is None or k_sig is None:
            return "REFERENCE_OR_SIGNAL_MINUTE_MISSING", None
        ref, close = float(m.data[p]["close"][k_ref]), float(m.data[s]["close"][k_sig])
        atr = m.atr20[s]
        if abs(close - ref) < 0.50 * atr:
            return "NO_SIGNAL", None
        d = 1 if ref > close else -1
        ii, jj = m.window(s, at(s, "08:16", ET), at(s, "08:21", ET))
        vol = float(m.data[s]["volume"][ii:jj].sum())
        return "SIGNAL", Signal(d, at(s, "08:21", ET), ticks(close + d * TICK), lambda e, atr=atr, d=d: away(e - d * 0.5 * atr, e),
                                lambda e, st, ref=ref: toward(e + 0.5 * (ref - e), e), x, vol, {"reference": ref, "signal_close": close})


class G5:
    ID = "G5"

    @staticmethod
    def signal(m, s):
        if (r := common_skip(m, s)):
            return r, None
        prior = [m.prior(s, k) for k in range(1, 8)]
        if any(p is None or m.data[p]["contract"] != m.data[s]["contract"] for p in prior):
            return "PRIOR_SESSIONS_OTHER_CONTRACT", None
        windows = [(p, at(p, "08:20", ET), at(p, "13:30", ET)) for p in prior] + [(s, at(s, "08:20", ET), at(s, "15:45", ET))]
        if not gap_ok(m, windows):
            return "GAP_RULE", None
        ranges = [m.hilo(p, a, b) for p, a, b in windows[:7]]
        widths = [h - l for h, l in ranges]
        if widths[0] > min(widths) + 1e-9:
            return "NOT_NR7", None
        hi, lo = ranges[0]
        d, b = first_close_beyond(m.bars5(s, at(s, "08:20", ET), at(s, "13:00", ET)), hi, lo, at(s, "08:25", ET), at(s, "13:00", ET))
        if not d:
            return "NO_SIGNAL", None
        mid = (hi + lo) / 2
        return "SIGNAL", Signal(d, b["end"], ticks(b["close"] + d * TICK), lambda e, mid=mid: away(mid, e), r_target(2), at(s, "15:45", ET),
                                b["volume"], {"prior_high": hi, "prior_low": lo})


class G6:
    ID = "G6"

    @staticmethod
    def signal(m, s):
        if (r := common_skip(m, s)):
            return r, None
        a, x = at(s, "08:00", LON), at(s, "13:30", ET)
        if not gap_ok(m, [(s, a, x)]):
            return "GAP_RULE", None
        k0, k1 = m.minute(s, a), m.minute(s, at(s, "08:14", ET))
        if k0 is None or k1 is None:
            return "MOVE_MINUTE_MISSING", None
        o, c = float(m.data[s]["open"][k0]), float(m.data[s]["close"][k1])
        if abs(c - o) < 0.40 * m.atr20[s]:
            return "NO_SIGNAL", None
        d, mid = (1 if c > o else -1), (o + c) / 2
        bars = [b for b in m.bars5(s, at(s, "08:20", ET), at(s, "10:30", ET)) if at(s, "08:25", ET) < b["end"]]
        pull = next((i for i, b in enumerate(bars) if (b["low"] <= mid + 1e-9 if d == 1 else b["high"] >= mid - 1e-9)), None)
        if pull is None:
            return "NO_PULLBACK", None
        for k in range(pull + 1, len(bars)):
            b = bars[k]
            if (b["close"] > b["open"]) if d == 1 else (b["close"] < b["open"]):
                span = bars[pull:k + 1]
                extreme = min(x_["low"] for x_ in span) if d == 1 else max(x_["high"] for x_ in span)
                return "SIGNAL", Signal(d, b["end"], ticks(b["close"] + d * TICK), ticks(extreme - d * TICK), r_target(2), x, b["volume"],
                                        {"london_open": o, "london_close": c})
        return "NO_SIGNAL", None


ALL = {"G1": G1, "G2": G2, "G3": G3, "G4": G4, "G5": G5, "G6": G6}
