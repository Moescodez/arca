# Research admission gates v3 (adopted 2026-11-25)

**Status:** ADOPTED 2026-11-25 by the owner ("approve gates v3 as drafted"). The text below is unchanged from the [draft](RESEARCH_ADMISSION_GATES_v3_DRAFT.md) except this header. Policy: `configs/research_admission_gates_v3.json`. Evaluator: `src/research/admission_gates_v3.py`. v2 remains in force underneath v3.
- [v2](RESEARCH_ADMISSION_GATES_v2.md) still applies in full; v3 adds to it.
- v3 applies to strategies proposed from 2026-11-25. It is not retroactive: no recorded verdict changes, and frozen evaluations keep their frozen protocols, including MNQ-C1 forward v2.

## Why v3

v2 sets economic bars, but not hurdles that rise with the number of trials. Three findings from 2026-11-25 show the gap.

1. **The bar must rise with the trial count.**
   - Arca has 821 registered trials. An estimate from the B2 store puts the effective number of independent trials at about 320 by the eigenvalue method, or about 520 by the cluster method.
   - At about 320, the deflated Sharpe of MNQ-C1's own development ledger falls from 0.54 (family count) to 0.09.
   - A gate that ignores the trial count admits luck.
2. **Selection must be tested as a process.**
   - MNQ-C1 was chosen from the trade-first micro family. That family's Hansen SPA p-value is 0.27, and no configuration survives StepM.
   - PBO is 0.16, and the in-sample best configuration has an out-of-sample Sharpe of +0.06.
3. **Specs failed on design, not markets.**
   - NOISEBAND-NQ-v1 used a risk unit that could be a few ticks wide, giving net-R SDs of 13–26. It also took its trade count from the paper and got 0.82 trades per session instead of 1.8.
   - The gold settlement-momentum idea was re-proposed although a withdrawn registration and an economic NO-GO were already on file.

## Proposed changes (in addition to v2)

| # | Stage | Rule |
|---|---|---|
| G1 | Before registration | **Precedent check:** search the registry, `docs/research`, `docs/xauusd` and study cards for the mechanism, paper and rule, and record the result in the spec. A match must be cited and the difference stated |
| G2 | Before registration | **Stable risk unit:** R's denominator must have a floor of at least 0.25 × the 14-session ATR at entry (or be a fixed volatility unit), or the spec must state results in bps. A synthetic check on the frozen code must show the R distribution has SD below 5 |
| G3 | Before registration | **Power from structure:** the expected trade count comes from an outcome-blind count on the actual bars (counts only, recorded), or from a published frequency halved. The power calculation is stored in the spec |
| G4 | Qualification | **Deflated Sharpe ≥ 0.95** at the family's effective N (B2) **and** at the programme effective estimate. Both, and the raw counts, are reported |
| G5 | Qualification | **Programme t ≥ 3.0** on the primary arm's net R (the Harvey–Liu–Zhu hurdle for a heavily searched field) |
| G6 | Qualification | **Family selection test:** when a candidate was chosen from a family of 4 or more configurations on one window, Hansen SPA p < 0.05 for the family, or the candidate is rejected by StepM at 5%. PBO ≤ 0.20 |
| G7 | Forward evaluation | **Anytime-valid monitoring:** each new forward protocol states an e-process (B5) for edge (H0: E[R] ≤ 0, reject at W ≥ 20) and for futility (H0: E[R] ≥ +0.10R, reject at W' ≥ 20), with its loss and gain bounds in R. This allows early stopping without inflating error |
| G8 | Any funded-account claim | **Pass rates are reported next to the zero-edge baseline** (B6), on an out-of-sample or forward ledger only. A claim needs the pass rate minus the baseline ≥ 0.15 at the chosen risk |

## What does not change

- **Discovery** keeps no numeric barrier.
- **v2's economics stay:** ≥ +0.10R net, ≥ +0.05R at 3 ticks, ≥ +0.15R gross, stability, drawdown, concentration, frequency and capacity.
- **Independent validation** still comes before any trading-candidate claim.

## Evidence used

- `reports/research/measurement_v1/REPORT.json`, read-only;
- [RESULT_v1.md](noise_band/RESULT_v1.md);
- [gold desk check](gold_settle_conditional/DESK_CHECK_v1.md).

**Limitations of the evidence:**
- The B1 store holds 117 primary series against 821 registrations.
- The effective-N figure for the programme is a scaled estimate, not a measurement.
- Thresholds G2, G5 and G8 are judgement calls set before any candidate is evaluated against them.

**Approval line:** "approve gates v3 as drafted", or name the rules to change.
