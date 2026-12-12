"""Which MNQ-C1 forward protocol is active, and the writer for the v2 amendment's FORWARD_CONFIG.json.

v1 (`TF-PAPER-MNQ-C1-v1`, registered 2026-11-10T07:47:47Z) bound a calendar ending 2027-12-31, short of the
evaluation's own 24-month limit (`forward_stats.MAX_MONTHS`): after that date every daily run would refuse. On
2026-11-10, before any evaluation session was admitted, the owner chose "Amend as v2". v2
(`docs/research/c1_forward/FORWARD_PROTOCOL_v2.json`) changes only the bound calendar, which now ends 2028-11-30, and
the group name. v1 is superseded and never evaluated.

The engine is untouched. `forward.rebuild` takes the group, calendar, boundary and pins from the config it is given,
so a v2 config runs the same 14 pinned sources as v1. `forward.init_config` writes only the v1 group (it is pinned),
so the v2 config is written here, field for field as `init_config` writes it, plus the protocol and amendment
provenance. It refuses unless:
- the six v2 registrations exist and bind the v2 protocol;
- the sources, runtime, rules, seed and feed equal v1's pins;
- the v2 calendar extends v1's unchanged.
"""
from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path

from src.paper_execution import environment, forward
from src.paper_execution.c1_random_control import SPEC as CONTROL_SPEC

ROOT = forward.ROOT
V1, V2 = forward.GROUP, "TF-PAPER-MNQ-C1-v2"
ACTIVE = V2
SUPERSEDED = {V1: V2}
FORWARD_ROOT = ROOT / "reports/paper/forward"
PROTOCOLS = {V1: ROOT / "docs/research/c1_forward/FORWARD_PROTOCOL.json",
             V2: ROOT / "docs/research/c1_forward/FORWARD_PROTOCOL_v2.json"}


def folder(group: str = ACTIVE) -> Path:
    if group not in PROTOCOLS:
        raise forward.ForwardRefused(f"unknown forward group {group}: one of {sorted(PROTOCOLS)}")
    return FORWARD_ROOT / group


def registrations(rows: list[dict], group: str) -> dict[str, dict]:
    """The group's six trial registrations, by trial. A trial registered twice within one group is refused."""
    out: dict[str, dict] = {}
    for r in rows:
        if (r.get("event_type") == "experiment_registration" and r.get("strategy_id") in forward.TRIALS
                and (r.get("parameters") or {}).get("group") == group):
            if r["strategy_id"] in out:
                raise forward.ForwardRefused(f"{r['strategy_id']} is registered twice under {group}")
            out[r["strategy_id"]] = r
    return out


def extension_problems(v1: dict, v2: dict) -> list[str]:
    """v2 must keep every v1 session and early close exactly and only add sessions after v1's last one."""
    a, b = v1["scheduled_sessions"], v2["scheduled_sessions"]
    issues = []
    if b[:len(a)] != a:
        issues.append("the v2 calendar does not start with v1's sessions unchanged")
    if len(b) <= len(a):
        issues.append("the v2 calendar adds no sessions")
    changed = sorted(d for d, t in v1["early_close"].items() if v2["early_close"].get(d) != t)
    if changed:
        issues.append(f"v1 early closes changed or dropped: {changed}")
    early_before = sorted(d for d in v2["early_close"] if d <= a[-1] and d not in v1["early_close"])
    if early_before:
        issues.append(f"early closes added inside v1's range: {early_before}")
    return issues


def init_config_v2(out_dir: Path, *, registry_rows: list[dict], calendar_path: Path, v1_dir: Path,
                   protocol_path: Path, seed: int, approved: str) -> Path:
    """Write the v2 FORWARD_CONFIG.json once, after the six v2 trials are registered. Refuses to overwrite."""
    out_dir, v1_dir = Path(out_dir), Path(v1_dir)
    path = out_dir / "FORWARD_CONFIG.json"
    if path.exists():
        raise forward.ForwardRefused(f"{path} exists: a forward protocol is written once")
    regs = registrations(registry_rows, V2)
    missing = sorted(set(forward.TRIALS) - set(regs))
    if missing:
        raise forward.ForwardRefused(f"not registered under {V2}: {missing}")
    protocol_sha = forward.sha(protocol_path)
    wrong = sorted(t for t, r in regs.items() if r.get("spec_sha256") != protocol_sha)
    if wrong:
        raise forward.ForwardRefused(f"registrations do not bind {Path(protocol_path).name}: {wrong}")
    if type(seed) is not int or not approved:
        raise forward.ForwardRefused("an integer control seed and the owner's approval text are required")
    v1 = json.loads((v1_dir / "FORWARD_CONFIG.json").read_text())
    calendar = forward.load_calendar(calendar_path)
    issues = extension_problems(forward.load_calendar(v1_dir / v1["calendar"]["file"]), calendar)
    sources = {p: forward.sha(ROOT / p) for p in forward.SOURCES}
    if sources != v1["sources"]:
        issues.append("pinned sources differ from v1's: " + ", ".join(p for p in sources if sources[p] != v1["sources"].get(p)))
    runtime = environment.runtime()
    if runtime != v1["runtime"]:
        issues.append(f"runtime differs from v1's: {runtime} against {v1['runtime']}")
    if seed != v1["control_seed"]:
        issues.append(f"control seed {seed} differs from v1's {v1['control_seed']}")
    boundary = max(datetime.fromisoformat(r["recorded_at"]) for r in regs.values())
    if boundary.tzinfo is None:
        issues.append("registration times must be timezone-aware")
    elif boundary <= datetime.fromisoformat(v1["evaluation_boundary"]):
        issues.append("the v2 registrations must come after v1's boundary")
    if issues:
        raise forward.ForwardRefused("; ".join(issues))
    config = {"group": V2, "mode": "FORWARD_EOD",
              "trials": {t: {"run": run, "reward": str(rw), "registered_at": regs[t]["recorded_at"]}
                         for t, (run, rw) in forward.TRIALS.items()},
              "evaluation_boundary": boundary.isoformat(), "warmup_sessions": forward.WARMUP_SESSIONS,
              "product": v1["product"], "product_note": v1["product_note"], "symbol": v1["symbol"],
              "execution": v1["execution"], "control_seed": seed, "control_spec": CONTROL_SPEC,
              "calendar": {"file": "CALENDAR.json", "sha256": calendar["sha256"], "source": calendar["source"]},
              "rules": v1["rules"], "approved": approved, "runtime": runtime, "sources": sources,
              "protocol": {"version": 2, "file": _rel(protocol_path), "sha256": protocol_sha},
              "supersedes": {"group": v1["group"], "config_sha256": forward.sha(v1_dir / "FORWARD_CONFIG.json"),
                             "evaluation_boundary": v1["evaluation_boundary"],
                             "calendar_sha256": v1["calendar"]["sha256"]},
              "written_by": {"file": "src/paper_execution/forward_versions.py",
                             "sha256": forward.sha(Path(__file__))}}
    if CONTROL_SPEC != v1["control_spec"] or forward.WARMUP_SESSIONS != v1["warmup_sessions"]:
        raise forward.ForwardRefused("control spec or warm-up differ from v1's")
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "CALENDAR.json").write_bytes(Path(calendar_path).read_bytes())
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(config, indent=2, sort_keys=True) + "\n")
    os.replace(tmp, path)
    return path


def _rel(path: Path) -> str:
    try:
        return str(Path(path).resolve().relative_to(ROOT))
    except ValueError:
        return str(path)
