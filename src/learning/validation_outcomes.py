"""Score ThesisIQ's weekly validation forecasts against what prices actually did. Research-only.

Reads data/journal/validation_scores.jsonl (never edits it) and writes two derived files:
  data/journal/validation_outcomes.jsonl  one scored row per forecast (rewritten each run, deterministic)
  data/journal/validation_accuracy.json   the summary that Discord signals and the weekly report quote

Method, fixed before any outcome was read:
  * one forecast per ticker per date (the first one logged that day);
  * base price = the last daily close that was final before the forecast was logged;
  * outcome = the close HORIZON_SESSIONS trading sessions later; forecasts whose week is not complete stay pending;
  * hit = the outcome return falls inside the logged range [low, high];
  * the range's tilt (its centre beyond ±TILT_DEADBAND_PCT) is read as an implied direction and checked.
Daily forecasts overlap, so a non-overlapping subsample (every HORIZON_SESSIONS-th forecast per ticker) is reported too.

Method v2 (2026-11-12, after docs/research/thesisiq_forecast_audit/AUDIT_v1.md, fixed before any v2 outcome exists):
  * schema-2 forecasts log the price their range was built on. They are scored from that price, and only when it
    matched the last final close at logging time ("fresh"); otherwise they are excluded and counted, never scored;
  * schema-1 forecasts are scored exactly as before but reported apart as "legacy_v1": their range was built on a
    stale or intraday price (median 6.6% from the scored close), so they are not a valid test;
  * among those, only forecasts whose ATR and risk-plan levels were current under the logged age rules reach the
    headline; the rest are scored apart as "stale_inputs";
  * every block also reports the same-width range centred on zero, the benchmark the coverage must beat.
The figure called "hit_rate" is range coverage: the share of weeks whose move landed inside the range. It is not
directional accuracy.
"""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional

import pandas as pd

from src.learning.journal_scoring import JOURNAL_ROOT

OUTCOMES_JSONL = JOURNAL_ROOT / "validation_outcomes.jsonl"
ACCURACY_JSON = JOURNAL_ROOT / "validation_accuracy.json"
HORIZON_SESSIONS = 5
TILT_DEADBAND_PCT = 0.5
SESSION_CLOSE_UTC_HOUR = 21          # 16:00 ET is 20:00 or 21:00 UTC; the later hour never uses a close too early
METHOD = ("v2: schema-2 forecasts are scored from their logged reference price when it matched the last final close at "
          "logging (else excluded); outcome = close 5 trading sessions later; coverage = outcome return inside the logged "
          "range, shown beside a same-width range centred on zero; tilt = range centre beyond ±0.5% read as a direction. "
          "Schema-1 forecasts are reported apart as legacy_v1 (reference price not logged; not a valid test). "
          "One forecast per ticker per date.")
LEGACY_NOTE = ("Forecasts before schema 2 did not log their reference price; the audits of 2026-11-12 found it a median 6.6% "
               "from the scored close and the range width built on an ATR cached in mid-June. None of the 510 meets the "
               "schema-2 rules, so these figures are not a valid test of skill "
               "(docs/research/thesisiq_forecast_audit/AUDIT_v1.md).")

CloseLoader = Callable[[str], pd.Series]


def _load_entries(path: Path) -> List[Dict[str, Any]]:
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def yahoo_closes(ticker: str) -> pd.Series:
    """Daily closes, refetched when the cache is more than three days behind."""
    from src.data_fetchers.ohlcv_cache import fetch_with_cache

    df, _ = fetch_with_cache(ticker, "2y", "1d", prefer_cache=True)
    s = _close_series(df)
    if s.empty or s.index[-1] < pd.Timestamp(datetime.now(timezone.utc).date()) - pd.Timedelta(days=3):
        fresh, _ = fetch_with_cache(ticker, "2y", "1d", prefer_cache=False)
        fresh_s = _close_series(fresh)
        if not fresh_s.empty:
            s = fresh_s
    return s


