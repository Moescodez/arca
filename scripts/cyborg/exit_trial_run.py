#!/usr/bin/env python3
"""The single evaluation of CYBORG-LEADER-v1-EXIT-VS-ATR-TRAIL (Sleeve A). Frozen with the spec; runs once.

    .venv/bin/python scripts/cyborg/exit_trial_run.py --plan
    .venv/bin/python scripts/cyborg/exit_trial_run.py --approval "<the owner's words>" \
        --broker-export data/private/owner_fills/normalized/<export>_normalized_v1.csv

It refuses, and writes nothing, unless:
- the trial is registered with the frozen spec, and the journal still holds the lines it held at registration and at
  each recorded amendment;
- this file and src/cyborg/exit_trial.py equal the spec's pins, every other pinned file equals its pin or its last
  recorded amendment, and the config values the trial depends on equal the spec's copy (the calendar may only have
  gained closures, none of them on a session the store holds; the result lists them);
- the owner has granted the trial the use of the stored bars (the registry row CYBORG-LEADER-v1-TRIAL-USE-GRANT-1);
- the evaluation point has been reached (50 population trades settled, or the deadline has passed);
- the broker export begins on or before the day the first population trade was journaled and runs to the last
  journaled exit;
- the stored bars the settled trades were computed from can be read back (the authorization stands, every session is
  on disk, no stored symbol has become a guarded one);
- no evaluation is on record: no registry row, no result file.
After 2028-01-31 it computes nothing and records the outcome ABANDONED.

--broker-export is the owner's broker activity for the trial period, normalized by
scripts/research/owner_fills_normalize.py. Every 21-45 DTE single-stock long-call round trip in it is matched to a LIVE
journal trade by contract and entry day, and each matched trade's exits must be the broker's. Every frozen
BASELINE_EXIT line is settled again from the journal lines before it and the stored bars; a line that is not
reproduced is not used. Trades the comparison cannot see count against coverage; below 90% the label is
INTEGRITY_LIMITED, and a directional label must hold up against the unseen trades (src/cyborg/exit_trial.py).

It first appends one registry row, CYBORG-LEADER-v1-EXIT-TRIAL-EVALUATION, with the label, the main figures, the
hashes of the broker export and of the result, and the journal's tip: that row marks the evaluation as consumed, so
deleting the result file reopens nothing. Then it writes reports/cyborg/exit_trial_v1/RESULT.json. The outcome and
the disposition are recorded afterwards, on the owner's approval.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.cyborg import data, exit_trial, guard, journal, rules  # noqa: E402

SPEC = ROOT / "docs/cyborg/SPEC_CYBORG_EXIT_TRIAL_v1.json"
OUT = ROOT / "reports/cyborg/exit_trial_v1"
AMENDMENT = "CYBORG-LEADER-v1-EXIT-TRIAL-AMENDMENT"
EVALUATION = "CYBORG-LEADER-v1-EXIT-TRIAL-EVALUATION"      # the registry row that marks the single evaluation as consumed
PROTECTED = "src/data_acquisition/protected.py"            # decides which symbols are guarded; not pinned, so its hash is reported
SENSITIVITY_MULTIPLES = (0.75, 3.0)          # 0.5x and 2x the frozen 1.5; report only
RANGE_TOLERANCE = 0.005                      # a typed price may sit 0.5% outside the stored daily range before it is listed
ATR_REACH_DAYS = 45                          # calendar days before an entry session that hold the 21 sessions its ATR needs


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _h(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def amendments(rows: list[dict]) -> list[dict]:
    return [r for r in rows if r.get("event_type") == "research_decision" and r.get("name", "").startswith(AMENDMENT)]


def gate(rows: list[dict]) -> tuple[dict, dict, dict]:
    """The frozen spec, the registration row and the closures added to the calendar since the freeze, or SystemExit."""
    if not SPEC.exists():
        raise SystemExit("refused: no frozen spec")
    spec, digest = json.loads(SPEC.read_text()), sha(SPEC)
    regs = [r for r in rows if r.get("event_type") == "experiment_registration" and r.get("strategy_id") == exit_trial.TRIAL]
    if len(regs) != 1 or regs[0].get("spec_sha256") != digest:
        raise SystemExit(f"refused: {exit_trial.TRIAL} is not registered with this spec")
    allowed = dict(spec["code_sha256"])
    for r in amendments(rows):                         # each amendment replaces one file's accepted hash, in order
        p = r["payload"]
        if p["file"] in spec["amendment_rule"]["never_amended"] or allowed.get(p["file"]) != p["from_sha256"]:
            raise SystemExit(f"refused: amendment {r['name']} does not follow from the spec's pins")
        allowed[p["file"]] = p["to_sha256"]
    drift = sorted(k for k, v in allowed.items() if sha(ROOT / k) != v)
    if drift:
        raise SystemExit(f"refused: files differ from the spec's pins and recorded amendments: {drift}")
    cfg = rules.load()
    moved, closures = exit_trial.config_drift(cfg, spec["frozen_config"])
    if moved:
        raise SystemExit(f"refused: the config's rule blocks differ from the spec: {sorted(moved)}")
    held = sorted({d.isoformat() for d in data.stored_sessions()} & set(closures.get("nyse_full_holidays", [])))
    if held:
        raise SystemExit(f"refused: the calendar gained a full closure on {held}, but the store holds a full session for that date")
    if not data.trial_use_granted(exit_trial.TRIAL, cfg, rows):
        raise SystemExit(f"refused: the owner has not granted this trial the use of the stored bars ({data.TRIAL_USE_RECORD})")
    if (any(r.get("event_type") == "experiment_outcome" and r.get("strategy_id") == exit_trial.TRIAL for r in rows)
            or any(r.get("name") == EVALUATION for r in rows) or (OUT / "RESULT.json").exists()):
        raise SystemExit("refused: this trial already has a result; a consumed evaluation is never rerun")
    return spec, regs[0], closures


def journal_since(reg: dict, amended: list[dict] = ()) -> tuple[list[dict], int]:
    """The journal, checked to hold the lines it held at registration and at each recorded amendment (the registry
    keeps its length and its last hash at those moments). Returns (rows, the line count at registration)."""
    n, tip = int(reg["parameters"]["journal_rows_at_registration"]), reg["parameters"]["journal_tip_at_registration"]
    rows = journal.read()                              # raises on a broken chain
    if len(rows) < n or (n and rows[n - 1]["hash"] != tip):
        raise SystemExit("refused: the journal does not begin with the lines it held at registration")
    for r in amended:
        k, tip = int(r["payload"]["journal_rows_at_amendment"]), r["payload"].get("journal_tip_at_amendment")
        if len(rows) < k or (k and rows[k - 1]["hash"] != tip):
            raise SystemExit(f"refused: the journal does not hold the lines it held at {r['name']}")
    return rows, n


def load_export(path: Path) -> list[dict]:
    with Path(path).open(newline="") as handle:
        rows = list(csv.DictReader(handle))
    need = {"instrument_type", "action", "option_symbol", "expiry", "put_call", "quantity", "fill_date"}
    if not rows or need - set(rows[0]):
        raise SystemExit(f"refused: {path} is not a normalized fills file (scripts/research/owner_fills_normalize.py)")
    return rows


def export_span(export: list[dict]) -> list[str]:
    """The first and last fill date of the export that can be read as a date."""
    days = []
    for r in export:
        try:
            days.append(date.fromisoformat(str(r.get("fill_date"))[:10]).isoformat())
        except ValueError:
            continue
    if not days:
        raise SystemExit("refused: the broker export holds no fill date that can be read")
    return [min(days), max(days)]


def preflight(pop: list[dict], cfg: dict, rows: list[dict]) -> None:
    """Refuse, before anything is computed or written, when the stored bars behind the settled trades cannot be read
    back: the authorization was revoked or an exposure record ended, a session is no longer on disk, or a stored
    symbol has become a guarded one. Without this, every frozen line would read as not reproduced and the single
    evaluation would be spent on a fault of the store."""
    entries, as_of = [], []
    for t in pop:
        b = t["baseline_exit"]
        if not isinstance(b, dict):
            continue
        try:
            first, last = (date.fromisoformat(str(b.get(k))) for k in ("entry_session", "computed_as_of_session"))
        except ValueError:                             # a line no settlement could have written: it fails on its own
            continue
        entries.append(first)
        as_of.append(last)
    if not entries:
        return
    stored = data.stored_sessions()
    if not stored:
        raise SystemExit("refused: the bar store is empty. Nothing was computed or written; restore the store and run again")
    lo, hi = max(stored[0], min(entries) - timedelta(days=ATR_REACH_DAYS)), min(stored[-1], max(as_of))
    if lo > hi:
        return
    try:
        data.load_panel(rules.sessions(lo, hi, cfg), cfg, rows=rows)
    except (data.DataError, PermissionError, ValueError) as exc:
        raise SystemExit(f"refused: the stored bars from {lo} to {hi} cannot be read back ({type(exc).__name__}: {exc}). Nothing was "
                         "computed or written; restore the store or the authorization and run again")


def _safe(fn, *args):
    """A report-only figure never blocks the frozen result: if it fails, the failure is recorded in its place."""
    try:
        return fn(*args)
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}"}


def stored_bar(sym: str, session: str, cfg: dict, rows: list[dict]) -> dict | None:
    try:
        panel = data.load_panel([date.fromisoformat(session)], cfg, rows=rows)
    except (data.DataError, PermissionError, ValueError):
        return None
    if sym not in panel.tickers or not np.isfinite(panel.c[0, panel.column(sym)]):
        return None
    k = panel.column(sym)
    return {"low": float(panel.l[0, k]), "high": float(panel.h[0, k]), "close": float(panel.c[0, k])}


def _settled_again(tid: str, before: list[dict], as_of: date, cfg: dict, rows: list[dict], splits: list, first_stored: date) -> dict | None:
    """One trade settled from these journal lines and the stored bars up to `as_of`; None if it cannot be."""
    t = journal.state(before, cfg).get(tid)
    if not t or not t["entry"] or t["status"] != "CLOSED":
        return None
    lo = max(first_stored, date.fromisoformat(t["entry"]["entry_session"]) - timedelta(days=ATR_REACH_DAYS))
    out = exit_trial.settle(t, data.load_panel(rules.sessions(lo, as_of, cfg), cfg, rows=rows), splits, cfg)
    return json.loads(json.dumps(out)) if out else None


def rederive(lines: list[dict], trades: dict, after_seq: int, cfg: dict, rows: list[dict]) -> tuple[dict, dict]:
    """Settle every settled population trade again, from the journal lines before its BASELINE_EXIT line and the stored
    bars up to the session that line was computed on.

    Returns (trade -> reason, for every frozen line that is not reproduced exactly: it was written by hand, under
    another rule set, from other bars, or it is malformed; trade -> the same snapshot from the values as first typed,
    corrections ignored, or None when the trade cannot be computed that way). The two settlements fail separately."""
    splits, stored = data.load_splits(), data.stored_sessions()
    failures = (data.DataError, PermissionError, ValueError, KeyError, TypeError, IndexError)
    bad: dict[str, str] = {}
    first: dict[str, dict | None] = {}
    for t in exit_trial.population(trades, after_seq):
        b, tid = t["baseline_exit"], t["trade_id"]
        if not b:
            continue
        before = [r for r in lines if r["seq"] < t["baseline_seq"]]
        try:
            again = _settled_again(tid, before, date.fromisoformat(b["computed_as_of_session"]), cfg, rows, splits, stored[0])
        except failures:
            again = None
        if again is None or again != b:
            bad[tid] = "FROZEN_LINE_NOT_REPRODUCED"
        if not t["early_corrections"]:
            first[tid] = b
            continue
        try:
            plain = [r for r in before if r["event_type"] != "CORRECTION"]
            first[tid] = _settled_again(tid, plain, date.fromisoformat(b["computed_as_of_session"]), cfg, rows, splits, stored[0])
        except failures:
            first[tid] = None
    return bad, first


def _usable(trades: dict, after_seq: int, skip: dict) -> list[dict]:
    """The trades the verdict uses: settled, not left out by the broker match or the re-derivation, baseline exited."""
    return [t for t in exit_trial.population(trades, after_seq)
            if t["baseline_exit"] and t["trade_id"] not in skip and t["baseline_exit"]["status"] == "EXITED"]


def price_checks(trades: dict, after_seq: int, cfg: dict, rows: list[dict], skip: dict) -> list[dict]:
    """Report only: typed underlying prices outside that session's stored low-high range, from the frozen snapshots."""
    out = []
    for t in _usable(trades, after_seq, skip):
        b, sym = t["baseline_exit"], t["plan"]["underlying"]
        points = [("entry", b["entry_session"], b["entry_price"])] + [("exit", m["session"], m["underlying_typed"]) for m in b["manual"]]
        for what, session, price in points:
            bar = stored_bar(sym, session, cfg, rows)
            if bar is None:
                out.append({"trade_id": t["trade_id"], "what": what, "session": session, "problem": "no stored bar"})
            elif not bar["low"] * (1 - RANGE_TOLERANCE) <= price <= bar["high"] * (1 + RANGE_TOLERANCE):
                out.append({"trade_id": t["trade_id"], "what": what, "session": session, "typed": price, "stored_low": bar["low"],
                            "stored_high": bar["high"], "problem": "outside the session's range"})
    return out


