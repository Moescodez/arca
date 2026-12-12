"""CARRY-PORTFOLIO v1: freeze the spec and register C1 and C2 (run once, after the data check is complete).

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/carry_portfolio_freeze.py            # dry run: prints the spec
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/carry_portfolio_freeze.py --write    # writes SPEC_v1.json + sha
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/carry_portfolio_freeze.py --register # registers C1, C2 (after --write)

Refuses unless every one of the 22 markets has a 1! and a 2! page, the raw page hashes match raw_sha256.txt, and no
frozen spec exists yet. Pins the raw pages, both TREND export pairs and the code by sha256. Computes no carry value.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.research import carry_portfolio as C  # noqa: E402
from src.research import trend_portfolio as T  # noqa: E402

DOC = ROOT / "docs/research/carry_portfolio"
SPEC = DOC / "SPEC_v1.json"
RAW = ROOT / "reports/research/carry_portfolio_v1/data_check/raw"
EXPORTS = ROOT / "reports/research/trend_portfolio_v1/exports"
REGISTRY_IDS = ["CARRY-PORTFOLIO-v1-C1", "CARRY-PORTFOLIO-v1-C2"]
CODE = ["src/research/carry_portfolio.py", "scripts/research/carry_portfolio_analyse.py",
        "scripts/research/carry_portfolio_freeze.py", "scripts/research/carry_connector_parity.py",
        "tests/test_carry_portfolio.py",
        "src/research/trend_portfolio.py", "src/research/mnq_qqqflow_analysis.py"]


def sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def check_inputs() -> dict:
    roots = {s[:-2] for s in T.CONTRACTS}
    pairs = C.load_raw_dir(RAW)
    missing = sorted(f"{r}{k}!" for r in roots for k in (1, 2) if k not in pairs.get(r, {}))
    if missing:
        raise SystemExit(f"data check incomplete, missing pages: {missing}")
    listed = dict(reversed(line.split()) for line in (RAW.parent / "raw_sha256.txt").read_text().splitlines() if line.strip())
    raw = {}
    for f in sorted(RAW.glob("*.json")):
        if listed.get(f.name) != sha(f):
            raise SystemExit(f"raw page hash differs from raw_sha256.txt or is unlisted: {f.name}")
        raw[f.name] = sha(f)
    exports = {f"{w}/{f.name}": sha(f) for w in ("discovery", "confirmation") for f in sorted((EXPORTS / w).glob("*.csv"))}
    if len(exports) != 4:
        raise SystemExit(f"expected 4 TREND export files, found {sorted(exports)}")
    return {"raw_pages_sha256": raw, "trend_exports_sha256": exports}


def build_spec(inputs: dict) -> dict:
    return {
        "id": "CARRY-PORTFOLIO-v1",
        "version": 1,
        "status": "FROZEN before any carry value was computed; owner approved the scope and decisions D1-D8 on 2026-12-02",
        "design": "futures carry, time-series (C1) and cross-sectional within asset class (C2), on the 22 TREND-PORTFOLIO "
                  "markets; monthly; volatility-scaled with the frozen TREND-PORTFOLIO v1 engine",
        "scope": "docs/research/carry_portfolio/SCOPE_v1.md",
        "data_check": "docs/research/carry_portfolio/DATA_CHECK_v1.md",
        "literature": "docs/research/carry_portfolio/LITERATURE_CHECK_v1.md (Koijen, Moskowitz, Pedersen & Vrugt 2018)",
        "universe": sorted(T.CONTRACTS),
        "inputs": {
            "carry": "claude.ai TradingView connector get_ohlcv daily 1!/2! pages, trade-dated (bar time + 7 h), bars after "
                     f"{C.DATA_CUTOFF} dropped",
            "returns_sizing_costs": "TREND-PORTFOLIO v1 recorder exports (monthly me/ex/sd/rl/nd) and engine",
            **inputs,
        },
        "rules": {
            "measurement_D1": f"latest of the last {C.WINDOW} trading days (1! calendar) of month M with both 1! and 2! "
                              "bars and different closes; otherwise no signal from M",
            "carry": "(F1 - F2) / F2 * 12 / m; no signal if F2 <= 0",
            "expiry_gap_m_D2_D3": {"calendar": {r: [list(c), list(o)] for r, (c, o) in C.CALENDAR.items()},
                                   "changes": {r: [[s, [list(c), list(o)]] for s, (c, o) in v]
                                               for r, v in C.CALENDAR_CHANGES.items()},
                                   "rule": "front = first cycle month on/after the next roll month after M (a roll in M "
                                           "counts as done); 2! = next cycle month"},
            "timing": "signal for holding month H uses the measurement in H-1; traded at the first close of H (engine ex)",
            "eligibility": "carry measured in H-1 and engine record for H with sd > 0 and ex present",
        },
        "trials": {"C1": "sign(carry)",
                   "C2": "rank weights within asset class (engine groups), w = rank - (N+1)/2 scaled to mean |w| = 1 per "
                         "class; classes with < 2 markets skipped; only nonzero weights held (D4, D7)"},
        "n_trials": 2,
        "sizing_costs": "TREND-PORTFOLIO v1 run(): 10% target, EWMA vol, per-contract tick + fee, rolls cost a round trip; "
                        "stress = 2x costs",
        "windows": {"discovery": [C.DISCOVERY[0], C.DISCOVERY[1]], "confirmation": [C.CONFIRMATION[0], C.CONFIRMATION[1]],
                    "validation": "2022-11..2026-10, 17 non-index non-gold markets, per SCOPE (index futures from "
                                  "2022-11-02 per D6)"},
        "decision": {
            "promote": "best trial by net Sharpe: net >= 0.40, stress >= 0.25, Holm p (C1, C2) < 0.05 against 1,000 "
                       "random-sign twins, >= 60% of calendar years positive",
            "confirmation_pass": "that trial only: net Sharpe >= 0.30 and p < 0.05 against twins",
            "validation_pass": "net and stress Sharpe > 0",
            "otherwise": "stop; later windows stay unopened",
            "report_only": "by group; correlation with TREND T1; friction flag (> 30% Sharpe drop at 2x costs); "
                           "measurement windows 3 and 10 days; measurements in roll months; ZC 2000-2002 count",
        },
        "registry_ids": REGISTRY_IDS,
        "code_sha256": {rel: sha(ROOT / rel) for rel in CODE},
        "broker_execution_enabled": False,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--register", action="store_true")
    args = ap.parse_args()
    if args.register:
        from src.research.experiment_registry import register_experiment
        if not SPEC.exists():
            raise SystemExit("write the spec first")
        digest = sha(SPEC)
        if digest != (DOC / "SPEC_v1.sha256").read_text().split()[0]:
            raise SystemExit("spec hash differs from SPEC_v1.sha256")
        spec = json.loads(SPEC.read_text())
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        for sid, t in zip(REGISTRY_IDS, ("C1", "C2")):
            new = register_experiment(hypothesis=f"Futures carry {t}: {spec['trials'][t]}", strategy_id=sid,
                                      spec_sha256=digest, parameters={"trial": t, "window": C.WINDOW},
                                      instrument="22 CME futures", timeframe="1M",
                                      partition=f"discovery {C.DISCOVERY[0]}..{C.DISCOVERY[1]}", status="registered",
                                      timestamp=now, source="scripts/research/carry_portfolio_freeze.py")
            print(sid, "registered" if new else "already registered")
        return 0
    if SPEC.exists():
        raise SystemExit("SPEC_v1.json exists: the spec is frozen; a change needs v2")
    spec = build_spec(check_inputs())
    text = json.dumps(spec, indent=1) + "\n"
    if not args.write:
        print(text)
        print("dry run: nothing written")
        return 0
    SPEC.write_text(text)
    (DOC / "SPEC_v1.sha256").write_text(f"{sha(SPEC)}  SPEC_v1.json\n")
    print("frozen:", sha(SPEC))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
