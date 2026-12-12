"""QQQ-SUPPORT-FOLLOW-SHADOW-v1: daily scoring of the forward shadow (after the download).

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/qqq_follow_shadow_run.py

Preflight: frozen spec and its hash, the registration, a forward-collection authorization covering every forward
session read, and the frozen-code pins. Then: forward pages -> admitted sessions -> 5m bars -> v3 events (frozen code)
-> append-only check against the ledger -> new events appended (hash-chained) -> STATUS.json and DAILY_REPORT.md.
Only bars from the first forward session onward are read; the first 10 admitted sessions are warm-up, never scored.
"""
from __future__ import annotations

import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.research import qqq_follow_shadow as F  # noqa: E402

SPEC = ROOT / "docs/research/qqq_support_follow_shadow/SPEC_v1.json"
FORWARD_DIR = ROOT / "data/equity_qqq_forward_v1/raw/QQQ"
OUT = ROOT / "reports/research/qqq_support_follow_shadow_v1"
ET = ZoneInfo("America/New_York")


def preflight(rows):
    if not SPEC.exists():
        raise SystemExit("SPEC_v1.json not frozen")
    h = F.sha256(SPEC)
    if h != (SPEC.parent / "SPEC_v1.sha256").read_text().split()[0]:
        raise SystemExit("spec hash differs from SPEC_v1.sha256")
    regs = [r for r in rows if r.get("event_type") == "experiment_registration" and r.get("strategy_id") == F.STUDY_ID]
    if not regs or regs[0].get("spec_sha256") != h:
        raise SystemExit("no registration bound to this spec")
    F.verify_pins(ROOT)
    return h, regs[0]["parameters"]["first_forward_session"]


def load_ledger(path: Path):
    if not path.exists():
        return [], "0" * 64
    rows = [json.loads(l) for l in path.read_text().splitlines() if l.strip()]
    prev = "0" * 64
    for r in rows:
        payload = {k: v for k, v in r.items() if k != "chain"}
        if F.chain(prev, payload) != r["chain"]:
            raise SystemExit(f"ledger chain broken at {r.get('key')}")
        prev = r["chain"]
    return rows, prev


def report_md(st: dict, last: str) -> str:
    rr = "n/a" if st["reach_rate"] is None else f'{st["reach_rate"]:.1%}'
    ur = st["descriptive"]["unflagged_reach_rate"]
    ur = "n/a" if ur is None else f"{ur:.1%}"
    return "\n".join([
        f"# {F.STUDY_ID}: daily report (through {last})", "",
        f"**Status: {st['status']}.** Forward prediction shadow; not a trading rule.", "",
        "| Item | Value |", "|---|---|",
        f"| Sessions admitted / warm-up / scored | {st['sessions_admitted']} / {st['warm_up_sessions']} / {st['sessions_scored']} |",
        f"| First scored session | {st['first_scored_session'] or 'not yet'} |",
        f"| Resolved flagged breaks (hits) | {st['resolved_flagged_breaks']} ({st['reached']}) |",
        f"| Reach rate, flagged | {rr} (base rate p0 0.44; futility bar 0.54) |",
        f"| Edge e-process W (reject at 20) | {st['edge']['W']:.3f}, crossed at {st['edge']['crossed_at']} |",
        f"| Futility e-process W' (reject at 20) | {st['futility']['W']:.3f}, crossed at {st['futility']['crossed_at']} |",
        f"| Unflagged resolved breaks, reach rate (descriptive) | {st['descriptive']['unflagged_resolved_breaks']}, {ur} |",
        f"| Flagged unresolved (NONE, unscored) | {st['descriptive']['flagged_unresolved']} |",
        f"| Cap | {st['cap']['breaks']} resolved breaks or {st['cap']['date']} |", "",
    ])


def main(argv=None) -> int:
    from src.data_acquisition.forward_collection import assert_collection_authorized
    from src.research import qqq_mtf_data as D
    from src.research.experiment_registry import read_registry

    rows = read_registry()
    spec_sha, first = preflight(rows)
    today = datetime.now(ET).date()
    ses = D.minutes_by_session(D.read_pages([FORWARD_DIR]), first, today.isoformat())
    if ses:
        assert_collection_authorized("QQQ", "massive", date.fromisoformat(next(iter(ses))),
                                     date.fromisoformat(next(reversed(ses))), today=today, rows=rows)
    admitted, refused = D.admit(ses)
    agg = D.aggregate(ses, admitted)
    events = F.build_events(agg["5m"], agg["1D"], agg["1W"])
    current = [F.record(e) for e in events]

    OUT.mkdir(parents=True, exist_ok=True)
    ledger_path = OUT / "EVENTS.jsonl"
    prior, prev = load_ledger(ledger_path)
    changes = F.append_only_changes(prior, current)
    if changes:
        (OUT / "DEFECT.json").write_text(json.dumps({"changes": changes, "detected_utc": datetime.now(timezone.utc).isoformat()}, indent=1))
        raise SystemExit(f"append-only check failed for {len(changes)} recorded event(s); the shadow stops. See DEFECT.json "
                         "and record an experiment_defect_notice.")
    known = {r["key"] for r in prior}
    with ledger_path.open("a") as f:
        for r in sorted((r for r in current if r["key"] not in known), key=lambda r: (r["touch_end_utc"], r["key"])):
            r = {**r, "spec_sha256": spec_sha}
            prev = F.chain(prev, r)
            f.write(json.dumps({**r, "chain": prev}, default=float) + "\n")

    st = F.evaluate(current, admitted)
    st.update({"spec_sha256": spec_sha, "first_forward_session": first, "refused_sessions": refused,
               "run_utc": datetime.now(timezone.utc).isoformat(timespec="seconds")})
    (OUT / "STATUS.json").write_text(json.dumps(st, indent=1, default=float))
    (OUT / "DAILY_REPORT.md").write_text(report_md(st, admitted[-1] if admitted else "no admitted session"))
    print(json.dumps({k: st[k] for k in ("status", "sessions_admitted", "sessions_scored", "resolved_flagged_breaks", "reached")}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
