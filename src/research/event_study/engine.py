"""Orchestration and report (design §1, §5, §6). Q1-Q5 are computed and reported separately."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from src.research.advanced_price_action.stage234_common import apply_holm, wilson
from src.research.event_study import baselines, contract, inference, spec as spec_mod

ALLOWED_EXECUTION_ENGINES = {"research_execution", "replay_resting_limit_v2"}
FOOTER = ("Descriptive statistics on {partition}. Not a trading edge unless Q5 passes the admission gates on independent data. "
          "Q2-Q4 carry no R and no expectancy.")


def summarize_group(group: pd.DataFrame, share_column: str | None = None, share_values: tuple = ()) -> dict[str, Any]:
    """Q2/Q3 for one cell. `group` has outcome_class, signed_return_atr, mfe_atr, mae_atr, session. Censored rows excluded.
    Success = FAVORABLE_FIRST among resolved rows; AMBIGUOUS and NEITHER are reported separately (v2 labels)."""
    g = group[group.outcome_class != "CENSORED"]
    n = len(g)
    succ = int((g.outcome_class == "FAVORABLE_FIRST").sum())
    out = {"events": n, "sessions": int(g.session.nunique()) if n else 0,
           "success_rate": round(succ / n, 6) if n else None, "success_rate_wilson95": wilson(succ, n),
           "mean_signed_return_atr": round(float(g.signed_return_atr.mean()), 6) if n else None,
           "mean_mfe_atr": round(float(g.mfe_atr.mean()), 6) if n else None,
           "mean_mae_atr": round(float(g.mae_atr.mean()), 6) if n else None}
    if share_column:
        out[f"{share_column}_share"] = round(float(g[share_column].isin(share_values).mean()), 6) if n else None
    return out


def _distribution(g: pd.DataFrame) -> dict[str, Any]:
    g = g[g.outcome_class != "CENSORED"]
    if g.empty:
        return {}
    x = g.signed_return_atr.astype(float).to_numpy()
    classes = g.outcome_class.value_counts(normalize=True).round(4).to_dict()
    return {"class_shares": classes, "signed_return_atr_quantiles": {q: round(float(np.quantile(x, q)), 4) for q in (.05, .25, .5, .75, .95)},
            "mean_signed_return_atr_cluster_ci95": inference.cluster_mean_ci(x, g.session.to_numpy()),
            "dependence": inference.effective_sample_size((g.outcome_class == "FAVORABLE_FIRST").to_numpy(), g.session.to_numpy())}


def _mask(features: pd.DataFrame, events: pd.DataFrame, cond: dict[str, Any]) -> pd.Series:
    vals = features[features.feature == cond["feature"]].set_index("event_id").value
    v = events.event_id.map(vals)
    op, x = cond["op"], cond.get("value")
    if op == "causal_quantile_bin":                     # expanding quantiles from strictly earlier events only
        order = events.assign(_t=events.available_at.map(contract._ts)).sort_values("_t")
        seen, keep = [], {}
        lo, hi = cond["quantile_range"]
        for eid, t in zip(order.event_id, order._t):
            val = vals.get(eid)
            earlier = [s for s, st in seen if st < t]
            if val is not None and len(earlier) >= int(cond["min_history"]):
                a, b = np.quantile(earlier, [lo, hi])
                keep[eid] = bool(a <= float(val) <= b)
            else:
                keep[eid] = False
            if val is not None:
                seen.append((float(val), t))
        return events.event_id.map(keep).fillna(False).astype(bool)
    ops = {"==": lambda a: a == x, "!=": lambda a: a != x, ">=": lambda a: a.astype(float) >= x, "<=": lambda a: a.astype(float) <= x,
           ">": lambda a: a.astype(float) > x, "<": lambda a: a.astype(float) < x, "in": lambda a: a.isin(x),
           "between": lambda a: a.astype(float).between(x[0], x[1])}
    return ops[op](v).fillna(False).astype(bool)


def run(spec: dict[str, Any], token: dict[str, Any], ledger: Path, events: pd.DataFrame, features: pd.DataFrame,
        labels: pd.DataFrame, *, controls: pd.DataFrame | None = None, trade_result: dict[str, Any] | None = None,
        out_dir: Path | None = None) -> dict[str, Any]:
    contract.validate_events(events)
    contract.validate_features(events, features)
    spec_mod.check_token(spec, token, ledger, spec_mod.table_sha(events), spec_mod.table_sha(features))
    contract.validate_labels(events, labels)                      # outcomes are read only after the token is verified
    spec_mod.mark_outcomes_read(spec, ledger)
    data = events.merge(labels, on="event_id", how="left")
    data["outcome_class"] = data.outcome_class.fillna("CENSORED")
    n_sessions = int(events.session.nunique())
    report: dict[str, Any] = {"study": spec["study"], "spec_sha256": token["spec_sha256"], "Q1_event_rate": {
        "events": len(events), "sessions": n_sessions, "events_per_session": round(len(events) / max(n_sessions, 1), 4)}}
    cells, comparisons = {"ALL": summarize_group(data)}, []
    dists = {"ALL": _distribution(data)}
    for cond in spec["conditions"]:
        m = _mask(features, events, cond)
        inside, outside = data[m.values], data[~m.values]
        cells[cond["name"]] = summarize_group(inside)
        dists[cond["name"]] = _distribution(inside)
        report["Q1_event_rate"][cond["name"]] = {"events": int(m.sum()), "share_of_events": round(float(m.mean()), 4)}
        a, b = inside[inside.outcome_class != "CENSORED"], outside[outside.outcome_class != "CENSORED"]
        for metric in ("success", "signed_return_atr"):
            aa, bb = a.copy(), b.copy()
            if metric == "success":
                aa[metric] = (aa.outcome_class == "FAVORABLE_FIRST").astype(float)
                bb[metric] = (bb.outcome_class == "FAVORABLE_FIRST").astype(float)
            c = inference.compare(aa, bb, metric)
            comparisons.append({"condition": cond["name"], "metric": metric, "baseline": "B0 complement (events without the condition)",
                                "event_count": len(aa), "baseline_count": len(bb), **c,
                                "minimum_sample_met": bool(len(aa) >= 30 and len(bb) >= 30 and not c.get("insufficient", True))})
        if len(a):
            report.setdefault("B2_sign_flip", {})[cond["name"]] = inference.sign_flip_p(
                a.signed_return_atr.astype(float).to_numpy(), a.session.to_numpy())
    if controls is not None:
        cov = baselines.validate_controls(events, controls)
        matched = controls[controls.status == "MATCHED"].copy()
        allg = data[data.outcome_class != "CENSORED"].copy()
        allg["success"] = (allg.outcome_class == "FAVORABLE_FIRST").astype(float)
        matched["success"] = (matched.outcome_class == "FAVORABLE_FIRST").astype(float)
        c = inference.compare(allg, matched, "success")
        comparisons.append({"condition": "ALL", "metric": "success", "baseline": "B1 matched controls", "event_count": len(allg),
                            "baseline_count": len(matched), **c, "control_coverage": cov["coverage"],
                            "minimum_sample_met": bool(len(allg) >= 30 and len(matched) >= 30 and not c.get("insufficient", True))})
    apply_holm(comparisons, alpha=float(spec["alpha"]))
    report["Q2_Q3_cells"] = cells
    report["Q3_distributions"] = dists
    report["Q4_comparisons"] = comparisons
    report["family_size"] = sum(c["bootstrap_sign_p"] is not None for c in comparisons)
    if trade_result and trade_result.get("engine") in ALLOWED_EXECUTION_ENGINES and trade_result.get("trades"):
        t = pd.DataFrame(trade_result["trades"])
        report["Q5_net_expectancy"] = {"engine": trade_result["engine"], "trades": len(t), "mean_net_r": round(float(t.net_r.mean()), 6),
                                       "cluster_ci95": inference.cluster_mean_ci(t.net_r.to_numpy(), t.session.to_numpy()),
                                       "fills": int(trade_result.get("fills", len(t)))}
    else:
        report["Q5_net_expectancy"] = "not computed: no trade rule run through a verified execution engine"
    report["footer"] = FOOTER.format(partition=spec.get("partition", "the declared partition"))
    if out_dir is not None:
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "event_study_report.json").write_text(json.dumps(report, indent=1, default=str))
    return report
