"""Arca Brief and Results: plain-language views over Arca's authoritative records. Read-only and deterministic.

Every insight is built from a record the app already serves, and every figure is quoted from that record:
the forward evaluation state and its health checks (paper.py), completed registered experiments (experiments.py),
the registry's dispositions and research decisions, the development research record (research.py), and the ThesisIQ
forecast record (its journal, its scorer's summary and the forecast audit's evidence file). Nothing is re-simulated,
re-scored or inferred from prices. No model is called, so wording can never invent a result.

Selection is a published score (SCORE_RULE) plus a published lead rule (LEAD_RULE); both are returned with the
brief so the screen can show why an insight was chosen. Noisy events (registrations, dataset receipts, raw
outcomes without a disposition) are never candidates.
"""
from __future__ import annotations

import re
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterable
from zoneinfo import ZoneInfo

_ET = ZoneInfo("America/New_York")

SCHEMA = "arca.brief.v1"
NEW_WINDOW_DAYS = 30          # a finding older than this is history, not news
LEAD_FINDING_DAYS = 7         # a finding leads the brief only while it is this fresh
WEIGHTS = {"urgency": 30, "operational_risk": 20, "verification": 12, "materiality": 12, "recency": 10}
SCORE_RULE = ("score = 30*urgency + 20*operational_risk + 12*verification + 12*materiality + 10*recency; "
              "urgency 0-4, operational_risk 0-3, verification 0-3, materiality 0-3, recency 1 within a day "
              f"falling linearly to 0 at {NEW_WINDOW_DAYS} days. Recency is the smallest weight, so a fresh minor "
              "event never outranks an urgent or verified one.")
LEAD_RULE = ("Lead with what needs attention if it is critical or high; otherwise with the most important verified "
             f"finding of the last {LEAD_FINDING_DAYS} days; otherwise with what is happening now.")
SEVERITY = {4: "critical", 3: "high", 2: "medium", 1: "low", 0: "info"}
VERIFICATION_LEVEL = {"VERIFIED": 3, "RECORDED": 2, "DESCRIPTIVE": 1, "OPERATIONAL": 1, "UNTESTED": 0}

# Registered verdicts (src/paper_execution/forward_stats.py) and disposition codes mapped to one plain class.
# "supported" is reserved for a registered SUPPORTED_EDGE verdict; nothing in the development record can reach it.
VERDICT_CLASS = {
    "SUPPORTED_EDGE": "supported",
    "NO_SUPPORTED_EDGE": "rejected", "FAILED_ECONOMICS": "rejected", "FAILED_ECONOMIC_HYPOTHESIS": "rejected",
    "NOT_QUALIFIED": "rejected", "NOT_QUALIFIED_NOT_PURSUED": "rejected", "DOES_NOT_CARRY": "rejected",
    "REJECTED": "rejected", "NOT_REPLICATED": "rejected", "NOT_REPLICATED_NOT_PURSUED": "rejected",
    "DIRECTION_SKILL_NOT_DEMONSTRATED": "rejected", "CLOSED_NO_IMPROVEMENT": "rejected", "PROXY_NOT_CONFIRMED": "rejected",
    "INSUFFICIENT_EVIDENCE": "inconclusive", "INSUFFICIENT_SAMPLE": "inconclusive", "NOT_PURSUED_INSUFFICIENT_SAMPLE": "inconclusive",
    "INCONCLUSIVE": "inconclusive",
    "QUALIFIED_HISTORICAL_CANDIDATE": "promising", "FURTHER_TESTING_JUSTIFIED": "promising",
    "EXPLORATORY_CANDIDATE": "promising", "MAGNITUDE_SKILL_DEMONSTRATED": "promising",
    "COMPLETED_DEVELOPMENT": "no_verdict", "COMPLETED_DEVELOPMENT_BASELINE": "no_verdict", "COMPARATOR_ONLY": "no_verdict",
    "ADOPTED_AS_EXECUTION_CORRECTION": "engineering", "SUPERSEDED_SIGNAL_DEFECT": "engineering",
}
CLASS_LABEL = {"supported": "Supported", "rejected": "Rejected", "inconclusive": "Inconclusive",
               "promising": "Promising, development only", "evaluating": "Evaluating", "no_verdict": "No verdict",
               "engineering": "Engineering record", "not_evidence": "Not evidence"}
PHRASE = {
    "NO_SUPPORTED_EDGE": "no supported edge", "FAILED_ECONOMICS": "lost money after costs",
    "FAILED_ECONOMIC_HYPOTHESIS": "failed its economic test", "NOT_QUALIFIED": "did not qualify",
    "NOT_QUALIFIED_NOT_PURSUED": "did not qualify", "DOES_NOT_CARRY": "did not carry to other markets",
    "REJECTED": "rejected", "NOT_REPLICATED": "did not replicate", "NOT_REPLICATED_NOT_PURSUED": "did not replicate",
    "DIRECTION_SKILL_NOT_DEMONSTRATED": "no skill at direction", "CLOSED_NO_IMPROVEMENT": "no improvement",
    "PROXY_NOT_CONFIRMED": "proxy not confirmed", "INSUFFICIENT_SAMPLE": "too few trades to judge",
    "NOT_PURSUED_INSUFFICIENT_SAMPLE": "too few trades to judge", "INCONCLUSIVE": "inconclusive",
    "QUALIFIED_HISTORICAL_CANDIDATE": "qualified as a historical candidate",
    "FURTHER_TESTING_JUSTIFIED": "justified further testing", "EXPLORATORY_CANDIDATE": "exploratory candidate",
    "MAGNITUDE_SKILL_DEMONSTRATED": "skill at forecasting move size", "COMPARATOR_ONLY": "comparator only",
    "ADOPTED_AS_EXECUTION_CORRECTION": "adopted as an execution correction",
    "SUPERSEDED_SIGNAL_DEFECT": "superseded by a signal correction", "SUPPORTED_EDGE": "supported edge",
    "INSUFFICIENT_EVIDENCE": "not enough evidence yet",
}
CONCLUSIVE = {"rejected", "promising", "supported"}
# The active strategy's lineage: its saved development row and its independent historical test.
C1_DEVELOPMENT_ROW = "MNQ-C1"
C1_INDEPENDENT_EXPERIMENT = "c1_independent_02"
FORWARD_PRIMARY_RUN = "forward:c1_s1"
# What the owner can do about a health check that is not OK (the check's own detail says what it measured).
HEALTH_NEXT = {
    "disk": "Free disk space on the Mac. If it falls below the fail threshold, the daily forward run is blocked.",
    "freshness": "Nothing to do if the collector is running: it catches up missed sessions inside its window.",
    "collector_state": "Check the collector on the Mac; it retries missed sessions inside its catch-up window.",
    "backup": "Run the owner's backup (scripts/backup_thesisforge.py) when convenient.",
}


# ---------------------------------------------------------------- small helpers

