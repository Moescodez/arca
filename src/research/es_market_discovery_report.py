"""Render the bounded Cycle-3 saved evidence without regenerating outcomes."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from src.research.es_market_discovery import OUT, ROOT, checksums, write_json


def table(frame: pd.DataFrame, columns: dict[str, str]) -> str:
    def cell(x):
        if isinstance(x, float):
            return "—" if np.isnan(x) else f"{x:.4f}"
        return str(x).replace("|", "/")
    header = "| " + " | ".join(columns.values()) + " |\n"
    header += "| " + " | ".join("---" for _ in columns) + " |\n"
    return header + "\n".join("| " + " | ".join(cell(row[k]) for k in columns) + " |" for _,row in frame.iterrows())


def plot(markets: pd.DataFrame, precursor: pd.DataFrame) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    # One preregistered level, consistently present across markets; never a
    # winner-selected curve or pooled profitability display.
    chosen = markets.loc[(markets.timeframe == "5m") & (markets.pattern == "EMA50::FAILED_BREAKOUT_RECLAIM")]
    fig, axes = plt.subplots(1,2,figsize=(14,5.5),layout="constrained")
    for i,market in enumerate(("RTY","NQ","ES")):
        row=chosen.loc[chosen.market==market].iloc[0]
        lo,hi=json.loads(row.cluster_bootstrap_ci95)
        axes[0].plot([lo*100,hi*100],[i,i],color="#586674",linewidth=2)
        axes[0].scatter(row.difference*100,i,s=60,color="#087e8b")
        axes[0].annotate(f"n={int(row.complete_pairs)}; Holm p={row.holm_adjusted_p:.3f}",
                         (row.difference*100,i),xytext=(8,10),textcoords="offset points",fontsize=9)
    axes[0].set_yticks(range(3),["RTY (different matching)","NQ","ES"])
    axes[0].set_ylim(-.2,2.35)
    axes[0].axvline(0,color="black",linewidth=.8)
    axes[0].set_xlabel("Continuation difference (percentage points), 95% CI")
    axes[0].set_title("EMA50 failed-breakout reclaim\nEach market remains separate")
    selected=precursor.loc[precursor.minimum_sample_met].copy()
    selected["magnitude"]=selected.difference.abs()
    selected=selected.sort_values("magnitude",ascending=False).head(6).iloc[::-1]
    labels=[]
    for i,(_,row) in enumerate(selected.iterrows()):
        lo,hi=json.loads(row.cluster_bootstrap_ci95)
        axes[1].plot([lo*100,hi*100],[i,i],color="#586674",linewidth=2)
        axes[1].scatter(row.difference*100,i,color="#087e8b" if row.difference>=0 else "#b44456",s=50)
        labels.append(row.predictor.replace("_"," ")+"\n"+row.direction.lower())
    axes[1].set_yticks(range(len(labels)),labels,fontsize=9)
    axes[1].axvline(0,color="black",linewidth=.8)
    axes[1].set_xlabel("+2 ATR before −1 ATR probability difference (pp)")
    axes[1].set_title("Largest ES precursor differences\nDescriptive selection; see all 26 adjusted tests")
    fig.suptitle("Development only · 2025-03-17 to 2026-01-02 · No strategy promotion")
    fig.savefig(OUT/"evidence_summary.png",dpi=160)
    plt.close(fig)


def run() -> None:
    pattern=json.loads((OUT/"pattern_summary.json").read_text())
    precursor=json.loads((OUT/"precursor_summary.json").read_text())
    comparisons=pd.read_csv(OUT/"pattern_comparisons.csv")
    pc=pd.read_csv(OUT/"precursor_comparisons.csv")
    markets=pd.read_csv(OUT/"three_market_results.csv")
    synthesis=pd.read_csv(OUT/"three_market_synthesis.csv")
    # Preserve the original derived table, but distinguish exact zero from
    # actual opposing signs in the reviewed synthesis. No outcomes change.
    for index,row in synthesis.iterrows():
        group=markets.loc[(markets.family_group==row.family) & (markets.timeframe==row.timeframe)
                          & (markets.pattern==row.pattern)]
        if row.classification=="CONFLICTING_POINT_ESTIMATES" and not (
            (group.difference>0).any() and (group.difference<0).any()
        ):
            synthesis.loc[index,"classification"]="NEUTRAL_AND_SAME_DIRECTION"
    synthesis.to_csv(OUT/"three_market_synthesis_reviewed.csv",index=False)
    trends=pd.read_csv(OUT/"trend_summary.csv")
    regimes=pd.read_csv(OUT/"pattern_regime_slices.csv")
    pe=pd.read_csv(OUT/"pattern_events.csv")
    counts=pe.groupby(["source","timeframe"]).agg(events=("event_id","size"),sessions=("session","nunique")).reset_index()
    ranked=comparisons.loc[comparisons.minimum_sample_met].assign(magnitude=lambda x:x.difference.abs()).sort_values("magnitude",ascending=False).head(12)
    opening=comparisons.loc[comparisons.pattern.str.startswith("OPENING_RANGE")]
    pr=pc.loc[pc.minimum_sample_met].assign(magnitude=lambda x:x.difference.abs()).sort_values("magnitude",ascending=False).head(12)
    similarities=synthesis.loc[synthesis.classification=="SIMILAR_POINT_ESTIMATE_DIRECTION"].sort_values(["holm_supported_markets","unadjusted_CI_supported_markets","minimum_pairs"],ascending=False)
    conflicts=synthesis.loc[synthesis.classification=="CONFLICTING_POINT_ESTIMATES"].sort_values("minimum_pairs",ascending=False)
    rare=synthesis.loc[synthesis.classification=="TOO_RARE_OR_MISSING"].sort_values("minimum_pairs")
    neutral=synthesis.loc[synthesis.classification=="NEUTRAL_AND_SAME_DIRECTION"]
    summary_cols={"family_group":"Family","timeframe":"TF","pattern":"Pattern","candidate_event_rows":"Occurrences",
                  "complete_pairs":"Pairs","event_continuation_rate":"Event p","control_continuation_rate":"Control p",
                  "difference":"Difference","cluster_bootstrap_ci95":"95% CI","holm_adjusted_p":"Holm p"}
    pcols={"predictor":"Predictor","direction":"Direction","event_count":"Events","complete_pairs":"Pairs",
           "event_probability":"Event p","control_probability":"Control p","difference":"Difference",
           "cluster_bootstrap_ci95":"95% CI","holm_adjusted_p":"Holm p"}
    plot(markets,pc)
    retr=pattern["retracement_warning_comparison"]
    states=table(pd.DataFrame([{"state":k,"count":v} for k,v in precursor["state_counts"].items()]),{"state":"State","count":"Direction rows"})
    provenance=json.loads((OUT/"prior_evidence_bindings.json").read_text())
    exec_summary=f"""# ES Cycle 3 — executive summary

