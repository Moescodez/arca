# Scoring

## Phase 2 — Rules grader (official)

**`RulesGrader`** (`src/scoring/rules_grader.py`)

Aligned with `strategy/rules.md`. Evaluation order:

1. Primary trend  
2. Market phase  
3. Price action  
4. Volume confirmation  
5. Risk / invalidation  

Grades: **A**, **B**, **C**, **No Trade**

```python
from src.scoring import get_rules_grader
from src.processors.indicators import IndicatorEngine

df = fetcher.get_data("SOXL", "3mo", "1d")
indicators = IndicatorEngine().calculate(df, "SOXL", "1D")
result = get_rules_grader().grade(indicators)
print(result.setup_grade, result.reasons)
print(result.to_dict())
```

## Phase 1 — Legacy scorer (isolated)

**`LegacySetupScorer`** (`src/processors/setup_scorer.py`)

- Weighted indicator score → A+ / A / B / C / D
- Still used by daily scan and backtest until Phase 3 wiring
- **Not** aligned with `strategy/rules.md`

```python
from src.scoring import get_legacy_scorer

scorer = get_legacy_scorer()
```

## Tests

```bash
python -m pytest tests/test_rules_grader.py -q
```
