"""Workflow result hooks for the MNQ-SWEEP-IFVG-v2-TV presets (self-test, outcome-blind census).

The native workflow (src/research/tradingview_workflow.py, `parity`) calls `compare(signals_from_export(rows))` on the exported
List of trades. Records travel in entry comments: "SX|<record>|N=<seq>|E" (recorder) and "SXST|R=..|X=..|C=..|F=..|..|E"
(self-test). The census REFUSES any outcome record (SO, CO, CG): CENSUS mode must never compute one.
Results go to reports/research/sweep_ifvg_v2/. Nothing here registers anything or reads market data.
"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "reports/research/sweep_ifvg_v2"
WINDOW = (20111121, 20181231)
MIN_B = 60
TICK, POINT, FEE, RISK, RESERVE, MAXQ = 0.25, 2.0, 1.22, 200.0, 3, 50
BASE = {"reference_signals": None, "matched_sessions": None, "exact": 0, "missing": [], "extra": [], "causal_problems": []}


def _write(name: str, out: dict) -> dict:
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / name).write_text(json.dumps(out, indent=1, default=str))
    return out


def _entries(rows: list[dict], prefix: str) -> list[str]:
    return [r.get("Signal", "") for r in rows if r.get("Type", "").lower().startswith("entry") and r.get("Signal", "").startswith(prefix)]


def selftest(rows: list[dict]) -> dict:
    recs = _entries(rows, "SXST|")
    if len(recs) != 1:
        return _write("SELFTEST_v2.json", {**BASE, "verdict": "SELFTEST_MISSING", "note": f"{len(recs)} self-test records (expected 1)"})
    kv = dict(x.split("=", 1) for x in recs[0].split("|")[1:] if "=" in x)
    ok = kv.get("R") == "PASS" and kv.get("F") == "0" and kv.get("C") == kv.get("X") and kv.get("G") == kv.get("X")
    return _write("SELFTEST_v2.json", {**BASE, "verdict": "PARITY_PASS" if ok else "SELFTEST_FAIL", "reference_signals": int(kv.get("X", 0) or 0),
                                       "exact": int(kv.get("C", 0) or 0) - int(kv.get("F", 0) or 0), "records_checked": kv.get("C"),
                                       "records_failed": kv.get("F"), "records_got": kv.get("G"), "first_failure": kv.get("FF")})


def parse(rows: list[dict]) -> dict:
    """SX records in emission order, with integrity checks on the N= sequence and the |E terminator."""
    recs, seqs, unterminated = [], [], 0
    for s in _entries(rows, "SX|"):
        if not s.endswith("|E"):
            unterminated += 1
            continue
        parts = s.split("|")
        body = parts[1]
        n = next((int(p[2:]) for p in parts if p.startswith("N=")), None)
        recs.append((n, body.split(",")))
        seqs.append(n)
    seqs_sorted = sorted(x for x in seqs if x is not None)
    dup = len(seqs_sorted) - len(set(seqs_sorted))
    missing = (seqs_sorted[-1] - seqs_sorted[0] + 1 - len(set(seqs_sorted))) if seqs_sorted else 0
    recs.sort(key=lambda r: r[0] or 0)
    return {"records": [r[1] for r in recs], "unterminated": unterminated, "missing_seq": missing, "dup_seq": dup}


def census(rows: list[dict]) -> dict:
    p = parse(rows)
    kinds = Counter(r[0] for r in p["records"])
    if any(kinds.get(k) for k in ("SO", "CO", "CG")):
        raise ValueError("refused: outcome records in a census export (the recorder must run in CENSUS mode)")
    ss = [r for r in p["records"] if r[0] == "SS"]
    sg = [r for r in p["records"] if r[0] == "SG"]
    integ = {k: p[k] for k in ("unterminated", "missing_seq", "dup_seq")}
    outside = [r for r in ss + sg if not WINDOW[0] <= int(r[1] if r[0] == "SS" else r[2]) <= WINDOW[1]]
    protected = [r for r in ss + sg if int(r[1] if r[0] == "SS" else r[2]) >= 20221101]
    complete = {int(r[1]) for r in ss if r[2] == "78"}
    roll = {int(r[1]) for r in ss if r[4] == "1"}
    usable = complete - roll
    arms = {}
    for arm in ("A", "B"):
        g = [r for r in sg if r[1] == arm and int(r[2]) in usable]
        per_session = Counter(int(r[2]) for r in g)
        capped = sum(min(2, n) for n in per_session.values())          # at most 2 attempts a session
        risk = sorted(float(r[7]) - float(r[6]) for r in g)
        qty = sorted(min(MAXQ, int(RISK // ((x + RESERVE * TICK) * POINT + FEE))) for x in risk)
        q = lambda xs, f: xs[min(len(xs) - 1, int(f * len(xs)))] if xs else None
        arms[arm] = {"signals_usable_sessions": len(g), "upper_bound_after_2_per_session": capped, "sessions_with_signal": len(per_session),
                     "by_level": dict(Counter(r[5] for r in g)), "liquidity_context": dict(Counter(r[8] for r in g)),
                     "stop_points_q10_50_90": [q(risk, .1), q(risk, .5), q(risk, .9)], "contracts_at_200_q10_50_90": [q(qty, .1), q(qty, .5), q(qty, .9)],
                     "too_wide_for_200": sum(1 for x in qty if x < 1), "signals_per_year": len(g) / max(1e-9, len(usable) / 252)}
    sessions_seen = len({int(r[1]) for r in ss})
    clean = not any(integ.values()) and not outside and not protected
    b_upper = arms["B"]["upper_bound_after_2_per_session"]
    share = len(complete) / sessions_seen if sessions_seen else 0
    if not clean or share < .80:
        verdict = "INTEGRITY_FAIL" if not clean else "COVERAGE_INSUFFICIENT"
    else:
        verdict = "CENSUS_FEASIBLE" if b_upper >= MIN_B else "CENSUS_NO_GO"
    return _write("CENSUS_v2.json", {**BASE, "verdict": verdict, "reference_signals": b_upper, "exact": len(sg),
                                     "rule": f"Arm B upper bound (usable complete non-roll sessions, max 2 a session) >= {MIN_B}",
                                     "sessions_recorded": sessions_seen, "sessions_complete_78": len(complete), "complete_share": share,
                                     "roll_sessions": len(roll), "usable_sessions": len(usable), "record_kinds": dict(kinds),
                                     "integrity": integ, "outside_window": len(outside), "in_protected_window": len(protected), "arms": arms,
                                     "note": "Outcome-blind: SS and SG records only. Fills, exits and the daily lockout are unknown here, so the trade count is an upper bound."})


def main(argv: list[str]) -> int:
    """Owner fallback when the Operator cannot drive the chart: judge a manual List-of-trades export with the same hook.
        .venv/bin/python -m src.research.sweep_ifvg_tv_hooks census reports/research/sweep_ifvg_v2/census_export.csv"""
    import csv
    import io
    if len(argv) != 2 or argv[0] not in ("census", "selftest"):
        print("usage: census|selftest EXPORT.csv")
        return 2
    rows = list(csv.DictReader(io.StringIO(Path(argv[1]).read_bytes().decode("utf-8-sig"))))
    out = census(rows) if argv[0] == "census" else selftest(rows)
    brief = {k: out.get(k) for k in ("verdict", "reference_signals", "sessions_recorded", "sessions_complete_78", "complete_share", "roll_sessions",
                                     "integrity", "outside_window", "in_protected_window", "record_kinds")}
    if "arms" in out:
        brief["arms"] = {a: {k: v[k] for k in ("signals_usable_sessions", "upper_bound_after_2_per_session", "signals_per_year",
                                               "liquidity_context", "stop_points_q10_50_90", "contracts_at_200_q10_50_90")} for a, v in out["arms"].items()}
    print(json.dumps(brief, indent=1, default=str))
    return 0


if __name__ == "__main__":
    import sys
    raise SystemExit(main(sys.argv[1:]))


RESEARCH_WINDOWS = {"discovery": (20111121, 20181231), "replication": (20190102, 20221031)}


def research_export(rows: list[dict], name: str, window: str, part: str) -> dict:
    """Integrity check of one registered RESEARCH export (no statistics here; the single analysis is
    scripts/research/sweep_ifvg_v2_study.py --run over all four exports). Verdict EXPORT_OK or INTEGRITY_FAIL."""
    p = parse(rows)
    kinds = Counter(r[0] for r in p["records"])
    allowed = {"ARMS": {"SS", "SG", "SO"}, "CONTROLS": {"CG", "CO"}}[part]
    a, b = RESEARCH_WINDOWS[window]
    day = lambda r: int(r[1] if r[0] == "SS" else r[3] if r[0] in ("CG", "CO") else r[2])
    outside = sum(1 for r in p["records"] if not a <= day(r) <= b)
    protected = sum(1 for r in p["records"] if day(r) >= 20221101)
    integ = {k: p[k] for k in ("unterminated", "missing_seq", "dup_seq")}
    foreign = sorted(set(kinds) - allowed)
    ok = not any(integ.values()) and not outside and not protected and not foreign and sum(kinds.values()) > 0
    return _write(f"EXPORT_CHECK_{name}.json", {**BASE, "verdict": "EXPORT_OK" if ok else "INTEGRITY_FAIL", "exact": sum(kinds.values()),
                                               "record_kinds": dict(kinds), "integrity": integ, "outside_window": outside,
                                               "in_protected_window": protected, "foreign_kinds": foreign, "window": [a, b], "part": part})
