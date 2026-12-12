"""PRE-EARN-DRIFT v1 engine (Sleeve A): every rule of the frozen spec, on numpy panels.

Authority: docs/research/pre_earn/SPEC_PRE_EARN_DRIFT_v1.json (sha256 in SPEC_PRE_EARN_DRIFT_v1.sha256). The reason for
each rule is in docs/research/pre_earn/RED_TEAM_PRE_REG_PRE_EARN_DRIFT_v1.md. One registered trial,
PRE-EARN-DRIFT-v1-T1-ALL; every other figure is report-only and never promotable.

Point in time
- Entry inputs (universe filters, quintile breakpoints, cost tier, sigma_20, ATR_14, R, sizing) use bars up to the
  previous session's close; those bars join CIKs through the reference snapshot dated on or before that session.
- A filing enters a decision only if it was accepted before it. Cluster anchors are rebuilt from the filings known at
  each decision, so a late filing with an old report date cannot move an anchor after the fact.
- Controls and twins come from per-event seed sequences rooted at 20261202, so no draw depends on another event.

Index-information rule (owner decision D1 = release): summaries carry abnormal (control-netted) figures only; raw
aggregates are computed over events entered before 2026-01-03 whose holds (the event's and every control's, halts
included) also end before it, and labelled so. Per-event raw returns, and the price levels that would rebuild them
(previous close, shares_at_400), appear in the local ledger on the same condition only (I33, I37, I42).

Single run (red-team B1): primary_study computes everything the verdict and RESULT need; the caller writes it, and
only then runs the report-only sensitivities, which RESULT never embeds (I35). The report-only blocks inside
primary_study (sizing, control cleanliness, possible renames) cannot stop or change the primary result (I40).

The module reads files only through load_raw_dir, writes nothing, makes no network call and never touches the
experiment registry. Where the spec is ambiguous the more conservative reading is used; each one is in INTERPRETATIONS.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import math
import re
import warnings
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from src.research.pre_earn_calendar import COVERED, EARLY_CLOSES
from src.research.pre_earn_calendar import sessions as nyse_sessions

ROOT = Path(__file__).resolve().parents[2]
STUDY = "PRE-EARN-DRIFT-v1"
TRIAL = "PRE-EARN-DRIFT-v1-T1-ALL"
ENGINE_VERSION = "src/research/pre_earn_drift.py v1"
CODE_FILES = ("src/research/pre_earn_drift.py", "src/research/pre_earn_calendar.py",
              "src/research/pre_earn_drift_gates.py", "src/data_acquisition/protected.py",
              "src/research/experiment_registry.py",
              "scripts/research/pre_earn_drift_run.py", "scripts/research/pre_earn_drift_code_freeze.py",
              "scripts/research/pre_earn_drift_admission.py",
              "tests/test_pre_earn_drift.py", "tests/test_pre_earn_drift_gate.py",
              "tests/test_pre_earn_drift_admission.py")
SEED = 20261202
ET = ZoneInfo("America/New_York")
INF_MS = np.iinfo(np.int64).max
# EDGAR (spec data.events): item 2.02 8-Ks accepted from 00:00 ET on this date (I31); a missing acceptanceDateTime is
# read as this ET clock time on the filing date (I27)
EDGAR_FROM = date(2023, 9, 1)
FALLBACK_ACCEPT_ET = (17, 30)

# universe at entry
ALLOWED_EXCHANGES = frozenset({"XNYS", "XNAS", "XASE"})
MIN_PRICE = 5.0
MIN_MEDIAN_DOLLAR_VOLUME = 5e6
DV_WINDOW = 20
MIN_HISTORY = 22
MIN_TICKERS = 5000
# event rules
CLUSTER_DAYS = 21
REGULAR_WINDOW_DAYS, REGULAR_MIN_ANCHORS, GAP_MIN_DAYS, GAP_MAX_DAYS = 400, 3, 70, 115
EXPECTED_DAYS = 364
SKIP_REPORT_DAYS = 300
ENTRY_LAG = 5
DECISION_LEAD_MS = 10 * 60_000                      # 15:50 ET on a 16:00 close
# benchmarks
N_CONTROLS = 5
CONTROL_SESSIONS_BEFORE, CONTROL_SESSIONS_AFTER = 10, 6
RECENT_FILING_SESSIONS = 10
N_TWINS = 20
TWIN_RELEASE_GAP = 10
# returns and risk
COST_TIERS_BPS = ((100e6, 3.0), (25e6, 7.0), (0.0, 15.0))
SIGMA_WINDOW, SIGMA_MIN_VALID = 20, 15
ATR_WINDOW, ATR_MIN_VALID = 14, 10
ATR_FLOOR = 0.25
R_HOLD_SESSIONS = 5
RET_WINDOW = 21
T2_WINDOW = 252
# statistics and decision
BOOT_DRAWS = 9999
ALPHA = 0.05
MIN_EVENTS, MIN_CLUSTERS = 60, 10
SEASON_MIN_EVENTS = 30
UNDERPOWERED_ABOVE_BPS = 30.0
FRAGILE_DROP = 0.30
INDEX_CUTOFF = date(2026, 1, 3)
RAW_LABEL = "entries_before_2026_01_03"
# sizing (risk scenario v3: $400 primary)
RISK_LEVELS_USD = (400.0, 250.0, 500.0, 1000.0)
DOLLAR_VOLUME_CAP = 0.01
# sessions after the frozen calendar (2026-06-30) are counted, never priced: public NYSE 2026 schedule
EXTENSION_END = date(2026, 7, 31)
EXTENSION_HOLIDAYS = frozenset({date(2026, 7, 3)})
MODE_CODE = {"first": 0, "last": 1}
WEBB = np.array([-math.sqrt(1.5), -1.0, -math.sqrt(0.5), math.sqrt(0.5), 1.0, math.sqrt(1.5)])

INTERPRETATIONS = (
    "I1 clusters: single linkage on report date (filing date when blank); a filing within 21 calendar days of the "
    "previous one joins its cluster, as in the frozen power count",
    "I2 anchors, the regular-reporter test and expected dates use only filings accepted before the decision",
    "I3 decision 15:50 ET; on NYSE 13:00 early closes 12:50 ET (10 minutes before the close), for every "
    "'before the decision' rule",
    "I4 exit = last NYSE session strictly before A+364 (identical to 'the session before E'); sessions after "
    "2026-06-30 (public NYSE schedule, 2026-07-03 closed) are used only to count sessions, never priced",
    "I5 one class per CIK: among the CIK's CS classes with a bar on the previous session, the highest median 20-session "
    "dollar volume; if that class fails a filter the CIK is out that day (no fallback to a sibling). Controls come "
    "from the same de-duplicated universe, so siblings are never controls",
    "I6 previous close needs a bar on the previous session; a session without a bar counts as $0 in the median "
    "20-session dollar volume; history = at least 22 bars in the data before the entry session; a CIK is required",
    "I7 sigma_20 = sample SD of 20 split-adjusted close-to-close returns to the previous close (>= 15 valid); ATR_14 = "
    "simple mean of 14 true ranges (>= 10 valid); R uses whichever exists, else R is undefined (counted)",
    "I8 21- and 252-session returns are split-adjusted price returns (no dividends) to the previous close",
    "I9 controls: excluded if any cluster anchor known at the decision (regular or not) gives an expected date in "
    "[entry-10, exit+6] sessions, or an item 2.02 8-K was accepted from the close of session entry-11 (its first "
    "session is entry-10) to the decision",
    "I10 matching: the SIC-2 cell if it has >= 5 candidates, else the SIC-1 cell if >= 5, else the no-sector cell with "
    "up to 5 (1-4 counted short, 0 unmatched); candidates in CIK order, random choice without replacement",
    "I11 controls are chosen without looking at the entry bar; an unfilled control is left out of that event's mean "
    "(counted). An event without an entry bar is unfilled: counted, not in the statistic",
    "I12 only a missing exit bar delays the exit (next available close, halt); a missing bar inside the hold is held "
    "(counted); no later bar in the data = exit at the last close (delisting)",
    "I13 splits: execution date is the first session at the new basis, factor split_to/split_from; dividends: every "
    "USD cash type, amount on the ex-date share basis; off-session dates map to the next session",
    "I14 twins: entry sessions in [data first session + 22, event entry) with >= 22 bars before, a bar on the previous "
    "session and the same CIK; a window [te, te+5] is barred if a known release (session of the acceptance's first "
    "close, and the report-date session) or an expected release (E of every anchor known at the decision, this "
    "event's included) lies in [te-10, te+5+10]; min(20, available) drawn without replacement; twin halts searched "
    "only before the event entry; twin cost tier from its own previous median dollar volume (15 bps below $5M); the "
    "twin stock need not pass the universe filters",
    "I15 contamination: accepted at or after the decision with report date on or before the exit session (literal); "
    "kept controls 'announcing inside the hold' use the same rule",
    "I16 bootstrap: restricted (null-imposed) wild cluster bootstrap-t, Webb 6-point weights, CR1 scale "
    "G/(G-1)(N-1)/(N-K); p = (1 + #{t* >= t}) / (B + 1)",
    "I17 the event count for INSUFFICIENT_SAMPLE is in-sample events (filled and matched); season positivity fails if "
    "no season has >= 30 events; event-minus-twin fails if no event is paired",
    "I18 cost-fragile also when the 1x Sharpe is <= 0 (a percentage drop is undefined there)",
    "I19 index rule: raw aggregates (event raw returns, control means, unmatched raw mean) only over entries before "
    "2026-01-03; nothing raw for later entries and no raw by-season figure",
    "I20 sizing: shares = floor(risk / (R x previous close)), cap floor(1% of median 20-session dollar volume / "
    "previous close); notional at the previous close; concurrent capital = positions open from entry close to exit "
    "close",
    "I21 report-only actual-release exit: earliest item 2.02 8-K report date >= A+300 in the data; same controls",
    "I22 report-only E-close variant: anchor 8-K = earliest-accepted filing with report date A; time of day >= 16:00 "
    "ET exits at E's close, same entry and controls; E after the data is excluded (counted)",
    "I23 report-only lag 3, lag 10 and last-anchor variants rebuild events and controls with the same rules, no twins",
    "I24 SIC is EDGAR's current SIC (the snapshot keeps no history)",
    "I25 acceptanceDateTime is read as UTC (its 'Z' suffix), as the spec states; checked 2026-12-02 on five cached "
    "after-close filers outside this snapshot (16:04 ET reads 20:04Z in summer and 21:04Z in winter)",
    "I26 a CIK without an EDGAR submissions file is out of the universe (its releases cannot be checked, so it can be "
    "neither an event nor a clean control); a reference snapshot with fewer than 1,000 eligible rows (min_tickers/5) "
    "stops the run",
    "I27 a missing acceptanceDateTime is read as 17:30 ET on the filing date (EDGAR's filing-date cut-off, so a filing "
    "is never known before it existed); counted (n_filings_fallback). An event's fallback_acceptance_used is true when "
    "a fallback filing fixed its anchor (report date A, accepted before the decision), fired its skip rule or set its "
    "contamination flag (n_events_touched_by_fallback); the report-only E-close variant reads such an anchor as "
    "accepted after the close",
    "I28 contamination split (report-only): the earliest acceptance that sets the I15 flag is at or before the "
    "scheduled exit session's close (16:00 ET; 13:00 on early closes) or after it; the literal flag is unchanged",
    "I29 a season is the calendar quarter of the entry date (YYYY-Qn), for the season table and peak capital by season",
    "I30 a delisting exits at the last available close with no delisting return (the data carry none), which likely "
    "overstates the returns of delisted names; counted. Delisted events whose CIK appears under another ticker in a "
    "later reference snapshot are counted as possible renames (report-only)",
    "I31 the spec's EDGAR lower bound is applied: item 2.02 8-Ks accepted before 2023-09-01 00:00 ET are ignored "
    "(counted); they can only move anchors dated before 2023-09-22, whose exits fall before the data window",
    "I32 the ledger's shares_at_400 applies the same 1% dollar-volume cap as sizing (I20)",
    "I33 index rule in the local ledger: raw_gross_return, raw_net_return and raw_control_mean_return are blank for "
    "entries from 2026-01-03; the abnormal (control-netted) per-event figures remain",
    "I34 sizing's mean_net_abnormal_usd_per_trade_not_tradable is the mean of abnormal return x notional; an unhedged "
    "long earns the raw return, not the abnormal one, so it is not tradable P&L",
    "I35 the primary result (RESULT, event ledger, controls and twins summary) is computed and written before the "
    "report-only sensitivities and does not depend on them (keyed random streams; separate SENSITIVITIES file)",
    "I36 I25's UTC reading is accepted only through the admission pass's acceptance-hour profile (ADMISSION-PASSED, "
    "criteria fixed before any data were seen); the runner refuses without that decision",
    "I37 index rule, stricter than the spec's entry-date wording (report-only; no effect on the verdict or on any "
    "abnormal figure): an event's raw figures (the ledger's raw_gross_return, raw_net_return and "
    "raw_control_mean_return, and its share of every raw aggregate) are also hidden when the hold of the event or of "
    "any of its controls ends on or after 2026-01-03 (actual exit, halts included; the scheduled exit when later or "
    "unfilled); counted (n_hidden_entry_before_cutoff_exit_after)",
    "I38 an item 2.02 8-K missing both acceptanceDateTime and filingDate is dropped, never dated from its report date "
    "(which can precede the real acceptance by days); counted (no_acceptance_no_filing_date in the admission report, "
    "n_filings_no_acceptance_no_filing_date_dropped in RESULT counts)",
    "I39 the ADMISSION-PASSED event id is keyed on the spec, manifest, engine, admission-code and calendar hashes: "
    "D-B2 listed the first four, and the calendar hash is added to match the pins the code freeze and the runner "
    "require, so a re-admission after a calendar fix appends a new decision",
    "I40 sizing, control cleanliness and possible renames are report-only: an exception in one is stored in its slot "
    "as {report_only, error_stage, error_class} (no message) and never stops or changes the primary result",
    "I41 Massive grouped-daily bars (adjusted=false), per vendor documentation (confidence high; vendor-stated, not "
    "checked against data): o, h, l and c come only from trades eligible under the CTA/UTP consolidated last-sale "
    "rules, so Form T pre-market and after-hours trades never set them; c is the last eligible regular-session print, "
    "normally the listing exchange's closing auction (that print, or the condition-38 corrected close about 16:10 ET, "
    "can be stamped after 16:00 but carries the auction price), usually but not always the official close (an odd-lot "
    "closing cross leaves c at the last earlier eligible print); o is the first eligible print at or just after 09:30 "
    "ET, not necessarily the opening auction price; for dates before 2026-12-07, v and vw include 04:00-20:00 ET "
    "trading (decision inputs use c, h, l and v only from bars complete before the decision, exits use c, and o and "
    "vw are never read). "
    "Sources: https://massive.com/knowledge-base/article/does-a-form-t-trade-update-a-pre-market-minute-bars-high-low-"
    "open-and-close ; https://massive.com/knowledge-base/article/how-do-i-get-the-official-closing-price-for-a-stock ; "
    "https://massive.com/knowledge-base/article/how-is-a-stock-bars-vwap-calculated-and-why-can-it-fall-outside-the-"
    "high-and-low ; https://massive.com/blog/us-equities-move-to-23-5-trading ; https://massive.com/docs/rest/stocks/"
    "aggregates/daily-market-summary ; https://www.utpplan.com/DOC/UtpBinaryOutputSpec.pdf ; https://www.ctaplan.com/"
    "publicdocs/ctaplan/CTS_Pillar_Output_Specification.pdf . Implication: if extended-hours trades could set c, the "
    "events in I28's after_exit_close group (release accepted after the exit session's close) are where after-hours "
    "prints could enter the exit price; that group is reported, not corrected, because the snapshot has no other "
    "close field",
    "I42 index rule, price levels (extends I33 and I37; report-only, no effect on the verdict or on any figure): the "
    "local ledger's prev_close and shares_at_400 are blank whenever its raw return columns are (entries from "
    "2026-01-03, and holds of the event or of any control ending on or after it), because previous closes at an "
    "issuer's staggered entry dates rebuild raw 2026 returns and shares_at_400 with R gives back the previous close; "
    "median_dollar_volume_20 is kept as a coarse liquidity measure (it mixes price and volume, so it is not a price "
    "level), as are R, cost_bps_side, the quintiles and the abnormal figures; RESULT's sizing aggregates are kept "
    "(notional is about risk / R, or 1% of dollar volume when capped, so it carries no price direction)",
)


class DataError(RuntimeError):
    """The snapshot does not match the spec (sessions, adjustment, coverage); the run must stop."""


# ------------------------------------------------------------------------------------------------ time


def et_ms(day: date, hour: int, minute: int) -> int:
    return int(datetime(day.year, day.month, day.day, hour, minute, tzinfo=ET).timestamp()) * 1000


def acceptance_utc(text: str | None) -> datetime | None:
    """EDGAR acceptanceDateTime ('2024-05-22T20:21:29.000Z') as an aware UTC datetime (the spec reads it as UTC)."""
    s = (text or "").strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    when = datetime.fromisoformat(s)
    return when.replace(tzinfo=timezone.utc) if when.tzinfo is None else when.astimezone(timezone.utc)


def acceptance_et(text: str | None) -> datetime | None:
    when = acceptance_utc(text)
    return None if when is None else when.astimezone(ET)


class Calendar:
    """NYSE sessions 2023-09-01..2026-06-30 (pre_earn_calendar) plus counted-only sessions to EXTENSION_END.

    Global indices address `days`; the data window is days[off..last_g]. close_ms and dec_ms are instants (epoch ms).
    """

    def __init__(self, first: date, last: date):
        base = nyse_sessions(*COVERED)
        if first not in base or last not in base or last < first:
            raise ValueError(f"{first}..{last} must be NYSE sessions inside {COVERED[0]}..{COVERED[1]}")
        ext, d = [], COVERED[1] + timedelta(days=1)
        while d <= EXTENSION_END:
            if d.weekday() < 5 and d not in EXTENSION_HOLIDAYS:
                ext.append(d)
            d += timedelta(days=1)
        self.days = base + ext
        self.ord = np.array([x.toordinal() for x in self.days], np.int64)
        self.off, self.last_g = base.index(first), base.index(last)
        self.close_ms = np.array([et_ms(x, 13 if x in EARLY_CLOSES else 16, 0) for x in self.days], np.int64)
        self.dec_ms = self.close_ms - DECISION_LEAD_MS

    def data_days(self) -> list[date]:
        return self.days[self.off:self.last_g + 1]

    def day(self, g: int) -> date:
        return self.days[g] if 0 <= g < len(self.days) else date.fromordinal(int(self.ord[-1]) + 1)


# ------------------------------------------------------------------------------------------------ filings


@dataclass
class Filings:
    """Item 2.02 8-Ks of one CIK, sorted by (report date, acceptance)."""

    rd: np.ndarray      # int64 report-date ordinals
    acc: np.ndarray     # int64 acceptance instants, epoch ms
    tod: np.ndarray     # int32 acceptance minutes after 00:00 ET
    kill: dict          # mode -> int64 instant from which the filing is no longer that end of its cluster
    fb: np.ndarray      # bool: acceptance read from the filing date (no acceptanceDateTime, I27)


def make_filings(rows: list[tuple]) -> Filings | None:
    """rows: (report-date ordinal, acceptance ms, minutes after 00:00 ET[, fallback acceptance flag]).

    A filing f is the FIRST of its cluster at instant T iff it is known (acc < T) and no known filing has a report date
    in [rd_f - 21, rd_f): single linkage, as the frozen power count. So f stays first until the earliest acceptance
    among those filings (`kill`). LAST (report-only variant) mirrors it with (rd_f, rd_f + 21].
    """
    if not rows:
        return None
    rows = sorted((int(r[0]), int(r[1]), int(r[2]), bool(r[3]) if len(r) > 3 else False) for r in rows)
    rd = np.array([r[0] for r in rows], np.int64)
    acc = np.array([r[1] for r in rows], np.int64)
    tod = np.array([r[2] for r in rows], np.int32)
    fb = np.array([r[3] for r in rows], bool)
    gap = rd[None, :] - rd[:, None]
    accm = np.broadcast_to(acc[None, :], gap.shape)
    kill_first = np.where((gap >= -CLUSTER_DAYS) & (gap < 0), accm, INF_MS).min(axis=1)
    kill_last = np.where((gap > 0) & (gap <= CLUSTER_DAYS), accm, INF_MS).min(axis=1)
    return Filings(rd, acc, tod, {"first": kill_first, "last": kill_last}, fb)


def anchors_at(f: Filings, instant: int, mode: str = "first") -> np.ndarray:
    """Cluster anchors (report-date ordinals) known at `instant`."""
    return np.unique(f.rd[(f.acc < instant) & (instant <= f.kill[mode])])


def is_regular(anchors: np.ndarray, entry_ord: int, anchor: int) -> bool:
    """At least 3 anchors in the 400 calendar days before entry, every consecutive gap 70-115 days, A included."""
    window = anchors[(anchors >= entry_ord - REGULAR_WINDOW_DAYS) & (anchors < entry_ord)]
    if len(window) < REGULAR_MIN_ANCHORS or anchor not in window:
        return False
    gaps = np.diff(window)
    return bool(np.all((gaps >= GAP_MIN_DAYS) & (gaps <= GAP_MAX_DAYS)))


def item202_filings(payload: dict) -> tuple[list[tuple[int, int, int, bool]], Counter]:
    """8-K (not 8-K/A) filings carrying item 2.02 from a stripped EDGAR submissions file (recent + older blocks),
    accepted from EDGAR_FROM 00:00 ET (I31). Rows: (report-date ordinal, acceptance ms, minutes after 00:00 ET,
    fallback flag); a missing acceptanceDateTime is read as 17:30 ET on the filing date (I27), and a filing missing
    the filing date as well is dropped and counted, never dated from its report date (I38)."""
    counts: Counter = Counter()
    out, seen = [], set()
    lower = et_ms(EDGAR_FROM, 0, 0)
    blocks = [payload.get("recent") or {}] + [b for b in (payload.get("older") or []) if isinstance(b, dict)]
    for block in blocks:
        forms = block.get("form") or []
        n = len(forms)

        def col(key: str, _b=block, _n=n) -> list:
            value = _b.get(key)
            return value if isinstance(value, list) and len(value) == _n else [""] * _n

        accn, items, rdate = col("accessionNumber"), col("items"), col("reportDate")
        adt, fdate = col("acceptanceDateTime"), col("filingDate")
        for i in range(n):
            if forms[i] != "8-K" or "2.02" not in {s.strip() for s in str(items[i] or "").split(",")}:
                continue
            key = accn[i] or f"{rdate[i]}|{adt[i]}|{fdate[i]}"
            if key in seen:
                counts["duplicate_rows"] += 1
                continue
            seen.add(key)
            day_text = (rdate[i] or fdate[i] or "")[:10]
            if not day_text:
                counts["no_report_or_filing_date"] += 1
                continue
            when = acceptance_utc(adt[i])
            if when is None:   # the latest instant EDGAR still gives this filing date: never known before it existed
                if not fdate[i]:   # no filing date either: the report date can precede the acceptance by days (I38)
                    counts["no_acceptance_no_filing_date"] += 1
                    continue
                acc = et_ms(date.fromisoformat(fdate[i][:10]), *FALLBACK_ACCEPT_ET)
                tod, fallback = FALLBACK_ACCEPT_ET[0] * 60 + FALLBACK_ACCEPT_ET[1], True
            else:
                local = when.astimezone(ET)
                acc, tod, fallback = int(round(when.timestamp() * 1000)), local.hour * 60 + local.minute, False
            if acc < lower:
                counts["accepted_before_edgar_from"] += 1
                continue
            if not rdate[i]:
                counts["report_date_from_filing_date"] += 1
            if fallback:
                counts["acceptance_from_filing_date"] += 1
            out.append((date.fromisoformat(day_text).toordinal(), acc, tod, fallback))
            counts["item202_8k"] += 1
    return out, counts


def acceptance_hour_profile(submissions: Iterable[tuple[int, dict]]) -> dict:
    """Outcome-blind check: item 2.02 8-K acceptances by ET hour (UTC reading) and by the raw clock hour of the string.

    After-close releases cluster near 16:00-17:00 ET. If the strings were Eastern time labelled 'Z', the raw hours
    would cluster at 16-17 and the ET hours at 11-13. Counts only; no price is read.
    """
    et_hours, raw_hours = Counter(), Counter()
    for _, payload in submissions:
        for block in [payload.get("recent") or {}] + list(payload.get("older") or []):
            forms = block.get("form") or []
            items = block.get("items") or [""] * len(forms)
            adt = block.get("acceptanceDateTime") or [""] * len(forms)
            for form, item, text in zip(forms, items, adt):
                if form != "8-K" or "2.02" not in {s.strip() for s in str(item).split(",")} or not text:
                    continue
                raw_hours[int(text[11:13])] += 1
                et_hours[acceptance_et(text).hour] += 1
    return {"by_et_hour_reading_utc": dict(sorted(et_hours.items())),
            "by_raw_clock_hour": dict(sorted(raw_hours.items()))}


def _cik(value) -> int:
    text = str(value or "").strip()
    return int(text) if text.isdigit() else 0


def _sic_codes(sic: str) -> tuple[int, int]:
    s = (sic or "").strip()
    if len(s) >= 2 and s[:2].isdigit():
        return int(s[:2]), int(s[0])
    if len(s) == 1 and s.isdigit():
        return -1, int(s)
    return -1, -1


# ------------------------------------------------------------------------------------------------ dataset


@dataclass
class Dataset:
    cal: Calendar
    tickers: list[str]
    close: np.ndarray       # float32 [S, J], NaN without a bar (unadjusted)
    high: np.ndarray
    low: np.ndarray
    volume: np.ndarray
    split_cum: np.ndarray   # float64 [S, J], product of split factors executed on or before the session
    div_cum: np.ndarray     # float64 [S, J], cumulative split-adjusted cash dividends by ex-date session
    cik: np.ndarray         # int64 [S, J], CIK through the latest snapshot on or before the session (0 = none)
    cs_ok: np.ndarray       # bool [S, J], CS on XNYS/XNAS/XASE in that snapshot
    filings: dict           # CIK -> Filings
    sic: dict               # CIK -> SIC text
    diagnostics: dict = field(default_factory=dict)
    reference_counts: dict = field(default_factory=dict)   # snapshot date -> CS row counts with and without a CIK
    snapshot_pos: tuple = ()                                 # session index of each reference snapshot


def build_dataset(*, first: date, last: date, grouped: Iterable[tuple[date, dict]], reference: dict,
                  splits: Iterable[dict], dividends: Iterable[dict], submissions: Iterable[tuple[int, dict]],
                  min_tickers: int = MIN_TICKERS) -> Dataset:
    """Build panels from raw payloads in the acquisition layout. `grouped` is streamed (one session at a time)."""
    cal = Calendar(first, last)
    days = cal.data_days()
    S, pos = len(days), {d: i for i, d in enumerate(days)}
    data_ord = np.array([d.toordinal() for d in days], np.int64)
    diag: Counter = Counter()
    snaps = sorted(reference)
    expected = sorted({min(d for d in days if (d.year, d.month) == (m.year, m.month)) for m in days})
    if snaps != expected:
        raise DataError(f"reference snapshots {len(snaps)} differ from the first session of each month ({len(expected)})")
    tables, listed, ref_counts = {}, set(), {}
    for sd in snaps:
        table: dict = {}
        for row in reference[sd]:
            t = row.get("ticker")
            if not t:
                continue
            if t in table:
                diag["reference_duplicate_rows"] += 1
                if table[t].get("active", True) and not row.get("active", True):
                    continue
            table[t] = row
        tables[sd] = table
        eligible = {t for t, r in table.items() if r.get("type") == "CS" and r.get("primary_exchange") in ALLOWED_EXCHANGES}
        if len(eligible) < min_tickers // 5:
            raise DataError(f"reference snapshot {sd} has {len(eligible)} CS rows on XNYS/XNAS/XASE")
        listed |= eligible
        cs = [r for r in table.values() if r.get("type") == "CS"]
        ref_counts[sd.isoformat()] = {
            "cs_rows": len(cs), "cs_rows_without_cik": sum(1 for r in cs if not _cik(r.get("cik"))),
            "cs_rows_xnys_xnas_xase": len(eligible),
            "cs_rows_xnys_xnas_xase_without_cik": sum(1 for t in eligible if not _cik(table[t].get("cik")))}
    tickers = sorted(listed)
    tix = {t: j for j, t in enumerate(tickers)}
    J = len(tickers)
    cik = np.zeros((S, J), np.int64)
    cs_ok = np.zeros((S, J), bool)
    for k, sd in enumerate(snaps):
        lo, hi = pos[sd], (pos[snaps[k + 1]] if k + 1 < len(snaps) else S)
        ck, ok = np.zeros(J, np.int64), np.zeros(J, bool)
        for t, r in tables[sd].items():
            j = tix.get(t)
            if j is None:
                continue
            ck[j] = _cik(r.get("cik"))
            ok[j] = r.get("type") == "CS" and r.get("primary_exchange") in ALLOWED_EXCHANGES
        cik[lo:hi], cs_ok[lo:hi] = ck, ok
    close = np.full((S, J), np.nan, np.float32)
    high, low, volume = close.copy(), close.copy(), np.zeros((S, J), np.float32)
    served: set = set()
    for day, payload in grouped:
        if day not in pos or day in served:
            raise DataError(f"bars for {day}: not an NYSE session in the window, or served twice")
        if payload.get("adjusted") is not False or payload.get("requested_session") != day.isoformat():
            raise DataError(f"{day}: bars must be unadjusted and labelled with their session")
        results = payload.get("results") or []
        if len(results) < min_tickers:
            raise DataError(f"{day}: {len(results)} tickers (< {min_tickers})")
        served.add(day)
        i = pos[day]
        lo_et, lo_utc = et_ms(day, 0, 0), int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp()) * 1000
        for r in results:
            j = tix.get(r.get("T"))
            if j is None:
                continue
            c = r.get("c")
            if not isinstance(c, (int, float)) or not c > 0:
                diag["bars_without_positive_close"] += 1
                continue
            if not np.isnan(close[i, j]):
                diag["duplicate_bars"] += 1
                continue
            stamp = r.get("t")
            if isinstance(stamp, (int, float)) and not (lo_et <= stamp < lo_et + 86_400_000
                                                        or lo_utc <= stamp < lo_utc + 86_400_000):
                diag["bars_stamped_off_session"] += 1
            close[i, j] = c
            high[i, j] = r.get("h") or c
            low[i, j] = r.get("l") or c
            volume[i, j] = r.get("v") or 0.0
    missing = [d for d in days if d not in served]
    if missing:
        raise DataError(f"{len(missing)} NYSE sessions not served (first {missing[0]})")
    factor = np.ones((S, J), np.float64)
    seen: set = set()
    for r in splits:
        key = (r.get("ticker"), r.get("execution_date"), r.get("split_from"), r.get("split_to"))
        if key in seen:
            diag["split_duplicates"] += 1
            continue
        seen.add(key)
        j = tix.get(key[0])
        if j is None or not key[1]:
            continue
        try:
            ratio = float(key[3]) / float(key[2])
        except (TypeError, ValueError, ZeroDivisionError):
            diag["split_bad_ratio"] += 1
            continue
        if not ratio > 0:
            diag["split_bad_ratio"] += 1
            continue
        when = date.fromisoformat(str(key[1])[:10]).toordinal()
        i = int(np.searchsorted(data_ord, when, "left"))
        if when <= data_ord[0] or i >= S:          # on or before the first session: no return spans it
            continue
        factor[i, j] *= ratio
        diag["splits_applied"] += 1
    split_cum = np.cumprod(factor, axis=0)
    del factor
    div = np.zeros((S, J), np.float64)
    seen = set()
    for r in dividends:
        key = (r.get("ticker"), r.get("ex_dividend_date"), r.get("cash_amount"), r.get("dividend_type"))
        if key in seen:
            diag["dividend_duplicates"] += 1
            continue
        seen.add(key)
        j = tix.get(key[0])
        if j is None or not key[1]:
            continue
        if (r.get("currency") or "USD") != "USD":
            diag["dividends_not_usd"] += 1
            continue
        try:
            amount = float(key[2])
        except (TypeError, ValueError):
            continue
        when = date.fromisoformat(str(key[1])[:10]).toordinal()
        i = int(np.searchsorted(data_ord, when, "left"))
        if amount <= 0 or when <= data_ord[0] or i >= S:
            continue
        div[i, j] += amount
        diag["dividends_applied"] += 1
    div_cum = np.cumsum(div * split_cum, axis=0)
    del div
    filings, sic = {}, {}
    for cik_value, payload in submissions:
        rows, counts = item202_filings(payload)
        diag.update({f"edgar_{k}": v for k, v in counts.items()})
        sic[int(cik_value)] = str(payload.get("sic") or "")
        made = make_filings(rows)
        if made is not None:
            filings[int(cik_value)] = made
    diag["edgar_ciks"] = len(sic)
    diag["reference_ciks_without_edgar_file"] = len({int(c) for c in np.unique(cik[cik > 0])} - set(sic))
    diag["tickers"], diag["sessions"] = J, S
    return Dataset(cal, tickers, close, high, low, volume, split_cum, div_cum, cik, cs_ok, filings, sic, dict(diag),
                   ref_counts, tuple(pos[sd] for sd in snaps))


def _read_gz(path: Path) -> dict:
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        return json.load(handle)


_CIK_FILE = re.compile(r"CIK(\d{10})\.json\.gz$")


def load_raw_dir(raw: Path, first: date, last: date, files: Iterable[Path] | None = None,
                 min_tickers: int = MIN_TICKERS) -> Dataset:
    """Load the acquisition layout under `raw` (grouped_daily, reference_tickers/<date>, splits, dividends,
    edgar_submissions). Only `files` are read when given (the verified manifest list)."""
    raw = Path(raw)
    paths = sorted(Path(p) for p in files) if files is not None else sorted(raw.rglob("*.json.gz"))
    groups = defaultdict(list)
    for p in paths:
        rel = p.relative_to(raw).parts
        groups[rel[0]].append(p)
    unknown = set(groups) - {"grouped_daily", "reference_tickers", "splits", "dividends", "edgar_submissions"}
    if unknown:
        raise DataError(f"unexpected raw folders: {sorted(unknown)}")
    reference = defaultdict(list)
    for p in groups["reference_tickers"]:
        reference[date.fromisoformat(p.parent.name)].extend(_read_gz(p).get("results") or [])

    def grouped() -> Iterator[tuple[date, dict]]:
        for p in groups["grouped_daily"]:
            yield date.fromisoformat(p.name.split(".")[0]), _read_gz(p)

    def rows(name: str) -> Iterator[dict]:
        for p in groups[name]:
            yield from _read_gz(p).get("results") or []

    def subs() -> Iterator[tuple[int, dict]]:
        for p in groups["edgar_submissions"]:
            m = _CIK_FILE.search(p.name)
            if m:
                yield int(m.group(1)), _read_gz(p)

    return build_dataset(first=first, last=last, grouped=grouped(), reference=dict(reference), splits=rows("splits"),
                         dividends=rows("dividends"), submissions=subs(), min_tickers=min_tickers)


# ------------------------------------------------------------------------------------------------ engine


def _rolling(x: np.ndarray, w: int, how: str, min_valid: int, chunk: int = 512) -> np.ndarray:
    """Trailing window statistic ending at each row (row t uses rows t-w+1..t); NaN before a full window."""
    S, J = x.shape
    out = np.full((S, J), np.nan, np.float32)
    if S < w:
        return out
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        for j0 in range(0, J, chunk):
            win = sliding_window_view(x[:, j0:j0 + chunk], w, axis=0)
            valid = np.isfinite(win).sum(axis=-1)
            if how == "median":
                val = np.median(win, axis=-1)
            elif how == "std":
                val = np.nanstd(win, axis=-1, ddof=1)
            else:
                val = np.nanmean(win, axis=-1)
            out[w - 1:, j0:j0 + chunk] = np.where(valid >= min_valid, val, np.nan)
    return out


def cost_bps_side(median_dollar_volume) -> np.ndarray:
    med = np.nan_to_num(np.asarray(median_dollar_volume, np.float64), nan=0.0)
    return np.where(med >= COST_TIERS_BPS[0][0], COST_TIERS_BPS[0][1],
                    np.where(med >= COST_TIERS_BPS[1][0], COST_TIERS_BPS[1][1], COST_TIERS_BPS[2][1]))


def _rng(key: tuple) -> np.random.Generator:
    return np.random.default_rng(np.random.SeedSequence(SEED, spawn_key=tuple(int(k) for k in key)))


@dataclass
class Universe:
    """Eligible universe at an entry session (inputs to the previous close), one class per CIK, in CIK order."""

    g: int
    j: np.ndarray
    cik: np.ndarray
    kidx: np.ndarray
    sic2: np.ndarray
    sic1: np.ndarray
    med: np.ndarray
    price: np.ndarray
    ret21: np.ndarray
    dvq: np.ndarray
    rq: np.ndarray
    bp_dv: np.ndarray
    bp_ret: np.ndarray
    ret252: np.ndarray
    t2_thresholds: tuple | None     # (tercile, quintile, decile) lower bounds of the top groups
    pos: dict
    reasons: dict


class Engine:
    def __init__(self, ds: Dataset):
        self.ds, self.cal = ds, ds.cal
        self.off, self.last_g = ds.cal.off, ds.cal.last_g
        S, J = ds.close.shape
        self.S, self.J = S, J
        self.has = np.isfinite(ds.close)
        c64 = ds.close.astype(np.float64)
        self.adj = c64 * ds.split_cum
        dv = np.where(self.has, c64 * ds.volume.astype(np.float64), 0.0).astype(np.float32)
        self.med20 = _rolling(dv, DV_WINDOW, "median", DV_WINDOW)
        del dv
        ret = np.full((S, J), np.nan, np.float32)
        ret[1:] = (self.adj[1:] / self.adj[:-1] - 1.0).astype(np.float32)
        self.sigma20 = _rolling(ret, SIGMA_WINDOW, "std", SIGMA_MIN_VALID)
        del ret
        prev_adj = np.full((S, J), np.nan)
        prev_adj[1:] = c64[:-1] * ds.split_cum[:-1] / ds.split_cum[1:]
        hi, lo = ds.high.astype(np.float64), ds.low.astype(np.float64)
        tr = np.maximum(hi - lo, np.maximum(np.abs(hi - prev_adj), np.abs(lo - prev_adj))).astype(np.float32)
        del prev_adj, hi, lo, c64
        self.atr14 = _rolling(tr, ATR_WINDOW, "mean", ATR_MIN_VALID)
        del tr
        rows = np.arange(S)[:, None]
        self.prev_bar = np.maximum.accumulate(np.where(self.has, rows, -1), axis=0).astype(np.int32)
        self.next_bar = np.minimum.accumulate(np.where(self.has, rows, S)[::-1], axis=0)[::-1].astype(np.int32)
        self.cum = np.zeros((S + 1, J), np.int32)                 # cum[p] = bars at sessions < p
        np.cumsum(self.has, axis=0, dtype=np.int32, out=self.cum[1:])
        ciks = np.unique(ds.cik[ds.cik > 0])
        self.cik_index = {int(c): k for k, c in enumerate(ciks)}
        self.K = len(ciks)
        self.sic_of = {c: _sic_codes(s) for c, s in ds.sic.items()}
        cal = self.cal
        self.fd = {cik: {"react": np.searchsorted(cal.close_ms, f.acc, "right"),
                         "s0": np.searchsorted(cal.dec_ms, f.acc, "right"),
                         "rd_sess": np.searchsorted(cal.ord, f.rd, "left"),
                         "E": np.searchsorted(cal.ord, f.rd + EXPECTED_DAYS, "left")}
                   for cik, f in ds.filings.items()}
        self._universes: dict = {}
        self._excl_recent = None
        self._excl_expected: dict = {}

    # -------------------------------------------------------------------- inputs at the previous close

    def ret_n(self, t: int, j: np.ndarray, n: int) -> np.ndarray:
        j = np.atleast_1d(np.asarray(j, np.int64))
        out = np.full(len(j), np.nan)
        if t - n < 0:
            return out
        base = self.prev_bar[t - n, j]
        ok = (base >= 0) & self.has[t, j]
        out[ok] = self.adj[t, j[ok]] / self.adj[base[ok], j[ok]] - 1.0
        return out

    def risk_unit(self, t: int, j: np.ndarray) -> np.ndarray:
        """R = max(sigma_20, 0.25 x ATR_14 / previous close) x sqrt(5), as a fraction (NaN if neither exists)."""
        j = np.atleast_1d(np.asarray(j, np.int64))
        sig = self.sigma20[t, j].astype(np.float64)
        floor = ATR_FLOOR * self.atr14[t, j].astype(np.float64) / self.ds.close[t, j].astype(np.float64)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            return np.fmax(sig, floor) * math.sqrt(R_HOLD_SESSIONS)

    def universe(self, g: int) -> Universe:
        cached = self._universes.get(g)
        if cached is not None:
            return cached
        p = g - self.off
        t = p - 1
        if t < 0 or p >= self.S:
            raise ValueError("entry session outside the data window")
        ds = self.ds
        cand = np.flatnonzero(ds.cs_ok[t] & (ds.cik[t] > 0) & self.has[t])
        ciks = ds.cik[t, cand]
        med = np.nan_to_num(self.med20[t, cand].astype(np.float64), nan=-1.0)
        order = np.lexsort((cand, -med, ciks))
        cand, ciks, med = cand[order], ciks[order], med[order]
        head = np.ones(len(cand), bool)
        head[1:] = ciks[1:] != ciks[:-1]
        j, ciks, med = cand[head], ciks[head], med[head]
        price = ds.close[t, j].astype(np.float64)
        hist = self.cum[p, j]
        ret21 = self.ret_n(t, j, RET_WINDOW)
        no_edgar = np.array([int(c) not in self.ds.sic for c in ciks], bool)
        fails = (("no_edgar_submissions", no_edgar), ("price_below_5", price < MIN_PRICE),
                 ("median_dollar_volume_below_5M", med < MIN_MEDIAN_DOLLAR_VOLUME),
                 ("history_below_22_bars", hist < MIN_HISTORY), ("no_21_session_return", ~np.isfinite(ret21)))
        keep = np.ones(len(j), bool)
        reasons = {}
        for name, bad in fails:
            for i in np.flatnonzero(bad & keep):
                reasons[int(ciks[i])] = name
            keep &= ~bad
        j, ciks, med, price, ret21, hist = j[keep], ciks[keep], med[keep], price[keep], ret21[keep], hist[keep]
        q = [0.2, 0.4, 0.6, 0.8]
        bp_dv = np.quantile(med, q) if len(j) >= 5 else np.empty(0)
        bp_ret = np.quantile(ret21, q) if len(j) >= 5 else np.empty(0)
        ret252 = np.full(len(j), np.nan)
        long_ok = hist >= T2_WINDOW + 1
        if long_ok.any():
            ret252[long_ok] = self.ret_n(t, j[long_ok], T2_WINDOW)
        finite = ret252[np.isfinite(ret252)]
        t2 = tuple(float(x) for x in np.quantile(finite, [2 / 3, 0.8, 0.9])) if len(finite) >= 10 else None
        sic = [self.sic_of.get(int(c), (-1, -1)) for c in ciks]
        u = Universe(g=g, j=j, cik=ciks, kidx=np.array([self.cik_index[int(c)] for c in ciks], np.int64),
                     sic2=np.array([s[0] for s in sic], np.int64), sic1=np.array([s[1] for s in sic], np.int64),
                     med=med, price=price, ret21=ret21,
                     dvq=np.searchsorted(bp_dv, med, "right"), rq=np.searchsorted(bp_ret, ret21, "right"),
                     bp_dv=bp_dv, bp_ret=bp_ret, ret252=ret252, t2_thresholds=t2,
                     pos={int(c): i for i, c in enumerate(ciks)}, reasons=reasons)
        self._universes[g] = u
        return u

    # -------------------------------------------------------------------- exclusion masks (decision-time filings)

    def excl_recent(self) -> np.ndarray:
        """[session, CIK]: an item 2.02 8-K accepted from the close of session entry-11 to the decision."""
        if self._excl_recent is None:
            m = np.zeros((self.S, self.K), bool)
            for cik, fd in self.fd.items():
                k = self.cik_index.get(cik)
                if k is None:
                    continue
                lo = np.maximum(fd["s0"] - self.off, 0)
                hi = np.minimum(fd["react"] + RECENT_FILING_SESSIONS - self.off, self.S - 1)
                for a, b in zip(lo, hi):
                    if a <= b:
                        m[a:b + 1, k] = True
            self._excl_recent = m
        return self._excl_recent

    def excl_expected(self, lag: int, mode: str) -> np.ndarray:
        """[session, CIK]: an anchor known at the decision gives an expected date in [entry-10, exit+6] sessions."""
        key = (lag, mode)
        if key not in self._excl_expected:
            m = np.zeros((self.S, self.K), bool)
            for cik, f in self.ds.filings.items():
                k = self.cik_index.get(cik)
                if k is None:
                    continue
                kill = f.kill[mode]
                for i, e in enumerate(self.fd[cik]["E"]):
                    lo = max(int(e) - lag - CONTROL_SESSIONS_AFTER, self.off)
                    hi = min(int(e) + CONTROL_SESSIONS_BEFORE, self.last_g)
                    if lo > hi:
                        continue
                    gs = np.arange(lo, hi + 1)
                    dec = self.cal.dec_ms[gs]
                    ok = (f.acc[i] < dec) & (dec <= kill[i])
                    m[gs[ok] - self.off, k] = True
            self._excl_expected[key] = m
        return self._excl_expected[key]

    # -------------------------------------------------------------------- events

    def candidate_events(self, lag: int = ENTRY_LAG, mode: str = "first") -> tuple[list[dict], Counter]:
        if lag < 1:
            raise ValueError("entry must come before the exit (entry lag >= 1 session)")
        cal, counts, rows = self.cal, Counter(), []
        for cik in sorted(self.ds.filings):
            f = self.ds.filings[cik]
            kill = f.kill[mode]
            for anchor in np.unique(f.rd):
                anchor = int(anchor)
                x_g = int(np.searchsorted(cal.ord, anchor + EXPECTED_DAYS, "left")) - 1
                e_g = x_g - lag
                if x_g > self.last_g or e_g < self.off:
                    counts["anchor_dates_outside_window"] += 1
                    continue
                decision = int(cal.dec_ms[e_g])
                same = f.rd == anchor
                if not np.any((f.acc[same] < decision) & (decision <= kill[same])):
                    counts["not_cluster_anchor_at_decision"] += 1
                    continue
                if not x_g > e_g:
                    raise AssertionError("exit before entry")
                row = {"cik": int(cik), "anchor": anchor, "E_g": x_g + 1, "x_g": x_g, "e_g": e_g, "decision_ms": decision,
                       "lag": lag, "mode": mode}
                if e_g - self.off < MIN_HISTORY:
                    row["status"] = "before_history"
                elif not is_regular(anchors_at(f, decision, mode), int(cal.ord[e_g]), anchor):
                    row["status"] = "irregular_reporter"
                else:
                    u = self.universe(e_g)
                    i = u.pos.get(int(cik))
                    if i is None:
                        row["status"] = "not_in_universe:" + u.reasons.get(int(cik), "no_cs_class_with_previous_bar")
                    elif np.any((f.rd >= anchor + SKIP_REPORT_DAYS) & (f.acc < decision)):
                        row["status"] = "skipped_known_release"
                    else:
                        row["status"] = "selected"
                        self._decision_fields(row, u, i)
                row["decision_status"] = row["status"]        # fixed at the decision; fills may change `status`
                rows.append(row)
        return rows, counts

    def _decision_fields(self, row: dict, u: Universe, i: int) -> None:
        t = row["e_g"] - self.off - 1
        j = int(u.j[i])
        thr, r252 = u.t2_thresholds, u.ret252[i]
        t2 = ({"tercile": bool(r252 >= thr[0]), "quintile": bool(r252 >= thr[1]), "decile": bool(r252 >= thr[2])}
              if thr is not None and np.isfinite(r252) else None)
        row.update(j=j, ticker=self.ds.tickers[j], prev_close=float(u.price[i]), med20=float(u.med[i]),
                   cost_bps_side=float(cost_bps_side(u.med[i])), R=float(self.risk_unit(t, np.array([j]))[0]),
                   sic2=int(u.sic2[i]), sic1=int(u.sic1[i]), dvq=int(u.dvq[i]), rq=int(u.rq[i]),
                   ret21=float(u.ret21[i]), t2=t2)

    def select_controls(self, g: int, lag: int, mode: str, cik0: int, sic2: int, sic1: int, dvq: int, rq: int,
                        key: tuple) -> tuple[list[tuple[int, int]], str]:
        u = self.universe(g)
        if not len(u.j):
            return [], "unmatched"
        p = g - self.off
        blocked = self.excl_expected(lag, mode)[p] | self.excl_recent()[p]
        avail = (u.cik != cik0) & ~blocked[u.kidx] & (u.dvq == dvq) & (u.rq == rq)
        levels = []
        if sic2 >= 0:
            levels.append(("sic2", avail & (u.sic2 == sic2)))
        if sic1 >= 0:
            levels.append(("sic1", avail & (u.sic1 == sic1)))
        levels.append(("none", avail))
        for name, mask in levels:
            cand = np.flatnonzero(mask)
            if len(cand) >= N_CONTROLS or name == "none":
                if not len(cand):
                    return [], "unmatched"
                pick = np.sort(_rng(key).choice(cand, size=min(N_CONTROLS, len(cand)), replace=False))
                return [(int(u.cik[i]), int(u.j[i])) for i in pick], name
        raise AssertionError("unreachable")

    def hold_returns(self, j, pe, px, limit) -> dict:
        """Close-to-close return with split factors and cash dividends in (entry, exit]. A missing exit bar exits at the
        next close before `limit` (halt) or else at the last close (delisting)."""
        j, pe, px, limit = (np.asarray(a, np.int64) for a in (j, pe, px, limit))
        if np.any(px <= pe):
            raise ValueError("exit must come after entry")
        filled = self.has[pe, j]
        has_x = self.has[px, j]
        nxt, prv = self.next_bar[px, j], self.prev_bar[px, j]
        later = nxt < limit
        exit_p = np.where(has_x, px, np.where(later, nxt, prv))
        exit_p = np.where(filled, exit_p, pe)
        inside = self.cum[px + 1, j] - self.cum[pe, j]
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            gross = (self.adj[exit_p, j] + self.ds.div_cum[exit_p, j] - self.ds.div_cum[pe, j]) / self.adj[pe, j] - 1.0
        return {"gross": np.where(filled, gross, np.nan), "filled": filled, "exit_p": np.where(filled, exit_p, -1),
                "halt": filled & ~has_x & later, "delist": filled & ~has_x & ~later,
                "gap": filled & has_x & (inside < px - pe + 1)}

    def measure(self, events: list[dict], exits_g, limit_p=None) -> dict:
        """Event and control returns for `events` (each with j, e_g, controls, cost_bps_side) at the given exits."""
        n = len(events)
        j = np.array([r["j"] for r in events], np.int64)
        pe = np.array([r["e_g"] for r in events], np.int64) - self.off
        px = np.asarray(exits_g, np.int64) - self.off
        limit = np.full(n, self.S, np.int64) if limit_p is None else np.asarray(limit_p, np.int64)
        ev = self.hold_returns(j, pe, px, limit)
        owner = np.array([i for i, r in enumerate(events) for _ in r["controls"]], np.int64)
        cj = np.array([c[1] for r in events for c in r["controls"]], np.int64)
        if len(cj):
            ctrl = self.hold_returns(cj, pe[owner], px[owner], limit[owner])
        else:
            ctrl = {k: np.empty(0, bool) for k in ("filled", "halt", "delist", "gap")}
            ctrl["gross"], ctrl["exit_p"] = np.empty(0), np.empty(0, np.int64)
        ok = np.isfinite(ctrl["gross"])
        sums = np.bincount(owner[ok], weights=ctrl["gross"][ok], minlength=n)
        cnt = np.bincount(owner[ok], minlength=n)
        ctrl_mean = np.where(cnt > 0, sums / np.maximum(cnt, 1), np.nan)
        net = ev["gross"] - 2.0 * np.array([r["cost_bps_side"] for r in events]) / 1e4
        last_exit = np.array(ev["exit_p"], np.int64)        # latest filled exit, event or control (-1 = none; I37)
        np.maximum.at(last_exit, owner, np.asarray(ctrl["exit_p"], np.int64))
        return {"ev": ev, "ctrl": ctrl, "owner": owner, "ctrl_mean": ctrl_mean, "ctrl_filled": cnt, "net": net,
                "abn_gross": ev["gross"] - ctrl_mean, "abn_net": net - ctrl_mean, "last_exit_p": last_exit}

    def announced(self, cik: int, decision: int, x_g: int) -> bool:
        """Item 2.02 8-K accepted at or after the decision with report date on or before the exit session."""
        f = self.ds.filings.get(cik)
        return bool(f is not None and np.any((f.acc >= decision) & (f.rd <= self.cal.ord[x_g])))

    def contamination_timing(self, r: dict) -> str:
        """I28 (report-only): the earliest acceptance that sets the contamination flag, against the scheduled exit
        session's close (16:00 ET, 13:00 on early closes)."""
        f = self.ds.filings[r["cik"]]
        hit = (f.acc >= r["decision_ms"]) & (f.rd <= self.cal.ord[r["x_g"]])
        first = int(f.acc[hit].min())
        return "at_or_before_exit_close" if first <= int(self.cal.close_ms[r["x_g"]]) else "after_exit_close"

    def fallback_used(self, r: dict) -> bool:
        """I27: a filing with the 17:30 ET filing-date fallback fixed the anchor (report date A, accepted before the
        decision), fired the skip rule or set the contamination flag of this event."""
        f = self.ds.filings[r["cik"]]
        if not f.fb.any():
            return False
        dec = r["decision_ms"]
        used = (f.rd == r["anchor"]) & (f.acc < dec)
        if r["decision_status"] in ("selected", "skipped_known_release"):
            used |= (f.rd >= r["anchor"] + SKIP_REPORT_DAYS) & (f.acc < dec)
        if r.get("contaminated"):
            used |= (f.acc >= dec) & (f.rd <= self.cal.ord[r["x_g"]])
        return bool(np.any(used & f.fb))

    def _flag_fallback(self, rows: list[dict]) -> list[dict]:
        for r in rows:
            r["fallback_acceptance_used"] = self.fallback_used(r)
        return rows

    def evaluate(self, lag: int = ENTRY_LAG, mode: str = "first", *, twins: bool = True,
                 n_twins: int = N_TWINS) -> tuple[list[dict], Counter]:
        rows, funnel = self.candidate_events(lag, mode)
        sel = [r for r in rows if r["status"] == "selected"]
        for r in sel:
            r["controls"], r["match_level"] = self.select_controls(
                r["e_g"], lag, mode, r["cik"], r["sic2"], r["sic1"], r["dvq"], r["rq"],
                (1, lag, MODE_CODE[mode], r["cik"], r["e_g"]))
        if not sel:
            return self._flag_fallback(rows), funnel
        m = self.measure(sel, [r["x_g"] for r in sel])
        ev, ctrl, owner = m["ev"], m["ctrl"], m["owner"]
        for i, r in enumerate(sel):
            mine = owner == i
            r.update(filled=bool(ev["filled"][i]), gross=float(ev["gross"][i]), net=float(m["net"][i]),
                     exit_p=int(ev["exit_p"][i]), last_exit_p=max(int(m["last_exit_p"][i]), r["x_g"] - self.off),
                     halt=bool(ev["halt"][i]), delist=bool(ev["delist"][i]),
                     gap=bool(ev["gap"][i]), control_mean=float(m["ctrl_mean"][i]),
                     controls_filled=int(m["ctrl_filled"][i]), abn_gross=float(m["abn_gross"][i]),
                     abn_net=float(m["abn_net"][i]),
                     control_flags={k: int(ctrl[k][mine].sum()) for k in ("halt", "delist", "gap")},
                     controls_unfilled=int((~ctrl["filled"][mine]).sum()),
                     controls_announced=sum(self.announced(c, r["decision_ms"], r["x_g"]) for c, _ in r["controls"]))
            if not r["filled"]:
                r["status"] = "no_entry_bar"
            elif not r["controls"]:
                r["status"] = "unmatched"
                r["unmatched_reason"] = "no_candidate"
            elif not np.isfinite(r["control_mean"]):
                r["status"] = "unmatched"
                r["unmatched_reason"] = "controls_unfilled"
            else:
                r["status"] = "in_sample"
            if r["filled"]:
                r["contaminated"] = self.announced(r["cik"], r["decision_ms"], r["x_g"])
                r["contamination_acceptance"] = self.contamination_timing(r) if r["contaminated"] else ""
        if twins:
            for r in sel:
                if r["status"] == "in_sample":
                    self._twins(r, lag, mode, n_twins)
        return self._flag_fallback(rows), funnel

    # -------------------------------------------------------------------- twins

    def draw_twins(self, cik: int, j: int, e_g: int, decision: int, lag: int, mode: str, n_twins: int) -> list[int]:
        cand = np.arange(self.off + MIN_HISTORY, e_g, dtype=np.int64)
        if not len(cand):
            return []
        p = cand - self.off
        ok = (self.cum[p, j] >= MIN_HISTORY) & self.has[p - 1, j] & (self.ds.cik[p - 1, j] == cik)
        f, fd = self.ds.filings[cik], self.fd[cik]
        known = f.acc < decision
        expected = np.searchsorted(self.cal.ord, anchors_at(f, decision, mode) + EXPECTED_DAYS, "left")
        rel = np.unique(np.concatenate([fd["react"][known], fd["rd_sess"][known], expected]))
        if len(rel):
            near = (cand[:, None] >= rel[None, :] - lag - TWIN_RELEASE_GAP) & (cand[:, None] <= rel[None, :] + TWIN_RELEASE_GAP)
            ok &= ~near.any(axis=1)
        ok &= cand + lag < e_g
        pool = cand[ok]
        k = min(n_twins, len(pool))
        if not k:
            return []
        return sorted(int(x) for x in _rng((2, lag, MODE_CODE[mode], cik, e_g)).choice(pool, size=k, replace=False))

    def _twins(self, r: dict, lag: int, mode: str, n_twins: int) -> None:
        cik, j = r["cik"], r["j"]
        draws = self.draw_twins(cik, j, r["e_g"], r["decision_ms"], lag, mode, n_twins)
        twins = []
        for te in draws:
            t = te - self.off - 1
            med = float(self.med20[t, j])
            ret21 = float(self.ret_n(t, np.array([j]), RET_WINDOW)[0])
            u = self.universe(te)
            dvq = int(np.searchsorted(u.bp_dv, med, "right"))
            rq = int(np.searchsorted(u.bp_ret, ret21, "right")) if np.isfinite(ret21) else -1
            controls, level = self.select_controls(te, lag, mode, cik, r["sic2"], r["sic1"], dvq, rq,
                                                   (3, lag, MODE_CODE[mode], cik, r["e_g"], te))
            twins.append({"j": j, "e_g": te, "controls": controls, "cost_bps_side": float(cost_bps_side(med)),
                          "match_level": level})
        r["twin_entries_g"] = draws
        if not twins:
            r.update(twins=[], twins_valid=0, twin_abn_mean=float("nan"), event_minus_twin=float("nan"))
            return
        m = self.measure(twins, [tw["e_g"] + lag for tw in twins], limit_p=np.full(len(twins), r["e_g"] - self.off))
        abn = m["abn_net"]
        r["twins"] = [{"entry_g": tw["e_g"], "abn_net": float(a), "filled": bool(f), "match_level": tw["match_level"],
                       "controls": [c for c, _ in tw["controls"]]}
                      for tw, a, f in zip(twins, abn, m["ev"]["filled"])]
        valid = np.isfinite(abn)
        r["twins_valid"] = int(valid.sum())
        r["twin_abn_mean"] = float(abn[valid].mean()) if valid.any() else float("nan")
        r["event_minus_twin"] = r["abn_net"] - r["twin_abn_mean"] if valid.any() else float("nan")

    # -------------------------------------------------------------------- report-only exits

    def actual_release_exit(self, r: dict) -> tuple[int | None, str]:
        f = self.ds.filings[r["cik"]]
        later = f.rd[f.rd >= r["anchor"] + SKIP_REPORT_DAYS]
        if not len(later):
            return None, "no_release_in_data"
        x_v = int(np.searchsorted(self.cal.ord, int(later.min()), "left")) - 1   # last close before 00:00 ET
        if x_v <= r["e_g"]:
            return None, "release_on_or_before_entry"
        if x_v > self.last_g:
            return None, "release_after_data"
        return x_v, "ok"

    def e_close_exit(self, r: dict) -> tuple[int | None, str]:
        f = self.ds.filings[r["cik"]]
        same = np.flatnonzero(f.rd == r["anchor"])
        first = same[np.argmin(f.acc[same])]
        if f.tod[first] < 16 * 60:
            return r["x_g"], "primary_exit"
        if r["E_g"] > self.last_g:
            return None, "E_after_data"
        return r["E_g"], "E_close"


