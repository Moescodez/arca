"""Read-only views of completed registered experiments for the Trading Desk (Experiments view).

It never runs, reruns or edits an experiment. Everything comes from the experiment's saved, bound evidence:
- registrations, admission bindings, outcomes and decisions from the hash-chained registry;
- the spec, the admission binding, RESULT.json, evaluation.json, VERIFICATION.json and AUDIT_CHECKS.json;
- each run's journal (every checksum link re-checked on load, through paper._read) and the engine's own report;
- the bound admitted bars, exported once as canonical_bars.csv.gz, refused unless the sha256 of its content equals the
  admission binding's canonical-bars hash.
Statistics are recomputed from the reports' trades with the registered net-R denominator
((|fill - stop| + slippage ticks) x $0.50 x quantity + fees) so a figure can be traced to its trades, and each trade to
its journal rows. A selected trade is also re-derived from the bound bars by the independent reference model.

Status is PRELIMINARY until the registry holds `<id>-EXTERNAL-AUDIT-COMPLETE-1`, recorded only on the owner's word.
Only the experiments listed in EXPERIMENTS can be read; no other data or window is reachable from here.
"""
from __future__ import annotations

import gzip
import hashlib
import io
import json
import threading
from collections import Counter, defaultdict
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd

from src.arca_intelligence import paper
from src.research.experiment_registry import read_registry

ROOT = Path(__file__).resolve().parents[2]
ET = ZoneInfo("America/New_York")
TICK, TICK_CENTS, FEE_CENTS = 0.25, 50, 122
B_DIR = ROOT / "reports/research/c1_hist_b_v1"
EXPERIMENTS = {
    "c1_independent_02": {
        "id": "TF-MNQ-C1-INDEPENDENT-02", "dir": B_DIR, "spec": ROOT / "docs/research/c1_hist_b/SPEC_v1.json",
        "bars": B_DIR / "inputs/canonical_bars.csv.gz",
        "bindings": [(B_DIR / "ADMISSION_v2.json", "DATA-DATABENTO-NQ-C1-HIST-B-v1-ADMISSION-v2"),
                     (B_DIR / "ADMISSION.json", "DATA-DATABENTO-NQ-C1-HIST-B-v1-ADMISSION")],
        "title": "MNQ-C1 Candidate B: unchanged C1 on unseen 2019-2022 history",
        "market": "MNQ economics on NQ 1-minute bars (Databento GLBX.MDP3, native quarterly contracts)",
    },
}
LABELS = {"Q-R2-S1": "1:2 · 1 tick (primary)", "Q-R3_2-S1": "1:1.5 · 1 tick", "Q-R5_2-S1": "1:2.5 · 1 tick",
          "Q-R2-S3": "1:2 · 3 ticks (cost stress)", "CONTROL-Q-R2-S1": "Random control · 1:2", "ACCT-R2-S1": "Account layer · frozen $2,000 floor"}


class ExperimentsRefused(ValueError):
    pass


def _sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _exp(key: str) -> dict:
    if key not in EXPERIMENTS:
        raise ExperimentsRefused(f"unknown experiment {key}")
    return EXPERIMENTS[key]


def _json(path: Path) -> dict | None:
    return json.loads(path.read_text()) if path.exists() else None


def _binding(e: dict) -> tuple[dict, str, str]:
    rows = read_registry()
    for path, name in e["bindings"]:
        if path.exists():
            reg = [r for r in rows if r.get("event_type") == "dataset_admission" and r.get("name") == name]
            if len(reg) != 1 or reg[0]["payload"]["admission_sha256"] != _sha(path):
                raise ExperimentsRefused(f"{path.name} differs from its registry binding")
            return json.loads(path.read_text()), path.name, name
    raise ExperimentsRefused("no admission binding")


def _spec(e: dict) -> tuple[dict, str]:
    return json.loads(e["spec"].read_text()), _sha(e["spec"])


def _run_key(key: str, run: str) -> str:
    return f"experiment:{key}:{run}"


def _trial(spec: dict, trial: str) -> dict:
    name = trial if trial.startswith(spec["id"]) else f"{spec['id']}-{trial}"
    if name not in spec["trials"]:
        raise ExperimentsRefused(f"unknown trial {trial}")
    t = spec["trials"][name]
    reward = Fraction(t["reward"])
    label = f"R{reward.numerator}/{reward.denominator}" if reward.denominator != 1 else f"R{reward.numerator}"
    return {"name": name, "short": name[len(spec["id"]) + 1:], **t, "slip": spec["runs"][t["run"]]["slip"],
            "account": f"{spec['id']}:{t['run']}:{label}"}


