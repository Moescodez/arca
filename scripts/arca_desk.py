#!/usr/bin/env python3
"""Arca 5-Agent Trading Desk v1.2: daily decision workflow for Sleeve A (docs/desk/ARCA_DESK_PLAYBOOK.md).

  arca_desk.py --mode swing --fetch [--chain FILE]                  evening swing run, live $0 data (v1.2: calls fetched)
  arca_desk.py --mode day --fetch [--tickers T ...] [--set T.f=v]   pre-market / after 09:36 ET run, live $0 data (v1.2)
               [--catalysts FILE]                                   catalyst grades (desk-catalyst subagent or owner;
                                                                    without it the baseline rules grade every name)
  arca_desk.py --template day|swing                 write a blank input file under data/desk/inputs/
  arca_desk.py --mode day   --inputs FILE           v1: run on a hand-filled input file
  arca_desk.py --mode swing [--inputs FILE]         v1: CYBORG top 10 + core leaders from a hand-filled file
  arca_desk.py --log-trade --mode day|swing ...     Agent 5: append a TAKEN / SKIPPED / CLOSED entry
  arca_desk.py --journal-summary                    process score and P&L, kept apart

--fetch writes only under data/desk/live_cache/<date>/ (src/desk/live_fetch.py). No order is placed, no trial is
registered, and no paid endpoint is called. v1.2: the 09:30-09:35 bar, RVOL and call quotes come from Yahoo Finance's
public JSON; every fetch also writes baseline catalyst grades and critic_<mode>.json (src/desk/baseline_agents.py),
which the desk subagents or the owner may overwrite. Owner values (--set, --chain, --catalysts) always win.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.desk import five_agent as A  # noqa: E402

FETCH_CONFIG = ROOT / "configs/arca_desk_fetch_v1_1.json"
DAY_REQUIRED = ("prev_close", "open", "atr14", "or5_high", "or5_close", "vol_5m", "avg_vol_5m_14d")
NEWS_SHOWN = json.loads(FETCH_CONFIG.read_text())["sources"]["news"]["max_headlines"]   # headlines per name in candidates_<mode>.json
TEMPLATES = {
    "day": {
        "date": "YYYY-MM-DD",
        "account": {"equity": 25000, "open_notional": 0},
        "market": {"SPY": {"prev_close": 0, "open": 0, "last": 0, "atr14": 0},
                   "QQQ": {"prev_close": 0, "open": 0, "last": 0, "atr14": 0},
                   "macro": [{"name": "CPI", "time_et": "08:30", "released": True, "blocking": False}]},
        "stocks": [{"ticker": "XYZ", "catalyst": {"type": "earnings_beat_raise", "confirmed_source": True, "fresh": True,
                                                  "large_surprise": False, "already_priced": False, "headline": ""},
                    "prev_close": 0, "open": 0, "atr14": 0, "or5_high": 0, "or5_close": 0, "vol_5m": 0,
                    "avg_vol_5m_14d": 0, "resistance_levels": []}],
        "_catalyst_types": sorted(A.CATALYST_BASE)},
    "swing": {
        "date": "YYYY-MM-DD",
        "account": {"equity": 25000},
        "spy_closes": [],
        "tickers": {"NVDA": {"bars": [{"h": 0, "l": 0, "c": 0}], "next_earnings": "YYYY-MM-DD", "revisions": "up|flat|down", "catalysts": "",
                             "hv20": None, "chain": [{"expiry": "YYYY-MM-DD", "strike": 0, "right": "C", "bid": 0, "ask": 0,
                                                      "delta": 0.70, "iv": None, "open_interest": 0,
                                                      "quote_time": "YYYY-MM-DDTHH:MM-05:00"}]}},
        "_note": "bars oldest -> newest, at least 201 daily {h, l, c} from your own broker export; spy_closes at least 64; chain quotes are "
                 "your own reads; iv and hv20 as decimals (0.45 = 45%)"},
}


def save(mode: str, day: str, out: dict, where: Path | None = None) -> Path:
    d = where or (ROOT / A.load(A.CONFIG)["reports"])
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{mode}_{day}.json"
    p.write_text(json.dumps(out, indent=1, default=str))
    return p


def run_day(inp: dict, cfg: dict) -> dict:
    c = cfg["day"]
    acct = float(inp["account"]["equity"])
    notional = float(inp["account"].get("open_notional", 0))
    graded, cands = [], []
    for s in inp.get("stocks", []):
        row = {"ticker": s["ticker"]}
        cat = s.get("catalyst")
        cat_skip = None
        if cat is not None:
            try:
                g = row["agent1"] = A.grade_catalyst(cat)
            except ValueError as exc:
                row["status"] = f"NEEDS_CATALYST_GRADE: {exc}"
                graded.append(row)
                continue
            row["agent1"] = {**g, "headline": cat.get("headline"), "author": cat.get("author") or "owner or desk-catalyst",
                             "confirmed_source": cat.get("confirmed_source"), "fresh": cat.get("fresh", True)}
            if g["bearish_type"] or not A.grade_at_least(g["grade"], c["min_catalyst_grade"]):
                cat_skip = "SKIP: catalyst " + ("bearish (long-only)" if g["bearish_type"] else f"{g['grade']} below {c['min_catalyst_grade']}")
        missing = [k for k in DAY_REQUIRED if s.get(k) is None]
        if missing and cat_skip:
            row["status"] = cat_skip
        elif missing:
            row["status"] = "NEEDS_INPUT: " + ", ".join(missing) + " (enter with --set TICKER.field=value after 09:36)"
            ref = s.get("last") or s.get("prev_close")
            if s.get("atr14") and ref:
                row["agent3_preview"] = {**A.size_day(float(ref), float(s["atr14"]), c, acct, open_notional=notional),
                                         "label": f"PREVIEW at {ref} (last quote): the real entry is the 09:30-09:35 high + 0.01"}
        else:
            row["agent2"] = A.day_stock_checks(s, c)   # v1.2: measured even when the catalyst skips the row (shown, never traded)
            if cat_skip:
                row["status"] = cat_skip
            elif not row["agent2"]["pass"]:
                row["status"] = "SKIP: " + "; ".join(row["agent2"]["fails"])
            elif cat is None:
                row["status"] = "NEEDS_CATALYST_GRADE: technical checks pass"
            else:
                row["status"] = "CANDIDATE"
                cands.append((row, s))
        graded.append(row)
    gate = A.market_gate(inp.get("market", {}), c, len(cands))
    for row, s in cands:
        if gate["verdict"] != "TRADE_DAY":
            row["status"] = f"SKIP: {gate['verdict']}"
            continue
        row["agent3"] = A.size_day(row["agent2"]["entry"], s["atr14"], c, acct, open_notional=notional)
        concerns = row["agent2"]["flags"] + (["IML cushion capped the size"] if row["agent3"]["size_capped_by_iml"] else [])
        if row["agent1"]["grade"] in ("B", "B-"):
            concerns.append(f"catalyst only {row['agent1']['grade']}: second-tier news fades")
        row["agent4"] = A.red_team(concerns, A.DAY_GENERIC)
    return {"mode": "day", "date": inp["date"], "as_of_et": inp.get("as_of_et"), "gate": gate, "stocks": graded}


def run_swing(inp: dict, cfg: dict, wl: dict, journal: Path, fb: dict | None = None) -> dict:
    c = cfg["swing"]
    fb = fb or A.load(FETCH_CONFIG)["share_fallback"]
    today = date.fromisoformat(inp["date"])
    acct = float(inp.get("account", {}).get("equity", cfg["account_size_usd"]))
    cy = A.latest_cyborg()
    cy_rows = {r["ticker"]: r for r in (cy or {}).get("watchlist", [])}
    universe = list(dict.fromkeys(list(cy_rows) + wl["core_leaders"]))
    given = inp.get("tickers", {})
    fees = A.load(A.RISK_CONFIG)["fees"]
    held = A.open_swings(A.journal_read(journal))
    out = []
    for t in universe:
        x = given.get(t, {})
        row = {"ticker": t, "source": ("CYBORG top 10" if t in cy_rows else "") + (" + core" if t in wl["core_leaders"] else "")}
        nxt = x.get("next_earnings") or (cy_rows.get(t, {}).get("earnings") or {}).get("expected_next")
        a2 = A.trend_filter(x.get("bars", []), inp.get("spy_closes") or None, c)
        a3 = a3s = None
        if a2["status"] == "PASS":
            v = a2["values"]
            a3s = A.size_shares_swing(v["close"], v["sma50"], v["atr14"], c, fb, acct)
            if x.get("chain"):
                a3 = A.pick_contract(x["chain"], today, c, x.get("hv20"), fees, acct, v["close"])
        if a3 and a3.get("contract"):
            exit_by = min(today + timedelta(days=c["max_hold_sessions"] * 7 // 5),
                          date.fromisoformat(a3["contract"]["expiry"]) - timedelta(days=c["time_exit_dte"]))
        else:
            exit_by = today + timedelta(days=c["max_hold_sessions"] * 7 // 5)
        a1 = {"earnings": A.earnings_flag(nxt, exit_by, today), "revisions": x.get("revisions", "not entered"),
              "catalysts": x.get("catalysts", ""), "earnings_sources": x.get("next_earnings_sources")}
        ov = A.sector_overlap(t, held, wl.get("sectors", {}), c["max_same_sector"])
        concerns = [f"trend check failed: {k}" for k, v in a2.get("checks", {}).items() if not v]
        if a1["earnings"]["status"] == "BLOCK":
            concerns.insert(0, a1["earnings"]["reason"])
        if ov["breach"]:
            concerns.insert(0, f"sector overlap: {ov['sector']} already held in {ov['open_in_sector']}")
        if len(held) >= c["max_open_swings"]:
            concerns.insert(0, f"{len(held)} swings open: at the {c['max_open_swings']}-position limit")
        if a3 and a3["status"] == "REJECTED_OVER_BUDGET":
            concerns.append(f"one contract risks ${a3['r_per_contract_usd']:.0f}, above the ${a3['budget_usd']:.0f} sleeve budget")
        if t in cy_rows and cy and not cy.get("warmup_complete"):
            concerns.append(f"CYBORG list is {cy.get('ranking_mode')} (warm-up), not the full rule")
        blocked = a1["earnings"]["status"] == "BLOCK" or ov["breach"] or len(held) >= c["max_open_swings"]
        opt = a3["status"] if a3 else "NEEDS_QUOTES"
        if a2["status"] == "NEEDS_INPUT":
            status = "NEEDS_INPUT: " + a2["reason"]
        elif a2["status"] == "FAIL" or blocked:
            status = "SKIP"
        elif a3 and a3["status"] == "SIZED":
            status = "SETUP"
        elif a3s and a3s["status"] == "SIZED":
            status = f"SETUP_SHARES (option leg {opt})"
        else:
            status = f"SKIP: option leg {opt}; shares {a3s['status'] if a3s else 'n/a'}"
        row.update(status=status, agent1=a1, agent2=a2, agent3=a3, agent3_shares=a3s,
                   agent4={"bear_case": A.red_team(concerns, A.SWING_GENERIC), "sector": ov})
        out.append(row)
    return {"mode": "swing", "date": inp["date"], "cyborg_file": (cy or {}).get("_file"),
            "cyborg_label": (cy or {}).get("evidence_label"), "open_swings": [h["ticker"] for h in held], "tickers": out}


def show(res: dict) -> None:
    print(f"# Arca Desk v1.2 — {res['mode']} — {res['date']}  (DISCRETIONARY_PROCESS_UNTESTED; no orders placed)")
    if res["mode"] == "day":
        g = res["gate"]
        print(f"\n**Agent 2 gate: {g['verdict']}**  tone {g['tone']}" + "".join(f"\n- {r}" for r in g["reasons"]))
        for s in res["stocks"]:
            grade = (s.get("agent1") or {}).get("grade", "ungraded")
            print(f"\n## {s['ticker']}  grade {grade}  → {s['status']}")
            if "agent2" in s:
                z = s["agent2"]
                print(f"- Agent 2: gap {z['gap_atr']} ATR, RVOL {z['rvol_5m']}, entry {z['entry']}, room {z['room_to_level_atr']} ATR")
            if "agent3_preview" in s:
                z = s["agent3_preview"]
                print(f"- Agent 3 preview: {z['shares']} sh, stop {z['stop_distance']} ({z['stop_bps']} bps), risk ${z['position_risk_usd']}")
            if "agent3" in s:
                z = s["agent3"]
                print(f"- Agent 3: {z['shares']} sh, entry {s['agent2']['entry']}, stop {z['stop_price']} ({z['stop_bps']} bps), "
                      f"risk ${z['position_risk_usd']}, IML cushion {z['iml_cushion_pct']}%" + (" (capped)" if z["size_capped_by_iml"] else ""))
                print("- Agent 4 (reasons to skip):" + "".join(f"\n  - {b}" for b in s["agent4"]))
    else:
        print(f"\nCYBORG input: {res['cyborg_file']} ({res['cyborg_label']}); open swings: {res['open_swings'] or 'none'}")
        for t in res["tickers"]:
            print(f"\n## {t['ticker']} [{t['source'].strip(' +')}] → {t['status']}")
            if t["status"] == "SKIP" or t["status"].startswith("NEEDS_INPUT"):
                fails = [k for k, v in t["agent2"].get("checks", {}).items() if not v]
                e = t["agent1"]["earnings"]
                print(f"- failed: {', '.join(fails) or 'none'}; earnings {e['status']}" + (f" ({e['reason']})" if e["status"] == "BLOCK" else ""))
                continue
            e = t["agent1"]["earnings"]
            print(f"- Agent 1: earnings {e['status']} {e.get('reason', e.get('next_earnings', ''))}")
            v = t["agent2"].get("values", {})
            print(f"- Agent 2: close {v.get('close')}, SMA50 {v.get('sma50')}, SMA200 {v.get('sma200')}, RS vs SPY {v.get('rs_vs_spy_pct')}%, "
                  f"pullback {v.get('pullback_atr')} ATR / {v.get('pullback_pct')}%, ATR5/ATR14 {v.get('atr5_to_atr14')}")
            if t["agent3"] and t["agent3"].get("contract"):
                k = t["agent3"]
                print(f"- Agent 3 option: {k['contracts']} x {k['contract']['expiry']} {k['contract']['strike']}C @ask {k['contract']['ask']} "
                      f"(Δ {k['contract']['delta']}, {k['contract']['dte']} DTE), R/contract ${k['r_per_contract_usd']:.2f}; "
                      f"{k['stop_rule']}; {k['time_exit']}")
            z = t.get("agent3_shares")
            if z and z["status"] == "SIZED":
                print(f"- Agent 3 shares: {z['shares']} sh (~${z['notional_usd']:.0f}), stop {z['stop_price']} ({z['stop_basis']}), "
                      f"risk ${z['position_risk_usd']:.0f} of ${z['budget_usd']:.0f}" + (" (notional cap)" if z["capped_by_notional"] else ""))
            print("- Agent 4:" + "".join(f"\n  - {b}" for b in t["agent4"]["bear_case"]))
    if res.get("fetch"):
        f = res["fetch"]
        print(f"\nFetch: {f['requests']['by_source']}; cache {f['cache_dir']}")
        for e in f["requests"]["errors"]:
            print(f"- source error: {e}")
        print("Missing after every source:" + ("".join(f"\n- {g}" for g in f["gaps"]) or " none"))
        print("Source caveats:" + "".join(f"\n- {g}" for g in f.get("caveats", [])))
    print("\nAgent 5: log every TAKEN and SKIPPED setup with --log-trade.")


def grade_day(fx, inp: dict, ev: dict, now: datetime, owner: dict | None) -> None:
    """v1.2 Agent 1 baseline: every day name without an owner/subagent grade (--catalysts) gets the deterministic one."""
    from src.desk import baseline_agents as B
    from src.desk import live_fetch as L
    names = L.company_names(fx, [s["ticker"] for s in inp["stocks"]])
    filings = (ev.get("filings") or {}).get("filings") or []
    bcfg = fx.cfg["baseline_agents"]
    for s in inp["stocks"]:
        t = s["ticker"]
        if (owner or {}).get(t):
            continue
        gap = ((s["open"] - s["prev_close"]) / s["atr14"]) if (s.get("open") and s.get("prev_close") and s.get("atr14")) else s.get("indicative_gap_atr")
        s["catalyst"] = B.baseline_catalyst(t, news=(ev.get("news") or {}).get(t), filings=filings, earnings=fx.recent_earnings(t),
                                            now=now, day=fx.day, mode="day", names=names.get(t, []), gap_atr=gap, cfg=bcfg)


def grade_swing(fx, res: dict, ev: dict, now: datetime) -> None:
    """v1.2: the baseline catalyst line for each passing swing name (context for Agent 1; earnings stay the hard block)."""
    from src.desk import baseline_agents as B
    from src.desk import live_fetch as L
    keep = set(passing(res))
    names = L.company_names(fx, sorted(keep))
    filings = (ev.get("filings") or {}).get("filings") or []
    days = fx.cfg["sources"]["news"]["swing_lookback_days"]
    for t in res["tickers"]:
        if t["ticker"] not in keep:
            continue
        cat = B.baseline_catalyst(t["ticker"], news=(ev.get("news") or {}).get(t["ticker"]), filings=filings, earnings=None, now=now,
                                  day=fx.day, mode="swing", names=names.get(t["ticker"], []), gap_atr=None,
                                  cfg=fx.cfg["baseline_agents"], swing_days=days)
        g = A.grade_catalyst(cat)
        t["agent1"]["catalyst_grade"] = {**g, "headline": cat["headline"], "author": cat["author"], "evidence": cat["evidence"]}
        if not t["agent1"].get("catalysts"):
            t["agent1"]["catalysts"] = B.catalyst_line(cat)


def write_baseline_critic(fx, res: dict, cfg: dict) -> str:
    """critic_<mode>.json for every row. A critic written by a subagent or the owner is moved aside first, never lost."""
    from src.desk import baseline_agents as B
    rel = f"critic_{res['mode']}.json"
    old = fx.read(rel)
    if isinstance(old, dict) and old.get("_author") != B.AUTHOR:
        fx.write(f"critic_{res['mode']}.prev.json", old)
    p = fx.write(rel, B.baseline_critic(res, cfg))
    return str(p.relative_to(ROOT)) if p.is_relative_to(ROOT) else str(p)


def passing(res: dict) -> list[str]:
    if res["mode"] == "swing":
        return [t["ticker"] for t in res["tickers"] if t["status"].startswith("SETUP")]
    return [s["ticker"] for s in res["stocks"] if not s["status"].startswith("SKIP")]


def candidates_file(res: dict, ev: dict) -> dict:
    """The one file the desk subagents read: passing candidates with their deterministic checks and evidence."""
    keep = set(passing(res))
    rows = res["tickers"] if res["mode"] == "swing" else res["stocks"]
    filings = (ev.get("filings") or {}).get("filings") or []
    out = []
    for r in rows:
        if r["ticker"] not in keep:
            continue
        x = {k: r.get(k) for k in ("ticker", "status", "agent1", "agent3", "agent3_shares", "agent3_preview", "agent4") if r.get(k) is not None}
        if r.get("agent2"):
            x["agent2"] = {k: r["agent2"].get(k) for k in ("status", "checks", "values", "gap_atr", "rvol_5m", "entry", "fails", "flags")
                           if r["agent2"].get(k) is not None}
        x["news"] = ((ev.get("news") or {}).get(r["ticker"]) or [])[:NEWS_SHOWN]
        x["filings_8k"] = [f for f in filings if f.get("ticker") == r["ticker"]]
        out.append(x)
    return {"mode": res["mode"], "date": res["date"], "gate": res.get("gate"), "evidence_label": "DISCRETIONARY_PROCESS_UNTESTED",
            "storage": "DESK_LIVE_ONLY", "candidates": out, "catalyst_types": sorted(A.CATALYST_BASE),
            "note": "Subagents read this file only. Headlines are context, not signals."}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--mode", choices=["day", "swing"])
    p.add_argument("--inputs", type=Path)
    p.add_argument("--fetch", action="store_true", help="v1.1: build today's inputs from live $0 sources")
    p.add_argument("--tickers", nargs="+", help="day mode with --fetch (default: watchlist core leaders)")
    p.add_argument("--chain", type=Path, help="swing: owner's call quotes {TICKER: [quote, ...]}")
    p.add_argument("--catalysts", type=Path, help="day: catalyst grades {TICKER: {type, confirmed_source, fresh, ...}}")
    p.add_argument("--set", action="append", default=[], metavar="TICKER.field=value", help="day: enter a field by hand")
    p.add_argument("--refresh", action="store_true", help="refetch bars already cached today")
    p.add_argument("--template", choices=["day", "swing"])
    p.add_argument("--log-trade", action="store_true")
    p.add_argument("--journal-summary", action="store_true")
    p.add_argument("--journal", type=Path)
    p.add_argument("--out", type=Path, help="report folder (default: the config's reports folder; with --fetch the live cache)")
    p.add_argument("--ticker")
    p.add_argument("--decision", choices=sorted(A.DECISIONS))
    p.add_argument("--rules", choices=["followed", "broken"])
    p.add_argument("--broken", action="append", default=[])
    p.add_argument("--bear", action="append", default=[])
    p.add_argument("--setup", default="")
    p.add_argument("--grade", default="")
    p.add_argument("--book", choices=["PAPER", "LIVE"], default="PAPER")
    p.add_argument("--pnl", type=float)
    p.add_argument("--r", type=float)
    p.add_argument("--note", default="")
    a = p.parse_args(argv)
    cfg = A.load(A.CONFIG)
    journal = a.journal or (ROOT / cfg["journal"])
    if a.template:
        d = ROOT / "data/desk/inputs"
        d.mkdir(parents=True, exist_ok=True)
        f = d / f"{a.template}_template.json"
        f.write_text(json.dumps(TEMPLATES[a.template], indent=1))
        print(f)
        return 0
    if a.journal_summary:
        print(json.dumps(A.journal_summary(A.journal_read(journal)), indent=1))
        return 0
    if a.log_trade:
        if not (a.mode and a.ticker and a.decision and a.rules):
            p.error("--log-trade needs --mode, --ticker, --decision and --rules")
        row = A.journal_log(journal, mode=a.mode, ticker=a.ticker, decision=a.decision, rules_followed=a.rules == "followed",
                            broken_rules=a.broken, bear_case=a.bear, setup=a.setup, grade=a.grade, book=a.book,
                            pnl_usd=a.pnl, r_multiple=a.r, note=a.note)
        print(json.dumps({"logged": row["seq"], "sha256": row["sha256"][:12], "journal": str(journal)}))
        return 0
    if not a.mode:
        p.error("give --mode day|swing, --template, --log-trade or --journal-summary")
    if a.fetch and a.inputs:
        p.error("--fetch builds today's inputs; do not combine it with --inputs")
    if a.mode == "day" and not (a.inputs or a.fetch):
        p.error("--mode day needs --fetch or --inputs (start from --template day)")
    cats = json.loads(a.catalysts.read_text()) if a.catalysts else None
    fx = None
    if a.fetch:
        from src.desk import live_fetch as L   # lazy: all network code lives there, never in this script
        now = datetime.now(timezone.utc)
        fx = L.LiveFetcher(now.astimezone(L.ET).date(), refresh=a.refresh, now=now)
        acct, wl = float(cfg["account_size_usd"]), A.load(A.WATCHLIST)
        if a.mode == "swing":
            universe, cy_rows = L.swing_universe(A.latest_cyborg(), wl)
            chain = json.loads(a.chain.read_text()) if a.chain else None
            inp = L.build_swing_inputs(fx, universe, cy_rows, acct, chain)
            L.add_swing_live_legs(fx, inp, cfg["swing"])        # v1.2: calls + revisions for trend-passing names only
        else:
            tickers = [t.upper() for t in (a.tickers or wl["core_leaders"])]
            inp = L.build_day_inputs(fx, tickers, now, acct, cats)
            day_ev = L.candidate_evidence(fx, tickers, "day")     # v1.2: every day name is graded, so fetch evidence for all
            grade_day(fx, inp, day_ev, now, cats)
        fx.write(f"{a.mode}_inputs.json", inp)
    else:
        inp = json.loads(a.inputs.read_text()) if a.inputs else {"date": datetime.now(timezone.utc).date().isoformat()}
        if cats and a.mode == "day":
            for s in inp.get("stocks", []):
                s["catalyst"] = cats.get(s["ticker"].upper(), s.get("catalyst"))
    if a.set:
        if a.mode != "day":
            p.error("--set applies to day mode")
        from src.desk import live_fetch as L
        L.apply_overrides(inp, a.set)
        if fx:
            fx.write(f"{a.mode}_inputs.json", inp)
    res = run_day(inp, cfg) if a.mode == "day" else run_swing(inp, cfg, A.load(A.WATCHLIST), journal)
    res["config_sha256"] = A._sha(cfg)
    if fx:
        ev = day_ev if a.mode == "day" else L.candidate_evidence(fx, passing(res), a.mode)
        if a.mode == "swing":
            grade_swing(fx, res, ev, now)
        res["fetch"] = {"cache_dir": str(fx.dir.relative_to(ROOT)) if fx.dir.is_relative_to(ROOT) else str(fx.dir),
                        "inputs": f"{a.mode}_inputs.json", "manual_fields_set": a.set, "requests": L.request_summary(fx.log),
                        "gaps": L.missing_fields(a.mode, inp), "caveats": L.CAVEATS, "fetch_config_sha256": A._sha(fx.cfg)}
        cand = fx.write(f"candidates_{a.mode}.json", candidates_file(res, ev))
        res["fetch"]["candidates_file"] = str(cand.relative_to(ROOT)) if cand.is_relative_to(ROOT) else str(cand)
        res["fetch"]["critic_file"] = write_baseline_critic(fx, res, cfg)
    show(res)
    print(f"\nsaved {save(a.mode, res['date'], res, a.out or (fx.dir if fx else None))}")
    if fx:
        what = "passing" if a.mode == "swing" else "not skipped (graded or awaiting input)"
        print(f"candidates for the subagents: {res['fetch']['candidates_file']} ({len(passing(res))} {what})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
