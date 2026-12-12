"""Observe official AI release pages; external content is data, never instructions."""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser

import requests

from configs.supervisor import SUPERVISOR_DATA_DIR
from src.supervisor.improvement_store import maintenance_lease, read_state, write_state

WATCH_PATH = SUPERVISOR_DATA_DIR / "capability_watch.json"
SOURCES = {
    "openai": "https://developers.openai.com/api/docs/changelog.md",
    "anthropic": "https://platform.claude.com/docs/en/release-notes/overview.md",
    "google": "https://ai.google.dev/gemini-api/docs/changelog",
}


class _MainText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.active = 0
        self.skip = 0
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in ("main", "article"):
            self.active += 1
        if tag in ("script", "style", "nav"):
            self.skip += 1

    def handle_endtag(self, tag):
        if tag in ("main", "article"):
            self.active = max(0, self.active - 1)
        if tag in ("script", "style", "nav"):
            self.skip = max(0, self.skip - 1)

    def handle_data(self, value):
        if self.active and not self.skip:
            self.parts.append(value)


def fetch_release_text(url: str) -> str:
    if url not in SOURCES.values():
        raise ValueError("Source is outside the official release allowlist")
    # No credentials, redirects, model calls or package installations.
    with requests.get(url, timeout=(5, 12), stream=True, allow_redirects=False,
                      headers={"User-Agent": "ThesisIQ-CapabilityWatch/1.0"}) as response:
        response.raise_for_status()
        if response.status_code != 200:
            raise ValueError("Official release source did not return 200")
        chunks, size = [], 0
        for chunk in response.iter_content(16384):
            size += len(chunk)
            if size > 2_000_000:
                raise ValueError("Official release document exceeds size budget")
            chunks.append(chunk)
        text = b"".join(chunks).decode("utf-8", errors="replace")
    if "<html" in text[:1000].lower() or "<!doctype" in text[:1000].lower():
        parser = _MainText()
        parser.feed(text)
        text = " ".join(parser.parts)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) < 200:
        raise ValueError("Official release content could not be extracted")
    return text


def _check_capabilities(*, force=False, now=None, fetcher=None):
    now = now or datetime.now(timezone.utc)
    state = read_state(WATCH_PATH)
    retry = state.get("next_check_at")
    if not force and retry and datetime.fromisoformat(retry) > now:
        return {**state, "check_performed": False}
    fetcher = fetcher or fetch_release_text
    entries = dict(state.get("sources") or {})
    changes = list(state.get("pending_changes") or [])
    failures = []
    for provider, url in SOURCES.items():
        old = entries.get(provider, {})
        try:
            text = fetcher(url)
            digest = hashlib.sha256(text.encode()).hexdigest()
            if old.get("content_hash") and old["content_hash"] != digest:
                identity = f"{provider}:{digest}"
                if not any(c["id"] == identity for c in changes):
                    changes.append({"id": identity, "provider": provider, "source_url": url,
                                    "detected_at": now.isoformat(), "status": "needs_evaluation",
                                    "reason": "Official release content changed; verify the release and replay research evaluations."})
            entries[provider] = {"url": url, "status": "ok", "checked_at": now.isoformat(),
                                 "content_hash": digest, "baseline_only": not old.get("content_hash")}
        except Exception as exc:
            failures.append(provider)
            entries[provider] = {**old, "url": url, "status": "error",
                                 "attempted_at": now.isoformat(), "error_type": type(exc).__name__}
    payload = {"generated_at": now.isoformat(), "status": "partial" if failures else "ok",
               "sources": entries, "pending_changes": changes[-30:], "failures": failures,
               "next_check_at": (now + timedelta(hours=4 if failures else 168)).isoformat(),
               "check_performed": True, "auto_implement": False, "paid_calls": 0,
               "scope": "Release-page change detection; not a model quality or availability assessment."}
    write_state(WATCH_PATH, payload)
    return payload


def check_capabilities(*, force=False, now=None, fetcher=None):
    with maintenance_lease(WATCH_PATH.with_suffix(".lock")) as acquired:
        if not acquired:
            return {"status": "skipped", "reason": "capability_check_already_running", "pending_changes": []}
        return _check_capabilities(force=force, now=now, fetcher=fetcher)
