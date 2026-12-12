#!/usr/bin/env python3
"""Probe configured API keys — prints status only, never secret values."""

from __future__ import annotations

import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

try:
    from dotenv import load_dotenv

    load_dotenv(REPO / ".env", override=False)
except Exception:
    pass

import requests

TIMEOUT = 12


def _val(name: str) -> str:
    return (os.getenv(name) or "").strip()


def _placeholder(val: str) -> bool:
    if not val:
        return True
    low = val.lower()
    return low.startswith("your_") or low in ("changeme", "xxx", "none")


def _status(name: str, val: str) -> str:
    if _placeholder(val):
        return "NOT_SET"
    return f"SET ({len(val)} chars)"


def probe_massive(key: str) -> tuple[str, str]:
    """Massive.com (Polygon rebrand) — v3 reference endpoint."""
    r = requests.get(
        "https://api.massive.com/v3/reference/dividends",
        params={"apiKey": key, "limit": 1},
        timeout=TIMEOUT,
    )
    data = r.json() if r.ok else {}
    if r.status_code == 200 and data.get("status") == "OK":
        return "OK", "api.massive.com authorized"
    if data.get("error") == "Unknown API Key" or r.status_code == 401:
        return "AUTH_FAIL", data.get("error", "invalid or unauthorized key")[:80]
    if r.status_code == 403:
        return "FORBIDDEN", (data.get("error") or r.text)[:80]
    return "ERROR", f"HTTP {r.status_code} {str(data.get('error', ''))[:60]}"


def probe_polygon(key: str) -> tuple[str, str]:
    url = f"https://api.polygon.io/v2/aggs/ticker/AAPL/prev?adjusted=true&apiKey={key}"
    r = requests.get(url, timeout=TIMEOUT)
    data = r.json() if r.ok else {}
    if r.status_code == 200 and data.get("status") == "OK":
        return "OK", "api.polygon.io prev bar returned"
    if data.get("error") == "Unknown API Key" or r.status_code == 401:
        return "AUTH_FAIL", str(data.get("error", "invalid or unauthorized key"))[:80]
    if r.status_code == 403:
        return "FORBIDDEN", str(data.get("error", r.text))[:80]
    return "ERROR", f"HTTP {r.status_code} {str(data.get('error', ''))[:60]}"


def probe_alpha_vantage(key: str) -> tuple[str, str]:
    url = "https://www.alphavantage.co/query"
    r = requests.get(
        url,
        params={"function": "GLOBAL_QUOTE", "symbol": "IBM", "apikey": key},
        timeout=TIMEOUT,
    )
    data = r.json() if r.ok else {}
    if "Global Quote" in data and data["Global Quote"]:
        return "OK", "GLOBAL_QUOTE returned"
    if "Note" in data:
        return "RATE_LIMIT", str(data["Note"])[:80]
    if "Error Message" in data:
        return "AUTH_FAIL", str(data["Error Message"])[:80]
    if "Information" in data:
        return "LIMIT", str(data["Information"])[:80]
    return "ERROR", f"HTTP {r.status_code} keys={list(data.keys())[:4]}"


def probe_finnhub(key: str) -> tuple[str, str]:
    r = requests.get(
        "https://finnhub.io/api/v1/stock/profile2",
        params={"symbol": "AAPL", "token": key},
        timeout=TIMEOUT,
    )
    if r.status_code == 200 and r.json().get("name"):
        return "OK", r.json().get("name", "profile ok")[:40]
    if r.status_code == 401:
        return "AUTH_FAIL", "invalid token"
    return "ERROR", f"HTTP {r.status_code}"


def probe_newsapi(key: str) -> tuple[str, str]:
    r = requests.get(
        "https://newsapi.org/v2/top-headlines",
        params={"country": "us", "pageSize": 1, "apiKey": key},
        timeout=TIMEOUT,
    )
    data = r.json() if r.ok else {}
    if r.status_code == 200 and data.get("status") == "ok":
        return "OK", f"articles={data.get('totalResults', 0)}"
    if r.status_code == 401:
        return "AUTH_FAIL", data.get("message", "unauthorized")[:80]
    return "ERROR", f"HTTP {r.status_code} {data.get('message', '')[:60]}"


def probe_openai(key: str) -> tuple[str, str]:
    r = requests.get(
        "https://api.openai.com/v1/models",
        headers={"Authorization": f"Bearer {key}"},
        timeout=TIMEOUT,
    )
    if r.status_code == 200:
        return "OK", "models list authorized"
    if r.status_code == 401:
        return "AUTH_FAIL", "invalid API key"
    return "ERROR", f"HTTP {r.status_code}"


def probe_notion(key: str) -> tuple[str, str]:
    r = requests.get(
        "https://api.notion.com/v1/users/me",
        headers={
            "Authorization": f"Bearer {key}",
            "Notion-Version": "2022-06-28",
        },
        timeout=TIMEOUT,
    )
    if r.status_code == 200:
        return "OK", "integration token valid"
    if r.status_code == 401:
        return "AUTH_FAIL", "invalid integration token"
    return "ERROR", f"HTTP {r.status_code}"