# ------------------------------------------------------------------------------------------------ statistics


def cluster_codes(labels) -> tuple[np.ndarray, int]:
    uniq, codes = np.unique(np.asarray(labels), return_inverse=True)
    return codes.astype(np.int64), len(uniq)


def cr1_mean(y, labels) -> dict:
    """Mean with an entry-month clustered CR1 standard error: G/(G-1) x (N-1)/(N-K), K = 1."""
    y = np.asarray(y, np.float64)
    n = len(y)
    if not n:
        return {"n": 0, "clusters": 0, "mean": None, "se": None, "t": None}
    codes, G = cluster_codes(labels)
    mean = float(y.mean())
    if G < 2:
        return {"n": n, "clusters": G, "mean": mean, "se": None, "t": None}
    s = np.bincount(codes, weights=y - mean, minlength=G)
    se = math.sqrt(G / (G - 1) * (n - 1) / (n - 1) * float(s @ s)) / n
    return {"n": n, "clusters": G, "mean": mean, "se": se, "t": mean / se if se > 0 else None}


def wild_cluster_bootstrap_p(y, labels, draws: int = BOOT_DRAWS, seed: int = SEED) -> dict:
    """One-sided (H1: mean > 0) wild cluster bootstrap-t with the null imposed and Webb 6-point weights."""
    y = np.asarray(y, np.float64)
    base = cr1_mean(y, labels)
    if base["t"] is None:
        return {**base, "p": None, "draws": draws}
    codes, G = cluster_codes(labels)
    n = len(y)
    Y = np.bincount(codes, weights=y, minlength=G)
    ng = np.bincount(codes, minlength=G)
    w = WEBB[np.random.default_rng(seed).integers(0, 6, size=(draws, G))]
    mu = (w * Y).sum(axis=1) / n
    s = w * Y - ng[None, :] * mu[:, None]
    se = np.sqrt(G / (G - 1) * (s * s).sum(axis=1)) / n
    with np.errstate(divide="ignore", invalid="ignore"):
        tb = mu / se
    tb = np.where(np.isfinite(tb), tb, -np.inf)
    p = (1 + int(np.count_nonzero(tb >= base["t"]))) / (draws + 1)
    return {**base, "p": p, "draws": draws}


