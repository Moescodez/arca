"""SIP-ORB5-SLIPCENSUS-v1: buy, validate, count and run the slippage census once (owner-approved 2026-12-10).

    .venv/bin/python scripts/research/sip_orb5_slipcensus_run.py quote-bulk     # free get_cost, both bulk items
    .venv/bin/python scripts/research/sip_orb5_slipcensus_run.py buy-bulk       # first-5-minute bars + validation daily bars
    .venv/bin/python scripts/research/sip_orb5_slipcensus_run.py prepare        # feed check, candidate count, census names
    .venv/bin/python scripts/research/sip_orb5_slipcensus_run.py buy-census     # re-quote, then mbp-1 + ohlcv-1m for the names
    .venv/bin/python scripts/research/sip_orb5_slipcensus_run.py census         # the measurement, once

Frozen texts: docs/research/sip_orb5_long_v1/DRAFT_SPEC_v1_r2.md (spec) and SLIPPAGE_CENSUS_PLAN_v1_r2.md (plan); both
hashes are checked on every run, and the census registration (registry) must exist before any purchase.
The hard cumulative cap is $5: every download is quoted first and refused if the spend ledger plus the quote passes it.
The stage-0 quote picks file (full-day-volume proxy) is never opened.
Only aggregates are printed. Per-name detail stays under data/ (gitignored). No 2026 data is read.
"""
from __future__ import annotations

import csv
import gzip
import hashlib
import json
import math
import statistics
import sys
import time
from collections import defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts/research"))

import requests  # noqa: E402

import tlt_monthend_calendar_check as CAL  # noqa: E402
from c1_hist_databento import BASE, key  # noqa: E402
from src.data_acquisition.protected import _BARE, assert_permitted, assert_permitted_each  # noqa: E402
from src.research.experiment_registry import read_registry  # noqa: E402

ET = ZoneInfo("America/New_York")
DOC = ROOT / "docs/research/sip_orb5_long_v1"
SPEC_SHA = "ab63b073ca24e108cbf60027e6b9b1bc00add42d92d1cac894b5be9f6bb7db40"
PLAN_SHA = "474c92fed6e32e8bbd260a235801ab8f7e23e025fdbe5f1dff02e17f8783cd2a"
TRIAL = "SIP-ORB5-SLIPCENSUS-v1"
SNAP = ROOT / "data/research/pre_earn_drift_v1"
SNAP_MANIFEST_SHA = "c1984b3805dd9b6052a5be9d2e85adfab0612e902813ee88029eb37f299a2981"
DATA = ROOT / "data/research/sip_orb5_long_v1"
FIRST5 = DATA / "equs_first5"
VALID = DATA / "equs_1d_validation.csv.gz"
CRAW = DATA / "census_raw"
SPEND = DATA / "spend_ledger.json"
NAMES = DATA / "census_names.json"
DETAIL = DATA / "census_detail.json"
FORBIDDEN = DATA / "slippage_quote_picks_2025.json"           # stage-0 proxy picks: never an input
REP = ROOT / "reports/research/sip_orb5_long_v1/census"
PREP_OUT = REP / "PREPARE_RESULT.json"
OUT = REP / "SLIPCENSUS_RESULT.json"
CAP = 5.0
DATASET = "EQUS.MINI"
FIRST, LAST = date(2024, 12, 9), date(2025, 12, 31)
VALID_END = date(2024, 12, 30)
DEGRADED = {"2025-03-24", "2025-04-04", "2025-05-06", "2025-06-04", "2025-06-16", "2025-07-09", "2025-08-08", "2025-08-13",
            "2025-08-19", "2025-08-25", "2025-09-03", "2025-09-08", "2025-09-12", "2025-10-10", "2025-10-13"}
HALF = {"2024-12-24", "2025-07-03", "2025-11-28", "2025-12-24"}
CENSUS = ["2025-01-02", "2025-01-22", "2025-02-07", "2025-02-26", "2025-03-17", "2025-04-03", "2025-04-23",
          "2025-05-12", "2025-05-29", "2025-06-18", "2025-07-11", "2025-07-29", "2025-08-18", "2025-09-10",
          "2025-09-29", "2025-10-17", "2025-11-05", "2025-11-21", "2025-12-11", "2025-12-31"]
LOOK = 14
NS = 1_000_000_000


