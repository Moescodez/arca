"""
7-day watchlist validation scoring — research-only thesis/scenario outcome tracking.
Reuses outcome_journal paths; stores validation rows in data/journal/validation_scores.jsonl.

Schema 2 (2026-11-12, after the forecast audit in docs/research/thesisiq_forecast_audit/AUDIT_v1.md):
  * each row records the reference price its range was built on, the range's inputs, and a check of that price
    against the last final close the scorer will use (fresh within REFERENCE_TOLERANCE_PCT, otherwise excluded
    from scoring);
  * each row records the source and as-of date of the price, the ATR and the risk-plan levels, and classifies them
    under fixed age rules (input_status). Only "current" inputs reach the headline; others are scored apart;
  * each row carries a hash of the whole file before it (prev_file_sha256, prev_rows), so any later edit of an
    earlier row, including the schema-1 rows, is detectable with verify_chain(). Earlier rows are never rewritten.
The range itself is computed exactly as before: the same weekly expectancy is passed into the same synthesis.

Forecast method v2.1 (prepared 2026-11-20; off until configs/thesisiq_forecast.json sets "reference_basis" to
"last_final_close"): the range is built on the scorer's own last final close instead of the record's live or premarket
quote, so the reference check is fresh by construction. The live quote is logged beside it (live_quote_at_logging) and
is not used. Schema and scoring are unchanged; rows carry forecast_method and reference_basis.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[2]
JOURNAL_ROOT = ROOT / "data" / "journal"
TEMPLATE_PATH = JOURNAL_ROOT / "validation_template.json"
VALIDATION_JSONL = JOURNAL_ROOT / "validation_scores.jsonl"
SCHEMA_VERSION = "2"
FORECAST_CONFIG = ROOT / "configs" / "thesisiq_forecast.json"


def reference_basis() -> str:
    """"live_quote" (method v2, the default) or "last_final_close" (method v2.1), from configs/thesisiq_forecast.json."""
    try:
        basis = json.loads(FORECAST_CONFIG.read_text()).get("reference_basis", "live_quote")
    except (OSError, ValueError):
        basis = "live_quote"
    return basis if basis in ("live_quote", "last_final_close") else "live_quote"


def _closes_for_logging(ticker: str, now: datetime):
    """The scorer's close series, refreshed when it lacks the latest weekday close that is already final at `now`.

    `validation_outcomes.yahoo_closes` refetches only when its cache is more than three days behind, so at a morning
    logging run it can end two sessions back (observed 2026-11-20: META, TSLA, COIN and UNH ended 2026-11-18). A range
    built on that close would later be excluded as base_date_mismatch, because the scorer's series by then has the
    missing close. Refetching here keeps the logged reference, the reference check and the later scoring on the same
    close. A holiday only costs one extra fetch."""
    import pandas as pd
    from src.learning.validation_outcomes import SESSION_CLOSE_UTC_HOUR, _close_series, yahoo_closes

    s = yahoo_closes(ticker)
    at = now if now.tzinfo else now.replace(tzinfo=timezone.utc)
    expected = (pd.Timestamp(at.astimezone(timezone.utc)).tz_localize(None) - pd.Timedelta(hours=SESSION_CLOSE_UTC_HOUR)).normalize()
    while expected.weekday() >= 5:
        expected -= pd.Timedelta(days=1)
    if s.empty or s.index[-1] < expected:
        from src.data_fetchers.ohlcv_cache import fetch_with_cache

        fresh, _ = fetch_with_cache(ticker, "2y", "1d", prefer_cache=False)
        fresh_s = _close_series(fresh)
        if not fresh_s.empty:
            s = fresh_s
    return s


def _scorer_base_close(ticker: str, now: datetime) -> Optional[tuple]:
    """(date, close) of the last close the scorer treats as final at `now`, from the scorer's own series."""
    try:
        from src.learning.validation_outcomes import last_final_index

        s = _closes_for_logging(ticker, now)
        i = last_final_index(s, now)
        return None if i is None else (s.index[i].strftime("%Y-%m-%d"), float(s.iloc[i]))
    except Exception:
        return None