def _r(x, k: int = 2):
    return None if x is None or not np.isfinite(x) else round(float(x), k)


def sample_summary(y_frac, months, draws: int = BOOT_DRAWS) -> dict:
    y = np.asarray(y_frac, np.float64) * 1e4
    if not len(y):
        return {"n": 0, "entry_month_clusters": 0, "mean_bps": None, "bootstrap_p_one_sided": None}
    b = wild_cluster_bootstrap_p(y, months, draws)
    sd = float(y.std(ddof=1)) if len(y) > 1 else float("nan")
    return {"n": len(y), "entry_month_clusters": b["clusters"], "mean_bps": _r(b["mean"]), "sd_bps": _r(sd),
            "median_bps": _r(float(np.median(y))), "se_cr1_bps": _r(b["se"]), "cr1_t": _r(b["t"], 3),
            "bootstrap_p_one_sided": _r(b["p"], 4), "share_positive": _r(float((y > 0).mean()), 3)}


def sharpe(y) -> float:
    y = np.asarray(y, np.float64)
    if len(y) < 2:
        return float("nan")
    sd = y.std(ddof=1)
    return float(y.mean() / sd) if sd > 0 else float("nan")


def season_table(y_frac, seasons) -> dict:
    by: dict = defaultdict(list)
    for v, s in zip(y_frac, seasons):
        by[s].append(v)
    table = {s: {"n": len(v), "mean_net_abnormal_bps": _r(float(np.mean(v)) * 1e4)} for s, v in sorted(by.items())}
    qual = [s for s, v in table.items() if v["n"] >= SEASON_MIN_EVENTS]
    pos = [s for s in qual if (table[s]["mean_net_abnormal_bps"] or 0) > 0]
    return {"by_season_abnormal": table, "seasons_with_30_plus": len(qual), "positive_of_those": len(pos),
            "passes_two_thirds": bool(qual) and 3 * len(pos) >= 2 * len(qual)}


