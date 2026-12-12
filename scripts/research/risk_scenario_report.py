"""Apply research risk scenario v1 to the saved ledgers audited in ARCA-EDGE-ANATOMY-v1 ($250 / $500 / $1,000).

Re-sizes existing fills only: no signal is rerun and no bar is read. Research only.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/risk_scenario_report.py          # writes once
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/risk_scenario_report.py record   # registry decision, once
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.research import risk_scenarios as rs  # noqa: E402
from src.research.experiment_registry import append_event  # noqa: E402

OUT = ROOT / "reports/research/risk_scenarios_v1"
ARMS = [("C1B", "PRIMARY", "MNQ", "independent window; NO_SUPPORTED_EDGE"),
        ("FOMCC", "PRIMARY", "MNQ", "reused; NO_SUPPORTED_EDGE"),
        ("FOMCC", "CONTROL", "MNQ", "post-hoc odd weeks; descriptive, not a candidate"),
        ("FOMCC", "ALL", "MNQ", "every-day long benchmark"),
        ("IMOM2", "MNQ", "MNQ", "2025 development; ECONOMIC_NO_GO"),
        ("IMOM2", "MES", "MES", "2025 development; ECONOMIC_NO_GO"),
        ("G3", "A_QUIET", "MGC", "GC proxy, unseen window; PROXY_NOT_CONFIRMED"),
        ("G3", "A_UNFILTERED", "MGC", "GC proxy, every G3 signal"),
        ("G3", "B_QUIET_MGC", "MGC", "MGC execution arm")]


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def anatomy():
    spec = importlib.util.spec_from_file_location("edge_anatomy", ROOT / "scripts/research/edge_anatomy.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod, json.loads((ROOT / "docs/research/edge_anatomy/SPEC_v1.json").read_text())


def main() -> int:
    target = OUT / "RESIZED.json"
    if target.exists():
        raise SystemExit("refused: RESIZED.json exists; written once")
    mod, spec = anatomy()
    policy = rs.load_policy()
    results, inputs = {}, {}
    for src, arm, sym, note in ARMS:
        s = spec["sources"][src]
        rows, meta = (mod.g3_trades if s["format"].startswith("trades.csv") else mod.pe_trades)(s["arms"][arm])
        sessions = sorted(r["session"] for r in rows)
        years = max((date.fromisoformat(sessions[-1]) - date.fromisoformat(sessions[0])).days / 365.25, 1 / 252)
        product = policy["products"][sym]
        results[f"{src}/{arm}"] = {"product": sym, "note": note, "years": years,
                                   "scenarios": {str(b): rs.summarize(rs.resize(rows, product, b), b, years, sym)
                                                 for b in policy["scenarios_usd"]}}
        inputs[f"{src}/{arm}"] = meta
    doc = {"id": "ARCA-RESEARCH-RISK-SCENARIO-v1-RESIZE-1", "policy_sha256": sha(rs.POLICY),
           "class": "Re-sized saved fills; no signal rerun, no bars read. Research only; not executable returns",
           "results": results, "inputs": inputs, "written_at": datetime.now(timezone.utc).isoformat()}
    OUT.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(doc, indent=1, default=str) + "\n")
    for key, r in results.items():
        for b, m in r["scenarios"].items():
            if not m.get("executable"):
                print(key, b, "not executable"); continue
            fit = ",".join(a for a, f in m["funded_account_fit"].items() if f["fits"]) or "none"
            print(f"{key:<16} ${b:>4} n={m['executable']:>4}/{m['trades']:<4} q={m['contracts_mean']:5.1f} (max {m['contracts_max']:>3}{' mini' if m['minis_used'] else ''}) "
                  f"util={m['risk_utilisation_mean']:.2f} netR={m['net_r_mean']:+.3f} net/tr=${m['net_per_trade_usd']:+8.2f} "
                  f"net=${m['net_usd']:+10.0f} gross=${m['gross_usd']:+10.0f} stress=${m['stress_net_usd']:+10.0f} ({m['stress_r_mean']:+.3f}R) "
                  f"DD=${m['max_drawdown_usd']:9.0f} ({m['max_drawdown_r']:.1f}R) streak={m['worst_losing_streak_trades']} (${m['worst_losing_streak_usd']:.0f}) "
                  f"worst day=${m['worst_day_usd']:.0f} liq={m['liquidity_breaches']} fits={fit}")
    print("sha256", sha(target))
    return 0


def record() -> int:
    path = OUT / "RESIZED.json"
    doc = json.loads(path.read_text())
    name = "ARCA-RESEARCH-RISK-SCENARIO-v1-RESIZE-1"
    summary = {k: {b: {x: m.get(x) for x in ("net_r_mean", "net_per_trade_usd", "max_drawdown_usd", "worst_losing_streak_trades")}
                   for b, m in v["scenarios"].items()} for k, v in doc["results"].items()}
    event = {"event_id": hashlib.sha256(name.encode()).hexdigest(), "event_type": "research_decision", "name": name,
             "instrument": "MNQ (NQ bars), MES, GC/MGC", "recorded_at": datetime.now(timezone.utc).isoformat(),
             "payload": {"policy_sha256": doc["policy_sha256"], "file": str(path.relative_to(ROOT)), "file_sha256": sha(path),
                         "bars_read": 0, "summary": summary, "label": doc["class"]},
             "source": str(Path(__file__).relative_to(ROOT)), "broker_execution_enabled": False}
    print("appended" if append_event(event) else "already present", name)
    return 0


if __name__ == "__main__":
    raise SystemExit(record() if sys.argv[1:] == ["record"] else main())