def _report(key: str, run: str) -> tuple[Path, dict]:
    path, body = paper._run(_run_key(key, run))
    return path, body


def _rows(report: dict, t: dict, evaluation: set[str]) -> list[dict]:
    out = []
    for x in report["arms"][t["account"]]["trades"]:
        if x["exit_kind"] == "OPEN" or x["session"] not in evaluation:
            continue
        risk = (abs(x["entry_fill"] - x["stop"]) + t["slip"]) * TICK_CENTS * x["quantity"] + x["fees_cents"]
        out.append({**x, "risk_cents": risk, "net_r": x["net_cents"] / risk})
    return out


def _stats(rows: list[dict], arm: dict) -> dict:
    n = len(rows)
    wins = [r for r in rows if r["net_cents"] > 0]
    losses = [r for r in rows if r["net_cents"] <= 0]
    gross_win = sum(r["net_cents"] for r in wins)
    gross_loss = -sum(r["net_cents"] for r in losses)
    cum, peak, dd = 0, 0, 0
    for r in sorted(rows, key=lambda r: r["exit_at_ms"]):
        cum += r["net_cents"]
        peak = max(peak, cum)
        dd = max(dd, peak - cum)
    return {"trades": n, "wins": len(wins), "win_rate": len(wins) / n if n else None,
            "net_cents": sum(r["net_cents"] for r in rows), "gross_cents": sum(r["gross_cents"] for r in rows),
            "fees_cents": sum(r["fees_cents"] for r in rows), "expectancy_cents": sum(r["net_cents"] for r in rows) / n if n else None,
            "mean_net_r": sum(r["net_r"] for r in rows) / n if n else None,
            "avg_win_r": sum(r["net_r"] for r in wins) / len(wins) if wins else None,
            "avg_loss_r": sum(r["net_r"] for r in losses) / len(losses) if losses else None,
            "profit_factor": gross_win / gross_loss if gross_loss else None,
            "max_closed_trade_drawdown_cents": dd,
            "median_risk_cents": float(pd.Series([r["risk_cents"] for r in rows]).median()) if rows else None,
            "fee_share_of_risk": sum(r["fees_cents"] / r["risk_cents"] for r in rows) / n if n else None,
            "exits": dict(Counter(r["exit_kind"] for r in rows)),
            "long": {"trades": sum(r["side"] == 1 for r in rows), "net_cents": sum(r["net_cents"] for r in rows if r["side"] == 1)},
            "short": {"trades": sum(r["side"] == -1 for r in rows), "net_cents": sum(r["net_cents"] for r in rows if r["side"] == -1)},
            "decisions": arm.get("decisions") or {}, "halted": arm.get("halted")}


def _by_year(rows: list[dict]) -> dict:
    out = defaultdict(list)
    for r in rows:
        out[r["session"][:4]].append(r)
    return {y: {"trades": len(v), "net_cents": sum(r["net_cents"] for r in v), "win_rate": sum(r["net_cents"] > 0 for r in v) / len(v),
                "mean_net_r": sum(r["net_r"] for r in v) / len(v)} for y, v in sorted(out.items())}


def _status(e: dict, spec: dict, spec_sha: str) -> dict:
    rows = read_registry()
    regs = [r for r in rows if r.get("event_type") == "experiment_registration" and r.get("strategy_id") in spec["trials"]]
    outcomes = [r for r in rows if r.get("event_type") == "experiment_outcome" and r.get("strategy_id") in spec["trials"]]
    decisions = {r["name"]: r for r in rows if r.get("event_type") == "research_decision" and str(r.get("name", "")).startswith(spec["id"])}
    ver, audit = _json(e["dir"] / "VERIFICATION.json"), _json(e["dir"] / "AUDIT_CHECKS.json")
    audited = f"{spec['id']}-EXTERNAL-AUDIT-COMPLETE-1" in decisions
    return {"label": "AUDITED" if audited else "PRELIMINARY",
            "label_rule": f"PRELIMINARY until the registry holds {spec['id']}-EXTERNAL-AUDIT-COMPLETE-1, recorded only on the owner's word",
            "registration": {"trials": len(regs), "expected": len(spec["trials"]), "spec_sha256": spec_sha,
                             "all_bound_to_spec": all(r["spec_sha256"] == spec_sha for r in regs),
                             "registered_at": min((r["recorded_at"] for r in regs), default=None)},
            "verification": {"verdict": (ver or {}).get("verdict", "NOT_RUN"),
                             "trade_check": {k[len(spec["id"]) + 1:]: {x: v[x] for x in ("trades", "matches", "verdict")}
                                             for k, v in (ver or {}).get("trade_check", {}).items()},
                             "rebuild_identical": all((ver or {}).get("rebuild_identical", {}).values()) if ver else None,
                             "note": (ver or {}).get("note")},
            "audit_checks": {"verdict": (audit or {}).get("verdict", "NOT_RUN"),
                             **({k: v.get("pass") for k, v in audit.items() if isinstance(v, dict)} if audit else {})},
            "registry_outcomes": len(outcomes), "decisions": sorted(decisions)}