REFERENCE_TOLERANCE_PCT = 0.1   # a reference price within 0.1% of the scorer's last final close counts as fresh
# Input-freshness rules, fixed 2026-11-12 before any schema-2 outcome existed. Ages are weekdays from the input's
# as-of date to the scorer's base date. An input without an as-of date is "unverified", never assumed current.
MAX_ATR_AGE_SESSIONS = 5        # the volatility that sets the range width must be at most one horizon old
MAX_LEVELS_AGE_SESSIONS = 21    # research target / invalidation levels must be at most about a month old


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def load_template() -> Dict[str, Any]:
    if not TEMPLATE_PATH.exists():
        return {"schema_version": "1", "baseline_fields": {}, "outcome_fields": {}}
    return json.loads(TEMPLATE_PATH.read_text(encoding="utf-8"))


def _enrich_from_synthesis(ticker: str, now: Optional[datetime] = None) -> Dict[str, Any]:
    """Pull thesis + scenario band from rules-first analyst synthesis when available, with the band's reference price."""
    out: Dict[str, Any] = {}
    basis = reference_basis()
    out["reference_basis"] = basis
    out["forecast_method"] = "v2.1" if basis == "last_final_close" else "v2"
    try:
        from src.app.ticker_terminal import load_ticker_record
        from src.research.analyst_synthesis import build_analyst_synthesis

        rec = load_ticker_record(ticker)
        if not rec:
            return out
        if basis == "last_final_close":
            live = (rec.get("risk_plan") or {}).get("current_price") or rec.get("current_price")
            base = _scorer_base_close(ticker, now or datetime.now(timezone.utc))
            out["live_quote_at_logging"] = live
            if base:
                rec = {**rec, "current_price": base[1], "risk_plan": {**(rec.get("risk_plan") or {}), "current_price": base[1]}}
                out["reference_close_date"] = base[0]
            else:
                out["reference_basis"] = "live_quote_fallback"   # no scorer close: the old basis; the check flags it
                out["forecast_method"] = "v2"
        expectancy = None
        try:
            from src.research.weekly_expectancy import compute_weekly_expectancy

            # The same call build_analyst_synthesis makes internally; computed here so its reference price is kept.
            expectancy = compute_weekly_expectancy(ticker, rec, risk_plan=rec.get("risk_plan") or {})
        except Exception:
            expectancy = None
        syn = (build_analyst_synthesis(ticker, rec, weekly_expectancy=expectancy) if expectancy is not None
               else build_analyst_synthesis(ticker, rec))
        thesis_doc = syn.get("thesis_document") or {}
        move = syn.get("expected_move_pct") or {}
        display = syn.get("display") or {}
        out["thesis_summary"] = (
            thesis_doc.get("executive_summary")
            or display.get("headline")
            or None
        )
        out["scenario_band_low_pct"] = move.get("scenario_band_low_pct")
        out["scenario_band_high_pct"] = move.get("scenario_band_high_pct")
        cw = display.get("constructive_weeks")
        out["constructive_week_flag"] = bool(cw) if cw is not None else None
        out["synthesis_source_status"] = syn.get("source_status")
        if expectancy:
            used = expectancy.get("inputs_used") or {}
            ev = expectancy.get("evaluation") or {}
            out.update(_input_as_of(ticker, rec, expectancy))
            if out.get("reference_close_date"):
                out["input_as_of"]["reference_price"] = {"source": "scorer_last_final_close (Yahoo, validation_outcomes)",
                                                         "as_of": out["reference_close_date"], "as_of_method": "scorer series index"}
            out["reference_price"] = expectancy.get("current_price")
            out["range_generated_at"] = expectancy.get("generated_at")
            out["range_inputs"] = {
                "atr_14": expectancy.get("atr_14"), "atr_source": used.get("atr_source"),
                "ohlcv_source": used.get("ohlcv_source"),
                "research_target": expectancy.get("research_target"), "target_source": used.get("target_source"),
                "invalidation_level": expectancy.get("invalidation_level"),
                "invalidation_source": used.get("invalidation_source"),
                "technical_bias": ev.get("technical_bias"), "fundamental_tilt": ev.get("fundamental_tilt"),
                "weekly_range_pct": expectancy.get("weekly_range_pct"),
            }
    except Exception:
        pass
    return out


