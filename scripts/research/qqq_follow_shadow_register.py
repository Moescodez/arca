"""Register QQQ-SUPPORT-FOLLOW-SHADOW-v1 (one trial) and, separately, record the owner's forward-collection authorization.

    .venv/bin/python scripts/research/qqq_follow_shadow_register.py                      # dry run: print the row
    .venv/bin/python scripts/research/qqq_follow_shadow_register.py --apply              # write the registration
    .venv/bin/python scripts/research/qqq_follow_shadow_register.py --authorize "<owner statement, verbatim>" --apply

The first forward session is the first weekday whose 09:30 ET open is after the registration time; it is written into
the registration and the authorization, and nothing dated earlier is ever fetched or scored. Append-only; both steps
refuse to run twice.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.research import experiment_registry as REG  # noqa: E402
from src.research.qqq_follow_shadow import STUDY_ID  # noqa: E402

SPEC = ROOT / "docs/research/qqq_support_follow_shadow/SPEC_v1.json"
ET = ZoneInfo("America/New_York")
AUTH_NAME = "QQQ-FORWARD-COLLECTION-AUTH-v1"


def first_forward_session(now_et: datetime) -> str:
    d = now_et.date()
    while True:
        if d.weekday() < 5 and datetime.combine(d, time(9, 30), ET) > now_et:
            return d.isoformat()
        d += timedelta(days=1)


def registration_row(spec: dict, h: str, first: str) -> dict:
    return {"hypothesis": spec["question"], "strategy_id": STUDY_ID, "spec_sha256": h,
            "parameters": {"plan_sha256": h, "first_forward_session": first, "flag": spec["rule"]["flag"],
                           "p0_edge": 0.44, "p1_futility": 0.54, "threshold_W": 20, "cap": spec["stopping"]["cap"],
                           "warm_up": spec["warm_up"], "origin": "QQQ-SUPPORT-BREAK-v3-DISPOSITION-1 next_optional",
                           "pre_registration_reads": "none of the forward sessions; the rule and rates come from v3's saved "
                                                     "EVENTS/CENSUS on the consumed window 2024-11-04..2026-11-26"},
            "instrument": "QQQ", "timeframe": "5m", "status": "REGISTERED_BEFORE_FORWARD_DATA",
            "partition": f"forward: QQQ sessions from {first} (2026-H2 guard unchanged; collection under {AUTH_NAME})",
            "timestamp": f"{first}T00:00:00+00:00", "source": "docs/research/qqq_support_follow_shadow/SPEC_v1.json"}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--authorize", metavar="OWNER_STATEMENT", help="record the forward-collection authorization instead")
    a = ap.parse_args(argv)
    if not SPEC.exists():
        raise SystemExit("SPEC_v1.json not frozen yet")
    h = hashlib.sha256(SPEC.read_bytes()).hexdigest()
    if h != (SPEC.parent / "SPEC_v1.sha256").read_text().split()[0]:
        raise SystemExit("spec hash differs")
    rows = REG.read_registry()
    regs = [r for r in rows if r.get("event_type") == "experiment_registration" and r.get("strategy_id") == STUDY_ID]

    if a.authorize:
        if not regs:
            raise SystemExit("register the study first; the authorization names its first forward session")
        from src.data_acquisition import forward_collection as FC
        first = regs[0]["parameters"]["first_forward_session"]
        kw = {"name": AUTH_NAME, "instrument": "QQQ", "source": "massive", "first_session": first,
              "scope": f"Existing Massive subscription; QQQ 1-minute unadjusted bars, forward partition only (sessions from {first}); "
                       f"feeds only the frozen {STUDY_ID} forward evaluation (spec sha {h})",
              "owner_statement": a.authorize, "authorized_on": datetime.now(ET).date().isoformat()}
        if not a.apply:
            print(json.dumps(kw, indent=1))
            print("\nDRY RUN: authorization not written. Re-run with --apply.")
            return 0
        rec = FC.record_authorization(**kw)
        print("authorization recorded:", rec["name"], rec["payload_sha256"][:12])
        return 0

    if regs:
        raise SystemExit(f"{STUDY_ID} is already registered (first forward session {regs[0]['parameters']['first_forward_session']})")
    spec = json.loads(SPEC.read_text())
    row = registration_row(spec, h, first_forward_session(datetime.now(ET)))
    if not a.apply:
        print(json.dumps(row, indent=1))
        print("\nDRY RUN: 1 registration, nothing written. Re-run with --apply after approval.")
        return 0
    if not REG.register_experiment(**row):
        raise SystemExit("not written")
    print("registered", STUDY_ID, "first forward session", row["parameters"]["first_forward_session"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
