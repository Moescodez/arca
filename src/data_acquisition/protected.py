"""Windows no acquisition may touch, by instrument family. Sources of truth, all in the research registry or catalog:

- every family: 2026-07-01 onward is protected 2026-H2 (owner rule for this pipeline; also covers the sealed M2K
  holdout 2026-07-01..10-23 and the sealed MGC holdout 2026-07-01..10-30, GOLD-MGC-PARTITION-PLAN-v1);
- index futures and index prices (NQ, MNQ, ES, MES, RTY, M2K, Nasdaq-100, S&P 500, Russell 2000): 2022-11-01..
  2023-10-31 reserved for the reclaim evaluation, 2023-11-01..2024-10-31 reserved for the MNQ-C1 independent
  evaluation (catalog `reserved_never_served`), and 2026-01-03..2026-06-30 sealed index validation (owner approved
  2026-11-18: the post-development partition every ES/NQ/RTY registration marks `validation_and_holdout_sealed`, and
  the M2K independent validation already consumed);
- index ETFs (QQQ, SPY, IWM; owner-approved step 1, 2026-11-18): they track the Nasdaq-100, S&P 500 and Russell 2000
  intraday, so their bars on a protected index date carry the same market information as the futures. No ETF-specific
  sealed window exists in the registry (verified: ETF intraday research consumed only 2024-11-04..2026-01-02; the sector
  study's 2015+ partitions closed unopened after its development FAIL), so they take the index windows, as spot XAUUSD
  takes gold's. Leveraged, inverse and sibling trackers of the same three indices, and the index option roots on them
  (INDEX_TRACKERS), take them too: owner ruling 2026-12-03, research_decision INDEX-2026H1-DAILY-EXPOSURE-1;
- the Dow (DOW_COMPLEX: YM and MYM futures, the index symbols, DIA, its daily trackers and the DJX option roots) takes
  the index windows too: owner 2026-12-03, "seal the Dow with the index family". Its bars on an index-window date carry
  the same market-wide information. Three documents already treated YM as sealed: the TREND-PORTFOLIO v1 validation
  predeclaration, the CARRY-PORTFOLIO v1 data check and the tv-connector-data skill;
- the VIX complex (VIX_COMPLEX: the Cboe S&P 500 volatility indices, VX and VXM futures, the VIX option roots and the VIX
  futures products) takes the index windows too: owner 2026-12-09, "Map the VIX complex to the index family". VIX is
  computed from SPX options, so its bars on an index-window date carry index information;
- the volatility indices of the other index families (OTHER_VOL_INDICES: VXN and VOLQ on the Nasdaq-100, RVX on the
  Russell 2000, VXD on the Dow) take the index windows too: owner 2026-12-09, "Map VXN, VOLQ, RVX, and VXD to the index
  family too";
- gold (GC, MGC, XAUUSD): the MGC sealed holdout above. Spot XAUUSD on those dates would carry the same market
  information, so it is refused too.
A request overlapping any window is refused before a single byte is fetched.

A reader of a file that holds many instruments (a whole-market daily snapshot, an option-fills export) passes the bare
symbol of every instrument it keeps to assert_permitted_each(). A label for the whole file, such as "US-STOCKS", is not an
instrument: assert_permitted resolves it to the context family, which leaves the index ETFs and trackers inside the file
unguarded (2026-12-03, INTEGRITY-LIMITED-PRE-EARN-OWNER-FILLS-STAGE2-1). assert_permitted_each refuses such labels.

EXPOSURES records exposures of protected windows that are not releases. windows() names them in the reason of each
window they overlap. They unlock nothing: the guard refuses exactly as before.
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date

H2_2026 = (date(2026, 7, 1), date(9999, 12, 31), "protected 2026-H2 (includes the sealed M2K and MGC holdouts)")
FAMILIES = {
    "index": [(date(2022, 11, 1), date(2023, 10, 31), "reserved reclaim evaluation"),
              (date(2023, 11, 1), date(2024, 10, 31), "reserved MNQ-C1 independent evaluation"),
              (date(2026, 1, 3), date(2026, 6, 30), "sealed index validation (post-development partition)"), H2_2026],
    "gold": [(date(2026, 7, 1), date(2026, 10, 30), "sealed MGC holdout (GOLD-MGC-PARTITION-PLAN-v1)"), H2_2026],
    "context": [H2_2026],
}
# Leveraged, inverse and sibling trackers of the Nasdaq-100, S&P 500 and Russell 2000. Owner ruling 2026-12-03
# ("map-to-index", research_decision INDEX-2026H1-DAILY-EXPOSURE-1, registry row 2330) leaves the list to this change,
# which the owner approved the same day ("approve the protected.py change"). That change also lists the option roots on
# SPX, NDX and RUT, which are already index instruments: NDXP, XND, NQX, SPXW, XSP, NANOS, RUTW and MRUT. All of them
# carry the same index information on the same dates, so they take the index windows.
# SPLG was renamed SPYM on 2025-10-31, and both are listed. Tradr's calendar-reset funds (MQQQ, QQQP, SMQ, SPYQ) are included.
# These stay context: equal-weight (RSP, QQQE), style (IWN, IWO), sector and semiconductor funds (SOXL, SOXS, SMH),
# SPCX, and SMLL (a closed 2x Russell 2000 fund whose ticker now belongs to an unrelated fund). The Dow, context when
# this list was approved, is sealed separately (DOW_COMPLEX below).
INDEX_TRACKERS = {
    "Nasdaq-100": ("QQQM", "QLD", "QID", "PSQ", "TQQQ", "SQQQ", "MQQQ", "QQQP", "SMQ", "NDXP", "XND", "NQX"),
    "S&P 500": ("VOO", "IVV", "SPLG", "SPYM", "SSO", "SDS", "SH", "SPDN", "SPUU", "UPRO", "SPXU", "SPXL", "SPXS", "SPYQ",
                "SPXW", "XSP", "NANOS"),
    "Russell 2000": ("VTWO", "UWM", "TWM", "RWM", "TNA", "TZA", "URTY", "SRTY", "RUTW", "MRUT"),
}
# The Dow Jones Industrial Average. Owner 2026-12-03: "seal the Dow with the index family"; research_decision
# INDEX-FAMILY-DOW-SEALED-1 (registry row 2333).
# - Futures: YM and MYM.
# - Index symbols: DJI, and DJIA, which is also the ticker of Global X's Dow 30 covered-call ETF (it holds the 30 members).
# - Trackers: the SPDR trust (DIA) and ProShares' daily funds (UDOW 3x, DDM 2x, DOG -1x, DXD -2x, SDOW -3x).
# - Cboe options on 1/100 of the index: DJX, and DJXW for the daily expiries Cboe added in 2026.
# These stay context:
# - DD (DuPont) and DOW (Dow Inc.), which are unrelated common stocks;
# - NDOW, an unrelated ETF. The E-nano Dow future shares the code; CME announced its listing for 2026-08-24, inside
#   2026-H2, which every family protects;
# - dividend-weighted DJD, equal-weight EDOW, half-overwritten DYLG, DOGG, and the Dow Jones sector, internet, REIT and
#   global funds.
# Tickers checked against the Massive reference-ticker snapshots of 2024-12-09..2026-06-01 on 2026-12-03.
DOW_COMPLEX = ("YM", "MYM", "DJI", "DJIA", "DIA", "UDOW", "DDM", "DOG", "DXD", "SDOW", "DJX", "DJXW")
# The VIX complex. Owner 2026-12-09: "Map the VIX complex to the index family in protected.py". The VIX family of indices
# is computed from SPX and SPXW option quotes, and the VIX futures and the products that hold them move with the S&P 500
# every day, so their bars on an index-window date carry index information (VIXTS-CARRY-SVXY-v1 review, 2026-12-09).
# - Cboe S&P 500 volatility indices: VIX, VIX1D, VIX9D (formerly VXST), VIX3M (formerly VXV), VIX6M (formerly VXMT), and
#   VVIX (computed from VIX options).
# - Futures on CFE: VX and the mini VXM. Option roots: VIX and VIXW (VIX is listed once; it is both the index and the root).
# - Exchange-traded products on VIX futures, listed and delisted: VXX and its interim series-B ticker VXXB, VIXY, VIXM, VXZ,
#   VIIX, UVXY, SVXY, SVIX, UVIX, ZIV, XIV, TVIX, SVOL and VYLD.
# Tickers checked against the Massive reference-ticker snapshots of 2024-12-09..2026-06-01 on 2026-12-09: every listed product
# found there is the VIX product of that name; the index, futures and delisted tickers are absent, so no common stock collides.
VIX_COMPLEX = ("VIX", "VIX1D", "VIX9D", "VXST", "VIX3M", "VXV", "VIX6M", "VXMT", "VVIX", "VX", "VXM", "VIXW",
               "VXX", "VXXB", "VIXY", "VIXM", "VXZ", "VIIX", "UVXY", "SVXY", "SVIX", "UVIX", "ZIV", "XIV", "TVIX", "SVOL", "VYLD")
# The volatility indices of the other index families. Owner 2026-12-09: "Map VXN, VOLQ, RVX, and VXD to the index family
# too". Each is computed from options on, or tracks, an index already in the family: VXN and VOLQ the Nasdaq-100, RVX the
# Russell 2000, VXD the Dow. None of the four is a listed stock ticker in the Massive reference-ticker snapshots of
# 2024-12-09..2026-06-01 (checked 2026-12-09).
OTHER_VOL_INDICES = ("VXN", "VOLQ", "RVX", "VXD")
INSTRUMENT_FAMILY = {
    **{s: "index" for s in ("NQ", "MNQ", "ES", "MES", "RTY", "M2K", "NDX", "SPX", "RUT", "NASDAQ100", "SP500")},
    **{s: "gold" for s in ("GC", "MGC", "XAUUSD")},
    **{s: "index" for s in ("QQQ", "SPY", "IWM")},          # same index information as NQ / ES / RTY on the same dates
    **{s: "index" for group in INDEX_TRACKERS.values() for s in group},
    **{s: "index" for s in DOW_COMPLEX},
    **{s: "index" for s in VIX_COMPLEX},
    **{s: "index" for s in OTHER_VOL_INDICES},
    # positioning reports describe the same markets and dates, so they share the underlying's windows
    **{s: "index" for s in ("COT-NQ", "COT-MNQ")},
    **{s: "gold" for s in ("COT-GC", "COT-MGC")},
}


class ProtectedWindow(PermissionError):
    """The request overlaps a protected window. Nothing was fetched."""


def windows(family_name: str) -> tuple[tuple[str, str, str], ...]:
    """The single source of truth for other modules: (from, to, reason) as ISO strings; open-ended windows end 9999-12-31.
    A window overlapped by a recorded exposure (EXPOSURES) names it in its reason. The dates and refusals are unchanged."""
    out = []
    for a, b, why in sorted(FAMILIES[family_name]):
        hit = sorted(k for k, e in EXPOSURES.items() if e["family"] == family_name and e["start"] <= b and e["end"] >= a)
        out.append((a.isoformat(), b.isoformat(), f"{why}; exposed, not released: {', '.join(hit)}" if hit else why))
    return tuple(out)


def describe(family_name: str) -> str:
    """Human-readable list of a family's protected windows."""
    return ", ".join(f"{a}..{'onward' if b.startswith('9999') else b}" for a, b, _ in windows(family_name))


