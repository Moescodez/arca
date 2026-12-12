"""Record the code-audit finding against QQQ-SUPPORT-BREAK-v2-TV (append-only research_decision, not a trial).

Default is a dry run that prints the exact event. `--write` appends it, after the owner has seen it.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

NAME = "QQQ-SUPPORT-BREAK-v2-TV-AUDIT-1"
SPEC = ROOT / "docs/research/qqq_support_break/SPEC_v2_TV.json"
RES = ROOT / "reports/research/qqq_support_break_v2_tv/RESULT.json"
FROZEN = ROOT / "src/research/qqq_support_break.py"
PINS = {SPEC: "469f01908a2c519f99eb697fa40185b831a9f83a87dfbcfcd7cb4b11593e6183",
        RES: "b85fa0abb2def7b8af40d0215d65ff84c9ab79047fe18252cad5042fbe197583",
        FROZEN: "76394cd2885be2fa86bcae549eaea7ac9aad25af054c9b60926cfbccb3f270ed"}
sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()

PAYLOAD = {
    "instrument": "QQQ",
    "study": "QQQ-SUPPORT-BREAK-v2-TV",
    "spec_sha256": PINS[SPEC],
    "result_sha256": PINS[RES],
    "code_sha256": PINS[FROZEN],
    "finding": ("Outcome leakage (audit item 1): outcome() scanned bars t..t+23, so the touch bar t could be its own "
                "BREAK (0 bars) or REJECT, while features() read that same close (RSI, VWAP, lower band, EMA200, SMA20, "
                "RVOL). Minor (audit item 5): an INTRA swing low was a level on its own confirming bar. Minor (audit "
                "item 19): SWING/POSITION trades and twins held 71/41 bars against a 70/40 window."),
    "unreliable": ("every feature split (break and follow-through rates by feature, including RVOL >= 2 at 72%/61% and "
                   "RSI >= 60 at 37%), the combined score, the 2026 time-split model AUC 0.594 (0.556-0.631) and its "
                   "exploration-support label, and the touch-to-break timing"),
    "less_affected": ("E1/E2 entry economics against matched twins (trades enter after the break bar; the 71/41-bar "
                      "horizon applied equally to trades and twins), but they inherit the event set, so they are not "
                      "relied on either"),
    "blocked": "no forward Desk rule may be frozen from v2-TV figures (RESULT_v2_TV.md 'Next' is withdrawn)",
    "registry_effect": "none on v2-TV's 9 registrations; their outcome rows are still unwritten and, when written, should cite this decision",
    "remedy": "QQQ-SUPPORT-BREAK-v3 (docs/research/qqq_support_break/SPEC_v3_DRAFT.json; code commits 3e244a1e, 9107653b, 3c0d4a9a on audit-v1), a new versioned study on the same reused data, registered and run only on separate owner approval",
    "measured_on_data": False,
    "evidence": "synthetic tests in tests/test_qqq_support_break_v3.py; on three synthetic walks 19 of 83 v2 touches broke on the touch bar and 7 rejected on it; not yet measured on QQQ",
    "owner_approval": "2026-11-29: 'write the audit record' (after seeing the dry run; phase A approved with 'approve phase A')",
}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true", help="append the event (owner has seen the dry run)")
    args = ap.parse_args()
    for p, h in PINS.items():
        if sha(p) != h:
            raise SystemExit(f"{p.relative_to(ROOT)} changed: {sha(p)[:16]} != {h[:16]}")
    print(json.dumps({"event_type": "research_decision", "name": NAME, "payload": PAYLOAD,
                      "source": "docs/research/qqq_support_break/SPEC_v3_DRAFT.json"}, indent=1))
    if not args.write:
        print("\nDRY RUN: nothing written. Re-run with --write after approval.")
        return 0
    from src.backtest.gold import registry_events as EV  # noqa: E402
    ev = EV.record("research_decision", NAME, PAYLOAD, source="docs/research/qqq_support_break/SPEC_v3_DRAFT.json")
    print("written", ev["event_id"][:16])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
