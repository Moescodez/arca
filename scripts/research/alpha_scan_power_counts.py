"""ALPHA-SCAN v2 (Sleeve A): the G3 power check from outcome-blind counts.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/alpha_scan_power_counts.py

The protocol is docs/research/alpha_scan/POWER_PROTOCOL_v2.md, fixed before this script first ran. Its sha256 is
written into the output.

**Data binding.** The script reads only the PRE-EARN-DRIFT v1 snapshot (receipt row 2322), reused and labelled
exploratory. Before any data file is parsed it checks four things, and refuses if any fails:
- the PRE-EARN spec matches its recorded sha256;
- exactly one acquisition-receipt manifest exists, and MANIFEST.json matches it;
- every raw file matches its manifest hash, and no file is unlisted;
- protected.assert_permitted allows US stocks over the window.

Instruments mapped to a protected family (index trackers, the Dow complex, and ES, which collides with the
index-futures root) are excluded by CIK. assert_permitted_each must then pass on every remaining ticker.

**Counts only.**
- Bars are read only for the universe filters and for decision-time triggers: price ≥ $5, dv20, history, AS03's d0
  reaction z, and the quintile cells that choose its controls.
- No forward return is computed.
- Cross-sectional quantities on 2026 dates are transient.

**Output.** reports/research/alpha_scan_v1/power_counts_v2/COUNTS.json, which holds counts and the MDEs from the
protocol's planning values. It contains no ticker, price, return or calendar-dated row, and no timestamp, so the same
inputs give an identical file.
"""
from __future__ import annotations

import hashlib
import json
import math
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

import numpy as np
from scipy import stats

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.data_acquisition import protected  # noqa: E402
from src.research import pre_earn_drift as pe  # noqa: E402
from src.research import pre_earn_drift_gates as gates  # noqa: E402
from src.research.experiment_registry import read_registry  # noqa: E402

PROTOCOL = ROOT / "docs" / "research" / "alpha_scan" / "POWER_PROTOCOL_v2.md"
PE_SPEC = ROOT / "docs" / "research" / "pre_earn" / "SPEC_PRE_EARN_DRIFT_v1.json"
PE_SHA = ROOT / "docs" / "research" / "pre_earn" / "SPEC_PRE_EARN_DRIFT_v1.sha256"
DATA = ROOT / "data" / "research" / "pre_earn_drift_v1"
RAW, MANIFEST = DATA / "raw", DATA / "MANIFEST.json"
OUT = ROOT / "reports" / "research" / "alpha_scan_v1" / "power_counts_v2"
FIRST, LAST = date(2024, 12, 9), date(2026, 6, 30)
CUT_2026 = date(2026, 1, 3)   # D1 boundary (red-team v2 S3); report label only here

SEED = 20261204
MIN_PRICE, MIN_DV, MIN_DV_U25, MIN_BARS, DV_WINDOW = 5.0, 5e6, 25e6, 22, 20
SCREEN_DAYS = 400
EVENT_CUTOFF_MS = 10 * 60_000      # a filing at or after 15:50 ET (12:50 on early closes) belongs to the next session
NEWS_CUTOFF_MS = 15 * 60_000       # AS08 news screen runs to 15:45 ET on t+1 (12:45 on early closes)
DAY_MS = 86_400_000

H03, BLOCK, MAX_H06, H08 = 20, 20, 20, 5
Z_TRIGGER = 2.0
N_CONTROLS = 5
RHO, RHO_SENS = 0.046, (0.01, 0.02, 0.10)
SIGMA_SESSION = 655.0 / math.sqrt(5)
SIGMA_SESSION_DIV_SENS = 450.0 / math.sqrt(5)
TOPS = {"AS03": 150.0, "AS06p": 50.0, "AS08": 1.06}
AS08_TOP_ASYMMETRIC = 1.5
M_BATCH, Q, POWER = 3, 0.10, 0.80
MIN_N, MIN_G, MIN_P, AS08_MIN_NAMES = 60, 10, 30, 50

ITEM_202 = "2.02"
# Amendment 1: 424B2 left out (130,907 in-window filings, mostly bank structured-note supplements: not offerings or news)
DEAL_FORMS = frozenset({"424B1", "424B3", "424B4", "424B5", "S-1", "S-3", "F-1", "F-3"})
MERGER_FORMS = frozenset({"PREM14A", "DEFM14A", "SC TO-T", "SC 14D9", "425"})
_FNEWS_BASE = ("8-K", "6-K", "10-Q", "10-K", "20-F", "40-F", "424B1", "424B3", "424B4", "424B5", "S-1", "S-3",
               "F-1", "F-3", "NT 10-K", "NT 10-Q", "PREM14A", "DEFM14A", "SC 14D9", "SC TO-T", "425")
