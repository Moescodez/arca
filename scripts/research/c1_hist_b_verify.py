#!/usr/bin/env python3
"""Independent verification of TF-MNQ-C1-INDEPENDENT-02 (writes reports/research/c1_hist_b_v1/VERIFICATION.json).

The bound CLI's own `verify` crashed after its rebuild, before writing anything, on a defect in its raw-bar lookup
(`df.mod` is pandas' DataFrame.mod method, not the "mod" column). That file is hash-bound in the admission binding, so
it is not edited. This script imports it unchanged (its binding checks, `rebuild` and paths) and supplies a corrected
bar lookup; the checks are otherwise the same: journal chains, a from-scratch rebuild compared byte for byte, and the
second-implementation trade check (src/research/c1_trade_check.py over raw minutes) on every trial.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/c1_hist_b_verify.py
"""
from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402

_spec = importlib.util.spec_from_file_location("c1_hist_b_cli", ROOT / "scripts/research/c1_hist_b.py")
cli = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cli)

from src.paper_execution.journal import Journal  # noqa: E402
from src.paper_execution.runner import reward_label  # noqa: E402
from src.research import c1_trade_check as ck  # noqa: E402
from src.research.experiment_registry import read_registry  # noqa: E402


def bars_lookup(binding: dict):
    """Plain pandas over the raw files and the bound contract per session; independent of the admission code."""
    sel = binding["selected_contract_by_session"]
    frames = []
    for p in sorted(cli.RAW.glob("ohlcv-1m_*.csv")):
        df = pd.read_csv(p, usecols=["ts_event", "open", "high", "low", "close", "symbol"])
        ts = pd.to_datetime(df.ts_event, utc=True)
        et = ts.dt.tz_convert("America/New_York")
        df = df.assign(ms=(ts - pd.Timestamp(0, tz="UTC")) // pd.Timedelta(milliseconds=1),
                       minute_of_day=et.dt.hour * 60 + et.dt.minute, day=et.dt.date.astype(str))
        df = df[(df["minute_of_day"] >= 570) & (df["minute_of_day"] < 960) & df["day"].isin(sel.keys())]
        frames.append(df[df["symbol"] == df["day"].map(sel)])
    f = pd.concat(frames).sort_values("ms")
    out = {d: [(int(r.ms), int(r.minute_of_day), round(r.open / .25), round(r.high / .25), round(r.low / .25), round(r.close / .25))
               for r in g.itertuples()] for d, g in f.groupby("day")}
    return lambda s: out[s]


def main() -> int:
    spec, spec_sha, binding, cal = cli.bound()
    runs = cli.OUT / "runs"
    result = {"chains": {}, "rebuild_identical": {}, "trade_check": {},
              "note": ("first verification attempt (scripts/research/c1_hist_b.py verify) crashed in its bar lookup after the rebuild, "
                       "writing nothing; this corrected verifier imports the bound CLI unchanged")}
    for run_name in spec["runs"]:
        try:
            Journal(runs / run_name / "journal.jsonl").rows()
            result["chains"][run_name] = "OK"
        except Exception as exc:
            result["chains"][run_name] = f"CORRUPT: {type(exc).__name__}: {exc}"
    with tempfile.TemporaryDirectory(prefix="c1_hist_b_verify_") as tmp:
        copy = Path(tmp) / "runs"
        copy.mkdir()
        cli.rebuild(copy, spec, spec_sha, binding, cal)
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
    read_registry()
    result["registry_chain"] = "OK"
    result["verdict"] = "VERIFIED" if (all(v == "OK" for v in result["chains"].values()) and all(result["rebuild_identical"].values())
                                       and all(v["verdict"] == "MATCH" for v in result["trade_check"].values())) else "FAILED"
    (cli.OUT / "VERIFICATION.json").write_text(json.dumps(result, indent=1, default=str) + "\n")
    print(json.dumps({"verdict": result["verdict"], "chains": result["chains"],
                      "rebuild_identical": all(result["rebuild_identical"].values()), "files_compared": len(result["rebuild_identical"]),
                      "trade_check": {k[25:]: {x: v[x] for x in ("trades", "matches", "ambiguous_minutes", "verdict")} for k, v in result["trade_check"].items()},
                      "first_mismatches": {k[25:]: v["mismatches"][:2] for k, v in result["trade_check"].items() if v["mismatches"]}}, indent=1, default=str))
    return 0 if result["verdict"] == "VERIFIED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
