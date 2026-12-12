"""Journal-only repair of the random control's FILTERED records (MNQ-C1 forward protocol v3, proposed 2026-11-20).

The pinned runner journals each FILTERED candidate of a minute under one id, "{session}:{bar_end}:filtered". With three
or more control draws on one bar, the control emits a FILTERED record per surplus draw; two records with different
payloads collide and the journal refuses the second (TF-MNQ-C1-INDEPENDENT-02-TECHNICAL-FAILURE-1). This wrapper forwards
the unique FILTERED payloads of a bar: one payload passes unchanged (exactly what the runner records today); several
distinct ones become one combined record. The control's return value, the only thing that can trade, is passed through
untouched. It is the same logic as `src/research/c1_hist_b.OneFilteredRecordPerBar`, which reproduced all 889 control
draws of Candidate B identically; it is copied here so the forward engine does not import research code.
"""
from __future__ import annotations

VERSION = "one_filtered_record_per_bar_v1"


class OneFilteredRecordPerBar:
    def __init__(self, inner):
        self.inner = inner

    def __getattr__(self, name):
        return getattr(self.inner, name)

    def on_minute(self, m, emit):
        held = []
        out = self.inner.on_minute(m, lambda kind, **p: held.append((kind, p)))
        bars: dict = {}
        for kind, p in held:
            if kind == "RULE_EVAL" and p.get("result") == "FILTERED":
                group = bars.setdefault(p.get("bar_end"), [])
                if p not in group:
                    group.append(p)
            else:
                emit(kind, **p)
        for bar_end, group in bars.items():
            if len(group) == 1:
                emit("RULE_EVAL", **group[0])
            else:
                emit("RULE_EVAL", result="FILTERED", candidate=[g.get("candidate") for g in group],
                     blockers=[b for g in group for b in (g.get("blockers") or [])], bar_end=bar_end)
        return out
