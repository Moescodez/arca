"""SIP-ORB5-SLIPCENSUS-v2: staged purchase, feed check, candidate count and census on a merged XNAS.ITCH + XNYS.PILLAR book.

    .venv/bin/python scripts/research/sip_orb5_slipcensus_v2_run.py quote        # condition + free re-quote of A, B, C estimate
    .venv/bin/python scripts/research/sip_orb5_slipcensus_v2_run.py stage1       # buy B + December A (both venues)
    .venv/bin/python scripts/research/sip_orb5_slipcensus_v2_run.py feedcheck    # gate (b'); stops on failure
    .venv/bin/python scripts/research/sip_orb5_slipcensus_v2_run.py stage2       # buy the rest of A
    .venv/bin/python scripts/research/sip_orb5_slipcensus_v2_run.py prepare      # session checks, candidate count, census names
    .venv/bin/python scripts/research/sip_orb5_slipcensus_v2_run.py buy-census   # re-quote C, ABORTED_BUDGET or buy
    .venv/bin/python scripts/research/sip_orb5_slipcensus_v2_run.py census       # the measurement, once

Frozen plan: docs/research/sip_orb5_long_v1/SLIPPAGE_CENSUS_PLAN_v2.md (sha 18fe1720...), which pins the v1 r2 plan and spec.
The v2 registration must exist. Hard cumulative cap $12 in v2's own ledger. Aggregates only are printed; per-name detail
stays under data/ (gitignored). No 2026 data is read.
"""
from __future__ import annotations

import bisect
import gzip
import hashlib
import json
import math
import statistics
import sys
from collections import defaultdict
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts/research"))

import requests  # noqa: E402

import sip_orb5_slipcensus_run as V1  # noqa: E402  (helpers only: calendar, time, daily rules, api, csv reader)
from c1_hist_databento import BASE, key  # noqa: E402
from src.data_acquisition.protected import _BARE, assert_permitted, assert_permitted_each  # noqa: E402
from src.research.experiment_registry import read_registry  # noqa: E402

DOC = ROOT / "docs/research/sip_orb5_long_v1"
PLAN_SHA = "18fe172063032ac0302fecd3e687fbddde594d18d5c236f47b38e7014eada8a5"
PINNED = {"SLIPPAGE_CENSUS_PLAN_v1_r2.md": V1.PLAN_SHA, "DRAFT_SPEC_v1_r2.md": V1.SPEC_SHA}
TRIAL = "SIP-ORB5-SLIPCENSUS-v2"
DS = ("XNYS.PILLAR", "XNAS.ITCH")           # merge tie order: PILLAR = 0, ITCH = 1
VENUE_OF = {"XNYS": "XNYS.PILLAR", "XNAS": "XNAS.ITCH"}
DATA = ROOT / "data/research/sip_orb5_long_v1/v2"
SPEND = DATA / "spend_ledger.json"
NAMES = DATA / "census_names.json"
DETAIL = DATA / "census_detail.json"
REP = ROOT / "reports/research/sip_orb5_long_v1/census_v2"
CAP = 12.0
DEC = [s for s in V1.sessions() if s <= "2024-12-30"]
GATE_DROP = {"2024-12-20", "2024-12-24"}
NS = V1.NS
LOOK = V1.LOOK
CENSUS = V1.CENSUS
HALF = V1.HALF
C_EST = 4.87 + 0.0028                      # FEED2_QUOTE stand-in census data + status quote


# ---------- guards, budget, purchase ----------
def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def guard() -> None:
    if sha(DOC / "SLIPPAGE_CENSUS_PLAN_v2.md") != PLAN_SHA or any(sha(DOC / n) != h for n, h in PINNED.items()):
        raise SystemExit("refused: a frozen or pinned text changed")
    regs = [r for r in read_registry() if r.get("event_type") == "experiment_registration" and r.get("strategy_id") == TRIAL]
    if len(regs) != 1 or regs[0].get("spec_sha256") != PLAN_SHA:
        raise SystemExit("refused: the v2 registration is missing or has another plan hash")
    for s in ("SPY", "QQQ", "IWM"):
        assert_permitted(s, V1.FIRST, V1.LAST)


def spent() -> float:
    return sum(e["quoted_usd"] for e in json.loads(SPEND.read_text())) if SPEND.exists() else 0.0


