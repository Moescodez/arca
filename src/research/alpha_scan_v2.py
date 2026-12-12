"""ALPHA-SCAN v2 engine (Sleeve A): trial ALPHA-SCAN-v2-AS03-NEWS8K-LONG, every rule of the approved spec on numpy panels.

Authority: docs/research/alpha_scan/ALPHA_SCAN_v2_SPEC_FOR_APPROVAL.md §3-§7 (approved 2026-12-04, alpha 0.10), frozen
as SPEC_ALPHA_SCAN_v2.json by scripts/research/alpha_scan_v2_freeze.py. Power protocol: POWER_PROTOCOL_v2.md with
Amendments 1 and 2.

Event builder. `Scan` ports the committed counts implementation (scripts/research/alpha_scan_power_counts.py, binding
run 4) rule for rule, without importing it: the universe, filings parsing, d0 mapping, the reportDate rule, the
exclusions, screenable, expected-earnings sessions, the 424B2/SIC rule, the news screen, the reaction-control pools,
the z trigger (in the same float32 arithmetic), one open position per CIK and the 20-session entry blocks. The
admission pass checks that it gives run 4's n and block counts exactly.

Point in time
- A filing enters a decision only through its acceptance session (15:50 ET cutoff, 12:50 on early closes).
- z, the universe, screenable, the cells and the controls use bars to the close of d0 and filings mapped to d0 or
  earlier; twins are screened with information known at their own decision s - 1 only.
- Every random draw comes from a keyed seed sequence rooted at 20261204, so no draw depends on another event.

2026 rule (owner D1, red-team v2 S3). Per-stock returns are computed transiently because y needs them; no aggregate of
raw returns is formed except the whitelisted per-event 5-control means and the quintile breakpoints, and the sentinel
enforces that on every such code path. Nothing raw (no return, price or level) is persisted for any date; rows dated on
or after the D1 boundary are never persisted (events in scope keep CIK, quarter, y, net and boolean flags only).

The module reads files only through load_raw_dir, writes nothing, makes no network call and never touches the
experiment registry: the registry checks below are pure functions over rows. Every reading of the spec that needed a
choice is listed in INTERPRETATIONS.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import numpy as np
from scipy import stats

from src.data_acquisition import protected
from src.research import deflated_sharpe
from src.research import family_tests
from src.research import pre_earn_drift as pe
from src.research.pre_earn_calendar import sessions as nyse_sessions

ROOT = Path(__file__).resolve().parents[2]
STUDY = "ALPHA-SCAN-v2"
TRIAL = "ALPHA-SCAN-v2-AS03-NEWS8K-LONG"
APPROVAL = "ALPHA-SCAN-v2-OWNER-APPROVAL"
ADMISSION_PASSED = "ALPHA-SCAN-v2-ADMISSION-PASSED"
CODE_FREEZE = "ALPHA-SCAN-v2-CODE-FREEZE"
RUN_STARTED = "ALPHA-SCAN-v2-RUN-STARTED"
ENGINE_VERSION = "src/research/alpha_scan_v2.py v1"
ENGINE_FILE = "src/research/alpha_scan_v2.py"
ADMISSION_FILE = "scripts/research/alpha_scan_v2_admission.py"
FREEZE_FILE = "scripts/research/alpha_scan_v2_code_freeze.py"
RUNNER_FILE = "scripts/research/alpha_scan_v2_run.py"
CODE_FILES = (ENGINE_FILE, "src/research/pre_earn_drift.py", "src/research/pre_earn_calendar.py",
              "src/research/pre_earn_drift_gates.py", "src/research/deflated_sharpe.py",
              "src/research/family_tests.py", "src/data_acquisition/protected.py",
              "src/research/experiment_registry.py", ADMISSION_FILE, FREEZE_FILE, RUNNER_FILE,
              "tests/test_alpha_scan_v2.py")

# window and D1 boundary
FIRST, LAST = date(2024, 12, 9), date(2026, 6, 30)
CUT_2026 = date(2026, 1, 3)
SEED = 20261204

# universe and filings (identical to the counts implementation, run 4)
MIN_PRICE, MIN_DV, MIN_BARS, DV_WINDOW = 5.0, 5e6, 22, 20
SCREEN_DAYS = 400
EVENT_CUTOFF_MS = 10 * 60_000      # a filing at or after 15:50 ET (12:50 on early closes) belongs to the next session
NEWS_CUTOFF_MS = 15 * 60_000       # the no-news screen runs to 15:45 ET on d0+1 (12:45 on early closes)
DAY_MS = 86_400_000
H, BLOCK = 20, 20
Z_TRIGGER = 2.0
N_CONTROLS = 5
QUINTILES = [0.2, 0.4, 0.6, 0.8]
ITEM_202 = "2.02"
DEAL_FORMS = frozenset({"424B1", "424B3", "424B4", "424B5", "S-1", "S-3", "F-1", "F-3"})
MERGER_FORMS = frozenset({"PREM14A", "DEFM14A", "SC TO-T", "SC 14D9", "425"})
_FNEWS_BASE = ("8-K", "6-K", "10-Q", "10-K", "20-F", "40-F", "424B1", "424B3", "424B4", "424B5", "S-1", "S-3",
               "F-1", "F-3", "NT 10-K", "NT 10-Q", "PREM14A", "DEFM14A", "SC 14D9", "SC TO-T", "425")
F_NEWS = frozenset(_FNEWS_BASE) | frozenset(f + "/A" for f in _FNEWS_BASE)
THIRD_PARTY = frozenset({"3", "4", "5", "144", "SC 13D", "SC 13G", "SC 13D/A", "SC 13G/A", "3/A", "4/A", "5/A"})
B2_FORMS = frozenset({"424B2", "424B2/A"})
BANK_SIC = (6000, 6299)
KEEP_FORMS = F_NEWS | THIRD_PARTY | B2_FORMS

# benchmarks
N_TWINS, TWIN_GAP = 20, 5
N_MOVERS = 5

# power protocol (Amendment 2) and the admission rule
RHO = 0.046
SIGMA_SESSION = 655.0 / math.sqrt(5)
SIGMA_H = SIGMA_SESSION * math.sqrt(H)          # 1,310 bps
M_BATCH, Q_BH, POWER = 3, 0.10, 0.80
MIN_N, MIN_G, MAX_MDE_BPS = 60, 10, 300.0
EXPECTED_N = 585
EXPECTED_BLOCKS = (35, 33, 32, 11, 22, 54, 15, 17, 63, 37, 25, 72, 49, 21, 25, 38, 23, 13)

# statistics and labels (spec §5, §6)
ALPHA = 0.10
BOOT_DRAWS = 9999
MIN_QUARTER_EVENTS, MIN_QUARTERS = 30, 4
FRAGILE_DROP = 0.30
TRIM = 5
EFFECTIVE_N_REPORT_ONLY = (320, 520)
LABELS = ("INSUFFICIENT_SAMPLE", "SHORTLIST_FOR_FORWARD", "KILLED_ECONOMIC", "UNRESOLVED")

# returns, risk and report-only blocks
SHUMWAY = -0.30
ATR_WINDOW, ATR_MIN_VALID, ATR_FLOOR, R_FLOOR = 14, 10, 0.25, 0.01
SLOTS, NOTIONAL_CAP_USD = 10, 2500.0
RISK_LEVELS_USD = (400.0, 250.0, 500.0, 1000.0)
OPT_SPREAD = ((100e6, 0.04), (25e6, 0.08), (0.0, 0.15))     # v1 §3.7 placeholders by dv20 tier
OPT_K, OPT_DELTA, OPT_TENOR_DAYS = 0.3, 0.5, 45
TIER_NAMES = ((100e6, "dv20_ge_100M"), (25e6, "dv20_25M_100M"), (0.0, "dv20_5M_25M"))

# conjunction power (red-team v2 S5): run-4 coverage, PRE-EARN's realised mean round trip
CONJ_COST_BPS = 15.5
CONJ_EFFECTS = (0.0, CONJ_COST_BPS, 50.0, 100.0, 150.0, 200.0, 289.0)
ALPHA_KILL = 0.05                                 # KILLED_ECONOMIC: one-sided p for mean(cost_rt - y) > 0 (A12)
RUN4_TWINS_FULL, RUN4_TWINS_PARTIAL, RUN4_MOVER_SHARE = 476, 48, 0.983

INTERPRETATIONS = (
    "A1 the event builder is the counts implementation of run 4, ported rule for rule: z is formed in the same float32 "
    "arithmetic, the controls are rng(SeedSequence(20261204, (cik, d0))).choice(pool, 5) over the (cell, "
    "earnings-in-hold) pool in column order, and d0 is the session index inside the data window",
    "A2 twins: the eligible entries s run from d0+26 (scheduled exit + 5) to the last session - 20; at s-1 the CIK has a "
    "primary class in U, is screenable, and has no 8-K or item 2.02 mapped to [s-11, s-1]; the held column is the CIK's "
    "primary class at s-1; min(20, eligible) are drawn without replacement with spawn key (cik, d0, 1); the twins of "
    "every primary event enter the unpaired contrast, whether or not the event itself was realised",
    "A3 twin controls use the pools rule with d0 := s-1, its seed key (cik, s-1) included; a drawn twin whose own cell is "
    "undefined (non-finite dv20 or sigma_20 at s-2) or whose pool has fewer than 5 controls is unmatched: counted and "
    "left out of the twin mean, never redrawn",
    "A4 no-news movers: the counts rule (screenable, no F_news filing in (16:00 ET d0-5, 15:45 ET d0+1], z >= +2 with "
    "its own reaction controls); per event, up to 5 from the event's cell if that cell has any mover, otherwise from the "
    "event's dv20 quintile (spawn key (event cik, d0, 2)); the contrast weights each (event, mover) selection once, so "
    "a mover chosen by two events counts twice; movers of every primary event count, as twins do",
    "A5 an event, twin or mover without an entry bar, or whose ticker belongs to another issuer at the entry session "
    "than at the decision (owner_change_at_entry, A26), is unfilled: counted and left out; such a control is left out "
    "of its position's control mean (counted); a position with no filled control is unmatched (counted, left out)",
    "A6 a missing exit bar exits at the next available close anywhere in the data when that bar belongs to the same "
    "issuer (halt, A26); otherwise, or with no later bar, the position exits at its last close (delisting), counted; "
    "the report-only S8 stress compounds -30% onto event legs treated as delisted (A26): (1 + R)(1 - 0.30) - 1",
    "A7 returns are split-adjusted close to close plus cash dividends with ex-date in (entry, actual exit]; daily leg "
    "returns run from the previous bar to each bar inside the hold and are 0 on days without a bar or outside the hold",
    "A8 calendar-time series: a position is in the portfolio from its entry session to its actual exit session; it "
    "earns its daily netted return (event leg minus the mean of its filled controls' daily returns) on (entry, exit] "
    "and 0 on the entry day; cost per side is charged on the entry day and the exit day; the day's value is the equal-"
    "weighted mean over those positions, 0 when none; the series runs from the first possible entry to the last session",
    "A9 annual turnover = 252 x mean over days of (entries + exits) / (2 x positions in the portfolio), 0 on empty days",
    "A10 cost-fragile when the calendar-time net Sharpe at 1x cost is <= 0 or falls by more than 30% at 2x cost "
    "(PRE-EARN I18)",
    "A11 concentration flag: the full gross mean of y is > 0 and the mean without the 5 largest and 5 smallest y is <= 0",
    "A12 KILLED_ECONOMIC (spec §5 dual method, §9 C2): with x_i = cost_rt_i - y_i (the event's own round-trip cost in "
    "bps minus its gross y), the trial is KILLED_ECONOMIC when max(Webb wild cluster bootstrap p, block-HAC p) for H1: "
    "mean x > 0 is <= 0.05, on the same entry blocks, 9,999 draws and seed 20261204; the block-HAC upper bound mean y + "
    "t(0.95, G-1) x SE is reported only",
    "A13 a quarter is the calendar quarter of the entry session; it qualifies with >= 30 realised events; its sign is "
    "the sign of its gross mean y; realised = filled with at least one filled control",
    "A14 the risk unit, the tradable notional and H_opt use sigma_20, ATR_14 and the close at d0 (the last close before "
    "the entry decision, PRE-EARN's convention); sigma_20 is the counts' 20-of-20 sample SD",
    "A15 DSR on the daily calendar-time net (1x) series: primary n_trials at registration (experiment_registration rows "
    "up to and including the trial's own registration, spec §5, §9 C4) and, alongside, at run time (rows when the run "
    "starts), plus 320 and 520 report-only; "
    "sr_var is the frozen spec's statistics.dsr_sr_var when present, else deflated_sharpe's null 1/(n-1)",
    "A16 an event row is in the 2026 scope when any session from d0 to the latest actual exit of the event, of its "
    "controls, of its selected no-news movers or of their controls is on or after 2026-01-03; a twin or mover row "
    "likewise from its own entry - 1; in-scope event rows keep cik, quarter, y, net and boolean flags and are written "
    "after every out-of-scope row, sorted by (quarter, cik, y) and never in d0 order; twin rows of in-scope events are "
    "not written (aggregates only); an out-of-scope event row's twin and mover means use out-of-scope twins and movers "
    "only, with their counts; daily calendar rows end before the earlier of the boundary and the first entry of any "
    "in-scope event (spec §9 C8)",
    "A17 the realised-2.02 split uses an item 2.02 8-K or 8-K/A accepted after the entry close and at or before the "
    "actual exit close",
    "A18 tradable version: realised events in (d0, -z, cik) order take a slot when fewer than 10 earlier positions have "
    "an actual exit on or after the new entry session; P&L = notional x net y (benchmark-relative, not an unhedged "
    "long's P&L); drawdown and losing streak in actual-exit order",
    "A19 H_opt (v1 §3.7, UNVERIFIED): Black-Scholes at-the-money call at r = 0 and sigma = sigma_20(d0) x sqrt(252), "
    "45-day tenor, C_h after the calendar days from entry to scheduled exit, spread 4/8/15% by dv20 tier, k 0.3, delta "
    "0.5; the margin is gross y minus H_opt (control-netted, since raw moves are not persisted)",
    "A20 bad-news events (z <= -2, one open position per CIK) are measured as long positions against the same controls; "
    "report-only",
    "A21 SPA and StepM (family_tests) run on the single daily net series with seed 20261204; report-only",
    "A22 offering forms are the original 424B1/3/4/5, S-1, S-3, F-1 and F-3 filings plus non-bank 424B2; /A amendments "
    "and 424B2/A are not offering forms (run 4)",
    "A23 the earnings-in-hold flag compares calendar dates (reportDate + 364) with the entry and scheduled exit dates "
    "(run 4); the no-news window's lower bound is the close of d0-5, so 13:00 ET when that session closed early (run 4)",
    "A24 the block HAC falls back to the Bartlett 0.5 weight when s0 + 2 s1 <= 0 (spec §5(b) is silent); the HAC is "
    "otherwise exactly §5(b), with no finite-sample correction; the size of the p-condition under the planning model "
    "is disclosed, not corrected",
    "A25 the cost tier and the reported dv20 tier use dv20 at d0 for events, at s-1 for twins, and at the event's d0 for "
    "its movers (the last completed value before the entry decision)",
    "A26 the entry issuer is the issuer at the decision: ds.cik at entry - 1, or at the entry session when that is 0 "
    "(the ticker absent from the decision month's snapshot); a nonzero ds.cik at the entry session that differs from "
    "it means the decision issuer could not be bought: the leg is unfilled (owner_change_at_entry, A5; a missing entry "
    "bar is counted as no entry bar first), never realised and outside S8; an issuer change inside (entry, scheduled "
    "exit] (a nonzero ds.cik different from the entry issuer; a zero CIK is no change) ends the leg at its last bar "
    "before the change (owner_change); otherwise a later bar is a halt exit only when the ticker column carries the "
    "entry issuer there, and else the leg exits at its last close at or before the scheduled exit "
    "(halt_rejected_other_cik); owner_change and halt_rejected_other_cik are treated as delistings, S8 included; all "
    "three are counted for events, controls, twins and movers; halts have no time bound; report-only, delisted event legs "
    "are split into possible renames (pe.possible_renames), merger completions (a MERGER_FORMS filing by the CIK "
    "mapped to a session at or before the last close) and the rest",
)


class DataError(RuntimeError):
    """The snapshot does not support the study (no sessions, no universe); the run must stop."""


class EventSetMismatch(DataError):
    """The run did not rebuild the admitted event set (n and entry-block counts); raised before any forward return."""


class SentinelTripped(RuntimeError):
    """A raw-return aggregate outside the whitelist was formed for a date in the D1 scope."""


# ------------------------------------------------------------------------------------------------ pure helpers


def map_sessions(acc_ms: np.ndarray, close_ms: np.ndarray, cutoff_ms: int) -> np.ndarray:
    """Global session index of each instant: the first session whose close minus `cutoff_ms` lies after it."""
    return np.searchsorted(close_ms - cutoff_ms, acc_ms, side="right")


def effective_cluster_size(block_counts) -> float:
    m = np.asarray(block_counts, np.float64)
    return float((m ** 2).sum() / m.sum()) if m.sum() > 0 else 0.0


def multiplier(df: int, m: int = M_BATCH, q: float = Q_BH, power: float = POWER) -> float:
    return float(stats.t.ppf(1 - q / m, df) + stats.t.ppf(power, df))


def deff_hac(block_counts, rho: float) -> float:
    """Amendment 2 (S1): within-block pairs at rho, adjacent-block pairs at rho/4."""
    m = np.asarray(block_counts, np.float64)
    n = m.sum()
    if n <= 0:
        return float("inf")
    return float(1 + ((m * (m - 1)).sum() * rho + 2 * (m[:-1] * m[1:]).sum() * rho / 4) / n)


def event_mde(n: int, block_counts, sigma_h: float = SIGMA_H, rho: float = RHO, hac: bool = True,
              m: int = M_BATCH, q: float = Q_BH) -> dict:
    """The protocol MDE (k at BH's first step q/m with 80% power, df G-1). m = 1, q = alpha gives the MDE at alpha."""
    g = int(np.count_nonzero(block_counts))
    meff = effective_cluster_size(block_counts)
    deff = 1 + (meff - 1) * rho
    dhac = deff_hac(block_counts, rho)
    use = dhac if hac else deff
    se = sigma_h * math.sqrt(use / n) if n else float("inf")
    k = multiplier(g - 1, m, q) if g >= 2 else float("inf")
    return {"G": g, "m_eff": round(meff, 2), "DEFF": round(deff, 3), "DEFF_HAC": round(dhac, 3), "SE_bps": round(se, 2),
            "k": round(k, 4), "MDE_bps": round(k * se, 1), "uses": "DEFF_HAC" if hac else "DEFF"}


def blocks_of(entries, first_entry: int, last_entry: int) -> list[int]:
    nb = (last_entry - first_entry) // BLOCK + 1
    counts = np.bincount((np.asarray(entries, np.int64) - first_entry) // BLOCK, minlength=nb)
    return [int(c) for c in counts[:nb]]


def parse_forms(payload: dict, lower_ms: int) -> tuple[list, Counter]:
    """(acceptance ms, form, frozenset(items), report-date ordinal or None) for the kept forms; a missing acceptance
    reads 17:30 ET on the filing date (the counts implementation, unchanged)."""
    out, seen, counts = [], set(), Counter()
    blocks = [payload.get("recent") or {}] + [b for b in (payload.get("older") or []) if isinstance(b, dict)]
    for block in blocks:
        forms = block.get("form") or []
        n = len(forms)

        def col(key: str, _b=block, _n=n) -> list:
            value = _b.get(key)
            return value if isinstance(value, list) and len(value) == _n else [""] * _n

        accn, items, adt, fdate = col("accessionNumber"), col("items"), col("acceptanceDateTime"), col("filingDate")
        rdate = col("reportDate")
        for i in range(n):
            form = forms[i]
            if form not in KEEP_FORMS:
                continue
            key = accn[i] or f"{form}|{adt[i]}|{fdate[i]}"
            if key in seen:
                continue
            seen.add(key)
            when = pe.acceptance_utc(adt[i])
            if when is None:
                if not fdate[i]:
                    counts["no_acceptance_no_filing_date"] += 1
                    continue
                acc = pe.et_ms(date.fromisoformat(fdate[i][:10]), *pe.FALLBACK_ACCEPT_ET)
                counts["acceptance_from_filing_date"] += 1
            else:
                acc = int(round(when.timestamp() * 1000))
            if acc < lower_ms:
                continue
            rep = date.fromisoformat(rdate[i][:10]).toordinal() if rdate[i] else None
            out.append((acc, form, frozenset(s.strip() for s in str(items[i] or "").split(",") if s.strip()), rep))
    return out, counts


def event_candidates(filings: dict, close_all: np.ndarray, off: int, data_ord: np.ndarray,
                     last_i: int) -> tuple[dict, Counter]:
    """(cik, d0) -> unioned items of qualifying 8-Ks (not 8-K/A, no item 2.02) whose reportDate session is >= d0 - 1."""
    counts: Counter = Counter()
    cand: dict = defaultdict(set)
    for c, rows_ in filings.items():
        for acc, form, items, rep in rows_:
            if form != "8-K" or ITEM_202 in items:
                continue
            d0 = int(map_sessions(np.array([acc]), close_all, EVENT_CUTOFF_MS)[0]) - off
            if not MIN_BARS <= d0 <= last_i - (H + 1):
                continue
            if rep is None:
                counts["filings_without_report_date"] += 1
                continue
            if int(np.searchsorted(data_ord, rep, "left")) < d0 - 1:
                counts["filings_report_date_before_d0-1"] += 1
                if {"1.01", "5.02"} & items:
                    counts["filings_report_date_before_d0-1_items_1.01_or_5.02"] += 1
                continue
            cand[(c, d0)] |= items
    counts["candidates_cik_d0"] = len(cand)
    return cand, counts


def take_one_open(events: list[dict]) -> tuple[list[dict], int]:
    """One open position per CIK: an event whose entry is not after the previous kept scheduled exit is skipped."""
    kept, last_exit, skipped = [], {}, 0
    for ev in sorted(events, key=lambda e: (e["d0"], e["cik"])):
        c, d0 = ev["cik"], ev["d0"]
        if d0 + 1 <= last_exit.get(c, -1):
            skipped += 1
            continue
        last_exit[c] = d0 + 1 + H
        kept.append(ev)
    return kept, skipped


def cost_tier(med) -> str:
    v = float(np.nan_to_num(med, nan=0.0))
    return next(name for floor, name in TIER_NAMES if v >= floor)


def _r(x, k: int = 2):
    if x is None:
        return None
    x = float(x)
    return round(x, k) if math.isfinite(x) else None


# ------------------------------------------------------------------------------------------------ sentinel (D1)


class Sentinel:
    """Every raw-return aggregate the engine forms goes through check(). Whitelisted (M7): the per-event mean of at
    most 5 controls and the quintile breakpoints. Anything else over more than 5 stocks, or any leg, universe or
    market mean, trips when its latest session is in the D1 scope (index >= cut_idx)."""

    WHITELIST = {"control_mean_5": N_CONTROLS, "quintile_breakpoints": None}
    ALWAYS_FORBIDDEN = ("leg", "universe", "market")

    def __init__(self, cut_idx: int):
        self.cut_idx = int(cut_idx)
        self.calls: Counter = Counter()

    def check(self, kind: str, n_stocks: int, last_session: int) -> None:
        self.calls[kind] += 1
        limit = self.WHITELIST.get(kind, -1)
        if kind in self.WHITELIST:
            if limit is not None and n_stocks > limit:
                raise SentinelTripped(f"{kind} over {n_stocks} stocks (whitelist allows {limit})")
            return
        wide = n_stocks > N_CONTROLS or any(word in kind for word in self.ALWAYS_FORBIDDEN)
        if wide and int(last_session) >= self.cut_idx:
            raise SentinelTripped(f"raw-return aggregate '{kind}' over {n_stocks} stocks on a session in the D1 scope")

    def summary(self) -> dict:
        return {"whitelist": sorted(self.WHITELIST), "calls": dict(sorted(self.calls.items())), "tripped": 0}


# ------------------------------------------------------------------------------------------------ data


@dataclass
class Bundle:
    ds: pe.Dataset
    filings: dict                              # CIK -> [(acceptance ms, form, items, report ordinal or None)]
    parse_counts: Counter = field(default_factory=Counter)


def build_bundle(*, first: date, last: date, grouped: Iterable[tuple[date, dict]], reference: dict,
                 splits: Iterable[dict], dividends: Iterable[dict], submissions: Iterable[tuple[int, dict]],
                 min_tickers: int = pe.MIN_TICKERS) -> Bundle:
    """pe.build_dataset plus the counts' filings parse of the same submissions stream (read once)."""
    filings: dict = {}
    parse_counts: Counter = Counter()
    lower = pe.et_ms(pe.EDGAR_FROM, 0, 0)

    def subs() -> Iterator[tuple[int, dict]]:
        for cik, payload in submissions:
            parsed, counts = parse_forms(payload, lower)
            filings[int(cik)] = parsed
            parse_counts.update(counts)
            yield int(cik), payload

    ds = pe.build_dataset(first=first, last=last, grouped=grouped, reference=reference, splits=splits,
                          dividends=dividends, submissions=subs(), min_tickers=min_tickers)
    return Bundle(ds, filings, parse_counts)


def load_raw_dir(raw: Path, first: date, last: date, files: Iterable[Path] | None = None,
                 min_tickers: int = pe.MIN_TICKERS) -> Bundle:
    """The acquisition layout under `raw`; only `files` (the verified manifest list) are read when given."""
    raw = Path(raw)
    paths = sorted(Path(p) for p in files) if files is not None else sorted(raw.rglob("*.json.gz"))
    groups = defaultdict(list)
    for p in paths:
        groups[p.relative_to(raw).parts[0]].append(p)
    unknown = set(groups) - {"grouped_daily", "reference_tickers", "splits", "dividends", "edgar_submissions"}
    if unknown:
        raise DataError(f"unexpected raw folders: {sorted(unknown)}")
    reference = defaultdict(list)
    for p in groups["reference_tickers"]:
        reference[date.fromisoformat(p.parent.name)].extend(pe._read_gz(p).get("results") or [])

    def grouped() -> Iterator[tuple[date, dict]]:
        for p in groups["grouped_daily"]:
            yield date.fromisoformat(p.name.split(".")[0]), pe._read_gz(p)

    def rows(name: str) -> Iterator[dict]:
        for p in groups[name]:
            yield from pe._read_gz(p).get("results") or []

    def subs() -> Iterator[tuple[int, dict]]:
        for p in groups["edgar_submissions"]:
            m = pe._CIK_FILE.search(p.name)
            if m:
                yield int(m.group(1)), pe._read_gz(p)

    return build_bundle(first=first, last=last, grouped=grouped(), reference=dict(reference), splits=rows("splits"),
                        dividends=rows("dividends"), submissions=subs(), min_tickers=min_tickers)


# ------------------------------------------------------------------------------------------------ the scan


@dataclass
class Pools:
    by_cell: dict
    dvq: np.ndarray
    sq: np.ndarray
    exp_in: set


def bar_index(has: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """For hold() and daily(): prev_bar[t, j] = the last session <= t with a bar (-1 if none), next_bar[t, j] = the
    first session >= t with a bar (S if none), cum[t, j] = the bars in sessions < t."""
    S, J = has.shape
    rows = np.arange(S)[:, None]
    prev_bar = np.maximum.accumulate(np.where(has, rows, -1), axis=0).astype(np.int32)
    next_bar = np.minimum.accumulate(np.where(has, rows, S)[::-1], axis=0)[::-1].astype(np.int32)
    cum = np.zeros((S + 1, J), np.int32)
    np.cumsum(has, axis=0, dtype=np.int32, out=cum[1:])
    return prev_bar, next_bar, cum


class Scan:
    """Universe, filings, pools, events, movers and twins on one dataset. counts_only=True refuses any forward return
    (the admission pass)."""

    def __init__(self, bundle: Bundle, *, counts_only: bool = False, cutoff: date = CUT_2026, guard: bool = True):
        ds = bundle.ds
        self.ds, self.filings, self.counts_only = ds, bundle.filings, counts_only
        cal = ds.cal
        S, J = ds.close.shape
        if S <= MIN_BARS + H + 2:
            raise DataError(f"{S} sessions are too few for the study")
        self.S, self.J, self.off, self.last_i = S, J, cal.off, S - 1
        self.close_all = cal.close_ms
        self.days = cal.data_days()
        self.data_ord = np.array([d.toordinal() for d in self.days], np.int64)
        self.cut_idx = int(np.searchsorted(self.data_ord, cutoff.toordinal(), "left"))
        self.sentinel = Sentinel(self.cut_idx)
        self.first_entry, self.last_entry = MIN_BARS + 1, self.last_i - H

        # ------------------------------------------------ panels (transient)
        has = np.isfinite(ds.close)
        adj = ds.close.astype(np.float64) * ds.split_cum
        ret = np.full((S, J), np.nan, np.float32)
        with np.errstate(invalid="ignore", divide="ignore"):
            ret[1:] = (adj[1:] / adj[:-1] - 1.0).astype(np.float32)
        dv = np.where(has, ds.close.astype(np.float64) * ds.volume.astype(np.float64), 0.0).astype(np.float32)
        self.med20 = pe._rolling(dv, DV_WINDOW, "median", DV_WINDOW)
        del dv
        self.sig20 = pe._rolling(ret, DV_WINDOW, "std", DV_WINDOW)
        self.ret, self.has = ret, has
        nbars = np.cumsum(has, axis=0)
        if counts_only:
            del adj
            self.adj = None
        else:
            self.adj = adj
            self.prev_bar, self.next_bar, self.cum = bar_index(has)
            c64 = ds.close.astype(np.float64)
            prev_adj = np.full((S, J), np.nan)
            prev_adj[1:] = c64[:-1] * ds.split_cum[:-1] / ds.split_cum[1:]
            hi, lo = ds.high.astype(np.float64), ds.low.astype(np.float64)
            with np.errstate(invalid="ignore"):
                tr = np.maximum(hi - lo, np.maximum(np.abs(hi - prev_adj), np.abs(lo - prev_adj))).astype(np.float32)
            del prev_adj, hi, lo, c64
            self.atr14 = pe._rolling(tr, ATR_WINDOW, "mean", ATR_MIN_VALID)
            del tr

        # ------------------------------------------------ exclusions by CIK (protected families, SIC 6770)
        self.mapped = sorted({t for t in ds.tickers if t.upper() in protected.INSTRUMENT_FAMILY})
        tix = {t: j for j, t in enumerate(ds.tickers)}
        self.mapped_ciks = {int(c) for t in self.mapped for c in np.unique(ds.cik[:, tix[t]]) if c > 0}
        self.spac_ciks = {c for c, s in ds.sic.items() if str(s).strip() == "6770"}
        bare = np.array([bool(protected._BARE.fullmatch(t)) for t in ds.tickers])
        excluded = self.mapped_ciks | self.spac_ciks
        bad_cik = np.isin(ds.cik, np.fromiter(excluded, np.int64)) if excluded else np.zeros_like(ds.cik, bool)
        with np.errstate(invalid="ignore"):
            base = (ds.cs_ok & (ds.cik > 0) & has & (ds.close >= MIN_PRICE) & (self.med20 >= MIN_DV)
                    & (nbars >= MIN_BARS) & bare[None, :] & ~bad_cik)
        del nbars
        in_u = np.zeros((S, J), bool)
        for t in range(S):                          # one class per CIK: the highest dv20 (ties by column order)
            idx = np.nonzero(base[t])[0]
            if idx.size == 0:
                continue
            ck, m = ds.cik[t, idx], self.med20[t, idx]
            order = np.lexsort((idx, -m, ck))
            first = np.ones(order.size, bool)
            first[1:] = ck[order][1:] != ck[order][:-1]
            in_u[t, idx[order[first]]] = True
        del base
        self.in_u = in_u
        self.used = sorted({ds.tickers[j] for j in np.nonzero(in_u.any(axis=0))[0]})
        if guard and self.used:       # raises (STOP) if any universe ticker is in a sealed family over the window
            protected.assert_permitted_each(self.used, self.days[0], self.days[-1])
        self.prim = [dict(zip(ds.cik[t, np.nonzero(in_u[t])[0]].tolist(), np.nonzero(in_u[t])[0].tolist()))
                     for t in range(S)]

        # ------------------------------------------------ filings per CIK
        def arr(rows_, pred):
            return np.array(sorted(r[0] for r in rows_ if pred(r)), np.int64)

        def bank(c: int) -> bool:
            text = str(ds.sic.get(c) or "").strip()
            return len(text) >= 4 and text[:4].isdigit() and BANK_SIC[0] <= int(text[:4]) <= BANK_SIC[1]

        fl = self.filings
        self.acc202 = {c: arr(v, lambda r: r[1] in ("8-K", "8-K/A") and ITEM_202 in r[2]) for c, v in fl.items()}
        acc8k = {c: arr(v, lambda r: r[1] == "8-K") for c, v in fl.items()}
        accdeal = {c: arr(v, lambda r, _b=bank(c): r[1] in DEAL_FORMS or (r[1] == "424B2" and not _b))
                   for c, v in fl.items()}
        accmerger = {c: arr(v, lambda r: r[1] in MERGER_FORMS) for c, v in fl.items()}
        accnews = {c: arr(v, lambda r, _b=bank(c): r[1] in F_NEWS or (r[1] in B2_FORMS and not _b))
                   for c, v in fl.items()}
        rd_acc = [(c, int(rd) + pe.EXPECTED_DAYS, int(acc)) for c, f in ds.filings.items() for rd, acc in zip(f.rd, f.acc)]
        self.exp_cik = np.array([r[0] for r in rd_acc], np.int64)
        self.exp_ord = np.array([r[1] for r in rd_acc], np.int64)
        self.exp_acc = np.array([r[2] for r in rd_acc], np.int64)
        exp_sess = np.searchsorted(self.data_ord, self.exp_ord, "left")      # first session on or after (M3)
        self.exp_by_cik = {}
        for c in np.unique(self.exp_cik).tolist():
            sel = self.exp_cik == c
            self.exp_by_cik[c] = (exp_sess[sel], self.exp_acc[sel])
        off, close_all = self.off, self.close_all
        t_close = close_all[off:off + S]
        self.screen = {c: _any_between(a, t_close - SCREEN_DAYS * DAY_MS, t_close) for c, a in self.acc202.items()
                       if a.size}
        lo_ms = np.array([close_all[off + t - 5] if t >= 5 else 0 for t in range(S)], np.int64)
        hi_ms = np.array([close_all[off + t + 1] - NEWS_CUTOFF_MS if off + t + 1 < len(close_all) else 0
                          for t in range(S)], np.int64)
        self.news_flag = {c: _any_between(a, lo_ms, hi_ms) for c, a in accnews.items() if a.size}
        self.sess8k = {c: np.sort(self._sessions_of(a)) for c, a in acc8k.items()}
        self.sess202 = {c: np.sort(self._sessions_of(a)) for c, a in self.acc202.items()}
        self.sessdeal = {c: np.sort(self._sessions_of(a)) for c, a in accdeal.items()}
        self.sessmerg = {c: np.sort(self._sessions_of(a)) for c, a in accmerger.items()}
        self._pools: dict[int, Pools] = {}
        self._movers: dict[int, list[dict]] = {}
        self._twin_screen: dict[int, np.ndarray] = {}
        self._events: dict | None = None

    # -------------------------------------------------------------------- small helpers

    def _sessions_of(self, a: np.ndarray) -> np.ndarray:
        return map_sessions(a, self.close_all, EVENT_CUTOFF_MS) - self.off

    @staticmethod
    def has_in(sess: dict, c: int, lo: int, hi: int) -> bool:
        a = sess.get(c)
        return a is not None and a.size > 0 and bool(np.searchsorted(a, hi, "right") - np.searchsorted(a, lo, "left"))

    def screenable(self, t: int, ciks: np.ndarray) -> np.ndarray:
        return np.array([bool(self.screen[c][t]) if c in self.screen else False for c in ciks.tolist()], bool)

    def raw_mean(self, values: np.ndarray, kind: str, last_session: int):
        """The only route to a mean of raw returns (dtype preserved, so z keeps the counts' float32 arithmetic)."""
        values = np.asarray(values)
        self.sentinel.check(kind, int(values.shape[0]) if values.ndim else 1, int(last_session))
        return values.mean(axis=0)

    def breakpoints(self, values: np.ndarray, session: int) -> np.ndarray:
        self.sentinel.check("quintile_breakpoints", int(np.size(values)), int(session))
        return np.quantile(values, QUINTILES) if np.size(values) else np.empty(0)

    # -------------------------------------------------------------------- reaction-control pools (rule 1)

    def pools(self, d0: int) -> Pools:
        hit = self._pools.get(d0)
        if hit is not None:
            return hit
        ds, in_u, ret, sig20, med20 = self.ds, self.in_u, self.ret, self.sig20, self.med20
        both = in_u[d0] & in_u[d0 - 1] & np.isfinite(ret[d0]) & np.isfinite(sig20[d0 - 1]) & np.isfinite(med20[d0 - 1])
        idx = np.nonzero(both)[0]
        dvq = self.breakpoints(med20[d0 - 1, idx], d0)
        sq = self.breakpoints(sig20[d0 - 1, idx], d0)
        cell_all = np.full(self.J, -1, np.int64)
        if idx.size:
            cell_all[idx] = (np.searchsorted(dvq, med20[d0 - 1, idx], "right") * 5
                             + np.searchsorted(sq, sig20[d0 - 1, idx], "right"))
        ciks = ds.cik[d0, idx]
        ok = self.screenable(d0, ciks)
        entry_ord, exit_ord = self.data_ord[d0 + 1], self.data_ord[min(d0 + 1 + H, self.last_i)]
        dec_ms = self.close_all[self.off + d0]
        # Amendment 1: matched on whether an expected earnings date known at the decision falls inside the hold
        hit_e = (self.exp_acc < dec_ms) & (self.exp_ord >= entry_ord) & (self.exp_ord <= exit_ord)
        exp_in = set(np.unique(self.exp_cik[hit_e]).tolist())
        flag_all = np.zeros(self.J, bool)
        for k, (j, c) in enumerate(zip(idx.tolist(), ciks.tolist())):
            flag_all[j] = c in exp_in
            if not ok[k] or self.has_in(self.sess8k, c, d0 - 10, d0) or self.has_in(self.sess202, c, d0 - 10, d0):
                cell_all[j] = -1
        by_cell = {(cell, f): np.nonzero((cell_all == cell) & (flag_all == f))[0] for cell in range(25)
                   for f in (False, True)}
        out = Pools(by_cell, dvq, sq, exp_in)
        self._pools[d0] = out
        return out

    def cell_of(self, P: Pools, d0: int, j: int) -> int:
        return int(np.searchsorted(P.dvq, self.med20[d0 - 1, j], "right") * 5
                   + np.searchsorted(P.sq, self.sig20[d0 - 1, j], "right"))

    def draw_controls(self, P: Pools, d0: int, cik: int, cell: int, flag: bool) -> np.ndarray | None:
        pool = P.by_cell.get((cell, flag), np.array([], np.int64))
        pool = pool[self.ds.cik[d0, pool] != cik]
        if pool.size < N_CONTROLS:
            return None
        rng = np.random.default_rng(np.random.SeedSequence(SEED, spawn_key=(int(cik), int(d0))))
        return rng.choice(pool, N_CONTROLS, replace=False)

    def z_of(self, d0: int, j: int, ctl: np.ndarray):
        return (self.ret[d0, j] - self.raw_mean(self.ret[d0, ctl], "control_mean_5", d0)) / self.sig20[d0 - 1, j]

    # -------------------------------------------------------------------- events (AS03)

    def events(self) -> dict:
        if self._events is not None:
            return self._events
        cand, rc = event_candidates(self.filings, self.close_all, self.off, self.data_ord, self.last_i)
        excl: Counter = Counter()
        scored = []
        for (c, d0) in sorted(cand, key=lambda k: (k[1], k[0])):
            items = cand[(c, d0)]
            if "4.02" in items or "3.01" in items:
                excl["items_4.02_3.01"] += 1
                continue
            if self.has_in(self.sess202, c, d0 - 5, d0):
                excl["item202_in_d0-5_d0"] += 1
                continue
            if self.has_in(self.sessdeal, c, d0 - 2, d0):
                excl["offering_form_in_d0-2_d0"] += 1
                continue
            if ({"1.01", "2.01"} & items) and self.has_in(self.sessmerg, c, d0 - 20, d0):
                excl["merger_1.01_2.01_with_deal_form"] += 1
                continue
            dec_ms = self.close_all[self.off + d0]
            es, ea = self.exp_by_cik.get(c, (np.empty(0, np.int64), np.empty(0, np.int64)))
            if ((ea < dec_ms) & (np.abs(es - d0) <= 5)).any():
                excl["within_expected_earnings_pm5"] += 1
                continue
            j = self.prim[d0].get(c)
            if j is None or not self.in_u[d0 - 1, j]:
                excl["not_in_universe_d0-1_and_d0"] += 1
                continue
            if not (c in self.screen and self.screen[c][d0]):
                excl["event_not_screenable"] += 1
                continue
            if not (np.isfinite(self.sig20[d0 - 1, j]) and self.sig20[d0 - 1, j] > 0 and np.isfinite(self.ret[d0, j])):
                excl["no_sigma_or_reaction"] += 1
                continue
            P = self.pools(d0)
            cell = self.cell_of(P, d0, j)
            in_hold = c in P.exp_in
            ctl = self.draw_controls(P, d0, c, cell, in_hold)
            if ctl is None:
                excl["fewer_than_5_controls"] += 1
                continue
            z = float(self.z_of(d0, j, ctl))
            scored.append({"cik": int(c), "d0": int(d0), "j": int(j), "z": z, "items": frozenset(items),
                           "in_hold": bool(in_hold), "cell": cell, "qd": cell // 5, "ctl": ctl})
        rc["scored"] = len(scored)
        long_ev, long_skip = take_one_open([e for e in scored if e["z"] >= Z_TRIGGER])
        bad_ev, bad_skip = take_one_open([e for e in scored if e["z"] <= -Z_TRIGGER])
        items_primary: Counter = Counter()
        for ev in long_ev:
            items_primary.update(set(ev["items"]) | ({"_earnings_in_hold"} if ev["in_hold"] else set()))
        entries = np.array([ev["d0"] + 1 for ev in long_ev], np.int64)
        self._events = {"candidates": rc["candidates_cik_d0"], "report_date_filter": {k: v for k, v in rc.items()
                                                                                      if k.startswith("filings_")},
                        "exclusions": dict(excl), "scored": scored, "long": long_ev, "long_skipped": long_skip,
                        "bad": bad_ev, "bad_skipped": bad_skip, "items_primary": items_primary,
                        "block_counts": blocks_of(entries, self.first_entry, self.last_entry)}
        return self._events

    def block_of(self, entry: int) -> int:
        return (int(entry) - self.first_entry) // BLOCK

    # -------------------------------------------------------------------- no-news movers (S5)

    def movers(self, d0: int) -> list[dict]:
        hit = self._movers.get(d0)
        if hit is not None:
            return hit
        ds, in_u, ret, sig20, med20 = self.ds, self.in_u, self.ret, self.sig20, self.med20
        P = self.pools(d0)
        with np.errstate(invalid="ignore"):
            ok_cols = np.nonzero(in_u[d0] & in_u[d0 - 1] & np.isfinite(ret[d0]) & np.isfinite(sig20[d0 - 1])
                                 & (np.nan_to_num(sig20[d0 - 1]) > 0) & np.isfinite(med20[d0 - 1]))[0]
        out = []
        for j in ok_cols.tolist():
            c = int(ds.cik[d0, j])
            if not (c in self.screen and self.screen[c][d0]) or (c in self.news_flag and self.news_flag[c][d0]):
                continue
            cell = self.cell_of(P, d0, j)
            ctl = self.draw_controls(P, d0, c, cell, c in P.exp_in)
            if ctl is None:
                continue
            if self.z_of(d0, j, ctl) >= Z_TRIGGER:
                out.append({"cik": c, "j": int(j), "cell": cell, "qd": cell // 5, "ctl": ctl})
        self._movers[d0] = out
        return out

    def select_movers(self, ev: dict) -> tuple[list[dict], str]:
        movers = self.movers(ev["d0"])
        pool = [m for m in movers if m["cell"] == ev["cell"]]
        match = "cell"
        if not pool:
            pool = [m for m in movers if m["qd"] == ev["qd"]]
            match = "dv20_quintile" if pool else "none"
        k = min(N_MOVERS, len(pool))
        if not k:
            return [], match
        rng = np.random.default_rng(np.random.SeedSequence(SEED, spawn_key=(ev["cik"], ev["d0"], 2)))
        pick = sorted(int(i) for i in rng.choice(len(pool), k, replace=False))
        return [pool[i] for i in pick], match

    def chan_coverage(self) -> dict:
        """The counts' S5 coverage: shares of primary events with a mover in the same cell, and in the same quintile."""
        long_ev = self.events()["long"]
        cov_cell = cov_dvq = 0
        per_day = []
        by_d0 = defaultdict(list)
        for ev in long_ev:
            by_d0[ev["d0"]].append(ev)
        for d0 in sorted(by_d0):
            movers = self.movers(d0)
            cells, dvqs = {m["cell"] for m in movers}, {m["qd"] for m in movers}
            per_day.append(len(cells))
            for ev in by_d0[d0]:
                cov_cell += ev["cell"] in cells
                cov_dvq += ev["qd"] in dvqs
        n = max(len(long_ev), 1)
        return {"events": len(long_ev), "share_with_cell_matched_mover": round(cov_cell / n, 3),
                "share_with_dv_quintile_mover": round(cov_dvq / n, 3),
                "distinct_mover_cells_per_event_day_median": float(np.median(per_day)) if per_day else 0.0}

    # -------------------------------------------------------------------- twins (S2, S4)

    def twin_screen(self, c: int) -> np.ndarray:
        """[decision t]: the CIK has a primary class in U(t), is screenable at t, and has no 8-K or item 2.02 mapped
        to [t-10, t]. A twin entry s is screened at t = s - 1."""
        hit = self._twin_screen.get(c)
        if hit is not None:
            return hit
        t = np.arange(self.S)
        ok = np.array([c in self.prim[k] for k in range(self.S)], bool)
        ok &= self.screen[c] if c in self.screen else np.zeros(self.S, bool)
        for sess in (self.sess8k.get(c), self.sess202.get(c)):
            if sess is not None and sess.size:
                ok &= (np.searchsorted(sess, t, "right") - np.searchsorted(sess, t - 10, "left")) == 0
        self._twin_screen[c] = ok
        return ok

    def twin_pool(self, ev: dict) -> np.ndarray:
        lo, hi = ev["d0"] + 1 + H + TWIN_GAP, self.last_i - H
        if hi < lo:
            return np.empty(0, np.int64)
        ok = self.twin_screen(ev["cik"])[lo - 1:hi]
        return np.nonzero(ok)[0].astype(np.int64) + lo

    def draw_twins(self, ev: dict) -> list[int]:
        pool = self.twin_pool(ev)
        k = min(N_TWINS, pool.size)
        if not k:
            return []
        rng = np.random.default_rng(np.random.SeedSequence(SEED, spawn_key=(ev["cik"], ev["d0"], 1)))
        return sorted(int(s) for s in rng.choice(pool, k, replace=False))

    def twin_controls(self, cik: int, s: int) -> tuple[dict | None, str]:
        """The twin's held column and its 5 controls by the pools rule with d0 := s - 1."""
        d0 = s - 1
        j = self.prim[d0].get(cik)
        if j is None:
            raise AssertionError("a screened twin has no primary class")
        if not (np.isfinite(self.med20[d0 - 1, j]) and np.isfinite(self.sig20[d0 - 1, j])):
            return None, "no_cell"
        P = self.pools(d0)
        cell = self.cell_of(P, d0, j)
        ctl = self.draw_controls(P, d0, cik, cell, cik in P.exp_in)
        if ctl is None:
            return None, "fewer_than_5_controls"
        return {"cik": cik, "j": int(j), "s": int(s), "cell": cell, "ctl": ctl, "in_hold": cik in P.exp_in}, "ok"

    def twin_coverage(self) -> dict:
        full = part = none = 0
        for ev in self.events()["long"]:
            k = self.twin_pool(ev).size
            full += k >= N_TWINS
            part += 0 < k < N_TWINS
            none += k == 0
        return {"full_20": full, "partial_1_19": part, "none": none}

    # -------------------------------------------------------------------- returns (refused in counts-only mode)

    def hold(self, j, pe_, px) -> dict:
        """Close-to-close returns with split factors and cash dividends in (entry, exit]. The entry issuer is the
        issuer at the decision (ds.cik at entry - 1, or at entry when that is 0); another issuer at the entry session
        leaves the leg unfilled (owner_change_at_entry, A5). An issuer change inside (entry, scheduled exit] (a nonzero
        ds.cik that differs; a zero is no change) ends the leg at its last bar before the change (owner change, treated
        as a delisting). Otherwise a missing exit bar exits at the next available close when that bar belongs to the
        entry issuer (halt); else, or with no later bar, at the last close at or before the scheduled exit
        (delisting). A5, A6, A26."""
        if self.counts_only:
            raise RuntimeError("counts-only scan: no forward return may be computed")
        j, pe_, px = (np.atleast_1d(np.asarray(a, np.int64)) for a in (j, pe_, px))
        if np.any(px <= pe_):
            raise ValueError("exit must come after entry")
        cik, last = self.ds.cik, self.S - 1
        cik0 = cik[np.maximum(pe_ - 1, 0), j]                         # the issuer at the decision (A26)
        cik0 = np.where(cik0 > 0, cik0, cik[pe_, j])
        c_entry = cik[pe_, j]
        at_entry = self.has[pe_, j] & (c_entry != 0) & (c_entry != cik0)   # another issuer at entry: unfilled (A5)
        filled = self.has[pe_, j] & ~at_entry
        steps = np.arange(1, int((px - pe_).max()) + 1)
        t = pe_[:, None] + steps[None, :]
        c_t = cik[np.minimum(t, last), j[:, None]]
        change = (t <= px[:, None]) & (c_t != 0) & (c_t != cik0[:, None])
        changed = change.any(axis=1)
        owner = filled & changed
        t_star = np.where(changed, pe_ + 1 + change.argmax(axis=1), px)   # the first session of another issuer
        has_x = self.has[px, j]
        nxt, prv = self.next_bar[px, j], self.prev_bar[px, j]
        later = nxt < self.S
        same = later & (cik0 > 0) & (cik[np.minimum(nxt, last), j] == cik0)
        exit_p = np.where(has_x, px, np.where(same, nxt, prv))
        exit_p = np.where(owner, self.prev_bar[np.maximum(t_star - 1, 0), j], exit_p)
        exit_p = np.where(filled, exit_p, pe_)
        inside = self.cum[px + 1, j] - self.cum[pe_, j]
        with np.errstate(invalid="ignore", divide="ignore"):
            gross = (self.adj[exit_p, j] + self.ds.div_cum[exit_p, j] - self.ds.div_cum[pe_, j]) / self.adj[pe_, j] - 1.0
        plain = filled & ~owner & ~has_x
        rejected, last_bar = plain & later & ~same, plain & ~later
        return {"gross": np.where(filled, gross, np.nan), "filled": filled, "exit_p": np.where(filled, exit_p, -1),
                "halt": plain & same, "delist": rejected | last_bar | owner, "delist_last_bar": last_bar,
                "halt_rejected_other_cik": rejected, "owner_change": owner, "owner_change_at_entry": at_entry,
                "gap": filled & ~owner & has_x & (inside < px - pe_ + 1)}

    def daily(self, j: int, pe_: int, exit_p: int) -> np.ndarray:
        """Daily returns of one leg on sessions pe_+1..exit_p (previous bar to bar; 0 without a bar)."""
        if self.counts_only:
            raise RuntimeError("counts-only scan: no forward return may be computed")
        t = np.arange(pe_ + 1, exit_p + 1)
        out = np.zeros(t.size)
        if not t.size:
            return out
        bar = self.has[t, j]
        pb = self.prev_bar[t - 1, j]
        ok = bar & (pb >= pe_)
        tt, bb = t[ok], pb[ok]
        out[ok] = (self.adj[tt, j] + self.ds.div_cum[tt, j] - self.ds.div_cum[bb, j]) / self.adj[bb, j] - 1.0
        return out

    def measure(self, positions: list[dict], *, stress: bool = False) -> list[dict]:
        """Per position (j, entry, exit, ctl): event leg, control mean (sentinel-whitelisted), y and net, in bps."""
        if not positions:
            return []
        j = np.array([p["j"] for p in positions], np.int64)
        pe_ = np.array([p["entry"] for p in positions], np.int64)
        px = np.array([p["exit"] for p in positions], np.int64)
        ev = self.hold(j, pe_, px)
        owner = np.repeat(np.arange(len(positions)), [len(p["ctl"]) for p in positions])
        cj = np.concatenate([np.asarray(p["ctl"], np.int64) for p in positions])
        ctl = self.hold(cj, pe_[owner], px[owner])
        out = []
        for i, p in enumerate(positions):
            mine = owner == i
            ok = mine & ctl["filled"]
            last = max(int(px[i]), int(ev["exit_p"][i]), int(ctl["exit_p"][mine].max(initial=-1)))
            cmean = float(self.raw_mean(ctl["gross"][ok], "control_mean_5", last)) if ok.any() else float("nan")
            gross = float(ev["gross"][i])
            if stress and ev["delist"][i]:
                gross = (1.0 + gross) * (1.0 + SHUMWAY) - 1.0
            y = gross - cmean
            cost = float(pe.cost_bps_side(self.med20[p["entry"] - 1, p["j"]]))
            realised = bool(ev["filled"][i]) and math.isfinite(cmean)
            out.append({"filled": bool(ev["filled"][i]), "realised": realised, "exit_p": int(ev["exit_p"][i]),
                        "halt": bool(ev["halt"][i]), "delist": bool(ev["delist"][i]),
                        "delist_last_bar": bool(ev["delist_last_bar"][i]),
                        "halt_rejected_other_cik": bool(ev["halt_rejected_other_cik"][i]),
                        "owner_change": bool(ev["owner_change"][i]),
                        "owner_change_at_entry": bool(ev["owner_change_at_entry"][i]), "gap": bool(ev["gap"][i]),
                        "controls_filled": int(ok.sum()), "controls_unfilled": int((mine & ~ctl["filled"]).sum()),
                        "control_halts": int((mine & ctl["halt"]).sum()),
                        "control_delists": int((mine & ctl["delist"]).sum()),
                        "control_halts_rejected_other_cik": int((mine & ctl["halt_rejected_other_cik"]).sum()),
                        "control_owner_changes": int((mine & ctl["owner_change"]).sum()),
                        "control_owner_changes_at_entry": int((mine & ctl["owner_change_at_entry"]).sum()),
                        "ctl_exit_p": [int(x) for x in ctl["exit_p"][mine]], "ctl_cols": [int(x) for x in cj[mine]],
                        "last_session": last, "cost_bps_side": cost,
                        "y_bps": y * 1e4 if realised else float("nan"),
                        "net_bps": (y * 1e4 - 2.0 * cost) if realised else float("nan")})
        return out

    def realised_202(self, cik: int, entry: int, exit_p: int) -> bool:
        a = self.acc202.get(cik)
        if a is None or not a.size:
            return False
        lo, hi = self.close_all[self.off + entry], self.close_all[self.off + exit_p]
        return bool(np.searchsorted(a, hi, "right") - np.searchsorted(a, lo, "right"))

    def sigma_hold(self, d0: int, j: int) -> float:
        """R = max(sigma_20, 0.25 x ATR_14 / close, 1%) x sqrt(20), at d0, as a fraction."""
        sig = float(self.sig20[d0, j])
        floor = ATR_FLOOR * float(self.atr14[d0, j]) / float(self.ds.close[d0, j])
        return float(np.nanmax([sig, floor, R_FLOOR])) * math.sqrt(H)


def _any_between(a: np.ndarray, lo, hi) -> np.ndarray:
    """Vectorised over instants: any element of sorted `a` in (lo, hi]."""
    return (np.searchsorted(a, hi, "right") - np.searchsorted(a, lo, "right")) > 0


# ------------------------------------------------------------------------------------------------ admission counts


def admission_counts(scan: Scan) -> dict:
    """Counts only (no forward return): run 4's AS03 figures recomputed by the engine, the protocol MDE and the
    engine's own twin and mover coverage."""
    ev = scan.events()
    long_ev, n = ev["long"], len(ev["long"])
    blocks = ev["block_counts"]
    y2026 = [scan.days[e["d0"] + 1] >= CUT_2026 for e in long_ev]
    out = {
        "candidates": ev["candidates"], "exclusions": ev["exclusions"], "scored": len(ev["scored"]),
        "triggered_good_news_z_ge_2": sum(1 for e in ev["scored"] if e["z"] >= Z_TRIGGER),
        "triggered_bad_news_z_le_-2_report_only": sum(1 for e in ev["scored"] if e["z"] <= -Z_TRIGGER),
        "primary_long_events_n": n, "skipped_open_position": ev["long_skipped"],
        "bad_news_kept_report_only": len(ev["bad"]), "bad_news_skipped_open_position": ev["bad_skipped"],
        "primary_2025_entries": int(sum(not y for y in y2026)), "primary_2026_entries": int(sum(y2026)),
        "primary_by_item_top": dict(sorted(ev["items_primary"].items(), key=lambda kv: (-kv[1], kv[0]))[:12]),
        "primary_by_item_all": dict(sorted(ev["items_primary"].items(), key=lambda kv: (-kv[1], kv[0]))),
        "block_counts_20_sessions": blocks,
        "chan_no_news_coverage_S5": scan.chan_coverage(),
        "twin_coverage_engine_rule": scan.twin_coverage(),
        "report_date_filter_S6": ev["report_date_filter"],
    }
    out["mde_primary"] = event_mde(n, blocks)
    out["mde_alpha_0_10"] = event_mde(n, blocks, m=1, q=ALPHA)
    return out


RUN4_COMPARED = ("candidates", "exclusions", "scored", "triggered_good_news_z_ge_2",
                 "triggered_bad_news_z_le_-2_report_only", "primary_long_events_n", "skipped_open_position",
                 "bad_news_kept_report_only", "bad_news_skipped_open_position", "primary_2025_entries",
                 "primary_2026_entries", "primary_by_item_top", "block_counts_20_sessions", "report_date_filter_S6",
                 "chan_no_news_coverage_S5", "mde_primary")


def top_items_equal(ref_top: dict | None, engine_all: dict | None, k: int = 12) -> bool:
    """Run 4's top-k item counts (most_common(k): which tied items fill the last places is arbitrary) against the
    engine's full tally: run 4 lists at most k items, every listed item has exactly that count in the engine, and the
    engine's k largest counts equal run 4's counts as multisets."""
    ref, mine = dict(ref_top or {}), dict(engine_all or {})
    if len(ref) > k or any(mine.get(item) != count for item, count in ref.items()):
        return False
    return sorted(sorted(mine.values(), reverse=True)[:k]) == sorted(ref.values())


def run4_fields_equal(counts: dict, ref: dict) -> dict:
    """Each RUN4_COMPARED field of the engine's admission counts against run 4's COUNTS.json AS03 block (the top-12
    items against the engine's full tally, primary_by_item_all)."""
    mine = json.loads(json.dumps(counts))
    return {k: (top_items_equal(ref.get(k), mine.get("primary_by_item_all")) if k == "primary_by_item_top"
                else mine.get(k) == ref.get(k))
            for k in RUN4_COMPARED}


def admission_verdict(counts: dict, expected_n: int, expected_blocks, run4_ref: dict | None) -> dict:
    """Spec §8.3 and protocol §4: reproduce run 4 (n, blocks and every compared count; no run-4 counts = fail), MDE at
    most 300 bps, n >= 60, G >= 10."""
    n, blocks = counts["primary_long_events_n"], list(counts["block_counts_20_sessions"])
    mde = counts["mde_primary"]
    fields = run4_fields_equal(counts, run4_ref) if run4_ref is not None else {}
    checks = {"reproduces_run4_n": n == expected_n, "reproduces_run4_blocks": blocks == list(expected_blocks),
              "reproduces_run4_all_fields": bool(fields) and all(fields.values()),
              "mde_at_most_300": mde["MDE_bps"] <= MAX_MDE_BPS, "n_at_least_60": n >= MIN_N,
              "G_at_least_10": mde["G"] >= MIN_G}
    return {"checks": checks, "passed": all(checks.values()), "expected_n": expected_n,
            "expected_blocks": list(expected_blocks), "run4_fields_equal": fields}


# ------------------------------------------------------------------------------------------------ statistics


def block_hac(y, blocks) -> dict:
    """Block-sum HAC t: residual block sums e_g, Var = (sum e_g^2 + 2 sum e_g e_{g+1}) / n^2 (uniform kernel, lag 1
    across blocks), Bartlett weight 0.5 if that is not positive; adjacency is by block index (empty blocks give 0);
    one-sided p (H1: mean > 0) from t with df G - 1, G = non-empty blocks."""
    y = np.asarray(y, np.float64)
    b = np.asarray(blocks, np.int64)
    n = len(y)
    if n < 2:
        return {"n": n, "mean": float(y.mean()) if n else None, "se": None, "t": None, "df": None, "p": None,
                "kernel": None}
    mean = float(y.mean())
    e = np.bincount(b - b.min(), weights=y - mean)
    s0, s1 = float(e @ e), float(e[:-1] @ e[1:]) if e.size > 1 else 0.0
    var, kernel = (s0 + 2 * s1) / n ** 2, "uniform_lag1"
    if not var > 0:
        var, kernel = (s0 + s1) / n ** 2, "bartlett_0.5_fallback"
    G = int(np.unique(b).size)
    if not var > 0 or G < 2:
        return {"n": n, "mean": mean, "se": None, "t": None, "df": G - 1, "p": None, "kernel": kernel}
    se = math.sqrt(var)
    t = mean / se
    return {"n": n, "mean": mean, "se": se, "t": t, "df": G - 1, "p": float(stats.t.sf(t, G - 1)), "kernel": kernel}


def primary_test(y_bps, blocks, draws: int = BOOT_DRAWS, seed: int = SEED) -> dict:
    """Spec §5: p = max(wild cluster bootstrap-t p, block-HAC p); CR1 alongside."""
    y = np.asarray(y_bps, np.float64)
    boot = pe.wild_cluster_bootstrap_p(y, np.asarray(blocks, np.int64), draws, seed=seed)
    hac = block_hac(y, blocks)
    p = max(boot["p"], hac["p"]) if boot["p"] is not None and hac["p"] is not None else None
    return {"n": len(y), "mean_bps": boot["mean"], "p_one_sided": p, "p_bootstrap": boot["p"], "p_hac": hac["p"],
            "cr1": {"se_bps": boot["se"], "t": boot["t"], "clusters": boot["clusters"]},
            "hac": {k: hac[k] for k in ("se", "t", "df", "kernel")}, "bootstrap_draws": draws, "seed": seed}


def stacked_contrast(y_a, blocks_a, y_b, blocks_b) -> dict:
    """mean(a) - mean(b) from y = c + d*1[a] with CR1 SEs clustered on entry blocks (K = 2)."""
    ya, yb = np.asarray(y_a, np.float64), np.asarray(y_b, np.float64)
    if not len(ya) or not len(yb):
        return {"n_a": len(ya), "n_b": len(yb), "diff_bps": None, "se_bps": None, "t": None, "clusters": 0}
    y = np.concatenate([ya, yb])
    d = np.concatenate([np.ones(len(ya)), np.zeros(len(yb))])
    g = np.concatenate([np.asarray(blocks_a, np.int64), np.asarray(blocks_b, np.int64)])
    X = np.column_stack([np.ones(len(y)), d])
    xtx_inv = np.linalg.inv(X.T @ X)
    beta = xtx_inv @ X.T @ y
    u = y - X @ beta
    codes, G = pe.cluster_codes(g)
    s = np.zeros((G, 2))
    np.add.at(s, codes, X * u[:, None])
    N, K = len(y), 2
    V = (G / (G - 1) * (N - 1) / (N - K) if G > 1 else float("nan")) * xtx_inv @ (s.T @ s) @ xtx_inv
    se = math.sqrt(V[1, 1]) if np.isfinite(V[1, 1]) and V[1, 1] > 0 else None
    diff = float(beta[1])
    return {"n_a": len(ya), "n_b": len(yb), "diff_bps": diff, "se_bps": se, "t": diff / se if se else None,
            "clusters": G}


def quarter_table(y, quarters) -> dict:
    by: dict = defaultdict(list)
    for v, q in zip(y, quarters):
        by[q].append(float(v))
    table = {q: {"n": len(v), "mean_y_bps": _r(np.mean(v)), "sign": int(np.sign(np.mean(v)))}
             for q, v in sorted(by.items())}
    qual = [q for q, row in table.items() if row["n"] >= MIN_QUARTER_EVENTS]
    pos = [q for q in qual if np.mean(by[q]) > 0]
    return {"by_quarter": table, "quarters_with_30_plus": len(qual), "positive_of_those": len(pos),
            "passes_two_thirds": bool(qual) and 3 * len(pos) >= 2 * len(qual)}


def decide(*, n_realised: int, quarters_30: int, p, net_mean_bps, twin_contrast_bps, mover_contrast_bps,
           quarter_pass: bool, kill_p, alpha: float = ALPHA, alpha_kill: float = ALPHA_KILL) -> str:
    """Spec §6, fail closed, in order: INSUFFICIENT_SAMPLE, SHORTLIST_FOR_FORWARD, KILLED_ECONOMIC, UNRESOLVED.
    kill_p is max(bootstrap p, block-HAC p) for H1: mean(cost_rt - y) > 0 (A12)."""
    def positive(x) -> bool:
        return x is not None and math.isfinite(x) and x > 0

    if n_realised < MIN_N or quarters_30 < MIN_QUARTERS:
        return "INSUFFICIENT_SAMPLE"
    if (p is not None and math.isfinite(p) and p <= alpha and positive(net_mean_bps) and positive(twin_contrast_bps)
            and positive(mover_contrast_bps) and quarter_pass):
        return "SHORTLIST_FOR_FORWARD"
    if kill_p is not None and math.isfinite(kill_p) and kill_p <= alpha_kill:
        return "KILLED_ECONOMIC"
    return "UNRESOLVED"


def upper_bound_95(mean_bps, hac: dict):
    if mean_bps is None or hac.get("se") is None or not hac.get("df"):
        return None
    return float(mean_bps + stats.t.ppf(0.95, hac["df"]) * hac["se"])


def annual_sharpe(x) -> float:
    s = pe.sharpe(x)
    return s * math.sqrt(252) if math.isfinite(s) else float("nan")


def _bs_atm(sigma_annual: float, days: float) -> float:
    """At-the-money Black-Scholes call at r = 0, as a fraction of the underlying."""
    if days <= 0 or not sigma_annual > 0:
        return 0.0
    v = sigma_annual * math.sqrt(days / 365.0)
    return 2.0 * stats.norm.cdf(v / 2.0) - 1.0


def h_opt_bps(sigma_annual: float, hold_days: float, med20: float) -> float:
    s = next(sp for floor, sp in OPT_SPREAD if float(np.nan_to_num(med20, nan=0.0)) >= floor)
    c0 = _bs_atm(sigma_annual, OPT_TENOR_DAYS)
    ch = _bs_atm(sigma_annual, OPT_TENOR_DAYS - hold_days)
    return 1e4 * (s * c0 + OPT_K * (c0 - ch)) / OPT_DELTA


# ------------------------------------------------------------------------------------------------ conjunction power (S5)


def conjunction_power(effects=CONJ_EFFECTS, *, n_sims: int = 2000, draws: int = BOOT_DRAWS,
                      block_counts=EXPECTED_BLOCKS, rho: float = RHO, sigma_bps: float = SIGMA_H,
                      cost_bps: float = CONJ_COST_BPS, alpha: float = ALPHA, seed: int = SEED,
                      first: date = FIRST, last: date = LAST) -> dict:
    """Monte Carlo power of the full SHORTLIST conjunction on simulated y (no market data).

    Model: y = effect + sigma (sqrt(rho) f_g + sqrt(1 - rho) e), with f an MA(1) block factor whose lag-1 correlation is
    1/4 (so within-block pairs correlate at rho and adjacent-block pairs at rho/4, the DEFF_HAC model) and lag >= 2
    correlation 0. Events sit in run 4's 20-session entry blocks, at fixed seeded sessions, mapped to calendar quarters
    on the NYSE calendar. Twins (run-4 coverage: 476 events with 20, 48 with 10, the last 61 with none) sit in uniformly
    drawn later blocks; no-news movers (5 for 98.3% of events) share their event's block; both have zero effect and
    the same factor process. Each condition of spec §6 is applied as the engine applies it, with the run's 9,999
    bootstrap draws by default. Common random numbers across effects. The A12 kill test runs on cost - y with the
    same blocks, draws and seed. Defaults: 2,000 simulations (about 70 s on an M2), so a power estimate has a standard
    error of at most 1.1 points."""
    m = np.asarray(block_counts, np.int64)
    nb, n = len(m), int(m.sum())
    blocks = np.repeat(np.arange(nb), m)
    days = nyse_sessions(first, last)
    first_entry, last_entry = MIN_BARS + 1, len(days) - 1 - H
    rng0 = np.random.default_rng(np.random.SeedSequence(seed, spawn_key=(30,)))
    entry = np.minimum(first_entry + BLOCK * blocks + rng0.integers(0, BLOCK, n), last_entry)
    quarters = [pe._season(days[e]) for e in entry]
    qcodes, nq = pe.cluster_codes(quarters)
    q_n = np.bincount(qcodes, minlength=nq)
    q_ok = q_n >= MIN_QUARTER_EVENTS
    k_tw = np.zeros(n, np.int64)
    k_tw[:RUN4_TWINS_FULL] = N_TWINS
    k_tw[RUN4_TWINS_FULL:RUN4_TWINS_FULL + RUN4_TWINS_PARTIAL] = N_TWINS // 2
    tw_owner = np.repeat(np.arange(n), k_tw)
    lo = np.minimum(blocks[tw_owner] + 1, nb - 1)
    tw_block = lo + np.floor(rng0.random(tw_owner.size) * (nb - lo)).astype(np.int64)
    has_mover = np.zeros(n, bool)
    has_mover[rng0.permutation(n)[:int(round(RUN4_MOVER_SHARE * n))]] = True
    mv_block = np.repeat(blocks[has_mover], N_MOVERS)
    theta = 2.0 - math.sqrt(3.0)                 # theta / (1 + theta^2) = 1/4
    a, b = sigma_bps * math.sqrt(rho), sigma_bps * math.sqrt(1.0 - rho)
    keys = [float(e) for e in effects]
    tally = {e: Counter() for e in keys}
    for sim in range(n_sims):
        rng = np.random.default_rng(np.random.SeedSequence(seed, spawn_key=(31, sim)))
        u = rng.standard_normal(nb + 1)
        f = (u[1:] + theta * u[:-1]) / math.sqrt(1.0 + theta * theta)
        noise = a * f[blocks] + b * rng.standard_normal(n)
        twin_mean = float((a * f[tw_block] + b * rng.standard_normal(tw_block.size)).mean())
        mover_mean = float((a * f[mv_block] + b * rng.standard_normal(mv_block.size)).mean())
        for eff in keys:
            y = eff + noise
            mean = float(y.mean())
            test = primary_test(y, blocks, draws, seed=seed)
            kill = primary_test(cost_bps - y, blocks, draws, seed=seed)
            qmean = np.bincount(qcodes, weights=y, minlength=nq) / np.maximum(q_n, 1)
            qual = int(q_ok.sum())
            q_pass = qual > 0 and 3 * int((qmean[q_ok] > 0).sum()) >= 2 * qual
            p_ok = test["p_one_sided"] is not None and test["p_one_sided"] <= alpha
            conds = {"p_le_alpha": p_ok, "net_mean_positive": mean - cost_bps > 0,
                     "event_minus_twin_positive": mean - twin_mean > 0,
                     "event_minus_mover_positive": mean - mover_mean > 0, "quarter_signs_two_thirds": q_pass}
            label = decide(n_realised=n, quarters_30=qual, p=test["p_one_sided"], net_mean_bps=mean - cost_bps,
                           twin_contrast_bps=mean - twin_mean, mover_contrast_bps=mean - mover_mean,
                           quarter_pass=q_pass, kill_p=kill["p_one_sided"], alpha=alpha)
            tally[eff].update({k: int(v) for k, v in conds.items()})
            for key, pv in (("p_bootstrap", test["p_bootstrap"]), ("p_hac", test["p_hac"])):
                tally[eff][f"{key}_le_alpha"] += pv is not None and pv <= alpha
            tally[eff]["shortlist"] += label == "SHORTLIST_FOR_FORWARD"
            tally[eff]["killed"] += label == "KILLED_ECONOMIC"
    by = {}
    for eff in keys:
        t = tally[eff]
        by[f"{eff:g}"] = {"power_p_condition_only": round(t["p_le_alpha"] / n_sims, 4),
                          "rate_p_bootstrap_alone_le_alpha": round(t["p_bootstrap_le_alpha"] / n_sims, 4),
                          "rate_p_hac_alone_le_alpha": round(t["p_hac_le_alpha"] / n_sims, 4),
                          "power_shortlist_conjunction": round(t["shortlist"] / n_sims, 4),
                          "pass_rates": {k: round(t[k] / n_sims, 4) for k in
                                         ("net_mean_positive", "event_minus_twin_positive",
                                          "event_minus_mover_positive", "quarter_signs_two_thirds")},
                          "killed_economic_rate": round(t["killed"] / n_sims, 4)}
    return {"basis": "simulated y only (no market data); spec §6 conjunction as the engine applies it",
            "reading": "at effect 0 the three p-rates are the sizes of the p-condition (max), of the bootstrap alone and "
                       "of the block HAC alone at alpha; above 0 they are powers; killed_economic_rate applies the A12 "
                       "dual-method rule at alpha 0.05 with cost_rt fixed at cost_round_trip_bps",
            "effects_bps": [f"{e:g}" for e in keys], "n_sims": n_sims, "bootstrap_draws": draws, "seed": seed,
            "alpha_one_sided": alpha, "rho": rho, "sigma_bps": round(sigma_bps, 2), "cost_round_trip_bps": cost_bps,
            "block_counts": [int(x) for x in m], "n_events": n, "quarters": {q: int(c) for q, c in
                                                                           zip(sorted(set(quarters)), q_n)},
            "twins": {"events_with_20": RUN4_TWINS_FULL, "events_with_10": RUN4_TWINS_PARTIAL,
                      "events_with_none": n - RUN4_TWINS_FULL - RUN4_TWINS_PARTIAL},
            "mover_share": RUN4_MOVER_SHARE, "by_effect_bps": by}


# ------------------------------------------------------------------------------------------------ the study


def _summary(y, blocks) -> dict:
    y = np.asarray(y, np.float64)
    if not len(y):
        return {"n": 0, "mean_bps": None}
    cr = pe.cr1_mean(y, blocks)
    hac = block_hac(y, blocks)
    return {"n": len(y), "mean_bps": _r(y.mean()), "median_bps": _r(np.median(y)), "cr1_t": _r(cr["t"], 3),
            "hac_t": _r(hac["t"], 3), "share_positive": _r((y > 0).mean(), 3)}


def _tradable(rows: list[dict]) -> dict:
    """At most SLOTS concurrent positions, first come by d0, ties by larger z; notional = min(cap, R$ / sigma_hold);
    P&L = notional x net y (benchmark-relative)."""
    order = sorted(rows, key=lambda r: (r["d0"], -r["z"], r["cik"]))
    out = {"basis": "benchmark-relative (control-netted) P&L = notional x net y; not an unhedged long's P&L",
           "slots": SLOTS, "notional_cap_usd": NOTIONAL_CAP_USD, "realised_events": len(order)}
    taken, open_exits = [], []
    for r in order:
        open_exits = [x for x in open_exits if x >= r["entry"]]
        if len(open_exits) >= SLOTS:
            continue
        open_exits.append(r["exit_p"])
        taken.append(r)
    out["events_taken"] = len(taken)
    out["share_taken"] = _r(len(taken) / len(order), 4) if order else None
    seq = sorted(taken, key=lambda r: (r["exit_p"], r["d0"], -r["z"], r["cik"]))
    for risk in RISK_LEVELS_USD:
        notional = np.array([min(NOTIONAL_CAP_USD, risk / r["sigma_hold"]) for r in seq])
        pnl = notional * np.array([r["net_bps"] for r in seq]) / 1e4
        cum = np.cumsum(pnl)
        peak = np.maximum.accumulate(np.concatenate([[0.0], cum]))[1:]
        streak = best = 0
        for v in pnl:
            streak = streak + 1 if v < 0 else 0
            best = max(best, streak)
        out[f"risk_{int(risk)}"] = {"total_usd": _r(cum[-1] if len(cum) else 0.0), "max_drawdown_usd":
                                    _r(float((peak - cum).max()) if len(cum) else 0.0), "longest_losing_streak": best,
                                    "mean_notional_usd": _r(notional.mean() if len(notional) else None),
                                    "capped_at_notional_cap": int((notional >= NOTIONAL_CAP_USD).sum())}
    return out


def _calendar(scan: Scan, rows: list[dict]) -> dict:
    """Spec §5 (M5): daily equal-weighted netted return over the positions in the portfolio (A8)."""
    S = scan.S
    n_pos = np.zeros(S)
    gsum = np.zeros(S)
    csum = np.zeros(S)
    moves = np.zeros(S)
    for r in rows:
        e, x = r["entry"], r["exit_p"]
        n_pos[e:x + 1] += 1
        leg = scan.daily(r["j"], e, x)
        filled = [(c, cx) for c, cx in zip(r["ctl_cols"], r["ctl_exit_p"]) if cx >= 0]
        cm = np.zeros((len(filled), x - e))
        for k, (c, cx) in enumerate(filled):
            part = scan.daily(c, e, min(cx, x))
            cm[k, :part.size] = part
        gsum[e + 1:x + 1] += leg - scan.raw_mean(cm, "control_mean_5", x)
        cost = r["cost_bps_side"] / 1e4
        csum[e] += cost
        csum[x] += cost
        moves[e] += 1
        moves[x] += 1
    span = slice(scan.first_entry, S)
    with np.errstate(invalid="ignore", divide="ignore"):
        gross = np.where(n_pos > 0, gsum / n_pos, 0.0)
        net1 = np.where(n_pos > 0, (gsum - csum) / n_pos, 0.0)
        net2 = np.where(n_pos > 0, (gsum - 2 * csum) / n_pos, 0.0)
        turn = np.where(n_pos > 0, moves / (2 * n_pos), 0.0)
    return {"gross": gross[span], "net1": net1[span], "net2": net2[span], "n_pos": n_pos[span],
            "turnover": turn[span], "sessions": np.arange(S)[span]}


LEG_FLAGS = ("halt", "delist", "delist_last_bar", "halt_rejected_other_cik", "owner_change", "owner_change_at_entry")
CONTROL_FLAGS = ("control_halts", "control_delists", "control_halts_rejected_other_cik", "control_owner_changes",
                 "control_owner_changes_at_entry")


def _leg_counts(measured: list[dict]) -> dict:
    """Halt, delisting, rejected-halt and owner-change counts of legs and of their controls (A26)."""
    out = {f"legs_{k}": int(sum(m[k] for m in measured)) for k in LEG_FLAGS}
    out.update({k: int(sum(m[k] for m in measured)) for k in CONTROL_FLAGS})
    return out


def _delisting_split(scan: Scan, rows: list[dict]) -> dict:
    """Report-only (A26, spec §9 C10): delisted event legs as possible renames, merger completions and the rest."""
    out = Counter({"possible_rename": 0, "merger_completion": 0, "other": 0})
    for r in rows:
        if not (r["filled"] and r["delist"]):
            continue
        if pe.possible_renames(scan, [r])["possible_renames"]:
            out["possible_rename"] += 1
        elif scan.has_in(scan.sessmerg, r["cik"], -(10 ** 9), r["exit_p"]):
            out["merger_completion"] += 1
        else:
            out["other"] += 1
    return dict(out)


def check_event_set(ev: dict, expected_events) -> None:
    """Spec §9 C7: the run must rebuild the admitted n and entry-block counts before any forward return."""
    if expected_events is None:
        raise ValueError("refused: study() needs expected_events=(n, block_counts) from the admission")
    n_obs, blocks_obs = len(ev["long"]), [int(x) for x in ev["block_counts"]]
    n_exp, blocks_exp = int(expected_events[0]), [int(x) for x in expected_events[1]]
    if (n_obs, blocks_obs) != (n_exp, blocks_exp):
        raise EventSetMismatch(f"event_set_mismatch: observed n {n_obs} blocks {blocks_obs}; admitted n {n_exp} "
                               f"blocks {blocks_exp}")


def study(bundle: Bundle, *, n_trials_run: int, n_trials_registration: int | None = None, sr_var: float | None = None,
          draws: int = BOOT_DRAWS, cutoff: date = CUT_2026, expected_events=None) -> dict:
    """The single evaluation. Returns {'result', 'ledger', 'twin_ledger', 'calendar_rows'}; nothing is written.
    expected_events = (n, block_counts) from the admission; any difference stops before a forward return."""
    if expected_events is None:
        raise ValueError("refused: study() needs expected_events=(n, block_counts) from the admission")
    scan = Scan(bundle, cutoff=cutoff)
    ev = scan.events()
    check_event_set(ev, expected_events)
    cut = scan.cut_idx
    days = scan.days

    def quarter(entry: int) -> str:
        return pe._season(days[entry])

    # ------------------------------------------------ events
    long_ev = ev["long"]
    pos = [{"j": e["j"], "entry": e["d0"] + 1, "exit": e["d0"] + 1 + H, "ctl": e["ctl"]} for e in long_ev]
    meas = scan.measure(pos)
    stress = scan.measure(pos, stress=True)
    rows = []
    for e, m, st in zip(long_ev, meas, stress):
        entry = e["d0"] + 1
        r = {**e, **m, "entry": entry, "exit": entry + H, "block": scan.block_of(entry), "quarter": quarter(entry),
             "tier": cost_tier(scan.med20[e["d0"], e["j"]]), "y_stress_bps": st["y_bps"],
             "in_scope": max(m["last_session"], entry + H) >= cut}
        if m["filled"]:
            r["realised_202"] = scan.realised_202(e["cik"], entry, m["exit_p"])
        r["sigma_hold"] = scan.sigma_hold(e["d0"], e["j"])
        rows.append(r)
    real = [r for r in rows if r["realised"]]
    y = np.array([r["y_bps"] for r in real])
    net = np.array([r["net_bps"] for r in real])
    blk = np.array([r["block"] for r in real], np.int64)
    test = primary_test(y, blk, draws) if len(y) >= 2 else {"n": len(y), "mean_bps": None, "p_one_sided": None,
                                                              "p_bootstrap": None, "p_hac": None, "cr1": {},
                                                              "hac": {"se": None, "t": None, "df": None}}
    quarters = quarter_table(y, [r["quarter"] for r in real])
    cost_rt = np.array([2 * r["cost_bps_side"] for r in real])
    mean_cost = float(cost_rt.mean()) if real else None
    kill = (primary_test(cost_rt - y, blk, draws) if len(y) >= 2
            else {"p_one_sided": None, "p_bootstrap": None, "p_hac": None, "mean_bps": None})

    # ------------------------------------------------ twins
    twin_rows, twin_counts = [], Counter()
    for r in rows:
        draws_s = scan.draw_twins(r)
        r["twins_drawn"] = len(draws_s)
        twin_counts["drawn"] += len(draws_s)
        tw_pos = []
        for s in draws_s:
            tw, why = scan.twin_controls(r["cik"], s)
            if tw is None:
                twin_counts[f"unmatched_{why}"] += 1
                continue
            tw_pos.append({**tw, "entry": s, "exit": s + H})
        tm = scan.measure(tw_pos)
        twin_counts.update(_leg_counts(tm))
        r["twin_y"] = []
        for tw, m in zip(tw_pos, tm):
            twin_counts["filled"] += m["filled"]
            if not m["realised"]:
                twin_counts["unrealised"] += 1
                continue
            row = {"event_cik": r["cik"], "event_d0": r["d0"], "s": tw["s"], "y_bps": m["y_bps"],
                   "net_bps": m["net_bps"], "block": scan.block_of(tw["s"]), "quarter": quarter(tw["s"]),
                   "in_scope": max(m["last_session"], tw["s"] + H) >= cut, "exit_p": m["exit_p"],
                   "event_realised": r["realised"], "event_key": (r["cik"], r["d0"])}
            twin_rows.append(row)
            r["twin_y"].append(m["y_bps"])
            if not row["in_scope"]:
                r.setdefault("twin_y_pre", []).append(m["y_bps"])
    tw_real = twin_rows
    twin_contrast = stacked_contrast(y, blk, [t["y_bps"] for t in tw_real], [t["block"] for t in tw_real])
    paired = [r for r in real if r["twin_y"]]
    paired_d = [r["y_bps"] - float(np.mean(r["twin_y"])) for r in paired]
    cover = Counter("full_20" if r["twins_drawn"] >= N_TWINS else ("partial_1_19" if r["twins_drawn"] else "none")
                    for r in rows)

    # ------------------------------------------------ no-news movers
    mover_y, mover_blocks, mover_match = [], [], Counter()
    mover_counts = Counter()
    for r in rows:
        sel, match = scan.select_movers(r)
        r["mover_match"] = match
        mover_match[match] += 1
        mpos = [{"j": mv["j"], "entry": r["entry"], "exit": r["exit"], "ctl": mv["ctl"]} for mv in sel]
        r["mover_y"], r["mover_y_pre"] = [], []
        mm = scan.measure(mpos)
        mover_counts.update(_leg_counts(mm))
        for m in mm:
            mover_counts["selected"] += 1
            m_scope = max(m["last_session"], r["exit"]) >= cut
            r["in_scope"] = bool(r["in_scope"] or m_scope)          # A16: the row's scope covers its movers
            if not m["realised"]:
                mover_counts["unrealised"] += 1
                continue
            r["mover_y"].append(m["y_bps"])
            if not m_scope:
                r["mover_y_pre"].append(m["y_bps"])
            mover_y.append(m["y_bps"])
            mover_blocks.append(r["block"])
    mover_contrast = stacked_contrast(y, blk, mover_y, mover_blocks)

    # ------------------------------------------------ labels
    upper95 = upper_bound_95(test["mean_bps"], test["hac"])         # report-only (A12)
    label = decide(n_realised=len(real), quarters_30=quarters["quarters_with_30_plus"], p=test["p_one_sided"],
                   net_mean_bps=float(net.mean()) if len(net) else None, twin_contrast_bps=twin_contrast["diff_bps"],
                   mover_contrast_bps=mover_contrast["diff_bps"], quarter_pass=quarters["passes_two_thirds"],
                   kill_p=kill["p_one_sided"])
    order = np.sort(y)
    trimmed = order[TRIM:-TRIM] if len(order) > 2 * TRIM else np.empty(0)
    concentrated = bool(len(y) and y.mean() > 0 and (not len(trimmed) or trimmed.mean() <= 0))

    # ------------------------------------------------ D1 scope (final: events, controls, movers and their controls)
    scoped = {(r["cik"], r["d0"]) for r in rows if r["in_scope"]}
    cal_limit = min([cut] + [r["entry"] for r in rows if r["in_scope"]])

    # ------------------------------------------------ calendar time
    cal = _calendar(scan, real)
    s1, s2, sg = annual_sharpe(cal["net1"]), annual_sharpe(cal["net2"]), annual_sharpe(cal["gross"])
    fragile = (not math.isfinite(s1)) or s1 <= 0 or (s1 - s2) / s1 > FRAGILE_DROP

    def dsr_at(n, basis):
        if n is None or n < 1:
            return None
        try:
            out = deflated_sharpe.dsr(cal["net1"], int(n), sr_var, trial_basis=basis)
        except ValueError as exc:
            return {"error": type(exc).__name__}
        return {k: out[k] for k in ("n_trials", "trial_basis", "sharpe_per_observation", "deflated_sharpe_ratio",
                                    "psr_vs_zero", "expected_max_sr_from_noise", "sr_variance_assumed_null",
                                    "observations")}

    matrix = cal["net1"][:, None]
    spa = family_tests.reality_check_spa(matrix, seed=SEED) if len(matrix) > 15 else None
    stepm = family_tests.stepm(matrix, alpha=ALPHA, seed=SEED) if len(matrix) > 15 else None
    calendar = {"sessions": int(len(cal["net1"])), "days_with_positions": int((cal["n_pos"] > 0).sum()),
                "mean_positions": _r(cal["n_pos"].mean()), "max_positions": int(cal["n_pos"].max(initial=0)),
                "sharpe_annual_gross": _r(sg, 4), "sharpe_annual_net_1x": _r(s1, 4), "sharpe_annual_net_2x": _r(s2, 4),
                "sharpe_drop_share_2x": _r((s1 - s2) / s1 if math.isfinite(s1) and s1 > 0 else None, 4),
                "cost_fragile": bool(fragile), "turnover_annual_one_way": _r(252 * cal["turnover"].mean(), 3),
                "daily_rows_written_before_session_index": int(cal_limit),
                "mean_daily_net_bps": _r(cal["net1"].mean() * 1e4, 3),
                "dsr": {"primary": "at_registration (spec §5, §9 C4)",
                        "run_time_registrations": dsr_at(n_trials_run, "programme registrations at run time"),
                        "at_registration": dsr_at(n_trials_registration, "programme registrations at registration"),
                        **{f"effective_n_{k}_report_only": dsr_at(k, f"effective N {k} (report-only)")
                           for k in EFFECTIVE_N_REPORT_ONLY},
                        "sr_var_source": "frozen spec statistics.dsr_sr_var" if sr_var is not None else
                        "deflated_sharpe null 1/(n-1) (no sr_var in the frozen spec)"},
                "spa_report_only": spa, "stepm_report_only": stepm}

    # ------------------------------------------------ report-only blocks
    def sub(pred) -> dict:
        sel = [r for r in real if pred(r)]
        return _summary([r["y_bps"] for r in sel], [r["block"] for r in sel])

    items = sorted({i for r in real for i in r["items"]})
    st_y = np.array([r["y_stress_bps"] for r in real])
    bad_pos = [{"j": e["j"], "entry": e["d0"] + 1, "exit": e["d0"] + 1 + H, "ctl": e["ctl"]} for e in ev["bad"]]
    bad_m = scan.measure(bad_pos)
    bad_real = [(m, e) for m, e in zip(bad_m, ev["bad"]) if m["realised"]]
    hopt = []
    for r in real:
        sig = float(scan.sig20[r["d0"], r["j"]])
        if not math.isfinite(sig) or sig <= 0:
            continue
        hd = (days[r["exit"]] - days[r["entry"]]).days
        h = h_opt_bps(sig * math.sqrt(252), hd, float(scan.med20[r["d0"], r["j"]]))
        hopt.append((h, r["y_bps"] - h))
    tradable = _tradable([r for r in real])
    report_only = {
        "note": "report-only; never promotable; the label uses the frozen setting only",
        "without_top5_bottom5": {"n": int(len(trimmed)), "mean_bps": _r(trimmed.mean()) if len(trimmed) else None,
                                 "top5_share_of_positive_sum": _r(order[-TRIM:].clip(min=0).sum()
                                                                  / max(y.clip(min=0).sum(), 1e-12), 4)
                                 if len(y) >= TRIM else None},
        "by_item": {i: sub(lambda r, _i=i: _i in r["items"]) for i in items},
        "by_dv20_tier": {name: sub(lambda r, _n=name: r["tier"] == _n) for _, name in TIER_NAMES},
        "earnings_in_hold": {"yes": sub(lambda r: r["in_hold"]), "no": sub(lambda r: not r["in_hold"])},
        "realised_202_in_hold": {"yes": sub(lambda r: r.get("realised_202")),
                                 "no": sub(lambda r: not r.get("realised_202"))},
        "S8_shumway_stress": {"delisted_events": int(sum(r["delist"] for r in real)),
                              **_summary(st_y, blk)},
        "delisting_split_event_legs": {**_delisting_split(scan, rows),
                                       "basis": "A26: possible rename (pe.possible_renames), else merger completion "
                                                "(MERGER_FORMS filing mapped at or before the last close), else other; "
                                                "S8 stays literal"},
        "bad_news_side": {"kept": len(ev["bad"]), "skipped_open_position": ev["bad_skipped"],
                          **_summary([m["y_bps"] for m, _ in bad_real],
                                     [scan.block_of(e["d0"] + 1) for _, e in bad_real])},
        "option_proxy_hurdle_UNVERIFIED": {"n": len(hopt), "mean_h_opt_bps": _r(np.mean([h for h, _ in hopt]))
                                           if hopt else None,
                                           "mean_margin_bps": _r(np.mean([g for _, g in hopt])) if hopt else None,
                                           "share_margin_positive": _r(np.mean([g > 0 for _, g in hopt]), 3)
                                           if hopt else None},
        "R_units": {"mean_y_R": _r(np.mean([r["y_bps"] / 1e4 / r["sigma_hold"] for r in real]), 4) if real else None,
                    "mean_net_R": _r(np.mean([r["net_bps"] / 1e4 / r["sigma_hold"] for r in real]), 4) if real else None,
                    "basis": "R = max(sigma_20, 0.25 ATR_14/close, 1%) x sqrt(20) at d0"},
        "tradable_version": tradable,
        "event_minus_twin_paired": _summary(paired_d, [r["block"] for r in paired]),
    }
    counts = {
        "candidates": ev["candidates"], "exclusions": ev["exclusions"], "scored": len(ev["scored"]),
        "primary_events": len(long_ev), "skipped_open_position": ev["long_skipped"],
        "block_counts_primary": ev["block_counts"],
        "filled": sum(r["filled"] for r in rows),
        "no_entry_bar": sum(not r["filled"] and not r["owner_change_at_entry"] for r in rows),
        "owner_changes_at_entry_unfilled": sum(r["owner_change_at_entry"] for r in rows),
        "no_filled_control": sum(r["filled"] and not r["realised"] for r in rows), "realised": len(real),
        "halts": sum(r["halt"] for r in rows), "delistings": sum(r["delist"] for r in rows),
        "delistings_no_later_bar": sum(r["delist_last_bar"] for r in rows),
        "halts_rejected_other_cik": sum(r["halt_rejected_other_cik"] for r in rows),
        "owner_changes": sum(r["owner_change"] for r in rows),
        "missing_bar_inside_hold": sum(r["gap"] for r in rows),
        "controls": {"chosen": N_CONTROLS * len(rows), "unfilled": sum(r["controls_unfilled"] for r in rows),
                     "halts": sum(r["control_halts"] for r in rows), "delistings": sum(r["control_delists"] for r in rows),
                     "halts_rejected_other_cik": sum(r["control_halts_rejected_other_cik"] for r in rows),
                     "owner_changes": sum(r["control_owner_changes"] for r in rows),
                     "owner_changes_at_entry_unfilled": sum(r["control_owner_changes_at_entry"] for r in rows)},
        "cost_tier_bps_side": dict(Counter(str(int(r["cost_bps_side"])) for r in real)),
        "events_in_2026_scope": sum(r["in_scope"] for r in rows),
    }
    twins = {"coverage": {k: cover.get(k, 0) for k in ("full_20", "partial_1_19", "none")},
             "counts": dict(sorted(twin_counts.items())), "realised": len(tw_real),
             "in_2026_scope_aggregate_only": sum(t["in_scope"] for t in tw_real),
             "rows_of_in_scope_events_aggregate_only": sum(1 for t in tw_real if t["event_key"] in scoped),
             "mean_y_bps": _r(np.mean([t["y_bps"] for t in tw_real])) if tw_real else None,
             "unpaired_event_minus_twin": {k: _r(v, 3) if isinstance(v, float) else v for k, v in twin_contrast.items()},
             "events_paired": len(paired), "events_without_twins_kept": len(real) - len(paired)}
    movers = {"coverage": {k: mover_match.get(k, 0) for k in ("cell", "dv20_quintile", "none")},
              "counts": dict(mover_counts), "realised_selections": len(mover_y),
              "mean_y_bps": _r(np.mean(mover_y)) if mover_y else None,
              "event_minus_mover": {k: _r(v, 3) if isinstance(v, float) else v for k, v in mover_contrast.items()}}
    result = {
        "study": STUDY, "trial": TRIAL, "sleeve": "A", "engine": ENGINE_VERSION, "seed": SEED, "alpha_one_sided": ALPHA,
        "data_window": {"first_session": days[0].isoformat(), "last_session": days[-1].isoformat(),
                        "sessions": scan.S, "tickers": scan.J, "universe_tickers_guarded": len(scan.used),
                        "mapped_protected_ciks_excluded": len(scan.mapped_ciks),
                        "sic_6770_ciks_excluded": len(scan.spac_ciks)},
        "label": label,
        "flags": {"cost_fragile": bool(fragile), "concentrated": concentrated},
        "decision_inputs": {"realised_events": len(real), "quarters_with_30_plus": quarters["quarters_with_30_plus"],
                            "mean_y_bps": _r(test["mean_bps"]), "p_one_sided": _r(test["p_one_sided"], 5),
                            "p_bootstrap": _r(test["p_bootstrap"], 5), "p_hac": _r(test["p_hac"], 5),
                            "net_mean_bps": _r(net.mean()) if len(net) else None,
                            "event_minus_twin_unpaired_bps": _r(twin_contrast["diff_bps"]),
                            "event_minus_mover_bps": _r(mover_contrast["diff_bps"]),
                            "quarter_signs_pass": quarters["passes_two_thirds"],
                            "kill_p_one_sided": _r(kill["p_one_sided"], 5), "kill_p_bootstrap": _r(kill["p_bootstrap"], 5),
                            "kill_p_hac": _r(kill["p_hac"], 5), "mean_round_trip_cost_bps": _r(mean_cost),
                            "upper95_gross_bps_hac_report_only": _r(upper95)},
        "primary": {**{k: (_r(v, 5) if isinstance(v, float) else v) for k, v in test.items()
                       if k not in ("cr1", "hac")},
                    "cr1": {k: _r(v, 4) if isinstance(v, float) else v for k, v in test["cr1"].items()},
                    "hac": {k: _r(v, 4) if isinstance(v, float) else v for k, v in test["hac"].items()},
                    "block_counts_realised": blocks_of([r["entry"] for r in real], scan.first_entry, scan.last_entry)},
        "quarters": quarters, "counts": counts, "twins": twins, "no_news_movers": movers,
        "calendar_time": calendar, "report_only": report_only,
        "sentinel_D1": scan.sentinel.summary(),
        "index_information": "owner D1: control-netted figures only; no raw return, price or level persisted for any "
                             "date; rows dated on or after the D1 boundary are not persisted (in-scope event rows keep "
                             "cik, quarter, y, net and flags; in-scope twins and calendar days only in aggregates)",
        "interpretations": list(INTERPRETATIONS),
    }
    result["headline"] = {"label": label, "flags": result["flags"], **result["decision_inputs"],
                          "sharpe_annual_net_1x_2x": [calendar["sharpe_annual_net_1x"], calendar["sharpe_annual_net_2x"]],
                          "halts": counts["halts"], "delistings": counts["delistings"],
                          "no_entry_bar": counts["no_entry_bar"]}
    return {"result": result, "ledger": ledger_rows(scan, rows),
            "twin_ledger": twin_ledger_rows(scan, twin_rows, scoped), "calendar_rows": calendar_rows(scan, cal, cal_limit)}


# ------------------------------------------------------------------------------------------------ persisted rows (D1)

LEDGER_COLUMNS = ("status", "cik", "ticker", "quarter", "d0_date", "entry_date", "exit_date", "actual_exit_date",
                  "z", "items", "earnings_in_hold", "realised_202_in_hold", "dv20_tier", "cost_bps_side",
                  "controls_filled", "y_bps", "net_bps", "y_R", "halt", "delisting", "missing_bar_inside_hold",
                  "twins_drawn", "twins_realised", "twins_realised_before_scope", "twin_mean_y_bps_before_scope",
                  "mover_match", "movers_realised", "movers_realised_before_scope", "mover_mean_y_bps_before_scope",
                  "in_2026_scope")
SCOPE_COLUMNS = ("status", "cik", "quarter", "y_bps", "net_bps", "earnings_in_hold", "realised_202_in_hold", "halt",
                 "delisting", "in_2026_scope")
TWIN_COLUMNS = ("event_cik", "event_d0_date", "twin_entry_date", "twin_actual_exit_date", "quarter", "y_bps",
                "net_bps")
CALENDAR_COLUMNS = ("date", "positions", "netted_gross_bps", "netted_net_bps")


def _status(r: dict) -> str:
    if r.get("realised"):
        return "realised"
    if r.get("owner_change_at_entry"):
        return "owner_change_at_entry"
    return "no_entry_bar" if not r.get("filled") else "no_filled_control"


def _scope_sort_key(row: dict) -> tuple:
    """A function of the persisted values only, so an in-scope row's place carries no time information (A16)."""
    y = row["y_bps"]
    return (row["quarter"], row["cik"], y if isinstance(y, float) else math.inf,
            json.dumps(row, sort_keys=True, default=str))


def ledger_rows(scan: Scan, rows: list[dict]) -> list[dict]:
    """Every out-of-scope row first, in the given order; then the in-scope rows sorted by (quarter, cik, y) (A16)."""
    days, dated, scoped = scan.days, [], []
    for r in rows:
        if r["in_scope"]:
            row = {"status": _status(r), "cik": r["cik"], "quarter": r["quarter"], "y_bps": _r(r["y_bps"], 3),
                   "net_bps": _r(r["net_bps"], 3), "earnings_in_hold": r["in_hold"],
                   "realised_202_in_hold": r.get("realised_202", ""), "halt": r["halt"], "delisting": r["delist"],
                   "in_2026_scope": True}
            scoped.append({k: ("" if row.get(k) is None else row.get(k, "")) for k in LEDGER_COLUMNS})
            continue
        ty, tp = r.get("twin_y") or [], r.get("twin_y_pre") or []
        my, mp = r.get("mover_y") or [], r.get("mover_y_pre") or []
        row = {"status": _status(r), "cik": r["cik"], "ticker": scan.ds.tickers[r["j"]], "quarter": r["quarter"],
               "d0_date": days[r["d0"]].isoformat(), "entry_date": days[r["entry"]].isoformat(),
               "exit_date": days[r["exit"]].isoformat(),
               "actual_exit_date": days[r["exit_p"]].isoformat() if r["exit_p"] >= 0 else "",
               "z": _r(r["z"], 4), "items": ";".join(sorted(r["items"])), "earnings_in_hold": r["in_hold"],
               "realised_202_in_hold": r.get("realised_202", ""), "dv20_tier": r["tier"],
               "cost_bps_side": r["cost_bps_side"], "controls_filled": r["controls_filled"],
               "y_bps": _r(r["y_bps"], 3), "net_bps": _r(r["net_bps"], 3),
               "y_R": _r(r["y_bps"] / 1e4 / r["sigma_hold"], 4) if r["realised"] else "",
               "halt": r["halt"], "delisting": r["delist"], "missing_bar_inside_hold": r["gap"],
               "twins_drawn": r.get("twins_drawn", ""), "twins_realised": len(ty),
               "twins_realised_before_scope": len(tp),
               "twin_mean_y_bps_before_scope": _r(np.mean(tp), 3) if tp else "",
               "mover_match": r.get("mover_match", ""), "movers_realised": len(my),
               "movers_realised_before_scope": len(mp),
               "mover_mean_y_bps_before_scope": _r(np.mean(mp), 3) if mp else "",
               "in_2026_scope": False}
        dated.append({k: ("" if row.get(k) is None else row.get(k, "")) for k in LEDGER_COLUMNS})
    return dated + sorted(scoped, key=_scope_sort_key)


def twin_ledger_rows(scan: Scan, twins: list[dict], scoped_events: set) -> list[dict]:
    """Out-of-scope twins of out-of-scope events only; the rest enter the aggregates only (A16)."""
    days = scan.days
    return [{"event_cik": t["event_cik"], "event_d0_date": days[t["event_d0"]].isoformat(),
             "twin_entry_date": days[t["s"]].isoformat(), "twin_actual_exit_date": days[t["exit_p"]].isoformat(),
             "quarter": t["quarter"], "y_bps": _r(t["y_bps"], 3), "net_bps": _r(t["net_bps"], 3)}
            for t in twins if not t["in_scope"] and t["event_key"] not in scoped_events]


def calendar_rows(scan: Scan, cal: dict, limit: int) -> list[dict]:
    """Daily rows before min(boundary, first entry of any in-scope event) only (A16)."""
    days, limit = scan.days, min(int(limit), scan.cut_idx)
    return [{"date": days[s].isoformat(), "positions": int(n), "netted_gross_bps": _r(g * 1e4, 3),
             "netted_net_bps": _r(v * 1e4, 3)}
            for s, n, g, v in zip(cal["sessions"], cal["n_pos"], cal["gross"], cal["net1"]) if s < limit]


# ------------------------------------------------------------------------------------------------ output scanner (D1)

_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}(?:[T ].*)?$")
# whole underscore-separated tokens (so "twins_drawn" or "bootstrap_draws" is not read as "raw"); open, high and low
# only as the whole key or before a price word ("skipped_open_position" is a count), and the bar letters as whole keys
FORBIDDEN_KEY = re.compile(r"(?:^|_)(?:raw|price|prices|px|close|closes|adjclose|vwap|ohlc|ohlcv|ret|rets|return|returns|"
                           r"level|levels|beta)(?:_|$)|^(?:open|high|low|o|h|l|c|vw)$|(?:^|_)(?:open|high|low)_"
                           r"(?:px|price|prices|bps|pct)(?:_|$)", re.IGNORECASE)
# provenance timestamps and window bounds, never rows
META_DATE_KEYS = frozenset({"started_utc", "primary_written_utc", "written_utc", "recorded_at", "failed_utc",
                            "last_session", "first_session"})


def _late(text: str, cutoff: date) -> bool:
    return bool(_DATE.match(text)) and text[:10] >= cutoff.isoformat()


def scan_object(obj, cutoff: date = CUT_2026, path: str = "$") -> list[str]:
    """Problems in a JSON-like value: a key that names a raw or price quantity, a key that is a date in the D1 scope,
    or a date value in the scope (outside the provenance keys)."""
    out = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            key = str(k)
            if FORBIDDEN_KEY.search(key):
                out.append(f"{path}.{key}: raw or price key")
            if _late(key, cutoff):
                out.append(f"{path}.{key}: key dated in the D1 scope")
            if isinstance(v, str) and key not in META_DATE_KEYS and _late(v, cutoff):
                out.append(f"{path}.{key}: value dated in the D1 scope")
            elif not isinstance(v, str):
                out.extend(scan_object(v, cutoff, f"{path}.{key}"))
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            if isinstance(v, str) and _late(v, cutoff):
                out.append(f"{path}[{i}]: value dated in the D1 scope")
            elif not isinstance(v, str):
                out.extend(scan_object(v, cutoff, f"{path}[{i}]"))
    return out


def scan_text(name: str, text: str, cutoff: date = CUT_2026) -> list[str]:
    """Problems in one artefact (CSV by header and cells, JSON by keys and values)."""
    if name.endswith(".csv"):
        out = []
        reader = csv.reader(io.StringIO(text))
        header = next(reader, [])
        out.extend(f"{name}: column '{h}' names a raw or price quantity" for h in header if FORBIDDEN_KEY.search(h))
        for n, row in enumerate(reader, start=2):
            if any(_late(cell, cutoff) for cell in row):
                out.append(f"{name}: row {n} is dated in the D1 scope")
        return out
    try:
        obj = json.loads(text)
    except json.JSONDecodeError:
        return [f"{name}: not CSV or JSON, cannot be scanned"]
    return [f"{name}: {p}" for p in scan_object(obj, cutoff)]


RUN_ARTEFACTS = frozenset({"RUN_STARTED.json", "EVENT_LEDGER.csv", "TWIN_LEDGER.csv", "CALENDAR_DAILY.csv",
                           "RESULT.json", "OUTPUT_SCAN.json", "RUN_FAILED.json"})


def _os_metadata(name: str) -> bool:
    return name == ".DS_Store" or name.startswith("._")


def scan_dir(folder: Path, cutoff: date = CUT_2026, known=RUN_ARTEFACTS) -> dict:
    """Every file in the run folder: Finder metadata (.DS_Store, ._*) is listed and skipped; a file that is not one
    of the runner's artefacts, or not UTF-8, is a problem; the rest is scanned by scan_text."""
    folder = Path(folder)
    files = sorted(p for p in folder.rglob("*") if p.is_file())
    problems, ignored, unexpected, scanned = [], [], [], 0
    for p in files:
        rel = p.relative_to(folder).as_posix()
        if _os_metadata(p.name):
            ignored.append(rel)
            continue
        if p.parent != folder or p.name not in known:
            unexpected.append(rel)
            problems.append(f"{rel}: unexpected file in the run folder")
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            problems.append(f"{rel}: not UTF-8, cannot be scanned")
            continue
        scanned += 1
        problems.extend(scan_text(p.name, text, cutoff))
    return {"files": scanned, "problems": problems, "pass": not problems, "ignored_os_metadata": ignored,
            "unexpected": unexpected}


# ------------------------------------------------------------------------------------------------ registry checks (pure)


def spec_of(row: dict):
    return row.get("spec_sha256") or (row.get("payload") or {}).get("spec_sha256")


def named(rows: list[dict], name: str, event_type: str | None = "research_decision") -> list[dict]:
    return [r for r in rows if r.get("name") == name and (event_type is None or r.get("event_type") == event_type)]


def require_registrations(rows: list[dict], digest: str) -> None:
    """The owner approval and the trial registration, each with this spec hash (raises SystemExit)."""
    if not [r for r in named(rows, APPROVAL) if spec_of(r) == digest]:
        raise SystemExit(f"refused: no {APPROVAL} with this spec hash")
    regs = [r for r in rows if r.get("event_type") == "experiment_registration" and r.get("strategy_id") == TRIAL]
    if not regs or any(r.get("spec_sha256") != digest for r in regs):
        raise SystemExit(f"refused: {TRIAL} is not registered with this spec hash")


def matching_admission(rows: list[dict], manifest_sha: str, *code_maps: dict) -> dict | None:
    """The ADMISSION-PASSED decision for this receipt manifest whose full code map equals every given map."""
    for r in named(rows, ADMISSION_PASSED):
        p = r.get("payload") or {}
        if p.get("manifest_sha256") != manifest_sha:
            continue
        pinned = p.get("code_sha256")
        if pinned and all(pinned == code for code in code_maps):
            return r
    return None


def check_spec(spec: dict, digest_pe: str, manifest_sha: str) -> None:
    """The frozen spec agrees with this engine and with the data binding (raises SystemExit)."""
    if spec.get("study") != STUDY or spec.get("trial") != TRIAL:
        raise SystemExit("refused: the frozen spec names another study or trial")
    stats_ = spec.get("statistics") or {}
    if stats_.get("alpha_one_sided") != ALPHA:
        raise SystemExit("refused: the frozen alpha differs from the engine's 0.10")
    params = spec.get("parameters") or {}
    for key, want in (("seed", SEED), ("hold_sessions", H), ("z_trigger", Z_TRIGGER), ("n_controls", N_CONTROLS),
                      ("n_twins", N_TWINS), ("block_sessions", BLOCK)):
        if params.get(key) != want:
            raise SystemExit(f"refused: frozen parameter {key} differs from the engine")
    data = spec.get("data") or {}
    if data.get("pre_earn_spec_sha256") != digest_pe or data.get("manifest_sha256") != manifest_sha:
        raise SystemExit("refused: the frozen data binding differs from the PRE-EARN receipt")
    if (data.get("first_session"), data.get("last_session")) != (FIRST.isoformat(), LAST.isoformat()):
        raise SystemExit("refused: the frozen window differs from the engine's")


def registration_counts(rows: list[dict]) -> tuple[int, int | None]:
    """experiment_registration rows now, and up to and including the trial's own registration."""
    regs = [i for i, r in enumerate(rows) if r.get("event_type") == "experiment_registration"]
    own = [i for i in regs if rows[i].get("strategy_id") == TRIAL]
    return len(regs), (sum(1 for i in regs if i <= own[0]) if own else None)


def code_sha256(root: Path = ROOT) -> dict[str, str]:
    return {p: hashlib.sha256((root / p).read_bytes()).hexdigest() for p in CODE_FILES}