# ---------- guards and helpers ----------
def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def guard() -> None:
    if sha(DOC / "DRAFT_SPEC_v1_r2.md") != SPEC_SHA or sha(DOC / "SLIPPAGE_CENSUS_PLAN_v1_r2.md") != PLAN_SHA:
        raise SystemExit("refused: a frozen text changed")
    regs = [r for r in read_registry() if r.get("event_type") == "experiment_registration" and r.get("strategy_id") == TRIAL]
    if len(regs) != 1 or regs[0].get("spec_sha256") != PLAN_SHA:
        raise SystemExit("refused: the census registration is missing or has another plan hash")
    for s in ("SPY", "QQQ", "IWM"):                              # ALL_SYMBOLS includes index trackers
        assert_permitted(s, FIRST, LAST)


def is_session(d: date) -> bool:
    return d.weekday() < 5 and not CAL.is_holiday(d.year, d.month, d.day) and d.isoformat() not in CAL.UNSCHEDULED


def sessions() -> list[str]:
    out, d = [], FIRST
    while d <= LAST:
        if is_session(d):
            out.append(d.isoformat())
        d = date.fromordinal(d.toordinal() + 1)
    return out


def ns(day: str, hh: int, mm: int, ss: float = 0.0) -> int:
    d = date.fromisoformat(day)
    t = datetime(d.year, d.month, d.day, hh, mm, tzinfo=ET).timestamp()
    return int(round((t + ss) * NS))