def probe_telegram(token: str) -> tuple[str, str]:
    r = requests.get(f"https://api.telegram.org/bot{token}/getMe", timeout=TIMEOUT)
    data = r.json() if r.ok else {}
    if data.get("ok"):
        user = data.get("result", {}).get("username", "?")
        return "OK", f"bot @{user}"
    return "AUTH_FAIL", data.get("description", f"HTTP {r.status_code}")[:80]


def probe_discord(webhook: str) -> tuple[str, str]:
    if "discord.com/api/webhooks/" not in webhook:
        return "INVALID_FORMAT", "not a discord webhook URL"
    r = requests.get(webhook, timeout=TIMEOUT)
    # Discord returns 200 with webhook metadata for valid URLs
    if r.status_code == 200:
        return "OK", "webhook reachable"
    if r.status_code == 401:
        return "AUTH_FAIL", "invalid webhook token"
    if r.status_code == 404:
        return "AUTH_FAIL", "webhook not found"
    return "ERROR", f"HTTP {r.status_code}"


def probe_quartr(key: str) -> tuple[str, str]:
    r = requests.get(
        "https://api.quartr.com/public/v3/events",
        headers={"x-api-key": key},
        params={"limit": 1},
        timeout=TIMEOUT,
    )
    if r.status_code == 200:
        return "OK", "events endpoint authorized"
    if r.status_code == 401:
        return "AUTH_FAIL", "invalid x-api-key"
    if r.status_code == 403:
        return "FORBIDDEN", "key valid but plan may lack access"
    return "ERROR", f"HTTP {r.status_code}"


def probe_yahoo() -> tuple[str, str]:
    try:
        import yfinance as yf

        df = yf.download("SPY", period="5d", progress=False, timeout=10)
        if df is not None and not df.empty:
            return "OK", f"SPY bars={len(df)} (no key required)"
        return "ERROR", "empty dataframe"
    except Exception as exc:
        return "ERROR", str(exc)[:80]


def main() -> int:
    checks = [
        ("MASSIVE_API_KEY", probe_massive),
        ("POLYGON_API_KEY", probe_polygon),
        ("ALPHA_VANTAGE_API_KEY", probe_alpha_vantage),
        ("FINNHUB_API_KEY", probe_finnhub),
        ("NEWS_API_KEY", probe_newsapi),
        ("OPENAI_API_KEY", probe_openai),
        ("NOTION_API_KEY", probe_notion),
        ("TELEGRAM_BOT_TOKEN", probe_telegram),
        ("DISCORD_WEBHOOK_URL", probe_discord),
        ("QUARTR_API_KEY", probe_quartr),
        ("TV_USERNAME", None),
        ("TV_PASSWORD", None),
        ("SMTP_USERNAME", None),
        ("SMTP_PASSWORD", None),
    ]

    print("API KEY & TOKEN HEALTH CHECK")
    print(f"Project: {REPO}")
    print("-" * 72)

    any_fail = False
    for name, probe in checks:
        val = _val(name)
        present = _status(name, val)
        if probe is None or _placeholder(val):
            detail = "skipped (not set or no live probe)"
            if name.startswith("TV_"):
                detail = "TradingView disabled in project — credentials not probed"
            if name.startswith("SMTP_"):
                detail = "SMTP not probed (no mail send on health check)"
            print(f"{name:24} {present:18} {detail}")
            continue

        try:
            result, detail = probe(val)
        except requests.RequestException as exc:
            result, detail = "NETWORK", str(exc)[:80]
        except Exception as exc:
            result, detail = "ERROR", str(exc)[:80]

        if result not in ("OK", "NOT_SET"):
            any_fail = True
        print(f"{name:24} {present:18} [{result}] {detail}")

    print("-" * 72)
    yahoo_result, yahoo_detail = probe_yahoo()
    print(f"{'Yahoo (yfinance)':24} {'N/A':18} [{yahoo_result}] {yahoo_detail}")
    if yahoo_result != "OK":
        any_fail = True

    print("-" * 72)
    massive = _val("MASSIVE_API_KEY")
    polygon = _val("POLYGON_API_KEY")
    if massive and polygon and massive != polygon:
        print(
            "NOTE: MASSIVE_API_KEY and POLYGON_API_KEY differ — use one valid key in both "
            "or wire Massive in code (engine reads POLYGON only today)."
        )
    print("-" * 72)
    from src.config.settings import validate_config

    missing = validate_config(exit_on_error=False, required_keys=["MASSIVE_API_KEY", "POLYGON_API_KEY", "ALPHA_VANTAGE_API_KEY"])
    if missing:
        print(f"validate_config(): missing required keys: {', '.join(missing)}")
        print("(At least one of MASSIVE / POLYGON / ALPHA_VANTAGE should be set.)")
    else:
        print("validate_config(): at least one primary data key present.")

    return 1 if any_fail else 0


if __name__ == "__main__":
    raise SystemExit(main())
