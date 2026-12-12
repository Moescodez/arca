"""CHART-WATCHER1 — chart event detection and persistence."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from configs.chart_watcher import EVENT_TYPES


def _event_id(ticker: str, timeframe: str, event_type: str, price: float, ts: str) -> str:
    raw = f"{ticker}|{timeframe}|{event_type}|{price}|{ts}"
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def _mk_event(
    *,
    ticker: str,
    timeframe: str,
    event_type: str,
    direction: str,
    price: float,
    evidence: str,
    confidence: float,
    manual_review_required: bool = True,
) -> Dict[str, Any]:
    ts = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    return {
        "event_id": _event_id(ticker, timeframe, event_type, price, ts),
        "ticker": ticker.upper(),
        "timeframe": timeframe,
        "event_type": event_type,
        "direction": direction,
        "price": round(price, 4),
        "timestamp": ts,
        "evidence": evidence,
        "confidence": round(confidence, 2),
        "source": "local_chart_watcher",
        "manual_review_required": manual_review_required,
        "used_for_promotion": False,
        "research_only": True,
    }


def detect_chart_events(
    indicators: Dict[str, Any],
    patterns: List[Dict[str, Any]],
    *,
    prior_indicators: Optional[Dict[str, Any]] = None,
    risk_plan: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """Derive chart events from indicator snapshot, patterns, and optional prior state."""
    if indicators.get("status") != "ok":
        return []

    sym = indicators["ticker"]
    tf = indicators["timeframe"]
    price = float(indicators.get("price") or 0)
    events: List[Dict[str, Any]] = []

    ma = indicators.get("moving_averages") or {}
    mom = indicators.get("momentum") or {}
    vol = indicators.get("volume") or {}
    vwap = indicators.get("vwap") or {}

    if vwap.get("available"):
        vwap_kind = str(vwap.get("measurement_type") or "bar_vwap_proxy")
        if vwap.get("price_above_vwap"):
            events.append(
                _mk_event(
                    ticker=sym,
                    timeframe=tf,
                    event_type="price_reclaimed_vwap",
                    direction="bullish",
                    price=price,
                    evidence=(
                        f"Price {price} above {vwap_kind} {vwap.get('value')} "
                        "(aggregate-bar proxy; not trade-level order flow)"
                    ),
                    confidence=0.6,
                )
            )
        else:
            events.append(
                _mk_event(
                    ticker=sym,
                    timeframe=tf,
                    event_type="price_lost_vwap",
                    direction="bearish",
                    price=price,
                    evidence=(
                        f"Price {price} below {vwap_kind} {vwap.get('value')} "
                        "(aggregate-bar proxy; not trade-level order flow)"
                    ),
                    confidence=0.6,
                )
            )

    for key, etype, direction in (
        ("price_above_ema20", "price_crossed_ema20", "bullish"),
        ("price_above_ema50", "price_crossed_ema50", "bullish"),
    ):
        cur = ma.get(key)
        prev = None
        if prior_indicators:
            prev = (prior_indicators.get("moving_averages") or {}).get(key)
        if cur is True and prev is False:
            events.append(
                _mk_event(
                    ticker=sym,
                    timeframe=tf,
                    event_type=etype,
                    direction=direction,
                    price=price,
                    evidence=f"Price crossed above {key.replace('price_above_', '').upper()}",
                    confidence=0.62,
                )
            )

    rsi = mom.get("rsi_14")
    if rsi is not None:
        if rsi >= 50 and (prior_indicators or {}).get("momentum", {}).get("rsi_14", 0) < 50:
            events.append(
                _mk_event(
                    ticker=sym,
                    timeframe=tf,
                    event_type="rsi_reclaimed_50",
                    direction="bullish",
                    price=price,
                    evidence=f"RSI reclaimed 50 ({rsi})",
                    confidence=0.55,
                )
            )
        elif rsi < 50 and (prior_indicators or {}).get("momentum", {}).get("rsi_14", 100) >= 50:
            events.append(
                _mk_event(
                    ticker=sym,
                    timeframe=tf,
                    event_type="rsi_lost_50",
                    direction="bearish",
                    price=price,
                    evidence=f"RSI lost 50 ({rsi})",
                    confidence=0.55,
                )
            )

    if vol.get("volume_spike"):
        events.append(
            _mk_event(
                ticker=sym,
                timeframe=tf,
                event_type="volume_spike",
                direction="neutral",
                price=price,
                evidence=f"Relative volume {vol.get('relative_volume')}x average",
                confidence=0.58,
            )
        )

    for zone in indicators.get("zones") or []:
        zprice = float(zone.get("price") or 0)
        if not zprice:
            continue
        dist_pct = abs(price - zprice) / price * 100
        ztype = zone.get("type", "")
        if dist_pct <= 0.5:
            if "resistance" in ztype:
                events.append(
                    _mk_event(
                        ticker=sym,
                        timeframe=tf,
                        event_type="resistance_break_attempt",
                        direction="bullish",
                        price=price,
                        evidence=f"Price near resistance {zprice}",
                        confidence=0.5,
                    )
                )
            elif "support" in ztype:
                events.append(
                    _mk_event(
                        ticker=sym,
                        timeframe=tf,
                        event_type="support_test",
                        direction="neutral",
                        price=price,
                        evidence=f"Price testing support {zprice}",
                        confidence=0.5,
                    )
                )

    trend = (indicators.get("trend") or {}).get("label")
    prior_trend = (prior_indicators or {}).get("trend", {}).get("label")
    if trend == "bullish_aligned" and prior_trend not in ("bullish_aligned", "bullish_mixed"):
        events.append(
            _mk_event(
                ticker=sym,
                timeframe=tf,
                event_type="trend_shift_bullish",
                direction="bullish",
                price=price,
                evidence="Trend shifted to bullish alignment",
                confidence=0.54,
            )
        )
    elif trend == "bearish_aligned" and prior_trend not in ("bearish_aligned", "bearish_mixed"):
        events.append(
            _mk_event(
                ticker=sym,
                timeframe=tf,
                event_type="trend_shift_bearish",
                direction="bearish",
                price=price,
                evidence="Trend shifted to bearish alignment",
                confidence=0.54,
            )
        )

    for pat in patterns:
        et = pat.get("pattern_name", "pattern_candidate")
        if et not in EVENT_TYPES:
            et = "falling_wedge_candidate" if "wedge" in et else et
        events.append(
            _mk_event(
                ticker=sym,
                timeframe=tf,
                event_type=et,
                direction=pat.get("direction", "neutral"),
                price=price,
                evidence=pat.get("evidence", pat.get("pattern_name", "")),
                confidence=float(pat.get("confidence") or 0.5),
            )
        )

    if risk_plan:
        tgt = risk_plan.get("target_price")
        inv = risk_plan.get("invalidation_price") or risk_plan.get("invalidation_level")
        if tgt:
            try:
                if abs(price - float(tgt)) / price <= 0.02:
                    events.append(
                        _mk_event(
                            ticker=sym,
                            timeframe=tf,
                            event_type="target_zone_near",
                            direction="neutral",
                            price=price,
                            evidence=f"Price within 2% of research target {tgt}",
                            confidence=0.55,
                        )
                    )
            except (TypeError, ValueError):
                pass
        if inv:
            try:
                if abs(price - float(inv)) / price <= 0.02:
                    events.append(
                        _mk_event(
                            ticker=sym,
                            timeframe=tf,
                            event_type="invalidation_zone_near",
                            direction="neutral",
                            price=price,
                            evidence=f"Price within 2% of invalidation {inv}",
                            confidence=0.55,
                        )
                    )
            except (TypeError, ValueError):
                pass

    return events


def events_path(ticker: str) -> Path:
    # Resolve at call time so tests and isolated runtimes can safely redirect
    # event storage without a stale module-level path binding.
    from configs import chart_watcher

    d = chart_watcher.CHART_EVENTS_DIR / ticker.upper()
    d.mkdir(parents=True, exist_ok=True)
    return d / "events.jsonl"


def append_chart_events(ticker: str, events: List[Dict[str, Any]]) -> int:
    if not events:
        return 0
    normalized_ticker = ticker.upper().strip()
    path = events_path(normalized_ticker)
    existing_ids = set()
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                existing_ids.add(json.loads(line).get("event_id"))
            except Exception:
                continue
    written = 0
    with path.open("a", encoding="utf-8") as fh:
        for ev in events:
            record = dict(ev)
            if str(record.get("ticker") or "").upper() != normalized_ticker:
                record["ticker"] = normalized_ticker
                record["event_id"] = _event_id(
                    normalized_ticker,
                    str(record.get("timeframe") or "unknown"),
                    str(record.get("event_type") or "unknown"),
                    float(record.get("price") or 0),
                    str(record.get("timestamp") or ""),
                )
            if record.get("event_id") in existing_ids:
                continue
            fh.write(json.dumps(record, default=str) + "\n")
            written += 1
    return written


def load_chart_events(ticker: str, *, limit: int = 50) -> List[Dict[str, Any]]:
    path = events_path(ticker)
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rows.append(json.loads(line))
        except Exception:
            continue
    return list(reversed(rows[-limit:]))