def verdict(n: int, clusters: int, mean_bps, p, emt_mean_bps, seasons_ok: bool, mde_bps: float) -> tuple[str, list[str]]:
    if n < MIN_EVENTS or clusters < MIN_CLUSTERS:
        return "INSUFFICIENT_SAMPLE", []
    if (mean_bps is not None and mean_bps > 0 and p is not None and p < ALPHA and emt_mean_bps is not None
            and emt_mean_bps > 0 and seasons_ok):
        return "DISCOVERY_SUPPORTED", []
    return "NOT_SUPPORTED", (["UNDERPOWERED"] if mde_bps > UNDERPOWERED_ABOVE_BPS else [])


# ------------------------------------------------------------------------------------------------ study


def _season(d: date) -> str:
    return f"{d.year}-Q{(d.month - 1) // 3 + 1}"


def _month(d: date) -> str:
    return d.strftime("%Y-%m")


def shares_at(risk: float, R, price, med20) -> tuple[np.ndarray, np.ndarray]:
    """(wanted, held) shares: wanted = floor(risk / (R x previous close)); held = min(wanted, floor(1% x median
    20-session dollar volume / previous close)) (I20, I32). Used by sizing and the ledger alike."""
    R, price, med20 = (np.asarray(x, np.float64) for x in (R, price, med20))
    want = np.floor(risk / (R * price))
    return want, np.minimum(want, np.floor(DOLLAR_VOLUME_CAP * med20 / price))