def _close_series(df: Optional[pd.DataFrame]) -> pd.Series:
    if df is None or df.empty:
        return pd.Series(dtype=float)
    col = next((c for c in df.columns if str(c).lower() in ("close", "adj close", "adj_close")), None)
    if col is None:
        return pd.Series(dtype=float)
    if not isinstance(df.index, pd.DatetimeIndex):
        dcol = next((c for c in df.columns if str(c).lower() in ("date", "datetime", "timestamp")), None)
        if dcol is None:
            return pd.Series(dtype=float)
        idx = pd.to_datetime(df[dcol].astype(str).str[:10])
    else:
        idx = pd.to_datetime(df.index.strftime("%Y-%m-%d"))
    return pd.Series(pd.to_numeric(df[col], errors="coerce").values, index=idx).dropna().sort_index()


def last_final_index(s: pd.Series, at: datetime) -> Optional[int]:
    """Index of the last daily close treated as final at time `at` (the one rule for scoring and logging)."""
    at = at if at.tzinfo else at.replace(tzinfo=timezone.utc)
    final_before = [i for i, day in enumerate(s.index)
                    if day.to_pydatetime().replace(tzinfo=timezone.utc) + timedelta(hours=SESSION_CLOSE_UTC_HOUR) <= at]
    return final_before[-1] if final_before else None


def score_entries(entries: Iterable[Dict[str, Any]], closes: CloseLoader) -> Dict[str, Any]:
    """Pure scoring: entries plus a close loader -> scored rows and pending ids."""
    seen, chosen = set(), []
    for r in sorted(entries, key=lambda r: r.get("logged_at") or ""):
        t, d = str(r.get("ticker") or "").upper(), r.get("date")
        if not t or " " in t or not d or (t, d) in seen:
            continue
        if r.get("scenario_band_low_pct") is None or r.get("scenario_band_high_pct") is None:
            continue
        seen.add((t, d))
        chosen.append(r)

    series: Dict[str, pd.Series] = {}
    scored, pending, unpriced, excluded = [], [], [], []
    for r in chosen:
        t = r["ticker"].upper()
        v2 = str(r.get("schema_version") or "1") == "2"
        if v2 and (r.get("reference_check") != "fresh" or not r.get("reference_price")):
            excluded.append({"validation_id": r.get("validation_id"), "reason": str(r.get("reference_check") or "no_reference_check")})
            continue
        if t not in series:
            try:
                series[t] = closes(t)
            except Exception:  # noqa: BLE001 - a ticker without prices is reported, not guessed
                series[t] = pd.Series(dtype=float)
        s = series[t]
        if s.empty:
            unpriced.append(r.get("validation_id"))
            continue
        logged = datetime.fromisoformat(str(r.get("logged_at") or f"{r['date']}T00:00:00+00:00").replace("Z", "+00:00"))
        i = last_final_index(s, logged)
        if i is None:
            unpriced.append(r.get("validation_id"))
            continue
        if v2 and s.index[i].strftime("%Y-%m-%d") != r.get("scoring_base_date"):
            excluded.append({"validation_id": r.get("validation_id"), "reason": "base_date_mismatch"})
            continue
        if i + HORIZON_SESSIONS >= len(s):
            pending.append(r.get("validation_id"))
            continue
        base = float(r["reference_price"]) if v2 else float(s.iloc[i])
        end = float(s.iloc[i + HORIZON_SESSIONS])
        ret = round((end / base - 1) * 100, 3)
        lo, hi = float(r["scenario_band_low_pct"]), float(r["scenario_band_high_pct"])
        centre = (lo + hi) / 2
        tilt = "up" if centre > TILT_DEADBAND_PCT else "down" if centre < -TILT_DEADBAND_PCT else "flat"
        scored.append({
            "validation_id": r.get("validation_id"), "ticker": t, "date": r["date"],
            "method": "v2_reference" if v2 else "v1_legacy",
            "input_status": (r.get("input_status") or "unverified_inputs") if v2 else "not_logged",
            "base_date": s.index[i].strftime("%Y-%m-%d"), "base_close": round(base, 4),
            "end_date": s.index[i + HORIZON_SESSIONS].strftime("%Y-%m-%d"), "end_close": round(end, 4),
            "return_pct": ret, "band_low_pct": lo, "band_high_pct": hi, "band_hit": lo <= ret <= hi,
            "zero_centred_hit": abs(ret) <= (hi - lo) / 2,
            "miss": "above" if ret > hi else "below" if ret < lo else None,
            "tilt": tilt, "tilt_correct": None if tilt == "flat" else (ret > 0) == (tilt == "up"),
            "up_week": ret > 0, "constructive_week_flag": r.get("constructive_week_flag"), "research_only": True,
        })
    return {"scored": scored, "pending": pending, "unpriced": unpriced, "excluded": excluded}


