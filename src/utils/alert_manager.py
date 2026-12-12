"""High-conviction research alerts — Discord, Telegram (optional, research-only language).

Every decision the alert hook makes is appended to a permanent log (data/alerts/research_signals.jsonl), whether a
signal was sent, skipped by the 4-hour dedupe, below threshold, or failed to deliver. So silence is explainable and
past signals can be scored. The log never contains a webhook URL or token.

Set THESISIQ_ALERTS_DRY_RUN=1 to build and log a signal without posting it anywhere.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import requests

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[2]
ALERT_DIR = ROOT / "data" / "alerts"
DEDUPE_HOURS = 4
_DEFAULT_DEDUPE_PATH = ALERT_DIR / "high_conviction_dedupe.json"
_DEDUPE_PATH = _DEFAULT_DEDUPE_PATH
SIGNAL_LOG_PATH = ALERT_DIR / "research_signals.jsonl"
ACCURACY_PATH = ROOT / "data" / "journal" / "validation_accuracy.json"
DRY_RUN_ENV = "THESISIQ_ALERTS_DRY_RUN"
_dedupe_memory: Dict[str, str] = {}


def _ensure_env() -> None:
    """Load the repository .env (without overriding the real environment), so a scheduled run that never imported
    the settings module still sees DISCORD_WEBHOOK_URL. Before this, alerts were skipped silently in that case."""
    try:
        import src.config.settings  # noqa: F401 - importing loads .env with override=False
    except Exception as exc:  # pragma: no cover - settings import is best effort
        logger.debug("settings import for .env failed: %s", exc)


def dry_run() -> bool:
    return os.getenv(DRY_RUN_ENV, "").strip().lower() in ("1", "true", "yes")


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _load_dedupe() -> Dict[str, str]:
    global _dedupe_memory
    if _dedupe_memory:
        return _dedupe_memory
    if _DEDUPE_PATH.is_file():
        try:
            data = json.loads(_DEDUPE_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                _dedupe_memory = {str(k).upper(): str(v) for k, v in data.items()}
        except (json.JSONDecodeError, OSError) as exc:
            logger.warning("Alert dedupe load failed: %s", exc)
    return _dedupe_memory


def _save_dedupe(cache: Dict[str, str]) -> None:
    global _dedupe_memory
    _dedupe_memory = cache
    try:
        _DEDUPE_PATH.parent.mkdir(parents=True, exist_ok=True)
        _DEDUPE_PATH.write_text(json.dumps(cache, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    except OSError as exc:
        logger.warning("Alert dedupe save failed: %s", exc)


def _parse_ts(raw: str) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def should_send_alert(ticker: str, *, dedupe_hours: int = DEDUPE_HOURS) -> bool:
    """Return False if the same ticker was alerted within dedupe_hours."""
    sym = str(ticker or "").strip().upper()
    if not sym:
        return False

    cache = _load_dedupe()
    last_raw = cache.get(sym)
    if not last_raw:
        return True

    last_ts = _parse_ts(last_raw)
    if last_ts is None:
        return True

    if last_ts.tzinfo is None:
        last_ts = last_ts.replace(tzinfo=timezone.utc)

    return datetime.now(timezone.utc) - last_ts >= timedelta(hours=dedupe_hours)


def _record_alert(ticker: str) -> None:
    sym = str(ticker or "").strip().upper()
    cache = _load_dedupe()
    cache[sym] = _now()
    _save_dedupe(cache)


# ---------------------------------------------------------------- permanent signal log

def record_signal_decision(entry: Dict[str, Any]) -> None:
    """Append one decision to the permanent signal log. Never raises; never stores credentials."""
    row = {"logged_at": _now(), "research_only": True, **{k: v for k, v in entry.items() if "webhook" not in k and "token" not in k}}
    try:
        SIGNAL_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with SIGNAL_LOG_PATH.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, default=str, sort_keys=True) + "\n")
    except OSError as exc:
        logger.warning("Signal log append failed: %s", exc)


def _signal_annotations_path():
    return SIGNAL_LOG_PATH.with_name("research_signals_annotations.jsonl")


def load_signal_log(limit: Optional[int] = None) -> list:
    """Rows of the signal log. A row named in research_signals_annotations.jsonl (matched by the sha256 of its exact
    line) gets an "annotation" field, e.g. test pollution; the log file itself is never rewritten."""
    if not SIGNAL_LOG_PATH.is_file():
        return []
    import hashlib

    notes = {}
    ann_path = _signal_annotations_path()
    if ann_path.is_file():
        for line in ann_path.read_text(encoding="utf-8").splitlines():
            try:
                a = json.loads(line)
                notes[a["line_sha256"]] = {k: a.get(k) for k in ("classification", "not_a_research_decision", "annotated_at")}
            except (json.JSONDecodeError, KeyError):
                continue
    rows = []
    for raw in SIGNAL_LOG_PATH.read_bytes().split(b"\n"):
        if not raw.strip():
            continue
        try:
            row = json.loads(raw)
        except json.JSONDecodeError:
            continue
        note = notes.get(hashlib.sha256(raw).hexdigest())
        if note:
            row["annotation"] = note
        rows.append(row)
    return rows[-limit:] if limit else rows


# ---------------------------------------------------------------- track record

def track_record_line(ticker: str = "") -> str:
    """One honest line from the latest scored forecasts (src/learning/validation_outcomes.py)."""
    try:
        summary = json.loads(ACCURACY_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return "Track record: forecasts not scored yet."
    overall = summary.get("overall") or {}
    legacy = (summary.get("legacy_v1") or {}).get("overall") or {}
    if not overall.get("n") and not legacy.get("n"):
        return "Track record: no forecast has a completed week yet."
    if overall.get("n"):
        line = (f"Track record (range coverage, not direction): the weekly range contained the move "
                f"{overall['hit_rate']:.0%} of {overall['n']} scored weeks, against "
                f"{overall.get('zero_centred_rate', 0):.0%} for a same-width range centred on zero; "
                f"implied direction right {overall.get('tilt_direction_rate') or 0:.0%} (50% is a coin flip)")
        per = (summary.get("per_ticker") or {}).get(str(ticker).upper())
        if per and per.get("n"):
            line += f"; {str(ticker).upper()} {per['hit_rate']:.0%} of {per['n']}"
        return line + f" (scored through {summary.get('scored_through') or '—'})."
    line = (f"Track record: no forecast under the corrected method has a completed week yet. Earlier ranges contained "
            f"the move {legacy['hit_rate']:.0%} of {legacy['n']} weeks, against {legacy.get('zero_centred_rate', 0):.0%} "
            f"for a same-width range centred on zero; not a valid test (reference price not logged)")
    return line + f" (scored through {(summary.get('legacy_v1') or {}).get('scored_through') or '—'})."


# ---------------------------------------------------------------- delivery

def _format_message(
    ticker: str,
    score: float,
    narrative: str,
    volume_status: str,
    *,
    overall_bias: str = "",
    extra: Optional[Dict[str, Any]] = None,
    price: Optional[float] = None,
) -> str:
    sym = str(ticker or "").strip().upper()
    bias_line = f"Structural bias: {overall_bias}\n" if overall_bias else ""
    vol_line = f"Volume confirmation: {volume_status}\n" if volume_status else ""
    price_line = f"Last close: {price:,.2f}\n" if price else ""
    body = (
        f"ThesisIQ — High-conviction research signal\n"
        f"Ticker: {sym}\n"
        f"Tracking score: {score}/10\n"
        f"{bias_line}"
        f"{vol_line}"
        f"{price_line}"
        f"\n{narrative.strip()}\n\n"
        f"{track_record_line(sym)}\n"
        f"Research-only monitoring — not a trade instruction."
    )
    if extra:
        detail = extra.get("murphy_summary") or extra.get("volatility_regime")
        if detail:
            body += f"\nContext: {detail}"
    return body


def post_discord_embed(embed: Dict[str, Any], content: Optional[str] = None) -> Tuple[bool, Optional[int]]:
    """POST one embed to DISCORD_WEBHOOK_URL. Returns (ok, http_status). Errors never include the URL."""
    _ensure_env()
    webhook_url = os.getenv("DISCORD_WEBHOOK_URL", "").strip()
    if not webhook_url:
        return False, None
    try:
        resp = requests.post(webhook_url, json={"content": content, "embeds": [embed]}, timeout=10)
        resp.raise_for_status()
        return True, resp.status_code
    except requests.HTTPError as exc:
        status = exc.response.status_code if exc.response is not None else None
        logger.error("Discord post failed with HTTP %s", status)
        return False, status
    except Exception as exc:
        logger.error("Discord post failed: %s", type(exc).__name__)
        return False, None


def _send_discord(content: str, *, ticker: str, score: float) -> bool:
    embed = {
        "title": f"ThesisIQ Research Signal — {ticker.upper()}",
        "description": content[:4000],
        "color": 3447003,
        "fields": [
            {"name": "Tracking score", "value": f"{score}/10", "inline": True},
            {"name": "Type", "value": "High-conviction research", "inline": True},
        ],
        "footer": {"text": "ThesisIQ · research-only · no execution"},
    }
    ok, _ = post_discord_embed(embed)
    return ok


def _send_telegram(content: str) -> bool:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        return False

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    try:
        resp = requests.post(
            url,
            json={"chat_id": chat_id, "text": content[:4000], "disable_web_page_preview": True},
            timeout=10,
        )
        resp.raise_for_status()
        return True
    except Exception as exc:
        logger.error("Telegram high-conviction alert failed: %s", type(exc).__name__)
        return False


def send_high_conviction_alert(
    ticker: str,
    score: float,
    narrative: str,
    volume_status: str,
    *,
    overall_bias: str = "",
    extra: Optional[Dict[str, Any]] = None,
    force: bool = False,
    price: Optional[float] = None,
) -> Dict[str, Any]:
    """
    Dispatch a formatted high-conviction research alert.

    Skips send when providers are missing or ticker was alerted within 4 hours.
    Never raises — returns status dict for logging/tests. Every outcome is appended to the signal log.
    """
    _ensure_env()
    sym = str(ticker or "").strip().upper()
    result: Dict[str, Any] = {
        "ticker": sym,
        "score": score,
        "sent": False,
        "skipped_reason": None,
        "channels": {"discord": False, "telegram": False},
    }
    log = {"ticker": sym, "score": score, "overall_bias": overall_bias or None, "volume_status": volume_status or None,
           "price_at_signal": price}

    if not force and not should_send_alert(sym):
        result["skipped_reason"] = "dedupe"
        logger.info("High-conviction alert skipped for %s (dedupe window)", sym)
        record_signal_decision({**log, "decision": "dedupe"})
        return result

    has_discord = bool(os.getenv("DISCORD_WEBHOOK_URL", "").strip())
    has_telegram = bool(os.getenv("TELEGRAM_BOT_TOKEN", "").strip()) and bool(
        os.getenv("TELEGRAM_CHAT_ID", "").strip()
    )
    if not has_discord and not has_telegram:
        result["skipped_reason"] = "no_channels"
        logger.warning("High-conviction alert for %s logged only — no alert channels configured", sym)
        record_signal_decision({**log, "decision": "no_channels"})
        return result

    message = _format_message(
        sym,
        score,
        narrative,
        volume_status,
        overall_bias=overall_bias,
        extra=extra,
        price=price,
    )
    result["message"] = message

    if dry_run():
        result["skipped_reason"] = "dry_run"
        logger.info("High-conviction alert for %s built in dry-run mode; nothing posted", sym)
        record_signal_decision({**log, "decision": "dry_run", "channels_configured": {"discord": has_discord, "telegram": has_telegram}})
        return result

    if has_discord:
        result["channels"]["discord"] = _send_discord(message, ticker=sym, score=score)
    if has_telegram:
        result["channels"]["telegram"] = _send_telegram(message)

    sent_any = any(result["channels"].values())
    result["sent"] = sent_any
    if sent_any:
        _record_alert(sym)
        logger.info("High-conviction alert sent for %s (score=%s)", sym, score)
    else:
        result["skipped_reason"] = "delivery_failed"
    record_signal_decision({**log, "decision": "sent" if sent_any else "delivery_failed", "channels": result["channels"]})

    return result


def reset_dedupe_cache() -> None:
    """Clear dedupe state (tests). Never deletes the live file: tests must point _DEDUPE_PATH at a temporary path."""
    global _dedupe_memory
    _dedupe_memory = {}
    if _DEDUPE_PATH != _DEFAULT_DEDUPE_PATH and _DEDUPE_PATH.is_file():
        try:
            _DEDUPE_PATH.unlink()
        except OSError:
            pass