def _input_as_of(ticker: str, rec: Dict[str, Any], expectancy: Dict[str, Any]) -> Dict[str, Any]:
    """Source and as-of date of each input the range was built on, read from the artifacts that supplied it."""
    rp = rec.get("risk_plan") or {}
    ref = expectancy.get("current_price")
    price_source = "risk_plan.current_price" if rp.get("current_price") else "record.current_price"
    price_as_of = None
    try:
        from src.research.ticker_data import load_artifact

        md = ((load_artifact(ticker, "unified_state.json") or {}).get("market_data") or {})
        if ref and md.get("last_close") and abs(float(md["last_close"]) / float(ref) - 1) < 1e-6:
            price_as_of = str(md.get("last_bar_date") or "")[:10] or None
    except Exception:
        pass
    atr_source = (expectancy.get("inputs_used") or {}).get("atr_source")
    atr_as_of = None
    try:
        if atr_source == "technicals_cache":
            from src.research.chart_indicators import load_indicators_cache

            atr_as_of = str((load_indicators_cache(ticker, "1D") or {}).get("bar_date") or "")[:10] or None
        elif atr_source == "ohlcv_computed":
            from src.research.weekly_expectancy import _load_daily_df

            df, _ = _load_daily_df(ticker)
            atr_as_of = df.index[-1].strftime("%Y-%m-%d") if df is not None and not df.empty else None
    except Exception:
        atr_as_of = None
    return {"input_as_of": {
        "reference_price": {"source": price_source, "as_of": price_as_of,
                            "as_of_method": "unified_state.market_data.last_bar_date when its last_close equals the price"},
        "atr_14": {"source": atr_source, "as_of": atr_as_of},
        "levels": _levels_as_of(ticker, rp, expectancy),
    }}


def _levels_as_of(ticker: str, rp: Dict[str, Any], expectancy: Dict[str, Any]) -> Dict[str, Any]:
    """Date the target/invalidation levels by the risk-plan file that holds them, only if they are the levels used.

    risk_plan.updated_at is NOT used: the audit found the levels recomputed almost daily while updated_at stayed
    fixed (COIN at 2026-10-12, AMD at 2026-06-16). The file's top-level generated_at moves with each recompute.
    """
    out = {"source": f"risk_plan ({rp.get('target_source')}, {rp.get('invalidation_source')})", "as_of": None,
           "plan_updated_at_field": rp.get("updated_at"), "as_of_method": "risk_plan.json generated_at when its levels equal the levels used"}
    try:
        from src.research.ticker_data import load_artifact

        doc = load_artifact(ticker, "risk_plan.json") or {}
        plan = doc.get("risk_plan") or {}
        used = (expectancy.get("research_target"), expectancy.get("invalidation_level"))
        if doc.get("generated_at") and (plan.get("target_price"), plan.get("invalidation_price")) == used:
            out["as_of"] = str(doc["generated_at"])[:10]
    except Exception:
        pass
    return out


def _age_sessions(as_of: Optional[str], base_date: Optional[str]) -> Optional[int]:
    if not as_of or not base_date:
        return None
    import numpy as np

    return max(0, int(np.busday_count(as_of, base_date)))