def _block(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    n = len(rows)
    if not n:
        return {"n": 0}
    tilted = [r for r in rows if r["tilt_correct"] is not None]
    hit = sum(r["band_hit"] for r in rows) / n
    zero = sum(abs(r["return_pct"]) <= (r["band_high_pct"] - r["band_low_pct"]) / 2 for r in rows) / n
    return {
        "n": n,
        "hit_rate": round(hit, 4),
        "zero_centred_rate": round(zero, 4),
        "coverage_minus_zero_centred_pts": round((hit - zero) * 100, 1),
        "independent_weeks": round(len({r.get("base_date") or r["date"] for r in rows}) / HORIZON_SESSIONS, 1),
        "above_rate": round(sum(r["miss"] == "above" for r in rows) / n, 4),
        "below_rate": round(sum(r["miss"] == "below" for r in rows) / n, 4),
        "tilt_n": len(tilted),
        "tilt_direction_rate": round(sum(r["tilt_correct"] for r in tilted) / len(tilted), 4) if tilted else None,
        "up_week_rate": round(sum(r["up_week"] for r in rows) / n, 4),
        "mean_return_pct": round(sum(r["return_pct"] for r in rows) / n, 3),
        "mean_band_width_pct": round(sum(r["band_high_pct"] - r["band_low_pct"] for r in rows) / n, 3),
        "constructive_true": sum(bool(r["constructive_week_flag"]) for r in rows),
    }


def _group(rows: List[Dict[str, Any]], now: datetime) -> Dict[str, Any]:
    rows = sorted(rows, key=lambda r: (r["ticker"], r["date"]))
    by_ticker: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    by_month: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by_ticker[r["ticker"]].append(r)
        by_month[r["date"][:7]].append(r)
    cutoff = (now - timedelta(days=30)).date().isoformat()
    offsets = []
    for k in range(HORIZON_SESSIONS):
        sub = [r for t in by_ticker.values() for r in t[k::HORIZON_SESSIONS]]
        offsets.append(round(sum(r["band_hit"] for r in sub) / len(sub), 4) if sub else None)
    return {
        "overall": _block(rows),
        "non_overlapping": _block([r for t in by_ticker.values() for r in t[::HORIZON_SESSIONS]]),
        "non_overlapping_offset_rates": offsets,
        "last_30_days": _block([r for r in rows if r["date"] >= cutoff]),
        "per_ticker": {t: _block(v) for t, v in sorted(by_ticker.items())},
        "by_month": {m: _block(v) for m, v in sorted(by_month.items())},
    }


def summarise(result: Dict[str, Any], now: Optional[datetime] = None) -> Dict[str, Any]:
    """Headline blocks use only schema-2 forecasts scored from a fresh logged reference price; schema 1 is legacy_v1."""
    now = now or datetime.now(timezone.utc)
    rows = result["scored"]
    v2 = [r for r in rows if r.get("method") == "v2_reference"]
    current = [r for r in v2 if r.get("input_status", "current") == "current"]
    stale_inputs = [r for r in v2 if r.get("input_status", "current") != "current"]
    legacy = [r for r in rows if r.get("method") != "v2_reference"]
    reasons: Dict[str, int] = defaultdict(int)
    for e in result.get("excluded") or []:
        reasons[e["reason"]] += 1
    head = _group(current, now)
    return {
        "schema": "thesisiq.validation_accuracy.v2",
        "generated_at": now.replace(microsecond=0).isoformat(),
        "scored_through": max((r["end_date"] for r in current), default=None),
        "first_forecast": min((r["date"] for r in current), default=None),
        "headline_basis": "schema-2 forecasts scored from a fresh logged reference price with current inputs",
        **head,
        "stale_inputs": {"overall": _block(stale_inputs),
                         "by_status": {k: len([r for r in stale_inputs if r.get("input_status") == k])
                                       for k in sorted({r.get("input_status") for r in stale_inputs})},
                         "note": "fresh reference price, but ATR or risk-plan levels older than the fixed limits"},
        "legacy_v1": {**_group(legacy, now), "scored_through": max((r["end_date"] for r in legacy), default=None),
                      "first_forecast": min((r["date"] for r in legacy), default=None), "note": LEGACY_NOTE},
        "excluded": dict(reasons),
        "pending": len(result["pending"]),
        "unpriced": len(result["unpriced"]),
        "metric_note": "hit_rate is range coverage (move landed inside the range), not directional accuracy",
        "method": METHOD,
        "price_source": "Yahoo daily closes via src/data_fetchers/ohlcv_cache.py",
        "research_only": True,
    }


def run_scoring(closes: CloseLoader = yahoo_closes, *, write: bool = True, source: Optional[Path] = None) -> Dict[str, Any]:
    from src.learning import journal_scoring

    path = source or journal_scoring.VALIDATION_JSONL
    result = score_entries(_load_entries(path), closes)
    summary = summarise(result)
    summary["journal_integrity"] = journal_scoring.verify_chain(path)
    if write:
        from src.utils.atomic_json import atomic_write_json

        OUTCOMES_JSONL.parent.mkdir(parents=True, exist_ok=True)
        tmp = OUTCOMES_JSONL.with_suffix(".jsonl.tmp")
        tmp.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in result["scored"]), encoding="utf-8")
        tmp.replace(OUTCOMES_JSONL)
        atomic_write_json(ACCURACY_JSON, summary, indent=2, sort_keys=False, trailing_newline=True)
    return summary