ES pattern study: **{pattern['robust_associations']} associations** clear the sample and familywise Holm gates across {len(comparisons)} comparisons. The ES sample contains 199 admitted sessions and {pattern['admission']['development_rth_rows']:,} RTH one-minute bars, March 17, 2025–January 2, 2026.

The separately registered precursor study evaluates {precursor['unique_timestamps']:,} unique decision timestamps in both directions ({precursor['decision_rows']:,} direction rows), including adverse and sideways outcomes. **{precursor['robust_associations']} of 26 feature-direction comparisons** clear its minimum-sample and global Holm gates. These estimates describe development data; no executable strategy or out-of-sample predictive claim is promoted.

The focused follow-up candidates are reduced continuation after EMA50 failed-breakout reclaim across markets, and two ES-only precursor conditions: proximity to the prior-session high and high relative volume. Each remains an additional-data hypothesis; the current evidence does not justify broad pattern tuning.

Three-market synthesis contains {len(synthesis)} pattern/timeframe combinations: {len(similarities)} have same-sign point estimates and adequate samples in all three markets, {len(conflicts)} have opposing-sign point estimates, {len(neutral)} combine exact zero with a common nonzero direction, and {len(rare)} are sparse or missing in at least one market. These sign categories do not establish replication; RTY uses weaker matching and all three markets share many calendar sessions.

See [ES playbook](PLAYBOOK.md), [three-market synthesis](THREE_MARKET_SYNTHESIS.md), [precursor study](DIRECTIONAL_PRECURSORS.md), and [independent verification](INDEPENDENT_VERIFICATION.md).
"""
    (OUT/"EXECUTIVE_SUMMARY.md").write_text(exec_summary)
    playbook=f"""# ES market-behavior playbook — Cycle 3

{exec_summary.split('# ES Cycle 3 — executive summary',1)[1].split('See [ES playbook]')[0].strip()}

![Evidence summary](evidence_summary.png)

## Trends and retracements

