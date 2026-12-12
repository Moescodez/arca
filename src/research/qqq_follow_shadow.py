"""QQQ-SUPPORT-FOLLOW-SHADOW-v1: forward-only prediction shadow (spec docs/research/qqq_support_follow_shadow/).

One pre-declared rule from QQQ-SUPPORT-BREAK-v3, judged only on QQQ sessions after registration:
- flag a 5m support touch when BELOW_SMA20, BELOW_EMA200 and RVOL_GE_1_5 are all True at the touch bar's close;
- among flagged touches that BREAK, a hit is follow == REACHED, a miss is RECLAIMED; NONE is unresolved and unscored.

Definitions (levels, touch, break, next support, follow-through, features) come from the frozen v3 module, called
unchanged; this file only selects, orders and scores. Monitoring is anytime-valid (gates v3 G7, Bernoulli form):
- edge: bernoulli_e_process(hits, p0=0.44), supported when W >= 20;
- futility: bernoulli_e_process(misses, p0=0.46), i.e. H0' P(hit) >= 0.54, not supported when W' >= 20;
- cap: 300 resolved flagged breaks or 2028-11-30 -> inconclusive if neither crossed.

Warm-up is forward-only: the first WARMUP_SESSIONS admitted forward sessions feed indicators and levels but are never
scored, so no protected or released historical bars are read. Not a trading rule; no entries, no R.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence

ROOT = Path(__file__).resolve().parents[2]
STUDY_ID = "QQQ-SUPPORT-FOLLOW-SHADOW-v1"
FLAG = ("BELOW_SMA20", "BELOW_EMA200", "RVOL_GE_1_5")
P0_EDGE = 0.44
P1_FUTILITY = 0.54
W_THRESHOLD = 20.0
CAP_BREAKS = 300
CAP_DATE = "2028-11-30"
WARMUP_SESSIONS = 10

# Frozen code this study calls. A mismatch stops every run (spec: engine.frozen_code_sha256).
PINS = {
    "src/research/qqq_support_break_v3.py": "1f579b05c37381de939373b1e232e2e47d80496a11f7e3990073528afbfcf0e2",
    "src/research/qqq_mtf_data.py": "50954122e56bd3b88601cdcf65bfe813b5336ca83d6ed06e9ff49fba0e95fb36",
    "src/research/qqq_indicators_mtf.py": "34b66f3d81c22d5e7ed15862bca9fd0d79c90beb356e91a02f8ca68dcd43cc25",
    "src/research/e_process.py": "d6b8c38b082c008e531875e679e59846775a6a591f8045e9d7164fc66ca739f6",
}
# Fields that define an event. A recorded event may never change in any of them (append-only check).
EVENT_FIELDS = ("date", "level", "L", "touch_end_utc", "next_support", "next_synthetic", "break", "follow", "flagged")


def sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def verify_pins(root: Path = ROOT) -> None:
    bad = {p: sha256(root / p) for p, h in PINS.items() if sha256(root / p) != h}
    if bad:
        raise SystemExit(f"frozen code changed, refusing to run: {sorted(bad)}")


def flagged(features: Dict[str, Optional[bool]]) -> bool:
    """All three flag features strictly True; None (not yet computable) counts as False."""
    return all(features.get(k) is True for k in FLAG)


def build_events(intra_bars: List[dict], daily: List[dict], weekly: List[dict]) -> List[dict]:
    """INTRA touches with v3 outcomes and features, exactly as v3's collect() builds them, minus VIX (not in this rule)."""
    from src.research import qqq_indicators_mtf as I
    from src.research import qqq_mtf_data as D
    from src.research import qqq_support_break_v3 as S

    atr = D.atr14(intra_bars)
    ind = I.indicators(intra_bars)
    wt = S.wedge_armed(intra_bars)
    lv = S.level_schedule("INTRA", intra_bars, daily, weekly)
    out = []
    for ev in S.touches("INTRA", intra_bars, lv, atr):
        ev["features"] = S.features("INTRA", intra_bars, ind, wt, ev["touch_index"], [])   # empty VIX: flags None, unused
        ev["flagged"] = flagged(ev["features"])
        out.append(ev)
    return out


def record(ev: dict) -> dict:
    """The stored form of an event: its defining fields plus the three flag features."""
    r = {k: ev.get(k) for k in EVENT_FIELDS}
    r["features"] = {k: ev["features"].get(k) for k in FLAG}
    r["key"] = f'{ev["date"]}|{ev["touch_end_utc"]}|{ev["level"]}|{round(float(ev["L"]), 4)}'
    return r


