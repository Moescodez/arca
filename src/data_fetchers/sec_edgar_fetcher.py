"""
SEC EDGAR — free direct filing metadata + 8-K excerpt (no Quartr / 3rd party).

Uses data.sec.gov submissions API and optional primary document text.
https://www.sec.gov/os/webmaster-faq#code-support
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

from src.utils.log_sanitize import safe_log_message

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[2]
CACHE_DIR = ROOT / "data" / "cache" / "sec"
COMPANY_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik}.json"
ARCHIVES_BASE = "https://www.sec.gov/Archives/edgar/data"

_TICKER_MAP_TTL_SEC = 86400
_SUBMISSIONS_TTL_SEC = 6 * 3600
_MIN_REQUEST_INTERVAL_SEC = 0.12

_last_request_at = 0.0


@dataclass(frozen=True)
class SecJsonResult:
    data: Optional[Any] = None
    error: Optional[str] = None


def _user_agent() -> str:
    return (
        os.getenv("SEC_EDGAR_USER_AGENT", "").strip()
        or "soxl_ultimate research-tool contact@localhost"
    )


def _throttle() -> None:
    global _last_request_at
    elapsed = time.time() - _last_request_at
    if elapsed < _MIN_REQUEST_INTERVAL_SEC:
        time.sleep(_MIN_REQUEST_INTERVAL_SEC - elapsed)
    _last_request_at = time.time()


def _sec_session(session: Optional[requests.Session] = None) -> requests.Session:
    """SEC requests bypass env proxies (often block sec.gov) and reuse one session."""
    if session is not None:
        session.trust_env = False
        return session
    sess = requests.Session()
    sess.trust_env = False
    return sess


def _get_json(url: str, *, session: Optional[requests.Session] = None) -> SecJsonResult:
    _throttle()
    sess = _sec_session(session)
    try:
        resp = sess.get(
            url,
            headers={
                "User-Agent": _user_agent(),
                "Accept": "application/json",
            },
            timeout=30,
        )
        if resp.status_code == 404:
            return SecJsonResult(error="not_found")
        if resp.status_code in (403, 429):
            return SecJsonResult(error="sec_access_denied")
        resp.raise_for_status()
        return SecJsonResult(data=resp.json())
    except requests.RequestException as exc:
        logger.debug("SEC GET failed %s: %s", url, safe_log_message(str(exc)[:120]))
        return SecJsonResult(error="network_error")
    except ValueError as exc:
        logger.debug("SEC JSON decode failed %s: %s", url, safe_log_message(str(exc)[:120]))
        return SecJsonResult(error="invalid_json")


def _get_text(url: str, *, session: Optional[requests.Session] = None) -> Optional[str]:
    _throttle()
    sess = _sec_session(session)
    try:
        resp = sess.get(
            url,
            headers={"User-Agent": _user_agent(), "Accept": "text/html,text/plain"},
            timeout=45,
        )
        if resp.status_code != 200:
            return None
        return resp.text
    except Exception as exc:
        logger.debug("SEC text GET failed: %s", safe_log_message(str(exc)[:120]))
        return None


def _cache_read(path: Path, ttl_sec: int, *, allow_stale: bool = False) -> Optional[Any]:
    if not path.exists():
        return None
    try:
        stale = time.time() - path.stat().st_mtime > ttl_sec
        if stale and not allow_stale:
            return None
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _cache_write(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def _parse_company_tickers_payload(raw: Any) -> Dict[str, str]:
    mapping: Dict[str, str] = {}
    if not isinstance(raw, dict):
        return mapping
    for entry in raw.values():
        if not isinstance(entry, dict):
            continue
        ticker = str(entry.get("ticker") or "").upper().strip()
        cik = str(entry.get("cik_str") or entry.get("cik") or "").strip()
        if ticker and cik:
            mapping[ticker] = cik.lstrip("0") or cik
    return mapping


def _looks_like_ticker_map(cached: Dict[str, Any]) -> bool:
    """Detect raw SEC company_tickers.json accidentally cached under ticker-map path."""
    if not cached:
        return False
    sample = list(cached.keys())[:8]
    if sample and all(str(k).isdigit() for k in sample):
        return False
    sample_vals = [cached[k] for k in sample[:3]]
    if any(isinstance(v, dict) for v in sample_vals):
        return False
    return True


def load_ticker_cik_map(
    session: Optional[requests.Session] = None,
    *,
    error_out: Optional[List[str]] = None,
) -> Dict[str, str]:
    """Return ticker -> CIK (no leading zeros)."""
    cache_path = CACHE_DIR / "company_tickers.json"
    cached = _cache_read(cache_path, _TICKER_MAP_TTL_SEC)
    if isinstance(cached, dict) and cached:
        if _looks_like_ticker_map(cached):
            return {k.upper(): str(v) for k, v in cached.items()}
        parsed = _parse_company_tickers_payload(cached)
        if parsed:
            normalized = {k.upper(): str(v) for k, v in parsed.items()}
            _cache_write(cache_path, normalized)
            return normalized

    stale_cached = _cache_read(cache_path, _TICKER_MAP_TTL_SEC, allow_stale=True)
    if isinstance(stale_cached, dict) and stale_cached:
        if _looks_like_ticker_map(stale_cached):
            stale_map = {k.upper(): str(v) for k, v in stale_cached.items()}
        else:
            stale_map = {k.upper(): str(v) for k, v in _parse_company_tickers_payload(stale_cached).items()}
        if stale_map:
            return stale_map

    result = _get_json(COMPANY_TICKERS_URL, session=session)
    if result.error:
        if error_out is not None:
            error_out.append(result.error)
        return {}
    mapping = _parse_company_tickers_payload(result.data)
    if mapping:
        _cache_write(cache_path, mapping)
        return mapping
    if error_out is not None:
        error_out.append("ticker_map_empty")
    return {}


def resolve_cik(
    ticker: str,
    session: Optional[requests.Session] = None,
) -> Tuple[Optional[str], Optional[str]]:
    sym = (ticker or "").upper().strip()
    if not sym:
        return None, "missing_ticker"
    errors: List[str] = []
    mapping = load_ticker_cik_map(session=session, error_out=errors)
    if not mapping:
        return None, errors[0] if errors else "ticker_map_unavailable"
    cik = mapping.get(sym)
    if not cik:
        return None, "ticker_not_in_map"
    return cik, None


def _pad_cik(cik: str) -> str:
    digits = re.sub(r"\D", "", str(cik))
    return digits.zfill(10)


def _accession_nodash(accession: str) -> str:
    return accession.replace("-", "")


def fetch_submissions(cik: str, session: Optional[requests.Session] = None) -> Optional[Dict[str, Any]]:
    cache_path = CACHE_DIR / f"submissions_{_pad_cik(cik)}.json"
    cached = _cache_read(cache_path, _SUBMISSIONS_TTL_SEC)
    if isinstance(cached, dict):
        return cached
    url = SUBMISSIONS_URL.format(cik=_pad_cik(cik))
    result = _get_json(url, session=session)
    if isinstance(result.data, dict):
        _cache_write(cache_path, result.data)
        return result.data
    stale = _cache_read(cache_path, _SUBMISSIONS_TTL_SEC, allow_stale=True)
    if isinstance(stale, dict):
        return stale
    return None


def _latest_forms(submissions: Dict[str, Any], forms: Tuple[str, ...]) -> Optional[Dict[str, str]]:
    recent = (submissions.get("filings") or {}).get("recent") or {}
    f_dates = recent.get("filingDate") or []
    f_forms = recent.get("form") or []
    f_accessions = recent.get("accessionNumber") or []
    f_primary = recent.get("primaryDocument") or []
    f_desc = recent.get("primaryDocDescription") or []
    f_items = recent.get("items") or []

    for idx, form in enumerate(f_forms):
        if form not in forms:
            continue
        if idx >= len(f_dates):
            break
        return {
            "form": form,
            "filing_date": f_dates[idx],
            "accession": f_accessions[idx] if idx < len(f_accessions) else "",
            "primary_document": f_primary[idx] if idx < len(f_primary) else "",
            "description": f_desc[idx] if idx < len(f_desc) else "",
            "items": f_items[idx] if idx < len(f_items) else "",
        }
    return None


def _pick_earnings_8k(submissions: Dict[str, Any]) -> Optional[Dict[str, str]]:
    recent = (submissions.get("filings") or {}).get("recent") or {}
    f_dates = recent.get("filingDate") or []
    f_forms = recent.get("form") or []
    f_accessions = recent.get("accessionNumber") or []
    f_primary = recent.get("primaryDocument") or []
    f_desc = recent.get("primaryDocDescription") or []
    f_items = recent.get("items") or []

    for idx, form in enumerate(f_forms):
        if form != "8-K":
            continue
        if idx >= len(f_dates):
            break
        items = str(f_items[idx] if idx < len(f_items) else "")
        desc = str(f_desc[idx] if idx < len(f_desc) else "").lower()
        if "2.02" in items or "results" in desc or "earnings" in desc or "financial" in desc:
            return {
                "form": "8-K",
                "filing_date": f_dates[idx],
                "accession": f_accessions[idx] if idx < len(f_accessions) else "",
                "primary_document": f_primary[idx] if idx < len(f_primary) else "",
                "description": f_desc[idx] if idx < len(f_desc) else "",
                "items": items,
            }
    return _latest_forms(submissions, ("8-K",))


def _strip_html(text: str) -> str:
    cleaned = re.sub(r"(?is)<(script|style).*?>.*?</\1>", " ", text)
    cleaned = re.sub(r"(?s)<[^>]+>", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned.strip()


def fetch_filing_excerpt(
    cik: str,
    accession: str,
    primary_document: str,
    *,
    max_chars: int = 6000,
    session: Optional[requests.Session] = None,
) -> str:
    if not accession or not primary_document:
        return ""
    cik_num = re.sub(r"\D", "", str(cik))
    url = f"{ARCHIVES_BASE}/{cik_num}/{_accession_nodash(accession)}/{primary_document}"
    raw = _get_text(url, session=session)
    if not raw:
        return ""
    text = _strip_html(raw)
    return text[:max_chars]


_BULLISH = ("raised guidance", "strong demand", "record revenue", "exceeded", "beat", "upside", "growth")
_BEARISH = ("lowered guidance", "missed", "headwind", "decline", "weak demand", "cut guidance", "uncertain")
_RISK = ("risk", "lawsuit", "investigation", "regulatory", "competition", "margin pressure", "churn")


def classify_management_tone(text: str) -> str:
    lower = (text or "").lower()
    if not lower.strip():
        return "Unknown"
    bull = sum(1 for w in _BULLISH if w in lower)
    bear = sum(1 for w in _BEARISH if w in lower)
    if bear >= bull + 2:
        return "Concerning"
    if bear > bull:
        return "Defensive"
    if bull >= bear + 2:
        return "Bullish"
    return "Neutral"


def classify_earnings_quality(text: str) -> str:
    lower = (text or "").lower()
    if not lower.strip():
        return "Unknown"
    if any(w in lower for w in ("record", "exceeded", "strong", "beat estimates")):
        return "Strong"
    if any(w in lower for w in ("missed", "weak", "decline", "lowered")):
        return "Weak"
    return "Mixed"


def _is_sec_boilerplate(text: str) -> bool:
    """True when excerpt looks like filing metadata/HTML header, not prose."""
    sample = (text or "").strip()[:240]
    if len(sample) < 20:
        return True
    lower = sample.lower()
    if any(
        token in lower
        for token in (
            "united states securities",
            "sec.gov",
            "xbrl",
            "accession number",
            "document type",
            "false false",
        )
    ):
        return True
    alnum = sum(ch.isalnum() for ch in sample)
    digits = sum(ch.isdigit() for ch in sample)
    if alnum and digits / alnum > 0.35:
        return True
    if re.search(r"\b\d{10}\b", sample):
        return True
    return False


def extract_guidance_comment(text: str) -> str:
    lower = (text or "").lower()
    if not text or _is_sec_boilerplate(text):
        return ""
    for phrase in ("outlook", "guidance", "forward-looking", "expects", "expect to"):
        pos = lower.find(phrase)
        if pos >= 0:
            start = max(0, pos - 40)
            snippet = text[start : start + 280].strip()
            if not _is_sec_boilerplate(snippet):
                return snippet
    snippet = text[:220].strip()
    return "" if _is_sec_boilerplate(snippet) else snippet


def extract_risk_snippet(text: str) -> str:
    lower = (text or "").lower()
    for word in _RISK:
        pos = lower.find(word)
        if pos >= 0:
            return text[max(0, pos - 20) : pos + 120].strip()
    return ""


@dataclass
class SecFilingContext:
    available: bool = False
    ticker: str = ""
    cik: Optional[str] = None
    company_name: Optional[str] = None
    latest_10k_date: Optional[str] = None
    latest_10q_date: Optional[str] = None
    latest_8k_date: Optional[str] = None
    latest_8k_description: Optional[str] = None
    latest_8k_items: Optional[str] = None
    document_excerpt: str = ""
    guidance_comment: str = ""
    management_tone_label: str = "Unknown"
    earnings_quality_label: str = "Unknown"
    key_risks: str = ""
    document_summary: str = ""
    reason: Optional[str] = None
    fetched_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "available": self.available,
            "ticker": self.ticker,
            "cik": self.cik,
            "company_name": self.company_name,
            "latest_10k_date": self.latest_10k_date,
            "latest_10q_date": self.latest_10q_date,
            "latest_8k_date": self.latest_8k_date,
            "latest_8k_description": self.latest_8k_description,
            "latest_8k_items": self.latest_8k_items,
            "document_excerpt_chars": len(self.document_excerpt),
            "guidance_comment": self.guidance_comment,
            "management_tone_label": self.management_tone_label,
            "earnings_quality_label": self.earnings_quality_label,
            "key_risks": self.key_risks,
            "document_summary": self.document_summary,
            "reason": self.reason,
            "fetched_at": self.fetched_at,
            "source": "sec_edgar",
        }


def fetch_sec_filing_context(ticker: str, *, include_excerpt: bool = True) -> SecFilingContext:
    """Resolve CIK, filing dates, and optional latest earnings 8-K excerpt."""
    sym = (ticker or "").upper().strip()
    ctx = SecFilingContext(ticker=sym)
    if not sym:
        ctx.reason = "missing_ticker"
        return ctx

    session = _sec_session()
    cik, resolve_reason = resolve_cik(sym, session=session)
    if not cik:
        ctx.reason = resolve_reason or "cik_not_found"
        return ctx

    ctx.cik = cik
    submissions = fetch_submissions(cik, session=session)
    if not submissions:
        ctx.reason = "submissions_unavailable"
        return ctx

    ctx.company_name = str(submissions.get("name") or "")

    k10 = _latest_forms(submissions, ("10-K",))
    q10 = _latest_forms(submissions, ("10-Q",))
    k8 = _pick_earnings_8k(submissions)
    if k10:
        ctx.latest_10k_date = k10.get("filing_date")
    if q10:
        ctx.latest_10q_date = q10.get("filing_date")
    if k8:
        ctx.latest_8k_date = k8.get("filing_date")
        ctx.latest_8k_description = k8.get("description")
        ctx.latest_8k_items = k8.get("items")

    excerpt = ""
    if include_excerpt and k8 and k8.get("accession") and k8.get("primary_document"):
        excerpt = fetch_filing_excerpt(
            cik,
            k8["accession"],
            k8["primary_document"],
            session=session,
        )

    if not excerpt and k8:
        excerpt = f"{k8.get('description') or ''} Items: {k8.get('items') or ''}".strip()

    ctx.document_excerpt = excerpt
    if excerpt:
        ctx.guidance_comment = extract_guidance_comment(excerpt)
        ctx.management_tone_label = classify_management_tone(excerpt)
        ctx.earnings_quality_label = classify_earnings_quality(excerpt)
        ctx.key_risks = extract_risk_snippet(excerpt)
        ctx.document_summary = excerpt[:400]

    ctx.available = bool(ctx.latest_10k_date or ctx.latest_10q_date or ctx.latest_8k_date)
    if not ctx.available:
        ctx.reason = "no_recent_filings"
    return ctx


def fetch_sec_filing_hints(ticker: str) -> Dict[str, Any]:
    """Document-status compatible payload."""
    ctx = fetch_sec_filing_context(ticker, include_excerpt=False)
    if not ctx.available:
        return {
            "available": False,
            "source": "sec_edgar",
            "reason": ctx.reason or "unavailable",
            "cik": ctx.cik,
            "latest_10k_date": None,
            "latest_10q_date": None,
            "latest_8k_date": None,
        }
    return {
        "available": True,
        "source": "sec_edgar",
        "reason": None,
        "cik": ctx.cik,
        "company_name": ctx.company_name,
        "latest_10k_date": ctx.latest_10k_date,
        "latest_10q_date": ctx.latest_10q_date,
        "latest_8k_date": ctx.latest_8k_date,
        "latest_8k_description": ctx.latest_8k_description,
    }
