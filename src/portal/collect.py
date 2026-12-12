"""Arca Command Portal: read-only collectors. Every figure comes from a saved repo file at request time; nothing is cached,
estimated or invented. A missing source is reported as missing (None / an empty list), never as zero.

Boundaries (configs/arca_portal_v1.json):
- reads only; no network library is imported, nothing is written, no trial is registered, no paid API is called;
- every file this module opens goes through _guard(), which refuses .env, data/historical, the Massive and CYBORG bar
  stores, logs/, reports/futures/prospective and the desk cache's raw bars and input files;
- no raw bars and no absolute price levels from protected windows are returned: desk and CYBORG rows are reduced to
  statuses, ratios (ATR, %, bps), sizes and dollar risk. src/data_acquisition/protected.py is imported read-only to list
  window metadata, never modified.
"""
from __future__ import annotations

import fnmatch
import hashlib
import importlib.util
import json
import re
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "configs/arca_portal_v1.json"
ET = ZoneInfo("America/New_York")
LIVE_CACHE = "data/desk/live_cache"
RESULT_FILE = re.compile(r"^(swing|day)_(\d{4}-\d{2}-\d{2})\.json$")
ROW_REF = re.compile(r"\brows?\s+(\d{4})(?:\s*[–-]\s*(\d{4}))?")
VERSION = "2.1.0"


class Refused(PermissionError):
    """A read aimed at a path the portal may never open."""


def load_config(path: Path = CONFIG) -> Dict[str, Any]:
    return json.loads(Path(path).read_text())


def _guard(path: Path, root: Path, cfg: Dict[str, Any]) -> Path:
    p = Path(path).resolve()
    try:
        rel = p.relative_to(root.resolve()).as_posix()
    except ValueError:
        raise Refused(f"refused: {p} is outside the repository") from None
    for pre in cfg["deny_read_prefixes"]:
        if rel == pre or rel.startswith(pre + "/") or (pre == ".env" and rel.startswith(".env")):
            raise Refused(f"refused: {rel} is never read by the portal")
    for pat in cfg["deny_read_patterns"]:
        if fnmatch.fnmatch(rel, pat):
            raise Refused(f"refused: {rel} is never read by the portal")
    return p


class Reader:
    """All portal file access, guarded."""

    def __init__(self, root: Path = ROOT, cfg: Optional[Dict[str, Any]] = None):
        self.root, self.cfg = Path(root), cfg or load_config()

    def path(self, rel: str) -> Path:
        return _guard(self.root / rel, self.root, self.cfg)

    def exists(self, rel: str) -> bool:
        return self.path(rel).exists()

    def text(self, rel: str) -> Optional[str]:
        p = self.path(rel)
        return p.read_text(errors="replace") if p.exists() else None

    def json(self, rel: str) -> Any:
        t = self.text(rel)
        return json.loads(t) if t is not None else None


def now_et() -> datetime:
    return datetime.now(timezone.utc).astimezone(ET)