def sizing(eng: Engine, rows: list[dict]) -> dict:
    """Shares, notional, the 1%-of-dollar-volume cap and concurrent capital at each risk level (no return figure
    except control-netted dollars, which are not tradable P&L)."""
    rows = [r for r in rows if np.isfinite(r.get("R", np.nan)) and r["R"] > 0]
    out = {"basis": "shares = floor(risk / (R x previous close)), capped at floor(1% x median 20-session dollar volume "
                    "/ previous close); notional at the previous close; capital open from entry close to exit close",
           "events_with_R": len(rows),
           "note_not_tradable": "mean_net_abnormal_usd_per_trade_not_tradable is abnormal (control-netted) return x "
                                "notional; an unhedged long earns the raw return, not the abnormal one, so it is not "
                                "tradable P&L"}
    if not rows:
        return out
    price = np.array([r["prev_close"] for r in rows])
    R = np.array([r["R"] for r in rows])
    med20 = np.array([r["med20"] for r in rows])
    abn = np.array([r["abn_net"] for r in rows])
    pe = np.array([r["e_g"] - eng.off for r in rows])
    px = np.array([r["exit_p"] for r in rows])
    days = eng.cal.data_days()
    for risk in RISK_LEVELS_USD:
        want, shares = shares_at(risk, R, price, med20)
        notional = shares * price
        open_cap = np.zeros(eng.S + 1)
        np.add.at(open_cap, pe, notional)
        np.add.at(open_cap, px, -notional)
        level = np.cumsum(open_cap)[:eng.S]
        count = np.zeros(eng.S + 1)
        np.add.at(count, pe, 1)
        np.add.at(count, px, -1)
        held = np.cumsum(count)[:eng.S]
        busy = level[held > 0]
        peaks: dict = defaultdict(float)
        for d, v in zip(days, level):
            peaks[_season(d)] = max(peaks[_season(d)], float(v))
        out[f"risk_{int(risk)}"] = {
            "median_shares": _r(float(np.median(shares)), 0), "zero_share_events": int((shares == 0).sum()),
            "capped_by_1pct_dollar_volume": int((want > shares).sum()),
            "median_notional_usd": _r(float(np.median(notional)), 0), "p95_notional_usd": _r(float(np.quantile(notional, 0.95)), 0),
            "max_notional_usd": _r(float(notional.max()), 0),
            "concurrent_capital_max_usd": _r(float(level.max()), 0),
            "concurrent_capital_p95_usd": _r(float(np.quantile(busy, 0.95)) if len(busy) else 0.0, 0),
            "concurrent_capital_median_usd": _r(float(np.median(busy)) if len(busy) else 0.0, 0),
            "max_concurrent_positions": int(held.max()),
            "peak_capital_by_season_usd": {k: _r(v, 0) for k, v in sorted(peaks.items()) if v > 0},
            "mean_net_abnormal_usd_per_trade_not_tradable": _r(float(np.mean(abn * notional)), 2)}
    return out