def iso_ns(x: int) -> str:
    return datetime.fromtimestamp(x / NS, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def api(endpoint: str, params: dict, stream: bool = False) -> requests.Response:
    k = key()
    for attempt in range(6):
        try:
            r = requests.post(f"{BASE}/{endpoint}", auth=(k, ""), data=params, timeout=300, stream=stream)
        except requests.exceptions.RequestException:
            time.sleep(2 ** attempt)
            continue
        if r.status_code in (429, 500, 502, 503, 504):
            time.sleep(2 ** attempt)
            continue
        if r.status_code != 200:
            raise SystemExit(f"{endpoint}: HTTP {r.status_code} {r.text[:300]}")
        return r
    raise SystemExit(f"{endpoint}: repeated failures")


def cost(params: dict) -> float:
    return float(api("metadata.get_cost", params).json())


def spent() -> float:
    return sum(e["quoted_usd"] for e in json.loads(SPEND.read_text())) if SPEND.exists() else 0.0


def buy(params: dict, path: Path, label: str, map_symbols: bool = True) -> None:
    """Quote, check the cumulative cap, then download as gzip csv. A file already on disk is not bought again."""
    if path.exists():
        return
    q = cost(params)
    if spent() + q > CAP + 1e-9:
        raise SystemExit(f"refused: {label} would take spend to ${spent() + q:.4f}, over the ${CAP} cap")
    r = api("timeseries.get_range", {**params, "encoding": "csv", "pretty_px": "true", "pretty_ts": "false",
                                     "map_symbols": "true" if map_symbols else "false", "compression": "none"},
            stream=True)
    tmp = path.with_suffix(".part")
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(tmp, "wb") as f:
        for chunk in r.iter_content(1 << 20):
            f.write(chunk)
    tmp.rename(path)
    led = json.loads(SPEND.read_text()) if SPEND.exists() else []
    led.append({"label": label, "quoted_usd": q, "file": str(path.relative_to(ROOT)), "sha256": sha(path),
                "at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
    SPEND.write_text(json.dumps(led, indent=1))


SYMB = DATA / "symbology"


def symbology(day: str) -> dict[int, str]:
    """instrument_id -> raw symbol for one session (free symbology.resolve; ALL_SYMBOLS get_range carries no mapping)."""
    p = SYMB / f"{day}.json.gz"
    if not p.exists():
        nxt = date.fromordinal(date.fromisoformat(day).toordinal() + 1).isoformat()
        res = api("symbology.resolve", {"dataset": DATASET, "symbols": "ALL_SYMBOLS", "stype_in": "raw_symbol",
                                        "stype_out": "instrument_id", "start_date": day, "end_date": nxt}).json()
        if res.get("status") not in (0, 1):
            raise SystemExit(f"symbology {day}: {res.get('message')}")
        SYMB.mkdir(parents=True, exist_ok=True)
        with gzip.open(p, "wt") as f:
            json.dump(res["result"], f)
    out = {}
    for sym, spans in json.load(gzip.open(p, "rt")).items():
        for sp in spans:
            if sp["d0"] <= day < sp["d1"]:
                out[int(sp["s"])] = sym
    return out


def first5_params(day: str) -> dict:
    return {"dataset": DATASET, "symbols": "ALL_SYMBOLS", "schema": "ohlcv-1m", "stype_in": "raw_symbol",
            "start": iso_ns(ns(day, 9, 30)), "end": iso_ns(ns(day, 9, 35))}


VALID_PARAMS = {"dataset": DATASET, "symbols": "ALL_SYMBOLS", "schema": "ohlcv-1d", "stype_in": "raw_symbol",
                "start": FIRST.isoformat(), "end": date.fromordinal(VALID_END.toordinal() + 1).isoformat()}


def read_csv_gz(p: Path):
    if p.resolve() == FORBIDDEN.resolve():
        raise SystemExit("refused: the stage-0 proxy picks file is not an input")
    with gzip.open(p, "rt", newline="") as f:
        yield from csv.DictReader(f)


# ---------- stage: quote-bulk / buy-bulk ----------
def quote_bulk() -> None:
    guard()
    ss = sessions()
    tot = sum(cost(first5_params(s)) for s in ss)
    v = cost(VALID_PARAMS)
    print(json.dumps({"sessions": len(ss), "first5_usd": round(tot, 4), "validation_1d_usd": round(v, 4),
                      "bulk_total_usd": round(tot + v, 4), "spent_so_far_usd": round(spent(), 4), "cap_usd": CAP}))
    if spent() + tot + v > CAP:
        raise SystemExit("refused: the bulk items alone pass the cap")


def buy_bulk() -> None:
    guard()
    for s in sessions():
        buy(first5_params(s), FIRST5 / f"{s}.csv.gz", f"first5 {s}", map_symbols=False)
        symbology(s)
    buy(VALID_PARAMS, VALID, "validation ohlcv-1d", map_symbols=False)
    print("bulk bought; spend so far $", round(spent(), 4))


# ---------- daily snapshot (Massive) ----------
def load_daily() -> dict:
    if sha(SNAP / "MANIFEST.json") != SNAP_MANIFEST_SHA:
        raise SystemExit("refused: the snapshot manifest changed")
    man = json.loads((SNAP / "MANIFEST.json").read_text())["sha256"]

    def checked(p: Path):
        if man.get(str(p.relative_to(ROOT))) != sha(p):
            raise SystemExit(f"refused: {p.name} does not match the manifest")
        return json.load(gzip.open(p))

    days = [s for s in sessions() if (SNAP / f"raw/grouped_daily/{s}.json.gz").exists()]
    bars: dict[str, dict[int, tuple]] = defaultdict(dict)
    for i, s in enumerate(days):
        for r in checked(SNAP / f"raw/grouped_daily/{s}.json.gz").get("results") or []:
            if all(k in r for k in ("T", "o", "h", "l", "c", "v")):
                bars[r["T"]][i] = (float(r["o"]), float(r["h"]), float(r["l"]), float(r["c"]), float(r["v"]))
    lists = {}
    for d in sorted(x for x in (SNAP / "raw/reference_tickers").iterdir() if x.is_dir() and x.name <= LAST.isoformat()):
        cs = set()
        for page in sorted(d.glob("page_*.json.gz")):
            for r in checked(page).get("results") or []:
                if r.get("type") == "CS" and r.get("ticker"):
                    cs.add(r["ticker"])
        lists[d.name] = cs
    splits = defaultdict(list)
    for page in sorted((SNAP / "raw/splits").glob("page_*.json.gz")):
        for r in checked(page).get("results") or []:
            if r["execution_date"] <= LAST.isoformat():
                splits[r["ticker"]].append(r["execution_date"])
    return {"days": days, "idx": {s: i for i, s in enumerate(days)}, "bars": bars, "lists": lists, "splits": splits}


def cs_on(dly: dict, day: str) -> set[str]:
    k = max(x for x in dly["lists"] if x <= day)
    return dly["lists"][k]


def daily_ok(dly: dict, t: str, sym: str):
    """Spec §2 daily part: (ATR14, mean volume) or None. Uses sessions t-15..t-1 and splits up to t."""
    i = dly["idx"].get(t)
    b = dly["bars"].get(sym)
    if i is None or b is None or i < LOOK + 1 or any(j not in b for j in range(i - LOOK - 1, i)):
        return None
    days = dly["days"]
    if any(days[i - LOOK] <= ed <= t for ed in dly["splits"].get(sym, ())):
        return None
    avgv = statistics.fmean(b[j][4] for j in range(i - LOOK, i))
    atr = statistics.fmean(max(b[j][1], b[j - 1][3]) - min(b[j][2], b[j - 1][3]) for j in range(i - LOOK, i))
    if avgv >= 1_000_000 and atr > 0.50:
        return atr, avgv
    return None


# ---------- first-5-minute bars (EQUS.MINI) ----------
def load_first5(day: str) -> dict[str, dict]:
    """symbol -> {open, high, close, vol} over 09:30..09:34 bars."""
    out: dict[str, dict] = {}
    rows = defaultdict(list)
    ids = symbology(day)
    for r in read_csv_gz(FIRST5 / f"{day}.csv.gz"):
        sym = ids.get(int(r["instrument_id"]))
        if sym is None:
            continue
        rows[sym].append((int(r["ts_event"]), float(r["open"]), float(r["high"]), float(r["close"]), float(r["volume"])))
    for s, rr in rows.items():
        rr.sort()
        out[s] = {"open": rr[0][1], "high": max(x[2] for x in rr), "close": rr[-1][3], "vol": sum(x[4] for x in rr),
                  "first_ts": rr[0][0]}
    return out


def prepare() -> None:
    guard()
    ss = sessions()
    if any(not (FIRST5 / f"{s}.csv.gz").exists() for s in ss) or not VALID.exists():
        raise SystemExit("refused: bulk data incomplete; run buy-bulk")
    dly = load_daily()

    # step 0 (b): volume-share stability on lookback-only sessions 2024-12-09..12-30
    vdays = [s for s in ss if s <= VALID_END.isoformat()]
    eq = defaultdict(dict)
    vmaps = {d: symbology(d) for d in vdays}
    for r in read_csv_gz(VALID):
        d = datetime.fromtimestamp(int(r["ts_event"]) / NS, tz=timezone.utc).date().isoformat()
        sym = vmaps[d].get(int(r["instrument_id"])) if d in vmaps else None
        if sym is not None:
            eq[sym][d] = float(r["volume"])
    share = defaultdict(list)
    open_dev = []
    f5_valid = {d: load_first5(d) for d in vdays}
    for d in vdays:
        i = dly["idx"][d]
        cs = cs_on(dly, d)
        for sym, b in dly["bars"].items():
            if sym not in cs or not _BARE.fullmatch(sym) or i not in b:
                continue
            o, _h, _l, c, v = b[i]
            if c <= 5 or v < 1_000_000:
                continue
            if sym in eq and d in eq[sym] and v > 0:
                share[sym].append(eq[sym][d] / v)
            f = f5_valid[d].get(sym)
            if f and o > 0:
                open_dev.append(abs(f["open"] - o) / o * 1e4)
    cvs = [statistics.pstdev(x) / statistics.fmean(x) for x in share.values() if len(x) >= 10 and statistics.fmean(x) > 0]
    med_share = statistics.median([statistics.fmean(x) for x in share.values() if len(x) >= 10])
    med_cv = statistics.median(cvs)
    od = sorted(open_dev)
    feed = {"sessions": vdays, "stocks_with_10plus_sessions": len(cvs), "median_cv_of_share": round(med_cv, 4),
            "pass_b": med_cv <= 0.25, "median_share_equs_over_massive": round(med_share, 4),
            "open_dev_bps_report_only": {"n": len(od), "median": round(od[len(od) // 2], 2),
                                         "p90": round(od[int(0.9 * (len(od) - 1))], 2)},
            "stock_rule": "CS (latest list on or before the day), Massive close > $5 and volume >= 1M that day",
            "disclosure": "a pass does not establish that EQUS.MINI includes the primary-exchange opening auctions"}

    # one pass over the first-5-minute files: all-symbol volume per session and vol5 per symbol (lookback input)
    tot5, vol5 = {}, defaultdict(dict)
    for s in ss:
        f = f5_valid.get(s) or load_first5(s)
        tot5[s] = sum(x["vol"] for x in f.values())
        for sym, x in f.items():
            vol5[sym][s] = x["vol"]
        del f

    # session feed check and valid lookback sessions
    feed_ok, priors = {}, []
    for s in ss:
        if s in DEGRADED:
            feed_ok[s] = False
            continue
        prev = priors[-LOOK:]
        feed_ok[s] = True if len(prev) < 5 else tot5[s] >= 0.5 * statistics.median(tot5[p] for p in prev)
        priors.append(s)
    valid_look = [s for s in ss if feed_ok[s]]

    out = {"trial": TRIAL, "stage": "prepare", "feed_validation": feed,
           "session_feed_check_failures": sorted(s for s in ss if s not in DEGRADED and not feed_ok[s])}
    if not feed["pass_b"]:
        out["verdict"] = "INCONCLUSIVE_DATA"
        REP.mkdir(parents=True, exist_ok=True)
        PREP_OUT.write_text(json.dumps(out, indent=1))
        print(json.dumps(out, indent=1))
        return

    def candidates(t: str, f5t: dict) -> list[tuple[float, str]]:
        prior = [s for s in valid_look if s < t][-LOOK:]
        if len(prior) < LOOK:
            return []
        cs = cs_on(dly, t)
        out_c = []
        for sym, x in f5t.items():
            if sym not in cs or not _BARE.fullmatch(sym):
                continue
            if not (x["close"] > 5 and x["close"] > x["open"]):
                continue
            hist = [vol5[sym].get(p, 0.0) for p in prior]
            if min(hist) <= 0:
                continue
            rv = x["vol"] / statistics.fmean(hist)
            if rv < 1.0 or daily_ok(dly, t, sym) is None:
                continue
            out_c.append((rv, sym))
        out_c.sort(key=lambda z: (-z[0], z[1]))
        return out_c

    w2eval = [s for s in ss if s.startswith("2025") and s not in CENSUS and s not in DEGRADED and s not in HALF and feed_ok[s]]
    counts = [len(candidates(s, load_first5(s))) for s in w2eval]
    names = {}
    for s in CENSUS:
        if not feed_ok[s]:
            continue
        f5s = load_first5(s)
        top = candidates(s, f5s)[:10]
        syms = [t for _r, t in top]
        if syms:
            assert_permitted_each(syms, date.fromisoformat(s), date.fromisoformat(s))
        names[s] = [{"symbol": t, "rvol": rv, **f5s[t], "atr14": daily_ok(dly, s, t)[0]} for rv, t in top]
    DATA.mkdir(parents=True, exist_ok=True)
    NAMES.write_text(json.dumps(names, indent=1))
    cs_sorted = sorted(counts)
    out.update({
        "w2_eval_sessions_after_feed_check": len(w2eval),
        "candidates_per_session": {"median": statistics.median(counts), "p10": cs_sorted[int(0.1 * (len(cs_sorted) - 1))],
                                   "p90": cs_sorted[int(0.9 * (len(cs_sorted) - 1))], "min": cs_sorted[0], "max": cs_sorted[-1],
                                   "sessions_below_6": sum(c < 6 for c in counts)},
        "spec_kill_line_2": "KILL" if statistics.median(counts) < 6 else "not triggered",
        "census_sessions_kept": len(names), "census_name_days": sum(len(v) for v in names.values()),
        "census_names_file_sha256": sha(NAMES), "spent_usd": round(spent(), 4),
        "created_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    })
    REP.mkdir(parents=True, exist_ok=True)
    PREP_OUT.write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))


# ---------- stage: buy-census ----------
WINDOWS = (("open", (9, 30), (10, 0)), ("close", (15, 54), (15, 56)))


def census_params(day: str, syms: list[str], schema: str, w) -> dict:
    return {"dataset": DATASET, "symbols": ",".join(syms), "schema": schema, "stype_in": "raw_symbol",
            "start": iso_ns(ns(day, *w[1])), "end": iso_ns(ns(day, *w[2]))}


def buy_census() -> None:
    guard()
    prep = json.loads(PREP_OUT.read_text())
    if prep.get("verdict") == "INCONCLUSIVE_DATA":
        raise SystemExit("refused: feed validation failed; nothing more is bought")
    names = json.loads(NAMES.read_text())
    jobs = [(d, [x["symbol"] for x in v], sch, w) for d, v in names.items() if v for sch in ("mbp-1", "ohlcv-1m") for w in WINDOWS]
    q = sum(cost(census_params(d, s, sch, w)) for d, s, sch, w in jobs)
    print(json.dumps({"census_requests": len(jobs), "requote_usd": round(q, 4), "spent_usd": round(spent(), 4),
                      "remaining_usd": round(CAP - spent(), 4)}))
    if spent() + q > CAP:
        raise SystemExit("refused: the census data would pass the cumulative cap")
    for d, s, sch, w in jobs:
        buy(census_params(d, s, sch, w), CRAW / f"{d}_{sch}_{w[0]}.csv.gz", f"census {d} {sch} {w[0]}")
    print("census data bought; spend so far $", round(spent(), 4))


# ---------- stage: census ----------
def load_mbp(p: Path) -> dict[str, list[tuple]]:
    out = defaultdict(list)
    for r in read_csv_gz(p):
        def f(x):
            return float(x) if x not in ("", None) else float("nan")
        out[r["symbol"]].append((int(r["ts_recv"]), r["action"], f(r["price"]), f(r["size"]), f(r["bid_px_00"]),
                                 f(r["ask_px_00"]), f(r["bid_sz_00"]), f(r["ask_sz_00"])))
    return out


def load_bars(p: Path) -> dict[str, dict[int, tuple]]:
    out = defaultdict(dict)
    for r in read_csv_gz(p):
        out[r["symbol"]][int(r["ts_event"])] = (float(r["open"]), float(r["high"]), float(r["low"]), float(r["close"]))
    return out


def state_index(recs: list[tuple], t: int) -> int:
    """Index of the last record with ts_recv <= t (bisect on the sorted list); -1 if none."""
    lo, hi = 0, len(recs)
    while lo < hi:
        mid = (lo + hi) // 2
        if recs[mid][0] <= t:
            lo = mid + 1
        else:
            hi = mid
    return lo - 1


def buy_walk(recs, arrive: int, until: int, limit: float, q: int):
    """Spec/plan entry fill: from the state at arrival to arrival + TIF, buy at ask <= limit, deducting own fills per price."""
    i = max(state_index(recs, arrive), 0)
    got, cost_, used = 0, 0.0, defaultdict(float)
    over_display = None
    while i < len(recs) and recs[i][0] <= until and got < q:
        ask, asz = recs[i][5], recs[i][7]
        if over_display is None and not math.isnan(asz):
            over_display = q > asz
        if not math.isnan(ask) and ask <= limit + 1e-9:
            take = min(max(asz - used[ask], 0), q - got)
            if take > 0:
                used[ask] += take
                got += take
                cost_ += take * ask
        i += 1
    return got, (cost_ / got if got else None), over_display


def sell_walk(recs, arrive: int, q: int):
    """Exit: walk the bids with no limit until q is sold; deduct own sales per price; unsold valued at the last bid."""
    i = max(state_index(recs, arrive), 0)
    sold, val, used, last_bid = 0, 0.0, defaultdict(float), None
    while i < len(recs) and sold < q:
        bid, bsz = recs[i][4], recs[i][6]
        if not math.isnan(bid):
            last_bid = bid
            take = min(max(bsz - used[bid], 0), q - sold)
            if take > 0:
                used[bid] += take
                sold += take
                val += take * bid
        i += 1
    if sold < q and last_bid is not None:
        val += (q - sold) * last_bid
        sold = q
    return (val / sold) if sold else None


def minute_open(bars: dict[int, tuple], t: int):
    m = t - (t % (60 * NS))
    return bars.get(m, (None,))[0]


def one(day: str, x: dict, mbp_o, mbp_c, bars_o, bars_c, q: int, lat_ms: int) -> dict:
    sym = x["symbol"]
    T = round(x["high"] + 0.01, 2)
    L = round(T + max(0.01, math.ceil(0.0005 * T * 100 - 1e-9) / 100), 2)
    R = 0.25 * x["atr14"]
    recs = mbp_o.get(sym, [])
    t_lo, t_hi = ns(day, 9, 35), ns(day, 9, 59, 57)
    t0 = next((r[0] for r in recs if r[1] == "T" and t_lo <= r[0] <= t_hi and r[2] >= T - 1e-9), None)
    row = {"symbol": sym, "T": T, "L": L, "R": R, "q": q, "triggered": t0 is not None, "price": T}
    if t0 is None:
        return row
    arrive = t0 + lat_ms * 1_000_000
    got, vwap, over = buy_walk(recs, arrive, arrive + 2 * NS, L, q)
    mo = minute_open(bars_o.get(sym, {}), t0)
    ref = max(mo, T) if mo is not None else T
    row.update(filled=got, fill_share=got / q, real_fill=got >= 0.5 * q, vwap=vwap, ref=ref, q_over_display=over)
    # 1-minute model trigger minute
    bm = sorted((ts, b) for ts, b in bars_o.get(sym, {}).items() if ts >= t_lo and ts < ns(day, 10, 0))
    m = next(((ts, b) for ts, b in bm if b[1] >= T - 1e-9), None)
    row["model_ref"] = max(m[1][0], T) if m else None
    if not got:
        return row
    row["s_entry"] = vwap - ref
    stop = vwap - R
    last_fill = arrive + 2 * NS
    t1 = next((r[0] for r in recs if r[1] == "T" and last_fill < r[0] <= t_hi and r[2] <= stop + 1e-9), None)
    if t1 is not None:
        sv = sell_walk(recs, t1 + lat_ms * 1_000_000, got)
        smo = minute_open(bars_o.get(sym, {}), t1)
        sref = min(stop, smo) if smo is not None else stop
        row["s_stop"] = sref - sv if sv is not None else None
    crec = mbp_c.get(sym, [])
    cv = sell_walk(crec, ns(day, 15, 55, 0.25), got) if crec else None
    cb = bars_c.get(sym, {}).get(ns(day, 15, 54))
    if cb is None and crec:
        i = state_index(crec, ns(day, 15, 55, 0.25))
        cref = (crec[i][4] + crec[i][5]) / 2 if i >= 0 else None
        row["close_ref_fallback_mid"] = True
    else:
        cref = cb[3] if cb else None
    row["s_close"] = (cref - cv) if (cv is not None and cref is not None) else None
    return row


def clustered_upper(vals: list[tuple[str, float]]) -> tuple[float, float, int]:
    from scipy.stats import t as tdist
    n = len(vals)
    mean = sum(v for _s, v in vals) / n
    g = defaultdict(float)
    for s, v in vals:
        g[s] += v - mean
    G = len(g)
    se = math.sqrt(G / (G - 1) * sum(x * x for x in g.values())) / n if G > 1 else float("inf")
    return mean, mean + tdist.ppf(0.90, G - 1) * se if G > 1 else float("inf"), G


def census() -> None:
    guard()
    if OUT.exists():
        raise SystemExit("refused: the census has already run once")
    names = json.loads(NAMES.read_text())
    rows = {"A": [], "B": [], "A_lat1s": []}
    for day, xs in names.items():
        if not xs:
            continue
        mbp_o = load_mbp(CRAW / f"{day}_mbp-1_open.csv.gz")
        mbp_c = load_mbp(CRAW / f"{day}_mbp-1_close.csv.gz")
        for d in (mbp_o, mbp_c):
            for v in d.values():
                v.sort(key=lambda r: r[0])
        bars_o = load_bars(CRAW / f"{day}_ohlcv-1m_open.csv.gz")
        bars_c = load_bars(CRAW / f"{day}_ohlcv-1m_close.csv.gz")
        for x in xs:
            qa = math.floor(400 / (0.25 * x["atr14"]))
            for k, q, lat in (("A", qa, 250), ("B", 100, 250), ("A_lat1s", qa, 1000)):
                r = one(day, x, mbp_o, mbp_c, bars_o, bars_c, max(q, 1), lat)
                r["session"] = day
                rows[k].append(r)

    def summarise(rr: list[dict]) -> dict:
        trig = [r for r in rr if r["triggered"]]
        sess_trig = len({r["session"] for r in trig})
        nonfill = (sum(r["q"] - r.get("filled", 0) for r in trig) / sum(r["q"] for r in trig)) if trig else None
        filled = [r for r in trig if r.get("real_fill") and r.get("s_entry") is not None]
        se_bps = [r["s_entry"] / r["ref"] * 1e4 for r in filled]
        s_bps = statistics.fmean(se_bps) if se_bps else None
        # model agreement
        agree = 0
        for r in trig:
            mf = r.get("model_ref") is not None and s_bps is not None and r["model_ref"] * (1 + s_bps / 1e4) <= r["L"] + 1e-9
            agree += (mf == bool(r.get("real_fill")))
        stops = [r["s_stop"] / r["R"] for r in filled if r.get("s_stop") is not None]
        closes = [r for r in filled if r.get("s_close") is not None]
        mean_close_R = statistics.fmean(r["s_close"] / r["R"] for r in closes) if closes else None
        mean_stop_R = statistics.fmean(stops) if len(stops) >= 20 else (
            statistics.fmean(r["s_entry"] / r["R"] for r in filled) if filled else None)
        rt = []
        if mean_close_R is not None and mean_stop_R is not None:
            extra = max(0.0, mean_stop_R - mean_close_R)
            rt = [(r["session"], r["s_entry"] / r["R"] + r["s_close"] / r["R"] + extra) for r in closes]
        mean_rt, up90, G = clustered_upper(rt) if len(rt) > 1 else (None, None, 0)

        def dist(v):
            v = sorted(v)
            return {"n": len(v), "mean": round(statistics.fmean(v), 4), "median": round(v[len(v) // 2], 4),
                    "p90": round(v[int(0.9 * (len(v) - 1))], 4)} if v else {"n": 0}
        tiers = defaultdict(list)
        for r in filled:
            p = r["ref"]
            tiers["5-20" if p < 20 else "20-50" if p < 50 else "50-100" if p < 100 else "100+"].append(r["s_entry"] / r["ref"] * 1e4)
        return {"name_days": len(rr), "triggered": len(trig), "sessions_with_trigger": sess_trig,
                "real_fills": len(filled), "nonfill_share": None if nonfill is None else round(nonfill, 4),
                "q_over_display_share": round(sum(bool(r.get("q_over_display")) for r in trig) / len(trig), 4) if trig else None,
                "model_agreement": round(agree / len(trig), 4) if trig else None,
                "s_entry_bps": dist(se_bps), "s_entry_R": dist([r["s_entry"] / r["R"] for r in filled]),
                "s_stop_R": dist(stops), "stop_events": len(stops),
                "s_stop_bps": dist([r["s_stop"] / (r["vwap"] - r["R"]) * 1e4 for r in filled if r.get("s_stop") is not None]),
                "s_close_R": dist([r["s_close"] / r["R"] for r in closes]),
                "s_close_bps": dist([r["s_close"] / r["vwap"] * 1e4 for r in closes]),
                "close_ref_fallback_mid": sum(bool(r.get("close_ref_fallback_mid")) for r in filled),
                "rt_R_mean": None if mean_rt is None else round(mean_rt, 4),
                "rt_R_upper90_clustered": None if up90 is None else round(up90, 4), "clusters": G,
                "s_entry_bps_by_price_tier": {k: dist(v) for k, v in sorted(tiers.items())}}

    res = {k: summarise(v) for k, v in rows.items()}
    a = res["A"]
    if a["triggered"] < 60 or a["sessions_with_trigger"] < 15:
        verdict = "INCONCLUSIVE"
    else:
        kills = []
        if a["rt_R_mean"] is None or a["rt_R_mean"] > 0.06 or a["rt_R_upper90_clustered"] > 0.10:
            kills.append("kill_1 round trip")
        if a["nonfill_share"] > 0.10:
            kills.append("kill_2 non-fill")
        if a["model_agreement"] < 0.80:
            kills.append("kill_3 model agreement")
        verdict = "KILL: " + ", ".join(kills) if kills else "PASS"
    out = {"trial": TRIAL, "plan_sha256": PLAN_SHA, "spec_sha256": SPEC_SHA, "verdict": verdict, "evaluated_at": "Q_A",
           "results": res, "spent_usd": round(spent(), 4), "script_sha256": sha(Path(__file__)),
           "names_file_sha256": sha(NAMES),
           "created_utc": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    if verdict == "PASS":
        out["backtest_costs_bps"] = {"S_entry": a["s_entry_bps"]["mean"],
                                     "S_stop": a["s_stop_bps"]["mean"] if a["stop_events"] >= 20 else a["s_entry_bps"]["mean"],
                                     "S_close": a["s_close_bps"]["mean"], "stress": "2x each"}
    DETAIL.write_text(json.dumps(rows, indent=1, default=str))
    OUT.write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    {"quote-bulk": quote_bulk, "buy-bulk": buy_bulk, "prepare": prepare, "buy-census": buy_census,
     "census": census}[sys.argv[1]]()
