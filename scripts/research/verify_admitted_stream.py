"""Verify the admission-bound iterator end to end against a sealed, already-registered run. Registers nothing.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/verify_admitted_stream.py [PRESET_ID]
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/verify_admitted_stream.py --stream-only PRESET_ID SLIP   # memory probe

Checks: (1) every streamed session equals the admitted snapshot's slice; (2) the batch engine on the snapshot equals the
sealed saved run (compare_with_batch); (3) the streamed run's trades, decisions, sessions, equity and session hashes equal
the batch run row for row, metrics agree and the event chain matches, at 1 and 3 ticks; (4) a repeated stream gives the
same output digest; (5) a stream-only process (no snapshot loaded) reports its peak memory and the same digest;
(6) the registry file is byte-identical before and after. Writes one compact receipt under reports/research/streaming_v1/.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import resource
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

PRESET = "TF-CLAUDE-HTF-MNQ-OR_RETEST-5-2R-v2"


def peak_mib() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024 ** 2 if sys.platform == "darwin" else 1024)


class Digest:
    def __init__(self, expect=None):
        # Every expected kind starts at 0, so a scenario with no trades compares equal to its expected zero counts.
        self.h, self.count, self.expect, self.mismatch = hashlib.sha256(), {k: 0 for k in (expect or {})}, expect, []

    def __call__(self, kind, row):
        i = self.count.get(kind, 0)
        self.count[kind] = i + 1
        self.h.update(json.dumps([kind, row], sort_keys=True, default=str).encode())
        if self.expect is not None and (i >= len(self.expect[kind]) or row != self.expect[kind][i]):
            self.mismatch.append([kind, i])


def setup(preset_id):
    from src.backtest import replay_service as service, research_workbench as w
    from src.backtest.admitted_stream import canonical_binding, check_binding
    info = canonical_binding()
    check_binding(info, "MNQ")
    preset, _ = service._config(preset_id)
    return service, w, info, preset["config"]


def stream_only(preset_id: str, slip: int) -> int:
    from src.backtest import replay_engine as R
    from src.backtest.admitted_stream import admitted_sessions
    from src.backtest.streaming_replay import run_sessions
    _, _, info, config = setup(preset_id)
    d, rec = Digest(), {}
    t0 = time.time()
    res = run_sessions(admitted_sessions(info, receipt=rec), config, info, model=R.EXECUTION_MODEL, slip=slip, sink=d)
    print(json.dumps({"digest": d.h.hexdigest(), "chain": res["chain_sha256"], "peak_rss_mib": round(peak_mib(), 1),
                      "seconds": round(time.time() - t0, 2), "frames_sha256": rec.get("frames_sha256")}))
    return 0


def main(preset_id: str, *, output_root: Path | None = None) -> int:
    if preset_id == "ALL":
        return sweep()
    import pandas as pd
    from src.backtest import replay_engine as R
    from src.backtest.admitted_stream import admitted_sessions, check_binding
    from src.backtest.streaming_replay import run_sessions
    from src.research import storage_guard
    destination = output_root if output_root is not None else ROOT / "reports/research/streaming_v1"
    storage_guard.check(.05, destination=destination)
    from src.backtest import admitted_stream, streaming_replay, research_execution, research_signals, research_workbench
    source_files = [Path(__file__).resolve()] + [Path(m.__file__).resolve() for m in
                    (admitted_stream, streaming_replay, R, research_execution, research_signals, research_workbench)]
    source_hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in source_files}
    registry = ROOT / "data/research/experiment_registry.jsonl"
    before = hashlib.sha256(registry.read_bytes()).hexdigest()
    service, w, info, config = setup(preset_id)
    check_binding(info, "MNQ")
    snapshot = pd.read_pickle(ROOT / info["snapshot"])                  # verification reference only
    out = {"preset": preset_id, "binding": {k: info[k] for k in ("snapshot", "sha256", "source", "source_sha256", "admission_sha256")},
           "sessions": len(info["admitted_sessions"]), "evaluation_sessions": len(info["evaluation_sessions"])}
    # (1) iterator fidelity, session by session
    bad, rec = [], {}
    for frame in admitted_sessions(info, receipt=rec):
        day = frame["session_end_date"].iloc[0]
        ref = snapshot.loc[snapshot["session_end_date"].astype(str) == day].reset_index(drop=True)
        try:
            pd.testing.assert_frame_equal(frame.reset_index(drop=True), ref[frame.columns], check_dtype=True)
        except AssertionError as e:
            bad.append([day, str(e).splitlines()[0][:160]])
    out["iterator"] = {**rec, "session_mismatches": len(bad), "examples": bad[:3],
                       "columns_match": list(snapshot.columns) == list(frame.columns)}
    seals = w.read(service.STUDY / "CHECKSUMS.json")
    verification_path = service.STUDY / "verification.json"
    if w.sha(verification_path) != seals.get("verification.json"):
        raise ValueError("Historical verification receipt seal changed")
    historical = w.read(verification_path)
    if historical.get("verification") != "PASSED" or historical.get("data_sha256") != info["sha256"]:
        raise ValueError("Historical reference is not verified against this admitted dataset")
    out["reference_verification_sha256"] = w.sha(verification_path)
    out["scenarios"] = {}
    for slip in (1, 3):
        path = service.STUDY / "runs" / preset_id / service.SAVED[slip]
        if w.sha(path) != seals[str(path.relative_to(service.STUDY))]:
            raise ValueError("Sealed result changed")
        base = R.ReplayEngine(R.MinuteData(snapshot), config, info, slip=slip).run()
        saved_diff = R.compare_with_batch(base.result(), w.read(path))
        expect = {"trade": base.trades, "decision": base.decisions, "session": base.sessions, "equity": base.equity,
                  "session_hash": [{"session": d, "sha256": h} for d, h in base.session_hashes.items()]}
        d = Digest(expect)
        res = run_sessions(admitted_sessions(info), config, info, model=R.EXECUTION_MODEL, slip=slip, sink=d)
        metric_diff = []
        for k, v in base.result()["metrics"].items():
            a = res["metrics"].get(k)
            if isinstance(v, float):
                ok = a is not None and math.isclose(a, v, abs_tol=1e-8, rel_tol=1e-11)
            elif isinstance(v, list):
                ok = isinstance(a, list) and len(a) == len(v) and all(x == y or (x is not None and y is not None and math.isclose(x, y, abs_tol=1e-8, rel_tol=1e-11)) for x, y in zip(a, v))
            else:
                ok = a == v
            if not ok:
                metric_diff.append(k)
        trades = base.trades
        out["scenarios"][str(slip)] = {
            "saved_sha256": w.sha(path), "saved_differences": len(saved_diff), "row_counts": d.count,
            "expected_counts": {k: len(v) for k, v in expect.items()}, "row_mismatches": len(d.mismatch),
            "metric_differences": metric_diff, "chain_matches": res["chain_sha256"] == base.chain, "output_sha256": d.h.hexdigest(),
            "trades": [{k: t.get(k) for k in ("entry_time", "exit_time", "side", "quantity", "entry", "exit", "fees", "net_pnl", "exit_reason")}
                       for t in trades][:10],
            "net_profit": res["metrics"]["net_profit"], "closed_trade_max_drawdown": res["metrics"]["closed_trade_max_drawdown"],
            "minute_close_max_drawdown": res["metrics"]["minute_close_max_drawdown"], "fees": res["metrics"]["fees"]}
    del snapshot, base, expect, d
    # (4) repeat and (5) stream-only process
    d2 = Digest()
    run_sessions(admitted_sessions(info), config, info, model=R.EXECUTION_MODEL, slip=1, sink=d2)
    out["repeat_identical"] = d2.h.hexdigest() == out["scenarios"]["1"]["output_sha256"]
    probe = subprocess.run([sys.executable, __file__, "--stream-only", preset_id, "1"], capture_output=True, text=True, timeout=600,
                           env={**os.environ, "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1", "PYTHONDONTWRITEBYTECODE": "1"})
    out["stream_only_process"] = json.loads(probe.stdout.strip().splitlines()[-1]) if probe.returncode == 0 else {"error": probe.stderr[-300:]}
    out["stream_only_digest_matches"] = out["stream_only_process"].get("digest") == out["scenarios"]["1"]["output_sha256"]
    out["registry_unchanged"] = hashlib.sha256(registry.read_bytes()).hexdigest() == before
    out["peak_rss_mib_with_reference_snapshot"] = round(peak_mib(), 1)
    out["source_hashes"] = source_hashes
    out["sources_unchanged"] = source_hashes == {p.name: w.sha(p) for p in source_files}
    out["verified_at"] = datetime.now(timezone.utc).isoformat()
    s = out["scenarios"]
    out["status"] = "PASS" if (out["iterator"]["columns_match"] and out["iterator"]["session_mismatches"] == 0 and out["iterator"]["sessions"] == out["sessions"]
                               and all(v["saved_differences"] == 0 and v["row_mismatches"] == 0 and not v["metric_differences"]
                                       and v["chain_matches"] and v["row_counts"] == v["expected_counts"] for v in s.values())
                               and out["repeat_identical"] and out["stream_only_digest_matches"] and out["registry_unchanged"] and out["sources_unchanged"]) else "FAIL"
    storage_guard.check(.05, destination=destination)
    body = json.dumps(out, indent=1, default=str) + "\n"
    receipt_sha = hashlib.sha256(body.encode()).hexdigest()
    target = destination / f"VERIFY-ADMITTED-{preset_id}-{receipt_sha[:24]}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("x") as handle:
        handle.write(body)
        handle.flush()
        os.fsync(handle.fileno())
    print(json.dumps({k: out[k] for k in ("status", "sessions", "repeat_identical", "stream_only_digest_matches", "registry_unchanged",
                                          "peak_rss_mib_with_reference_snapshot")}))
    print("iterator:", {k: out["iterator"][k] for k in ("sessions", "rows", "session_mismatches", "columns_match")})
    for slip, v in s.items():
        print(f"slip {slip}:", {k: v[k] for k in ("saved_differences", "row_counts", "row_mismatches", "metric_differences", "chain_matches",
                                                    "net_profit", "closed_trade_max_drawdown", "fees")})
    print("stream-only:", out["stream_only_process"], "|", target)
    return 0 if out["status"] == "PASS" else 1


def sweep(attempts: int = 2) -> int:
    """Unattended: reproduce every sealed preset of the registered study from the admitted stream, one at a time.

    Registers nothing. A failed preset is retried once; the replay is deterministic, so a repeated failure is reported,
    never hidden. The sweep continues past failures and writes one compact, content-addressed summary receipt.
    """
    from src.backtest import replay_service as service
    from src.research import storage_guard
    registry = ROOT / "data/research/experiment_registry.jsonl"
    before = hashlib.sha256(registry.read_bytes()).hexdigest()
    plan, changed = service.study()
    if changed:
        raise SystemExit("refused: registered study sources changed: " + ", ".join(changed))
    ids = [x["config"]["id"] for x in plan["presets"] if (service.STUDY / "runs" / x["config"]["id"]).is_dir()]
    results, started = [], time.time()
    for pid in ids:
        record = {"preset": pid, "attempts": []}
        for n in range(1, attempts + 1):
            t0 = time.time()
            try:
                code = main(pid)
                record["attempts"].append({"n": n, "exit_code": code, "seconds": round(time.time() - t0, 1)})
            except Exception as exc:                                   # recorded; retried once
                record["attempts"].append({"n": n, "error": f"{type(exc).__name__}: {str(exc)[:200]}", "seconds": round(time.time() - t0, 1)})
            if record["attempts"][-1].get("exit_code") == 0:
                break
        record["status"] = "PASS" if record["attempts"][-1].get("exit_code") == 0 else "FAIL"
        results.append(record)
    summary = {"kind": "UNATTENDED REPRODUCTION SWEEP (registers nothing; reproduction, not validation)",
               "study": str(service.STUDY.relative_to(ROOT)), "presets": len(ids),
               "passed": sum(r["status"] == "PASS" for r in results), "failed": [r["preset"] for r in results if r["status"] != "PASS"],
               "retried": [r["preset"] for r in results if len(r["attempts"]) > 1], "results": results,
               "registry_unchanged": hashlib.sha256(registry.read_bytes()).hexdigest() == before,
               "seconds": round(time.time() - started, 1), "peak_rss_mib": round(peak_mib(), 1),
               "finished_at": datetime.now(timezone.utc).isoformat()}
    destination = ROOT / "reports/research/streaming_v1"
    storage_guard.check(.05, destination=destination)
    body = json.dumps(summary, indent=1) + "\n"
    target = destination / f"SWEEP-{hashlib.sha256(body.encode()).hexdigest()[:24]}.json"
    with target.open("x") as handle:
        handle.write(body)
        handle.flush()
        os.fsync(handle.fileno())
    print(json.dumps({k: summary[k] for k in ("presets", "passed", "failed", "retried", "registry_unchanged", "seconds", "peak_rss_mib")}), "|", target)
    return 0 if summary["passed"] == len(ids) and summary["registry_unchanged"] else 1


if __name__ == "__main__":
    from src.arca_mcp.resource_budget import start_watchdog
    resource.setrlimit(resource.RLIMIT_CPU, (1800, 1830))
    start_watchdog(lambda reason: print(reason, file=sys.stderr, flush=True), memory_mb=1500, seconds=1800)
    if sys.argv[1:2] == ["--stream-only"]:
        raise SystemExit(stream_only(sys.argv[2], int(sys.argv[3])))
    raise SystemExit(main(sys.argv[1] if len(sys.argv) > 1 else PRESET))