def _subset_summary(rows: list[dict], key, draws: int) -> dict:
    y = [key(r) for r in rows]
    keep = [(v, r) for v, r in zip(y, rows) if v is not None and np.isfinite(v)]
    return sample_summary([v for v, _ in keep], [_month(r["entry_date"]) for _, r in keep], draws)


def sensitivities(eng: Engine, rows: list[dict], draws: int) -> dict:
    """Report-only figures (never promotable). Abnormal (control-netted) only."""
    base = [r for r in rows if r["status"] == "in_sample"]
    out: dict = {"report_only": True, "note": "never promotable; the verdict uses the frozen T1 setting only; any later "
                                              "use is a new, counted trial on new data"}
    for name, getter in (("actual_release_exit", eng.actual_release_exit), ("E_close_after_close_anchor", eng.e_close_exit)):
        reasons, keep, exits = Counter(), [], []
        for r in base:
            x_v, why = getter(r)
            reasons[why] += 1
            if x_v is not None:
                keep.append(r)
                exits.append(x_v)
        summary = {"counts": dict(reasons)}
        if keep:
            m = eng.measure(keep, exits)
            ok = np.isfinite(m["abn_net"])
            summary.update(sample_summary(m["abn_net"][ok], [_month(r["entry_date"]) for r, o in zip(keep, ok) if o], draws))
        out[name] = summary
    for name, lag, mode in (("entry_lag_3", 3, "first"), ("entry_lag_10", 10, "first"), ("anchor_last_in_cluster", ENTRY_LAG, "last")):
        vrows, funnel = eng.evaluate(lag, mode, twins=False)
        for r in vrows:
            r["entry_date"] = eng.cal.day(r["e_g"])
        ins = [r for r in vrows if r["status"] == "in_sample"]
        out[name] = {**_subset_summary(ins, lambda r: r["abn_net"], draws),
                     "status_counts": dict(Counter(r["status"].split(":")[0] for r in vrows))}
    out["costs_2x"] = _subset_summary(base, lambda r: r["abn_net"] - 2.0 * r["cost_bps_side"] / 1e4, draws)
    out["previous_dollar_volume_25M_plus"] = _subset_summary([r for r in base if r["med20"] >= 25e6],
                                                             lambda r: r["abn_net"], draws)
    for label in ("quintile", "decile", "tercile"):
        sub = [r for r in base if r.get("t2") and r["t2"][label]]
        out[f"T2_top_{label}_252_session_return"] = _subset_summary(sub, lambda r: r["abn_net"], draws)
    out["T2_events_with_252_session_history"] = sum(1 for r in base if r.get("t2") is not None)
    return out


