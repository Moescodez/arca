"""Read-only research adapter and local, single-operator workspace storage.

Opening the workspace never invokes a provider or rewrites research artifacts.
Daily-bar estimates are deliberately separate from order-flow measurements.
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import re
import sqlite3
import uuid
from contextlib import contextmanager
from zoneinfo import ZoneInfo
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def market_today():
    return datetime.now(ZoneInfo("America/New_York")).date()


def symbol(value: str) -> str:
    value = value.strip().upper().removeprefix("$")
    if not re.fullmatch(r"[A-Z][A-Z0-9.-]{0,9}", value):
        raise ValueError("Use a stock or ETF symbol of up to 10 characters")
    return value


def number(value):
    try:
        n = float(value)
        return n if math.isfinite(n) and not isinstance(value, bool) else None
    except (TypeError, ValueError):
        return None


def read_object(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(), parse_constant=lambda _: None)
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def freshness(value, today: date) -> str:
    try:
        raw = str(value)
        if "T" in raw:
            stamp = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            source_date = stamp.astimezone(ZoneInfo("America/New_York")).date() if stamp.tzinfo else stamp.date()
        else:
            source_date = date.fromisoformat(raw[:10])
        age = (today - source_date).days
        return "future date" if age < 0 else "stale" if age > 3 else "recent"
    except ValueError:
        return "unknown date"


def load_bars(root: Path, ticker: str, today: date) -> tuple[list, dict]:
    """Select the latest valid daily cache; never create a cache on a read."""
    candidates = []
    for path in (root / "data/cache/ohlcv").glob(f"{symbol(ticker)}_*_1d.csv"):
        rows = []
        try:
            with path.open() as handle:
                for row in csv.DictReader(handle):
                    stamp = str(row.get("Date") or row.get("Datetime") or row.get("") or "")[:10]
                    date.fromisoformat(stamp)
                    vals = {key.lower(): number(row.get(key)) for key in ("Open", "High", "Low", "Close", "Volume")}
                    if any(v is None for v in vals.values()):
                        continue
                    if not (0 < vals["low"] <= min(vals["open"], vals["close"]) <= max(vals["open"], vals["close"]) <= vals["high"] and vals["volume"] >= 0):
                        continue
                    if stamp <= today.isoformat():
                        rows.append({"date": stamp, **vals})
            rows = sorted({r["date"]: r for r in rows}.values(), key=lambda r: r["date"])
            if rows:
                candidates.append((rows[-1]["date"], len(rows), path, rows))
        except (OSError, ValueError):
            continue
    if not candidates:
        return [], {"status": "missing", "interval": "1d"}
    _, _, path, rows = max(candidates, key=lambda c: (c[0], c[1]))
    meta = read_object(path.with_suffix(".meta.json"))
    return rows, {"file": str(path.relative_to(root)), "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                  "provider": meta.get("source", "unspecified cache"), "as_of": rows[-1]["date"],
                  "fetched_at": meta.get("fetched_at"), "status": freshness(rows[-1]["date"], today),
                  "interval": "1d", "adjusted": meta.get("adjusted", "unknown")}


def technicals(bars: list) -> dict:
    if not bars:
        return {}
    last = bars[-1]
    prior = bars[max(0, len(bars)-21):-1]
    avg = sum(r["volume"] for r in prior) / len(prior) if len(prior) == 20 else None
    rvol = last["volume"] / avg if avg else None
    levels = bars[-61:-1]
    support = min((r["low"] for r in levels), default=None)
    resistance = max((r["high"] for r in levels), default=None)
    ma = {f"sma_{n}": sum(r["close"] for r in bars[-n:]) / n if len(bars) >= n else None for n in (20, 50, 200)}
    location = (last["close"] - last["low"]) / (last["high"] - last["low"]) if last["high"] > last["low"] else None
    return {"close": last["close"], "volume": last["volume"], "prior_20_average_volume": avg,
            "rvol": rvol, "close_location": location, "support": support, "resistance": resistance,
            "level_method": "Range low/high of up to 60 preceding daily bars; excludes latest bar",
            "above_prior_range": last["close"] > resistance if resistance else None,
            "volume_expansion": rvol >= 1.5 if rvol is not None else None, **ma,
            "limitations": "Daily bars only. RVOL uses 20 preceding bars, not intraday time-matched volume. Close location is not buying/selling pressure. No volume-at-price data."}


def research(ticker: str, root: Path = ROOT, today: date | None = None) -> dict:
    sym = symbol(ticker)
    today = today or market_today()
    folder = root / "data/research/companies" / sym
    sections = {}
    # A narrow artifact allowlist excludes private journals, prompts, and configuration.
    fields = {
        "fundamentals": ("business_description", "revenue_drivers", "key_strengths", "key_weaknesses", "valuation_notes", "key_unknowns"),
        "news": ("items",), "earnings_intel": ("earnings_date", "summary", "guidance_notes", "sources_used"),
        "patterns": ("patterns", "summary"),
        "risk_plan": ("risk_label", "risk_status", "entry_zone", "invalidation", "target", "estimated_rr", "block_reasons", "summary"),
        "options_research": ("summary", "status", "liquidity", "iv_rank", "expected_move", "warnings"),
        "confluence": ("summary", "score", "confluence_score", "grade", "missing_fields"),
        "ai_thesis": ("summary", "bullish_case", "bearish_case", "neutral_case", "missing_evidence", "evidence_gate_status", "model_used", "mode", "manual_review_checklist"),
    }
    for name, keys in fields.items():
        path = folder / f"{name}.json"
        raw = read_object(path)
        stamp = raw.get("updated_at") or raw.get("generated_at")
        sections[name] = {"data": {k: raw[k] for k in keys if k in raw}, "as_of": stamp,
                          "status": freshness(stamp, today) if raw else "missing",
                          "file": str(path.relative_to(root)), "verification": "Saved research; not independently verified"}
    financial_path = root / "data/cache/fundamentals" / f"{sym}_fundamentals_normalized.json"
    financial = read_object(financial_path)
    if financial.get("fields_present"):
        sections["financial_data"] = {
            "data": {"metrics": financial.get("normalized") or {},
                     "coverage": f"{financial.get('fields_present')}/{financial.get('fields_total')} fields",
                     "sources": list((financial.get("sources") or {}).keys()),
                     "agreement": financial.get("agreement") or {}},
            "as_of": financial.get("fetched_at"),
            "status": freshness(financial.get("fetched_at"), today),
            "file": str(financial_path.relative_to(root)),
            "verification": "Provider retrieval date; metrics can refer to earlier financial periods. Partial coverage is not a completed fundamental evaluation."}
    bars, source = load_bars(root, sym, today)
    metrics = technicals(bars)
    state = read_object(folder / "unified_state.json")
    evaluations = read_object(folder / "analyst_evaluations.json")
    board = read_object(folder / "board_record.json")
    reports = board.get("analyst_reports") or {}
    agents = []
    for key, name, role in [
        ("technical", "Technical analyst", "Trend, structure and participation"),
        ("macro", "Macro analyst", "Volatility, yields and market context"),
        ("holdings", "Holdings analyst", "ETF concentration and sector exposure"),
        ("catalyst", "Catalyst analyst", "News and upcoming events"),
        ("risk", "Risk analyst", "Invalidation and scenario asymmetry"),
        ("final_thesis", "Thesis synthesis", "Combine desk evidence and conflicts"),
    ]:
        report = dict(evaluations.get(key) or reports.get(key) or {})
        if key == "catalyst" and report.get("source_status") != "verified":
            report = {"status": "Unverified event calendar withheld", "missing_fields": ["Verified event calendar"]}
        if key == "final_thesis" and (evaluations.get("catalyst") or {}).get("source_status") != "verified":
            report.pop("narrative", None)
            if report:
                report["warning"] = "Historical synthesis includes unverified catalyst inputs; do not treat its score as a current signal."
        stamp = evaluations.get("generated_at") if evaluations.get(key) else board.get("updated_at")
        agents.append({"key": key, "name": name, "role": role, "report": report,
                       "as_of": stamp, "mode": "saved rules-based analysis",
                       "status": freshness(stamp, today) if report else "no saved report"})
    context = {k: number(v) for k, v in (state.get("macro") or {}).items() if k in ("vix", "tnx")}
    return {"ticker": sym, "bars": bars[-500:], "source": source, "technicals": metrics, "agents": agents,
            "sections": sections, "market_context": {"data": context, "as_of": state.get("generated_at"), "status": freshness(state.get("generated_at"), today)},
            "guidance": [
                {"step": "Check data", "status": source["status"], "detail": "Confirm the bar date and provider before reviewing a setup."},
                {"step": "Understand the company", "status": sections["fundamentals"]["status"], "detail": "Review the business, valuation, debt, and missing evidence. ETF holdings require a separate review."},
                {"step": "Review price and participation", "status": "available" if metrics else "missing", "detail": "Compare price with the prior range and moving averages; assess RVOL without inferring insider identity."},
                {"step": "Check catalysts", "status": sections["earnings_intel"]["status"], "detail": "Verify upcoming earnings and news at their original sources; a past earnings date is not the next release."},
                {"step": "Write and track a scenario", "status": "manual", "detail": "Record your thesis, entry assumption, invalidation, target and review date. Track the outcome separately from backtest results."},
            ]}


def market_board(root: Path = ROOT) -> dict:
    rows = []
    for ticker in ("QQQ", "SPY", "IWM", "AMD", "PLTR", "NVDA", "META", "TSLA", "COIN", "UNH"):
        bars, source = load_bars(root, ticker, market_today())
        values = technicals(bars)
        change = (bars[-1]["close"] / bars[-2]["close"] - 1)*100 if len(bars) > 1 else None
        rows.append({"ticker": ticker, "price": values.get("close"), "change_pct": change, "rvol": values.get("rvol"),
                     "trend": "above SMA50" if values.get("sma_50") and values["close"] >= values["sma_50"] else "below SMA50" if values.get("sma_50") else "unavailable",
                     "sparkline": [b["close"] for b in bars[-30:]], "as_of": source.get("as_of"), "status": source["status"]})
    pulse = read_object(root / "data/research/market_pulse/latest.json")
    return {"rows": rows, "pulse": {k: pulse[k] for k in ("generated_at", "market_mood", "summary", "regime", "overall_score", "risk_label") if k in pulse}}


class WorkspaceStore:
    """SQLite transactions avoid JSON read/modify/write races. One local operator."""
    def __init__(self, path: Path):
        self.path = path

    @contextmanager
    def connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path, timeout=10)
        try:
            with conn:
                conn.execute("CREATE TABLE IF NOT EXISTS documents (kind TEXT NOT NULL, id TEXT NOT NULL, body TEXT NOT NULL, PRIMARY KEY(kind,id))")
                yield conn
        finally:
            conn.close()

    def list(self, kind: str) -> list:
        with self.connect() as db:
            return [json.loads(r[0]) for r in db.execute("SELECT body FROM documents WHERE kind=? ORDER BY rowid DESC", (kind,))]

    def save(self, kind: str, body: dict, identity: str | None = None) -> dict:
        value = {**body, "id": identity or uuid.uuid4().hex, "updated_at": datetime.now(timezone.utc).isoformat()}
        with self.connect() as db:
            db.execute("INSERT INTO documents VALUES (?,?,?) ON CONFLICT(kind,id) DO UPDATE SET body=excluded.body", (kind, value["id"], json.dumps(value, allow_nan=False)))
        return value

    def remove(self, kind: str, identity: str):
        with self.connect() as db:
            db.execute("DELETE FROM documents WHERE kind=? AND id=?", (kind, identity))