def hold_to_exit_by(trades: dict, after_seq: int, cfg: dict, rows: list[dict], skip: dict) -> dict:
    """Report only: the owner's exits against simply holding the stock to the close of the exit-by date. It stands in
    for a direction-only baseline: how much of d is exit timing, and how much is the stock having gone up."""
    d = []
    for t in _usable(trades, after_seq, skip):
        b = t["baseline_exit"]
        bar = stored_bar(t["plan"]["underlying"], b["exit_by"], cfg, rows)
        if bar is None:
            continue
        qty = sum(m["quantity"] for m in b["manual"])
        manual = sum(m["quantity"] * m["underlying_typed"] for m in b["manual"]) / qty
        d.append((manual - bar["close"]) / b["atr20"])
    return {"n": len(d), "mean_manual_minus_hold_atr": round(float(np.mean(d)), 4) if d else None}


def sensitivity(trades: dict, after_seq: int, cfg: dict, rows: list[dict], cover: dict, bad: dict) -> dict:
    """Report only: the same comparison with the baseline's ATR multiple at 0.5x and 2x. The verdict never uses it.
    Only trades whose frozen baseline exited are recomputed; a split or a missing bar stays excluded."""
    pop = _usable(trades, after_seq, {**cover["exclude"], **bad})
    if not pop:
        return {}
    first = min(date.fromisoformat(t["baseline_exit"]["entry_session"]) for t in pop)
    last = max(date.fromisoformat(t["baseline_exit"][k]) for t in pop for k in ("computed_as_of_session", "exit_by"))
    days = rules.sessions(first, min(last, data.stored_sessions()[-1]), cfg)        # a wider trail may run to the exit-by date
    panel, splits = data.load_panel(days, cfg, rows=rows), data.load_splits()
    out = {}
    for mult in SENSITIVITY_MULTIPLES:
        alt = dict(trades)
        for t in pop:
            b = t["baseline_exit"]
            leg = exit_trial.baseline(t["plan"]["underlying"], b["entry_price"], b["atr20"], mult, date.fromisoformat(b["entry_session"]),
                                      date.fromisoformat(b["exit_by"]), panel, splits, len(days) - 1)
            alt[t["trade_id"]] = {**t, "baseline_exit": {**b, **{k: None for k in ("kind", "exit_session", "exit_price")}, **leg}}
        r = exit_trial.report(alt, float(cfg["baseline"]["slippage_bps"]), after_seq, cover=cover, not_reproduced=bad)
        out[f"atr_multiple_{mult}"] = {"label_report_only": r["statistical_label"], "dropped": r["dropped"],
                                       **{k: r["primary"].get(k) for k in ("n", "clusters", "mean_d_atr", "p_two_sided_cluster_sign_flip")}}
    return out


