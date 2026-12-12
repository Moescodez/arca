"""ALPHA-SCAN v2 (Sleeve A): the counts-only admission pass, run before the spec freeze and the registration.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/alpha_scan_v2_admission.py            # checks + report only
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/alpha_scan_v2_admission.py --record   # main session only

Owner order (2026-12-04): build, then this admission, then the spec freeze and registration, then the code freeze and
the single run. The admission needs no ALPHA-SCAN spec.

Refuses before opening any data file unless: SPEC_ALPHA_SCAN_v2.json does not exist, and no ALPHA-SCAN-v2-OWNER-
APPROVAL, trial registration, ALPHA-SCAN-v2-CODE-FREEZE or ALPHA-SCAN-v2-RUN-STARTED row exists (the admission precedes
all of them); run 4's COUNTS.json is present with its recorded sha256; the PRE-EARN spec matches its recorded sha256;
exactly one acquisition-receipt manifest exists for it, MANIFEST.json matches it, and every raw file matches its
manifest hash with none unlisted (the counts script's bind()); and protected.assert_permitted allows US stocks over
2024-12-09..2026-06-30. The engine then excludes protected-family instruments by CIK and runs assert_permitted_each on
the universe tickers (a refusal is a STOP).

Counts only. The engine's event builder runs in counts-only mode, which refuses any forward return: bars are read for
the universe filters and the decision-time triggers (price, dv20, history, the d0 reaction z and its control cells)
only. The report holds counts, the protocol MDE and pass or fail; no ticker, price, return or dated row, and no
timestamp, so identical inputs give an identical file.

Admission rule (spec §8.3, protocol §4 and Amendment 2): the engine must reproduce run 4 exactly (n = 585, the 18
entry-block counts and every other compared AS03 count in run 4's COUNTS.json; run 4's top-12 item counts are
compared with the engine's full item tally, tie-insensitively at the 12th place); the protocol MDE (DEFF_HAC at rho 0.046, sigma_h 1,310 bps, k at BH q 0.10 with m = 3 and 80%
power, df G - 1) must be at most 300 bps, with n >= 60 and G >= 10. The MDE at alpha 0.10 (m = 1) is reported.

--record appends research_decision ALPHA-SCAN-v2-ADMISSION-PASSED (Sleeve A) only if every check passes, carrying the
engine, admission-code and runner hashes, the whole CODE_FILES map, the manifest sha256, the admitted n and block counts
(the run must rebuild them) and the Python and NumPy versions (the freeze and the run must match them). Its event id is keyed on the
manifest and the code map, so recording an unchanged admission again writes nothing (it checks that ADMISSION.json on
disk still has the recorded report_sha256 and warns when it is missing or differs); on a mismatch nothing is recorded.
Once any ADMISSION-PASSED exists for this manifest (whatever its code map), a dry run writes ADMISSION.dryrun.json and
never touches ADMISSION.json.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.data_acquisition import protected  # noqa: E402
from src.research import alpha_scan_v2 as engine  # noqa: E402
from src.research import pre_earn_drift as pe  # noqa: E402
from src.research import pre_earn_drift_gates as gates  # noqa: E402

CODE_ROOT = ROOT
PE_SPEC = ROOT / "docs" / "research" / "pre_earn" / "SPEC_PRE_EARN_DRIFT_v1.json"
PE_SHA = ROOT / "docs" / "research" / "pre_earn" / "SPEC_PRE_EARN_DRIFT_v1.sha256"
DATA = ROOT / "data" / "research" / "pre_earn_drift_v1"
RAW = DATA / "raw"
MANIFEST = DATA / "MANIFEST.json"
OUT = ROOT / "reports" / "research" / "alpha_scan_v2" / "admission_v1"
SPEC = ROOT / "docs" / "research" / "alpha_scan" / "SPEC_ALPHA_SCAN_v2.json"
REPORT_NAME = "ADMISSION.json"
DRYRUN_NAME = "ADMISSION.dryrun.json"
COUNTS = ROOT / "reports" / "research" / "alpha_scan_v1" / "power_counts_v2" / "COUNTS.json"
COUNTS_SHA = "4592cf1f3ae1b874f1829a79a76b773c7bdcfb5e030a1f9b7d6a3a9883737659"       # binding run 4
ADMISSION_VERSION = "v1"
MIN_TICKERS = pe.MIN_TICKERS      # >= 5,000 tickers per session (tests lower it for small synthetic markets)
EXPECTED_N = engine.EXPECTED_N
EXPECTED_BLOCKS = engine.EXPECTED_BLOCKS
RUN4_COMPARED = engine.RUN4_COMPARED
OUTCOME_BLIND = ("counts only: the engine's event builder in counts-only mode (any forward return raises); bars read "
                 "for the universe filters and decision-time triggers only; no ticker, price, return or dated row")


# ------------------------------------------------------------------------------------------------ gate


def gate(rows: list[dict] | None = None) -> dict:
    """Every check before a data file is parsed (the counts script's bind()); returns the context or raises SystemExit."""
    if rows is None:
        from src.research import experiment_registry as registry
        rows = registry.read_registry()
    if SPEC.exists():
        raise SystemExit(f"refused: {SPEC.name} exists; the admission precedes the spec freeze")
    for name in (engine.APPROVAL, engine.CODE_FREEZE, engine.RUN_STARTED):
        if engine.named(rows, name, None):
            raise SystemExit(f"refused: a {name} row exists; the admission precedes the approval, the code freeze and "
                             "the run")
    if [r for r in rows if r.get("event_type") == "experiment_registration" and r.get("strategy_id") == engine.TRIAL]:
        raise SystemExit(f"refused: {engine.TRIAL} is registered; the admission precedes the registration")
    if not COUNTS.exists() or gates.sha_file(COUNTS) != COUNTS_SHA:
        raise SystemExit("refused: run 4's COUNTS.json is missing or differs from its recorded sha256")
    run4_ref = json.loads(COUNTS.read_text()).get("AS03") or {}
    digest, _ = gates.frozen_spec(PE_SPEC, PE_SHA)
    manifest_sha = gates.receipt_manifest(rows, digest)
    protected.assert_permitted("US-STOCKS", engine.FIRST, engine.LAST)
    files = gates.verify_manifest(ROOT, RAW, MANIFEST, manifest_sha, digest)
    code = engine.code_sha256(CODE_ROOT)
    return {"pre_earn_spec_sha256": digest, "manifest_sha256": manifest_sha, "files": files, "code": code,
            "rows": rows, "run4_ref": run4_ref}


# ------------------------------------------------------------------------------------------------ admission


def admit(ctx: dict) -> dict:
    bundle = engine.load_raw_dir(RAW, engine.FIRST, engine.LAST, files=ctx["files"], min_tickers=MIN_TICKERS)
    scan = engine.Scan(bundle, counts_only=True)
    counts = engine.admission_counts(scan)
    verdict = engine.admission_verdict(counts, EXPECTED_N, EXPECTED_BLOCKS, ctx["run4_ref"])
    code = ctx["code"]
    report = {"study": engine.STUDY, "trial": engine.TRIAL, "admission": ADMISSION_VERSION,
              "pre_earn_spec_sha256": ctx["pre_earn_spec_sha256"], "manifest_sha256": ctx["manifest_sha256"],
              "engine_sha256": code[engine.ENGINE_FILE], "admission_code_sha256": code[engine.ADMISSION_FILE],
              "runner_sha256": code[engine.RUNNER_FILE], "code_sha256": code, **gates.runtime(),
              "window": [engine.FIRST.isoformat(), engine.LAST.isoformat()], "sessions": scan.S,
              "files": len(ctx["files"]), "outcome_blind": OUTCOME_BLIND,
              "data_label": "PRE-EARN snapshot (receipt row 2322), reused, exploratory; 2026-H1 under D1",
              "guards": {"us_stocks_window": "assert_permitted passed",
                         "mapped_protected_ciks_excluded": len(scan.mapped_ciks),
                         "sic_6770_ciks_excluded": len(scan.spac_ciks),
                         "universe_tickers_guarded_each": len(scan.used), "assert_permitted_each": "passed"},
              "edgar_parse": dict(sorted(bundle.parse_counts.items())), "AS03": counts,
              "rule": {"reproduce_n": EXPECTED_N, "reproduce_blocks": list(EXPECTED_BLOCKS),
                       "reproduce_run4_fields": list(RUN4_COMPARED),
                       "max_mde_bps": engine.MAX_MDE_BPS, "min_n": engine.MIN_N, "min_G": engine.MIN_G,
                       "mde": "DEFF_HAC at rho 0.046, sigma_h 1,310 bps, k = t(1 - 0.10/3) + t(0.80), df G - 1"},
              "checks": verdict["checks"],
              "run4_comparison": {"counts_sha256": COUNTS_SHA, "fields_equal": verdict["run4_fields_equal"],
                                  "twin_coverage_note": "run 4 counted twin sessions with the stock in U only; the "
                                                        "engine applies the full S2 screen, so twin coverage is not "
                                                        "compared"},
              "passed": verdict["passed"]}
    del bundle, scan
    return report


# ------------------------------------------------------------------------------------------------ outputs and record


def _finite(value):
    """Infinite or NaN figures (a degenerate sample) become null, so the report is always valid JSON."""
    if isinstance(value, dict):
        return {k: _finite(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_finite(v) for v in value]
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def write_report(report: dict, name: str = REPORT_NAME) -> tuple[Path, str]:
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / name
    tmp = path.with_name(f".{name}.{os.getpid()}.partial")
    tmp.write_text(json.dumps(_finite(report), indent=1, allow_nan=False, sort_keys=True) + "\n")
    os.replace(tmp, path)
    return path, gates.sha_file(path)


def summary(report: dict) -> str:
    c = report["AS03"]
    return json.dumps({"passed": report["passed"], "checks": report["checks"], "n": c["primary_long_events_n"],
                       "G": c["mde_primary"]["G"], "MDE_bps": c["mde_primary"]["MDE_bps"],
                       "MDE_alpha_0_10_bps": c["mde_alpha_0_10"]["MDE_bps"],
                       "run4_all_fields_equal": report["checks"]["reproduces_run4_all_fields"]}, indent=1)


def event_id(ctx: dict) -> str:
    return gates.canonical_sha({"event": "research_decision", "name": engine.ADMISSION_PASSED,
                                "manifest": ctx["manifest_sha256"], "code": ctx["code"]})


def admission_event(ctx: dict, report: dict, report_sha: str) -> dict:
    code, c = ctx["code"], report["AS03"]
    payload = {"manifest_sha256": ctx["manifest_sha256"], "pre_earn_spec_sha256": ctx["pre_earn_spec_sha256"],
               "sleeve": "A", "trial": engine.TRIAL,
               "engine_sha256": code[engine.ENGINE_FILE], "admission_code_sha256": code[engine.ADMISSION_FILE],
               "runner_sha256": code[engine.RUNNER_FILE], "code_sha256": code, "report_sha256": report_sha,
               "n": c["primary_long_events_n"], "G": c["mde_primary"]["G"],
               "block_counts": c["block_counts_20_sessions"], "mde_bps": c["mde_primary"]["MDE_bps"],
               "mde_alpha_0_10_bps": c["mde_alpha_0_10"]["MDE_bps"], **gates.runtime()}
    return {"event_id": event_id(ctx), "event_type": "research_decision", "name": engine.ADMISSION_PASSED,
            "strategy_id": engine.STUDY, "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "status": "ADMISSION_PASSED", "payload": payload, "payload_sha256": gates.canonical_sha(payload),
            "source": "scripts/research/alpha_scan_v2_admission.py", "broker_execution_enabled": False}


def recorded(ctx: dict) -> dict | None:
    """The ADMISSION-PASSED row for this manifest and code map, if any."""
    return next((r for r in ctx["rows"] if r.get("event_id") == event_id(ctx)), None)


def latest_for_manifest(ctx: dict) -> dict | None:
    """The latest ADMISSION-PASSED row for this manifest, whatever its code map (the one ADMISSION.json belongs to)."""
    found = [r for r in engine.named(ctx["rows"], engine.ADMISSION_PASSED, None)
             if (r.get("payload") or {}).get("manifest_sha256") == ctx["manifest_sha256"]]
    return found[-1] if found else None


def report_on_disk(row: dict) -> str | None:
    """None when ADMISSION.json on disk is the recorded report; otherwise a warning."""
    path, want = OUT / REPORT_NAME, (row.get("payload") or {}).get("report_sha256")
    if not path.exists():
        return f"WARNING: {REPORT_NAME} is missing; the recorded report_sha256 is {want}"
    have = gates.sha_file(path)
    if have != want:
        return f"WARNING: {REPORT_NAME} on disk has sha256 {have}, not the recorded report_sha256 {want}"
    return None


def record(rows: list[dict] | None = None) -> int:
    from src.research import experiment_registry as registry
    ctx = gate(rows)
    row = recorded(ctx)
    if row is not None:
        print(engine.ADMISSION_PASSED, "already recorded for this manifest and code map; nothing written")
        warning = report_on_disk(row)
        if warning:
            print(warning, file=sys.stderr)
        else:
            print(f"{REPORT_NAME} on disk matches the recorded report_sha256")
        return 0
    report = admit(ctx)
    path, report_sha = write_report(report)
    print(summary(report))
    if not report["passed"]:
        failed = [k for k, v in report["checks"].items() if not v]
        raise SystemExit(f"not recorded: the admission failed ({', '.join(failed)}); see {path.name}")
    if not registry.append_event(admission_event(ctx, report, report_sha)):
        raise SystemExit(f"{engine.ADMISSION_PASSED} was not written")
    print(engine.ADMISSION_PASSED, "recorded")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--record", action="store_true",
                    help="append ADMISSION-PASSED if every check passes (main session only)")
    args = ap.parse_args()
    return record() if args.record else dry_run()


def dry_run(rows: list[dict] | None = None) -> int:
    """Checks and report only. Once any ADMISSION-PASSED exists for this manifest (whatever its code map), the report
    goes to ADMISSION.dryrun.json and is compared with the latest such row's report_sha256; ADMISSION.json is never
    overwritten."""
    ctx = gate(rows)
    row = latest_for_manifest(ctx)
    report = admit(ctx)
    path, report_sha = write_report(report, REPORT_NAME if row is None else DRYRUN_NAME)
    print(summary(report))
    print(f"report: {path.name} sha256 {report_sha}; nothing recorded")
    if row is not None:
        same = report_sha == (row.get("payload") or {}).get("report_sha256")
        code = "this" if row.get("event_id") == event_id(ctx) else "another"
        print(f"{engine.ADMISSION_PASSED} {row.get('event_id')} exists for this manifest ({code} code map); "
              f"{REPORT_NAME} left as recorded; the dry-run report {'equals' if same else 'DIFFERS FROM'} its "
              "report_sha256")
        warning = report_on_disk(row)
        if warning:
            print(warning, file=sys.stderr)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