def family(instrument: str) -> str:
    return INSTRUMENT_FAMILY.get(instrument.upper(), "context")


# Owner releases. Each one lifts the guard only for a caller that names its id, only for that exact instrument, and only
# for dates inside its window. Every other caller, instrument and date is guarded exactly as before. The registry holds
# the matching research_decision with the owner's words.
RELEASES = {
    "QQQ-2026-PATTERN-EXPLORATION-v1": {
        "instrument": "QQQ", "start": date(2026, 1, 3), "end": date(2026, 11, 26),
        "purpose": "QQQ-PATTERNS-MTF exploration only (chart patterns, then the owner's chart indicators), on QQQ bars",
        "owner": "2026-11-27: 'unlock 2026 for QQQ pattern exploration'",
        "consequence": "2026 Nasdaq-100 information is exposed for pattern and indicator rules: it can no longer serve as a "
                       "clean out-of-sample test for them. NQ/MNQ futures and every other instrument stay guarded; "
                       "the MNQ-C1 A1 window 2023-11-01..2024-10-31 stays reserved.",
    },
    "QQQ-2022-2024-LEVELS-ONLY-v1": {
        "instrument": "QQQ", "start": date(2022, 11, 1), "end": date(2024, 10, 31),
        "purpose": "QQQ-LEVEL-ATLAS-v1 only: support/resistance zone prices computed server-side on TradingView from QQQ "
                   "4h and weekly bars, snapshotted as of 2024-11-01; no bars or other values leave TradingView",
        "owner": "2026-11-29: 'option 2' (unlock 2023-24 for levels only), after being told it uses MNQ-C1's reserved window",
        "consequence": "Level prices from the reserved reclaim (2022-11..2023-10) and MNQ-C1 independent (2023-11..2024-10) "
                       "windows become known. NQ/MNQ bars, and every other use of these dates, stay guarded.",
    },
    "VIX-2026-H2-FOR-QQQ-SUPPORT-BREAK-v1": {
        "instrument": "VIX", "start": date(2026, 7, 1), "end": date(2026, 11, 26),
        "purpose": "daily VIX closes as a context feature for QQQ-SUPPORT-BREAK-v1 only",
        "owner": "2026-11-29: 'approve VIX and forward-only order flow, build it' (study window ends 2026-11-26)",
        "consequence": "2026-H2 VIX context is exposed for this QQQ exploration; every other context series stays guarded.",
    },
}

