"""Build a private, offline pilot demonstration from allowlisted research fields.

This module never fetches data, publishes reports, or infers commercial rights.
Run: python -m src.research.pilot_brief --as-of 2026-10-06 --output recovery/pilot/sample-20261006
"""

from __future__ import annotations

import argparse
from datetime import date, datetime, timezone
import hashlib
from html import escape
import json
import math
from pathlib import Path
import re
from typing import Any


METHOD_VERSION = "pilot-brief-v1"


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _mapping(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _read(root: Path, ticker: str, name: str) -> tuple[dict, dict]:
    path = root / "data" / "research" / "companies" / ticker / name
    evidence = {"path": str(path.relative_to(root)), "status": "missing"}
    if not path.is_file():
        return {}, evidence
    raw = path.read_bytes()
    evidence["sha256"] = hashlib.sha256(raw).hexdigest()
    try:
        result = json.loads(raw)
        if not isinstance(result, dict):
            raise ValueError("Expected object")
    except (ValueError, UnicodeDecodeError):
        evidence["status"] = "invalid_json_object"
        return {}, evidence
    evidence["status"] = "loaded_not_independently_verified"
    return result, evidence


def _levels(values: Any, close: float | None, kind: str) -> list[float]:
    if close is None or not isinstance(values, list):
        return []
    numbers = [_number(v) for v in values]
    return sorted({n for n in numbers if n is not None and n > 0 and
                   (n <= close if kind == "support" else n >= close)})


def build_packet(root: Path, tickers: list[str], as_of: date) -> dict:
    rows = []
    for raw_ticker in tickers:
        ticker = raw_ticker.strip().upper()
        if not re.fullmatch(r"[A-Z][A-Z0-9.-]{0,9}", ticker):
            raise ValueError(f"Invalid ticker: {raw_ticker!r}")
        state, evidence = _read(root, ticker, "unified_state.json")
        market = _mapping(state.get("market_data"))
        sr = _mapping(state.get("support_resistance"))
        close = _number(market.get("last_close"))
        bar_date = market.get("last_bar_date")
        rvol = _number(market.get("rvol"))
        supports, resistances = sr.get("supports"), sr.get("resistances")
        generated_at = state.get("generated_at")
        blockers = []
        if not market:
            technicals, evidence = _read(root, ticker, "technicals.json")
            daily = _mapping(_mapping(technicals.get("timeframes")).get("1D"))
            close = _number(daily.get("price"))
            bar_date = daily.get("bar_date")
            rvol = _number(_mapping(daily.get("volume")).get("relative_volume"))
            generated_at = daily.get("generated_at")
            zones = daily.get("zones") if isinstance(daily.get("zones"), list) else []
            supports = [z.get("price") for z in zones if isinstance(z, dict) and z.get("type") == "support"]
            resistances = [z.get("price") for z in zones if isinstance(z, dict) and z.get("type") == "resistance"]
            blockers.append("Canonical unified state unavailable; showing the separate cached daily technical snapshot.")
        if close is None or close <= 0:
            close = None
            blockers.append("Valid positive close is missing.")
        if rvol is not None and rvol < 0:
            rvol = None
        try:
            cutoff = date.fromisoformat(str(bar_date)[:10])
            age = (as_of - cutoff).days
            if age < 0:
                freshness = "FUTURE_DATE"
                blockers.append("Bar is later than the requested review date.")
            elif age > 3:
                freshness = "STALE"
                blockers.append(f"Snapshot is {age} calendar days old.")
            else:
                freshness = "RECENT_CACHE_UNVERIFIED"
        except ValueError:
            age, cutoff, freshness = None, None, "UNKNOWN_CUTOFF"
            blockers.append("Cannot establish the market-data cutoff.")
        blockers.extend([
            "Underlying provider provenance, adjustment basis, and redistribution rights require review.",
            "Catalysts and earnings dates withheld: no verified calendar in this publication path.",
            "Fundamental conclusions and AI narrative withheld pending source-level editorial verification.",
        ])
        rows.append({
            "ticker": ticker, "freshness": freshness,
            "market_cutoff": cutoff.isoformat() if cutoff else None,
            "age_calendar_days": age,
            "artifact_generated_at": str(generated_at) if generated_at else None,
            "cached_close": close, "cached_rvol": rvol,
            "cached_supports_below_close": _levels(supports, close, "support"),
            "cached_resistances_above_close": _levels(resistances, close, "resistance"),
            "evidence": evidence, "blockers": blockers,
        })
    return {
        "report_id": f"TIQ-INTERNAL-{as_of.isoformat()}",
        "method_version": METHOD_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "review_date": as_of.isoformat(),
        "publication_status": "BLOCKED_INTERNAL_DEMONSTRATION",
        "publication_blockers": [
            "Commercial data rights are not confirmed.",
            "Florida/US legal classification review is pending.",
            "Source verification and human editorial approval are pending.",
            "This generator cannot authorize publication, even when cached data are recent.",
        ],
        "freshness_policy": "Older than 3 calendar days is stale; this is an internal conservative check, not an exchange-session freshness guarantee.",
        "coverage": rows,
    }


def render_html(packet: dict) -> str:
    def text(value: Any) -> str:
        return escape(str(value))

    cards = []
    for row in packet["coverage"]:
        close = "Unavailable" if row["cached_close"] is None else f"${row['cached_close']:,.2f}"
        rvol = "Unavailable" if row["cached_rvol"] is None else f"{row['cached_rvol']:.2f}×"
        level = lambda values: ", ".join(f"${v:,.2f}" for v in values) or "No valid cached levels"
        bullets = "".join(f"<li>{text(b)}</li>" for b in row["blockers"])
        cards.append(f'''<section><h2>{text(row['ticker'])} <small>{text(row['freshness'])}</small></h2>
<p>Market cutoff: <strong>{text(row['market_cutoff'] or 'Unknown')}</strong> · Cache written: {text(row['artifact_generated_at'] or 'Unknown')}</p>
<dl><dt>Historical cached close</dt><dd>{close}</dd><dt>Historical cached RVOL</dt><dd>{rvol}</dd><dt>Cached supports below close</dt><dd>{level(row['cached_supports_below_close'])}</dd><dt>Cached resistances above close</dt><dd>{level(row['cached_resistances_above_close'])}</dd></dl>
<h3>What prevents publication</h3><ul>{bullets}</ul><p class="source">Evidence: {text(row['evidence']['path'])}<br>SHA-256: {text(row['evidence'].get('sha256', 'No file'))}</p></section>''')
    blockers = "".join(f"<li>{text(b)}</li>" for b in packet["publication_blockers"])
    return f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>ThesisIQ — private pilot demonstration</title>
<style>body{{font:16px/1.6 system-ui,sans-serif;max-width:940px;margin:40px auto;padding:0 24px;color:#1c2923;background:#fafbf8}}h1{{font-size:30px}}h2{{font-size:24px}}h3{{font-size:17px}}small{{font-size:12px;display:inline-block;background:#e8ece7;padding:5px 9px;margin-left:12px}}.notice{{padding:20px;border:2px solid #785600;background:#fff8df}}section{{border-top:1px solid #bdc9bf;padding:24px 0}}dl{{display:grid;grid-template-columns:1fr 2fr;gap:8px}}dt{{font-weight:600}}dd{{margin:0}}.source{{font-size:12px;overflow-wrap:anywhere}}li{{margin:8px 0}}@media(max-width:600px){{dl{{display:block}}dd{{margin-bottom:14px}}}}@media print{{section{{break-inside:avoid}}}}</style></head><body>
<p>THESISIQ / SWING RESEARCH BRIEF / PRIVATE DEMONSTRATION</p><h1>Evidence before conviction.</h1>
<div class="notice"><strong>NOT FOR DISTRIBUTION — HISTORICAL CACHE DEMONSTRATION</strong><p>These values illustrate existing artifacts. They have not been checked against market sources and must not be used as a current trading brief.</p><ul>{blockers}</ul></div>
<p>Report: {text(packet['report_id'])} · Review date: {text(packet['review_date'])} · Method: {text(packet['method_version'])}</p>
<p>The proposed service combines a weekly research plan, a scheduled update, and a review of prior scenarios. This sample demonstrates the evidence gate; it intentionally withholds unsupported research conclusions.</p>
{''.join(cards)}<section><h2>Before this can become a weekly issue</h2><p>Refresh through approved data sources, verify price adjustment and event dates, attach fundamental evidence, document scenario methodology, and obtain editorial approval. A cached grade or an AI summary is not source verification.</p><p>{text(packet['freshness_policy'])}</p></section></body></html>'''


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--tickers", nargs="+", default=["QQQ", "PLTR", "AMD"])
    parser.add_argument("--as-of", type=date.fromisoformat, default=date.today())
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    packet = build_packet(args.root, args.tickers, args.as_of)
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output / "evidence.json").write_text(json.dumps(packet, indent=2, allow_nan=False), encoding="utf-8")
    (args.output / "brief.html").write_text(render_html(packet), encoding="utf-8")
    print(f"✅ Private demonstration created: {args.output / 'brief.html'}")
    print("⚠️ Publication blocked. No providers contacted and no existing research artifacts changed.")


if __name__ == "__main__":
    main()
