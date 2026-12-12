"""QQQ-SUPPORT-FOLLOW-SHADOW-v1: download forward QQQ 1-minute bars from Massive, one session at a time.

    .venv/bin/python scripts/research/qqq_follow_shadow_download.py            # every missing completed session
    .venv/bin/python scripts/research/qqq_follow_shadow_download.py --plan     # list what would be fetched; no request

Gates, in order, before any request: the study's registration exists (its parameters name the first forward
session); a forward-collection authorization covers QQQ from Massive for each date
(src/data_acquisition/forward_collection.py, which leaves the 2026-H2 protected rule in place and refuses sealed
windows and future dates); a session is fetched only after 20:00 ET on its own date. Then a split check, then the
session's pages saved as received (next_url stripped) with SHA-256 in DOWNLOAD.jsonl. A session is never re-fetched.
The key stays in .env and never enters a URL, a file or the output.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.research.qqq_follow_shadow import STUDY_ID  # noqa: E402

ET = ZoneInfo("America/New_York")
BASE = "https://api.massive.com"
FOLDER = ROOT / "data/equity_qqq_forward_v1/raw/QQQ"
LEDGER = ROOT / "reports/research/qqq_support_follow_shadow_v1/DOWNLOAD.jsonl"
SOURCE = "massive"
SPACING = 0.5
READY_HOUR_ET = 20


def first_session(rows: List[dict]) -> str:
    regs = [r for r in rows if r.get("event_type") == "experiment_registration" and r.get("strategy_id") == STUDY_ID]
    if not regs:
        raise SystemExit(f"not registered: register {STUDY_ID} before downloading")
    return regs[0]["parameters"]["first_forward_session"]


def completed_through(now_et: datetime) -> date:
    """The latest date whose session may be fetched: today after 20:00 ET, otherwise yesterday."""
    return now_et.date() if now_et.hour >= READY_HOUR_ET else now_et.date() - timedelta(days=1)


def plan(first: str, through: date, fetched: set) -> List[str]:
    """Weekdays from the first forward session through `through` that have no saved pages yet."""
    out, d = [], date.fromisoformat(first)
    while d <= through:
        if d.weekday() < 5 and d.isoformat() not in fetched:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def fetched_days(ledger: Path = LEDGER) -> set:
    if not ledger.exists():
        return set()
    return {json.loads(l)["session"] for l in ledger.read_text().splitlines() if l.strip()}


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", action="store_true", help="print the sessions that would be fetched; no request")
    a = ap.parse_args(argv)

    from src.data_acquisition.forward_collection import assert_collection_authorized
    from src.research.experiment_registry import read_registry

    rows = read_registry()
    first = first_session(rows)
    now_et = datetime.now(ET)
    todo = plan(first, completed_through(now_et), fetched_days())
    for day in todo:                                  # every date is authorized before anything is fetched
        d = date.fromisoformat(day)
        assert_collection_authorized("QQQ", SOURCE, d, d, today=now_et.date(), rows=rows)
    if a.plan or not todo:
        print(json.dumps({"first_forward_session": first, "to_fetch": todo}))
        return 0

    import requests
    from dotenv import dotenv_values
    key = (dotenv_values(ROOT / ".env").get("MASSIVE_API_KEY") or "").strip()
    if not key:
        raise SystemExit("MASSIVE_API_KEY is not set")
    s = requests.Session()
    s.headers["Authorization"] = "Bearer " + key

    def get(url, params=None):
        if urlparse(url).hostname != "api.massive.com":
            raise ValueError("refusing a non-Massive URL")
        time.sleep(SPACING)
        r = s.get(url, params=params, timeout=60)
        if r.status_code != 200:
            raise SystemExit(f"Massive returned {r.status_code} for {urlparse(url).path}")
        return r.json()

    splits = get(f"{BASE}/v3/reference/splits", {"ticker": "QQQ", "execution_date.gte": first, "execution_date.lte": todo[-1], "limit": 10})
    split_rows = [{"date": x.get("execution_date"), "from": x.get("split_from"), "to": x.get("split_to")} for x in splits.get("results", [])]
    if split_rows:
        raise SystemExit(f"QQQ split in the forward window; the shadow stops and the split must be recorded: {split_rows}")

    FOLDER.mkdir(parents=True, exist_ok=True)
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    for day in todo:
        url, params, n, hashes, count = f"{BASE}/v2/aggs/ticker/QQQ/range/1/minute/{day}/{day}", \
            {"adjusted": "false", "sort": "asc", "limit": 50000}, 0, {}, 0
        while url:
            payload = get(url, params)
            res = payload.get("results") or []
            if res:
                p = FOLDER / f"page_{day}_{n:02d}.json.gz"
                if p.exists():
                    raise SystemExit(f"{p.name} exists; a session is never re-fetched")
                p.write_bytes(gzip.compress(json.dumps({k: v for k, v in payload.items() if k != "next_url"}).encode()))
                hashes[p.name] = hashlib.sha256(p.read_bytes()).hexdigest()
                count += len(res)
            url, params, n = payload.get("next_url"), None, n + 1
        with LEDGER.open("a") as f:
            f.write(json.dumps({"study": STUDY_ID, "session": day, "rows": count, "pages": hashes, "splits": split_rows,
                                "provider": "Massive REST", "adjusted": False, "api_spend_usd": 0,
                                "downloaded_utc": datetime.now(timezone.utc).isoformat(timespec="seconds")}) + "\n")
        print(f"{day}: {count} minute rows" + ("" if count else " (no session: holiday or weekend)"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