def experiments() -> dict[str, Any]:
    out = []
    for key, e in EXPERIMENTS.items():
        if not e["spec"].exists():
            continue
        spec, spec_sha = _spec(e)
        res = _json(e["dir"] / "RESULT.json")
        out.append({"key": key, "id": spec["id"], "title": e["title"], "market": e["market"], "window": spec["data"]["window_sessions"],
                    "ran": res is not None, "verdict": (res or {}).get("verdict"), "status": _status(e, spec, spec_sha)["label"]})
    return {"experiments": out, "rule": "Read-only: saved, bound evidence of completed registered experiments. Nothing is rerun."}


def summary(key: str) -> dict[str, Any]:
    e = _exp(key)
    spec, spec_sha = _spec(e)
    binding, binding_file, binding_event = _binding(e)
    evaluation = set(binding["evaluation_sessions"])
    res = _json(e["dir"] / "RESULT.json")
    if res is None:
        raise ExperimentsRefused("this experiment has not run")
    ev = json.loads((e["dir"] / "runs/evaluation.json").read_text())
    trials, runs = {}, {}
    for name in spec["trials"]:
        t = _trial(spec, name)
        path, body = _report(key, t["run"])
        rows = _rows(body["report"], t, evaluation)
        trials[t["short"]] = {"label": LABELS.get(t["short"], t["short"]), "role": t["role"], "run": t["run"], "reward": t["reward"],
                              "slip_ticks": t["slip"], "account": t["account"], "replay_run": _run_key(key, t["run"]),
                              "stats": _stats(rows, body["report"]["arms"][t["account"]]), "by_year": _by_year(rows)}
        runs[t["run"]] = {"journal": str((path / "journal.jsonl").relative_to(ROOT)), "journal_sha256": body["sha256"], "rows": len(body["rows"])}
    p, s = trials["Q-R2-S1"]["stats"], trials["Q-R2-S3"]["stats"]
    refused = binding["refused"]
    return {"key": key, "id": spec["id"], "title": e["title"], "market": e["market"], "status": _status(e, spec, spec_sha),
            "hypothesis": spec["hypothesis"], "window": spec["data"]["window_sessions"], "data_source": spec["data"]["source"],
            "licence": spec["data"]["licence"], "independence": spec["data"]["independence"],
            "execution": {"model": spec["strategy"]["execution"], "entry": f"{spec['strategy']['entry_kind']}, eligible {spec['strategy']['entry_eligible_bars']} one-minute bars, same-bar re-entry blocked",
                          "exit": "stop one tick beyond the bar; target floor(R x risk) from the fill; flat at the 15:55 open",
                          "costs": "$1.22 a round turn; 1 tick slippage on entry, stop, gap and flat fills (stress run: 3)",
                          "sizing": {k: v["meaning"] for k, v in spec["sizing_layers"].items()}},
            "sessions": {"scheduled": binding["scheduled_sessions"], "admitted": binding["admitted_sessions"], "warmup": len(binding["warmup"]),
                         "evaluation": len(binding["evaluation_sessions"]), "first_evaluation": binding["evaluation_sessions"][0],
                         "last_evaluation": binding["evaluation_sessions"][-1],
                         "refused": [{"session": r["session"], "reason": "early close" if r["early_close"] else ", ".join(r["issues"])} for r in refused]},
            "verdict": {"verdict": ev["verdict"], "label": ev["label"], "primary_trades": ev["primary_trades"], "H1": ev["H1_mean_net_r"],
                        "H2": ev["H2_vs_control"], "H3": ev["H3_stress"], "holm_adjusted_p": ev["holm_adjusted_p"], "futility_looks": ev["futility_looks"],
                        "rule": spec["evaluation"]["support_rule"]},
            "trials": trials,
            "costs": {"fees_cents": p["fees_cents"], "fee_share_of_risk": p["fee_share_of_risk"], "median_risk_cents": p["median_risk_cents"],
                      "net_1_tick_cents": p["net_cents"], "net_3_ticks_cents": s["net_cents"], "two_extra_ticks_cost_cents": p["net_cents"] - s["net_cents"]},
            "provenance": {"spec": str(e["spec"].relative_to(ROOT)), "spec_sha256": spec_sha, "binding": binding_file, "binding_event": binding_event,
                           "binding_sha256": _sha(e["dir"] / binding_file), "canonical_bars_sha256": binding["canonical_bars"]["sha256"],
                           "result_sha256": _sha(e["dir"] / "RESULT.json"), "runs": runs},
            "notes": ["The account layer refuses signals near its trailing floor (RISK_OR_LIQUIDITY_CAP); its smaller loss reflects trades it "
                      "could not take, not a better strategy.",
                      "Attempt 1 failed on a journal-id collision in the random control (TF-MNQ-C1-INDEPENDENT-02-TECHNICAL-FAILURE-1); "
                      "the repaired run is journal-only different, checked event by event."]}


