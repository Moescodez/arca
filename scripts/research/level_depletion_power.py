#!/usr/bin/env python3
"""LEVEL-DEPLETION-v1 protocol: power grid (no data read). Two-sided Holm-conservative alpha = 0.05 / 3.
Design effect for a comparison whose condition is itself clustered within sessions (Kish/Donner):
    deff = 1 + (m - 1) * icc_y * rho_x
m events per session, icc_y outcome ICC, rho_x intra-session correlation of the condition (0 = varies freely within a session,
1 = constant per session). Prints minimum detectable differences at 80% power for P(BREAK within 30 min)."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from src.research.event_study import power as P  # noqa: E402

PARTS = {"Discovery NQ 2019-05..2022-10 (845 sessions)": 845, "Validation NQ 2010-06..2019-04 (~2,200, if purchased)": 2200,
         "Cross-market GC 2018-07..2024-10 (1,637)": 1637, "Replication ES+RTY 2024-11..2026-01 (~290 x 2)": 580}
print("| Partition | events/session | condition share | ICC | rho_x | design effect | resolved events | MDD80 (pp) | power at +5pp |")
print("|---|---|---|---|---|---|---|---|---|")
for name, s in PARTS.items():
    for m in (3, 5):
        for share in (.2,):
            for icc in (.1, .2):
                for rx in (.3, .6):
                    ev = int(s * m * .85)                       # 85% resolve inside the horizon (assumed; measured in stage 0)
                    deff = 1 + (m - 1) * icc * rx
                    n1, n0 = ev * share, ev * (1 - share)
                    mdd = P.minimum_detectable_difference(.45, n0, n1, alpha=.05 / 3, deff=deff)
                    pw = P.power_two_proportions(.45, .50, n0, n1, alpha=.05 / 3, deff=deff)
                    print(f"| {name} | {m} | {share} | {icc} | {rx} | {deff:.2f} | {ev} | {100*mdd:.1f} | {pw:.2f} |")
