"""Dukascopy XAUUSD history: terms UNRESOLVED, so `core.acquire` refuses before any request.

Findings, checked 2026-11-10 (docs/datasets/HISTORICAL_DATA_REPORT.md has the full sourcing):
- Dukascopy's Terms of Use, section 3, prohibit scrapers, robots, bots and data-mining tools without prior express
  written consent, and prohibit using the site to construct a database. Section 4 licenses downloads for personal,
  non-commercial use only.
- The routes common free tools use are undocumented widget or chart backends (jetta, freeserv, datafeed bi5),
  now behind AWS WAF bot protection. Using them would mean hidden endpoints and bot-check circumvention: never.
- Official routes:
  - a Requester Pays S3 bucket on the official wiki. It needs an AWS account and is billable, so it is excluded
    without owner approval; no licence is stated and XAUUSD presence is unverified;
  - the JForex SDK. It needs a Dukascopy demo or live account and its terms were not read.
- What would change the status: Dukascopy's written consent to automated retrieval and private storage for
  research, filed in the repo like the Massive licensing record. Even then, use one of the official routes.
"""
from __future__ import annotations

from datetime import date

from src.data_acquisition import core


class DukascopyXau:
    NAME, VERSION = "dukascopy", "0"
    min_interval_s = 5.0
    TERMS = core.Terms(
        provider="Dukascopy Bank SA", status="UNRESOLVED", checked="2026-11-10",
        sources=("https://www.dukascopy.com/swiss/english/legal-pages/terms-of-use/",
                 "https://wiki.dukascopy.com/en/development/data-export/",
                 "https://www.dukascopy.com/swiss/english/marketwatch/historical/"),
        summary=("Terms of Use prohibit automated access and database construction without written consent; the "
                 "official bulk route is billable Requester Pays S3; JForex needs an account"))

    def plan(self, instrument: str, start: date, end: date) -> list[core.Chunk]:
        raise core.Refused(self.TERMS.summary)

    def check(self, raw: bytes, chunk: core.Chunk) -> dict:
        raise core.Refused(self.TERMS.summary)
