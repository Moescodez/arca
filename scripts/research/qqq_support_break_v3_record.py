"""Record QQQ-SUPPORT-BREAK-v3 outcomes (9), the v3 disposition, and the 9 pending v2-TV outcomes (superseded,
citing QQQ-SUPPORT-BREAK-v2-TV-AUDIT-1). Append-only. Dry run by default; `--write` appends.
Owner 2026-11-29: "write the registry entries and commit it"."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

SPEC3 = ROOT / "docs/research/qqq_support_break/SPEC_v3.json"
SPEC2 = ROOT / "docs/research/qqq_support_break/SPEC_v2_TV.json"
RES3 = ROOT / "reports/research/qqq_support_break_v3/RESULT.json"
CMP3 = ROOT / "reports/research/qqq_support_break_v3/COMPARISON_v2_TV.json"
RES2 = ROOT / "reports/research/qqq_support_break_v2_tv/RESULT.json"
PINS = {SPEC3: "b726f8fff8ba084f53e01d0418aba07dcf45cd300e3fe09c60c7894cde6b5d6b",
        SPEC2: "469f01908a2c519f99eb697fa40185b831a9f83a87dfbcfcd7cb4b11593e6183",
        RES3: "96df8a9f339d5270a5a69d1f98d3dfa58b23a4b01f4b76e11a074375639ae22e",
        CMP3: "d63c20ba48da65f88f85536b3735ecb246187801c0650c6282bdba2ed7ebe962",
        RES2: "b85fa0abb2def7b8af40d0215d65ff84c9ab79047fe18252cad5042fbe197583"}
AUDIT = "QQQ-SUPPORT-BREAK-v2-TV-AUDIT-1"
APPROVAL = "2026-11-29: 'write the registry entries and commit it'"
VERIFY = "300 sampled v3 events re-walked from the bars by an independent script: 0 mismatches"
sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
FAMS = ("INTRA", "SWING", "POSITION")


def _r(x):
    return None if x is None else round(float(x), 4)


def _splits(fr, fam, outc, only_sig):
    out = {}
    for k, v in fr["feature_splits"].items():
        if k.endswith(f"|{outc}") and (not only_sig or (v.get("holm") is not None and v["holm"] < 0.05)):
            out[k.split("|")[1]] = {"with_rate": _r(v["with_rate"]), "without_rate": _r(v["without_rate"]),
                                    "with_n": v["with_n"], "without_n": v["without_n"], "holm": _r(v.get("holm"))}
    return out


def _entries(fr):
    return {k: {x: (_r(y) if isinstance(y, float) else y) for x, y in v.items()} for k, v in fr["entries"].items()}


def outcomes(res, version):
    """[(strategy_id, outcome, status)] for one version's RESULT."""
    rows = []
    for fam in FAMS:
        fr = res["families"][fam]
        model = {k: (_r(v) if isinstance(v, float) else v) for k, v in fr["model"].items() if k in ("test_auc", "test_auc_ci95", "train_n", "test_n", "note")}
        if isinstance(model.get("test_auc_ci95"), list):
            model["test_auc_ci95"] = [_r(x) for x in model["test_auc_ci95"]]
        sig_b, sig_f = _splits(fr, fam, "BREAK", True), _splits(fr, fam, "FOLLOW", True)
        brk = {"touches": fr["touches"], "breaks": fr["breaks"], "rejects": fr["rejects"], "no_resolution": fr["no_resolution"],
               "break_rate_of_resolved": _r(fr["break_rate_of_resolved"]), "holm_significant_features": sig_b, "model": model,
               "timing_minutes_touch_to_break": fr["timing_minutes"]["touch_to_break"]}
        fol = {"follow_resolved": fr["follow_resolved"], "follow_reached_rate": _r(fr["follow_reached_rate"]),
               "retest_share_of_breaks": _r(fr["retest_share_of_breaks"]), "holm_significant_features": sig_f,
               "timing_minutes_break_to_next": fr["timing_minutes"]["break_to_next_support"]}
        ent = {"entries": _entries(fr),
               "note": "E1 no-retest / with-retest split conditions on a retest up to 12 bars after entry: descriptive, not tradable"}
        if version == "v3":
            sb = "EXPLORATION_SUPPORT" if sig_b else "INSUFFICIENT_SAMPLE"
            sf = "EXPLORATION_SUPPORT" if sig_f else "INSUFFICIENT_SAMPLE"
            e1 = fr["entries"]["E1_all"]
            se = ("NO_EDGE_WORSE_THAN_RANDOM" if fam == "INTRA" and e1["mean_net_R"] < e1.get("twin_mean_R", 0) and fr["entries"]["E2_retest_entry"]["mean_net_R"] < 0
                  else "INSUFFICIENT_SAMPLE")
        else:
            sb = sf = se = "SUPERSEDED_UNRELIABLE_AUDIT"
        rows += [(f"BREAK", fam, brk, sb), (f"FOLLOW", fam, fol, sf), (f"ENTRY", fam, ent, se)]
    return rows