def consume(registry, result: dict, text: str) -> None:
    """Append the registry row that marks the single evaluation as consumed, before the result file is written."""
    c = result.get("coverage") or {}
    payload = {"trial": exit_trial.TRIAL, "spec_sha256": result["spec_sha256"], "label": result["label"],
               "statistical_label": result.get("statistical_label"), "primary": result.get("primary"), "flags": result.get("flags"),
               "population": result.get("population"), "dropped": result.get("dropped"),
               "coverage": {k: c.get(k) for k in ("usable", "unseen", "unseen_in_owner_control", "share", "label_survives_unseen_trades")},
               "broker_export_sha256": result.get("broker_export_sha256"), "broker_export_span": result.get("broker_export_span"),
               "journal_tip": result["journal_tip"], "journal_rows": result["journal_rows"],
               "result_file": "reports/cyborg/exit_trial_v1/RESULT.json", "result_sha256": hashlib.sha256(text.encode()).hexdigest(),
               "owner_approval": result["owner_approval"], "run_utc": result["run_utc"],
               "what_this_row_is": "The single evaluation has been run. It is never run again. The outcome and the disposition are "
                                   "recorded separately, on the owner's approval."}
    event = {"event_id": _h({"event": "research_decision", "name": EVALUATION}), "event_type": "research_decision", "name": EVALUATION,
             "strategy_id": exit_trial.TRIAL, "sleeve": "A", "spec_sha256": result["spec_sha256"], "status": "EVALUATION_CONSUMED",
             "recorded_at": result["run_utc"], "payload": payload, "payload_sha256": _h(payload),
             "source": "scripts/cyborg/exit_trial_run.py", "broker_execution_enabled": False}
    if not registry.append_event(event):
        raise SystemExit("refused: the evaluation row was not written (one may exist already); nothing else was written")


