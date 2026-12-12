#!/usr/bin/env python3
"""TF-MNQ-C1-INDEPENDENT-02: admit, run once, verify and record (spec docs/research/c1_hist_b/SPEC_v1.json).

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/c1_hist_b.py admit    # binding before any outcome
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/c1_hist_b.py run      # once; refuses if any run output exists
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/c1_hist_b.py verify   # rebuild + second implementation
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/c1_hist_b.py record   # registry outcomes and disposition

`admit` reads the raw Databento files (hash-checked against their registry receipts), checks the contract definitions,
applies the collector's roll and admission rules session by session, and writes ADMISSION.json: admitted and refused
sessions, the canonical bar hash, and the hashes of every implementation file. It records that binding in the registry.
`run` refuses unless every bound hash still matches. Evidence: reports/research/c1_hist_b_v1/ (gitignored).
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
import tempfile
from datetime import date, datetime, timezone
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402

from src.backtest.futures_acquisition import contract_windows  # noqa: E402
from src.backtest.gold import registry_events as events  # noqa: E402
from src.paper_execution import environment  # noqa: E402
from src.paper_execution.journal import Journal  # noqa: E402
from src.paper_execution.runner import minute_frame, reward_label  # noqa: E402
from src.research import c1_hist_b as B  # noqa: E402
from src.research import c1_trade_check as ck  # noqa: E402
from src.research.experiment_registry import read_registry, record_spec_experiment_outcome  # noqa: E402

OUT = ROOT / "reports/research/c1_hist_b_v1"
RAW = ROOT / "data/futures/c1_hist_b_v1/raw"
ADMISSION = OUT / "ADMISSION.json"
ADMISSION_EVENT = "DATA-DATABENTO-NQ-C1-HIST-B-v1-ADMISSION"
# v2 rebinds the implementation after the journal-only repair (TF-MNQ-C1-INDEPENDENT-02-TECHNICAL-FAILURE-1); bars unchanged
ADMISSION_V2 = OUT / "ADMISSION_v2.json"
ADMISSION_EVENT_V2 = "DATA-DATABENTO-NQ-C1-HIST-B-v1-ADMISSION-v2"
FAILURE = "TF-MNQ-C1-INDEPENDENT-02-TECHNICAL-FAILURE-1"
ACQ = "DATA-DATABENTO-NQ-C1-HIST-B-v1"
IMPLEMENTATION = ("src/research/c1_hist_b.py", "src/research/c1_hist_calendar.py", "src/research/c1_trade_check.py",
                  "scripts/research/c1_hist_b.py", "scripts/research/c1_hist_databento.py", "tests/reference/fill_reference.py",
                  "src/research/prospective_futures_collector.py", "src/backtest/futures_data_audit.py",
                  "src/backtest/futures_acquisition.py", "src/backtest/replay_engine.py")
SYMBOLS = {"NQM9", "NQU9", "NQZ9", "NQH0", "NQM0", "NQU0", "NQZ0", "NQH1", "NQM1", "NQU1", "NQZ1", "NQH2", "NQM2", "NQU2",
           "NQZ2", "NQH3"}


def sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def calendar(spec: dict) -> dict:
    path = ROOT / spec["calendar"]["file"]
    if sha(path) != spec["calendar"]["sha256"]:
        raise SystemExit("refused: calendar hash differs from the spec")
    return json.loads(path.read_text())


def preflight(spec: dict, spec_sha: str) -> None:
    regs = [r for r in read_registry() if r.get("event_type") == "experiment_registration" and r.get("strategy_id") in spec["trials"]]
    if len(regs) != len(spec["trials"]) or any(r["spec_sha256"] != spec_sha for r in regs):
        raise SystemExit("refused: the six registrations bound to this spec are not all present")
    bad = [p for p, h in spec["strategy"]["sources"].items() if sha(ROOT / p) != h]
    now = environment.runtime()
    bad += [f"runtime {k}" for k, v in spec["strategy"]["runtime"].items() if now.get(k) != v]
    if bad:
        raise SystemExit(f"refused: pinned forward sources or runtime changed: {bad}")


def raw_files_checked() -> dict:
    receipts = {r["payload"]["sha256"]: r["name"] for r in read_registry()
                if r.get("event_type") == "dataset_acquisition_receipt" and r.get("payload", {}).get("acquisition") == ACQ}
    files = {}
    for p in sorted(RAW.glob("*.csv")):
        h = sha(p)
        if h not in receipts:
            raise SystemExit(f"refused: {p.name} has no matching acquisition receipt")
        files[p.name] = {"sha256": h, "bytes": p.stat().st_size, "receipt": receipts[h]}
    if len(files) != 8:
        raise SystemExit(f"refused: expected 8 raw files, found {len(files)}")
    return files


def admit() -> int:
    spec, spec_sha = B.load_spec()
    preflight(spec, spec_sha)
    if ADMISSION.exists():
        raise SystemExit("refused: ADMISSION.json exists; the binding is written once")
    files = raw_files_checked()
    cal = calendar(spec)
    defs = B.definitions(RAW, SYMBOLS)
    expected = {w.ticker: w.expiry.isoformat() for w in contract_windows("NQ", date(2019, 5, 1), date(2022, 10, 22))}
    def_issues = []
    for s in sorted(SYMBOLS):
        d = defs.get(s)
        if d is None:
            def_issues.append(f"{s}: no definition")
            continue
        if str(d["expiration"])[:10] != expected.get(s):
            def_issues.append(f"{s}: expiration {d['expiration']} vs third Friday {expected.get(s)}")
        if float(d["min_price_increment"]) != B.TICK:
            def_issues.append(f"{s}: min_price_increment {d['min_price_increment']}")
        if d["instrument_class"] != "F":
            def_issues.append(f"{s}: instrument_class {d['instrument_class']}")
    if def_issues:
        raise SystemExit(f"refused: contract definitions disagree: {def_issues}")
    raw = B.load_raw(RAW, SYMBOLS)
    adm = B.admit(raw, cal["scheduled_sessions"], cal["early_close"])
    frame, frame_sha = B.canonical(adm["frames"])
    warmup, evaluation = adm["admitted"][:spec["warmup_sessions"]], adm["admitted"][spec["warmup_sessions"]:]
    holidays_with_full_rth = [h for h in cal["nyse_full_holidays"]
                              if any(len(g) == 390 for (t, d), g in raw.items() if d == h)]
    binding = {"id": spec["id"], "spec_sha256": spec_sha, "written_at": datetime.now(timezone.utc).isoformat(),
               "label": "Admission binding, written before any outcome. Nothing here is a strategy result.",
               "raw_files": files, "definitions": defs, "implementation": {p: sha(ROOT / p) for p in IMPLEMENTATION},
               "runtime": environment.runtime(), "scheduled_sessions": len(cal["scheduled_sessions"]),
               "admitted_sessions": len(adm["admitted"]), "warmup": warmup, "evaluation_sessions": evaluation,
               "refused": adm["refused"], "selected_contract_by_session": {r["session"]: r["selected_contract"] for r in adm["rows"]},
               "roll_sessions": [b["session"] for a, b in zip(adm["rows"], adm["rows"][1:]) if a["selected_contract"] != b["selected_contract"]],
               "canonical_bars": {"rows": len(frame), "sha256": frame_sha},
               "calendar_check": {"nyse_holidays_with_390_rth_minutes_in_any_contract": holidays_with_full_rth}}
    OUT.mkdir(parents=True, exist_ok=True)
    ADMISSION.write_text(json.dumps(binding, indent=1, default=str) + "\n")
    events.record("dataset_admission", ADMISSION_EVENT,
                  {"instrument": "NQ", "for": spec["id"], "spec_sha256": spec_sha, "admission_file": str(ADMISSION.relative_to(ROOT)),
                   "admission_sha256": sha(ADMISSION), "admitted_sessions": len(adm["admitted"]), "evaluation_sessions": len(evaluation),
                   "refused_sessions": len(adm["refused"]), "canonical_bars_sha256": frame_sha,
                   "implementation": binding["implementation"]}, source="scripts/research/c1_hist_b.py")
    reasons = {}
    for r in adm["refused"]:
        key = "early_close" if r["early_close"] else ";".join(sorted({i.split(":", 1)[1].split(":")[0] for i in r["issues"]}))
        reasons[key] = reasons.get(key, 0) + 1
    print(json.dumps({"admitted": len(adm["admitted"]), "evaluation": len(evaluation), "refused": len(adm["refused"]),
                      "refused_by_reason": reasons, "rolls": binding["roll_sessions"], "canonical_sha256": frame_sha,
                      "holidays_with_full_rth": holidays_with_full_rth}, indent=1))
    return 0


def rebind() -> int:
    """After the recorded technical failure: same bars and sessions, new implementation hashes, before any outcome."""
    spec, spec_sha = B.load_spec()
    preflight(spec, spec_sha)
    if ADMISSION_V2.exists():
        raise SystemExit("refused: ADMISSION_v2.json exists")
    if not events.find("research_decision", FAILURE):
        raise SystemExit("refused: the technical failure is not recorded")
    v1 = json.loads(ADMISSION.read_text())
    cal = calendar(spec)
    raw_files_checked()
    adm = B.admit(B.load_raw(RAW, SYMBOLS), cal["scheduled_sessions"], cal["early_close"])
    _, frame_sha = B.canonical(adm["frames"])
    if frame_sha != v1["canonical_bars"]["sha256"] or adm["admitted"][spec["warmup_sessions"]:] != v1["evaluation_sessions"]:
        raise SystemExit("refused: re-admitted bars differ from v1")
    v2 = {**v1, "written_at": datetime.now(timezone.utc).isoformat(), "version": 2, "supersedes": {"file": ADMISSION.name, "sha256": sha(ADMISSION)},
          "reason": f"{FAILURE} (journal-only repair in src/research/c1_hist_b.py: OneFilteredRecordPerBar)",
          "implementation": {p: sha(ROOT / p) for p in IMPLEMENTATION}}
    ADMISSION_V2.write_text(json.dumps(v2, indent=1, default=str) + "\n")
    changed = sorted(p for p in IMPLEMENTATION if v1["implementation"][p] != v2["implementation"][p])
    events.record("dataset_admission", ADMISSION_EVENT_V2,
                  {"instrument": "NQ", "for": spec["id"], "spec_sha256": spec_sha, "admission_file": str(ADMISSION_V2.relative_to(ROOT)),
                   "admission_sha256": sha(ADMISSION_V2), "supersedes_sha256": sha(ADMISSION), "canonical_bars_sha256": frame_sha,
                   "implementation_changed": changed, "reason": FAILURE}, source="scripts/research/c1_hist_b.py")
    print(json.dumps({"rebound": ADMISSION_V2.name, "implementation_changed": changed, "bars_unchanged": True}))
    return 0


def binding_file() -> tuple[Path, str]:
    return (ADMISSION_V2, ADMISSION_EVENT_V2) if ADMISSION_V2.exists() else (ADMISSION, ADMISSION_EVENT)


def bound() -> tuple[dict, str, dict, dict]:
    spec, spec_sha = B.load_spec()
    preflight(spec, spec_sha)
    path, name = binding_file()
    binding = json.loads(path.read_text())
    rows = [r for r in read_registry() if r.get("event_type") == "dataset_admission" and r.get("name") == name]
    if len(rows) != 1 or rows[0]["payload"]["admission_sha256"] != sha(path):
        raise SystemExit(f"refused: {path.name} differs from its registry binding")
    changed = [p for p, h in binding["implementation"].items() if sha(ROOT / p) != h]
    if changed:
        raise SystemExit(f"refused: implementation changed since admission: {changed}")
    return spec, spec_sha, binding, calendar(spec)


def rebuild(out_dir: Path, spec, spec_sha, binding, cal) -> dict:
    raw_files_checked()
    raw = B.load_raw(RAW, SYMBOLS)
    adm = B.admit(raw, cal["scheduled_sessions"], cal["early_close"])
    frame, frame_sha = B.canonical(adm["frames"])
    if frame_sha != binding["canonical_bars"]["sha256"] or adm["admitted"][spec["warmup_sessions"]:] != binding["evaluation_sessions"]:
        raise SystemExit("refused: re-admitted bars differ from the binding")
    data = minute_frame(frame, "NQ")
    reports = B.run_all(out_dir, data=data, spec=spec, spec_sha=spec_sha, binding_sha=sha(binding_file()[0]), calendar=cal,
                        evaluation=binding["evaluation_sessions"])
    evaluation = B.evaluate(spec, reports, binding["evaluation_sessions"])
    (out_dir / "evaluation.json").write_text(json.dumps(evaluation, indent=2, default=str) + "\n")
    desc = B.descriptive(spec, reports, binding["evaluation_sessions"])
    (out_dir / "descriptive.json").write_text(json.dumps(desc, indent=2, default=str) + "\n")
    return {"evaluation": evaluation, "descriptive": desc}


def run() -> int:
    spec, spec_sha, binding, cal = bound()
    runs = OUT / "runs"
    if runs.exists() or (OUT / "RESULT.json").exists():
        raise SystemExit("refused: B has already run; it runs once")
    runs.mkdir(parents=True)
    result = rebuild(runs, spec, spec_sha, binding, cal)
    e = result["evaluation"]
    attempt1 = OUT / "runs_attempt1_failed/acct_s1"
    same = {f: (attempt1 / f).read_bytes() == (runs / "acct_s1" / f).read_bytes() for f in ("journal.jsonl", "report.json")} \
        if attempt1.exists() else None
    summary = {"id": spec["id"], "spec_sha256": spec_sha, "admission": binding_file()[0].name, "admission_sha256": sha(binding_file()[0]),
               "ran_at": datetime.now(timezone.utc).isoformat(), "attempt": 2 if attempt1.exists() else 1,
               "attempt1_acct_s1_identical": same,
               "category": "preregistered independent historical test (not forward evidence); simulated fills",
               "verdict": e["verdict"], "label": e["label"], "primary_trades": e["primary_trades"],
               "evaluation_sessions": e["evaluation_sessions"], "H1": e["H1_mean_net_r"], "H2": e["H2_vs_control"], "H3": e["H3_stress"],
               "holm_adjusted_p": e["holm_adjusted_p"],
               "files": {p.relative_to(OUT).as_posix(): sha(p) for p in sorted(runs.rglob("*")) if p.is_file()}}
    (OUT / "RESULT.json").write_text(json.dumps(summary, indent=1, default=str) + "\n")
    print(json.dumps({k: summary[k] for k in ("verdict", "label", "primary_trades", "evaluation_sessions", "H1", "H2", "H3")}, indent=1, default=str))
    return 0


def bars_lookup(binding: dict):
    """Independent of the admission code: plain pandas over the raw files, the bound contract per session."""
    sel = binding["selected_contract_by_session"]
    frames = []
    for p in sorted(RAW.glob("ohlcv-1m_*.csv")):
        df = pd.read_csv(p, usecols=["ts_event", "open", "high", "low", "close", "symbol"])
        ts = pd.to_datetime(df.ts_event, utc=True)
        et = ts.dt.tz_convert("America/New_York")
        df = df.assign(ms=(ts - pd.Timestamp(0, tz="UTC")) // pd.Timedelta(milliseconds=1), mod=et.dt.hour * 60 + et.dt.minute,
                       day=et.dt.date.astype(str))
        df = df[(df.mod >= 570) & (df.mod < 960) & df.day.isin(sel.keys())]
        frames.append(df[df.symbol == df.day.map(sel)])
    f = pd.concat(frames).sort_values("ms")
    out = {}
    for d, g in f.groupby("day"):
        out[d] = [(int(r.ms), int(r.mod), round(r.open / .25), round(r.high / .25), round(r.low / .25), round(r.close / .25))
                  for r in g.itertuples()]
    return lambda s: out[s]


def verify() -> int:
    spec, spec_sha, binding, cal = bound()
    runs = OUT / "runs"
    result = {"chains": {}, "rebuild_identical": {}, "trade_check": {}}
    for run_name in spec["runs"]:
        try:
            Journal(runs / run_name / "journal.jsonl").rows()
            result["chains"][run_name] = "OK"
        except Exception as exc:
            result["chains"][run_name] = f"CORRUPT: {type(exc).__name__}: {exc}"
    with tempfile.TemporaryDirectory(prefix="c1_hist_b_verify_") as tmp:
        copy = Path(tmp) / "runs"
        copy.mkdir()
        rebuild(copy, spec, spec_sha, binding, cal)
        for p in sorted(runs.rglob("*")):
            if p.is_file():
                q = copy / p.relative_to(runs)
                result["rebuild_identical"][p.relative_to(runs).as_posix()] = q.exists() and q.read_bytes() == p.read_bytes()
    bars = bars_lookup(binding)
    for trial, t in spec["trials"].items():
        rep = json.loads((runs / t["run"] / "report.json").read_text())
        arm = f"{spec['id']}:{t['run']}:{reward_label(Fraction(t['reward']))}"
        r = ck.check_arm(runs / t["run"] / "journal.jsonl", rep, arm, reward=Fraction(t["reward"]), slip=spec["runs"][t["run"]]["slip"],
                         bars=bars, flat_minute=spec["strategy"]["flat_et_minute"])
        result["trade_check"][trial] = {k: r[k] for k in ("trades", "matches", "ambiguous_minutes", "verdict")} | {"mismatches": r["mismatches"][:20]}
    read_registry()                                          # re-verifies the registry chain
    result["registry_chain"] = "OK"
    result["verdict"] = "VERIFIED" if (all(v == "OK" for v in result["chains"].values()) and all(result["rebuild_identical"].values())
                                       and all(v["verdict"] == "MATCH" for v in result["trade_check"].values())) else "FAILED"
    (OUT / "VERIFICATION.json").write_text(json.dumps(result, indent=1, default=str) + "\n")
    print(json.dumps({"verdict": result["verdict"], "chains": result["chains"],
                      "rebuild_identical": all(result["rebuild_identical"].values()), "files_compared": len(result["rebuild_identical"]),
                      "trade_check": {k[25:]: {x: v[x] for x in ("trades", "matches", "verdict")} for k, v in result["trade_check"].items()}}, indent=1))
    return 0 if result["verdict"] == "VERIFIED" else 1


def record() -> int:
    spec, spec_sha, binding, cal = bound()
    res, ver = json.loads((OUT / "RESULT.json").read_text()), json.loads((OUT / "VERIFICATION.json").read_text())
    if ver["verdict"] != "VERIFIED":
        raise SystemExit("refused: verification has not passed")
    desc = json.loads((OUT / "runs/descriptive.json").read_text())
    now = datetime.now(timezone.utc).isoformat()
    for trial in spec["trials"]:
        record_spec_experiment_outcome(strategy_id=trial, spec_sha256=spec_sha, status="EXECUTED_VERIFIED", source="scripts/research/c1_hist_b.py",
                                       recorded_at=now, outcome={"verdict_of_group": res["verdict"], "label": res["label"],
                                                                 "role": spec["trials"][trial]["role"], **desc[trial],
                                                                 "result_sha256": sha(OUT / "RESULT.json"), "verification_sha256": sha(OUT / "VERIFICATION.json")})
    events.record("research_decision", f"{spec['id']}-DISPOSITION-1",
                  {"instrument": "MNQ (NQ bars)", "verdict": res["verdict"], "label": res["label"], "primary_trades": res["primary_trades"],
                   "H1": res["H1"], "H2": res["H2"], "H3": res["H3"], "result_sha256": sha(OUT / "RESULT.json"),
                   "verification": ver["verdict"], "consequence": "B's verdict does not change forward protocol v2 (spec prohibition)"},
                  source="scripts/research/c1_hist_b.py")
    print(f"recorded {len(spec['trials'])} outcomes and the disposition; registry rows {len(read_registry())}")
    return 0


if __name__ == "__main__":
    step = sys.argv[1] if len(sys.argv) > 1 else ""
    raise SystemExit({"admit": admit, "rebind": rebind, "run": run, "verify": verify, "record": record}.get(step, lambda: (_ for _ in ()).throw(SystemExit("usage: admit|rebind|run|verify|record")))())