# Recorded exposures of protected windows that are not releases. They unlock nothing: assert_permitted refuses exactly as
# before. windows() names each one in the reason of every window it overlaps. That reason reaches:
# - the Arca MCP tools and the intelligence API, which list windows();
# - the data catalog;
# - the proposal checker's notes.
# The operator gets sealed_holdout_exposures.json beside its sealed_holdouts.json, but reads only the latter.
# The registry holds the matching research_decision, and "consequence" quotes it.
EXPOSURES = {
    "INDEX-2026H1-DAILY-EXPOSURE-1": {
        "family": "index", "start": date(2026, 1, 3), "end": date(2026, 6, 30),
        "exposed": "Daily index information. The S&P 500 and Russell 2000 daily paths can be rebuilt from the US common-stock "
                   "bars released for PRE-EARN-DRIFT v1 (D1, row 2315). The owner-fills audit stage 2 read SPY daily bars on "
                   "2026-01-06..06-26 without a release and wrote raw SPY levels for 17 lots on 12 dates, which review agents "
                   "saw (integrity limitation, row 2329). Before the tracker mapping, TQQQ (3x Nasdaq-100) levels on 7 sealed "
                   "dates were read as a context-family instrument. Nasdaq-100 2026 information was already exposed for "
                   "pattern rules by QQQ-2026-PATTERN-EXPLORATION-v1 (both in row 2330).",
        "consequence": "Not clean for any daily-horizon S&P 500 or Russell 2000 rule. Intraday index validation on these "
                       "dates must disclose these exposures. MNQ-C1 forward is unaffected.",
        "owner": "2026-12-03: 'approve the 4 events: SPY = exposure-no-release, trackers = map-to-index'",
        "registry": "research_decision INDEX-2026H1-DAILY-EXPOSURE-1 (row 2330, event 34db2cafcd79); "
                    "integrity_limitation INTEGRITY-LIMITED-PRE-EARN-OWNER-FILLS-STAGE2-1 (row 2329)",
    },
    "INDEX-2026H1-NASDAQ100-DAILY-EXPOSURE-1": {
        "family": "index", "start": date(2026, 1, 3), "end": date(2026, 6, 30),
        "exposed": "Daily Nasdaq-100 information. The PRE-EARN-DRIFT v1 acquisition saved each session's whole grouped-daily "
                   "response (D1, row 2315), so the saved files hold QQQ, its trackers and the Nasdaq-100 members on these "
                   "dates. The owner-fills audit stage 2 read TQQQ levels for 5 lots on 7 sealed dates (rows 2329, 2330). QQQ "
                   "bars from 2026-01-03 were released for pattern and indicator exploration (row 2161).",
        "consequence": "Not clean for any daily-horizon Nasdaq-100 rule (QQQ, NQ, MNQ, trackers). Intraday Nasdaq-100 "
                       "validation on these dates must disclose these exposures. MNQ-C1 forward is unaffected.",
        "owner": "2026-12-03: 'record a Nasdaq-100 daily exposure', then 'approve the 2 index records'",
        "registry": "research_decision INDEX-2026H1-NASDAQ100-DAILY-EXPOSURE-1 (row 2332, event b012db30698d)",
    },
    "INDEX-FAMILY-DOW-SEALED-1": {
        "family": "index", "start": date(2026, 1, 3), "end": date(2026, 6, 30),
        "exposed": "Daily Dow information. The same saved grouped-daily files (D1, row 2315) hold the 30 Dow members, DIA and "
                   "the Dow trackers on these dates, so the Dow's daily path can be rebuilt.",
        "consequence": "Not clean for any daily-horizon Dow rule. Intraday Dow validation on these dates must disclose it.",
        "owner": "2026-12-03: 'seal the Dow with the index family', then 'approve the 2 index records'",
        "registry": "research_decision INDEX-FAMILY-DOW-SEALED-1 (row 2333, event 94841b8eac18)",
    },
    "INDEX-2026H1-VIX-EXPOSURE-1": {
        "family": "index", "start": date(2026, 1, 3), "end": date(2026, 6, 30),
        "exposed": "Daily VIX information. QQQ-SUPPORT-BREAK-v3 (consumed 2026-11-30) used the saved v2-TV VIX flags "
                   "(VIX_HIGH, VIX_UP, computed by TradingView from CBOE:VIX daily closes) as context on 116 touch dates "
                   "in 2026-H1; the file holds flags for 122 sessions on 2026-01-05..06-30. VIX was unmapped then, so the "
                   "guard took it as context, which is open before 2026-07-01.",
        "consequence": "Not clean for any daily-horizon rule that uses VIX level or direction on these dates. Index "
                       "validation on these dates must disclose it. MNQ-C1 forward is unaffected.",
        "owner": "2026-12-09: 'Record exposure `INDEX-2026H1-VIX-EXPOSURE-1` ... QQQ-SUPPORT-BREAK-v3 read daily VIX on "
                 "2026-01-03..06-30 as context before the 2026-12-09 mapping.'",
        "registry": "research_decision INDEX-2026H1-VIX-EXPOSURE-1 (row 2385, event 6e1a07b50bb7)",
    },
    # The same saved VIX flags file outside 2026-H1 (owner 2026-12-09: "Record those two remaining saved-file VIX flag
    # exposures"). A flag dated D uses the VIX closes of D-1 and D-2 and a 70th percentile of the 252 closes before them.
    "INDEX-2024-RESERVED-VIX-EXPOSURE-1": {
        "family": "index", "start": date(2024, 10, 24), "end": date(2024, 10, 31),
        "exposed": "Daily VIX flags (VIX_HIGH, VIX_UP) dated 2024-10-24..10-31, 6 sessions in the reserved window, are in "
                   "the saved QQQ-SUPPORT-BREAK-v2-TV file. QQQ-SUPPORT-BREAK-v3 used none of them (its touch dates start "
                   "2024-11-04). The percentile threshold of flags dated up to about 2025-11, which v3 did use, is taken "
                   "over closes that include this window.",
        "consequence": "Not clean for any daily-horizon rule that uses VIX level or direction on these dates. Nothing is "
                       "released. MNQ-C1 forward is unaffected.",
        "owner": "2026-12-09: 'Record those two remaining saved-file VIX flag exposures (`2024-10-24..10-31` — 6 sessions, "
                 "unused by v3 — and `2026-11-27` — 1 session)'",
        "registry": "research_decision INDEX-2024-RESERVED-VIX-EXPOSURE-1 (row 2386, event 25e72ed01460)",
    },
    "INDEX-2026H2-VIX-EXPOSURE-1": {
        "family": "index", "start": date(2026, 11, 27), "end": date(2026, 11, 27),
        "exposed": "One daily VIX flag dated 2026-11-27, the session after release VIX-2026-H2-FOR-QQQ-SUPPORT-BREAK-v1 "
                   "ends, is in the saved QQQ-SUPPORT-BREAK-v2-TV file. It derives from the 11-25 and 11-26 closes, inside "
                   "the release span. QQQ-SUPPORT-BREAK-v3 did not use it (its window ends 2026-11-26).",
        "consequence": "Recorded because the dated row lies outside the release. Nothing is released; 2026-H2 stays "
                       "protected. MNQ-C1 forward is unaffected.",
        "owner": "2026-12-09: 'Record those two remaining saved-file VIX flag exposures (`2024-10-24..10-31` — 6 sessions, "
                 "unused by v3 — and `2026-11-27` — 1 session)'",
        "registry": "research_decision INDEX-2026H2-VIX-EXPOSURE-1 (row 2387, event 38850a6db222)",
    },
    # The CYBORG-LEADER-v1 daily store (Sleeve A live screen, data/cyborg/leader_v1), from its first stored session to the
    # end of that rule set's calendar. One entry per family. The store starts after the sealed M2K and MGC holdouts, so
    # only the 2026-H2 window of each family names these. src/cyborg/data.py makes no request and reads nothing until
    # all three exist.
    "CYBORG-LEADER-v1-INDEX-2026H2-DAILY-EXPOSURE-1": {
        "family": "index", "start": date(2026, 11, 2), "end": date(2028, 1, 31),
        "exposed": "Daily index information. data/cyborg/leader_v1 holds daily bars of liquid US common stocks from this date for "
                   "the CYBORG-LEADER-v1 screen (Sleeve A). No index instrument or tracker is stored, but the S&P 500, Nasdaq-100 "
                   "and Dow daily paths can be approximated from the large caps, and the owner and Claude see a daily ranked list.",
        "consequence": "Not clean for any later daily-horizon index or single-stock rule on these dates: such a study must "
                       "disclose this store. Research use is not granted. MNQ-C1 forward is unaffected.",
        "owner": "2026-12-05: 'authorize Massive grouped daily for common stocks only ... strictly for CYBORG screening, never as "
                 "research evidence'; 2026-12-06: 'Approved — add the three `protected.EXPOSURES` entries for the CYBORG daily store.'",
        "registry": "research_decision CYBORG-LEADER-v1-2026H2-DAILY-EXPOSURE-1 (row 2343, event a4858a9e7666)",
    },
    "CYBORG-LEADER-v1-GOLD-2026H2-DAILY-EXPOSURE-1": {
        "family": "gold", "start": date(2026, 11, 2), "end": date(2028, 1, 31),
        "exposed": "Daily gold information by proxy. The same store holds the US-listed gold miners' daily bars. No gold "
                   "instrument is stored.",
        "consequence": "Not clean for any later daily-horizon gold rule on these dates: such a study must disclose this store. "
                       "Research use is not granted. The MGC forecast journal is a frozen protocol and is unaffected.",
        "owner": "2026-12-05: 'authorize Massive grouped daily for common stocks only ... strictly for CYBORG screening, never as "
                 "research evidence'; 2026-12-06: 'Approved — add the three `protected.EXPOSURES` entries for the CYBORG daily store.'",
        "registry": "research_decision CYBORG-LEADER-v1-2026H2-DAILY-EXPOSURE-1 (row 2343, event a4858a9e7666)",
    },
    "CYBORG-LEADER-v1-CONTEXT-2026H2-DAILY-EXPOSURE-1": {
        "family": "context", "start": date(2026, 11, 2), "end": date(2028, 1, 31),
        "exposed": "Daily bars of context-family instruments. The store's own content is the daily bars of liquid US common "
                   "stocks on protected 2026-H2 dates, and the baseline leg of the owner's exit comparison reads the bars of the "
                   "underlyings the owner traded.",
        "consequence": "Not clean for any later daily-horizon single-stock rule on these dates: such a study must disclose this "
                       "store. Research use is not granted: nothing stored may be used to discover, tune, select or judge a rule.",
        "owner": "2026-12-05: 'authorize Massive grouped daily for common stocks only ... strictly for CYBORG screening, never as "
                 "research evidence'; 2026-12-06: 'Approved — add the three `protected.EXPOSURES` entries for the CYBORG daily store.'",
        "registry": "research_decision CYBORG-LEADER-v1-2026H2-DAILY-EXPOSURE-1 (row 2343, event a4858a9e7666)",
    },
    # The Arca Desk v1.1 live cache (Sleeve A decision support, data/desk/live_cache, gitignored, DESK_LIVE_ONLY): a rolling
    # ~400-calendar-day window of Massive end-of-day bars, first fetched 2026-12-11, refetched on each desk run. SPY and QQQ
    # cover the sealed 2026-H1 index window and 2026-H2 (including the sealed M2K holdout dates), so the index family has
    # one entry per window; the common stocks are context, 2026-H2 only. No gold-family instrument is held. Owner,
    # 2026-12-11; registry row 2403 (scripts/arca_desk_records.py). They unlock nothing.
    "ARCA-DESK-v1.1-INDEX-2026H1-DAILY-EXPOSURE-1": {
        "family": "index", "start": date(2026, 1, 3), "end": date(2026, 6, 30),
        "exposed": "Daily SPY and QQQ bars over the whole sealed index validation window, held in the Arca Desk live cache "
                   "(data/desk/live_cache) as live desk telemetry for the owner's Sleeve A decisions. The owner and Claude see "
                   "derived values (SMA50/60/200, RS vs SPY, ATR14) in the desk briefings.",
        "consequence": "Not clean for any later daily-horizon S&P 500 or Nasdaq-100 rule on these dates: such a study must "
                       "disclose this cache. Research use is not granted. Intraday index validation must still disclose it. "
                       "MNQ-C1 forward is unaffected.",
        "owner": "2026-12-11: 'Record the live-desk `SPY` 2026 bar exposure in the registry/protected.py the exact same way "
                 "`CYBORG-LEADER-v1`'s live paper exposure is documented (noting it is strictly isolated live desk telemetry in "
                 "`data/desk/live_cache/`).' QQQ (the v1.1 day spec's 'SPY/QQQ tone') is in the same cache and is recorded too.",
        "registry": "research_decision ARCA-DESK-v1.1-LIVE-CACHE-DAILY-EXPOSURE-1 (row 2403, event f46508696888)",
    },
    "ARCA-DESK-v1.1-INDEX-2026H2-DAILY-EXPOSURE-1": {
        "family": "index", "start": date(2026, 7, 1), "end": date(2028, 1, 31),
        "exposed": "Daily SPY and QQQ bars on protected 2026-H2 dates, including the sealed M2K holdout dates 2026-07-01..10-23, "
                   "held in the Arca Desk live cache (data/desk/live_cache) as strictly isolated live desk telemetry, refreshed on "
                   "each desk run through the end of this calendar.",
        "consequence": "Not clean for any later daily-horizon index rule on these dates: such a study must disclose this cache. "
                       "Research use is not granted: nothing in the cache may be used to discover, tune, select or judge a rule. "
                       "MNQ-C1 forward is unaffected.",
        "owner": "2026-12-11: 'Record the live-desk `SPY` 2026 bar exposure in the registry/protected.py the exact same way "
                 "`CYBORG-LEADER-v1`'s live paper exposure is documented (noting it is strictly isolated live desk telemetry in "
                 "`data/desk/live_cache/`).' QQQ (the v1.1 day spec's 'SPY/QQQ tone') is in the same cache and is recorded too.",
        "registry": "research_decision ARCA-DESK-v1.1-LIVE-CACHE-DAILY-EXPOSURE-1 (row 2403, event f46508696888)",
    },
    "ARCA-DESK-v1.1-CONTEXT-2026H2-DAILY-EXPOSURE-1": {
        "family": "context", "start": date(2026, 7, 1), "end": date(2028, 1, 31),
        "exposed": "Daily bars of the desk's common stocks (the CYBORG-LEADER-v1 top 10 and the desk watchlist) on protected "
                   "2026-H2 dates, and their 09:30 five-minute volume for recent sessions, held in the Arca Desk live cache "
                   "(data/desk/live_cache) as strictly isolated live desk telemetry.",
        "consequence": "Not clean for any later daily-horizon single-stock rule on these dates: such a study must disclose this "
                       "cache. Research use is not granted: nothing in the cache may be used to discover, tune, select or judge a "
                       "rule.",
        "owner": "2026-12-11: 'Record the live-desk `SPY` 2026 bar exposure in the registry/protected.py the exact same way "
                 "`CYBORG-LEADER-v1`'s live paper exposure is documented (noting it is strictly isolated live desk telemetry in "
                 "`data/desk/live_cache/`).' The desk's common stocks are in the same cache and are recorded too.",
        "registry": "research_decision ARCA-DESK-v1.1-LIVE-CACHE-DAILY-EXPOSURE-1 (row 2403, event f46508696888)",
    },
}