def _et(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).astimezone(ET).isoformat()


def trades(key: str, trial: str) -> dict[str, Any]:
    e = _exp(key)
    spec, _ = _spec(e)
    binding, _, _ = _binding(e)
    t = _trial(spec, trial)
    _, body = _report(key, t["run"])
    rows = sorted(_rows(body["report"], t, set(binding["evaluation_sessions"])), key=lambda r: r["exit_at_ms"])
    out, cum, peak = [], 0, 0
    for i, r in enumerate(rows):
        cum += r["net_cents"]
        peak = max(peak, cum)
        signal_id = r["client_id"][len(t["account"]) + 1:]          # client id = account + ":" + "{session}:{signal time}"
        out.append({"n": i + 1, "client_id": r["client_id"], "session": r["session"], "signal_time": signal_id.split(":", 1)[1],
                    "side": r["side"], "quantity": r["quantity"], "entry": r["entry_fill"] * TICK, "entry_et": _et(r["entry_at_ms"]),
                    "stop": r["stop"] * TICK, "target": None if r["target"] is None else r["target"] * TICK, "exit": r["exit_fill"] * TICK,
                    "exit_et": _et(r["exit_at_ms"]), "exit_kind": r["exit_kind"], "exit_tag": r.get("exit_tag"),
                    "gross_cents": r["gross_cents"], "fees_cents": r["fees_cents"], "net_cents": r["net_cents"], "risk_cents": r["risk_cents"],
                    "net_r": r["net_r"], "cumulative_cents": cum, "drawdown_cents": peak - cum})
    return {"key": key, "trial": t["short"], "label": LABELS.get(t["short"], t["short"]), "account": t["account"], "trades": out,
            "replay_run": _run_key(key, t["run"]), "denominator": "(|fill - stop| + slippage ticks) x $0.50 x quantity + fees"}


_bars_cache: dict[str, tuple[str, pd.DataFrame]] = {}
_bars_lock = threading.Lock()


def bars(key: str) -> pd.DataFrame:
    """The bound admitted bars, refused unless their content hash equals the admission binding's."""
    e = _exp(key)
    binding, _, _ = _binding(e)
    want = binding["canonical_bars"]["sha256"]
    with _bars_lock:
        hit = _bars_cache.get(key)
        if hit and hit[0] == want:
            return hit[1]
    if not e["bars"].exists():
        raise ExperimentsRefused("the bound bars have not been exported (scripts/research/c1_hist_b_export_bars.py)")
    content = gzip.decompress(e["bars"].read_bytes())
    if hashlib.sha256(content).hexdigest() != want:
        raise ExperimentsRefused("the exported bars do not match the admission binding")
    frame = pd.read_csv(io.BytesIO(content), dtype={"session_end_date": str, "selected_contract": str})
    frame["timestamp_et"] = pd.to_datetime(frame.window_start, unit="ns", utc=True).dt.tz_convert(ET)
    with _bars_lock:
        _bars_cache[key] = (want, frame)
    return frame


def session_bars(key: str, session: str) -> pd.DataFrame:
    f = bars(key)
    return f[f.session_end_date == session]


def _key_of_run(run_key: str) -> str | None:
    parts = run_key.split(":")
    return parts[1] if len(parts) == 3 and parts[0] == "experiment" and parts[1] in EXPERIMENTS else None