def input_status(as_of: Optional[Dict[str, Any]], base_date: Optional[str]) -> Dict[str, Any]:
    """Classify the range's inputs under the fixed freshness rules. Never repairs an input."""
    as_of = as_of or {}
    atr_age = _age_sessions((as_of.get("atr_14") or {}).get("as_of"), base_date)
    lvl_age = _age_sessions((as_of.get("levels") or {}).get("as_of"), base_date)
    problems = []
    if atr_age is None:
        problems.append("atr_unverified")
    elif atr_age > MAX_ATR_AGE_SESSIONS:
        problems.append("stale_atr")
    if lvl_age is None:
        problems.append("levels_unverified")
    elif lvl_age > MAX_LEVELS_AGE_SESSIONS:
        problems.append("stale_levels")
    return {"atr_age_sessions": atr_age, "levels_age_sessions": lvl_age,
            "input_status": "current" if not problems else "+".join(problems)}


def _reference_check(ticker: str, reference_price: Optional[float], now: datetime) -> Dict[str, Any]:
    """Compare the band's reference price with the last close the scorer will treat as final at logging time."""
    if not reference_price:
        return {"reference_check": "no_reference_price"}
    try:
        from src.learning.validation_outcomes import last_final_index

        s = _closes_for_logging(ticker, now)
        i = last_final_index(s, now)
    except Exception:
        s, i = None, None
    if s is None or i is None:
        return {"reference_check": "unverified_no_prices"}
    base = float(s.iloc[i])
    gap = (float(reference_price) / base - 1) * 100
    return {
        "scoring_base_date": s.index[i].strftime("%Y-%m-%d"),
        "scoring_base_close": round(base, 4),
        "reference_gap_pct": round(gap, 3),
        "reference_check": "fresh" if abs(gap) <= REFERENCE_TOLERANCE_PCT else "stale_or_unverified",
    }


def _append_jsonl(entry: Dict[str, Any]) -> None:
    """Append one row that carries a hash of the whole file before it (tamper evidence for every earlier row)."""
    JOURNAL_ROOT.mkdir(parents=True, exist_ok=True)
    prev = VALIDATION_JSONL.read_bytes() if VALIDATION_JSONL.exists() else b""
    if prev and not prev.endswith(b"\n"):
        raise RuntimeError(f"{VALIDATION_JSONL} does not end with a newline; refusing to append (inspect it first)")
    entry["chain"] = {"prev_rows": prev.count(b"\n"), "prev_file_sha256": hashlib.sha256(prev).hexdigest()}
    with VALIDATION_JSONL.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, default=str) + "\n")


def verify_chain(path: Optional[Path] = None) -> Dict[str, Any]:
    """Check every chained row against the bytes before it. Unchained rows are those written before schema 2."""
    path = path or VALIDATION_JSONL
    if not path.is_file():
        return {"status": "no_journal", "rows": 0, "chained_rows": 0, "breaks": []}
    data = path.read_bytes()
    lines = data.split(b"\n")
    h, rows, chained, breaks, first = hashlib.sha256(), 0, 0, [], None
    for idx, line in enumerate(lines):
        last = idx == len(lines) - 1
        if line.strip():
            rows += 1
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                row = {}
                breaks.append({"line": idx + 1, "reason": "unparseable"})
            chain = row.get("chain") if isinstance(row, dict) else None
            if chain:
                chained += 1
                first = first or idx + 1
                if chain.get("prev_rows") != idx or chain.get("prev_file_sha256") != h.copy().hexdigest():
                    breaks.append({"line": idx + 1, "reason": "earlier bytes changed"})
            elif first is not None:
                breaks.append({"line": idx + 1, "reason": "unchained row after the chain started"})
        if not last:
            h.update(line + b"\n")
    status = "broken" if breaks else ("ok" if chained else "no_chained_rows_yet")
    return {"status": status, "rows": rows, "chained_rows": chained, "first_chained_line": first,
            "breaks": breaks[:20], "head_sha256": hashlib.sha256(data).hexdigest(),
            "note": "the newest row is sealed by the next append; the head hash is recorded at each scoring run"}