def exposures(family_name: str) -> tuple[dict[str, str], ...]:
    """A family's recorded exposures, earliest first: id, from, to (ISO strings), exposed, consequence, owner, registry."""
    FAMILIES[family_name]                              # an unknown family raises KeyError, as windows() does
    return tuple({"id": k, "from": e["start"].isoformat(), "to": e["end"].isoformat(),
                  **{f: e[f] for f in ("exposed", "consequence", "owner", "registry")}}
                 for k, e in sorted(EXPOSURES.items(), key=lambda kv: (kv[1]["start"], kv[0])) if e["family"] == family_name)


def assert_permitted(instrument: str, start: date, end: date, release: str | None = None) -> None:
    if end < start:
        raise ValueError("end before start")
    r = RELEASES.get(release) if release else None
    if release and r is None:
        raise ProtectedWindow(f"unknown release {release!r}")
    hits = []
    for a, b, why in FAMILIES[family(instrument)]:
        if not (start <= b and end >= a):
            continue
        lo, hi = max(a, start), min(b, end)
        if r and r["instrument"] == instrument.upper() and r["start"] <= lo and hi <= r["end"]:
            continue                                   # this overlap lies wholly inside the named owner release
        hits.append(f"{a}..{b if b.year < 9999 else 'onward'} ({why})")
    if hits:
        raise ProtectedWindow(f"{instrument} {start}..{end} overlaps protected window(s): {'; '.join(hits)}")