def _coverage_text(block: Dict[str, Any]) -> str:
    return (f"range contained the week's move {block['hit_rate']:.0%} of {block['n']} forecasts "
            f"(same-width range centred on zero: {block.get('zero_centred_rate', 0):.0%}; "
            f"about {block.get('independent_weeks', 0):.0f} independent weeks)")


def format_accuracy_console(summary: Dict[str, Any]) -> str:
    o = summary.get("overall") or {}
    legacy = (summary.get("legacy_v1") or {}).get("overall") or {}
    lines = ["", "VALIDATION FORECAST CHECK (research-only)", "=" * 50]
    if o.get("n"):
        lines += [f"Range coverage (method v2): {_coverage_text(o)}.",
                  f"Direction implied by the range: {o['tilt_direction_rate']:.1%} of {o['tilt_n']} (50% is a coin flip)"
                  if o.get("tilt_direction_rate") is not None else "Direction: no tilted ranges"]
        for t, b in (summary.get("per_ticker") or {}).items():
            lines.append(f"  {t:5} coverage {b['hit_rate']:.0%} of {b['n']}  (zero-centred {b['zero_centred_rate']:.0%}, width {b['mean_band_width_pct']:.1f} pts)")
    else:
        lines.append("Method v2 (reference price logged): no forecast has a completed week yet.")
    si = (summary.get("stale_inputs") or {}).get("overall") or {}
    if si.get("n"):
        lines.append(f"Scored apart, stale inputs {summary['stale_inputs'].get('by_status')}: {_coverage_text(si)}.")
    if summary.get("excluded"):
        lines.append(f"Excluded, reference price not fresh or not verified: {summary['excluded']}")
    if legacy.get("n"):
        lines += ["", f"Legacy forecasts (schema 1): {_coverage_text(legacy)}.", f"  {LEGACY_NOTE}"]
    integ = summary.get("journal_integrity") or {}
    if integ:
        lines.append(f"Journal hash chain: {integ.get('status')} ({integ.get('chained_rows', 0)} chained of {integ.get('rows', 0)} rows)")
    lines += ["", f"Pending: {summary.get('pending', 0)}.  Method: {summary['method']}"]
    return "\n".join(lines)


# ---------------------------------------------------------------- weekly Discord summary

WEEKLY_STATE = Path(__file__).resolve().parents[2] / "data" / "alerts" / "weekly_accuracy_state.json"