def control_cleanliness(ds: Dataset, ins: list[dict]) -> dict:
    """D-F7 (report-only): kept controls that no exclusion rule can ever remove, and CS reference rows without a CIK."""
    kept = [c for r in ins for c, _ in r["controls"]]
    never = [c for c in kept if c not in ds.filings]
    by_snapshot = {}
    for sd, c in sorted(ds.reference_counts.items()):
        by_snapshot[sd] = {**c, "share_without_cik": _r(c["cs_rows_without_cik"] / c["cs_rows"]
                                                         if c["cs_rows"] else None, 4),
                           "share_xnys_xnas_xase_without_cik": _r(c["cs_rows_xnys_xnas_xase_without_cik"]
                                                                  / c["cs_rows_xnys_xnas_xase"]
                                                                  if c["cs_rows_xnys_xnas_xase"] else None, 4)}
    return {"report_only": True,
            "never_excludable_basis": "kept controls of in-sample events whose CIK has no item 2.02 8-K accepted in the "
                                      "EDGAR window (for example 6-K/40-F filers listed as CS, or firms announcing "
                                      "under item 7.01): neither exclusion rule nor controls_announced can see them",
            "kept_controls": len(kept), "never_excludable_controls": len(never),
            "never_excludable_share": _r(len(never) / len(kept) if kept else None, 4),
            "never_excludable_unique_ciks": len(set(never)),
            "cs_reference_rows_without_cik_by_snapshot": by_snapshot}


def possible_renames(eng: Engine, rows: list[dict]) -> dict:
    """D-RENAME (report-only): delisted events whose CIK appears under another ticker in a later reference snapshot."""
    snaps = np.asarray(eng.ds.snapshot_pos, np.int64)
    delisted = [r for r in rows if r.get("filled") and r.get("delist")]
    hits = 0
    for r in delisted:
        later = snaps[snaps > r["exit_p"]]
        if not len(later):
            continue
        same = eng.ds.cik[later] == r["cik"]
        same[:, r["j"]] = False
        hits += bool(same.any())
    return {"report_only": True,
            "basis": "a delisting is the last close with no later bar of that ticker; a rename shows as a delisting "
                     "when the CIK reappears under another ticker in a reference snapshot dated after that close",
            "delisted_events": len(delisted), "possible_renames": hits}


def raw_hidden(eng: Engine, r: dict, cutoff: date | None) -> bool:
    """Index-information rule (I33, I37): an event's raw (not control-netted) figures are hidden when it was entered
    on or after `cutoff`, or when the hold of the event or of any of its controls ends on or after it (the latest
    actual exit, halts included; the scheduled exit when later or nothing filled). None = nothing hidden."""
    if cutoff is None:
        return False
    if r["entry_date"] >= cutoff:
        return True
    last = max(int(r.get("last_exit_p", -1)), r["x_g"] - eng.off)
    return eng.cal.day(last + eng.off) >= cutoff


def _report_only(stage: str, fn, *args):
    """A report-only block (I40): its exception never stops the primary result. The slot keeps the stage and the
    exception class only, never the message (it could carry a return)."""
    try:
        return fn(*args)
    except Exception as exc:
        return {"report_only": True, "error_stage": stage, "error_class": type(exc).__name__}