F_NEWS = frozenset(_FNEWS_BASE) | frozenset(f + "/A" for f in _FNEWS_BASE)          # S5: issuer forms only
THIRD_PARTY = frozenset({"3", "4", "5", "144", "SC 13D", "SC 13G", "SC 13D/A", "SC 13G/A", "3/A", "4/A", "5/A"})
B2_FORMS = frozenset({"424B2", "424B2/A"})   # Amendment 2 (M2): an offering and news form except for SIC 6000-6299
BANK_SIC = (6000, 6299)
KEEP_FORMS = F_NEWS | THIRD_PARTY | B2_FORMS


# ------------------------------------------------------------------------------------------------ pure helpers


def sha_bytes(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def map_sessions(acc_ms: np.ndarray, close_ms: np.ndarray, cutoff_ms: int) -> np.ndarray:
    """Global session index of each instant: the first session whose close minus `cutoff_ms` lies after it."""
    return np.searchsorted(close_ms - cutoff_ms, acc_ms, side="right")


def effective_cluster_size(block_counts) -> float:
    m = np.asarray(block_counts, np.float64)
    return float((m ** 2).sum() / m.sum()) if m.sum() > 0 else 0.0


def multiplier(df: int, m: int = M_BATCH, q: float = Q, power: float = POWER) -> float:
    return float(stats.t.ppf(1 - q / m, df) + stats.t.ppf(power, df))


def deff_hac(block_counts, rho: float) -> float:
    """Amendment 2 (S1): within-block pairs at rho, adjacent-block pairs at rho/4 (1/6 against 2/3 shared hold days)."""
    m = np.asarray(block_counts, np.float64)
    n = m.sum()
    if n <= 0:
        return float("inf")
    return float(1 + ((m * (m - 1)).sum() * rho + 2 * (m[:-1] * m[1:]).sum() * rho / 4) / n)


def event_mde(n: int, block_counts, sigma_h: float, rho: float, hac: bool = True) -> dict:
    g = int(np.count_nonzero(block_counts))
    meff = effective_cluster_size(block_counts)
    deff = 1 + (meff - 1) * rho
    dhac = deff_hac(block_counts, rho)
    use = dhac if hac else deff
    se = sigma_h * math.sqrt(use / n) if n else float("inf")
    k = multiplier(g - 1) if g >= 2 else float("inf")
    return {"G": g, "m_eff": round(meff, 2), "DEFF": round(deff, 3), "DEFF_HAC": round(dhac, 3), "SE_bps": round(se, 2),
            "k": round(k, 4), "MDE_bps": round(k * se, 1), "uses": "DEFF_HAC" if hac else "DEFF"}


def sharpe_mde(decision_days: int, h: int = H08) -> dict:
    p = decision_days // h
    k = multiplier(p - 1)
    return {"D": decision_days, "P": p, "k": round(k, 4), "MDE_sharpe_annual": round(k / math.sqrt(p) * math.sqrt(252 / h), 3)}


def verdict(n: int, g_or_p: int, mde: float, top: float, min_g: int) -> str:
    if n < MIN_N:
        return "DROP (n < 60)"
    if g_or_p < min_g:
        return f"DROP (clusters < {min_g})"
    if mde > 2 * top:
        return f"DROP (MDE {mde} > 2 x plausible top {top})"
    return "SURVIVES"


def blocks_of(entries: np.ndarray, first_entry: int, last_entry: int) -> list[int]:
    nb = (last_entry - first_entry) // BLOCK + 1
    counts = np.bincount((np.asarray(entries, np.int64) - first_entry) // BLOCK, minlength=nb)
    return [int(c) for c in counts[:nb]]


# ------------------------------------------------------------------------------------------------ binding and load


def bind() -> tuple[str, str, list[Path]]:
    rows = read_registry()
    digest, _ = gates.frozen_spec(PE_SPEC, PE_SHA)
    manifest_sha = gates.receipt_manifest(rows, digest)
    protected.assert_permitted("US-STOCKS", FIRST, LAST)
    files = gates.verify_manifest(ROOT, RAW, MANIFEST, manifest_sha, digest)
    return digest, manifest_sha, files


def parse_forms(payload: dict, lower_ms: int) -> tuple[list, Counter]:
    """(acceptance ms, form, frozenset(items)) for the kept forms; a missing acceptance reads 17:30 ET on the filing date."""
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


def load(files: list[Path]):
    groups = defaultdict(list)
    for p in files:
        groups[p.relative_to(RAW).parts[0]].append(p)
    reference = defaultdict(list)
    for p in groups["reference_tickers"]:
        reference[date.fromisoformat(p.parent.name)].extend(pe._read_gz(p).get("results") or [])
    divs: list[tuple] = []
    filings: dict[int, list] = {}
    parse_counts: Counter = Counter()
    lower = pe.et_ms(pe.EDGAR_FROM, 0, 0)

    def grouped():
        for p in groups["grouped_daily"]:
            yield date.fromisoformat(p.name.split(".")[0]), pe._read_gz(p)

    def rows(name: str):
        for p in groups[name]:
            yield from pe._read_gz(p).get("results") or []

    def dividends():
        for r in rows("dividends"):
            divs.append((r.get("ticker"), r.get("ex_dividend_date"), r.get("declaration_date"), r.get("dividend_type"),
                         r.get("frequency"), r.get("currency"), r.get("cash_amount")))
            yield r

    def subs():
        for p in groups["edgar_submissions"]:
            m = pe._CIK_FILE.search(p.name)
            if m:
                payload = pe._read_gz(p)
                parsed, counts = parse_forms(payload, lower)
                filings[int(m.group(1))] = parsed
                parse_counts.update(counts)
                yield int(m.group(1)), payload

    ds = pe.build_dataset(first=FIRST, last=LAST, grouped=grouped(), reference=dict(reference), splits=rows("splits"),
                          dividends=dividends(), submissions=subs(), min_tickers=pe.MIN_TICKERS)
    return ds, divs, filings, parse_counts


# ------------------------------------------------------------------------------------------------ counts


def main() -> int:
    protocol_sha = sha_bytes(PROTOCOL)
    digest, manifest_sha, files = bind()
    ds, divs, filings, parse_counts = load(files)
    cal = ds.cal
    S, J = ds.close.shape
    off = cal.off
    close_all = cal.close_ms
    days = cal.data_days()
    data_ord = np.array([d.toordinal() for d in days], np.int64)
    last_i = S - 1
    y2026 = np.array([d >= CUT_2026 for d in days])

    # ---------------------------------------------------------------- panels (transient)
    has = np.isfinite(ds.close)
    adj = ds.close.astype(np.float64) * ds.split_cum
    ret = np.full((S, J), np.nan, np.float32)
    with np.errstate(invalid="ignore", divide="ignore"):
        ret[1:] = (adj[1:] / adj[:-1] - 1.0).astype(np.float32)
    del adj
    dv = np.where(has, ds.close.astype(np.float64) * ds.volume.astype(np.float64), 0.0).astype(np.float32)
    med20 = pe._rolling(dv, DV_WINDOW, "median", DV_WINDOW)
    del dv
    sig20 = pe._rolling(ret, DV_WINDOW, "std", DV_WINDOW)
    nbars = np.cumsum(has, axis=0)

    # ---------------------------------------------------------------- exclusions by CIK (protected families, SIC 6770)
    mapped = sorted({t for t in ds.tickers if t.upper() in protected.INSTRUMENT_FAMILY})
    tix = {t: j for j, t in enumerate(ds.tickers)}
    mapped_ciks = {int(c) for t in mapped for c in np.unique(ds.cik[:, tix[t]]) if c > 0}
    spac_ciks = {c for c, s in ds.sic.items() if str(s).strip() == "6770"}
    bare = np.array([bool(protected._BARE.fullmatch(t)) for t in ds.tickers])
    bad_cik = np.isin(ds.cik, np.fromiter(mapped_ciks | spac_ciks, np.int64)) if (mapped_ciks | spac_ciks) else \
        np.zeros_like(ds.cik, bool)
    with np.errstate(invalid="ignore"):
        base = (ds.cs_ok & (ds.cik > 0) & has & (ds.close >= MIN_PRICE) & (med20 >= MIN_DV) & (nbars >= MIN_BARS)
                & bare[None, :] & ~bad_cik)

    # one class per CIK: the highest dv20 (ties by column order)
    in_u = np.zeros((S, J), bool)
    for t in range(S):
        idx = np.nonzero(base[t])[0]
        if idx.size == 0:
            continue
        ck, m = ds.cik[t, idx], med20[t, idx]
        order = np.lexsort((idx, -m, ck))
        first = np.ones(order.size, bool)
        first[1:] = ck[order][1:] != ck[order][:-1]
        in_u[t, idx[order[first]]] = True
    del base
    used = sorted({ds.tickers[j] for j in np.nonzero(in_u.any(axis=0))[0]})
    protected.assert_permitted_each(used, FIRST, LAST)   # raises (STOP) if any universe ticker is in a sealed family

    # ---------------------------------------------------------------- filing arrays per CIK
    def arr(rows, pred):
        a = np.array(sorted(r[0] for r in rows if pred(r)), np.int64)
        return a

    def bank(c: int) -> bool:
        text = str(ds.sic.get(c) or "").strip()
        return len(text) >= 4 and text[:4].isdigit() and BANK_SIC[0] <= int(text[:4]) <= BANK_SIC[1]

    acc202 = {c: arr(v, lambda r: r[1] in ("8-K", "8-K/A") and ITEM_202 in r[2]) for c, v in filings.items()}
    acc8k = {c: arr(v, lambda r: r[1] == "8-K") for c, v in filings.items()}
    accdeal = {c: arr(v, lambda r, _b=bank(c): r[1] in DEAL_FORMS or (r[1] == "424B2" and not _b))
               for c, v in filings.items()}
    accmerger = {c: arr(v, lambda r: r[1] in MERGER_FORMS) for c, v in filings.items()}
    accnews = {c: arr(v, lambda r, _b=bank(c): r[1] in F_NEWS or (r[1] in B2_FORMS and not _b)) for c, v in filings.items()}
    # expected earnings (approximation, protocol 5.1): every item 2.02 8-K's report date + 364, known from its acceptance
    rd_acc = []
    for c, f in ds.filings.items():
        for rd, acc in zip(f.rd, f.acc):
            rd_acc.append((c, int(rd) + pe.EXPECTED_DAYS, int(acc)))
    exp_cik = np.array([r[0] for r in rd_acc], np.int64)
    exp_ord = np.array([r[1] for r in rd_acc], np.int64)
    exp_acc = np.array([r[2] for r in rd_acc], np.int64)
    exp_sess = np.searchsorted(data_ord, exp_ord, "left")          # Amendment 2 (M3): first session on or after
    exp_by_cik: dict[int, tuple] = {}
    for c in np.unique(exp_cik).tolist():
        sel = exp_cik == c
        exp_by_cik[c] = (exp_sess[sel], exp_acc[sel])

    def any_between(a: np.ndarray, lo, hi) -> np.ndarray:
        """Vectorised over instants: any element of sorted `a` in (lo, hi]."""
        return (np.searchsorted(a, hi, "right") - np.searchsorted(a, lo, "right")) > 0

    def sessions_of(a: np.ndarray, cutoff: int) -> np.ndarray:
        return map_sessions(a, close_all, cutoff) - off

    # screenable(t): an item 2.02 accepted in the 400 calendar days to the close of t (S4)
    screen = {}
    t_close = close_all[off:off + S]
    for c, a in acc202.items():
        if a.size:
            screen[c] = any_between(a, t_close - SCREEN_DAYS * DAY_MS, t_close)

    def screenable(t: int, ciks: np.ndarray) -> np.ndarray:
        return np.array([bool(screen[c][t]) if c in screen else False for c in ciks.tolist()])

    # AS08 and Chan no-news screen: no F_news filing in (16:00 ET t-5, 15:45 ET t+1]
    news_flag = {}
    lo_ms = np.array([close_all[off + t - 5] if t >= 5 else 0 for t in range(S)], np.int64)
    hi_ms = np.array([close_all[off + t + 1] - NEWS_CUTOFF_MS if off + t + 1 < len(close_all) else 0 for t in range(S)],
                     np.int64)
    for c, a in accnews.items():
        if a.size:
            news_flag[c] = any_between(a, lo_ms, hi_ms)

    # ================================================================ AS03
    rng_counts: Counter = Counter()
    items_primary: Counter = Counter()
    first_entry03, last_entry03 = MIN_BARS + 1, last_i - H03     # d0 >= 22 (U(d0-1) needs 22 bars), exit d0+21 <= last
    cand: dict[tuple, set] = defaultdict(set)
    for c, rows_ in filings.items():
        for acc, form, items, rep in rows_:
            if form != "8-K" or ITEM_202 in items:
                continue
            d0 = int(sessions_of(np.array([acc]), EVENT_CUTOFF_MS)[0])
            if not MIN_BARS <= d0 <= last_i - (H03 + 1):
                continue
            if rep is None:                                       # Amendment 2 (S6): news time from reportDate
                rng_counts["filings_without_report_date"] += 1
                continue
            if int(np.searchsorted(data_ord, rep, "left")) < d0 - 1:
                rng_counts["filings_report_date_before_d0-1"] += 1
                if {"1.01", "5.02"} & items:
                    rng_counts["filings_report_date_before_d0-1_items_1.01_or_5.02"] += 1
                continue
            cand[(c, d0)] |= items
    rng_counts["candidates_cik_d0"] = len(cand)
    sess8k = {c: np.sort(sessions_of(a, EVENT_CUTOFF_MS)) for c, a in acc8k.items()}
    sess202 = {c: np.sort(sessions_of(a, EVENT_CUTOFF_MS)) for c, a in acc202.items()}
    sessdeal = {c: np.sort(sessions_of(a, EVENT_CUTOFF_MS)) for c, a in accdeal.items()}
    sessmerg = {c: np.sort(sessions_of(a, EVENT_CUTOFF_MS)) for c, a in accmerger.items()}

    def has_in(sess: dict, c: int, lo: int, hi: int) -> bool:
        a = sess.get(c)
        return a is not None and a.size > 0 and bool(np.searchsorted(a, hi, "right") - np.searchsorted(a, lo, "left"))

    # primary class column per (t, cik)
    def primary_map(t: int) -> dict:
        idx = np.nonzero(in_u[t])[0]
        return dict(zip(ds.cik[t, idx].tolist(), idx.tolist()))

    prim = [primary_map(t) for t in range(S)]

    # per-d0 control pools by cell (transient)
    pool_cache: dict[int, tuple] = {}

    def pools(d0: int):
        if d0 in pool_cache:
            return pool_cache[d0]
        both = in_u[d0] & in_u[d0 - 1] & np.isfinite(ret[d0]) & np.isfinite(sig20[d0 - 1]) & np.isfinite(med20[d0 - 1])
        idx = np.nonzero(both)[0]
        dvq = np.quantile(med20[d0 - 1, idx], [0.2, 0.4, 0.6, 0.8])
        sq = np.quantile(sig20[d0 - 1, idx], [0.2, 0.4, 0.6, 0.8])
        cell_all = np.full(J, -1, np.int64)
        cell_all[idx] = np.searchsorted(dvq, med20[d0 - 1, idx], "right") * 5 + np.searchsorted(sq, sig20[d0 - 1, idx], "right")
        ciks = ds.cik[d0, idx]
        ok = screenable(d0, ciks)
        entry_ord, exit_ord = data_ord[d0 + 1], data_ord[min(d0 + 1 + H03, last_i)]
        dec_ms = close_all[off + d0]
        # Amendment 1: controls are matched on whether an expected earnings date falls inside the hold, not excluded
        hit = (exp_acc < dec_ms) & (exp_ord >= entry_ord) & (exp_ord <= exit_ord)
        exp_in = set(np.unique(exp_cik[hit]).tolist())
        flag_all = np.zeros(J, bool)
        for k, (j, c) in enumerate(zip(idx.tolist(), ciks.tolist())):
            flag_all[j] = c in exp_in
            if not ok[k] or has_in(sess8k, c, d0 - 10, d0) or has_in(sess202, c, d0 - 10, d0):
                cell_all[j] = -1
        by_cell = {(cell, f): np.nonzero((cell_all == cell) & (flag_all == f))[0] for cell in range(25) for f in (False, True)}
        pool_cache.clear()
        pool_cache[d0] = (cell_all, by_cell, dvq, sq, exp_in)
        return pool_cache[d0]

    excl = Counter()
    scored = []   # (cik, d0, z, items)
    for (c, d0) in sorted(cand, key=lambda k: (k[1], k[0])):
        items = cand[(c, d0)]
        if "4.02" in items or "3.01" in items:
            excl["items_4.02_3.01"] += 1
            continue
        if has_in(sess202, c, d0 - 5, d0):
            excl["item202_in_d0-5_d0"] += 1
            continue
        if has_in(sessdeal, c, d0 - 2, d0):
            excl["offering_form_in_d0-2_d0"] += 1
            continue
        if ({"1.01", "2.01"} & items) and has_in(sessmerg, c, d0 - 20, d0):
            excl["merger_1.01_2.01_with_deal_form"] += 1
            continue
        dec_ms = close_all[off + d0]
        es, ea = exp_by_cik.get(c, (np.empty(0, np.int64), np.empty(0, np.int64)))
        if ((ea < dec_ms) & (np.abs(es - d0) <= 5)).any():
            excl["within_expected_earnings_pm5"] += 1
            continue
        j = prim[d0].get(c)
        if j is None or not in_u[d0 - 1, j]:
            excl["not_in_universe_d0-1_and_d0"] += 1
            continue
        if not (c in screen and screen[c][d0]):                   # Amendment 2 (S2)
            excl["event_not_screenable"] += 1
            continue
        if not (np.isfinite(sig20[d0 - 1, j]) and sig20[d0 - 1, j] > 0 and np.isfinite(ret[d0, j])):
            excl["no_sigma_or_reaction"] += 1
            continue
        cell_all, by_cell, dvq, sq, exp_in = pools(d0)
        cell = int(np.searchsorted(dvq, med20[d0 - 1, j], "right") * 5 + np.searchsorted(sq, sig20[d0 - 1, j], "right"))
        in_hold = c in exp_in
        pool = by_cell.get((cell, in_hold), np.array([], np.int64))
        pool = pool[ds.cik[d0, pool] != c]
        if pool.size < N_CONTROLS:
            excl["fewer_than_5_controls"] += 1
            continue
        rng = np.random.default_rng(np.random.SeedSequence(SEED, spawn_key=(int(c), int(d0))))
        ctl = rng.choice(pool, N_CONTROLS, replace=False)
        z = float((ret[d0, j] - ret[d0, ctl].mean()) / sig20[d0 - 1, j])
        scored.append((c, d0, z, items | ({"_earnings_in_hold"} if in_hold else set())))
    pool_cache.clear()
    rng_counts["scored"] = len(scored)

    def take(events):
        """One open position per CIK: an event whose entry is not after the previous kept exit is skipped."""
        kept, last_exit, skipped = [], {}, 0
        for c, d0, z, items in sorted(events, key=lambda e: (e[1], e[0])):
            if d0 + 1 <= last_exit.get(c, -1):
                skipped += 1
                continue
            last_exit[c] = d0 + 1 + H03
            kept.append((c, d0, z, items))
        return kept, skipped

    long_ev, long_skip = take([e for e in scored if e[2] >= Z_TRIGGER])
    bad_ev, bad_skip = take([e for e in scored if e[2] <= -Z_TRIGGER])
    for _, _, _, items in long_ev:
        items_primary.update(items)
    # Amendment 2 (S5, report-only): same-d0 no-news movers with z >= +2, same cell / same dv quintile
    by_d0 = defaultdict(list)
    for c, d0, _, _ in long_ev:
        by_d0[d0].append(c)
    cov_cell = cov_dvq = 0
    movers_per_day = []
    for d0 in sorted(by_d0):
        _, by_cell, dvq, sq, exp_in = pools(d0)
        ok_cols = np.nonzero(in_u[d0] & in_u[d0 - 1] & np.isfinite(ret[d0]) & np.isfinite(sig20[d0 - 1])
                             & (np.nan_to_num(sig20[d0 - 1]) > 0) & np.isfinite(med20[d0 - 1]))[0]
        mover_cells, mover_dvq = set(), set()
        for j in ok_cols.tolist():
            c = int(ds.cik[d0, j])
            if not (c in screen and screen[c][d0]) or (c in news_flag and news_flag[c][d0]):
                continue
            qd = int(np.searchsorted(dvq, med20[d0 - 1, j], "right"))
            cell = qd * 5 + int(np.searchsorted(sq, sig20[d0 - 1, j], "right"))
            pool = by_cell.get((cell, c in exp_in), np.array([], np.int64))
            pool = pool[ds.cik[d0, pool] != c]
            if pool.size < N_CONTROLS:
                continue
            rng = np.random.default_rng(np.random.SeedSequence(SEED, spawn_key=(c, int(d0))))
            ctl = rng.choice(pool, N_CONTROLS, replace=False)
            if (ret[d0, j] - ret[d0, ctl].mean()) / sig20[d0 - 1, j] >= Z_TRIGGER:
                mover_cells.add(cell)
                mover_dvq.add(qd)
        movers_per_day.append(len(mover_cells))
        for c in by_d0[d0]:
            j = prim[d0][c]
            qd = int(np.searchsorted(dvq, med20[d0 - 1, j], "right"))
            cell = qd * 5 + int(np.searchsorted(sq, sig20[d0 - 1, j], "right"))
            cov_cell += cell in mover_cells
            cov_dvq += qd in mover_dvq
    chan = {"events": len(long_ev), "share_with_cell_matched_mover": round(cov_cell / max(len(long_ev), 1), 3),
            "share_with_dv_quintile_mover": round(cov_dvq / max(len(long_ev), 1), 3),
            "distinct_mover_cells_per_event_day_median": float(np.median(movers_per_day)) if movers_per_day else 0.0}
    entries03 = np.array([d0 + 1 for _, d0, _, _ in long_ev], np.int64)
    blocks03 = blocks_of(entries03, first_entry03, last_entry03)

    def twin_cover(events, h_of):
        full = part = none = 0
        for ev in events:
            c, entry, h, j = ev
            lo = entry + h + 5                  # S2: twin entries on or after exit + 5
            hi = last_i - h                     # twin exit inside the window
            k = int(in_u[max(lo - 1, 0):max(hi, lo - 1), j].sum()) if hi >= lo else 0
            full += k >= 20
            part += 0 < k < 20
            none += k == 0
        return {"full_20": full, "partial_1_19": part, "none": none}

    tw03 = twin_cover([(c, d0 + 1, H03, prim[d0][c]) for c, d0, _, _ in long_ev], None)
    as03 = {
        "candidates": rng_counts["candidates_cik_d0"], "exclusions": dict(excl), "scored": len(scored),
        "triggered_good_news_z_ge_2": sum(1 for e in scored if e[2] >= Z_TRIGGER),
        "triggered_bad_news_z_le_-2_report_only": sum(1 for e in scored if e[2] <= -Z_TRIGGER),
        "primary_long_events_n": len(long_ev), "skipped_open_position": long_skip,
        "bad_news_kept_report_only": len(bad_ev), "bad_news_skipped_open_position": bad_skip,
        "primary_2025_entries": int(sum(not y2026[d0 + 1] for _, d0, _, _ in long_ev)),
        "primary_2026_entries": int(sum(bool(y2026[d0 + 1]) for _, d0, _, _ in long_ev)),
        "primary_by_item_top": dict(items_primary.most_common(12)),
        "block_counts_20_sessions": blocks03,
        "twin_coverage_S2": tw03,
        "chan_no_news_coverage_S5": chan,
        "report_date_filter_S6": {k: v for k, v in rng_counts.items() if k.startswith("filings_")},
    }
    sig03 = SIGMA_SESSION * math.sqrt(H03)
    as03["mde_primary"] = event_mde(len(long_ev), blocks03, sig03, RHO)
    as03["mde_rho_sensitivity"] = {str(r): event_mde(len(long_ev), blocks03, sig03, r)["MDE_bps"] for r in RHO_SENS}
    as03["plausible_top_bps"] = TOPS["AS03"]
    as03["verdict"] = verdict(len(long_ev), as03["mde_primary"]["G"], as03["mde_primary"]["MDE_bps"], TOPS["AS03"], MIN_G)

    # ================================================================ AS06'
    dc = Counter()
    payer_ex: dict[int, list] = defaultdict(list)    # column -> ex-date ordinals (CD, frequency 4), for the payer pool
    ev06 = []
    seen = set()
    cs_cols = set(np.nonzero(ds.cs_ok.any(axis=0))[0].tolist())
    for tk, ex, decl, typ, freq, cur, amt in divs:
        j = tix.get(tk)
        if j is None or j not in cs_cols or not ex:
            continue
        dc[f"cs_type_{typ}_freq_{freq}"] += 1
        if typ != "CD" or freq != 4 or (cur or "USD") != "USD":
            continue
        if (tk, ex) in seen:
            dc["duplicate_ticker_exdate_cd_q"] += 1
            continue
        seen.add((tk, ex))
        try:
            if not float(amt) > 0:
                continue
        except (TypeError, ValueError):
            continue
        x_ord = date.fromisoformat(str(ex)[:10]).toordinal()
        payer_ex[j].append(x_ord)
        dc["cs_cd_q_usd"] += 1
        if not decl:
            dc["cs_cd_q_usd_no_declaration_date"] += 1
            continue
        x = int(np.searchsorted(data_ord, x_ord, "left"))
        if x >= S or data_ord[x] != x_ord:
            dc["exdate_not_a_session_in_window"] += 1
            continue
        sd = int(np.searchsorted(data_ord, date.fromisoformat(str(decl)[:10]).toordinal(), "right"))
        e = max(sd, x - (MAX_H06 + 1))
        if e > x - 2:
            dc["declared_too_late_h_lt_1"] += 1
            continue
        if e - 1 < MIN_BARS - 1:
            dc["before_first_decision"] += 1
            continue
        if not in_u[e - 1, j]:
            dc["not_primary_class_in_universe"] += 1
            continue
        ev06.append((int(ds.cik[e - 1, j]), e, x - 1 - e, j))
    ev06.sort(key=lambda r: (r[1], r[0]))
    kept06, last_exit, skip06 = [], {}, 0
    for c, e, h, j in ev06:
        if e <= last_exit.get(c, -1):
            skip06 += 1
            continue
        last_exit[c] = e + h
        kept06.append((c, e, h, j))
    hs = np.array([h for _, _, h, _ in kept06], np.float64)
    entries06 = np.array([e for _, e, _, _ in kept06], np.int64)
    blocks06 = blocks_of(entries06, MIN_BARS, last_i - 1) if kept06 else []
    # payer pool at each decision session: primary-class CS in U(t) with a CD quarterly ex-date in the prior 400 days
    payer_pool = []
    for c, e, h, j in kept06[:: max(1, len(kept06) // 400)]:
        t = e - 1
        cols = np.nonzero(in_u[t])[0]
        lo = data_ord[t] - SCREEN_DAYS
        payer_pool.append(sum(1 for jj in cols.tolist() if any(lo <= xo <= data_ord[t] for xo in payer_ex.get(jj, ()))))
    hmean = float(hs.mean()) if hs.size else 0.0
    as06 = {
        "dividend_rows_cs": dict(sorted(dc.items())), "primary_events_n": len(kept06), "skipped_open_position": skip06,
        "hold_sessions": {"mean": round(hmean, 2), "share_h_20": round(float((hs == 20).mean()), 3) if hs.size else None,
                          "share_h_le_5": round(float((hs <= 5).mean()), 3) if hs.size else None},
        "primary_2025_entries": int(sum(not y2026[e] for _, e, _, _ in kept06)),
        "primary_2026_entries": int(sum(bool(y2026[e]) for _, e, _, _ in kept06)),
        "block_counts_20_sessions": blocks06,
        "payer_pool_sampled": {"min": int(min(payer_pool)) if payer_pool else 0,
                               "median": float(np.median(payer_pool)) if payer_pool else 0.0},
        "twin_coverage_S2": twin_cover([(c, e, h, j) for c, e, h, j in kept06], None),
    }
    sig06 = SIGMA_SESSION * math.sqrt(hmean) if hmean else float("inf")
    as06["mde_primary"] = event_mde(len(kept06), blocks06, sig06, RHO)
    as06["mde_rho_sensitivity"] = {str(r): event_mde(len(kept06), blocks06, sig06, r)["MDE_bps"] for r in RHO_SENS}
    as06["mde_sigma_450_sensitivity"] = event_mde(len(kept06), blocks06, SIGMA_SESSION_DIV_SENS * math.sqrt(hmean), RHO)["MDE_bps"]
    as06["plausible_top_bps"] = TOPS["AS06p"]
    as06["verdict"] = verdict(len(kept06), as06["mde_primary"]["G"], as06["mde_primary"]["MDE_bps"], TOPS["AS06p"], MIN_G)

    # ================================================================ AS08
    sizes, sizes_2025, sizes_2026, n_u25 = [], [], [], []
    for t in range(MIN_BARS - 1, last_i - (H08 + 1) + 1):
        cols = np.nonzero(in_u[t] & (med20[t] >= MIN_DV_U25))[0]
        ciks = ds.cik[t, cols]
        ok = screenable(t, ciks)
        quiet = np.array([not bool(news_flag[c][t]) if c in news_flag else True for c in ciks.tolist()])
        n = int((ok & quiet).sum())
        sizes.append(n)
        n_u25.append(int(cols.size))
        (sizes_2026 if y2026[t + 1] else sizes_2025).append(n)
    sz = np.array(sizes)
    d_ok = int((sz >= AS08_MIN_NAMES).sum())
    as08 = {
        "decision_days": len(sizes), "days_with_ge_50_names": d_ok,
        "no_news_universe_names": {"min": int(sz.min()), "p10": float(np.percentile(sz, 10)), "median": float(np.median(sz)),
                                   "max": int(sz.max())},
        "u25_screenable_before_news_screen_median": float(np.median(n_u25)),
        "long_quintile_median_names": float(np.median(sz // 5)),
        "median_2025": float(np.median(sizes_2025)) if sizes_2025 else None,
        "median_2026": float(np.median(sizes_2026)) if sizes_2026 else None,
    }
    as08["mde_primary"] = sharpe_mde(d_ok)
    as08["plausible_top_sharpe"] = TOPS["AS08"]
    as08["asymmetric_top_report_only"] = AS08_TOP_ASYMMETRIC
    as08["ratio_to_top"] = round(as08["mde_primary"]["MDE_sharpe_annual"] / TOPS["AS08"], 3)
    as08["ratio_to_asymmetric_top_report_only"] = round(as08["mde_primary"]["MDE_sharpe_annual"] / AS08_TOP_ASYMMETRIC, 3)
    as08["verdict"] = verdict(d_ok * 1000, as08["mde_primary"]["P"], as08["mde_primary"]["MDE_sharpe_annual"],
                              TOPS["AS08"], MIN_P)

    # ================================================================ forms (counts only)
    form_counts = Counter()
    lo_w, hi_w = close_all[off] - DAY_MS, close_all[off + last_i]
    for rows_ in filings.values():
        for acc, form, _, _ in rows_:
            if lo_w <= acc <= hi_w:
                form_counts[form] += 1

    report = {
        "study": "ALPHA-SCAN-v2 G3 power check (counts only; Sleeve A)",
        "protocol": {"path": str(PROTOCOL.relative_to(ROOT)), "sha256": protocol_sha},
        "data": {"binding": "PRE-EARN-DRIFT v1 snapshot (receipt row 2322), reused, exploratory; 2026-H1 under D1",
                 "pre_earn_spec_sha256": digest, "manifest_sha256": manifest_sha, "files_verified": len(files),
                 "window": [FIRST.isoformat(), LAST.isoformat()], "sessions": S},
        "code_sha256": sha_bytes(Path(__file__)),
        "guards": {"mapped_protected_tickers_excluded_by_cik": mapped, "mapped_ciks_excluded": len(mapped_ciks),
                   "sic_6770_ciks_excluded": len(spac_ciks), "universe_tickers_guarded_each": len(used),
                   "assert_permitted_each": "passed"},
        "edgar_parse": dict(parse_counts), "forms_in_window": dict(sorted(form_counts.items())),
        "AS03": as03, "AS06p": as06, "AS08": as08,
        "price_data_use": "universe filters and decision-time triggers only; no forward return computed; no ticker, "
                          "price, return or dated row persisted",
    }
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / "COUNTS.json"
    path.write_text(json.dumps(report, indent=1, sort_keys=True))
    print(json.dumps({k: report[k]["verdict"] for k in ("AS03", "AS06p", "AS08")}, indent=1))
    print(f"wrote {path.relative_to(ROOT)} sha256 {sha_bytes(path)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
