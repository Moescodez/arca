"""QQQ-PATTERNS-MTF-v1: download QQQ 1-minute bars 2026-01-05..2026-11-26 from Massive (owner approval 2026-11-27,
"approve 1–4"; data release QQQ-2026-PATTERN-EXPLORATION-v1). Requires the study's registrations to exist first.

    .venv/bin/python scripts/research/qqq_patterns_mtf_download.py

Guard first (with the named release), split check, then pages saved as received (next_url stripped), with SHA-256 per
page in reports/research/qqq_patterns_mtf_v1/DOWNLOAD.json. The key stays in .env and never enters a URL or a file.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.data_acquisition.protected import assert_permitted  # noqa: E402
from src.research.experiment_registry import read_registry  # noqa: E402

START, END = "2026-01-05", "2026-11-26"
RELEASE = "QQQ-2026-PATTERN-EXPLORATION-v1"
BASE = "https://api.massive.com"
FOLDER = ROOT / "data/equity_qqq_2026_v1/raw/QQQ"
OUT = ROOT / "reports/research/qqq_patterns_mtf_v1/DOWNLOAD.json"
SPACING = 0.5


def main() -> int:
    if not any(r.get("event_type") == "experiment_registration" and str(r.get("strategy_id", "")).startswith("QQQ-PATTERNS-MTF-v1")
               for r in read_registry()):
        raise SystemExit("not registered: register QQQ-PATTERNS-MTF-v1 before downloading")
    assert_permitted("QQQ", date.fromisoformat(START), date.fromisoformat(END), release=RELEASE)
    if FOLDER.exists() and any(FOLDER.glob("page_*.json.gz")):
        raise SystemExit("pages already exist; nothing re-downloaded")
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

    splits = get(f"{BASE}/v3/reference/splits", {"ticker": "QQQ", "execution_date.gte": "2024-11-01", "execution_date.lte": END, "limit": 10})
    split_rows = [{"date": x.get("execution_date"), "from": x.get("split_from"), "to": x.get("split_to")} for x in splits.get("results", [])]
    if split_rows:
        raise SystemExit(f"split in window, unadjusted bars unusable as is: {split_rows}")
    FOLDER.mkdir(parents=True, exist_ok=True)
    url, params, page, hashes, rows = f"{BASE}/v2/aggs/ticker/QQQ/range/1/minute/{START}/{END}", {"adjusted": "false", "sort": "asc", "limit": 50000}, 0, {}, 0
    while url:
        payload = get(url, params)
        p = FOLDER / f"page_{page:03d}.json.gz"
        p.write_bytes(gzip.compress(json.dumps({k: v for k, v in payload.items() if k != "next_url"}).encode()))
        hashes[p.name] = hashlib.sha256(p.read_bytes()).hexdigest()
        rows += len(payload.get("results") or [])
        url, params, page = payload.get("next_url"), None, page + 1
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"study": "QQQ-PATTERNS-MTF-v1", "release": RELEASE, "window": [START, END], "splits": split_rows,
                               "pages": hashes, "rows": rows, "provider": "Massive REST", "api_spend_usd": 0,
                               "downloaded_utc": datetime.now(timezone.utc).isoformat(timespec="seconds")}, indent=1))
    print(f"pages {len(hashes)}, rows {rows}, splits none")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