def primary_study(ds: Dataset, *, mde_bps: float, draws: int = BOOT_DRAWS, n_twins: int = N_TWINS,
                  index_cutoff: date = INDEX_CUTOFF) -> dict:
    """The single T1 evaluation: everything the verdict and RESULT need, and no report-only sensitivity (I35).

    Returns {'result', 'controls_twins', 'ledger', 'engine', 'rows'}. The caller writes the first three, then may pass
    'engine' and 'rows' to sensitivities()."""
    eng = Engine(ds)
    rows, funnel = eng.evaluate(ENTRY_LAG, "first", twins=True, n_twins=n_twins)
    cal = eng.cal
    for r in rows:
        r["entry_date"] = cal.day(r["e_g"])
    ins = [r for r in rows if r["status"] == "in_sample"]
    filled = [r for r in rows if r.get("filled")]
    y = np.array([r["abn_net"] for r in ins])
    months = [_month(r["entry_date"]) for r in ins]
    primary = sample_summary(y, months, draws)
    cost_rt = np.array([2.0 * r["cost_bps_side"] / 1e4 for r in ins])
    s1, s2 = sharpe(y), sharpe(y - cost_rt)
    fragile = (not np.isfinite(s1)) or s1 <= 0 or (s1 - s2) / s1 > FRAGILE_DROP
    seasons = season_table(y, [_season(r["entry_date"]) for r in ins])
    paired = [r for r in ins if np.isfinite(r.get("event_minus_twin", np.nan))]
    emt = _subset_summary(paired, lambda r: r["event_minus_twin"], draws)
    twin_mean = _subset_summary(paired, lambda r: r["twin_abn_mean"], draws)
    r_rows = [r for r in ins if np.isfinite(r["R"]) and r["R"] > 0]
    r_stats = _subset_summary(r_rows, lambda r: r["abn_net"] / r["R"] / 1e4, draws)   # in R, not bps
    r_stats = {k.replace("_bps", "_R"): v for k, v in r_stats.items()}
    name, labels = verdict(primary["n"], primary["entry_month_clusters"], primary["mean_bps"],
                           primary["bootstrap_p_one_sided"], emt["mean_bps"], seasons["passes_two_thirds"], mde_bps)
    if fragile:
        labels = labels + ["cost-fragile"]
    status = Counter(r["status"].split(":")[0] for r in rows)
    not_in = Counter(r["status"].split(":", 1)[1] for r in rows if r["status"].startswith("not_in_universe"))
    controls = [c for r in rows if r.get("filled") for c in r["controls"]]
    ctrl_unfilled = sum(r["controls_unfilled"] for r in filled)
    ctrl_ann = sum(r["controls_announced"] for r in ins)
    ctrl_kept = sum(len(r["controls"]) for r in ins)
    twins_all = [tw for r in ins for tw in r.get("twins", [])]
    counts = {
        "anchor_dates_outside_window": funnel["anchor_dates_outside_window"],
        "not_cluster_anchor_at_decision": funnel["not_cluster_anchor_at_decision"],
        "candidate_events": len(rows), "status": dict(status), "not_in_universe_by_reason": dict(not_in),
        "skipped_known_release": status["skipped_known_release"],
        "selected_at_decision": sum(1 for r in rows if "controls" in r), "no_entry_bar": status["no_entry_bar"],
        "filled": len(filled), "unmatched": status["unmatched"],
        "unmatched_by_reason": dict(Counter(r.get("unmatched_reason") for r in rows if r["status"] == "unmatched")),
        "in_sample": len(ins),
        "contaminated_held_through_release": sum(1 for r in ins if r["contaminated"]),
        "contamination_share_in_sample": _r(np.mean([r["contaminated"] for r in ins]) if ins else None, 4),
        "contaminated_accepted_at_or_before_exit_close": sum(
            1 for r in ins if r.get("contamination_acceptance") == "at_or_before_exit_close"),
        "contaminated_accepted_after_exit_close": sum(
            1 for r in ins if r.get("contamination_acceptance") == "after_exit_close"),
        "halts": sum(1 for r in filled if r["halt"]), "delistings": sum(1 for r in filled if r["delist"]),
        "missing_bar_inside_hold": sum(1 for r in filled if r["gap"]),
        "R_undefined": sum(1 for r in ins if not (np.isfinite(r["R"]) and r["R"] > 0)),
        "cost_tier_bps_side": dict(Counter(str(int(r["cost_bps_side"])) for r in ins)),
        "n_filings_fallback": sum(int(f.fb.sum()) for f in ds.filings.values()),
        "n_events_touched_by_fallback": sum(1 for r in rows if r["fallback_acceptance_used"]),
        "n_in_sample_events_touched_by_fallback": sum(1 for r in ins if r["fallback_acceptance_used"]),
        "n_filings_no_acceptance_no_filing_date_dropped": int(ds.diagnostics.get(
            "edgar_no_acceptance_no_filing_date", 0)),
    }
    ctl_twin = {
        "controls": {"kept_for_in_sample_events": ctrl_kept, "chosen_for_filled_events": len(controls),
                     "unfilled_no_entry_bar": ctrl_unfilled,
                     "halts": sum(r["control_flags"]["halt"] for r in filled),
                     "delistings": sum(r["control_flags"]["delist"] for r in filled),
                     "announced_inside_hold": ctrl_ann,
                     "announced_inside_hold_share": _r(ctrl_ann / ctrl_kept if ctrl_kept else None, 4),
                     "events_short_1_to_4_controls": sum(1 for r in ins if len(r["controls"]) < N_CONTROLS),
                     "match_level": dict(Counter(r["match_level"] for r in filled))},
        "twins": {"drawn": len(twins_all), "filled": sum(tw["filled"] for tw in twins_all),
                  "valid_abnormal": sum(np.isfinite(tw["abn_net"]) for tw in twins_all),
                  "events_paired": len(paired), "events_unpaired": len(ins) - len(paired),
                  "events_with_fewer_than_20": sum(1 for r in ins if len(r.get("twin_entries_g", [])) < N_TWINS),
                  "match_level": dict(Counter(tw["match_level"] for tw in twins_all)),
                  "twin_abnormal_mean": twin_mean, "event_minus_twin": emt},
        "control_cleanliness_report_only": _report_only("control_cleanliness", control_cleanliness, ds, ins),
        "delisting_renames_report_only": _report_only("possible_renames", possible_renames, eng, rows),
        "index_information": f"abnormal (control-netted) figures only; raw aggregates restricted to {RAW_LABEL} "
                             "whose holds (event and controls) also end before that date",
    }
    unmatched = [r for r in rows if r["status"] == "unmatched"]
    pre = [r for r in ins if not raw_hidden(eng, r, index_cutoff)]
    unmatched_pre = [r for r in unmatched if not raw_hidden(eng, r, index_cutoff)]
    entered_before = [r for r in ins if r["entry_date"] < index_cutoff]
    unmatched_entered_before = [r for r in unmatched if r["entry_date"] < index_cutoff]
    raw = {"basis": "events entered before the cutoff whose holds (the event's and every control's, halts included; "
                    "the scheduled exit when later) also end before it (I37)",
           "n": len(pre),
           "mean_event_gross_bps": _r(np.mean([r["gross"] for r in pre]) * 1e4 if pre else None),
           "mean_event_net_bps": _r(np.mean([r["net"] for r in pre]) * 1e4 if pre else None),
           "mean_control_bps": _r(np.mean([r["control_mean"] for r in pre]) * 1e4 if pre else None),
           "n_hidden_entry_before_cutoff_exit_after": len(entered_before) - len(pre),
           "unmatched_n": len(unmatched_pre),
           "unmatched_mean_net_bps": _r(np.mean([r["net"] for r in unmatched_pre]) * 1e4 if unmatched_pre else None),
           "unmatched_n_hidden_entry_before_cutoff_exit_after": len(unmatched_entered_before) - len(unmatched_pre),
           "unmatched_n_entries_from_cutoff": len(unmatched) - len(unmatched_entered_before)}
    result = {
        "study": STUDY, "trial": TRIAL, "sleeve": "A", "engine": ENGINE_VERSION, "seed": SEED,
        "data_window": {"first_session": cal.day(eng.off).isoformat(), "last_session": cal.day(eng.last_g).isoformat(),
                        "sessions": eng.S, "tickers": eng.J, "ciks_with_item202": len(ds.filings)},
        "verdict": name, "labels": labels,
        "decision_inputs": {"events": primary["n"], "entry_month_clusters": primary["entry_month_clusters"],
                            "mean_net_abnormal_bps": primary["mean_bps"],
                            "bootstrap_p_one_sided": primary["bootstrap_p_one_sided"],
                            "event_minus_twin_mean_bps": emt["mean_bps"],
                            "seasons_pass_two_thirds": seasons["passes_two_thirds"],
                            "frozen_mde_bps": mde_bps, "underpowered_above_bps": UNDERPOWERED_ABOVE_BPS},
        "primary_net_abnormal": {**primary, "bootstrap": f"wild cluster bootstrap-t, null imposed, Webb 6-point, "
                                                         f"{draws} draws, seed {SEED}, entry-month clusters"},
        "gross_abnormal": _subset_summary(ins, lambda r: r["abn_gross"], draws),
        "cost_fragility": {"sharpe_per_event_1x": _r(s1, 4), "sharpe_per_event_2x": _r(s2, 4),
                           "drop_share": _r((s1 - s2) / s1 if np.isfinite(s1) and s1 > 0 else None, 4),
                           "cost_fragile": bool(fragile)},
        "event_minus_twin": emt, "seasons": seasons, "R_units": r_stats, "counts": counts,
        "controls_and_twins": {k: ctl_twin[k] for k in ("controls", "twins")},
        "index_information": {"rule": "owner D1 = release: abnormal figures only; no raw-return, market or "
                                      "equal-weighted aggregate and no raw by-season figure for entries from "
                                      f"{index_cutoff.isoformat()}, nor for holds (event or control) ending on or "
                                      "after it (I37)", f"raw_{RAW_LABEL}": raw},
        "sizing": _report_only("sizing", sizing, eng, ins),
        "interpretations": list(INTERPRETATIONS),
        "dataset_diagnostics": ds.diagnostics,
        "sensitivities": "report-only; written separately (SENSITIVITIES.json) after this file, never embedded here",
    }
    result["headline"] = {"verdict": name, "labels": labels, "events": primary["n"],
                          "entry_month_clusters": primary["entry_month_clusters"],
                          "mean_net_abnormal_bps": primary["mean_bps"], "cr1_t": primary.get("cr1_t"),
                          "bootstrap_p_one_sided": primary["bootstrap_p_one_sided"],
                          "event_minus_twin_bps": emt["mean_bps"], "seasons": f"{seasons['positive_of_those']}/"
                                                                              f"{seasons['seasons_with_30_plus']}",
                          "sharpe_1x_2x": [_r(s1, 4), _r(s2, 4)], "mean_net_abnormal_R": r_stats.get("mean_R"),
                          "skipped": counts["skipped_known_release"], "no_entry_bar": counts["no_entry_bar"],
                          "unmatched": counts["unmatched"], "contamination_share": counts["contamination_share_in_sample"],
                          "halts": counts["halts"], "delistings": counts["delistings"],
                          "unpaired": ctl_twin["twins"]["events_unpaired"]}
    return {"result": result, "controls_twins": ctl_twin, "ledger": ledger_rows(eng, rows, index_cutoff),
            "engine": eng, "rows": rows}


def run_study(ds: Dataset, *, mde_bps: float, draws: int = BOOT_DRAWS, n_twins: int = N_TWINS,
              with_sensitivities: bool = True, index_cutoff: date = INDEX_CUTOFF) -> dict:
    """primary_study, then (optionally) the report-only sensitivities on the same engine and rows.

    Returns {'result', 'controls_twins', 'ledger', 'sensitivities'}; 'sensitivities' is None when not computed and
    never changes the other three (I35)."""
    out = primary_study(ds, mde_bps=mde_bps, draws=draws, n_twins=n_twins, index_cutoff=index_cutoff)
    eng, rows = out.pop("engine"), out.pop("rows")
    out["sensitivities"] = sensitivities(eng, rows, draws) if with_sensitivities else None
    return out


LEDGER_COLUMNS = ("status", "cik", "ticker", "anchor", "expected_date", "entry_date", "exit_date", "actual_exit_date",
                  "decision_utc", "prev_close", "median_dollar_volume_20", "cost_bps_side", "R", "sic2", "dv_quintile",
                  "ret21_quintile", "match_level", "controls", "controls_filled", "controls_announced",
                  "raw_gross_return", "raw_net_return", "raw_control_mean_return", "abnormal_gross", "abnormal_net",
                  "abnormal_net_R", "halt", "delisting", "missing_bar_inside_hold", "contaminated",
                  "contamination_acceptance", "fallback_acceptance_used", "twins_drawn",
                  "twins_valid", "twin_abnormal_mean", "event_minus_twin", "twin_entries", "season", "entry_month",
                  "t2_quintile", "shares_at_400")
RAW_LEDGER_COLUMNS = ("raw_gross_return", "raw_net_return", "raw_control_mean_return")
# blank on the same condition as the raw returns: previous closes at staggered entry dates rebuild raw returns, and
# shares_at_400 with R gives back the previous close (I42)
INDEX_HIDDEN_LEDGER_COLUMNS = RAW_LEDGER_COLUMNS + ("prev_close", "shares_at_400")


def ledger_rows(eng: Engine, rows: list[dict], raw_hidden_from: date | None = INDEX_CUTOFF) -> list[dict]:
    """Local event ledger. Per-event raw (not control-netted) returns and price levels (INDEX_HIDDEN_LEDGER_COLUMNS)
    appear only for entries before `raw_hidden_from` (the index-information cutoff) whose holds, the event's and every
    control's, also end before it (I33, I37, I42); the abnormal figures appear for every entry."""
    cal, out = eng.cal, []
    for r in rows:
        hide_raw = raw_hidden(eng, r, raw_hidden_from)
        x_actual = r.get("exit_p", -1)
        row = {"status": r["status"], "cik": r["cik"], "ticker": r.get("ticker", ""),
               "anchor": date.fromordinal(r["anchor"]).isoformat(), "expected_date": cal.day(r["E_g"]).isoformat(),
               "entry_date": r["entry_date"].isoformat(), "exit_date": cal.day(r["x_g"]).isoformat(),
               "actual_exit_date": cal.day(x_actual + eng.off).isoformat() if x_actual is not None and x_actual >= 0 else "",
               "decision_utc": datetime.fromtimestamp(r["decision_ms"] / 1000, timezone.utc).isoformat(),
               "season": _season(r["entry_date"]), "entry_month": _month(r["entry_date"])}
        if "j" in r:
            row.update(prev_close=r["prev_close"], median_dollar_volume_20=round(r["med20"]), cost_bps_side=r["cost_bps_side"],
                       R=_r(r["R"], 6), sic2=r["sic2"], dv_quintile=r["dvq"], ret21_quintile=r["rq"],
                       t2_quintile=(r["t2"] or {}).get("quintile", ""),
                       shares_at_400=(int(shares_at(RISK_LEVELS_USD[0], r["R"], r["prev_close"], r["med20"])[1])
                                      if np.isfinite(r["R"]) and r["R"] > 0 else ""))
        if "controls" in r:
            row.update(match_level=r["match_level"], controls=";".join(eng.ds.tickers[j] for _, j in r["controls"]),
                       controls_filled=r["controls_filled"], controls_announced=r["controls_announced"],
                       abnormal_gross=_r(r["abn_gross"], 6), abnormal_net=_r(r["abn_net"], 6),
                       abnormal_net_R=_r(r["abn_net"] / r["R"], 4) if np.isfinite(r["R"]) and r["R"] > 0 else "",
                       halt=r["halt"], delisting=r["delist"], missing_bar_inside_hold=r["gap"],
                       contaminated=r.get("contaminated", ""),
                       contamination_acceptance=r.get("contamination_acceptance", ""),
                       raw_gross_return=_r(r["gross"], 6), raw_net_return=_r(r["net"], 6),
                       raw_control_mean_return=_r(r["control_mean"], 6))
        row["fallback_acceptance_used"] = r.get("fallback_acceptance_used", "")
        if "twin_entries_g" in r:
            row.update(twins_drawn=len(r["twin_entries_g"]), twins_valid=r["twins_valid"],
                       twin_abnormal_mean=_r(r["twin_abn_mean"], 6), event_minus_twin=_r(r["event_minus_twin"], 6),
                       twin_entries=";".join(cal.day(g).isoformat() for g in r["twin_entries_g"]))
        if hide_raw:                    # index-information rule: raw returns (I33, I37) and price levels (I42)
            row.update(dict.fromkeys(INDEX_HIDDEN_LEDGER_COLUMNS, ""))
        out.append({k: ("" if row.get(k) is None else row.get(k, "")) for k in LEDGER_COLUMNS})
    return out


def code_sha256(root: Path = ROOT) -> dict[str, str]:
    return {p: hashlib.sha256((root / p).read_bytes()).hexdigest() for p in CODE_FILES}
