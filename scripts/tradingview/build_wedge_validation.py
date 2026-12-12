#!/usr/bin/env python3
"""Build tradingview/pine/arca_wedge_validation_v1.pine from arca_pattern_census_v3.pine by fixed text insertions.
Detection is left byte-for-byte unchanged. Run: .venv/bin/python scripts/tradingview/build_wedge_validation.py"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT/'tradingview/pine/arca_pattern_census_v3.pine'
DST = ROOT/'tradingview/pine/arca_wedge_validation_v1.pine'

HEADER = '''//@version=6
// ARCA WEDGE VALIDATION v1 (2026-11-17). Census v3 detection, unchanged, plus a conservative simulated execution layer for
// two candidates selected after C2. This is a NEW validation, not proof.
//   A: RISING_WEDGE (short) confirmed with RVOL >= 1.5 at the confirmation bar.
//   B: FALLING_WEDGE (long) confirmed with the 30-minute VWAP slope ((vwap - vwap[6]) * d) > 0 at the confirmation bar.
// Execution, simulated in-script with one contract per event (the marker trades only carry the records):
//   entry: the next bar's open plus 1 tick against the trade. No trade if that bar is in another session, if the entry
//     is at or through the stop, or if it is at or through the target (each counted).
//   stop: the census invalidation level. A gap through it fills at the open minus 1 tick; a touch fills at the stop
//     minus 1 tick.
//   target: the census target level, filled only when traded through by 1 tick. Stop first when both are in one bar.
//   time exit: the close of the 12th bar held, or the session's last bar, minus 1 tick.
//   cost: costPts per round turn (default 0.225 points = $4.50 on NQ).
//   R = (direction x (exit - entry) - cost) / |entry - stop|.
// Twins: for every candidate signal, a twin starts at a seeded random bar 1..24 later in the same session, with the same
// direction and the same stop and target distances, executed identically (K=T, pair Q).
'''

EXEC_TYPES = '''var array<Twin> twins = array.new<Twin>()

type Exec
    string kind
    string pat
    int dir
    int sigT
    int sess
    float stop
    float tgt
    string pair
    string featS
    int state = 0
    float entry = na
    int entryT = 0
    int n = 0

type XTwin
    string pat
    int dir
    int at
    int sess
    float sd
    float td
    string pair
    string featS

var array<Exec> execs = array.new<Exec>()
var array<XTwin> xtwins = array.new<XTwin>()
var array<int> xcount = array.from(0, 0, 0, 0)   // [candidate signals, twin starts, twins dropped, skips]'''

HOOK = '''f_track(Form f, string pat, int dir, float brk, float inv, float tgt) =>
    array.push(tracks, Track.new(pat, dir, f.armT, time_close, close, brk, inv, tgt, atr, f.featA, featNow))
    bool candA = pat == "RISING_WEDGE" and dir == -1 and not na(rvol) and rvol >= rvolMin
    bool candB = pat == "FALLING_WEDGE" and dir == 1 and not na(vwSlope) and vwSlope * dir > 0
    if (candA or candB) and math.abs(close - inv) > 0 and math.abs(tgt - close) > 0
        string tag = candA ? "A_RW_RVOL" : "B_FW_VWAPSLOPE"
        string pr = tag + "@" + f_t(time_close)
        array.push(execs, Exec.new("C", tag, dir, time_close, sessKey, inv, tgt, pr, featNow))
        array.set(xcount, 0, array.get(xcount, 0) + 1)
        int kx = int(math.floor(math.random(1, 25, 20261119)))
        array.push(xtwins, XTwin.new(tag, dir, bar_index + kx, sessKey, math.abs(close - inv), math.abs(tgt - close), pr, featNow))'''

EXEC_BLOCK = '''// ------------------------------------------------------------------------------------------------- simulated execution (A/B candidates and their twins)
float TK = syminfo.mintick
f_xrec(Exec e, string reason, float xp, int xt) =>
    float risk = math.abs(e.entry - e.stop)
    float r = na(e.entry) or na(xp) or risk <= 0 ? na : (e.dir * (xp - e.entry) - costPts) / risk
    f_emit("K=" + e.kind + "|P=" + e.pat + "|D=" + str.tostring(e.dir) + "|S=" + f_t(e.sigT) + "|EN=" + (e.entryT == 0 ? "na" : f_t(e.entryT)) + "|EP=" + str.tostring(e.entry) + "|SP=" + str.tostring(e.stop) + "|TP=" + str.tostring(e.tgt) + "|XT=" + f_t(xt) + "|XP=" + str.tostring(xp) + "|XR=" + reason + "|n=" + str.tostring(e.n) + "|R=" + str.tostring(r, "#.####") + "|Q=" + e.pair + "|F=" + e.featS)

if newSess
    // anything still pending or open belongs to the finished session
    if array.size(execs) > 0
        for k = array.size(execs) - 1 to 0
            Exec e = array.get(execs, k)
            if e.state == 0
                array.set(xcount, 3, array.get(xcount, 3) + 1)
                f_xrec(e, "SKIP_SESSION", na, time_close[1])
            else
                f_xrec(e, "SESSION_END", close[1] - e.dir * TK, time_close[1])
            array.remove(execs, k)
    for tw in xtwins
        array.set(xcount, 2, array.get(xcount, 2) + 1)
        f_emit("K=T|P=" + tw.pat + "|D=" + str.tostring(tw.dir) + "|S=na|XR=DROPPED|Q=" + tw.pair + "|F=")
    array.clear(xtwins)

if array.size(execs) > 0
    for k = array.size(execs) - 1 to 0
        Exec e = array.get(execs, k)
        bool done = false
        if e.state == 0
            float ent = open + e.dir * TK
            if e.dir * (ent - e.stop) <= 0
                e.entry := ent
                f_xrec(e, "SKIP_GAP_STOP", na, time_close)
                array.set(xcount, 3, array.get(xcount, 3) + 1)
                done := true
            else if e.dir * (e.tgt - ent) <= 0
                e.entry := ent
                f_xrec(e, "SKIP_GAP_TARGET", na, time_close)
                array.set(xcount, 3, array.get(xcount, 3) + 1)
                done := true
            else
                e.state := 1
                e.entry := ent
                e.entryT := time
        if not done and e.state == 1
            e.n += 1
            bool gapStop = e.n > 1 and e.dir * (open - e.stop) <= 0
            bool stopHit = e.dir == 1 ? low <= e.stop : high >= e.stop
            bool tgtHit = e.dir == 1 ? high >= e.tgt + TK : low <= e.tgt - TK
            if gapStop
                f_xrec(e, "STOP_GAP", open - e.dir * TK, time_close)
                done := true
            else if stopHit
                f_xrec(e, "STOP", e.stop - e.dir * TK, time_close)
                done := true
            else if tgtHit
                f_xrec(e, "TARGET", e.tgt, time_close)
                done := true
            else if e.n >= holdBars
                f_xrec(e, "TIME", close - e.dir * TK, time_close)
                done := true
            else if m >= 970
                f_xrec(e, "SESSION_END", close - e.dir * TK, time_close)
                done := true
        if done
            array.remove(execs, k)

// twins start at their bar (entered on the next bar's open)
if array.size(xtwins) > 0
    for k = array.size(xtwins) - 1 to 0
        XTwin tw = array.get(xtwins, k)
        if bar_index >= tw.at
            if tw.sess == sessKey
                array.push(execs, Exec.new("T", tw.pat, tw.dir, time_close, sessKey, close - tw.dir * tw.sd, close + tw.dir * tw.td, tw.pair, featNow))
                array.set(xcount, 1, array.get(xcount, 1) + 1)
            else
                array.set(xcount, 2, array.get(xcount, 2) + 1)
                f_emit("K=T|P=" + tw.pat + "|D=" + str.tostring(tw.dir) + "|S=na|XR=DROPPED|Q=" + tw.pair + "|F=")
            array.remove(xtwins, k)

// ------------------------------------------------------------------------------------------------- outcome tracks (scoring only)'''

REPLACEMENTS = [
    ('//@version=6\n', HEADER),
    ('strategy("ARCA pattern census v3", overlay=true', 'strategy("ARCA wedge validation v1", overlay=true'),
    ('twinsOn   = input.bool(true, "Random-twin benchmark")',
     'twinsOn   = input.bool(false, "Census random twins (off here)")\ncensusOut = input.bool(false, "Emit census records (off here)")\n'
     'costPts   = input.float(0.225, "Round-turn cost (points)")\nholdBars  = input.int(12, "Maximum bars held")\n'
     'rvolMin   = input.float(1.5, "Candidate A: RVOL minimum")'),
    ('f_mark(string rec) =>\n    if canEmit\n',
     'f_emit(string rec) =>\n    if canEmit\n        array.set(ctr, 0, array.get(ctr, 0) + 1)\n        string id = "M" + str.tostring(array.get(ctr, 0))\n'
     '        strategy.entry(id, strategy.long, qty=1, comment="WV1|N=" + str.tostring(array.get(ctr, 0)) + "|" + rec + "|E")\n'
     '        array.push(openMarks, id)\n\nf_mark(string rec) =>\n    if canEmit and censusOut\n'),
    ('var array<Twin> twins = array.new<Twin>()', EXEC_TYPES),
    ('f_track(Form f, string pat, int dir, float brk, float inv, float tgt) =>\n'
     '    array.push(tracks, Track.new(pat, dir, f.armT, time_close, close, brk, inv, tgt, atr, f.featA, featNow))', HOOK),
    ('float vw = ta.vwap(hlc3)', 'float vw = ta.vwap(hlc3)\nfloat vwSlope = vw - vw[6]'),
    ('// ------------------------------------------------------------------------------------------------- outcome tracks (scoring only)', EXEC_BLOCK),
    ('plot(array.get(ctr, 1), "Armed formations (cumulative)", display=display.data_window)',
     'plot(array.get(ctr, 1), "Armed formations (cumulative)", display=display.data_window)\nplot(array.get(xcount, 0), "Candidate signals", display=display.data_window)'),
]


def build() -> str:
    s = SRC.read_text()
    for a, b in REPLACEMENTS:
        if s.count(a) != 1:
            raise SystemExit(f'anchor not unique: {a[:60]!r}')
        s = s.replace(a, b)
    return s


if __name__ == '__main__':
    out = build()
    DST.write_text(out)
    import hashlib
    print(DST.relative_to(ROOT), hashlib.sha256(out.encode()).hexdigest())
