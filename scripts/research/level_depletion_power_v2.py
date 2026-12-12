#!/usr/bin/env python3
"""LEVEL-DEPLETION-v2 protocol: power by market x hypothesis on the planned partitions (no data read).
Design effect for a clustered condition: deff = 1 + (m - 1) * icc_y * rho_x (Donner). Each cell reports the range over the
stated assumption grid (best..worst), so uncertainty in the planning assumptions is visible. alpha = 0.05/3 (Holm worst
case within each market's family). Baseline break probability 0.45."""
import itertools
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from src.research.event_study import power as P  # noqa: E402

PARTS = {  # market, role: planned scored sessions (after per-partition 20-session warm-up and roll exclusions)
    ("NQ", "discovery 2019-05-06..2022-10-21"): 825,
    ("NQ", "validation 2010-06-07..2018-12-31 (purchase $11.87)"): 2100,
    ("GC", "discovery 2018-07-02..2024-10-31"): 1600,
    ("GC", "validation 2010-06-07..2017-12-31 (purchase ~$14.49)"): 1850,
}
THRESH = {"NQ": 0.075, "GC": 0.075}         # statistical effect of interest; economics are market-specific (protocol §8)
HYP = {  # (treated share, comparison share, rho_x range)
    "H1 touch k>=3 vs k=1": ((.10, .25), (.55, .55), (.5, .8)),
    "H2 speed top vs bottom tercile": ((.30, .30), (.30, .30), (.2, .4)),
    "H3 volume top vs bottom tercile": ((.30, .30), (.30, .30), (.2, .4)),
}
M, ICC, RES = (2, 5), (.05, .2), .85
print("| Market | Partition | Hypothesis | Resolved events | Design effect | MDD at 80% (pp) | Power at +5 pp | Power at the market threshold |")
print("|---|---|---|---|---|---|---|---|")
for (mkt, part), s in PARTS.items():
    for h, (sh1, sh0, rx) in HYP.items():
        mdds, p5, pt, deffs, evs = [], [], [], [], []
        for m, icc, a, r in itertools.product(M, ICC, sh1, rx):
            ev = s * m * RES
            deff = 1 + (m - 1) * icc * r
            n1, n0 = ev * a, ev * sh0[0]
            mdds.append(P.minimum_detectable_difference(.45, n0, n1, alpha=.05 / 3, deff=deff))
            p5.append(P.power_two_proportions(.45, .50, n0, n1, alpha=.05 / 3, deff=deff))
            pt.append(P.power_two_proportions(.45, .45 + THRESH[mkt], n0, n1, alpha=.05 / 3, deff=deff))
            deffs.append(deff); evs.append(ev)
        f = lambda v, k=1: f"{min(v)*k:.2f}..{max(v)*k:.2f}" if k == 1 else f"{min(v)*k:.1f}..{max(v)*k:.1f}"
        print(f"| {mkt} | {part} | {h} | {int(min(evs))}..{int(max(evs))} | {f(deffs)} | {f(mdds, 100)} | {f(p5)} | {f(pt)} (+{THRESH[mkt]*100:.1f} pp) |")
