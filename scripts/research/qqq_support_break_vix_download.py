"""QQQ-SUPPORT-BREAK-v1: download daily VIX (Massive I:VIX, Cboe index feed) 2023-09-01..2026-11-26 after registration.
Owner 2026-11-29: "approve VIX and forward-only order flow, build it". Cboe's own website file was not used: its terms
allow one personal copy and forbid storage in an electronic retrieval system without consent."""
from __future__ import annotations

import gzip, hashlib, json, sys, time
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.data_acquisition.protected import assert_permitted  # noqa: E402
from src.research.experiment_registry import read_registry  # noqa: E402

START, END, RELEASE = "2023-09-01", "2026-11-26", "VIX-2026-H2-FOR-QQQ-SUPPORT-BREAK-v1"
OUT = ROOT / "data/context_vix_v1/raw/I_VIX_day.json.gz"
REC = ROOT / "reports/research/qqq_support_break_v1/VIX_DOWNLOAD.json"


def main() -> int:
    if not any(r.get("event_type") == "experiment_registration" and str(r.get("strategy_id", "")).startswith("QQQ-SUPPORT-BREAK-v1") for r in read_registry()):
        raise SystemExit("register QQQ-SUPPORT-BREAK-v1 first")
    assert_permitted("VIX", date.fromisoformat(START), date.fromisoformat(END), release=RELEASE)
    if OUT.exists():
        raise SystemExit("already downloaded")
    import requests
    from dotenv import dotenv_values
    s = requests.Session(); s.headers["Authorization"] = "Bearer " + (dotenv_values(ROOT / ".env").get("MASSIVE_API_KEY") or "").strip()
    url = f"https://api.massive.com/v2/aggs/ticker/I:VIX/range/1/day/{START}/{END}"
    rows, params = [], {"sort": "asc", "limit": 50000}
    while url:
        if urlparse(url).hostname != "api.massive.com":
            raise ValueError("non-Massive URL")
        time.sleep(0.5)
        r = s.get(url, params=params, timeout=60)
        if r.status_code != 200:
            raise SystemExit(f"Massive returned {r.status_code}: VIX not available on this plan, stop and report")
        p = r.json(); rows += p.get("results") or []; url, params = p.get("next_url"), None
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_bytes(gzip.compress(json.dumps({"ticker": "I:VIX", "results": rows}).encode()))
    REC.parent.mkdir(parents=True, exist_ok=True)
    REC.write_text(json.dumps({"rows": len(rows), "sha256": hashlib.sha256(OUT.read_bytes()).hexdigest(), "release": RELEASE,
                               "window": [START, END], "provider": "Massive REST (Cboe index feed)",
                               "downloaded_utc": datetime.now(timezone.utc).isoformat(timespec="seconds")}, indent=1))
    print("rows", len(rows)); return 0


if __name__ == "__main__":
    raise SystemExit(main())
