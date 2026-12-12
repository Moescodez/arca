"""CFTC Commitments of Traders through the CFTC's Public Reporting Environment (Socrata), one CSV chunk per year.

Terms, checked 2026-11-10:
- Government information on the CFTC website is in the public domain (cftc.gov/WebPolicy); credit is requested.
- The Socrata endpoint answers without a key. Keyless traffic gets a lower, unpublished rate limit, so this adapter
  waits 3 seconds between requests and retries 429.
- There is no vintage system. Corrections overwrite published figures, so each receipt is our own dated snapshot.
- Release: normally Friday 15:30 ET for the Tuesday "as of" date. Holiday weeks move to Monday. Government shutdowns
  (Dec 2018 to Jan 2019; 1 Oct to 12 Nov 2025) delayed publication into catch-up batches.
Instruments map to CFTC contract market codes. Nasdaq codes belong to the index family, so the reserved index
windows are refused for them exactly as for Nasdaq prices.
"""
from __future__ import annotations

import csv
import io
from datetime import date

from src.data_acquisition import core

BASE = "https://publicreporting.cftc.gov/resource/{dataset}.csv"
DATASETS = {"legacy_fo": "6dca-aqww", "disagg_fo": "72hh-3qpy", "tff_fo": "gpe5-46if"}
CODES = {"COT-GC": "088691", "COT-MGC": "088695", "COT-NQ": "209742", "COT-MNQ": "209747"}
REPORTS = {"COT-GC": ("legacy_fo", "disagg_fo"), "COT-MGC": ("legacy_fo", "disagg_fo"),
           "COT-NQ": ("legacy_fo", "tff_fo"), "COT-MNQ": ("legacy_fo", "tff_fo")}
DATE_FIELD = "report_date_as_yyyy_mm_dd"
REPORT_START = {"legacy_fo": date(1986, 1, 1), "disagg_fo": date(2006, 6, 1), "tff_fo": date(2006, 6, 1)}  # backfilled history


class CftcCot:
    NAME, VERSION = "cftc_cot", "1"
    min_interval_s = 3.0
    TERMS = core.Terms(
        provider="CFTC Commitments of Traders (Public Reporting Environment)", status="PERMITTED", checked="2026-11-10",
        sources=("https://www.cftc.gov/WebPolicy/index.htm", "https://publicreporting.cftc.gov/stories/s/r4w3-av2u",
                 "https://www.cftc.gov/MarketReports/CommitmentsofTraders/ReleaseSchedule/index.htm"),
        summary="US government information in the public domain; keyless API with an unpublished lower rate limit")

    def __init__(self, reports: tuple[str, ...] | None = None):
        self.reports = reports

    def plan(self, instrument: str, start: date, end: date) -> list[core.Chunk]:
        code = CODES[instrument]
        out = []
        for report in self.reports or REPORTS[instrument]:
            first = max(start, REPORT_START[report])
            for year in range(first.year, end.year + 1):
                a, b = max(first, date(year, 1, 1)), min(end, date(year, 12, 31))
                if a > b:
                    continue
                where = (f"cftc_contract_market_code='{code}' AND {DATE_FIELD} between "
                         f"'{a.isoformat()}T00:00:00' and '{b.isoformat()}T23:59:59'")
                out.append(core.Chunk(key=f"{instrument}_{report}_{a.isoformat()}_{b.isoformat()}",
                                      url=BASE.format(dataset=DATASETS[report]), instrument=instrument,
                                      start=a, end=b, suffix=".csv", est_bytes=40_000,
                                      params={"$where": where, "$order": f"{DATE_FIELD} ASC", "$limit": "5000"}))
        return out

    def check(self, raw: bytes, chunk: core.Chunk) -> dict:
        text = raw.decode("utf-8")
        rows = list(csv.DictReader(io.StringIO(text)))
        if not text.strip() or (rows == [] and not text.startswith('"')):
            raise ValueError("empty or not CSV")
        if rows and DATE_FIELD not in rows[0]:
            raise ValueError(f"missing {DATE_FIELD}")
        code = chunk.params["$where"].split("'")[1]
        if any(r.get("cftc_contract_market_code") != code for r in rows):
            raise ValueError("rows for another contract")
        dates = [r[DATE_FIELD][:10] for r in rows]
        if dates != sorted(dates) or len(dates) != len(set(dates)):
            raise ValueError("dates out of order or duplicated")
        if dates and (dates[0] < chunk.start.isoformat() or dates[-1] > chunk.end.isoformat()):
            raise ValueError("dates outside the requested window")
        if len(rows) >= int(chunk.params["$limit"]):
            raise ValueError("row limit reached: response may be truncated")
        return {"rows": len(rows), "first": dates[0] if dates else None, "last": dates[-1] if dates else None,
                "columns": len(rows[0]) if rows else 0}
