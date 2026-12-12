#!/usr/bin/env python3
"""MNQ-C1 launch rehearsal: the production forward workflow on synthetic sessions, labelled SYNTHETIC throughout.

It never reads collector data, the registry or any real forward folder. Steps:
  1. synthetic sessions dated 2030 (so they cannot be mistaken for real ones), a synthetic calendar and synthetic
     registrations, written to the rehearsal folder;
  2. the protocol written once (group REHEARSAL-SYNTHETIC-C1, mode SYNTHETIC);
  3. sessions arrive one a day; each day runs the real `forward.rebuild`, which must extend yesterday's journals;
     one day the process is SIGKILLed mid-rebuild and restarted, and a session with a 200-point gap breaches the daily
     loss limit;
  4. the kill switch refuses a run and is moved aside; `forward.verify` rebuilds independently;
  5. a second folder built in one pass must match the day-by-day journals byte for byte.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/paper/rehearse_c1.py
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402

from src.paper_execution import forward, synthetic  # noqa: E402
from src.research.prospective_futures_collector import _normalize  # noqa: E402

GROUP = "REHEARSAL-SYNTHETIC-C1"
N, GAP = 26, 23


def sessions_and_loader(data: Path):
    rows = json.loads((data / "sessions.json").read_text())

    def load(contract, day):
        return pd.read_json(data / f"{day}.json", orient="split", convert_dates=False)
    return rows, load


def rebuild(folder: Path, data: Path, k: int) -> dict:
    rows, load = sessions_and_loader(data)
    return forward.rebuild(folder, sessions=rows[:k], load=load, normalize=_normalize, kill_path=folder.parent / "KILL")


def protocol(folder: Path, calendar: Path, days: list[str]) -> None:
    at = f"{days[15]}T23:30:00+00:00"
    regs = [{"event_type": "experiment_registration", "strategy_id": t, "recorded_at": at} for t in forward.TRIALS]
    forward.init_config(folder, registry_rows=regs, calendar_path=calendar, seed=20300101,
                        approved="synthetic rehearsal: not an approval", group=GROUP, mode="SYNTHETIC")


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--out", default=None)
    p.add_argument("--child", nargs=3, metavar=("FOLDER", "DATA", "K"))
    a = p.parse_args()
    if a.child:                                             # the process that gets killed
        rebuild(Path(a.child[0]), Path(a.child[1]), int(a.child[2]))
        return 0
    out = ROOT / (a.out or f"reports/paper/rehearsal/{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}")
    if out.exists():
        raise SystemExit(f"refused: {out} exists")
    data = out / "data"
    data.mkdir(parents=True)
    days = synthetic.weekdays(date(2030, 1, 7), N)
    for day, kind in zip(days, synthetic.kinds(N, gap_index=GAP)):
        synthetic.raw(day, kind).to_json(data / f"{day}.json", orient="split")
    (data / "sessions.json").write_text(json.dumps(
        [{"product": "NQ", "session": d, "contract": "NQZ6", "recorded_at": f"{d}T23:00:00+00:00", "status": "synthetic"}
         for d in days]))
    calendar = out / "calendar.json"
    calendar.write_text(json.dumps({"source": "synthetic rehearsal schedule", "scheduled_sessions": days}))
    daily, steps = out / "day_by_day", []
    protocol(daily, calendar, days)
    for k in range(21, N + 1):
        if k == 24:                                         # a crash during the rebuild, then a restart
            child = subprocess.Popen([sys.executable, __file__, "--child", str(daily), str(data), str(k)])
            staging = daily / "c1_s1" / "journal.rebuild.jsonl"
            deadline = time.time() + 120
            while child.poll() is None and not (staging.exists() and staging.stat().st_size > 4000) and time.time() < deadline:
                time.sleep(0.01)
            killed = child.poll() is None
            if killed:
                os.kill(child.pid, signal.SIGKILL)
            child.wait()
            steps.append({"day": days[k - 1], "event": "SIGKILL during rebuild" if killed else "child finished before kill"})
        summary = rebuild(daily, data, k)
        steps.append({"day": days[k - 1], "evaluation_sessions": len(summary["evaluation_sessions"]),
                      "verdict": summary["evaluation"]["verdict"],
                      "primary_net_usd": summary["runs"]["c1_s1"]["arms"]["R2"]["net_cents"] / 100})
    (out / "KILL").write_text("rehearsal stop")
    try:
        rebuild(daily, data, N)
        kill = "NOT REFUSED"
    except forward.ForwardRefused as exc:
        kill = f"refused: {exc}"
    os.replace(out / "KILL", out / "KILL.cleared")
    rows, load = sessions_and_loader(data)
    verified = forward.verify(daily, sessions=rows, load=load, normalize=_normalize)
    oneshot = out / "one_pass"
    protocol(oneshot, calendar, days)
    rebuild(oneshot, data, N)
    identical = {r: (daily / r / "journal.jsonl").read_bytes() == (oneshot / r / "journal.jsonl").read_bytes()
                 for r in forward.RUNS}
    report = json.loads((daily / "c1_s1" / "report.json").read_text())
    primary = report["arms"][f"{GROUP}:c1_s1:R2"]
    result = {"label": "SYNTHETIC launch rehearsal: made-up prices; not evidence of anything",
              "folder": str(out.relative_to(ROOT)), "mode": report["mode"], "steps": steps,
              "kill_switch": kill, "verify": verified["verdict"], "one_pass_identical_to_day_by_day": identical,
              "interrupted_rebuilds_kept": len(list((daily / "c1_s1").glob("journal.rebuild.*.interrupted"))),
              "primary_trades": [{k: t[k] for k in ("session", "side", "quantity", "entry_fill", "stop", "target",
                                                     "exit_fill", "exit_kind", "exit_tag", "fees_cents", "net_cents")}
                                 for t in primary["trades"]],
              "primary_risk_events": primary["risk_events"], "decisions": primary["decisions"],
              "control_trades": len(report and json.loads((daily / "control_s1" / "report.json").read_text())
                                    ["arms"][f"{GROUP}:control_s1:R2"]["trades"]),
              "evaluation": json.loads((daily / "evaluation.json").read_text())["verdict"],
              "passed": verified["verdict"] == "VERIFIED" and all(identical.values()) and kill.startswith("refused")}
    (out / "REHEARSAL.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
