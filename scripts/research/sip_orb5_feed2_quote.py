"""SIP-ORB5: price XNAS.ITCH + XNYS.PILLAR as the replacement for EQUS.MINI (owner request 2026-12-10). Quote only.

    .venv/bin/python scripts/research/sip_orb5_feed2_quote.py

Calls only metadata.get_cost and metadata.get_dataset_condition (free). Nothing is downloaded or bought, nothing is
registered. EQUS.MINI failed SIP-ORB5-SLIPCENSUS-v1's feed check (registry row 2399), so any census on another feed is a
new versioned measurement that needs its own spec, red team and approval.

Items, per dataset, mirroring the frozen census plan:
  A. first-5-minute ohlcv-1m, ALL_SYMBOLS, 09:30-09:35 ET, the 266 sessions 2024-12-09..2025-12-31 (exact, per session);
  B. feed-validation ohlcv-1d, ALL_SYMBOLS, 2024-12-09..2024-12-30;
  C. census data for 20 sessions x 10 names: mbp-1 and ohlcv-1m, 09:30-10:00 and 15:54-15:56;
  D. a later strategy run: full-session ohlcv-1m (09:30-16:00) for 20 names a day (10 selected + 10 selection twins),
     sampled on 6 sessions and scaled to 212 sessions.
The real census names need first-5-minute bars, so C and D price a stand-in set chosen without look-ahead: on each
session, the 10 (or 20) daily-eligible common stocks with the highest mean daily volume over t-14..t-1. Busy names give
a conservative (high) price. The stage-0 proxy picks file is not opened. No price is printed.
"""
from __future__ import annotations

import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts/research"))

import requests  # noqa: E402

import sip_orb5_slipcensus_run as S  # noqa: E402
from c1_hist_databento import BASE, key  # noqa: E402
from src.data_acquisition.protected import _BARE, assert_permitted, assert_permitted_each  # noqa: E402

DATASETS = ("XNAS.ITCH", "XNYS.PILLAR")
OUT = ROOT / "reports/research/sip_orb5_long_v1/census/FEED2_QUOTE.json"
D_SAMPLE = ["2025-01-22", "2025-03-17", "2025-05-12", "2025-07-29", "2025-09-29", "2025-11-21"]


def standin(dly: dict, day: str, n: int) -> list[str]:
    i = dly["idx"][day]
    cs = S.cs_on(dly, day)
    ranked = []
    for sym, b in dly["bars"].items():
        if sym not in cs or not _BARE.fullmatch(sym) or (i - 1) not in b or b[i - 1][3] <= 5:
            continue
        ok = S.daily_ok(dly, day, sym)
        if ok:
            ranked.append((-ok[1], sym))
    syms = [s for _v, s in sorted(ranked)[:n]]
    assert_permitted_each(syms, date.fromisoformat(day), date.fromisoformat(day))
    return syms


def main() -> None:
    for s in ("SPY", "QQQ", "IWM"):
        assert_permitted(s, S.FIRST, S.LAST)
    ss = S.sessions()
    dly = S.load_daily()
    out = {"purpose": "price XNAS.ITCH + XNYS.PILLAR as the SIP-ORB5 replacement feed", "endpoints": ["metadata.get_cost",
           "metadata.get_dataset_condition"], "delivered": False, "purchased": False, "datasets": {}}
    for ds in DATASETS:
        row: dict = {}
        r = requests.get(f"{BASE}/metadata.get_dataset_condition", auth=(key(), ""), timeout=120,
                         params={"dataset": ds, "start_date": S.FIRST.isoformat(), "end_date": S.LAST.isoformat()})
        c = r.json() if r.status_code == 200 else {"error": r.status_code}
        if isinstance(c, list):
            sess = set(ss)
            bad = sorted(x["date"] for x in c if x["date"] in sess and x.get("condition") != "available")
            row["condition"] = {"sessions_checked": sum(x["date"] in sess for x in c), "not_available_sessions": bad}
        else:
            row["condition"] = c
        a = [S.cost({**S.first5_params(s), "dataset": ds}) for s in ss]
        row["A_first5_all_symbols_266_sessions_usd"] = round(sum(a), 4)
        row["B_validation_1d_usd"] = round(S.cost({**S.VALID_PARAMS, "dataset": ds}), 4)
        cc = 0.0
        for day in S.CENSUS:
            syms = standin(dly, day, 10)
            for sch in ("mbp-1", "ohlcv-1m"):
                for w in S.WINDOWS:
                    cc += S.cost({**S.census_params(day, syms, sch, w), "dataset": ds})
        row["C_census_20x10_mbp1_and_1m_usd"] = round(cc, 4)
        dd = 0.0
        for day in D_SAMPLE:
            syms = standin(dly, day, 20)
            dd += S.cost({"dataset": ds, "symbols": ",".join(syms), "schema": "ohlcv-1m", "stype_in": "raw_symbol",
                          "start": S.iso_ns(S.ns(day, 9, 30)), "end": S.iso_ns(S.ns(day, 16, 0))})
        row["D_strategy_full_session_1m_20_names_212_sessions_usd_est"] = round(dd / len(D_SAMPLE) * 212, 2)
        row["census_total_A_B_C_usd"] = round(sum(a) + row["B_validation_1d_usd"] + cc, 4)
        out["datasets"][ds] = row
    out["both_census_total_usd"] = round(sum(v["census_total_A_B_C_usd"] for v in out["datasets"].values()), 4)
    out["both_strategy_D_usd_est"] = round(sum(v["D_strategy_full_session_1m_20_names_212_sessions_usd_est"]
                                               for v in out["datasets"].values()), 2)
    out["quoted_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    OUT.write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