def main(argv: list[str] | None = None) -> int:
    from src.research import experiment_registry as registry
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", action="store_true", help="show whether the evaluation point is reached; compute nothing")
    ap.add_argument("--approval", default="")
    ap.add_argument("--broker-export", help="normalized broker fills for the trial period")
    a = ap.parse_args(argv)
    rows = registry.read_registry()
    spec, reg, closures = gate(rows)
    cfg = rules.load()
    lines, after_seq = journal_since(reg, amendments(rows))
    trades = journal.state(lines, cfg)
    now = datetime.now(timezone.utc)
    today = now.astimezone(rules.ET).date()
    ok, why = exit_trial.ready(trades, today, after_seq)
    if a.plan:
        print(json.dumps({"trial": exit_trial.TRIAL, "ready": ok, "why": why, "journal": journal.verify()["status"]}, indent=1))
        return 0
    abandoned = today > exit_trial.ABANDON_AFTER
    if not ok and not abandoned:
        print(json.dumps({"trial": exit_trial.TRIAL, "ready": ok, "why": why, "journal": journal.verify()["status"]}, indent=1))
        return 1
    pop = exit_trial.population(trades, after_seq)
    record = {"trial": exit_trial.TRIAL, "spec_sha256": sha(SPEC), "sleeve": "A", "registered_at": reg["recorded_at"],
              "run_utc": now.isoformat(), "owner_approval": a.approval, "journal_tip": lines[-1]["hash"] if lines else None,
              "journal_rows": len(lines), "journal_rows_at_registration": after_seq, "ready": why,
              "amendments": [{"name": r["name"], **{k: r["payload"][k] for k in ("file", "reason", "journal_rows_at_amendment")}}
                             for r in amendments(rows)],
              "calendar_closures_added_after_registration": closures,
              "guarded_symbol_list": {"file": PROTECTED, "sha256_at_the_freeze": (spec.get("data") or {}).get("protected_py_sha256_at_the_freeze"),
                                      "sha256_at_the_run": sha(ROOT / PROTECTED)}}
    if abandoned:                                      # the window closed: the outcome is recorded and nothing is computed
        if len(a.approval.strip()) < 12:
            raise SystemExit("refused: recording the ABANDONED outcome needs --approval with the owner's words")
        result = {**record, "label": "ABANDONED", "statistical_label": None, "primary": None, "flags": [],
                  "population": len(pop), "settled": sum(bool(t["baseline_exit"]) for t in pop)}
        text = json.dumps(result, indent=1)
        consume(registry, result, text)
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / "RESULT.json").write_text(text)
        print(json.dumps({k: result[k] for k in ("trial", "label", "ready", "population", "settled")}, indent=1))
        return 0
    if len(a.approval.strip()) < 12 or not a.broker_export:
        raise SystemExit("refused: the run needs --approval with the owner's words and --broker-export with the normalized broker fills")
    export = load_export(Path(a.broker_export))
    registered = datetime.fromisoformat(reg["recorded_at"]).astimezone(rules.ET).date()
    span = export_span(export)
    ends = max((str(x["exit_session"]) for t in pop for x in t["exits"]), default=registered.isoformat())
    if span[1] < ends:
        raise SystemExit(f"refused: the broker export ends on {span[1]}, before the last journaled exit ({ends})")
    if pop:                                            # by the journal's own clock, never a typed day
        journaled = datetime.fromisoformat(pop[0]["entry"]["recorded_at"].replace("Z", "+00:00")).astimezone(rules.ET).date().isoformat()
        if span[0] > journaled:
            raise SystemExit(f"refused: the broker export begins on {span[0]}, after the first population trade was journaled ({journaled}). "
                             "Export the whole period, from before the registration day; nothing was computed or written")
    preflight(pop, cfg, rows)
    trips, unparsed = exit_trial.round_trips(export)
    cover = exit_trial.coverage(trades, trips, cfg, registered, after_seq, unparsed)
    bad, first = rederive(lines, trades, after_seq, cfg, rows)
    result = exit_trial.report(trades, float(cfg["baseline"]["slippage_bps"]), after_seq, cover=cover, not_reproduced=bad, first_typed=first)
    skip = {**cover["exclude"], **bad}                 # the report-only figures use the trades the verdict uses
    result.update({**record, "broker_export_sha256": sha(Path(a.broker_export)), "broker_export_span": span,
                   "sensitivity_report_only": _safe(sensitivity, trades, after_seq, cfg, rows, cover, bad),
                   "hold_to_exit_by_report_only": _safe(hold_to_exit_by, trades, after_seq, cfg, rows, skip),
                   "typed_price_checks_report_only": _safe(price_checks, trades, after_seq, cfg, rows, skip),
                   "scorecard": _safe(guard.scorecard, trades)})
    text = json.dumps(result, indent=1)
    consume(registry, result, text)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "RESULT.json").write_text(text)
    print(json.dumps({k: result[k] for k in ("trial", "label", "statistical_label", "primary", "flags", "dropped")}
                     | {"coverage": {k: result["coverage"][k] for k in ("usable", "unseen", "unseen_in_owner_control", "share",
                                                                        "label_survives_unseen_trades")}}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
