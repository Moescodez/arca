#!/usr/bin/env python3
"""Cross-host equivalence fingerprint for the MNQ-C1 forward engine. Synthetic sessions only: no provider data,
no network, nothing outside a temporary directory except the fingerprint file.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/paper/cloud_equivalence.py              # write this host's fingerprint
    OMP_NUM_THREADS=1 .venv/bin/python scripts/paper/cloud_equivalence.py --compare A.json B.json

Each scenario runs the unchanged pinned engine (`forward.rebuild`) on the synthetic market of tests/test_c1_forward.py:
  one_pass      24 sessions in one rebuild
  incremental   20 (refused: warm-up), then 22, then 24: must end identical to one_pass
  duplicate     the 24-session rebuild run twice: the second must change nothing
  interrupted   22 sessions, then a crash's leftover staging files, then 24: must end identical to one_pass
  late_feed     sessions 21-22 collected 5 days late (a network outage): flagged backfilled, nothing else differs
  missing_bar   session 21 lacks a minute: refused, and the next session has no prior-session levels
A candidate host must reproduce this host's events, reports and evaluation exactly. Two values legitimately depend on
the host and are normalised away: the runtime recorded in each journal header and the protocol file's hash, which
covers that runtime. On the same runtime the journals must also match byte for byte.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import platform
import socket
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.paper_execution import environment, forward  # noqa: E402

spec = importlib.util.spec_from_file_location("c1_forward_fixtures_equiv", ROOT / "tests/test_c1_forward.py")
F = importlib.util.module_from_spec(spec)
spec.loader.exec_module(F)
OUT = ROOT / "reports/paper/equivalence"


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def normalised_events(path: Path) -> list[dict]:
    events = [json.loads(line)["event"] for line in path.read_text().splitlines()]
    for e in events:
        if e["type"] == "RUN_STARTED":
            e["feed"] = {k: v for k, v in e["feed"].items() if k not in ("runtime", "protocol_sha256")}
    return events


def fingerprint(out: Path, extra: dict | None = None) -> dict:
    runs = {}
    for run in forward.RUNS:
        journal = out / run / "journal.jsonl"
        report = json.loads((out / run / "report.json").read_text())
        runs[run] = {"events_sha256": sha(json.dumps(normalised_events(journal), sort_keys=True).encode()),
                     "journal_bytes_sha256": sha(journal.read_bytes()),
                     "arms_sha256": sha(json.dumps({k.rsplit(":", 1)[1]: {"stats": a["stats"], "trades": a["trades"],
                                                                         "risk_events": a["risk_events"],
                                                                         "halted": a["halted"]}
                                                    for k, a in report["arms"].items()}, sort_keys=True).encode()),
                     "trades": sum(a["stats"]["trades"] for a in report["arms"].values())}
    evaluation = json.loads((out / "evaluation.json").read_text())
    return {"runs": runs, "evaluation_sha256": sha(json.dumps(evaluation, sort_keys=True).encode()),
            "evaluation_label": evaluation["label"], **(extra or {})}


def build(tmp: Path, name: str, steps, sessions_fn=None, drop=None) -> Path:
    out = F.protocol(tmp / name)
    for n in steps:
        sessions, load = F.market(n, drop=drop)
        if sessions_fn:
            sessions = sessions_fn(sessions)
        try:
            forward.rebuild(out, sessions=sessions, load=load, normalize=F._normalize, kill_path=tmp / "NO_KILL")
        except forward.ForwardRefused as exc:
            (out / "refusals.txt").open("a").write(f"{n}: {exc}\n")
    return out


def scenarios(tmp: Path) -> dict:
    res = {}
    one = build(tmp, "one_pass", [24])
    res["one_pass"] = fingerprint(one)
    inc = build(tmp, "incremental", [20, 22, 24])
    res["incremental"] = fingerprint(inc, {"refused_first": "nothing to evaluate" in (inc / "refusals.txt").read_text()})
    dup = build(tmp, "duplicate", [24])
    before = {r: (dup / r / "journal.jsonl").read_bytes() for r in forward.RUNS}
    sessions, load = F.market(24)
    forward.rebuild(dup, sessions=sessions, load=load, normalize=F._normalize, kill_path=tmp / "NO_KILL")
    res["duplicate"] = fingerprint(dup, {"second_run_changed_nothing": all(
        (dup / r / "journal.jsonl").read_bytes() == before[r] for r in forward.RUNS)})
    crash = build(tmp, "interrupted", [22])
    for r in forward.RUNS:                                          # what a crash mid-rebuild leaves behind
        (crash / r / "journal.rebuild.jsonl").write_bytes((crash / r / "journal.jsonl").read_bytes()[:3000])
    sessions, load = F.market(24)
    forward.rebuild(crash, sessions=sessions, load=load, normalize=F._normalize, kill_path=tmp / "NO_KILL")
    res["interrupted"] = fingerprint(crash, {"interrupted_kept": all(
        list((crash / r).glob("journal.rebuild.*.interrupted")) for r in forward.RUNS)})

    def late(sessions):
        out = []
        for s in sessions:
            if s["session"] in F.DAYS[20:22]:
                s = {**s, "recorded_at": (datetime.fromisoformat(s["recorded_at"]) + timedelta(days=5)).isoformat()}
            out.append(s)
        return out
    lf = build(tmp, "late_feed", [24], sessions_fn=late)
    flags = sorted({e["session"] for e in normalised_events(lf / "c1_s1" / "journal.jsonl")
                    if e["type"] == "SESSION" and e.get("backfilled")})
    res["late_feed"] = fingerprint(lf, {"backfilled_sessions": flags})
    mb = build(tmp, "missing_bar", [24], drop={F.DAYS[20]: 100})
    roles = {e["session"]: e["role"] for e in normalised_events(mb / "c1_s1" / "journal.jsonl") if e["type"] == "SESSION"}
    res["missing_bar"] = fingerprint(mb, {"refused_session_absent": F.DAYS[20] not in roles})
    return res


def compare(a: dict, b: dict) -> list[str]:
    same_runtime = a["runtime"] == b["runtime"]
    diffs = []
    for name in sorted(set(a["scenarios"]) | set(b["scenarios"])):
        sa, sb = a["scenarios"].get(name), b["scenarios"].get(name)
        if sa is None or sb is None:
            diffs.append(f"{name}: missing on one host")
            continue
        for key in sorted(set(sa) | set(sb)):
            if key == "runs":
                for run in forward.RUNS:
                    for field in ("events_sha256", "arms_sha256", "trades") + (("journal_bytes_sha256",) if same_runtime else ()):
                        if sa["runs"][run][field] != sb["runs"][run][field]:
                            diffs.append(f"{name}/{run}/{field}")
            elif sa.get(key) != sb.get(key):
                diffs.append(f"{name}/{key}: {sa.get(key)} != {sb.get(key)}")
    return diffs


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--compare", nargs=2, type=Path)
    a = p.parse_args()
    if a.compare:
        x, y = (json.loads(f.read_text()) for f in a.compare)
        diffs = compare(x, y)
        print(json.dumps({"a": x["runtime"], "b": y["runtime"], "same_runtime": x["runtime"] == y["runtime"],
                          "equivalent": not diffs, "differences": diffs}, indent=2))
        return 0 if not diffs else 5
    with tempfile.TemporaryDirectory(prefix="c1_equivalence_") as tmp:
        result = {"schema": "arca_c1_equivalence_v1", "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                  "host": socket.gethostname(), "runtime": environment.runtime(), "platform": platform.platform(),
                  "sources": {p: forward.sha(ROOT / p) for p in forward.SOURCES}, "scenarios": scenarios(Path(tmp))}
    OUT.mkdir(parents=True, exist_ok=True)
    r = result["runtime"]
    path = OUT / f"{r['system']}-{r['machine']}-{result['created_at'][:19].replace(':', '')}.json"
    path.write_text(json.dumps(result, indent=1) + "\n")
    checks = {"incremental_refused_first": result["scenarios"]["incremental"]["refused_first"],
              "duplicate_changed_nothing": result["scenarios"]["duplicate"]["second_run_changed_nothing"],
              "interrupted_kept": result["scenarios"]["interrupted"]["interrupted_kept"],
              "late_flagged": result["scenarios"]["late_feed"]["backfilled_sessions"] == F.DAYS[20:22],
              "missing_bar_refused": result["scenarios"]["missing_bar"]["refused_session_absent"],
              "incremental_equals_one_pass": result["scenarios"]["incremental"]["runs"] == result["scenarios"]["one_pass"]["runs"],
              "interrupted_equals_one_pass": result["scenarios"]["interrupted"]["runs"] == result["scenarios"]["one_pass"]["runs"]}
    print(json.dumps({"written": str(path.relative_to(ROOT)), "runtime": r, "self_checks": checks,
                      "trades_one_pass": {k: v["trades"] for k, v in result["scenarios"]["one_pass"]["runs"].items()}}, indent=2))
    return 0 if all(checks.values()) else 6


if __name__ == "__main__":
    raise SystemExit(main())