def _arca_today():
    spec = importlib.util.spec_from_file_location("arca_today", ROOT / "scripts/arca_today.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------- registry
def _hash(value: Any) -> str:
    """Same as src.research.experiment_registry._hash (pinned by a test); copied so the portal does not import the
    research stack just to verify the chain."""
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def registry(rd: Reader) -> Dict[str, Any]:
    """Full verification: the previous-checksum links AND each event's own checksum (experiment_registry.read_registry)."""
    path = rd.path("data/research/experiment_registry.jsonl")
    if not path.exists():
        return {"rows": 0, "chain": "MISSING", "last_name": None, "last_event": None, "last_at": None, "_rows": []}
    rows, prev, status = [], "0" * 64, "VERIFIED"
    for n, line in enumerate((x for x in path.read_text().splitlines() if x.strip()), start=1):
        r = json.loads(line)
        if r.get("previous_checksum") != prev:
            status = f"BROKEN: link at row {n}"
        elif _hash({k: v for k, v in r.items() if k != "event_checksum"}) != r.get("event_checksum"):
            status = f"BROKEN: checksum at row {n}"
        if status != "VERIFIED":
            break
        rows.append(r)
        prev = r["event_checksum"]
    last = rows[-1] if rows else {}
    return {"rows": len(rows), "chain": status, "last_name": last.get("name") or last.get("strategy_id"),
            "last_event": (last.get("event_id") or "")[:12], "last_at": str(last.get("recorded_at", ""))[:19],
            "_rows": rows}


def _row_index(rows: List[Dict[str, Any]]) -> Dict[int, Dict[str, Any]]:
    return {i + 1: {"row": i + 1, "name": r.get("name") or r.get("strategy_id"), "event_type": r.get("event_type"),
                    "event_id": (r.get("event_id") or "")[:12], "recorded_at": str(r.get("recorded_at", ""))[:10]}
            for i, r in enumerate(rows)}


# ---------------------------------------------------------------- spend
def _dig(obj: Any, keys: List[str]) -> Any:
    for k in keys:
        obj = obj.get(k) if isinstance(obj, dict) else None
    return obj


def _acquisition_rows(rows: List[Dict[str, Any]], prefixes: List[str]) -> List[int]:
    """Registry rows of the dataset acquisitions a quote paid for (registration plus one receipt per delivered file)."""
    return [i + 1 for i, r in enumerate(rows) if str(r.get("event_type", "")).startswith("dataset_acquisition")
            and any((r.get("name") or "").startswith(p) for p in prefixes)]


def spend(rd: Reader, rows: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Three source kinds. ledger: a spend_ledger.json list, summed. receipt: one purchase field in a result file.
    quote: a free get_cost quote for a whole package, counted only when the registry holds delivery receipts for it
    (dataset_acquisition_receipt rows); without them it is reported as QUOTE_ONLY and left out of the total."""
    out, total = [], 0.0
    listed = set()
    for s in rd.cfg["spend_sources"]:
        listed.add(s["path"])
        d = rd.json(s["path"])
        row = {"study": s["study"], "kind": s["kind"], "path": s["path"], "registry_rows": s.get("registry_rows") or [],
               "match": s["match"], "present": d is not None, "basis": s.get("basis"), "counted": False}
        if d is None:
            row.update(spent_usd=None, cap_usd=s.get("cap_usd"), entries=None, status="MISSING")
        elif s["kind"] == "ledger":
            spent = round(sum(float(e.get("quoted_usd") or 0) for e in d), 6)
            row.update(spent_usd=spent, cap_usd=s["cap_usd"], entries=len(d), last_at=max((e.get("at") or "" for e in d), default=None),
                       status="UNDER_CAP" if spent <= s["cap_usd"] else "OVER_CAP", counted=True)
        elif s["kind"] == "quote":
            spent, cap = _dig(d, s["field"]), _dig(d, s["cap_field"]) if s.get("cap_field") else None
            acq = _acquisition_rows(rows or [], s.get("acquisition_prefixes") or [])
            receipts = [n for n in acq if (rows or [])[n - 1].get("event_type") == "dataset_acquisition_receipt"]
            delivered = bool(receipts)
            row.update(spent_usd=round(spent, 6) if isinstance(spent, (int, float)) else None, cap_usd=cap, entries=len(receipts),
                       registry_rows=acq, last_at=str(d.get("queried_at") or "")[:19] or None, counted=delivered,
                       status=("DELIVERED" if delivered else "QUOTE_ONLY"))
        else:
            spent, cap = _dig(d, s["field"]), _dig(d, s["cap_field"])
            row.update(spent_usd=spent, cap_usd=cap, entries=_dig(d, s.get("entries_field") or []),
                       status="UNDER_CAP" if (spent is not None and cap is not None and spent <= cap) else "UNKNOWN",
                       counted=spent is not None)
        if row["counted"] and isinstance(row["spent_usd"], (int, float)):
            total += row["spent_usd"]
        out.append(row)
    unmapped = sorted(p.relative_to(rd.root).as_posix() for p in (rd.root / "data/research").rglob("spend_ledger.json")
                      if p.relative_to(rd.root).as_posix() not in listed) if (rd.root / "data/research").exists() else []
    return {"total_usd": round(total, 6), "sources": out, "unmapped_ledgers": unmapped, "note": rd.cfg["spend_note"]}


# ---------------------------------------------------------------- desk
def _latest_desk_files(rd: Reader) -> Dict[str, Optional[str]]:
    base = rd.root / LIVE_CACHE
    found: Dict[str, str] = {}
    if base.exists():
        for d in sorted((p for p in base.iterdir() if p.is_dir()), reverse=True):
            for f in d.iterdir():
                m = RESULT_FILE.match(f.name)
                if m and m.group(1) not in found:
                    found[m.group(1)] = f.relative_to(rd.root).as_posix()
            if len(found) == 2:
                break
    return {"swing": found.get("swing"), "day": found.get("day")}


def _kind(status: str) -> str:
    s = status.upper()
    if s.startswith(("SETUP", "CANDIDATE", "TRADE_DAY")):
        return "pass"
    if s.startswith(("NEEDS", "PENDING")):
        return "pending"
    return "fail"


def _r(x: Any, n: int = 2) -> Any:
    return round(x, n) if isinstance(x, (int, float)) else x


def _fmt(x: Any, d: int = 2, suffix: str = "") -> str:
    return f"{x:+.{d}f}{suffix}" if isinstance(x, (int, float)) else "n/a"


def swing_pills(checks: Dict[str, Any], earnings: Dict[str, Any], m: Dict[str, Any], sw: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The owner's seven swing gates, in order, each with the measured value behind it (ratios only). Close > SMA200 is
    implied by Close > SMA50 and SMA50 > SMA200, so it is not a separate pill; the drawer still lists every check."""
    band, cmax = sw.get("pullback_atr_band") or [None, None], sw.get("contraction_atr_ratio_max")
    pb, at = m.get("pullback_atr"), m.get("atr5_to_atr14")
    es = (earnings or {}).get("status")
    spec = [
        ("sma50_over_sma200", "SMA50>200", f"SMA50 vs SMA200 {_fmt(m.get('sma50_vs_sma200_pct'), 1, '%')}"),
        ("sma60_over_sma200", "SMA60>200", "SMA60 above SMA200"),
        ("close_above_sma50", "Close>50", f"close vs SMA50 {_fmt(m.get('close_vs_sma50_pct'), 1, '%')}"),
        ("rs_vs_spy_positive", "RS>SPY", f"63-session return vs SPY {_fmt(m.get('rs_vs_spy_pct'), 1, '%')}"),
        ("pullback_in_atr_band", "Pullback", (f"{pb:.2f} ATR / {m.get('pullback_pct'):.2f}% off the 20-day high (band {band[0]}–{band[1]} ATR, "
                                              f"at most {sw.get('pullback_pct_max')}%)") if isinstance(pb, (int, float)) and isinstance(m.get("pullback_pct"), (int, float)) else "pullback n/a"),
        ("range_contracting", "Contract", f"ATR5/ATR14 {at:.3f} (max {cmax})" if isinstance(at, (int, float)) else "ATR5/ATR14 n/a"),
    ]
    pills = [{"key": k, "label": lab, "ok": checks.get(k), "tip": tip} for k, lab, tip in spec]
    pills.append({"key": "earnings", "label": "Earnings", "ok": None if es is None else es == "OK",
                  "tip": (earnings or {}).get("reason") or (f"earnings check {es}" if es else "earnings not checked")})
    return pills


def _swing_row(t: Dict[str, Any], critic: Dict[str, Any], sw: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    a2 = t.get("agent2") or {}
    v = a2.get("values") or {}
    close = v.get("close")
    a3, sh = t.get("agent3") or {}, t.get("agent3_shares") or {}
    shares = None
    if sh:
        stop_pct = (sh["stop_distance"] / close * 100) if (close and sh.get("stop_distance")) else None
        shares = {"status": sh.get("status"), "shares": sh.get("shares"), "risk_usd": sh.get("position_risk_usd"),
                  "budget_usd": sh.get("budget_usd"), "notional_usd": sh.get("notional_usd"), "stop_pct": _r(stop_pct),
                  "stop_basis": sh.get("stop_basis"), "capped_by_notional": sh.get("capped_by_notional"), "reason": sh.get("reason")}
    option = None
    if a3:
        k = a3.get("contract") or {}
        option = {"status": a3.get("status"), "contracts": a3.get("contracts"), "r_per_contract_usd": a3.get("r_per_contract_usd"),
                  "budget_usd": a3.get("budget_usd"), "dte": k.get("dte"), "delta": k.get("delta"), "spread_pct": k.get("spread_pct")}
    e = (t.get("agent1") or {}).get("earnings") or {}
    earnings = {"status": e.get("status"), "next": e.get("next_earnings"), "reason": e.get("reason")}
    metrics = {"rs_vs_spy_pct": v.get("rs_vs_spy_pct"), "pullback_atr": v.get("pullback_atr"),
               "pullback_pct": v.get("pullback_pct"), "atr5_to_atr14": v.get("atr5_to_atr14"),
               "range5_atr": v.get("range5_atr"),
               "sma50_vs_sma200_pct": _r((v["sma50"] / v["sma200"] - 1) * 100) if v.get("sma50") and v.get("sma200") else None,
               "close_vs_sma50_pct": _r((close / v["sma50"] - 1) * 100) if close and v.get("sma50") else None}
    checks = a2.get("checks") or {}
    pills = swing_pills(checks, earnings, metrics, sw or {})
    return {"ticker": t["ticker"], "source": (t.get("source") or "").strip(" +"), "status": t["status"], "kind": _kind(t["status"]),
            "earnings": earnings, "checks": checks, "trend_status": a2.get("status"), "needs": a2.get("reason"),
            "metrics": metrics, "pills": pills, "failed": [p["label"] for p in pills if p["ok"] is False],
            "option": option, "shares": shares, "bear_case": (t.get("agent4") or {}).get("bear_case") or [],
            "critic": critic.get(t["ticker"]), "sector": ((t.get("agent4") or {}).get("sector") or {}).get("sector")}


def _day_row(s: Dict[str, Any], critic: Dict[str, Any]) -> Dict[str, Any]:
    a2, a3, pv = s.get("agent2") or {}, s.get("agent3") or {}, s.get("agent3_preview") or {}
    size = a3 or pv
    a1 = s.get("agent1") or {}
    return {"ticker": s["ticker"], "status": s["status"], "kind": _kind(s["status"]),
            "grade": a1.get("grade"), "catalyst": a1.get("type"), "catalyst_headline": a1.get("headline"),
            "catalyst_author": a1.get("author"), "catalyst_confirmed": a1.get("confirmed_source"),
            "gap_atr": a2.get("gap_atr"), "rvol_5m": a2.get("rvol_5m"), "room_atr": a2.get("room_to_level_atr"),
            "fails": a2.get("fails") or [], "flags": a2.get("flags") or [],
            "size": {"preview": bool(pv and not a3), "shares": size.get("shares"), "risk_usd": size.get("position_risk_usd"),
                     "stop_bps": size.get("stop_bps"), "risk_pct_of_account": size.get("risk_pct_of_account"),
                     "iml_cushion_pct": size.get("iml_cushion_pct"), "capped_by_iml": size.get("size_capped_by_iml")} if size else None,
            "bear_case": s.get("agent4") or [], "critic": critic.get(s["ticker"])}


def stale_premarket(res: Dict[str, Any], mode: str, now: Optional[datetime] = None) -> bool:
    """True when today's day run was made before the 09:30-09:35 bar was final and that time has passed: the portal
    then says to press Fetch day (the fetch refetches the unfinished intraday cache by itself)."""
    if mode != "day" or (res.get("fetch") is None and not res.get("as_of_et")):
        return False
    et = ZoneInfo("America/New_York")
    now = (now or datetime.now(timezone.utc)).astimezone(et)
    if res.get("date") != now.date().isoformat() or now.weekday() >= 5:
        return False
    final = now.replace(hour=9, minute=36, second=0, microsecond=0)
    try:
        made = datetime.fromisoformat(str(res.get("as_of_et"))) if res.get("as_of_et") else None
    except ValueError:
        made = None
    return now >= final and (made is None or made < final)


def desk(rd: Reader) -> Dict[str, Any]:
    from src.desk import five_agent as A
    cfg = A.load(A.CONFIG)
    sw = cfg.get("swing") or {}
    files = _latest_desk_files(rd)
    out: Dict[str, Any] = {"live_cache": LIVE_CACHE, "swing": None, "day": None,
                           "thresholds": {"pullback_atr_band": sw.get("pullback_atr_band"),
                                          "contraction_atr_ratio_max": sw.get("contraction_atr_ratio_max"),
                                          "pullback_pct_max": sw.get("pullback_pct_max")}}
    for mode in ("swing", "day"):
        rel = files[mode]
        if not rel:
            continue
        res = rd.json(rel)
        critic = rd.json(str(Path(rel).parent / f"critic_{mode}.json")) or {}
        critic = critic if isinstance(critic, dict) else {}
        crit_rows = {k: v for k, v in critic.items() if not str(k).startswith("_")} if isinstance(critic, dict) else {}
        fetch = res.get("fetch") or {}
        meta = {"date": res.get("date"), "file": rel, "config_sha256": (res.get("config_sha256") or "")[:12],
                "requests": (fetch.get("requests") or {}).get("by_source"), "source_errors": (fetch.get("requests") or {}).get("errors"),
                "gaps": fetch.get("gaps") or [], "caveats": fetch.get("caveats") or [],
                "manual_fields_set": fetch.get("manual_fields_set") or [],
                "critic_saved": bool(crit_rows), "critic_author": (critic.get("_author") or "desk-critic subagent") if crit_rows else None,
                "as_of_et": res.get("as_of_et"), "stale_premarket": stale_premarket(res, mode)}
        if mode == "swing":
            rows = [_swing_row(t, critic, sw) for t in res.get("tickers", [])]
            out["swing"] = {**meta, "cyborg_file": res.get("cyborg_file"), "cyborg_label": res.get("cyborg_label"),
                            "open_swings": res.get("open_swings") or [], "rows": rows,
                            "counts": {k: sum(r["kind"] == k for r in rows) for k in ("pass", "pending", "fail")}}
        else:
            rows = [_day_row(s, critic) for s in res.get("stocks", [])]
            g = res.get("gate") or {}
            out["day"] = {**meta, "gate": {"verdict": g.get("verdict"), "reasons": g.get("reasons") or [], "tone": g.get("tone") or {}},
                          "rows": rows, "counts": {k: sum(r["kind"] == k for r in rows) for k in ("pass", "pending", "fail")}}
    jrel = cfg["journal"]
    jpath = rd.path(jrel)
    journal: Dict[str, Any] = {"path": jrel, "exists": jpath.exists(), "summary": None, "recent": [], "chain": None}
    if jpath.exists():
        try:
            rows = A.journal_read(jpath)
            journal.update(chain="VERIFIED", summary=A.journal_summary(rows), recent=[
                {k: r.get(k) for k in ("seq", "recorded_at", "book", "mode", "ticker", "decision", "grade", "setup")}
                | {"rules_followed": r["process"]["rules_followed"], "broken_rules": r["process"]["broken_rules"],
                   "pnl_usd": r["outcome"]["pnl_usd"], "r_multiple": r["outcome"]["r_multiple"]} for r in rows[-25:]][::-1])
        except ValueError as exc:
            journal["chain"] = f"BROKEN: {exc}"
    out["journal"] = journal
    out["evidence_label"] = cfg.get("evidence_label")
    return out


# ---------------------------------------------------------------- sleeves
def sleeves(rd: Reader, rows: List[Dict[str, Any]], today: date) -> Dict[str, Any]:
    folder = rd.root / "reports/cyborg/leader_v1"
    wl_files = sorted(folder.glob("watchlist_????-??-??.json")) if folder.exists() else []
    cy: Dict[str, Any] = {"present": bool(wl_files)}
    if wl_files:
        rel = wl_files[-1].relative_to(rd.root).as_posix()
        d = rd.json(rel)
        ccfg = rd.json("configs/cyborg_leader_v1.json") or {}
        lb = _find_key(ccfg, "rs_lookback")
        need = lb + 1 if isinstance(lb, int) else None
        full = d.get("full_rule_first_list_for")
        cy.update(file=rel, list_for=d.get("for_session"), as_of=d.get("as_of_session"), ranking_mode=d.get("ranking_mode"),
                  warmup_complete=d.get("warmup_complete"), evidence_label=d.get("evidence_label"), book=d.get("book"),
                  sessions_stored=d.get("sessions_in_window"), sessions_for_full_rule=need, full_rule_from=full,
                  days_to_full_rule=(date.fromisoformat(full) - today).days if full else None,
                  rules_sha256=d.get("rules_sha256"), counts=d.get("counts"), limits=d.get("limits") or [],
                  scorecard={("open_positions" if k == "open" else "closed_positions" if k == "closed" else k): v
                             for k, v in ((d.get("scorecard") or {}).get("counts") or {}).items()},
                  top10=[{"rank": r.get("rank"), "ticker": r.get("ticker"), "rs_return_pct": r.get("rs_return_pct"),
                          "rs_percentile": r.get("rs_percentile"), "atr20_pct": r.get("atr20_pct_of_close"),
                          "dollar_volume_musd": r.get("median_dollar_volume_20_musd"), "tags": r.get("tags") or [],
                          "earnings": (r.get("earnings") or {}).get("pre_earnings") or (r.get("earnings") or {}).get("expected_status"),
                          "next_earnings": (r.get("earnings") or {}).get("expected_next")}
                         for r in (d.get("watchlist") or [])[:10]])
    try:
        today_mod = _arca_today()
        cy["tracker"] = {k: v for k, v in today_mod.cyborg(rd.root).items() if k not in ("top10",)}
    except Exception as exc:
        cy["tracker"] = {"status": f"UNAVAILABLE ({type(exc).__name__})"}
    rule_rel = "docs/research/tlt_monthend/FORWARD_VERDICT_RULE_v1.md"
    rule_text = rd.text(rule_rel)
    pin = rd.text(rule_rel.replace(".md", ".sha256"))
    actual = hashlib.sha256(rd.path(rule_rel).read_bytes()).hexdigest() if rule_text is not None else None
    pinned = pin.split()[0] if pin else None
    sched = next((r["payload"].get("schedule_2027") for r in rows if r.get("name") == "TLT-MONTHEND-FLOW-v1-FORWARD-PAPER-1"), None) or []
    nxt = next(((e, x) for e, x in sched if date.fromisoformat(x) >= today), None)
    jrel = "reports/research/tlt_monthend/forward_paper/journal.csv"
    jt = rd.text(jrel)
    tlt = {"rule_file": rule_rel, "rule_present": rule_text is not None, "sha256": actual, "pinned_sha256": pinned,
           "pin": "PINNED_OK" if actual and actual == pinned else ("HASH_MISMATCH" if actual and pinned else "MISSING"),
           "title": rule_text.splitlines()[0].lstrip("# ").strip() if rule_text else None,
           "sections": [x.lstrip("# ").strip() for x in (rule_text or "").splitlines() if x.startswith("## ")],
           "rule_markdown": rule_text, "schedule_2027": [{"entry_date": e, "exit_date": x} for e, x in sched],
           "next_entry": nxt[0] if nxt else None, "next_exit": nxt[1] if nxt else None,
           "days_to_entry": (date.fromisoformat(nxt[0]) - today).days if nxt else None,
           "journal_rows": max(0, len(jt.splitlines()) - 1) if jt is not None else None,
           "registry": [r for r in _row_index(rows).values() if (r["name"] or "").startswith("TLT-MONTHEND-FLOW-v1")],
           "evidence": [tlt_outcome(rows, sid) for sid in ("TLT-MONTHEND-FLOW-v1", "TLT-MONTHEND-FLOW-v1-OOS")]}
    return {"today": today.isoformat(), "cyborg": cy, "tlt": tlt}


def tlt_outcome(rows: List[Dict[str, Any]], strategy_id: str) -> Dict[str, Any]:
    """The recorded outcome of one registered TLT trial, read from its experiment_outcome row (same experiment_id as the
    registration). Figures are copied, never recomputed."""
    reg = next(((i + 1, r) for i, r in enumerate(rows) if r.get("event_type") == "experiment_registration"
                and r.get("strategy_id") == strategy_id), None)
    if not reg:
        return {"strategy_id": strategy_id, "present": False}
    out = next(((i + 1, r) for i, r in enumerate(rows) if r.get("event_type") == "experiment_outcome"
                and r.get("experiment_id") == reg[1].get("experiment_id")), None)
    if not out:
        return {"strategy_id": strategy_id, "present": False, "registration_row": reg[0]}
    o = out[1].get("outcome") or {}
    net = o.get("net_bps") or {}
    paired = o.get("paired") or {}
    stress = o.get("cost_stress_2tick_repriced") or o.get("cost_stress_reprice_2_ticks") or {}
    return {"strategy_id": strategy_id, "present": True, "registration_row": reg[0], "outcome_row": out[0],
            "window": o.get("window"), "verdict": o.get("verdict"), "trades": o.get("trades"), "N": o.get("N"),
            "net_bps": net.get("mean"), "net_t": net.get("t"), "win_rate": net.get("win_rate"),
            "ci95_net_bps": o.get("ci95_net_mean_bps"), "paired_bps": paired.get("mean"), "paired_t": paired.get("t"),
            "positive_years": o.get("positive_years"), "cost_stress_bps": stress.get("mean"),
            "cost_fragile": stress.get("cost_fragile")}


def _find_key(obj: Any, key: str) -> Any:
    if isinstance(obj, dict):
        if key in obj and not isinstance(obj[key], dict):
            return obj[key]
        for v in obj.values():
            hit = _find_key(v, key)
            if hit is not None:
                return hit
    return None


# ---------------------------------------------------------------- research ledger
def _plain(cell: str) -> str:
    cell = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", cell)
    return re.sub(r"\*\*|`", "", cell).strip()


VERDICTS = ("killed", "starved", "parked", "pending", "blocked", "decayed", "other")
PAPER = re.compile(r"NOT TESTED|NOT_TESTED|killed before registration|NOT BUILT|CLOSED_NOT_BUILT|before registration", re.I)
NAME_TOKEN = re.compile(r"\b[A-Z][A-Za-z0-9]{2,}(?:-[A-Za-z0-9]+)+\b")   # hyphenated study IDs, e.g. FLOWTREND-CL-v2
STUDY_EVENTS = ("experiment_registration", "experiment_outcome", "research_decision")


def _status_kind(status: str, section: str = "") -> str:
    s, sec = status.upper(), (section or "").upper()
    if "STARVED" in s:
        return "starved"
    if "PARKED" in s:
        return "parked"
    if "PENDING" in s or "WARM" in s:
        return "pending"
    if s.startswith("BLOCKED") or (sec.startswith("BLOCKED") and not s.startswith("DEAD")):
        return "blocked"
    if sec.startswith("DECAYED") or "DECAYED" in s:
        return "decayed"
    if any(w in s for w in ("DEAD", "KILL", "NO-GO", "CLOSED", "FAIL", "NOT_SUPPORTED", "NOT_ESTABLISHED", "WITHDRAWN",
                            "NOT TESTED", "NOT BUILT", "DROPPED")):
        return "killed"
    return "other"


def _verdict(status: str) -> str:
    """The status cell's leading verdict, never cut mid-word: the text before the first sentence break."""
    head = re.split(r"(?<=[A-Za-z)])\.\s|;\s", status, maxsplit=1)[0].strip()
    return head if len(head) <= 60 else head.split(" (")[0].strip()


def _sleeve_of(section: str, family: str) -> Optional[str]:
    for text in (family, section):
        m = re.search(r"Sleeve ([AB])\b", text or "")
        if m:
            return m.group(1)
    return None


def dead_ends(rd: Reader, rows: List[Dict[str, Any]], spend_info: Dict[str, Any]) -> Dict[str, Any]:
    text = rd.text("docs/research/DEAD_ENDS.md")
    if text is None:
        return {"present": False, "rows": []}
    idx = _row_index(rows)
    by_name: Dict[str, List[int]] = {}
    for n, r in idx.items():
        if r["name"] and r["event_type"] in STUDY_EVENTS:
            by_name.setdefault(r["name"], []).append(n)

    def cited(token: str) -> List[int]:
        """Registry rows of a study ID the row names: exact name, or a name that continues it (TOKEN-...) or carries it
        as a whole hyphen-delimited segment (TF-MNQ-C1-...)."""
        hits = [n for name, ns in by_name.items() for n in ns
                if name == token or name.startswith(token + "-") or f"-{token}-" in f"-{name}-"]
        return sorted(hits)[:8]
    out: List[Dict[str, Any]] = []
    section = sub = None
    header = None
    intro: List[str] = []
    for line in text.splitlines():
        if line.startswith("## "):
            section, sub, header, intro = line[3:].strip(), None, None, []
            continue
        if line.startswith("### "):
            sub, header, intro = line[4:].strip(), None, []
            continue
        if not line.startswith("|"):
            if line.strip():
                intro.append(line)
            else:
                header = None if header is not None and not intro else header
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if header is None:
            header = [_plain(c).lower() for c in cells]
            continue
        if all(set(c) <= set("-: ") for c in cells):
            continue
        raw = " ".join(cells)
        refs: List[int] = []
        for a, b in ROW_REF.findall(raw):
            lo, hi = int(a), int(b or a)
            refs += [n for n in range(lo, hi + 1) if n in idx][:12]
        for token in dict.fromkeys(NAME_TOKEN.findall(" ".join(cells[:2] + cells[3:4]))):   # family, status, source cells
            refs += cited(re.sub(r"-v\d+$", "", token) if not by_name.get(token) else token)
        refs = sorted(set(refs))[:24]
        fam = _plain(cells[0]) if cells else ""
        status = _plain(cells[1]) if len(cells) > 1 else ""
        label = f"{section} › {sub}" if sub else section
        spent = [x for x in spend_info["sources"] if x["counted"] and any(m in fam for m in x["match"])]
        intro_text = " ".join(intro)
        paper = bool(PAPER.search(status)) or "at $0" in intro_text or "Nothing was registered or bought" in intro_text
        if spent:
            usd = round(sum(x["spent_usd"] for x in spent), 6)
            spend_label, spend_kind = None, "receipt"
        elif paper:
            usd, spend_label, spend_kind = 0.0, "$0 (paper)", "paper"
        else:
            usd, spend_label, spend_kind = None, "no receipt", "none"
        kind = _status_kind(status, section or "")
        out.append({"section": label, "sleeve": _sleeve_of(label or "", fam), "family": fam, "status": status,
                    "verdict": _verdict(status), "kind": kind,
                    "figures": _plain(cells[2]) if len(cells) > 2 else "", "source": _plain(cells[3]) if len(cells) > 3 else "",
                    "reopen": _plain(cells[4]) if len(cells) > 4 else "",
                    "registry": [idx[n] for n in refs],
                    "registry_note": None if refs else ("not registered: killed on paper" if paper else "no registry row cited"),
                    "spend_usd": usd, "spend_label": spend_label, "spend_kind": spend_kind,
                    "spend_sources": [x["study"] for x in spent]})
    head = text.split("\n## ", 1)[0]
    m = re.search(r"Seeded ([0-9-]+)", head)
    return {"present": True, "file": "docs/research/DEAD_ENDS.md", "seeded": m.group(1) if m else None, "rows": out,
            "counts": {k: sum(r["kind"] == k for r in out) for k in VERDICTS},
            "spend_counts": {k: sum(r["spend_kind"] == k for r in out) for k in ("receipt", "paper", "none")}}


STATUS_TOKEN = re.compile(r"^[A-Z0-9][A-Z0-9_ :./-]{2,47}$")
NAME_KINDS = (("EXPOSURE", "EXPOSURE_RECORDED"), ("RULING", "RULING"), ("FORWARD-PAPER", "FORWARD_PAPER"),
              ("VERDICT-RULE", "RULE_PINNED"), ("SEALED", "SEALED"), ("STAGE0", "STAGE_0"), ("NOTE", "NOTE"),
              ("CORRECTION", "CORRECTION"), ("MEMO", "MEMO"), ("RELEASE", "RELEASE"))


def _decision_status(r: Dict[str, Any]) -> Optional[str]:
    p = r.get("payload") if isinstance(r.get("payload"), dict) else {}
    o = r.get("outcome") if isinstance(r.get("outcome"), dict) else {}
    for v in (r.get("status"), p.get("status"), o.get("label"), o.get("verdict"), p.get("verdict"), p.get("family_status"),
              p.get("decision"), p.get("disposition"), r.get("historical_status")):
        if isinstance(v, str) and STATUS_TOKEN.match(v.strip()):
            return v.strip()
    for v in (p.get("conclusion"), p.get("decision"), p.get("ruling"), p.get("verdict"), o.get("conclusion")):
        if isinstance(v, str):
            m = re.match(r"([A-Z][A-Z0-9_]{3,})\b", v.strip())
            if m:
                return m.group(1)
    name = (r.get("name") or "").upper()
    for key, label in NAME_KINDS:
        if key in name:
            return label
    return {"experiment_registration": "REGISTERED", "research_decision": "DECISION",
            "experiment_outcome": "OUTCOME"}.get(r.get("event_type"), str(r.get("event_type") or "").upper() or None)


def decisions(rows: List[Dict[str, Any]], n: int = 80) -> List[Dict[str, Any]]:
    keep = [(i + 1, r) for i, r in enumerate(rows) if r.get("event_type") in ("research_decision", "experiment_outcome",
                                                                            "experiment_registration")]
    out = []
    for no, r in keep[-n:][::-1]:
        p = r.get("payload") if isinstance(r.get("payload"), dict) else {}
        out.append({"row": no, "event_type": r.get("event_type"), "name": r.get("name") or r.get("strategy_id"),
                    "strategy_id": r.get("strategy_id"), "sleeve": r.get("sleeve") or p.get("sleeve"),
                    "status": _decision_status(r), "event_id": (r.get("event_id") or "")[:12],
                    "recorded_at": str(r.get("recorded_at", ""))[:10]})
    return out


def research(rd: Reader) -> Dict[str, Any]:
    reg = registry(rd)
    rows = reg.pop("_rows")
    sp = spend(rd, rows)
    return {"dead_ends": dead_ends(rd, rows, sp), "decisions": decisions(rows), "spend": sp,
            "registry": {k: reg[k] for k in ("rows", "chain")}}


# ---------------------------------------------------------------- governance
def checkpoint(rd: Reader, n: int = 10) -> Dict[str, Any]:
    text = rd.text("docs/TAKEOVER_CHECKPOINT.md")
    if text is None:
        return {"present": False, "items": []}
    m = re.search(r"Last updated:\s*([^\n]+)", text)
    items = []
    for line in text.splitlines():
        if line.startswith("**") and "**" in line[2:]:
            title = line[2:].split("**", 1)[0].strip()
            rest = _plain(line[2:].split("**", 1)[1]).strip(" :")
            items.append({"title": title, "detail": rest[:400]})
        elif line.startswith("## "):
            items.append({"title": _plain(line[3:]), "detail": ""})
        if len(items) >= n:
            break
    return {"present": True, "file": "docs/TAKEOVER_CHECKPOINT.md", "last_updated": m.group(1).strip() if m else None, "items": items}


def sealed_windows() -> Dict[str, Any]:
    from src.data_acquisition import protected as P      # read-only import: window metadata only
    fams = {}
    for fam in sorted(P.FAMILIES):
        fams[fam] = [{"from": a, "to": b if not b.startswith("9999") else None, "reason": why.split("; exposed")[0],
                      "exposures": why.split("exposed, not released: ")[1].split(", ") if "exposed, not released: " in why else []}
                     for a, b, why in P.windows(fam)]
    return {"families": fams, "releases": sorted(P.RELEASES), "exposure_records": len(P.EXPOSURES),
            "guard": "assert_permitted refuses every window; exposures and releases are records, not unlocks"}


def disk_health() -> Dict[str, Any]:
    try:
        t = _arca_today()
        return t.disk(t.BACKUPS)
    except Exception as exc:                            # the backup folder may be unreadable: say so, never guess
        return {"flag": f"UNAVAILABLE ({type(exc).__name__})"}


def governance(rd: Reader) -> Dict[str, Any]:
    reg = registry(rd)
    rows = reg.pop("_rows")
    disk = disk_health()
    flags = {"tradingview_automation_stopped": rd.exists("STOP_TRADINGVIEW_AUTOMATION"),
             "broker_execution_enabled": {c: (rd.json(c) or {}).get("broker_execution_enabled")
                                          for c in ("configs/arca_desk_v1.json", "configs/arca_desk_fetch_v1_1.json")}}
    return {"checkpoint": checkpoint(rd), "sealed": sealed_windows(), "registry": reg, "spend": spend(rd, rows), "disk": disk,
            "flags": flags, "pipeline": rd.cfg.get("pipeline") or {}}


# ---------------------------------------------------------------- overview
def overview(rd: Reader) -> Dict[str, Any]:
    t = now_et()
    reg = registry(rd)
    rows = reg.pop("_rows")
    sl = sleeves(rd, rows, t.date())
    dk = desk(rd)
    sp = spend(rd, rows)
    de = dead_ends(rd, rows, sp)
    gv_disk = disk_health()
    cy, tl = sl["cyborg"], sl["tlt"]
    forward = [
        {"id": "CYBORG-LEADER-v1", "sleeve": "A", "kind": "pending" if not cy.get("warmup_complete") else "pass",
         "state": cy.get("ranking_mode"), "detail": f"list for {cy.get('list_for')}",
         "progress": [cy.get("sessions_stored"), cy.get("sessions_for_full_rule")],
         "countdown_days": cy.get("days_to_full_rule"), "countdown_to": cy.get("full_rule_from"),
         "countdown_label": "full rule"},
        {"id": "TLT-MONTHEND-FLOW-v1", "sleeve": "A", "kind": "pass" if tl.get("pin") == "PINNED_OK" else "fail",
         "state": tl.get("pin"), "detail": f"forward paper, {tl.get('journal_rows')} journal rows",
         "countdown_days": tl.get("days_to_entry"), "countdown_to": tl.get("next_entry"), "countdown_label": "first paper entry"}]
    return {"now_et": t.isoformat(timespec="seconds"), "today": t.date().isoformat(),
            "sleeves": forward,
            "forward_active": sum(1 for f in forward if f["countdown_days"] is not None),
            "dead_ends": {"rows": len(de.get("rows") or []), "counts": de.get("counts"), "spend_counts": de.get("spend_counts")},
            "desk": {"swing": {k: (dk["swing"] or {}).get(k) for k in ("date", "counts")} if dk["swing"] else None,
                     "day": {"date": dk["day"]["date"], "gate": dk["day"]["gate"]["verdict"], "counts": dk["day"]["counts"]} if dk["day"] else None,
                     "journal": {"exists": dk["journal"]["exists"], "chain": dk["journal"]["chain"],
                                 "entries": (dk["journal"]["summary"] or {}).get("entries")}},
            "registry": reg,
            "spend": {"total_usd": sp["total_usd"], "sources": len(sp["sources"]), "counted": sum(1 for x in sp["sources"] if x["counted"]),
                      "unmapped": len(sp["unmapped_ledgers"]),
                      "by_study": [{"study": x["study"], "spent_usd": x["spent_usd"], "counted": x["counted"]} for x in sp["sources"]]},
            "disk": gv_disk}


def health() -> Dict[str, Any]:
    """The GET collectors in this module read only. Since v2.1 the portal is not read-only as a whole: its POST actions
    (src/portal/actions.py) write the scopes in configs/arca_portal_v1.json actions.writes, and nothing else."""
    return {"status": "ok", "service": "arca-portal", "version": VERSION, "read_only": False, "get_endpoints_read_only": True,
            "write_scopes": ["data/journal/arca_desk_v1.jsonl", "data/desk/live_cache/"],
            "time_et": now_et().isoformat(timespec="seconds")}


ENDPOINTS = {"/api/health": lambda rd: health(), "/api/overview": overview, "/api/desk": desk,
             "/api/sleeves": lambda rd: sleeves(rd, registry(rd)["_rows"], now_et().date()),
             "/api/research": research, "/api/governance": governance}