{table(trends,{'timeframe':'TF','direction':'Direction','episodes':'Episodes','km_median_bars':'KM median bars','median_max_retracement_atr':'Median maximum retracement ATR','mean_directional_return_points':'Mean move, ES points'})}

Trend duration uses the inherited Kaplan–Meier episode definition. Raw points measure ES scale and cannot establish stronger behavior than NQ or RTY. Daily trend evidence is constrained by contract-reset EMA200 warm-up; inherited daily forward horizons cannot fit in a single session and therefore censor. Hourly samples are sparse. None of these limits was relaxed.

For 5m 30–50% retracement warnings, abnormal opposing-volume events number {retr['abnormal_opposing']['events']} with reversal probability {retr['abnormal_opposing']['reversal_rate']}; other events number {retr['not_abnormal_opposing']['events']} with reversal probability {retr['not_abnormal_opposing']['reversal_rate']}. The difference is {retr['difference']}, clustered 95% CI {retr['cluster_bootstrap_ci95']}. This standalone inherited diagnostic does not justify a strategy.

## Pattern sample and matched effects

{table(counts,{'source':'Family','timeframe':'TF','events':'Unique events','sessions':'Sessions'})}

The table below prioritizes absolute differences among sample-eligible comparisons. All registered results, including sparse/null comparisons, remain in [pattern_comparisons.csv](pattern_comparisons.csv). Differences are probabilities (multiply by 100 for percentage points), and CI means session-cluster bootstrap 95% interval. Holm p corrects within level, candlestick, or chart family.

{table(ranked,summary_cols)}

Opening-range events use full 390-minute cash sessions and exclude the four contract-roll sessions. Prior-session levels are unavailable across contract changes. EMA and VWAP interactions share the same event/control eligibility and outcome definition. All MFE/MAE values include zero at the reference close; excursions and first-hit times are in [pattern_events.csv](pattern_events.csv).

### Opening-range behavior

The study retains 1,661 opening-range level events in 187 sessions out of 195 eligible non-roll sessions; 34 detected events on roll sessions were excluded. All six opening-range comparisons remain below the adjusted evidence gate:

{table(opening,summary_cols)}

Volume-conditioned and higher-timeframe-alignment slices are retained in comparison-row JSON fields. [pattern_regime_slices.csv](pattern_regime_slices.csv) reports volatility-stratified matched effects with a separate global Holm family; {int(regimes.survives_holm_and_sample_gate.sum())} slices clear those gates. Regime differences describe conditional associations and do not identify a causal explanation.

## Scope and uncertainty

The physical source read stops at row 282,914, before filtering, warm-ups, controls, or outcomes. ES's older 50% split would also allow January 5, 2026; this cycle conservatively leaves that session unused to preserve the common January 2 boundary. Four early closes were excluded by admission. No provider refresh, strategy replay, broker operation, or sealed-data read occurred.

Controls exactly match timeframe, clock bin, trend, volume availability, and causal volatility regime, come from another session and from bars without that event family. Full same-session same-contract horizons are required. There are {pattern['complete_pattern_pairs']:,} complete pairs; {pattern['cross_third_controls']:,} controls fall in another chronological third. Consequently the inherited third summaries are descriptive event cohorts, not within-third matched estimates. Overlapping events, shared timestamps, reused controls, and accumulated earlier exploration constrain inference despite clustered intervals and Holm correction. NQ and RTY history is preserved unchanged.

No observed pattern is converted into entries, stops, targets, account suitability, or profitability. See [precursor analysis](DIRECTIONAL_PRECURSORS.md) for the separate all-timestamp directional analysis.

## Reproduction and evidence

[Reproduction instructions](REPRODUCTION.md), [pattern spec](pattern_spec.json), [pattern summary and registry receipt](pattern_summary.json), [checksums](checksums.json), and [independent verification](INDEPENDENT_VERIFICATION.md).
"""
    (OUT/"PLAYBOOK.md").write_text(playbook)
    synth_cols={"timeframe":"TF","pattern":"Pattern","minimum_pairs":"Smallest market pair count",
                "unadjusted_CI_supported_markets":"Markets with CI excluding zero","holm_supported_markets":"Markets passing Holm"}
    common=similarities.head(6)
    chosen=markets.merge(common[["timeframe","pattern"]],on=["timeframe","pattern"],how="inner")
    synthesis_text=f"""# ES, NQ and RTY — what deserves further investigation

