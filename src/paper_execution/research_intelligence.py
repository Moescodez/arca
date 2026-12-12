"""Arca Research Intelligence: read-only analysis of stored decision memory, producing observations and research
proposals. Research-intelligence lane only.

It never changes the strategy, its R settings, risk policy, execution model or evaluation (Phase 5 separation):
- inputs are decision-memory records and the run's own evaluation.json, read as given;
- outputs are notes and proposals; nothing here is imported by the paper engine, the forward runner or the verifier
  (tests/test_c1_decision_memory.py checks this);
- no proposal is ever classified READY FOR PREREGISTRATION automatically: that needs a human, a new versioned spec,
  and evaluation sessions C1 has not used. Ideas suggested by C1's own forward results can never be tested on them.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from statistics import mean

MIN_PATTERN_TRADES = 30          # below this no pattern is distinguishable from chance; said explicitly
CLASSES = ("OBSERVATION", "HYPOTHESIS", "READY FOR PREREGISTRATION", "INSUFFICIENT EVIDENCE", "REJECTED")
REGISTERED_ARMS = "C1 already runs registered reward arms 3/2, 2, 5/2 and 3 (1 tick), 2 at 3 ticks, and a random-entry control"


def _trades(records):
    return [r for r in records if r["learned_afterward"].get("exit_reason")]


def _group(trades, key):
    out = defaultdict(list)
    for t in trades:
        out[key(t)].append(t["learned_afterward"]["r_multiple"])
    return {k: {"trades": len(v), "mean_r": round(mean(v), 3) if v else None} for k, v in sorted(out.items(), key=lambda x: str(x[0]))}


def _warn(n: int) -> str | None:
    return (f"{n} trades: below {MIN_PATTERN_TRADES}, so no split or pattern here can be told apart from chance"
            if n < MIN_PATTERN_TRADES else None)


def analyze(records: list[dict], evaluation: dict | None = None, *, registry_trials: int | None = None) -> dict:
    trades = _trades(records)
    n = len(trades)
    accepted = [r for r in records if r["knew_then"]["decision"]["accepted"]]
    reasons = Counter()
    for r in records:
        if not r["knew_then"]["decision"]["accepted"]:
            for x in (r["knew_then"]["decision"]["reasons"] or [r["knew_then"]["decision"]["policy_reason"] or "UNSPECIFIED"]):
                reasons[str(x)] += 1
    losers = [t for t in trades if t["classification"] == "STRATEGY_LOSS"]
    winners = [t for t in trades if t["classification"] == "STRATEGY_WIN"]
    with_exc = [t for t in losers if t["observed"].get("excursions")]
    fav_first = [t for t in with_exc if (t["observed"]["excursions"]["mfe_r"] or 0) >= 1.0]
    gross = sum(abs(t["learned_afterward"]["gross_usd"]) for t in trades)
    fees = sum(t["learned_afterward"]["fees_usd"] for t in trades)
    failures = [r for r in records if not all(r["compliance"].values())]
    exec_problems = [r for r in records if r["classification"] in ("EXECUTION_PROBLEM", "DATA_INTEGRITY_ISSUE")]
    risk_events = Counter(e["rule"] for r in records for e in r["observed"]["risk_events"])
    obs = {
        "decisions": len(records), "accepted": len(accepted), "rejected": len(records) - len(accepted),
        "filled_trades": n, "not_filled": sum(r["classification"] == "NOT_FILLED" for r in records),
        "classification": dict(Counter(r["classification"] for r in records)),
        "rejection_reasons": dict(reasons.most_common()),
        "by_volatility_regime": _group(trades, lambda t: t["knew_then"]["signal"]["volatility_regime"]),
        "by_entry_hour_et": _group(trades, lambda t: (t["learned_afterward"]["entry_et"] or "")[11:13] + ":00"),
        "by_direction": _group(trades, lambda t: "long" if t["learned_afterward"]["side"] == 1 else "short"),
        "by_reward_arm": _group(trades, lambda t: t["knew_then"]["risk"]["reward_multiple"]),
        "costs": {"fees_usd": round(fees, 2), "abs_gross_usd": round(gross, 2), "fees_share_of_abs_gross": round(fees / gross, 3) if gross else None},
        "losers_reaching_plus_1r_first": {"losers_with_excursions": len(with_exc), "count": len(fav_first),
                                          "share": round(len(fav_first) / len(with_exc), 3) if with_exc else None},
        "winners_by_exit": dict(Counter(t["learned_afterward"]["exit_reason"] for t in winners)),
        "after_exit_moves": "Not computed: it needs bars after the exit, which the strategy never sees; deliberately left out",
        "risk_controls": {"compliance_failures": len(failures), "risk_events": dict(risk_events),
                          "execution_or_data_issues": len(exec_problems)},
        "random_control": (evaluation or {}).get("H2_vs_control"),
        "protocol_verdict": None if not evaluation else {"verdict": evaluation.get("verdict"), "label": evaluation.get("label"),
                                                         "primary_trades": evaluation.get("primary_trades")},
        "sample_warning": _warn(n),
    }
    return {"observations": obs, "proposals": proposals(obs, n, registry_trials),
            "rules": ["Observations describe recorded paper decisions only; they are not evidence of an edge",
                      f"Patterns need at least {MIN_PATTERN_TRADES} trades in the split before they are even described as observations",
                      "Ideas suggested by C1's own forward results cannot be tested on those results: they need a new versioned "
                      "spec, registration and evaluation sessions not yet used",
                      "Nothing here changes C1; no proposal is promoted automatically"]}


def _proposal(pid, title, observation, evidence, rationale, overlap, benefit, cost, needed, stats, experiment, worth, cls):
    assert cls in CLASSES
    return {"id": pid, "title": title, "observation": observation, "evidence": evidence, "economic_rationale": rationale,
            "overlap": overlap, "expected_benefit_and_failure": benefit, "cost_impact": cost, "information_needed": needed,
            "statistical_risks": stats, "proposed_experiment": experiment,
            "validation": "Prospective sessions after a new registration, never C1's own evaluation sessions", "worth_testing": worth,
            "classification": cls}


def proposals(obs: dict, n: int, registry_trials: int | None) -> list[dict]:
    burden = (f"Registry holds {registry_trials} registered trials; any new trial adds to the multiple-testing burden"
              if registry_trials else "Every new trial adds to the multiple-testing burden")
    small = n < MIN_PATTERN_TRADES
    out = []
    lf = obs["losers_reaching_plus_1r_first"]
    out.append(_proposal(
        "P-STOP-MGMT", "Move the stop to breakeven after +1R",
        f"{lf['count']} of {lf['losers_with_excursions']} losing trades reached +1R before the stop" if lf["losers_with_excursions"] else "No losing trades with excursions yet",
        {"trades": n, "losers_with_excursions": lf["losers_with_excursions"]},
        "If losers often run +1R first, protecting the stop could cut losses; it also cuts winners that retrace before the target",
        "Not covered by the registered arms (all keep a fixed stop)",
        "Benefit: fewer full losses. Failure: more breakeven exits on trades that would have won",
        "More exits mean more round turns: fees and slippage rise with trade count",
        "Intra-minute price order (1-minute bars cannot show whether +1R came before the stop within a minute)",
        burden + "; the observation comes from the same trades it would be judged on",
        "New versioned spec with a breakeven rule, preregistered before any forward session it is judged on",
        "only if the share is high on 30+ losses", "INSUFFICIENT EVIDENCE" if small or lf["losers_with_excursions"] < MIN_PATTERN_TRADES else "HYPOTHESIS"))
    out.append(_proposal(
        "P-LOWER-R", "A lower R target", "Per-arm results " + ", ".join(f"{k}: {v['trades']} trades" for k, v in obs["by_reward_arm"].items()),
        {"by_reward_arm": obs["by_reward_arm"]},
        "A nearer target is hit more often but pays less; whether net R improves is an empirical question",
        REGISTERED_ARMS + ": the comparison is already preregistered as secondary arms",
        "Already measured by the registered arms; read their Holm-adjusted results at the registered analysis points",
        "Same entries; exits differ", "None beyond the registered arms", "Already counted in C1's registration",
        "None: use the registered secondary arms", "no: already registered", "REJECTED"))
    reg = obs["by_volatility_regime"]
    out.append(_proposal(
        "P-NO-TRADE-REGIME", "A no-trade volatility regime",
        "Mean R by volatility regime: " + ", ".join(f"{k} {v['mean_r']} ({v['trades']})" for k, v in reg.items()) if reg else "No trades yet",
        {"by_volatility_regime": reg},
        "If losses concentrate in one volatility regime, skipping it could raise expectancy",
        "Overlaps the volatility-regime input C1 already records; filters on gold (F1 quiet days) failed independent validation",
        "Benefit: fewer losing trades. Failure: the regime split is noise and removes winners",
        "Fewer trades, lower fee total", "A regime definition fixed before looking, and enough trades per regime",
        burden + "; splitting by regime multiplies comparisons",
        "Preregistered filter spec evaluated on unseen sessions only",
        "only with 30+ trades in every regime", "INSUFFICIENT EVIDENCE" if small or any(v["trades"] < MIN_PATTERN_TRADES for v in reg.values()) else "OBSERVATION"))
    c = obs["costs"]
    out.append(_proposal(
        "P-EXECUTION-COST", "Execution model and cost drag",
        f"Fees are {c['fees_share_of_abs_gross']} of absolute gross P&L; {obs['not_filled']} accepted orders did not fill" if c["fees_share_of_abs_gross"] is not None else "No trades yet",
        {"costs": c, "not_filled": obs["not_filled"]},
        "Resting-limit entries trade fill probability against price; costs scale with trade count",
        "C1 already runs a registered 3-tick slippage arm (R2-S3) as cost stress",
        "Benefit: a more realistic cost view. Failure: optimising execution on observed fills overfits",
        "This is the cost question itself", "Fill-probability evidence beyond 1-minute bars (quotes) for a better model",
        burden, "Compare the registered 1-tick and 3-tick arms at the registered analysis points",
        "use registered arms first", "OBSERVATION" if not small else "INSUFFICIENT EVIDENCE"))
    hours = obs["by_entry_hour_et"]
    out.append(_proposal(
        "P-ENTRY-TIMING", "Entry timing within the session",
        "Mean R by entry hour: " + ", ".join(f"{k} {v['mean_r']} ({v['trades']})" for k, v in hours.items()) if hours else "No trades yet",
        {"by_entry_hour_et": hours},
        "C1 trades a prior-session sweep and reclaim; reaction speed may differ by time of day",
        "C1's entry window is frozen; any timing rule is a new strategy version",
        "Benefit: skip weak hours. Failure: hour splits are noisy and invite data mining",
        "Neutral", "Many more trades per hour bucket", burden + "; one comparison per hour bucket",
        "Preregistered window spec on unseen sessions", "unlikely", "INSUFFICIENT EVIDENCE" if small else "OBSERVATION"))
    return out
