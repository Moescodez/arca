"""Desk setup evaluator: the owner's discretionary checklist, answered from manual observations (configs/desk_checklist_v1.json).

Output per item: ANSWERED / MISSING / STALE, the reading (bullish, bearish, neutral or information) and whether it is
ALIGNED with or AGAINST the planned exposure. The summary counts aligned and against items and lists hard blocks.
It is a discipline aid, not a signal: nothing here is validated, the counts are not probabilities, and there is no
"go" verdict, only BLOCKED, INCOMPLETE or CHECKLIST_COMPLETE. Observations must be MANUAL_OBSERVATION with a time;
they are evaluated in memory and not stored here.
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "configs/desk_checklist_v1.json"
ET = ZoneInfo("America/New_York")
NUMERIC = {"qqq_last", "qqq_prior_high", "qqq_prior_low", "qqq_vwap", "qqq_or_high", "qqq_or_low", "qqq_rvol"}
CHOICES = {"trend": {"uptrend", "downtrend", "range"}, "event_within_block": {"yes", "no"}}
# Sources the checklist may evaluate. Only MANUAL_OBSERVATION can be stored (journal.observe enforces that); WEBULL_OPENAPI
# values are evaluated in memory, display only. TradingView MCP values are never accepted.
EVALUABLE_SOURCES = {"MANUAL_OBSERVATION", "WEBULL_OPENAPI"}


def load_config(path: Path = CONFIG) -> Dict[str, Any]:
    return json.loads(Path(path).read_text())


def exposure(underlying: str, structure: str, config: Optional[Dict[str, Any]] = None) -> Optional[str]:
    """Nasdaq direction of a position: TQQQ call / SQQQ put are bullish; TQQQ put / SQQQ call are bearish."""
    return (config or load_config())["exposure"].get(f"{underlying} {structure}")


def _hm(text: str) -> int:
    h, m = text.split(":")
    return int(h) * 60 + int(m)


def _clean(observations: Dict[str, Any], now: datetime, max_age: float) -> Dict[str, Dict[str, Any]]:
    """Validate each observation: MANUAL_OBSERVATION source, timed, typed, and not stale."""
    out = {}
    for key, obs in (observations or {}).items():
        rec = {"status": "INVALID"}
        if not isinstance(obs, dict) or obs.get("source") not in EVALUABLE_SOURCES:
            rec["reason"] = "source must be MANUAL_OBSERVATION or WEBULL_OPENAPI"
        else:
            try:
                seen = datetime.fromisoformat(str(obs.get("observed_at")).replace("Z", "+00:00"))
                if seen.tzinfo is None:
                    raise ValueError
            except ValueError:
                rec["reason"] = "observed_at must be an ISO time with a UTC offset"
            else:
                value = obs.get("value")
                age = (now - seen).total_seconds() / 60
                if key in NUMERIC and not (isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value > 0):
                    rec["reason"] = "value must be a positive number"
                elif key in CHOICES and value not in CHOICES[key]:
                    rec["reason"] = f"value must be one of {sorted(CHOICES[key])}"
                elif key not in NUMERIC and key not in CHOICES:
                    rec["reason"] = "unknown observation"
                elif age < -1:
                    rec["reason"] = "observed_at is in the future"
                else:
                    rec = {"status": "STALE" if age > max_age else "FRESH", "value": value, "age_minutes": round(max(age, 0), 1)}
        out[key] = rec
    return out


def _reading(item: str, v: Dict[str, Any], cfg: Dict[str, Any]) -> str:
    last = v.get("qqq_last")
    if item == "PRIOR_DAY":
        return "bullish" if last > v["qqq_prior_high"] else "bearish" if last < v["qqq_prior_low"] else "neutral"
    if item == "VWAP":
        return "bullish" if last > v["qqq_vwap"] else "bearish" if last < v["qqq_vwap"] else "neutral"
    if item == "OPENING_RANGE":
        return "bullish" if last > v["qqq_or_high"] else "bearish" if last < v["qqq_or_low"] else "neutral"
    if item == "TREND":
        return {"uptrend": "bullish", "downtrend": "bearish", "range": "neutral"}[v["trend"]]
    if item == "RVOL":
        bands = cfg["rvol_bands"]
        return "light" if v["qqq_rvol"] < bands["light_below"] else "elevated" if v["qqq_rvol"] >= bands["elevated_from"] else "normal"
    if item == "EVENT_RISK":
        return "event soon" if v["event_within_block"] == "yes" else "no event"
    raise ValueError(item)


def evaluate(*, underlying: str, structure: str, observations: Dict[str, Any], now: Optional[datetime] = None,
             risk_result: Optional[Dict[str, Any]] = None, quote_result: Optional[Dict[str, Any]] = None,
             daily_result: Optional[Dict[str, Any]] = None, config: Optional[Dict[str, Any]] = None,
             sec_result: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    cfg = config or load_config()
    now = now or datetime.now(timezone.utc)
    side = exposure(underlying, structure, cfg)
    local = now.astimezone(ET)
    minute = local.hour * 60 + local.minute
    start, end = (_hm(t) for t in cfg["desk_window_et"])
    obs = _clean(observations, now, cfg["max_observation_age_minutes"])
    fresh = {k: r["value"] for k, r in obs.items() if r["status"] == "FRESH"}
    blocks, items = [], []
    if side is None:
        blocks.append(f"unsupported position {underlying} {structure}")
    if local.weekday() >= 5 or not start <= minute <= end:
        blocks.append(f"outside the desk window {cfg['desk_window_et'][0]}-{cfg['desk_window_et'][1]} ET on weekdays")
    for item in cfg["items"]:
        row = {"id": item["id"], "required": item["required"]}
        statuses = [obs.get(k, {}).get("status", "MISSING") for k in item["needs"]]
        if item["id"] == "OPENING_RANGE" and minute < _hm("09:30") + cfg["opening_range_minutes"]:
            row["status"] = "NOT_YET_FORMED"
        elif all(s == "FRESH" for s in statuses):
            row["status"] = "ANSWERED"
            row["reading"] = _reading(item["id"], fresh, cfg)
            if item["directional"] and side:
                row["alignment"] = "NEUTRAL" if row["reading"] == "neutral" else ("ALIGNED" if row["reading"] == side else "AGAINST")
        else:
            row["status"] = "STALE" if "STALE" in statuses else "INVALID" if "INVALID" in statuses else "MISSING"
            row["needs"] = [k for k, s in zip(item["needs"], statuses) if s != "FRESH"]
        items.append(row)
    event = next((r for r in items if r["id"] == "EVENT_RISK"), None)
    if event and event.get("reading") == "event soon":
        blocks.append(f"scheduled high-impact event within {cfg['event_block_minutes']} minutes")
    if risk_result is not None and risk_result.get("verdict") != "WITHIN_BUDGET":
        blocks.append(f"risk check {risk_result.get('verdict')}: {risk_result.get('reason', '')}".strip())
    if daily_result is not None and daily_result.get("verdict") == "STOP_FOR_THE_DAY":
        blocks.append("daily cap reached: " + "; ".join(daily_result.get("notes", [])))
    if quote_result is not None and quote_result.get("status") == "REJECTED":
        blocks.append("option quote rejected: " + "; ".join(quote_result.get("reasons", [])))
    # SEC 8-K context (src/desk/sec_events.py): high-impact filings are WARNINGS, never blocks and never signals.
    warnings = list((sec_result or {}).get("warnings") or [])
    if sec_result is not None and sec_result.get("status") not in ("OK", "PARTIAL"):
        warnings.append(f"SEC filings not checked: {sec_result.get('status')}")
    required = [r for r in items if r["required"]]
    answered = [r for r in required if r["status"] == "ANSWERED"]
    verdict = "BLOCKED" if blocks else ("CHECKLIST_COMPLETE" if len(answered) == len(required) else "INCOMPLETE")
    return {"verdict": verdict, "exposure": side, "now_et": local.isoformat(timespec="minutes"), "blocks": blocks,
            "warnings": warnings, "items": items,
            "summary": {"required_answered": len(answered), "required_total": len(required),
                        "aligned": sum(r.get("alignment") == "ALIGNED" for r in items),
                        "against": sum(r.get("alignment") == "AGAINST" for r in items),
                        "neutral": sum(r.get("alignment") == "NEUTRAL" for r in items)},
            "observations": obs, "label": cfg["label"]}