Each market is retained separately in [three_market_results.csv](three_market_results.csv), with occurrences, complete pairs, session counts, effect, confidence interval, sample gate and adjusted p-value. [three_market_trends.csv](three_market_trends.csv) retains market-specific episode counts and ATR-normalized retracements. No pooled effect or pooled sample size is calculated.

The [reviewed synthesis](three_market_synthesis_reviewed.csv) distinguishes opposing signs from an exact-zero estimate. The original derived `three_market_synthesis.csv` is preserved: its generic nonuniform-sign category included two neutral cases, opening-range-low rejection and previous-session-high rejection. Both have negative estimates in two markets and zero in the third; neither establishes opposing outcomes.

All three markets use 199 admitted sessions over the same March 17, 2025–January 2, 2026 window. Their event and matched-pair counts differ. The clearest descriptive similarity is the 3-bar median established-trend duration for both directions on 1m and 5m in all three markets. Bullish 15m medians are also 3 bars; bearish medians are ES 4, NQ 5 and RTY 5. Hourly bearish counts are just ES 2, NQ 4 and RTY 3, so their differing hourly medians cannot support a stable market distinction.

## Similar directional effects

{table(similarities.head(12),synth_cols)}

These are same-sign point estimates, not proof of a common edge. Only an effect with an interval excluding zero and its multiplicity/sample gate cleared supplies stronger within-study evidence. The six first rows are expanded below so market counts cannot be hidden by the grouping.

{table(chosen,{'market':'Market',**summary_cols})}

## Conflicting outcomes

{table(conflicts.head(10),synth_cols)}

Opposite point estimates can arise from sampling noise. The full synthesis labels whether opposite signs are each supported by unadjusted CIs; even that does not establish an adjusted cross-market interaction test.

Concrete conflicts include 5m Double Top (ES −13.3 pp, NQ +18.2 pp, RTY +5.7 pp) and prior-session-low breakout/retest (ES +11.3 pp, NQ −18.8 pp, RTY +6.6 pp). None is Holm-supported, and no pair of markets has opposing signs each supported by an unadjusted CI. These are unresolved differences, not evidence for market-specific trading rules.

## Sparse signals

{table(rare.head(15),synth_cols)}

Sparse does not mean disproven. The event and session denominators show where additional independent development history could improve precision. No threshold or detector was tuned to increase counts.

## Volatility and regime

ES and NQ exactly match the causal ATR regime; RTY v1 did not. ES also supplies [within-regime comparisons](pattern_regime_slices.csv), with counts, confidence intervals and a separate Holm family. Changing direction between strata suggests heterogeneity worth registering prospectively; it does not prove volatility caused an effect. RTY's missing volatility matching and roll-safe prior-session handling prevent a clean three-market replication claim. Common calendar exposure further prevents treating three markets as three independent confirmations.

No ES volatility-stratified pattern slice clears its adjusted gate. There is therefore **no demonstrated regime explanation** for the cross-market pattern differences in this study. Volatility-conditioned effects in the separate precursor analysis answer a different question and must not be substituted for this null result.

## Focused research priorities

Use the same-direction rows with adequate sessions as candidates for a fixed, future data-extension protocol; retain their original directions and detectors. Give priority to effects supported in more than one market, while requiring symmetric matching before claiming replication. Conflicting, imprecise and sparse formations remain secondary. The independent precursor study may reveal simpler conditions worth examining, but it cannot rescue a failed pattern gate or certify a strategy.

The most focused pattern follow-up is **EMA50 failed-breakout reclaim**: its continuation difference is negative in ES (−7.1 pp, 269 pairs), NQ (−9.6 pp, 272) and RTY (−9.3 pp, 279). Two unadjusted CIs exclude zero, but all three Holm p-values exceed 0.05 and the ES interval crosses zero. This deserves a narrow additional-data test of reduced continuation, not a reversal strategy. ES EMA50 breakout/retest (+9.3 pp, 462 pairs, Holm p≈0.240) is weaker as a cross-market candidate because NQ is near zero with the opposite sign and RTY is near zero.

Flags, pennants and head-and-shoulders formations are too rare for strong conclusions: the smallest market samples range from 3 to 10 pairs for those families. Acquire genuinely additional authorized development history before revisiting them; do not search new thresholds in the same sample. Broad pattern optimization is not justified by these results.

The precursor study adds two narrow ES-only candidates for future data: bullish decisions within 0.5 ATR of the prior-session high had lower threshold-hit probability (−7.52 pp, 825 matched pairs, Holm p=0.156), while high relative volume had higher bullish probability (+4.25 pp, 2,635 pairs, Holm p=0.475). Both remain exploratory. Their uncertainty and lack of adjusted support take priority over the apparent effect sizes.