def weekly_embed(summary: Dict[str, Any]) -> Dict[str, Any]:
    o, last = summary.get("overall") or {}, summary.get("last_30_days") or {}
    legacy = (summary.get("legacy_v1") or {}).get("overall") or {}
    lines = []
    if o.get("n"):
        lines.append(f"Range coverage (method v2, scored through {summary.get('scored_through') or '—'}): {_coverage_text(o)}.")
        if last.get("n"):
            lines.append(f"Last 30 days: {last['hit_rate']:.0%} of {last['n']} (zero-centred {last.get('zero_centred_rate', 0):.0%}).")
        if o.get("tilt_direction_rate") is not None:
            lines.append(f"Direction implied by the range: right {o['tilt_direction_rate']:.0%} of {o['tilt_n']} (50% is a coin flip).")
    else:
        lines.append("Method v2 (reference price logged with each forecast): no completed week yet.")
    si = (summary.get("stale_inputs") or {}).get("overall") or {}
    if si.get("n"):
        lines.append(f"Scored apart, inputs older than the rules allow: {_coverage_text(si)}.")
    if summary.get("excluded"):
        lines.append(f"Excluded (reference price not fresh): {sum(summary['excluded'].values())}.")
    if legacy.get("n"):
        lines.append(f"Earlier forecasts: {_coverage_text(legacy)}. Not a valid test: their reference price was not logged.")
    total = o.get("n", 0) + legacy.get("n", 0)
    if total and not (o.get("constructive_true", 0) + legacy.get("constructive_true", 0)):
        lines.append("Constructive-week flag: never set in this period.")
    per = summary.get("per_ticker") or {}
    suffix = ""
    if not any(b.get("n") for b in per.values()):
        per, suffix = (summary.get("legacy_v1") or {}).get("per_ticker") or {}, " (legacy)"
    fields = [{"name": t + suffix, "value": f"{b['hit_rate']:.0%} of {b['n']} · zero-centred {b.get('zero_centred_rate', 0):.0%}", "inline": True}
              for t, b in per.items() if b.get("n")]
    return {"title": "ThesisIQ — weekly forecast check (range coverage)", "description": "\n".join(lines)[:4000], "color": 9807270,
            "fields": fields[:24], "footer": {"text": "ThesisIQ · research-only · coverage is not directional accuracy · Yahoo daily closes"}}


def send_weekly_summary(summary: Dict[str, Any], *, force: bool = False, now: Optional[datetime] = None) -> Dict[str, Any]:
    """Post the weekly summary once per ISO week (Discord). Respects THESISIQ_ALERTS_DRY_RUN. Never raises."""
    from src.utils import alert_manager as am

    now = now or datetime.now(timezone.utc)
    week = f"{now.isocalendar().year}-W{now.isocalendar().week:02d}"
    state: Dict[str, Any] = {}
    try:
        state = json.loads(WEEKLY_STATE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        pass
    out: Dict[str, Any] = {"week": week, "sent": False, "reason": None}
    if not force and state.get("last_week") == week:
        out["reason"] = "already_sent_this_week"
        return out
    if not ((summary.get("overall") or {}).get("n") or ((summary.get("legacy_v1") or {}).get("overall") or {}).get("n")):
        out["reason"] = "nothing_scored"
        return out
    embed = weekly_embed(summary)
    out["embed"] = embed
    if am.dry_run():
        out["reason"] = "dry_run"
        am.record_signal_decision({"kind": "weekly_accuracy", "week": week, "decision": "dry_run"})
        return out
    ok, status = am.post_discord_embed(embed)
    out.update(sent=ok, http_status=status, reason=None if ok else "delivery_failed")
    am.record_signal_decision({"kind": "weekly_accuracy", "week": week, "decision": "sent" if ok else "delivery_failed", "http_status": status})
    if ok:
        WEEKLY_STATE.parent.mkdir(parents=True, exist_ok=True)
        WEEKLY_STATE.write_text(json.dumps({"last_week": week, "sent_at": now.replace(microsecond=0).isoformat()}) + "\n", encoding="utf-8")
    return out