def scored_sessions(admitted: Sequence[str]) -> List[str]:
    """Admitted forward sessions after the forward-only warm-up, up to the cap date."""
    return [d for d in admitted[WARMUP_SESSIONS:] if d <= CAP_DATE]


def hits_in_order(records: Iterable[dict], scored: Iterable[str]) -> List[int]:
    """1 for REACHED, 0 for RECLAIMED, over flagged BREAK events in scored sessions, in touch-time order."""
    ok = set(scored)
    rows = [r for r in records if r["flagged"] and r["break"] == "BREAK" and r["date"] in ok
            and r["follow"] in ("REACHED", "RECLAIMED")]
    rows.sort(key=lambda r: (r["touch_end_utc"], r["key"]))
    return [1 if r["follow"] == "REACHED" else 0 for r in rows]


def evaluate(records: List[dict], admitted: Sequence[str]) -> Dict:
    from src.research.e_process import bernoulli_e_process

    scored = scored_sessions(admitted)
    hits = hits_in_order(records, scored)[:CAP_BREAKS]          # nothing after the cap is ever scored
    edge = bernoulli_e_process(hits, p0=P0_EDGE, threshold=W_THRESHOLD)
    fut = bernoulli_e_process([1 - h for h in hits], p0=1 - P1_FUTILITY, threshold=W_THRESHOLD)
    te, tf = edge["crossed_at"], fut["crossed_at"]
    if len(admitted) <= WARMUP_SESSIONS:
        status = "WARM_UP"
    elif te is not None and (tf is None or te <= tf):
        status = "FORWARD_SUPPORTED"
    elif tf is not None:
        status = "FORWARD_NOT_SUPPORTED"
    elif len(hits) >= CAP_BREAKS or (admitted and admitted[-1] >= CAP_DATE):   # admitted past the cap date counts as capped
        status = "FORWARD_INCONCLUSIVE"
    else:
        status = "RUNNING"
    ok = set(scored)
    in_scored = [r for r in records if r["date"] in ok]
    flagged_breaks = [r for r in in_scored if r["flagged"] and r["break"] == "BREAK"]
    unflagged_resolved = [r for r in in_scored if not r["flagged"] and r["break"] == "BREAK"
                          and r["follow"] in ("REACHED", "RECLAIMED")]
    return {
        "study": STUDY_ID, "status": status,
        "sessions_admitted": len(admitted), "warm_up_sessions": min(len(admitted), WARMUP_SESSIONS),
        "sessions_scored": len(scored), "first_scored_session": scored[0] if scored else None,
        "resolved_flagged_breaks": len(hits), "reached": sum(hits),
        "reach_rate": (sum(hits) / len(hits)) if hits else None,
        "edge": {"H0": edge["H0"], "W": edge["W"], "crossed_at": te, "threshold": W_THRESHOLD},
        "futility": {"H0": f"P(hit) >= {P1_FUTILITY}", "W": fut["W"], "crossed_at": tf, "threshold": W_THRESHOLD},
        "descriptive": {
            "flagged_touches": sum(r["flagged"] for r in in_scored),
            "flagged_breaks": len(flagged_breaks),
            "flagged_unresolved": sum(r["follow"] == "NONE" for r in flagged_breaks),
            "unflagged_resolved_breaks": len(unflagged_resolved),
            "unflagged_reach_rate": (sum(r["follow"] == "REACHED" for r in unflagged_resolved) / len(unflagged_resolved))
            if unflagged_resolved else None,
        },
        "cap": {"breaks": CAP_BREAKS, "date": CAP_DATE},
        "broker_execution_enabled": False,
    }


def append_only_changes(prior: List[dict], current: List[dict]) -> List[dict]:
    """Every previously recorded event must reappear unchanged. Returns the differences (empty when causal)."""
    now = {r["key"]: r for r in current}
    changes = []
    for p in prior:
        c = now.get(p["key"])
        if c is None:
            changes.append({"key": p["key"], "change": "missing"})
            continue
        diff = {k: (p.get(k), c.get(k)) for k in (*EVENT_FIELDS, "features") if p.get(k) != c.get(k)}
        if diff:
            changes.append({"key": p["key"], "change": "relabelled", "fields": diff})
    return changes


def chain(prev_hash: str, payload: dict) -> str:
    return hashlib.sha256((prev_hash + json.dumps(payload, sort_keys=True, separators=(",", ":"), default=float)).encode()).hexdigest()
