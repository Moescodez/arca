"""US Treasury daily par yield curve rates (nominal from 1990, real from 2003) from Treasury's documented XML feed,
one chunk per calendar year.

Terms, checked 2026-11-10:
- US government work (17 U.S.C. §105). No terms on these pages restrict automated retrieval.
- Fiscal Data states its data is offered free and without restriction.
- If Treasury's CDN refuses this client, the run stops with that HTTP status; the user agent is never disguised.
Timing: Treasury's inputs are taken at about 15:30 ET. The posting time is undocumented, so causal use should
treat a day's curve as known from the next business day. No corrections policy was found: values are stored as
retrieved, and each receipt dates the snapshot.
"""
from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import date, timedelta

from src.data_acquisition import core

URL = "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/pages/xml"
TYPES = {"UST-PAR-NOMINAL": ("daily_treasury_yield_curve", 1990), "UST-PAR-REAL": ("daily_treasury_real_yield_curve", 2003)}
NS = {"a": "http://www.w3.org/2005/Atom", "m": "http://schemas.microsoft.com/ado/2007/08/dataservices/metadata",
      "d": "http://schemas.microsoft.com/ado/2007/08/dataservices"}


def entries(raw: bytes) -> list[dict]:
    root = ET.fromstring(raw)
    out = []
    for props in root.iter(f"{{{NS['m']}}}properties"):
        out.append({child.tag.split("}", 1)[1]: (child.text or "").strip() for child in props})
    return out


class TreasuryYieldCurve:
    NAME, VERSION = "us_treasury", "1"
    min_interval_s = 2.0
    TERMS = core.Terms(
        provider="US Treasury, Office of Debt Management (daily par yield curves)", status="PERMITTED", checked="2026-11-10",
        sources=("https://home.treasury.gov/treasury-daily-interest-rate-xml-feed",
                 "https://home.treasury.gov/policy-issues/financing-the-government/interest-rate-statistics",
                 "https://fiscaldata.treasury.gov/api-documentation/"),
        summary="US government work; documented XML feed; no terms restricting automated retrieval found")

    def plan(self, instrument: str, start: date, end: date) -> list[core.Chunk]:
        """Whole years where the request covers them; otherwise month by month, because the feed returns a whole
        year for `field_tdr_date_value` and would carry dates outside the request (a 2026-H2 incident, 2026-11-10)."""
        kind, first = TYPES[instrument]
        out = []
        for y in range(max(start.year, first), end.year + 1):
            a, b = max(start, date(y, 1, 1)), min(end, date(y, 12, 31))
            if (a, b) == (date(y, 1, 1), date(y, 12, 31)):
                out.append(core.Chunk(key=f"{instrument}_{y}", url=URL, instrument=instrument, start=a, end=b,
                                      suffix=".xml", est_bytes=400_000, params={"data": kind, "field_tdr_date_value": str(y)}))
                continue
            for m in range(a.month, b.month + 1):
                month_end = date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)
                ma, mb = max(a, date(y, m, 1)), min(b, month_end)
                if ma.day != 1 or mb != month_end:
                    raise core.Refused(f"{instrument}: {ma}..{mb} is a partial month; request whole months")
                out.append(core.Chunk(key=f"{instrument}_{y}{m:02d}", url=URL, instrument=instrument, start=ma, end=mb,
                                      suffix=".xml", est_bytes=40_000,
                                      params={"data": kind, "field_tdr_date_value_month": f"{y}{m:02d}"}))
        return out

    def check(self, raw: bytes, chunk: core.Chunk) -> dict:
        try:
            rows = entries(raw)
        except ET.ParseError as exc:
            raise ValueError(f"not XML: {exc}") from exc
        if not rows:
            raise ValueError("no entries")
        dates = sorted(r.get("NEW_DATE", "")[:10] for r in rows)
        if any(not (chunk.start.isoformat() <= d <= chunk.end.isoformat()) for d in dates):
            raise ValueError(f"entries outside the requested {chunk.start}..{chunk.end}")
        if len(dates) != len(set(dates)):
            raise ValueError("duplicate dates")
        fields = sorted({k for r in rows for k in r if k.startswith(("BC_", "TC_"))})
        return {"rows": len(rows), "first": dates[0], "last": dates[-1], "fields": fields}
