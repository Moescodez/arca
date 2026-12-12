# Deflated Sharpe Ratio: method and limitations

**Status:** built 2026-11-24 at the owner's request (advisor item 5). It is reporting only. It changes no admission gate, saved result, frozen protocol or registry row. Using DSR as a gate would need a new versioned gates document and owner approval.

- Code: [`src/research/deflated_sharpe.py`](../../src/research/deflated_sharpe.py)
- Command: [`scripts/research/deflated_sharpe_report.py`](../../scripts/research/deflated_sharpe_report.py)
- Tests: [`tests/test_deflated_sharpe.py`](../../tests/test_deflated_sharpe.py) (6)

## What it answers

The question is whether a strategy's Sharpe ratio is higher than the best Sharpe you would expect by luck after trying N strategies with no edge.

DSR is the Probabilistic Sharpe Ratio measured against that expected maximum. It also allows for skewness and fat tails (Bailey and López de Prado, 2014).

| Quantity | Formula (per observation) |
|---|---|
| Sharpe estimate SR | mean / sample sd of the returns (per trade in R, or per period) |
| Standard error | sqrt((1 − γ₃·SR + (γ₄ − 1)/4 · SR²) / (n − 1)); γ₃ is skew, γ₄ is non-excess kurtosis |
| PSR(SR*) | Φ((SR − SR*) / standard error) |
| Expected maximum from noise SR*₀ | sqrt(V) · [(1 − γ)·Φ⁻¹(1 − 1/N) + γ·Φ⁻¹(1 − 1/(N·e))], γ = 0.5772 (Euler–Mascheroni); 0 when N = 1 |
| DSR | PSR(SR*₀) |
| Minimum track record | 1 + (1 − γ₃·SR + (γ₄ − 1)/4·SR²) · (z₀.₉₅ / (SR − SR*₀))² observations |

Sharpe is never annualised here. The sample size n and SR use the same unit, which avoids the usual √252 mix-ups with trade-level data.

## Trial count N (the main judgement)

| Basis | How it is counted | Use |
|---|---|---|
| **Family** | Registered trials in the study's own family, taken from its registration or disposition records. The caller passes it (`--family-trials`) | Primary figure. Closest to the trials that actually competed for this result |
| **Programme upper bound** | `registry_multiple_testing()["registered_trials"]`, read only (`--programme`) | Upper bound. Treats every Arca trial as competing, which overstates the effective N |
| **Effective N** | Not estimated | Trials share instruments, periods and rules, so they are correlated. The true effective N lies between the family count and the programme count. Clustering trials by return correlation (López de Prado 2018) would estimate it, but needs every trial's return series, and many older trials did not save one |

Rules:

- Always report DSR at the family count and at the programme count, and name the count used.
- Never choose N after seeing the DSR.
- Count trials that were run but not registered (TradingView prototypes, screens) in the family if they shaped the rule. Where they cannot be counted, say so. A DSR that leaves them out is optimistic.

## Cross-trial Sharpe variance V

V is the spread of Sharpe ratios across the N trials. Arca rarely has every trial's Sharpe on the same basis.

When `--sr-variance` is not given, the module uses the variance expected under the null, 1/(n − 1). The output says so (`sr_variance_assumed_null: true`). This is a stated assumption, not a measurement.

When trials differ in sample size or unit, a measured V is not comparable and must not be mixed.

## Reading the output

- **DSR ≥ 0.95:** the Sharpe is unlikely to be the best of N lucky draws. This is necessary, not sufficient. It does not replace qualification or independent validation (Research Admission Gates v2).
- **DSR < 0.95:** an edge is not established at that N. It is not proof that no edge exists.
- **Minimum track record:** the number of observations needed before the result could reach 0.95. If it exceeds the data available, the question cannot be settled with the current sample. Feed this into the power assessment required before any data purchase (advisor item 7).

## Limitations

1. Correlated trials: N is not the effective number of independent trials (see above).
2. It corrects only for recorded trials.
3. V is assumed unless measured.
4. It describes past data only. It is not a forecast and says nothing about execution, fills or capacity. Fill counts, costs and stress figures are still read separately (CLAUDE.md integrity lines).
5. Small samples: the moment estimates of skew and kurtosis are noisy below about 100 observations. Treat the figure as indicative there.
6. A one-sided test of the mean Sharpe ignores regime dependence, so a regime-specific edge can be diluted.

## Command

```
.venv/bin/python scripts/research/deflated_sharpe_report.py RETURNS_FILE --family-trials N --programme
```

`RETURNS_FILE` holds one return per line, a JSON list, or `{"returns": [...]}`. Nothing is written. Prefer per-trade R from a saved, verified ledger. Never open sealed or protected data to produce the series.
