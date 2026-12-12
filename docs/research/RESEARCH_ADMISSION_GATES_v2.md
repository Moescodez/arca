# Research admission gates v2 (adopted 2026-11-13)

v2 supersedes [v1](RESEARCH_ADMISSION_GATES_v1.md), adopted earlier the same day and kept unchanged as the record.

**Owner's direction, 2026-11-13:**
- Correct the replication requirement.
- Separate discovery from qualification. The thresholds are qualification defaults for frequent-trading futures strategies, with justified, preregistered exceptions for materially different families.
- Preserve frozen experiments and historical verdicts.
- Get back to testing market behaviour.

**Policy and code:**
- Policy: [configs/research_admission_gates_v2.json](../../configs/research_admission_gates_v2.json).
- Evaluator: `src/research/admission_gates.py` (`signal_screen`, `qualification`, `required_replications`).
- Tests: `tests/test_admission_gates.py`.
- Registry: `ARCA-RESEARCH-ADMISSION-GATES-v2-ADOPTED-1`.

**Scope:**
- **Applies to:** strategies proposed from 2026-11-13.
- **Unchanged:** frozen evaluations (MNQ-C1 forward paper, the M2K prospective shadow, ThesisIQ forecasts) keep their frozen protocols.
- **Not retroactive:** no recorded verdict changes.

## 1. Discovery: investigate, with no numeric barrier

Any economically plausible market behaviour may be studied. A discovery study needs:
- **Mechanism:** a stated economic mechanism.
- **Registration:** registered before price data, with every trial counted.
- **Data:** reusable historical data read through its binding. Consumed windows are allowed and labelled as such.
- **Fair benchmarks:** random-entry benchmarks that are **causal**, with random entries only at or after the moment the rule could act.
- **Reporting:** outcomes in R, with the edge anatomy diagnostics (gross, fees, net, mean/SD, concentration, drawdown).

**The signal screen is a diagnostic for entry-timing rules, not a gate.**
- **Reference bar:** +0.15R at a fixed horizon. A result below it is information, not a rejection.
- **Other rule types:** mean-reversion, event-driven or path-dependent rules may declare path-appropriate measures in their spec instead of fixed horizons, such as first passage or event windows.
- **Replications:** at least **max(200, 50 × m)**, where m is the size of the whole Holm family the randomization p-values are corrected in (every signal set × horizon × test). The smallest attainable adjusted p is m / (R + 1) ≤ 0.02.

### What changed from v1, and why
v1 required 40 × (horizons × 2) replications.

| Family | Replications | Smallest adjusted p |
|---|---|---|
| One signal set with 2 horizons (m = 4), under v1 | 160 | 4/161 = 0.025 |
| The owner's reading of "40" | 40 | 4/41 = 0.098 |
| Several sets in one correction, as in screen v1 (m = 20, 200 replications) | 200 | 0.0995 |

The v1 rule counted only one set's horizons, so it under-required when several sets share one correction. v2 states the rule against the whole family and adds a floor of 200.

## 2. Qualification: before promotion to trading candidate

This applies before a validation proposal or forward paper. It covers the PRIMARY arm of a costed trial, in addition to the spec's own statistical verdict. R is stop-distance risk at entry. A missing input fails.

These are the **defaults for frequent-trading intraday futures strategies**:

| Gate | Default |
|---|---|
| Net expectancy | ≥ +0.10R a trade at the base cost |
| Cost stress | ≥ +0.05R at 3 ticks |
| Gross cushion | ≥ +0.15R before fees |
| Signal-to-noise | Mean/SD of net R ≥ 0.10 |
| Stability | Net positive in at least 75% of calendar years with 20 or more trades |
| Drawdown | ≤ one year of expected net, and inside the account's loss limit |
| Concentration | The best 5% of trades provide at most half the net |
| Frequency | At least 25 trades a year |
| Capacity | At 3 contracts, the 3-tick stress stays ≥ +0.05R, and fills need at most 1% of prior 5-minute volume |

**Exceptions for materially different families**, such as low-frequency event strategies, are allowed under three conditions:
- the replacement value and its economic justification are written into the spec before any outcome;
- the owner approves them;
- they are recorded with the result. The evaluator ignores, and reports, any exception missing these.

## 3. Independent validation

Before any trading-candidate claim, a strategy needs evidence beyond the historical data used to discover and select it: forward paper, or a window it has never touched. A pass on a consumed window is development evidence only.