def _load_entries() -> List[Dict[str, Any]]:
    if not VALIDATION_JSONL.exists():
        return []
    rows: List[Dict[str, Any]] = []
    for line in VALIDATION_JSONL.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def log_validation_entry(
    ticker: str,
    *,
    notes: str = "",
    thesis_summary: Optional[str] = None,
    scenario_band_low_pct: Optional[float] = None,
    scenario_band_high_pct: Optional[float] = None,
    constructive_week_flag: Optional[bool] = None,
) -> Dict[str, Any]:
    """Create a day-0 validation baseline row; returns the persisted entry."""
    sym = ticker.upper().strip()
    now = datetime.now(timezone.utc)
    enriched = _enrich_from_synthesis(sym)
    manual = scenario_band_low_pct is not None or scenario_band_high_pct is not None
    reference = None if manual else enriched.get("reference_price")
    check = ({"reference_check": "manual_range_no_reference"} if manual
             else _reference_check(sym, reference, now))
    as_of = None if manual else enriched.get("input_as_of")
    status = ({"input_status": "manual_range"} if manual
              else input_status(as_of, check.get("scoring_base_date")))
    entry: Dict[str, Any] = {
        "validation_id": f"val_{sym}_{datetime.now().strftime('%Y%m%d')}_{uuid.uuid4().hex[:8]}",
        "logged_at": now.replace(microsecond=0).isoformat(),
        "ticker": sym,
        "date": now.strftime("%Y-%m-%d"),
        "thesis_summary": thesis_summary or enriched.get("thesis_summary"),
        "scenario_band_low_pct": (
            scenario_band_low_pct
            if scenario_band_low_pct is not None
            else enriched.get("scenario_band_low_pct")
        ),
        "scenario_band_high_pct": (
            scenario_band_high_pct
            if scenario_band_high_pct is not None
            else enriched.get("scenario_band_high_pct")
        ),
        "constructive_week_flag": (
            constructive_week_flag
            if constructive_week_flag is not None
            else enriched.get("constructive_week_flag")
        ),
        "reference_price": reference,
        "range_generated_at": None if manual else enriched.get("range_generated_at"),
        "range_inputs": None if manual else enriched.get("range_inputs"),
        "input_as_of": as_of,
        **check,
        **status,
        "price_at_7d": None,
        "band_hit": None,
        "thesis_correct": None,
        "notes": notes or "",
        "synthesis_source_status": enriched.get("synthesis_source_status"),
        "forecast_method": None if manual else enriched.get("forecast_method"),
        "reference_basis": None if manual else enriched.get("reference_basis"),
        "live_quote_at_logging": None if manual else enriched.get("live_quote_at_logging"),
        "research_only": True,
        "schema_version": SCHEMA_VERSION,
    }
    _append_jsonl(entry)
    return entry


def list_validation_entries(*, ticker: Optional[str] = None) -> List[Dict[str, Any]]:
    rows = _load_entries()
    if ticker:
        sym = ticker.upper()
        rows = [r for r in rows if str(r.get("ticker", "")).upper() == sym]
    rows.sort(key=lambda r: r.get("logged_at") or "", reverse=True)
    return rows


def format_validation_console(entry: Dict[str, Any]) -> str:
    band = "—"
    low = entry.get("scenario_band_low_pct")
    high = entry.get("scenario_band_high_pct")
    if low is not None and high is not None:
        band = f"{low:+.1f}% to {high:+.1f}%"
    ref = entry.get("reference_price")
    ref_line = (f"   Reference price {ref} vs scorer close {entry.get('scoring_base_close')} "
                f"({entry.get('scoring_base_date')}): {entry.get('reference_check')}\n") if ref else (
                f"   Reference check: {entry.get('reference_check')}\n")
    ref_line += (f"   Inputs: {entry.get('input_status')} (ATR age {entry.get('atr_age_sessions')} sessions, "
                 f"levels age {entry.get('levels_age_sessions')} sessions)\n") if entry.get("input_status") else ""
    return (
        f"✅ Validation log: {entry.get('validation_id')}\n"
        f"   {entry.get('ticker')} · {entry.get('date')} · band {band}\n"
        f"{ref_line}"
        f"   Constructive week: {entry.get('constructive_week_flag')}\n"
        f"   File: {VALIDATION_JSONL}"
    )