def trace(key: str, trial: str, client_id: str) -> dict[str, Any]:
    """Every journal row behind one trade, the checks that tie the trade to them, and a fresh reference re-derivation."""
    from src.research import c1_trade_check as ck
    e = _exp(key)
    spec, _ = _spec(e)
    binding, _, _ = _binding(e)
    t = _trial(spec, trial)
    path, body = _report(key, t["run"])
    trade = next((x for x in body["report"]["arms"][t["account"]]["trades"] if x["client_id"] == client_id), None)
    if trade is None:
        raise ExperimentsRefused("unknown trade")
    signal_id = client_id[len(t["account"]) + 1:]
    seen = paper._visible_at_all(body["rows"])
    picked = []
    for v, r in zip(seen, body["rows"]):
        ev = r["event"]
        oid = ev.get("order_id") or ev.get("client_id") or ""
        if (ev["type"] == "SIGNAL" and ev.get("signal_id") == signal_id) or \
           (ev["type"] == "DECISION" and ev.get("account") == t["account"] and ev.get("signal_id") == signal_id) or \
           (oid and oid.startswith(client_id)):
            x = paper.explain(r, v)
            picked.append({"seq": r["seq"], "type": ev["type"], "event_id": r["event_id"], "checksum": r["checksum"], "at_et": _et(r["at_ms"]),
                           "visible_et": _et(v), "text": x["text"], "event": ev})
    fills = [p["event"] for p in picked if p["type"] == "FILL"]
    entry = next((f for f in fills if f["order_id"] == client_id), None)
    exit_ = next((f for f in fills if f["order_id"] != client_id), None)
    gross = trade["side"] * (trade["exit_fill"] - trade["entry_fill"]) * TICK_CENTS * trade["quantity"]
    risk = (abs(trade["entry_fill"] - trade["stop"]) + t["slip"]) * TICK_CENTS * trade["quantity"] + trade["fees_cents"]
    checks = {"journal_chain_verified_on_read": True,
              "entry_fill_matches_journal": bool(entry) and entry["price_ticks"] == trade["entry_fill"] and entry["quantity"] == trade["quantity"],
              "exit_fill_matches_journal": bool(exit_) and exit_["price_ticks"] == trade["exit_fill"],
              "fees_match_fills": sum(f.get("fee_cents", 0) for f in fills) == trade["fees_cents"] == FEE_CENTS * trade["quantity"],
              "net_recomputed": gross - trade["fees_cents"] == trade["net_cents"] and gross == trade["gross_cents"]}
    day = session_bars(key, trade["session"])
    one = [(int(ms // 1_000_000), int(et.hour * 60 + et.minute), round(o / TICK), round(h / TICK), round(lo / TICK), round(c / TICK))
           for ms, et, o, h, lo, c in zip(day.window_start, day.timestamp_et, day.open, day.high, day.low, day.close)]
    report = {"arms": {t["account"]: {"trades": [trade]}}}
    ref = ck.check_arm(path / "journal.jsonl", report, t["account"], reward=Fraction(t["reward"]), slip=t["slip"], bars=lambda s: one,
                       flat_minute=spec["strategy"]["flat_et_minute"])
    checks["reference_rederivation_matches"] = ref["verdict"] == "MATCH"
    decision = next((p for p in picked if p["type"] == "DECISION"), None)
    open_ms = int(day.window_start.iloc[0] // 1_000_000)
    decided_ms = next((r["at_ms"] for r in body["rows"] if r["seq"] == decision["seq"]), open_ms) if decision else open_ms
    return {"key": key, "trial": t["short"], "client_id": client_id, "session": trade["session"], "journal": str((path / "journal.jsonl").relative_to(ROOT)),
            "journal_sha256": body["sha256"],
            "trade": {"side": trade["side"], "quantity": trade["quantity"], "entry": trade["entry_fill"] * TICK, "entry_et": _et(trade["entry_at_ms"]),
                      "stop": trade["stop"] * TICK, "target": None if trade["target"] is None else trade["target"] * TICK,
                      "exit": trade["exit_fill"] * TICK, "exit_et": _et(trade["exit_at_ms"]), "exit_kind": trade["exit_kind"],
                      "gross_cents": trade["gross_cents"], "fees_cents": trade["fees_cents"], "net_cents": trade["net_cents"],
                      "risk_cents": risk, "net_r": trade["net_cents"] / risk},
            "rows": picked, "checks": checks, "all_checks_pass": all(checks.values()),
            "reference": {k: ref[k] for k in ("verdict", "mismatches")},
            "replay": {"run": _run_key(key, t["run"]), "arm": t["account"], "session": trade["session"],
                       "cursor_ms": max(open_ms, decided_ms - 15 * 60_000)}}