def buy(params: dict, path: Path, label: str, map_symbols: bool) -> None:
    if path.exists():
        return
    q = V1.cost(params)
    if spent() + q > CAP + 1e-9:
        raise SystemExit(f"refused: {label} would take v2 spend to ${spent() + q:.4f}, over the ${CAP} cap")
    r = V1.api("timeseries.get_range", {**params, "encoding": "csv", "pretty_px": "true", "pretty_ts": "false",
                                        "map_symbols": "true" if map_symbols else "false", "compression": "none"}, stream=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".part")
    with gzip.open(tmp, "wb") as f:
        for chunk in r.iter_content(1 << 20):
            f.write(chunk)
    tmp.rename(path)
    led = json.loads(SPEND.read_text()) if SPEND.exists() else []
    led.append({"label": label, "quoted_usd": q, "file": str(path.relative_to(ROOT)), "sha256": sha(path),
                "at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
    SPEND.write_text(json.dumps(led, indent=1))


def symbology(ds: str, day: str) -> dict[int, str]:
    p = DATA / "symbology" / ds / f"{day}.json.gz"
    if not p.exists():
        nxt = date.fromordinal(date.fromisoformat(day).toordinal() + 1).isoformat()
        res = V1.api("symbology.resolve", {"dataset": ds, "symbols": "ALL_SYMBOLS", "stype_in": "raw_symbol",
                                           "stype_out": "instrument_id", "start_date": day, "end_date": nxt}).json()
        if res.get("status") not in (0, 1):
            raise SystemExit(f"symbology {ds} {day}: {res.get('message')}")
        p.parent.mkdir(parents=True, exist_ok=True)
        with gzip.open(p, "wt") as f:
            json.dump(res["result"], f)
    out = {}
    for sym, spans in json.load(gzip.open(p, "rt")).items():
        for sp in spans:
            if sp["d0"] <= day < sp["d1"]:
                out[int(sp["s"])] = sym
    return out


def a_params(ds: str, day: str) -> dict:
    return {**V1.first5_params(day), "dataset": ds}


def b_params(ds: str) -> dict:
    return {**V1.VALID_PARAMS, "dataset": ds}


def a_path(ds: str, day: str) -> Path:
    return DATA / "first5" / ds / f"{day}.csv.gz"


def b_path(ds: str) -> Path:
    return DATA / f"daily_{ds}.csv.gz"


def condition() -> dict[str, list[str]]:
    out = {}
    for ds in DS:
        r = requests.get(f"{BASE}/metadata.get_dataset_condition", auth=(key(), ""), timeout=120,
                         params={"dataset": ds, "start_date": V1.FIRST.isoformat(), "end_date": V1.LAST.isoformat()})
        if r.status_code != 200:
            raise SystemExit(f"condition {ds}: HTTP {r.status_code}")
        ss = set(V1.sessions())
        out[ds] = sorted(x["date"] for x in r.json() if x["date"] in ss and x.get("condition") != "available")
    return out


def excluded_sessions() -> set[str]:
    p = REP / "QUOTE.json"
    return set(json.loads(p.read_text())["not_available_sessions"]) if p.exists() else set()


# ---------- stage: quote / stage1 / stage2 ----------
def quote() -> None:
    guard()
    cond = condition()
    bad = sorted(set(cond[DS[0]]) | set(cond[DS[1]]))
    a = {ds: sum(V1.cost(a_params(ds, s)) for s in V1.sessions() if s not in bad) for ds in DS}
    b = {ds: V1.cost(b_params(ds)) for ds in DS}
    tot = sum(a.values()) + sum(b.values()) + C_EST
    out = {"trial": TRIAL, "condition_not_available": cond, "not_available_sessions": bad,
           "A_usd": {k: round(v, 4) for k, v in a.items()}, "B_usd": {k: round(v, 4) for k, v in b.items()},
           "C_estimate_usd": C_EST, "total_estimate_usd": round(tot, 4), "cap_usd": CAP, "spent_usd": round(spent(), 4),
           "quoted_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    REP.mkdir(parents=True, exist_ok=True)
    (REP / "QUOTE.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))
    if tot > CAP:
        raise SystemExit("ABORT: A + B + C estimate exceed the $12 cap")


def stage1() -> None:
    guard()
    bad = excluded_sessions()
    for ds in DS:
        buy(b_params(ds), b_path(ds), f"B {ds}", map_symbols=False)
        for s in DEC:
            if s not in bad:
                buy(a_params(ds, s), a_path(ds, s), f"A {ds} {s}", map_symbols=False)
                symbology(ds, s)
    print("stage 1 bought; v2 spend $", round(spent(), 4))


def stage2() -> None:
    guard()
    fc = json.loads((REP / "FEEDCHECK.json").read_text())
    if not fc["pass"]:
        raise SystemExit("refused: the feed check failed; nothing more is bought")
    bad = excluded_sessions()
    for ds in DS:
        for s in V1.sessions():
            if s not in bad:
                buy(a_params(ds, s), a_path(ds, s), f"A {ds} {s}", map_symbols=False)
                symbology(ds, s)
    print("stage 2 bought; v2 spend $", round(spent(), 4))


# ---------- Massive reference: listing venue ----------
def listing_lists() -> dict[str, dict[str, str]]:
    man = json.loads((V1.SNAP / "MANIFEST.json").read_text())["sha256"]
    out = {}
    for d in sorted(x for x in (V1.SNAP / "raw/reference_tickers").iterdir() if x.is_dir() and x.name <= V1.LAST.isoformat()):
        m = {}
        for page in sorted(d.glob("page_*.json.gz")):
            if man.get(str(page.relative_to(ROOT))) != sha(page):
                raise SystemExit("refused: a reference page does not match the manifest")
            for r in json.load(gzip.open(page)).get("results") or []:
                if r.get("type") == "CS" and r.get("ticker"):
                    m[r["ticker"]] = r.get("primary_exchange")
        out[d.name] = m
    return out


def listing_on(lists: dict, day: str) -> dict[str, str]:
    return lists[max(k for k in lists if k <= day)]


# ---------- first-5-minute bars per venue ----------
def load_first5(ds: str, day: str) -> dict[str, list[tuple]]:
    """symbol -> sorted [(ts_event, open, high, low, close, volume)] for the venue."""
    ids = symbology(ds, day)
    rows = defaultdict(list)
    for r in V1.read_csv_gz(a_path(ds, day)):
        sym = ids.get(int(r["instrument_id"]))
        if sym is not None:
            rows[sym].append((int(r["ts_event"]), float(r["open"]), float(r["high"]), float(r["low"]),
                              float(r["close"]), float(r["volume"])))
    for v in rows.values():
        v.sort()
    return rows


def range_values(day: str, sym: str, venue: str, f5: dict) -> dict | None:
    """Plan v2 §3: OR_open/OR_close from the listing venue (09:30 bar required), OR_high max over venues, vol5 summed."""
    lv = f5[venue].get(sym)
    t930 = V1.ns(day, 9, 30)
    if not lv or lv[0][0] != t930:
        return None
    other = f5[[d for d in DS if d != venue][0]].get(sym, [])
    return {"open": lv[0][1], "close": lv[-1][4], "high": max(x[2] for x in lv + other),
            "vol": sum(x[5] for x in lv) + sum(x[5] for x in other)}


# ---------- stage: feed check ----------
def feedcheck() -> None:
    guard()
    if (REP / "FEEDCHECK.json").exists():
        raise SystemExit("refused: the feed check has already run")
    dly = V1.load_daily()
    lists = listing_lists()
    vol = {ds: defaultdict(dict) for ds in DS}
    for ds in DS:
        maps = {d: symbology(ds, d) for d in DEC}
        for r in V1.read_csv_gz(b_path(ds)):
            d = datetime.fromtimestamp(int(r["ts_event"]) / NS, tz=timezone.utc).date().isoformat()
            sym = maps[d].get(int(r["instrument_id"])) if d in maps else None
            if sym is not None:
                vol[ds][sym][d] = float(r["volume"])
    sm, sl = defaultdict(dict), defaultdict(dict)
    opengap = []
    for d in DEC:
        i = dly["idx"][d]
        lst = listing_on(lists, d)
        f5 = {ds: load_first5(ds, d) for ds in DS}
        for sym, ex in lst.items():
            if ex not in VENUE_OF or not _BARE.fullmatch(sym):
                continue
            b = dly["bars"].get(sym, {}).get(i)
            if not b or b[3] <= 5 or b[4] < 1_000_000:
                continue
            vi, vp = vol["XNAS.ITCH"][sym].get(d, 0.0), vol["XNYS.PILLAR"][sym].get(d, 0.0)
            if vi + vp <= 0:
                continue
            sm[sym][d] = (vi + vp) / b[4]
            sl[sym][d] = vol[VENUE_OF[ex]][sym].get(d, 0.0) / b[4]
            lv = f5[VENUE_OF[ex]].get(sym)
            if lv and lv[0][0] == V1.ns(d, 9, 30) and b[0] > 0:
                opengap.append(abs(lv[0][1] - b[0]) / b[0] * 1e4)

    def pcv(x):
        m = statistics.fmean(x)
        return statistics.pstdev(x) / m if m > 0 else None

    def rcv(x):
        med = statistics.median(x)
        return 1.4826 * statistics.median(abs(v - med) for v in x) / med if med > 0 else None

    gate = [d for d in DEC if d not in GATE_DROP]
    g = [pcv([v[d] for d in gate if d in v]) for v in sm.values() if sum(d in v for d in gate) >= 9]
    g = [x for x in g if x is not None]
    allv = [rcv(list(v.values())) for v in sm.values() if len(v) >= 10]
    lcv = [pcv([v[d] for d in gate if d in v]) for v in sl.values() if sum(d in v for d in gate) >= 9]
    og = sorted(opengap)
    out = {"trial": TRIAL, "stage": "feed check (gate b')", "gate_sessions": gate, "stocks": len(g),
           "median_cv_merged_share": round(statistics.median(g), 4), "threshold": 0.25,
           "pass": statistics.median(g) <= 0.25,
           "report_only": {
               "robust_cv_merged_all15": round(statistics.median([x for x in allv if x is not None]), 4),
               "cv_listing_share_gate13": round(statistics.median([x for x in lcv if x is not None]), 4),
               "median_merged_share": round(statistics.median(statistics.fmean(v.values()) for v in sm.values()), 4),
               "median_listing_share": round(statistics.median(statistics.fmean(v.values()) for v in sl.values()), 4),
               "open_gap_bps": {"n": len(og), "median": round(og[len(og) // 2], 2), "p90": round(og[int(0.9 * (len(og) - 1))], 2)}},
           "disclosures": ["ohlcv-1d is dated by UTC day and Massive by ET day; some after-hours volume lands on another date",
                           "a pass shows the share is stable, not that it is complete",
                           "a venue with no daily bar for a stock-day counts as 0 volume; stock-days with no volume on either venue are left out"],
           "spent_usd": round(spent(), 4), "created_utc": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    if not out["pass"]:
        out["verdict"] = "INCONCLUSIVE_DATA"
    (REP / "FEEDCHECK.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))


# ---------- stage: prepare ----------
def prepare() -> None:
    guard()
    if not json.loads((REP / "FEEDCHECK.json").read_text())["pass"]:
        raise SystemExit("refused: the feed check failed")
    if (REP / "PREPARE.json").exists():
        raise SystemExit("refused: prepare has already run")
    bad = excluded_sessions()
    ss = [s for s in V1.sessions() if s not in bad]
    dly = V1.load_daily()
    lists = listing_lists()
    tot = {ds: {} for ds in DS}
    vol5 = defaultdict(dict)
    unmatched = 0
    for s in ss:
        f5 = {ds: load_first5(ds, s) for ds in DS}
        for ds in DS:
            tot[ds][s] = sum(x[5] for v in f5[ds].values() for x in v)
        syms = set(f5[DS[0]]) | set(f5[DS[1]])
        unmatched += len(set(f5[DS[0]]) ^ set(f5[DS[1]]))
        for sym in syms:
            vol5[sym][s] = sum(x[5] for x in f5[DS[0]].get(sym, [])) + sum(x[5] for x in f5[DS[1]].get(sym, []))
    feed_ok, priors = {}, []
    for s in ss:
        prev = priors[-LOOK:]
        feed_ok[s] = len(prev) < 5 or all(tot[ds][s] >= 0.5 * statistics.median(tot[ds][p] for p in prev) for ds in DS)
        priors.append(s)
    valid = [s for s in ss if feed_ok[s]]
    excl = defaultdict(int)

    def candidates(t: str) -> list[tuple[float, str, dict]]:
        prior = [s for s in valid if s < t][-LOOK:]
        if len(prior) < LOOK:
            return []
        f5 = {ds: load_first5(ds, t) for ds in DS}
        lst = listing_on(lists, t)
        out_c = []
        for sym, ex in lst.items():
            if not _BARE.fullmatch(sym):
                continue
            if ex not in VENUE_OF:
                excl["listing_not_xnys_xnas"] += 1
                continue
            if sym not in f5[DS[0]] and sym not in f5[DS[1]]:
                continue
            rv = range_values(t, sym, VENUE_OF[ex], f5)
            if rv is None:
                excl["no_listing_venue_0930_bar"] += 1
                continue
            if not (rv["close"] > 5 and rv["close"] > rv["open"]):
                continue
            hist = [vol5[sym].get(p, 0.0) for p in prior]
            if min(hist) <= 0:
                continue
            r = rv["vol"] / statistics.fmean(hist)
            if r < 1.0:
                continue
            d = V1.daily_ok(dly, t, sym)
            if d is None:
                continue
            out_c.append((r, sym, {**rv, "atr14": d[0], "venue": VENUE_OF[ex]}))
        out_c.sort(key=lambda z: (-z[0], z[1]))
        return out_c

    w2 = [s for s in ss if s.startswith("2025") and s not in CENSUS and s not in HALF and feed_ok[s]]
    counts = [len(candidates(s)) for s in w2]
    names = {}
    for s in CENSUS:
        if s not in feed_ok or not feed_ok[s]:
            continue
        top = candidates(s)[:10]
        if top:
            assert_permitted_each([t for _r, t, _x in top], date.fromisoformat(s), date.fromisoformat(s))
        names[s] = [{"symbol": t, "rvol": r, **x} for r, t, x in top]
    DATA.mkdir(parents=True, exist_ok=True)
    NAMES.write_text(json.dumps(names, indent=1))
    c = sorted(counts)
    out = {"trial": TRIAL, "stage": "prepare", "sessions_not_available": sorted(bad),
           "session_feed_check_failures": sorted(s for s in ss if not feed_ok[s]),
           "w2_eval_sessions": len(w2),
           "candidates_per_session": {"median": statistics.median(c), "p10": c[int(0.1 * (len(c) - 1))],
                                      "p90": c[int(0.9 * (len(c) - 1))], "min": c[0], "max": c[-1],
                                      "sessions_below_6": sum(x < 6 for x in c)},
           "spec_kill_line_2": "KILL" if statistics.median(c) < 6 else "not triggered",
           "exclusion_counts_stock_days": dict(excl), "venue_symbol_mismatch_count": unmatched,
           "census_sessions_kept": len(names), "census_name_days": sum(len(v) for v in names.values()),
           "names_file_sha256": sha(NAMES), "spent_usd": round(spent(), 4),
           "created_utc": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    (REP / "PREPARE.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))


# ---------- stage: buy-census ----------
def c_jobs() -> list[tuple]:
    names = json.loads(NAMES.read_text())
    return [(d, [x["symbol"] for x in v], ds, sch, w) for d, v in names.items() if v for ds in DS
            for sch in ("mbp-1", "ohlcv-1m", "status") for w in V1.WINDOWS]


def c_path(d, ds, sch, w) -> Path:
    return DATA / "census_raw" / f"{d}_{ds}_{sch}_{w[0]}.csv.gz"


def buy_census() -> None:
    guard()
    if not (REP / "PREPARE.json").exists():
        raise SystemExit("refused: run prepare first")
    jobs = c_jobs()
    q = sum(V1.cost({**V1.census_params(d, s, sch, w), "dataset": ds}) for d, s, ds, sch, w in jobs if not c_path(d, ds, sch, w).exists())
    rem = CAP - spent()
    info = {"census_requests": len(jobs), "requote_usd": round(q, 4), "spent_usd": round(spent(), 4), "remaining_usd": round(rem, 4)}
    print(json.dumps(info))
    if q > rem:
        (REP / "ABORTED_BUDGET.json").write_text(json.dumps({**info, "verdict": "ABORTED_BUDGET"}, indent=1))
        raise SystemExit("ABORTED_BUDGET: census data does not fit in the remaining cap; nothing bought")
    for d, s, ds, sch, w in jobs:
        buy({**V1.census_params(d, s, sch, w), "dataset": ds}, c_path(d, ds, sch, w), f"C {d} {ds} {sch} {w[0]}", map_symbols=True)
    print("census data bought; v2 spend $", round(spent(), 4))


# ---------- merged book ----------
class Book:
    """Merged ITCH + PILLAR top of book for one symbol and one window (plan v2 §5)."""

    def __init__(self, recs: list[tuple], halts: list[tuple[int, int]]):
        # recs: (ts_recv, venue_idx, file_idx, action, price, size, bid, ask, bsz, asz)
        recs.sort(key=lambda r: (r[0], r[1], r[2]))
        self.t = [r[0] for r in recs]
        self.trades = [(r[0], r[4], r[5]) for r in recs if r[3] == "T" and r[5] >= 100]
        st = [None, None]                         # per venue (bid, ask, bsz, asz, ts) or None
        self.states = []
        for r in recs:
            bid, ask, bsz, asz = r[6], r[7], r[8], r[9]
            bid = bid if (not math.isnan(bid) and not math.isnan(bsz) and bsz > 0) else None
            ask = ask if (not math.isnan(ask) and not math.isnan(asz) and asz > 0) else None
            if bid is not None and ask is not None and bid > ask:      # venue crossed against itself: absent
                st[r[1]] = None
            else:
                st[r[1]] = (bid, bsz if bid is not None else 0.0, ask, asz if ask is not None else 0.0, r[0])
            self.states.append((st[0], st[1], self._halted(r[0], halts)))

    @staticmethod
    def _halted(t: int, halts: list[tuple[int, int]]) -> bool:
        return any(a <= t < b for a, b in halts)

    def idx(self, t: int) -> int:
        return bisect.bisect_right(self.t, t) - 1

    @staticmethod
    def merged(s, resolve: bool = False):
        """(usable, crossed, asks[(px, venue, size)], bids[(px, venue, size)])."""
        v0, v1, halted = s
        asks = [(v[2], k, v[3]) for k, v in ((0, v0), (1, v1)) if v and v[2] is not None]
        bids = [(v[0], k, v[1]) for k, v in ((0, v0), (1, v1)) if v and v[0] is not None]
        crossed = bool(asks and bids and max(b[0] for b in bids) > min(a[0] for a in asks))
        if crossed and resolve:
            ba, bb = min(asks), max(bids)
            tsa, tsb = (v0, v1)[ba[1]][4], (v0, v1)[bb[1]][4]
            if tsa < tsb:
                asks = [a for a in asks if a[1] != ba[1]]
            else:
                bids = [b for b in bids if b[1] != bb[1]]
            crossed = bool(asks and bids and max(b[0] for b in bids) > min(a[0] for a in asks))
        return (not halted and not crossed), crossed, sorted(asks), sorted(bids, reverse=True)

    def buy(self, arrive: int, until: int, limit: float, q: int, resolve: bool, xtime: list):
        i = max(self.idx(arrive), 0)
        got, cost, used, over, last_fill = 0, 0.0, defaultdict(float), None, None
        while i < len(self.t) and got < q:
            t_i = max(self.t[i], arrive)
            if t_i > until:
                break
            usable, crossed, asks, _b = self.merged(self.states[i], resolve)
            nxt = min(self.t[i + 1] if i + 1 < len(self.t) else until, until)
            xtime[0] += max(nxt - t_i, 0)
            xtime[1] += max(nxt - t_i, 0) if crossed else 0
            if usable and asks:
                if over is None:
                    over = q > sum(a[2] for a in asks if a[0] == asks[0][0])
                for px, v, sz in asks:
                    if px > limit + 1e-9 or got >= q:
                        break
                    take = min(max(sz - used[(v, px)], 0), q - got)
                    if take > 0:
                        used[(v, px)] += take
                        got += take
                        cost += take * px
                        last_fill = t_i
            i += 1
        return got, (cost / got if got else None), over, last_fill

    def sell(self, arrive: int, q: int, resolve: bool, xtime: list):
        i = max(self.idx(arrive), 0)
        sold, val, used, last_bid = 0, 0.0, defaultdict(float), None
        while i < len(self.t) and sold < q:
            t_i = max(self.t[i], arrive)
            usable, crossed, _a, bids = self.merged(self.states[i], resolve)
            nxt = self.t[i + 1] if i + 1 < len(self.t) else t_i
            xtime[0] += max(nxt - t_i, 0)
            xtime[1] += max(nxt - t_i, 0) if crossed else 0
            if usable and bids:
                last_bid = bids[0][0]
                for px, v, sz in bids:
                    if sold >= q:
                        break
                    take = min(max(sz - used[(v, px)], 0), q - sold)
                    if take > 0:
                        used[(v, px)] += take
                        sold += take
                        val += take * px
            i += 1
        if sold < q and last_bid is not None:
            val += (q - sold) * last_bid
            sold = q
        return (val / sold) if sold else None

    def mid(self, t: int):
        i = self.idx(t)
        while i >= 0:
            usable, _c, asks, bids = self.merged(self.states[i])
            if usable and asks and bids:
                return (asks[0][0] + bids[0][0]) / 2
            i -= 1
        return None


def load_census_window(day: str, w: str, syms: list[str]):
    """Per symbol: Book, per-venue 1-minute bars {venue_ds: {minute_ts: (o, h, l, c)}}; plus ts_recv-ts_event deltas."""
    recs, bars, halts, delta = defaultdict(list), defaultdict(lambda: defaultdict(dict)), defaultdict(list), {d: [] for d in DS}
    for vi, ds in enumerate(DS):
        last_ts = None
        for fi, r in enumerate(V1.read_csv_gz(DATA / "census_raw" / f"{day}_{ds}_mbp-1_{w}.csv.gz")):
            ts = int(r["ts_recv"])
            if last_ts is not None and ts < last_ts:
                raise SystemExit(f"refused: ts_recv not monotonic in {ds} {day} {w}")
            last_ts = ts
            delta[ds].append(ts - int(r["ts_event"]))

            def f(x):
                return float(x) if x not in ("", None) else float("nan")
            recs[r["symbol"]].append((ts, vi, fi, r["action"], f(r["price"]), f(r["size"]), f(r["bid_px_00"]),
                                      f(r["ask_px_00"]), f(r["bid_sz_00"]), f(r["ask_sz_00"])))
        for r in V1.read_csv_gz(DATA / "census_raw" / f"{day}_{ds}_ohlcv-1m_{w}.csv.gz"):
            bars[r["symbol"]][ds][int(r["ts_event"])] = (float(r["open"]), float(r["high"]), float(r["low"]), float(r["close"]))
        st = defaultdict(list)
        for r in V1.read_csv_gz(DATA / "census_raw" / f"{day}_{ds}_status_{w}.csv.gz"):
            st[r["symbol"]].append((int(r["ts_recv"]), r.get("is_trading", "")))
        for sym, ev in st.items():
            ev.sort()
            start = None
            for ts, it in ev:
                if it == "N" and start is None:
                    start = ts
                elif it == "Y" and start is not None:
                    halts[sym].append((start, ts))
                    start = None
            if start is not None:
                halts[sym].append((start, 10 ** 20))
    books = {s: Book(recs.get(s, []), halts.get(s, [])) for s in syms}
    return books, bars, delta


def venue_open(bars: dict, listing: str, m: int):
    other = [d for d in DS if d != listing][0]
    for ds in (listing, other):
        b = bars.get(ds, {}).get(m)
        if b:
            return b[0]
    return None


def one(day: str, x: dict, bk_o: Book, bk_c: Book, bars_o: dict, bars_c: dict, q: int, lat_ms: int, resolve: bool, xtime: list) -> dict:
    T = round(x["high"] + 0.01, 2)
    L = round(T + max(0.01, math.ceil(0.0005 * T * 100 - 1e-9) / 100), 2)
    R = 0.25 * x["atr14"]
    lv = x["venue"]
    t_lo, t_hi = V1.ns(day, 9, 35), V1.ns(day, 9, 59, 57)
    t0 = next((t for t, p, _s in bk_o.trades if t_lo <= t <= t_hi and p >= T - 1e-9), None)
    row = {"symbol": x["symbol"], "T": T, "L": L, "R": R, "q": q, "triggered": t0 is not None, "session": day}
    # 1-minute model on merged highs
    minutes = sorted(set(m for ds in DS for m in bars_o.get(ds, {})))
    mm = next((m for m in minutes if t_lo <= m < V1.ns(day, 10, 0)
               and max(bars_o[ds][m][1] for ds in DS if m in bars_o.get(ds, {})) >= T - 1e-9), None)
    mo = venue_open(bars_o, lv, mm) if mm is not None else None
    row["model_ref"] = max(T, mo) if mo is not None else None
    if t0 is None:
        return row
    arrive = t0 + lat_ms * 1_000_000
    got, vwap, over, last_fill = bk_o.buy(arrive, arrive + 2 * NS, L, q, resolve, xtime)
    m0 = t0 - t0 % (60 * NS)
    o0 = venue_open(bars_o, lv, m0)
    ref = max(T, o0) if o0 is not None else T
    row.update(filled=got, fill_share=got / q, real_fill=got >= 0.5 * q, vwap=vwap, ref=ref, q_over_display=over,
               ref_fallback=o0 is None)
    if not got:
        return row
    row["s_entry"] = vwap - ref
    stop = vwap - R
    t1 = next((t for t, p, _s in bk_o.trades if last_fill < t <= t_hi and p <= stop + 1e-9), None)
    if t1 is not None:
        sv = bk_o.sell(t1 + lat_ms * 1_000_000, got, resolve, xtime)
        m1 = t1 - t1 % (60 * NS)
        o1 = venue_open(bars_o, lv, m1)
        sref = min(stop, o1) if o1 is not None else stop
        row["s_stop"] = sref - sv if sv is not None else None
        row["stop_px"] = stop
    tc = V1.ns(day, 15, 55, 0.25)
    cv = bk_c.sell(tc, got, resolve, xtime) if bk_c.t else None
    m54 = V1.ns(day, 15, 54)
    other = [d for d in DS if d != lv][0]
    cb = bars_c.get(lv, {}).get(m54) or bars_c.get(other, {}).get(m54)
    if cb:
        cref, fb = cb[3], ("listing" if bars_c.get(lv, {}).get(m54) else "other_venue")
    else:
        cref, fb = (bk_c.mid(tc) if bk_c.t else None), "merged_mid"
    row["close_ref_source"] = fb
    row["s_close"] = (cref - cv) if (cv is not None and cref is not None) else None
    return row


def census() -> None:
    guard()
    if (REP / "CENSUS_RESULT.json").exists():
        raise SystemExit("refused: the census has already run once")
    names = json.loads(NAMES.read_text())
    rows = {"A": [], "B": [], "A_lat1s": [], "A_resolve": []}
    xt = {k: [0, 0] for k in rows}
    deltas = {d: [] for d in DS}
    for day, xs in names.items():
        if not xs:
            continue
        syms = [x["symbol"] for x in xs]
        bo, bars_o, d1 = load_census_window(day, "open", syms)
        bc, bars_c, d2 = load_census_window(day, "close", syms)
        for d in DS:
            deltas[d] += d1[d][::50] + d2[d][::50]
        for x in xs:
            s = x["symbol"]
            qa = max(math.floor(400 / (0.25 * x["atr14"])), 1)
            for k, q, lat, res in (("A", qa, 250, False), ("B", 100, 250, False), ("A_lat1s", qa, 1000, False),
                                   ("A_resolve", qa, 250, True)):
                rows[k].append(one(day, x, bo[s], bc[s], bars_o.get(s, {}), bars_c.get(s, {}), q, lat, res, xt[k]))

    def summarise(rr: list[dict], x: list) -> dict:
        trig = [r for r in rr if r["triggered"]]
        nonfill = (sum(r["q"] - r.get("filled", 0) for r in trig) / sum(r["q"] for r in trig)) if trig else None
        filled = [r for r in trig if r.get("real_fill") and r.get("s_entry") is not None]
        se_bps = [r["s_entry"] / r["ref"] * 1e4 for r in filled]
        s_bps = statistics.fmean(se_bps) if se_bps else None
        agree = sum(((r.get("model_ref") is not None and s_bps is not None and
                      r["model_ref"] * (1 + s_bps / 1e4) <= r["L"] + 1e-9) == bool(r.get("real_fill"))) for r in trig)
        stops = [r["s_stop"] / r["R"] for r in filled if r.get("s_stop") is not None]
        closes = [r for r in filled if r.get("s_close") is not None]
        mc = statistics.fmean(r["s_close"] / r["R"] for r in closes) if closes else None
        ms = statistics.fmean(stops) if len(stops) >= 20 else (statistics.fmean(r["s_entry"] / r["R"] for r in filled) if filled else None)
        rt = [(r["session"], r["s_entry"] / r["R"] + r["s_close"] / r["R"] + max(0.0, ms - mc)) for r in closes] if (mc is not None and ms is not None) else []
        mean_rt, up90, G = V1.clustered_upper(rt) if len(rt) > 1 else (None, None, 0)

        def dist(v):
            v = sorted(v)
            return {"n": len(v), "mean": round(statistics.fmean(v), 4), "median": round(v[len(v) // 2], 4),
                    "p90": round(v[int(0.9 * (len(v) - 1))], 4)} if v else {"n": 0}
        tiers = defaultdict(list)
        for r in filled:
            p = r["ref"]
            tiers["5-20" if p < 20 else "20-50" if p < 50 else "50-100" if p < 100 else "100+"].append(r["s_entry"] / p * 1e4)
        return {"name_days": len(rr), "triggered": len(trig), "sessions_with_trigger": len({r["session"] for r in trig}),
                "real_fills": len(filled), "nonfill_share": None if nonfill is None else round(nonfill, 4),
                "q_over_display_share": round(sum(bool(r.get("q_over_display")) for r in trig) / len(trig), 4) if trig else None,
                "model_agreement": round(agree / len(trig), 4) if trig else None,
                "crossed_time_share": round(x[1] / x[0], 5) if x[0] else None,
                "s_entry_bps": dist(se_bps), "s_entry_R": dist([r["s_entry"] / r["R"] for r in filled]),
                "stop_events": len(stops), "s_stop_R": dist(stops),
                "s_stop_bps": dist([r["s_stop"] / r["stop_px"] * 1e4 for r in filled if r.get("s_stop") is not None]),
                "s_close_R": dist([r["s_close"] / r["R"] for r in closes]),
                "s_close_bps": dist([r["s_close"] / r["vwap"] * 1e4 for r in closes]),
                "ref_fallbacks": sum(bool(r.get("ref_fallback")) for r in trig),
                "close_ref_sources": {k: sum(r.get("close_ref_source") == k for r in filled) for k in ("listing", "other_venue", "merged_mid")},
                "rt_R_mean": None if mean_rt is None else round(mean_rt, 4),
                "rt_R_upper90_clustered": None if up90 is None else round(up90, 4), "clusters": G,
                "s_entry_bps_by_price_tier": {k: dist(v) for k, v in sorted(tiers.items())}}

    res = {k: summarise(v, xt[k]) for k, v in rows.items()}
    a = res["A"]
    if a["crossed_time_share"] is not None and a["crossed_time_share"] > 0.02:
        verdict = "INCONCLUSIVE_DATA (crossed states > 2% of fill-window time)"
    elif a["triggered"] < 60 or a["sessions_with_trigger"] < 15:
        verdict = "INCONCLUSIVE"
    else:
        kills = []
        if a["rt_R_mean"] is None or a["rt_R_mean"] > 0.06 or a["rt_R_upper90_clustered"] > 0.10:
            kills.append("kill_1 round trip")
        if a["nonfill_share"] > 0.10:
            kills.append("kill_2 non-fill")
        if a["model_agreement"] < 0.80:
            kills.append("kill_3 model agreement")
        verdict = ("KILL: " + ", ".join(kills)) if kills else "PASS"

    def pct(v, p):
        v = sorted(v)
        return v[int(p * (len(v) - 1))] / 1e6 if v else None
    out = {"trial": TRIAL, "plan_sha256": PLAN_SHA, "verdict": verdict, "evaluated_at": "Q_A, 250 ms",
           "results": res, "ts_recv_minus_ts_event_ms": {d: {"p50": pct(deltas[d], 0.5), "p99": pct(deltas[d], 0.99)} for d in DS},
           "spent_usd": round(spent(), 4), "script_sha256": sha(Path(__file__)), "names_file_sha256": sha(NAMES),
           "created_utc": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    if verdict == "PASS":
        out["backtest_costs_bps"] = {"S_entry": a["s_entry_bps"]["mean"],
                                     "S_stop": a["s_stop_bps"]["mean"] if a["stop_events"] >= 20 else a["s_entry_bps"]["mean"],
                                     "S_close": a["s_close_bps"]["mean"], "stress": "2x each"}
    DETAIL.write_text(json.dumps(rows, indent=1, default=str))
    (REP / "CENSUS_RESULT.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    {"quote": quote, "stage1": stage1, "feedcheck": feedcheck, "stage2": stage2, "prepare": prepare,
     "buy-census": buy_census, "census": census}[sys.argv[1]]()