Prior artifact bindings: NQ comparison SHA `{provenance['NQ']['comparison_sha256']}`; RTY comparison SHA `{provenance['RTY']['comparison_sha256']}`. NQ's historical future-dated declared labels remain disclosed in its original report; no old receipt is re-certified here.
"""
    (OUT/"THREE_MARKET_SYNTHESIS.md").write_text(synthesis_text)
    precursor_text=f"""# ES directional-move precursors — separately registered exploration

The question is whether causal conditions change the probability of **+2 ATR before −1 ATR within the next 12 five-minute bars**, measured from each completed decision-bar close. Both bullish and bearish directions are tested at every eligible 09:45–15:00 ET decision close; success is never used to select predictor rows. ATR is fixed at decision time.

There are {precursor['unique_timestamps']:,} unique decision timestamps and {precursor['decision_rows']:,} correlated direction rows. The full universe includes:

{states}

Unconditional threshold-hit probability was 21.70% for bullish direction rows and 24.60% for bearish direction rows. These are horizon-limited directional probabilities, not trade win rates. The 199 sessions provide 12,736 scheduled clock timestamps; 55 fail the finite-ATR warm-up requirement, leaving 12,681 eligible timestamps. All eligible outcomes have complete horizons.

An adverse hit before the favorable threshold is an ADVERSE result. Same-bar first hits are AMBIGUOUS and counted as non-success. Neither hit is NEITHER and remains in the denominator. Full same-session same-contract horizons are required; eligibility and any censoring are explicit in [precursor_decisions.csv](precursor_decisions.csv).

## Conditional probabilities and controls

The fixed family contains 13 binary predictors, each tested bullish and bearish: completed opening-range breakout side/width; prior-session level side/proximity; separate 15m and 1h trends; volatility contraction/expansion; relative volume; and signed ATR distances to VWAP and EMA20/50/200. Unknown feature values remain missing, with exclusion counts in the comparison ledger.

Opening-range narrowness is specifically range width divided by **current** ATR <=2; it is a causal relative-width measure that can change as intraday volatility changes. It is not a fixed absolute opening-range-size category.

Matched non-event controls have the feature false, the same direction, chronological third, clock bin, volume availability, volatility regime and 15m trend, and a different session. The tested volatility dimension is omitted for volatility comparisons; trend matching is omitted for either higher-timeframe predictor. These omissions were preregistered to avoid matching away the tested condition. Controls use only known predictor values, are selected without observing outcomes, and reuse is disclosed.

{table(pr,pcols)}

All 26 tests—not just the displayed largest differences—appear in [precursor_comparisons.csv](precursor_comparisons.csv). {precursor['robust_associations']} clear the global Holm and minimum-sample gates. [precursor_matched_pairs.csv](precursor_matched_pairs.csv) binds every matched control to an actual eligible decision, permitting independent recomputation.

The smallest adjusted p-values belong to bullish proximity to the prior-session high (event probability 16.00% versus matched 23.52%, −7.52 pp; 95% CI −12.62 to −1.90 pp; 825 pairs; Holm p=0.156) and bullish high relative volume (22.69% versus 18.44%, +4.25 pp; CI +0.76 to +7.80 pp; 2,635 pairs; Holm p=0.475). Their unadjusted intervals exclude zero, but neither survives the registered 26-test correction. Both are candidates for new data, not accepted predictors. The corresponding bearish effects do not supply similar evidence.

## Interpretation

Probabilities above describe this development population. Single-feature associations do not demonstrate a calibrated forecast or incremental predictive performance on unseen data. Overlapping horizons, repeated controls and correlated long/short observations are handled at the session-cluster level but remain dependence limitations. No feature combinations, optimization, new strategy, performance backtest or profitability comparison were introduced. A positive descriptive result may justify a separately frozen future-data test; a negative conditional difference can be equally informative about an unsuitable condition.

Registration occurs after the independent ES pattern acceptance receipt. [Precursor spec](precursor_spec.json) fixes all thresholds, matching exclusions, eligible clocks and statistical decisions before precursor outcomes; [precursor summary](precursor_summary.json) binds the outcome to the registry. [Independent verification](INDEPENDENT_VERIFICATION.md) records recomputation and causal-feature checks.
"""
    (OUT/"DIRECTIONAL_PRECURSORS.md").write_text(precursor_text)
    checksums()


if __name__ == "__main__":
    run()