# What assert_permitted_each accepts besides INSTRUMENT_FAMILY keys. A bare US root is 1-5 letters, with an optional
# one-letter class suffix (BRK.B). An OCC-adjusted option root is 1-5 letters followed by 1-2 digits (SQQQ1 after a
# reverse split). Everything else is refused: vendor prefixes and suffixes (AMEX:SPY, I:SPX, SPY.US), OCC contract
# codes, futures codes (NQ1!, ES=F), spaces, underscores, non-ASCII look-alikes, and whole-file labels (US-STOCKS,
# UNIVERSE).
_BARE = re.compile(r"[A-Z]{1,5}(\.[A-Z])?|[A-Z]{1,5}\d{1,2}")
_ADJUSTED = re.compile(r"([A-Z]{1,5})\d{1,2}")


def assert_permitted_each(instruments, start: date, end: date, release: str | None = None) -> dict[str, str]:
    """Guard a read that spans several instruments, each with its own family.

    Keep only the instruments the study uses, for example the common stocks of a whole-market snapshot or the underlying
    roots of an option-fills export. Then pass their bare symbols here, never a label for the whole file. An OCC-adjusted
    root (SQQQ1) is guarded as its base when the base is mapped. Returns {symbol: family}; raises one ProtectedWindow that
    names every refused symbol."""
    if isinstance(instruments, (str, bytes, Mapping)) or hasattr(instruments, "columns"):
        raise TypeError("assert_permitted_each takes instrument symbols (a list or one ticker column), not one string, "
                        "a table or a mapping")
    items = list(instruments)
    if not all(isinstance(i, str) for i in items):
        raise TypeError("instrument symbols must be strings")
    names = sorted({i.strip().upper() for i in items})
    if not names:
        raise ValueError("assert_permitted_each needs at least one instrument symbol")
    bad = [n for n in names if n not in INSTRUMENT_FAMILY and not _BARE.fullmatch(n)]
    if bad:
        raise ValueError(f"not bare instrument symbols: {bad[:10]}{' ...' if len(bad) > 10 else ''}. Pass roots such as "
                         "SPY or TQQQ, without vendor prefixes, contract codes, spaces or labels for the whole file")
    refused, out = [], {}
    for name in names:
        adjusted = _ADJUSTED.fullmatch(name)
        key = adjusted.group(1) if adjusted and name not in INSTRUMENT_FAMILY and adjusted.group(1) in INSTRUMENT_FAMILY else name
        try:
            assert_permitted(key, start, end, release)
        except ProtectedWindow as exc:
            refused.append(str(exc) if key == name else f"{name} (adjusted root of {key}): {exc}")
        out[name] = family(key)
    if refused:
        raise ProtectedWindow(f"{len(refused)} of {len(names)} instruments refused: {' | '.join(refused)}")
    return out


def permitted_spans(instrument: str, start: date, end: date) -> list[tuple[date, date]]:
    """The parts of [start, end] outside every protected window (for planning only; requests still pass the gate)."""
    from datetime import timedelta
    spans, cur = [], start
    for a, b, _ in sorted(FAMILIES[family(instrument)]):
        if b < cur or a > end:
            continue
        if a > cur:
            spans.append((cur, min(end, a - timedelta(days=1))))
        cur = max(cur, b + timedelta(days=1)) if b.year < 9999 else date.max
        if cur > end:
            break
    if cur <= end:
        spans.append((cur, end))
    return spans