def _parse(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        try:
            dt = datetime.fromisoformat(ts[:10])
        except ValueError:
            return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _recency(ts: str | None, now: datetime) -> float:
    dt = _parse(ts)
    if dt is None:
        return 0.0
    days = max(0.0, (now - dt).total_seconds() / 86400)
    if days <= 1:
        return 1.0
    return round(max(0.0, 1 - (days - 1) / (NEW_WINDOW_DAYS - 1)), 3)


def _age_days(ts: str | None, now: datetime) -> float | None:
    dt = _parse(ts)
    return None if dt is None else (now - dt).total_seconds() / 86400


def _human(day: str | None) -> str:
    """A session date for a sentence: 2026-11-23 -> 23 Nov 2026 (ISO dates wrap badly on a phone)."""
    dt = _parse(day)
    return day or "—" if dt is None else f"{dt.day} {dt:%b %Y}"


def money(cents: float | None) -> str:
    """Whole dollars with a true minus sign; None is an em dash (missing is never zero)."""
    if cents is None:
        return "—"
    dollars = round(cents / 100)
    text = f"${abs(dollars):,}"
    # U+2060 WORD JOINER keeps the sign on the same line as the figure when a sentence wraps.
    return text if dollars == 0 else (f"−\u2060{text}" if dollars < 0 else f"+\u2060{text}")


def _r(value: float | None) -> str:
    return "—" if value is None else f"{value:+.3f}R".replace("-", "−\u2060").replace("+", "+\u2060")


def _years(window: Iterable[str]) -> str:
    w = list(window)
    return f"{w[0][:4]}–{w[-1][:4]}" if w and w[0][:4] != w[-1][:4] else (w[0][:4] if w else "")


def insight(id: str, kind: str, headline: str, explanation: str, *, evidence: list[dict], verification: str,
            evidence_class: str, source_time: str | None, factors: dict[str, float], now: datetime,
            next_action: str | None = None, qualifier: str | None = None, note: str | None = None,
            link: dict | None = None) -> dict[str, Any]:
    """One insight record. `factors` are the scored inputs; recency is computed here from `source_time`."""
    f = {"urgency": 0, "operational_risk": 0, "verification": VERIFICATION_LEVEL.get(verification, 0), "materiality": 0, **factors}
    f["recency"] = _recency(source_time, now)
    total = round(sum(WEIGHTS[k] * f[k] for k in WEIGHTS), 2)
    return {"id": id, "kind": kind, "headline": headline, "explanation": explanation, "evidence": evidence,
            "verification": verification, "qualifier": qualifier, "evidence_class": evidence_class,
            "source_time": source_time, "severity": SEVERITY[int(f["urgency"])] if kind == "attention" else "info",
            "next_action": next_action, "note": note, "link": link, "score": {"total": total, "factors": f}}


# ---------------------------------------------------------------- sources

def gather() -> dict[str, Any]:
    """Read every source once. A source that fails is reported as unavailable, never replaced by a guess."""
    from src.arca_intelligence import decisions, experiments, paper, research
    from src.research import experiment_registry as registry

    out: dict[str, Any] = {"unavailable": []}

    def take(name: str, load: Callable[[], Any]) -> None:
        try:
            out[name] = load()
        except Exception as exc:  # noqa: BLE001 - every failure becomes an honest "unavailable" line
            out[name] = None
            out["unavailable"].append({"source": name, "reason": f"{type(exc).__name__}: {str(exc)[:160]}"})

    take("forward", paper.forward_state)
    take("health", paper.health_view)

    def _experiments() -> list[dict]:
        rows = []
        for item in experiments.experiments()["experiments"]:
            rows.append({"item": item, "summary": experiments.summary(item["key"]) if item["ran"] else None})
        return rows
    take("experiments", _experiments)

    def _registry() -> dict:
        rows = registry.read_registry()
        keep = ("strategy_id", "status", "recorded_at", "source", "next_question", "result_sha256", "event_id")
        sid_of = {r["experiment_id"]: r.get("strategy_id") for r in rows
                  if r.get("event_type") == "experiment_registration" and r.get("experiment_id")}
        # Some dispositions (H2-H5, 2026-11-17) carry only experiment_id: take strategy_id from their registration.
        disp = [{**{k: r.get(k) for k in keep}, "strategy_id": r.get("strategy_id") or sid_of.get(r.get("experiment_id"))}
                for r in rows if r.get("event_type") == "experiment_disposition"]
        named = {r["name"]: {"recorded_at": r.get("recorded_at"), "event_id": r.get("event_id")}
                 for r in rows if r.get("event_type") == "research_decision" and r.get("name")}
        return {"dispositions": disp, "decisions": named, "registrations": sum(r.get("event_type") == "experiment_registration" for r in rows)}
    take("registry", _registry)
    take("record", lambda: research.strategy_rows(None, None, None))
    take("forecasts", forecast_record)
    take("collector_reports", collector_reports)
    take("decision_sources", lambda: decisions.sources()["sources"])
    if ((out.get("forward") or {}).get("journals") or {}).get("c1_s1"):
        take("forward_performance", lambda: paper.performance(FORWARD_PRIMARY_RUN))
    return out


_cache: dict[str, Any] = {"at": 0.0, "src": None}
_cache_lock = threading.Lock()
CACHE_SECONDS = 60     # the records change at most a few times a day; this only spares repeated reads


def gather_cached() -> dict[str, Any]:
    with _cache_lock:
        if _cache["src"] is None or time.monotonic() - _cache["at"] > CACHE_SECONDS:
            _cache["src"], _cache["at"] = gather(), time.monotonic()
        return _cache["src"]


def warm() -> None:
    """Fill the experiment caches once at server start, so the first Today screen does not wait for them."""
    try:
        gather_cached()
    except Exception:  # noqa: BLE001 - warming is best effort; the request path reports failures itself
        pass


def _primary_arm(perf: dict | None) -> dict | None:
    """The registered primary arm (1:2 reward) of a forward performance view, if it has one."""
    arms = (perf or {}).get("arms") or {}
    return next((a for a in arms.values() if str(a.get("reward")) == "2"), None)


# ---------------------------------------------------------------- insights

def forward_now(fwd: dict | None, health: dict | None, now: datetime) -> dict[str, Any] | None:
    if not fwd:
        return None
    group = fwd.get("group") or "forward paper"
    status = fwd.get("status")
    checked = (health or {}).get("checked_at")
    latest, expected = fwd.get("latest_admitted_session"), fwd.get("expected_latest_session")
    fresh_item = next((i for i in (health or {}).get("items", []) if i["check"] == "freshness"), None)
    if latest and expected and latest != expected:
        lag = f"Latest data is the {_human(latest)} session; {_human(expected)} is expected next. " + (
            "The health check rates this as normal for the delayed feed." if fresh_item and fresh_item["level"] == "OK"
            else "The health check flags this delay.")
    elif latest:
        lag = f"Latest data is the {_human(latest)} session, which is current."
    else:
        lag = "No forward data has been admitted yet."
    evidence = [{"label": f"Forward protocol {group}", "kind": "protocol", "ref": (fwd.get("protocol") or {}).get("file")},
                {"label": "Forward health checks", "kind": "health", "ref": checked}]
    link = {"view": "results", "key": "forward"}
    if status == "WARM_UP":
        w = fwd.get("warmup") or {}
        first = fwd.get("first_evaluation_expected")
        return insight("forward:now", "status", f"C1 forward test is warming up: {w.get('admitted')} of {w.get('required')} sessions",
                       f"Arca is collecting the sessions MNQ-C1 needs before its registered forward paper test can trade. "
                       f"No trade can exist yet, so there is no forward profit or loss."
                       + (f" The first evaluation session is expected on {_human(first)}." if first else "") + f" {lag}",
                       evidence=evidence, verification="OPERATIONAL", evidence_class="forward_paper", source_time=checked,
                       factors={"materiality": 1}, now=now, link=link)
    if status == "WAITING_FOR_FIRST_RUN":
        return insight("forward:now", "status", "C1 warm-up is complete; the first evaluation run is next",
                       f"The forward paper test of MNQ-C1 has its warm-up sessions and waits for its first evaluation run. {lag}",
                       evidence=evidence, verification="OPERATIONAL", evidence_class="forward_paper", source_time=checked,
                       factors={"materiality": 1}, now=now, link=link)
    if status == "EVALUATING":
        p = fwd.get("progress") or {}
        ev = fwd.get("evaluation") or {}
        return insight("forward:now", "status",
                       f"C1 forward evaluation: {p.get('primary_trades', 0)} of {p.get('trades_for_a_verdict')} trades needed for a verdict",
                       f"The registered forward paper test is running on delayed data. Its verdict so far is "
                       f"{PHRASE.get(ev.get('verdict', ''), ev.get('verdict') or 'not computed')} ({ev.get('label') or '—'}); "
                       f"until the trade count is reached every figure is descriptive. {lag}",
                       evidence=evidence, verification="OPERATIONAL", evidence_class="forward_paper", source_time=fwd.get("last_processed") or checked,
                       factors={"materiality": 2}, now=now, link=link)
    return insight("forward:now", "status", "No forward evaluation is active",
                   fwd.get("message") or "No registered forward paper test is running.", evidence=evidence,
                   verification="OPERATIONAL", evidence_class="forward_paper", source_time=checked, factors={}, now=now)


def health_attention(fwd: dict | None, health: dict | None, now: datetime) -> list[dict[str, Any]]:
    out = []
    if not health:
        return out
    checked = health.get("checked_at")
    ev = [{"label": "Forward health checks", "kind": "health", "ref": checked}]
    if not health.get("run_allowed", True):
        out.append(insight("health:blocked", "attention", "The forward run is blocked",
                           "The daily forward run will refuse to start: " + ", ".join(health.get("blocked_by") or ["see the health checks"]) + ".",
                           evidence=ev, verification="OPERATIONAL", evidence_class="operational", source_time=checked,
                           factors={"urgency": 4, "operational_risk": 3}, now=now,
                           next_action="Open the health checks on the Mac and clear the blocking item."))
    if (fwd or {}).get("kill_switch"):
        out.append(insight("health:kill_switch", "attention", "The kill switch is on",
                           "The forward paper test is halted by its kill switch; no session will be processed until it is cleared.",
                           evidence=ev, verification="OPERATIONAL", evidence_class="operational", source_time=checked,
                           factors={"urgency": 4, "operational_risk": 3}, now=now, next_action="Decide whether to clear the kill switch."))
    collector = (fwd or {}).get("collector") or {}
    if collector.get("status") == "FAILED" or collector.get("failed_at"):
        out.append(insight("health:collector", "attention", "The collector missed a session",
                           f"The data collector failed for {_human(collector.get('target_session')) if collector.get('target_session') else 'its target session'}. Forward results may be delayed.",
                           evidence=ev, verification="OPERATIONAL", evidence_class="operational",
                           source_time=collector.get("failed_at") or checked, factors={"urgency": 3, "operational_risk": 2}, now=now,
                           next_action="Check the collector on the Mac; it retries missed sessions inside its catch-up window."))
    for item in health.get("items", []):
        if item["level"] == "OK" or item["check"] in ("kill_switch",):
            continue
        fail = item["level"] == "FAIL"
        out.append(insight(f"health:{item['check']}", "attention",
                           f"Health check {'failed' if fail else 'warning'}: {item['check'].replace('_', ' ')}", item["detail"],
                           evidence=ev, verification="OPERATIONAL", evidence_class="operational", source_time=checked,
                           factors={"urgency": 3 if fail else 2, "operational_risk": 2 if fail else 1}, now=now,
                           next_action=HEALTH_NEXT.get(item["check"])))
    return out


def experiment_insights(rows: list[dict] | None, decisions_by_name: dict, now: datetime) -> tuple[list[dict], list[dict]]:
    findings, attention = [], []
    for row in rows or []:
        s = row.get("summary")
        if not s:
            continue
        status, verdict = s["status"], s["verdict"]
        primary = next((t for t in s["trials"].values() if t["role"] == "PRIMARY"), None)
        disp = next((n for n in status.get("decisions", []) if n.endswith("-DISPOSITION-1")), None)
        when = (decisions_by_name.get(disp) or {}).get("recorded_at") or status["registration"].get("registered_at")
        verified = status["verification"]["verdict"] == "VERIFIED"
        subject = s["title"].split(":")[0].strip()
        checks = status["verification"].get("trade_check") or {}
        matched = sum(c["matches"] for c in checks.values())
        total = sum(c["trades"] for c in checks.values())
        st = primary["stats"] if primary else {}
        stress = s["costs"].get("net_3_ticks_cents")
        code = verdict["verdict"]
        head = {"NO_SUPPORTED_EDGE": f"{subject} showed no supported edge",
                "SUPPORTED_EDGE": f"{subject} met its registered criteria for an edge",
                }.get(code, f"{subject}: {PHRASE.get(code, code.replace('_', ' ').lower())}")
        text = (f"Tested unchanged on unseen {_years(s['window'])} history, the primary arm's {st.get('trades', '—')} trades "
                f"returned {money(st.get('net_cents'))} after costs ({_r(verdict['H1'].get('mean_net_r'))} per trade, "
                f"95% lower bound {_r(verdict['H1'].get('lower_95'))}). With 3 ticks of slippage the result was {money(stress)}.")
        if verified and total:
            text += f" Verification rebuilt the result and matched {matched:,} of {total:,} trades across all its trials."
        findings.append(insight(f"experiment:{s['key']}", "finding", head, text,
                                evidence=[{"label": s["id"], "kind": "experiment", "ref": s["key"]},
                                          *([{"label": disp, "kind": "registry", "ref": (decisions_by_name.get(disp) or {}).get("event_id")}] if disp else []),
                                          {"label": "Result hash", "kind": "hash", "ref": s["provenance"].get("result_sha256", "")[:12]}],
                                verification="VERIFIED" if verified else "RECORDED", qualifier=status["label"] if status["label"] != "VERIFIED" else None,
                                evidence_class="independent_historical", source_time=when,
                                factors={"materiality": 3}, now=now, link={"view": "results", "key": f"experiment:{s['key']}"}))
        if status["label"] == "PRELIMINARY":
            m = re.search(r"holds (\S+)", status.get("label_rule") or "")
            why = (f"The result is {'verified' if verified else 'recorded'}, but its label stays preliminary until an external audit "
                   f"is recorded in the registry as {m.group(1).rstrip(',.')}. Only you can confirm that audit." if m and "owner" in status["label_rule"]
                   else status["label_rule"] + ".")
            attention.append(insight(f"experiment:{s['key']}:audit", "attention", f"{subject} is preliminary until its external audit is recorded",
                                     why, evidence=[{"label": s["id"], "kind": "experiment", "ref": s["key"]}],
                                     verification="VERIFIED" if verified else "RECORDED", evidence_class="independent_historical",
                                     source_time=when, factors={"urgency": 1, "materiality": 2}, now=now,
                                     next_action="When the external audit is complete, tell Claude to record it. Nothing else changes until then.",
                                     link={"view": "results", "key": f"experiment:{s['key']}"}))
    return findings, attention


def _program(source: str | None, strategy_id: str) -> str:
    """A readable study name from its disposition file's folder, e.g. gold_g3_quiet_v2 -> Gold G3 quiet."""
    m = re.search(r"claude_research/([^/]+)/", source or "")
    base = m.group(1) if m else re.sub(r"^TF-|-v\d+$", "", strategy_id)
    version = re.search(r"_v(\d+)$", base)
    words = [w for w in re.sub(r"_v\d+$", "", base).replace("-", "_").split("_") if w]
    words = [w.upper() if re.fullmatch(r"[a-z]{1,2}\d+[a-z]?|mgc|mnq|mes|m2k|es|nq|xauusd|or|tf|htf|ioc|mcp", w.lower())
             or (n and words[n - 1].lower() == "stage" and len(w) == 1) else w for n, w in enumerate(words)]
    text = " ".join(words) + (f" v{version.group(1)}" if version and version.group(1) != "1" else "")
    return text[:1].upper() + text[1:]


def _phrase(code: str) -> str:
    return PHRASE.get(code, code.replace("_", " ").lower())


def follow_ups(dispositions: list[dict] | None) -> dict[str, dict]:
    """A promising disposition is superseded by a later disposition of a follow-up test of the same strategy,
    recognised by its id: TF-GOLD-SESSION-G1-v1 is followed up by TF-GOLD-SESSION-G1-STAGEA-RANDOM-ENTRY-v1.
    Returns {superseded strategy_id: the latest follow-up}. Only promising results are checked, so a later test
    can only take a positive claim away, never add one."""
    items = dispositions or []
    out = {}
    for d in items:
        if VERDICT_CLASS.get(d["status"]) != "promising":
            continue
        base = re.sub(r"-v\d+$", "", d["strategy_id"]) + "-"
        later = [e for e in items if e["strategy_id"].startswith(base) and (e.get("recorded_at") or "") > (d.get("recorded_at") or "")]
        if later:
            out[d["strategy_id"]] = max(later, key=lambda e: e.get("recorded_at") or "")
    return out


FORECAST_AUDIT = "reports/research/thesisiq_forecast_audit_v2/audit_v2.json"
FORECAST_AUDIT_V1 = "reports/research/thesisiq_forecast_audit_v1/audit.json"
FORECAST_REPORT = "docs/research/thesisiq_forecast_audit/AUDIT_v1.md"
FORECAST_JOURNAL = "data/journal/validation_scores.jsonl"
FORECAST_SUMMARY = "data/journal/validation_accuracy.json"
MORNING_DEADLINE_ET_HOUR = 9      # the ThesisIQ morning job runs at 08:00 ET on weekdays


def forecast_record() -> dict[str, Any]:
    """The ThesisIQ forecast record as files: audit evidence, scorer summary and the journal's recent rows."""
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    out: dict[str, Any] = {}
    for key, rel in (("audit", FORECAST_AUDIT), ("audit_v1", FORECAST_AUDIT_V1), ("summary", FORECAST_SUMMARY)):
        path = root / rel
        out[key] = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
    rows = []
    journal = root / FORECAST_JOURNAL
    if journal.is_file():
        for line in journal.read_text(encoding="utf-8").splitlines():
            if line.strip():
                r = json.loads(line)
                rows.append({k: r.get(k) for k in ("date", "logged_at", "ticker", "schema_version", "input_status",
                                                   "reference_check", "atr_age_sessions")})
    out["journal_rows"] = rows
    return out


def forecast_insights(fc: dict | None, now: datetime) -> tuple[list[dict], list[dict]]:
    """The forecast audit's conclusion as a finding, and attention items only for problems the records show."""
    findings: list[dict] = []
    attention: list[dict] = []
    if not fc:
        return findings, attention
    audit, v1 = fc.get("audit") or {}, fc.get("audit_v1") or {}
    counts = audit.get("counts") or {}
    if audit and v1:
        c, d = v1.get("C_range") or {}, (v1.get("E_headline_holm") or {}).get("H3") or {}
        cov, zero = (c.get("hit_all") or {}).get("estimate"), (c.get("zero_centred_all") or {}).get("estimate")
        prob = counts.get("problem_counts") or {}
        findings.append(insight(
            "forecast-audit:thesisiq", "finding",
            f"ThesisIQ forecasts: skill not shown; {counts.get('eligible_under_rules', 0)} of {counts.get('scored_outcomes')} had valid inputs",
            (f"Range coverage was {cov:.1%} against {zero:.1%} for a same-width range centred on zero, and the implied direction "
             f"was right {d.get('estimate', 0):.1%} of {d.get('n')} (95% interval {d['ci95'][0]:.1%} to {d['ci95'][1]:.1%}). "
             f"{prob.get('stale_reference_price', 0)} forecasts used a stale reference price and {prob.get('stale_atr', 0)} an ATR "
             f"cached in mid-June. Scoring now logs each forecast's inputs and scores only valid ones." if cov is not None and d.get("ci95")
             else "See the forecast audit."),
            evidence=[{"label": "Forecast audit v2", "kind": "file", "ref": FORECAST_AUDIT},
                      {"label": "Forecast audit v1", "kind": "file", "ref": FORECAST_AUDIT_V1},
                      {"label": "Audit report", "kind": "doc", "ref": FORECAST_REPORT}],
            verification="RECORDED", evidence_class="development", source_time=audit.get("generated_at"),
            factors={"materiality": 2}, now=now, qualifier="Range coverage is not directional accuracy or profit",
            note="Verdict: insufficient evidence of predictive skill; no tradable edge."))
    rows = fc.get("journal_rows") or []
    if rows:
        et = now.astimezone(_ET)
        day = et
        if et.weekday() >= 5 or et.hour < MORNING_DEADLINE_ET_HOUR:
            day = et - timedelta(days=1)
        while day.weekday() >= 5:
            day -= timedelta(days=1)
        expected = day.strftime("%Y-%m-%d")
        latest = max((r.get("logged_at") or "") for r in rows)
        if not any((r.get("date") or "") >= expected for r in rows):
            attention.append(insight(
                "forecasts:morning-missing", "attention", "No ThesisIQ forecasts were logged this morning",
                f"The forecast journal has no row dated {expected}; the latest was logged {latest[:16].replace('T', ' ')} UTC.",
                evidence=[{"label": "Forecast journal", "kind": "file", "ref": FORECAST_JOURNAL}], verification="OPERATIONAL",
                evidence_class="operational", source_time=latest or None, factors={"urgency": 2, "operational_risk": 1}, now=now,
                next_action="Check the ThesisIQ morning job on the Mac (~/Library/Logs/thesisiq_morning.log)."))
        recent = [r for r in rows if r.get("schema_version") == "2" and (r.get("date") or "") >= (now - timedelta(days=4)).strftime("%Y-%m-%d")]
        stale = [r for r in recent if r.get("input_status") not in (None, "current")]
        if stale:
            ages = [r["atr_age_sessions"] for r in stale if isinstance(r.get("atr_age_sessions"), int)]
            attention.append(insight(
                "forecasts:stale-inputs", "attention", "New forecasts are built on stale inputs",
                f"{len(stale)} of {len(recent)} forecasts logged in the last four days have inputs older than the scoring rules allow"
                + (f" (ATR up to {max(ages)} sessions old)" if ages else "") + ". They are scored apart from the headline.",
                evidence=[{"label": "Forecast journal", "kind": "file", "ref": FORECAST_JOURNAL}], verification="OPERATIONAL",
                evidence_class="operational", source_time=max(r.get("logged_at") or "" for r in stale) or None,
                factors={"urgency": 2, "operational_risk": 1}, now=now,
                next_action="Refreshing the inputs before logging changes the forecasts, so it needs the owner's approval."))
    integrity = ((fc.get("summary") or {}).get("journal_integrity") or {})
    if integrity.get("status") == "broken":
        attention.append(insight(
            "forecasts:chain-broken", "attention", "The forecast journal's hash chain is broken",
            f"An earlier forecast row changed after it was sealed (first break at line {(integrity.get('breaks') or [{}])[0].get('line')}).",
            evidence=[{"label": "Scorer summary", "kind": "file", "ref": FORECAST_SUMMARY}], verification="OPERATIONAL",
            evidence_class="operational", source_time=(fc.get("summary") or {}).get("generated_at"),
            factors={"urgency": 3, "operational_risk": 2}, now=now,
            next_action="Compare the journal with the latest backup before anything else reads it."))
    return findings, attention


COLLECTOR_REPORTS = {"ES/NQ": "reports/futures/prospective/daily_status.json",
                     "M2K shadow": "reports/futures/prospective/m2k_shadow_status.json"}
COLLECTOR_FAILURES = {"provider_failure", "error", "exception", "failed"}


def _issue_kind(text: str) -> str:
    """Classify a collector issue without ever quoting it: raw provider errors can carry request URLs."""
    t = text.lower()
    if "rate limit" in t or "429" in t:
        return "rate limited"
    if "reset" in t or "aborted" in t or "connection" in t or "timeout" in t or "timed out" in t:
        return "connection lost"
    if "missing_rth_minutes" in t or "rth_bar_count" in t:
        return "incomplete bars"
    return "other"


def collector_reports() -> dict[str, Any]:
    """Selected fields of the collector's own status reports. Issue text is classified here and never kept."""
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    out: dict[str, Any] = {}
    for name, rel in COLLECTOR_REPORTS.items():
        path = root / rel
        if not path.is_file():
            out[name] = None
            continue
        doc = json.loads(path.read_text(encoding="utf-8"))
        out[name] = {"generated_at": doc.get("generated_at"), "target_session": doc.get("target_session"),
                     "results": [{"product": r.get("product"), "session": r.get("session"), "status": r.get("status"),
                                  "issue_kinds": sorted({_issue_kind(str(i)) for i in (r.get("issues") or [])})}
                                 for r in (doc.get("new_results") or []) if isinstance(r, dict)]}
    return out


def collector_insights(reports: dict | None, now: datetime) -> list[dict]:
    """Genuine collector failures, reported apart from MNQ-C1's health gate (which treats any non-zero exit as
    expected). Warm-up rejections and a same-day session waiting for the delayed feed are expected, not failures."""
    out = []
    for name, rep in (reports or {}).items():
        if not rep:
            continue
        failed = [r for r in rep.get("results") or [] if r.get("status") in COLLECTOR_FAILURES]
        if not failed:
            continue
        what = ", ".join(sorted({f"{r.get('product') or name} {r.get('session')}" for r in failed}))
        kinds = sorted({k for r in failed for k in r.get("issue_kinds") or []}) or ["unspecified"]
        out.append(insight(
            f"collector:{name}", "attention", f"The {name} collector failed to fetch {what}",
            f"The collector's run for {_human(rep.get('target_session'))} recorded a provider failure ({', '.join(kinds)}). "
            "It retries missed sessions inside its catch-up window. MNQ-C1 only reads admitted sessions, so it waits "
            "rather than using incomplete data; its own health check flags a growing lag.",
            evidence=[{"label": f"{name} collector status", "kind": "file", "ref": COLLECTOR_REPORTS[name]}],
            verification="OPERATIONAL", evidence_class="operational", source_time=rep.get("generated_at"),
            factors={"urgency": 2, "operational_risk": 2}, now=now,
            next_action=("Keep the Mac awake and on power around 18:30 ET: a lost connection usually means it slept "
                         "during the run. Tonight's run retries the session." if "connection lost" in kinds
                         else "Nothing to do: the provider's rate limit stopped the run, and the next scheduled run resumes "
                              "from the pages already saved." if "rate limited" in kinds
                         else "Check the collector log on the Mac (masked); it retries inside its catch-up window.")))
    return out


def collector_state(collector: dict, health: dict | None, reports: dict | None) -> dict[str, Any]:
    """A completed collector process is not the same as every required session admitted.

    ATTENTION_REQUIRED: the process failed, or MNQ-C1's own collector check is not OK.
    DEGRADED: the process completed, but its latest reports record a provider failure for some session.
    HEALTHY: neither. Warm-up rejections and a same-day session waiting for the delayed feed are expected.
    """
    check_ok = next((i["level"] == "OK" for i in (health or {}).get("items", []) if i["check"] == "collector_state"), None)
    if collector.get("failed_at") or collector.get("status") == "FAILED" or check_ok is False:
        return {"state": "ATTENTION_REQUIRED", "state_reason": "the collector process failed"}
    failed = sorted({f"{r.get('product') or name} {r.get('session')}" for name, rep in (reports or {}).items() if rep
                     for r in rep.get("results") or [] if r.get("status") in COLLECTOR_FAILURES})
    if failed:
        return {"state": "DEGRADED", "state_reason": "not fetched: " + ", ".join(failed)}
    return {"state": "HEALTHY" if collector else None, "state_reason": None}


def disposition_insights(dispositions: list[dict] | None, now: datetime) -> list[dict]:
    out = []
    superseded = follow_ups(dispositions)
    for source, items in _group_dispositions(dispositions).items():
        when = max((i.get("recorded_at") or "") for i in items) or None
        age = _age_days(when, now)
        if age is None or age > NEW_WINDOW_DAYS:
            continue
        if any(i["strategy_id"] in superseded for i in items):
            continue                                   # its positive claim was followed up: the follow-up carries the news
        name = _program(source, items[0]["strategy_id"])
        counts: dict[str, int] = {}
        for i in items:
            counts[_phrase(i["status"])] = counts.get(_phrase(i["status"]), 0) + 1
        classes = {VERDICT_CLASS.get(i["status"], "no_verdict") for i in items}
        if len(items) == 1:
            headline = f"{name}: {next(iter(counts))}"
        else:
            headline = f"{name}: " + ", ".join(f"{n} {p}" for p, n in sorted(counts.items(), key=lambda kv: -kv[1]))
        tested = ", ".join(sorted(i["strategy_id"] for i in items))
        notes = [i.get("next_question") for i in items if i.get("next_question")]
        out.append(insight(f"disposition:{source}", "finding", headline,
                           f"Recorded in the research registry for {tested}. Development evidence only: no independent validation.",
                           evidence=[{"label": i["strategy_id"], "kind": "registry", "ref": i.get("event_id")} for i in items],
                           verification="RECORDED", evidence_class="development", source_time=when,
                           factors={"materiality": 2 if classes & CONCLUSIVE else 1}, now=now,
                           note=max(notes, key=len) if notes else None,
                           link={"view": "results", "key": f"program:{source}"}))
    return out


def _quiet_attention(health: dict | None, now: datetime) -> dict[str, Any] | None:
    if not health:
        return None
    n = len(health.get("items", []))
    bad = sum(i["level"] != "OK" for i in health.get("items", []))
    if bad or not health.get("run_allowed", True):
        return None
    return insight("attention:none", "attention", "Nothing needs your attention",
                   f"All {n} forward health checks pass and no decision is waiting on you.",
                   evidence=[{"label": "Forward health checks", "kind": "health", "ref": health.get("checked_at")}],
                   verification="OPERATIONAL", evidence_class="operational", source_time=health.get("checked_at"), factors={}, now=now)


def _status(src: dict, now: datetime) -> dict[str, Any]:
    fwd, health = src.get("forward") or {}, src.get("health") or {}
    progress = fwd.get("progress") or {}
    collector = fwd.get("collector") or {}
    exps = [r for r in (src.get("experiments") or []) if r.get("summary")]
    supported = sum(r["summary"]["verdict"]["verdict"] == "SUPPORTED_EDGE" and r["summary"]["status"]["label"] != "PRELIMINARY" for r in exps)
    if (fwd.get("evaluation") or {}).get("verdict") == "SUPPORTED_EDGE":
        supported += 1
    if fwd.get("status") == "WARM_UP":
        prog = {"kind": "warmup", "done": progress.get("warmup_admitted"), "of": progress.get("warmup_required"),
                "text": f"Warm-up {progress.get('warmup_admitted')} of {progress.get('warmup_required')} sessions"}
    elif fwd:
        prog = {"kind": "trades", "done": progress.get("primary_trades"), "of": progress.get("trades_for_a_verdict"),
                "text": f"{progress.get('primary_trades', 0)} of {progress.get('trades_for_a_verdict')} trades for a verdict"}
    else:
        prog = None
    primary_trades = progress.get("primary_trades")
    arm = _primary_arm(src.get("forward_performance"))
    net_cents = arm["stats"]["net_cents"] if arm and arm["stats"].get("trades") else None
    return {
        "strategy": {"name": "MNQ-C1", "description": "Prior-session sweep and reclaim, MNQ economics on NQ bars",
                     "group": fwd.get("group"), "execution": fwd.get("execution")} if fwd else None,
        "paper": {"state": fwd.get("status"), "mode_label": fwd.get("mode_label"), "kill_switch": fwd.get("kill_switch"),
                  "data": (fwd.get("data") or {}).get("kind")} if fwd else None,
        "net_pnl": {"cents": net_cents, "trades": arm["stats"]["trades"] if arm else primary_trades,
                    "note": "No forward trades yet" if net_cents is None else "Primary arm, simulated fills; descriptive until the verdict's trade count"} if fwd else None,
        "progress": prog,
        "first_evaluation_expected": fwd.get("first_evaluation_expected"),
        "collector": {"status": collector.get("status"), "target_session": collector.get("target_session"),
                      "completed_at": collector.get("completed_at"), "failed_at": collector.get("failed_at"),
                      "latest_session": fwd.get("latest_admitted_session"), "expected_session": fwd.get("expected_latest_session"),
                      "ok": next((i["level"] == "OK" for i in health.get("items", []) if i["check"] == "collector_state"), None),
                      **collector_state(collector, health, src.get("collector_reports"))} if fwd else None,
        "health": {"overall": health.get("overall"), "checks": len(health.get("items", [])),
                   "not_ok": sum(i["level"] != "OK" for i in health.get("items", [])), "checked_at": health.get("checked_at")} if health else None,
        "profitability": {"verified_profitable": supported,
                          "text": "No strategy has verified profitability yet." if not supported else f"{supported} strategy verified as profitable."},
    }


def compose(src: dict[str, Any], now: datetime | None = None) -> dict[str, Any]:
    """Pure: build the brief from gathered sources. Tests feed labelled fixtures here."""
    now = now or datetime.now(timezone.utc)
    reg = src.get("registry") or {}
    exp_findings, exp_attention = experiment_insights(src.get("experiments"), reg.get("decisions", {}), now)
    fc_findings, fc_attention = forecast_insights(src.get("forecasts"), now)
    findings = [f for f in exp_findings + disposition_insights(reg.get("dispositions"), now) + fc_findings
                if (_age_days(f["source_time"], now) or 0) <= NEW_WINDOW_DAYS]
    findings.sort(key=lambda i: -i["score"]["total"])
    attention = (health_attention(src.get("forward"), src.get("health"), now) + exp_attention + fc_attention
                 + collector_insights(src.get("collector_reports"), now))
    attention.sort(key=lambda i: -i["score"]["total"])
    now_item = forward_now(src.get("forward"), src.get("health"), now)

    learned = findings[0] if findings else None
    top_attention = attention[0] if attention else None
    attention_item = top_attention or _quiet_attention(src.get("health"), now)

    if top_attention and top_attention["severity"] in ("critical", "high"):
        lead, why = top_attention, "attention is critical or high"
    elif learned and (_age_days(learned["source_time"], now) or 1e9) <= LEAD_FINDING_DAYS:
        lead, why = learned, f"the most important verified finding of the last {LEAD_FINDING_DAYS} days"
    else:
        lead, why = now_item or attention_item, "nothing urgent and no new finding: what is happening now"

    shown = {i["id"] for i in (learned, attention_item, now_item) if i}
    discoveries = [f for f in findings if f["id"] not in shown and VERIFICATION_LEVEL[f["verification"]] >= 2][:3]
    newest = max((f["source_time"] for f in findings if f["source_time"]), default=None)
    quiet = newest is None or (_age_days(newest, now) or 0) > 3
    return {
        "schema": SCHEMA, "generated_at": now.isoformat(timespec="seconds"),
        "lead": {"id": lead["id"] if lead else None, "why": why},
        "brief": {"learned": learned, "attention": attention_item, "now": now_item},
        "discoveries": discoveries,
        "quiet": {"is_quiet": quiet, "newest_finding_at": newest,
                  "text": (f"No new verified research since {_human(newest)}." if newest else "No verified research finding in the last "
                           f"{NEW_WINDOW_DAYS} days.") if quiet else None},
        "status": _status(src, now),
        "unavailable": src.get("unavailable", []),
        "rules": {"score": SCORE_RULE, "lead": LEAD_RULE, "window_days": NEW_WINDOW_DAYS,
                  "excluded": "registrations, dataset receipts and outcomes without a disposition are never candidates",
                  "wording": "deterministic templates over recorded fields; no model is called"},
        "candidates": {"findings": len(findings), "attention": len(attention)},
    }


def brief(now: datetime | None = None) -> dict[str, Any]:
    return compose(gather_cached(), now)


# ---------------------------------------------------------------- results

def _stats(trades: int | None = None, net_cents: float | None = None, expectancy_cents: float | None = None,
           mean_net_r: float | None = None, win_rate: float | None = None, max_drawdown_cents: float | None = None,
           stress_net_cents: float | None = None, profit_factor: float | None = None) -> dict[str, Any]:
    return {"trades": trades, "net_cents": net_cents, "expectancy_cents": expectancy_cents, "mean_net_r": mean_net_r,
            "win_rate": win_rate, "max_drawdown_cents": max_drawdown_cents, "stress_net_cents": stress_net_cents,
            "profit_factor": profit_factor}


def compose_results(src: dict[str, Any]) -> dict[str, Any]:
    entries: list[dict[str, Any]] = []
    fwd = src.get("forward")
    record_rows = (src.get("record") or {}).get("rows", [])
    dev = next((r for r in record_rows if r["experiment_id"] == C1_DEVELOPMENT_ROW), None)
    indep = next((r["summary"] for r in (src.get("experiments") or []) if r.get("summary") and r["item"]["key"] == C1_INDEPENDENT_EXPERIMENT), None)

    def _exp_stats(s: dict) -> tuple[dict, str | None]:
        primary_key, primary = next(((k, t) for k, t in s["trials"].items() if t["role"] == "PRIMARY"), (None, None))
        st = primary["stats"] if primary else {}
        return _stats(st.get("trades"), st.get("net_cents"), st.get("expectancy_cents"), st.get("mean_net_r"), st.get("win_rate"),
                      st.get("max_closed_trade_drawdown_cents"), s["costs"].get("net_3_ticks_cents"), st.get("profit_factor")), primary_key

    if fwd:
        p = fwd.get("progress") or {}
        warm = fwd.get("status") == "WARM_UP"
        ev = fwd.get("evaluation") or {}
        lineage = []
        if dev:
            lineage.append({"stage": "development", "label": "Historical development", "window": dev["window"],
                            "note": "Already-studied data. Development result only.",
                            "verdict": PHRASE.get(dev["disposition"], dev["disposition"]), "verdict_class": VERDICT_CLASS.get(dev["disposition"], "no_verdict"),
                            "stats": _stats(dev["trades"], None if dev["net_usd"] is None else dev["net_usd"] * 100,
                                            None if dev["net_usd"] is None or not dev["trades"] else dev["net_usd"] * 100 / dev["trades"],
                                            None, None, None if dev["max_drawdown_usd"] is None else dev["max_drawdown_usd"] * 100,
                                            None if dev["stress_net_usd"] is None else dev["stress_net_usd"] * 100, dev["profit_factor"]),
                            "key": f"record:{dev['experiment_id']}"})
        if indep:
            st, _ = _exp_stats(indep)
            lineage.append({"stage": "independent_historical", "label": "Independent historical test", "window": " to ".join(indep["window"]),
                            "note": "Unseen data, registered in advance.", "verdict": PHRASE.get(indep["verdict"]["verdict"], indep["verdict"]["verdict"]),
                            "verdict_class": VERDICT_CLASS.get(indep["verdict"]["verdict"], "inconclusive"), "stats": st,
                            "key": f"experiment:{indep['key']}"})
        lineage.append({"stage": "forward_paper", "label": "Forward paper", "window": f"from {(fwd.get('boundary') or '')[:10]}",
                        "note": "Delayed-data forward simulation, simulated fills.",
                        "verdict": "warming up" if warm else PHRASE.get(ev.get("verdict", ""), "evaluating"), "verdict_class": "evaluating",
                        "stats": _stats(p.get("primary_trades")), "key": "forward"})
        entries.append({
            "key": "forward", "title": "MNQ-C1 forward paper test", "market": f"{fwd.get('economics')} on {fwd.get('product')} bars",
            "group": "forward", "evidence_class": "forward_paper", "mode_label": fwd.get("mode_label"),
            "verdict_class": "evaluating", "verdict_code": ev.get("verdict") or "INSUFFICIENT_EVIDENCE",
            "verdict_text": (f"Warming up: {(fwd.get('warmup') or {}).get('admitted')} of {(fwd.get('warmup') or {}).get('required')} sessions. No trades yet."
                             if warm else f"{p.get('primary_trades', 0)} of {p.get('trades_for_a_verdict')} trades needed for a verdict."),
            "verification": "OPERATIONAL", "as_of": fwd.get("latest_admitted_session"),
            "stats": _stats(p.get("primary_trades")), "window": f"from {(fwd.get('boundary') or '')[:10]} to {p.get('calendar_ends') or '—'}",
            "conclusion": fwd.get("evidence_note"), "lineage": lineage,
            "detail": {"kind": "forward"},
        })

    for row in src.get("experiments") or []:
        s = row.get("summary")
        if not s:
            entries.append({"key": f"experiment:{row['item']['key']}", "title": row["item"]["title"], "market": row["item"]["market"],
                            "group": "independent", "evidence_class": "independent_historical", "verdict_class": "evaluating",
                            "verdict_code": None, "verdict_text": "Registered, not run yet.", "verification": "UNTESTED",
                            "as_of": None, "stats": _stats(), "window": " to ".join(row["item"]["window"]), "conclusion": None,
                            "detail": {"kind": "experiment", "key": row["item"]["key"]}})
            continue
        st, trial = _exp_stats(s)
        code = s["verdict"]["verdict"]
        verified = s["status"]["verification"]["verdict"] == "VERIFIED"
        entries.append({
            "key": f"experiment:{s['key']}", "title": s["title"], "market": s["market"], "group": "independent",
            "evidence_class": "independent_historical", "verdict_class": VERDICT_CLASS.get(code, "inconclusive"), "verdict_code": code,
            "verdict_text": f"{PHRASE.get(code, code).capitalize()} ({s['verdict']['label'].replace('_', ' ').lower()}) on {s['verdict']['primary_trades']} primary trades.",
            "verification": ("VERIFIED" if verified else "RECORDED") + (f" · {s['status']['label']}" if s["status"]["label"] != "VERIFIED" else ""),
            "as_of": s["sessions"].get("last_evaluation"), "stats": st, "window": " to ".join(s["window"]),
            "conclusion": s["verdict"]["rule"], "detail": {"kind": "experiment", "key": s["key"], "trial": trial},
        })

    all_disp = (src.get("registry") or {}).get("dispositions")
    superseded = follow_ups(all_disp)

    def effective(i: dict) -> str:
        f = superseded.get(i["strategy_id"])
        return VERDICT_CLASS.get(f["status"] if f else i["status"], "no_verdict")

    for d_src, items in _group_dispositions(all_disp).items():
        latest = max(items, key=lambda i: i.get("recorded_at") or "")
        classes = [effective(i) for i in items]
        best = "promising" if "promising" in classes else ("rejected" if "rejected" in classes else (classes[0] if classes else "no_verdict"))
        notes = [i.get("next_question") for i in items if i.get("next_question")]
        entries.append({
            "key": f"program:{d_src}", "title": _program(d_src, items[0]["strategy_id"]), "market": "Gold" if "gold" in d_src.lower() else "",
            "group": "programs", "evidence_class": "development", "verdict_class": best, "verdict_code": latest["status"],
            "verdict_text": _summary_counts([_phrase(i["status"]) + (f" (later {_phrase(superseded[i['strategy_id']]['status'])})"
                                                                      if i["strategy_id"] in superseded else "") for i in items]),
            "verification": "RECORDED", "as_of": (latest.get("recorded_at") or "")[:10] or None, "stats": _stats(),
            "window": None, "conclusion": max(notes, key=len) if notes else None,
            "trials": [{"id": i["strategy_id"], "status": i["status"], "phrase": _phrase(i["status"]),
                        "verdict_class": effective(i), "recorded_at": i.get("recorded_at"),
                        "followed_up_by": ({"id": superseded[i["strategy_id"]]["strategy_id"], "status": superseded[i["strategy_id"]]["status"],
                                            "phrase": _phrase(superseded[i["strategy_id"]]["status"])} if i["strategy_id"] in superseded else None)}
                       for i in sorted(items, key=lambda i: i["strategy_id"])],
            "detail": {"kind": "program"},
        })

    current = [r for r in record_rows if r.get("current")]
    for r in current:
        net = None if r["net_usd"] is None else r["net_usd"] * 100
        entries.append({
            "key": f"record:{r['experiment_id']}", "title": f"{r['strategy']}", "market": r["market"], "group": "development",
            "evidence_class": "development", "verdict_class": VERDICT_CLASS.get(r["disposition"], "no_verdict"), "verdict_code": r["disposition"],
            "verdict_text": PHRASE.get(r["disposition"], r["disposition"].replace("_", " ").lower()).capitalize() + ".",
            "verification": r["validation"], "as_of": None,
            "stats": _stats(r["trades"], net, None if net is None or not r["trades"] else net / r["trades"], None, None,
                            None if r["max_drawdown_usd"] is None else r["max_drawdown_usd"] * 100,
                            None if r["stress_net_usd"] is None else r["stress_net_usd"] * 100, r["profit_factor"]),
            "window": r["window"], "conclusion": None, "timeframe": r["timeframe"], "family": r["family"],
            "execution_model": r["execution_model"], "stress_kind": r["stress_kind"], "trade_tier": r["trade_tier"],
            "detail": {"kind": "record", "experiment_id": r["experiment_id"]},
        })

    synthetic = next((s for s in (src.get("decision_sources") or []) if s.get("id") == "synthetic"), None)
    if synthetic:
        entries.append({"key": "synthetic", "title": "Synthetic rehearsal", "market": "Made-up prices", "group": "engineering",
                        "evidence_class": "synthetic", "verdict_class": "not_evidence", "verdict_code": None,
                        "verdict_text": "An engineering test of the real engine on made-up prices. Its figures are not shown as results.",
                        "verification": "NOT EVIDENCE", "as_of": synthetic.get("latest_session"), "stats": _stats(), "window": None,
                        "conclusion": synthetic.get("label"), "detail": {"kind": "synthetic"}})

    counted = [e for e in entries if e["group"] in ("forward", "independent", "programs", "development")]
    counts = {c: sum(e["verdict_class"] == c for e in counted) for c in ("supported", "promising", "rejected", "inconclusive", "evaluating", "no_verdict")}
    record = src.get("record") or {}
    return {
        "schema": "arca.results.v1", "entries": entries, "counts": counts,
        "record": {"source": record.get("source"), "created_at": record.get("created_at"), "current_rows": len(current),
                   "superseded_rows": len(record_rows) - len(current), "classification": record.get("classification")},
        "registrations_total": (src.get("registry") or {}).get("registrations"),
        "unavailable": src.get("unavailable", []),
        "evidence_classes": {
            "forward_paper": "Forward paper: new sessions after registration, simulated fills on delayed data.",
            "independent_historical": "Independent historical test: unseen past data, registered in advance.",
            "development": "Historical development: data already studied. Never validation.",
            "synthetic": "Synthetic: made-up prices for engineering checks. Not evidence.",
        },
        "rule": "Quoted from saved records. Nothing is re-simulated. Development profit is never described as confirmed.",
    }


def _summary_counts(phrases: list[str]) -> str:
    """["too few trades", "too few trades", "rejected"] -> "2 too few trades, 1 rejected"; a single item has no count."""
    counts: dict[str, int] = {}
    for ph in phrases:
        counts[ph] = counts.get(ph, 0) + 1
    if len(phrases) == 1:
        return phrases[0][:1].upper() + phrases[0][1:] + "."
    return ", ".join(f"{n} {ph}" for ph, n in sorted(counts.items(), key=lambda kv: -kv[1])) + "."


def _group_dispositions(dispositions: list[dict] | None) -> dict[str, list[dict]]:
    groups: dict[str, list[dict]] = {}
    for d in dispositions or []:
        groups.setdefault(d.get("source") or d["strategy_id"], []).append(d)
    return groups


def results() -> dict[str, Any]:
    return compose_results(gather_cached())