def build():
    for p, h in PINS.items():
        if sha(p) != h:
            raise SystemExit(f"{p.relative_to(ROOT)} changed: {sha(p)[:16]} != {h[:16]}")
    r3, r2, cmp3 = (json.loads(p.read_text()) for p in (RES3, RES2, CMP3))
    events = []
    for q, fam, out, st in outcomes(r3, "v3"):
        sid = f"QQQ-SUPPORT-BREAK-v3-{fam}-{q}"
        events.append(("outcome", dict(strategy_id=sid, spec_sha256=PINS[SPEC3], status=st, recorded_at="2026-11-29",
                       source="reports/research/qqq_support_break_v3/RESULT.json",
                       outcome={**out, "result_sha256": PINS[RES3], "verification": VERIFY, "grade": "exploration (reused data)"})))
    for q, fam, out, st in outcomes(r2, "v2"):
        sid = f"QQQ-SUPPORT-BREAK-v2-TV-{fam}-{q}"
        events.append(("outcome", dict(strategy_id=sid, spec_sha256=PINS[SPEC2], status=st, recorded_at="2026-11-29",
                       source="reports/research/qqq_support_break_v2_tv/RESULT.json",
                       outcome={**out, "result_sha256": PINS[RES2], "audit": AUDIT, "superseded_by": f"QQQ-SUPPORT-BREAK-v3-{fam}-{q}",
                                "touch_bar_outcomes": {k: cmp3["families"][fam][k] for k in ("v2_break_on_touch_bar", "v2_reject_on_touch_bar")},
                                "note": "recorded as run; figures are unreliable (outcome leakage, audit item 1) and are not to be used"})))
    i = r3["families"]["INTRA"]
    disp = {
        "instrument": "QQQ", "spec_sha256": PINS[SPEC3], "result_sha256": PINS[RES3], "comparison_sha256": PINS[CMP3],
        "freeze_commit": "c44dd578", "code_commits": ["3e244a1e", "9107653b", "3c0d4a9a", "4f908aed"], "supersedes": "QQQ-SUPPORT-BREAK-v2-TV",
        "conclusion": ("Exploration support, smaller than v2-TV reported. At 5m QQQ support touches, price below SMA20/EMA200/VWAP/lower "
                       "band raises break odds and RVOL >= 1.5 raises break and follow-through odds (Holm < 0.05); RSI >= 60 lowers "
                       "break odds. RVOL >= 2 no longer predicts breaks (Holm 0.11) but predicts follow-through (66% vs 37%). VIX, "
                       "wedge and divergence: no effect. 2026 time-split AUC "
                       f"{_r(i['model']['test_auc'])} ({_r(i['model']['test_auc_ci95'][0])}-{_r(i['model']['test_auc_ci95'][1])}). "
                       f"No profitable entry: E1 {_r(i['entries']['E1_all']['mean_net_R'])}R vs random "
                       f"{_r(i['entries']['E1_all']['twin_mean_R'])}R, E2 {_r(i['entries']['E2_retest_entry']['mean_net_R'])}R. "
                       "SWING and POSITION underpowered."),
        "v2_tv_distortion": {f: {k: cmp3["families"][f][k] for k in ("v2_touches", "v3_touches", "v2_break_on_touch_bar", "v2_reject_on_touch_bar", "same_touch_relabelled")} for f in FAMS},
        "consumed": "QQQ 2024-11-04..2026-11-26 for this support-break design (v2-TV and v3)",
        "not_permitted": "retuning thresholds, windows, stops, targets or features on these data; freezing a trading rule from these figures",
        "next_optional": "forward-only shadow on new QQQ sessions for one pre-declared follow-through rule (e.g. 5m touch below SMA20 and EMA200 with RVOL >= 1.5), scored under gates v3; needs its own registration",
        "verification": VERIFY, "write_up": "docs/research/qqq_support_break/RESULT_v3.md", "owner_approval": APPROVAL,
    }
    events.append(("decision", dict(name="QQQ-SUPPORT-BREAK-v3-DISPOSITION-1", payload=disp, source="docs/research/qqq_support_break/RESULT_v3.md")))
    return events


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args(argv)
    events = build()
    from src.research import experiment_registry as REG
    reg = REG.read_registry()
    if not any(r.get("name") == AUDIT for r in reg):
        raise SystemExit(f"{AUDIT} missing")
    have = {(r.get("strategy_id"), r.get("spec_sha256")) for r in reg if r.get("event_type") == "experiment_outcome"}
    for kind, e in events:
        if kind == "outcome" and (e["strategy_id"], e["spec_sha256"]) in have:
            raise SystemExit(f"outcome already recorded: {e['strategy_id']}")
    for kind, e in events:
        if kind == "outcome":
            print(f"{e['strategy_id']:42s} {e['status']}")
        else:
            print(f"research_decision {e['name']}\n  " + e["payload"]["conclusion"])
    if not a.write:
        print(f"\nDRY RUN: {len(events)} events, nothing written.")
        return 0
    from src.backtest.gold import registry_events as EV
    for kind, e in events:
        if kind == "outcome":
            if not REG.record_spec_experiment_outcome(**e):
                raise SystemExit(f"not written: {e['strategy_id']}")
        else:
            EV.record("research_decision", e["name"], e["payload"], source=e["source"])
    print("written", len(events))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
