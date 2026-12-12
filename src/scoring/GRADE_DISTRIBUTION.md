# Rules Grade Distribution — Analysis (Phase 8)

This document explains why the rules grader produces the grade distribution
observed in scans. It is **not** a strategy change to `strategy/rules.md`.

## How grading works

Each setup is scored on **five pillars**:

| Pillar | Requirement for "pass" |
|--------|------------------------|
| Trend | Not sideways, or sideways with strength ≥ 0.4 |
| Phase | Market phase aligns with primary trend |
| Price action | Structure confirms trend (or range for sideways) |
| Volume | `volume_confirmation == "yes"` |
| Risk | Invalidation / max loss defined |

Grades map to pillars passed (after hard No Trade gates):

| Grade | Condition |
|-------|-----------|
| **A** | All 5 pillars pass — **requires volume confirmation** |
| **B** | 4/5 pillars; volume may be `unclear` only |
| **C** | 3/5 pillars, **or** low volume (`no`) with otherwise decent alignment |
| **No Trade** | ≤2 pillars, hard conflicts, missing risk, or sideways/weak |

## Why A is rare

Grade **A** requires **volume_confirmation == "yes"**. In practice that means:

- `volume_regime == "high"`, **and**
- OBV trend matches direction (rising for bullish, falling for bearish)

Most semiconductor names spend much of the time in `normal` volume with flat or
mixed OBV → volume is `unclear`, not `yes`. That caps the grade at **B** even
when trend, phase, price action, and risk all align.

**A is working as designed** — it marks only high-conviction, volume-backed setups.

## Why B was common (pre–Phase 8)

Before Phase 8 tightening, a ticker with 4/5 pillars and **low volume** (`no`)
still received **B**. That inflated B counts because:

- Many trending names have `volume_regime == "low"` on daily bars
- Price action + phase + trend + risk could pass while volume failed

**Phase 8 change:** low volume now maps to **C**, not B.

Remaining **B** setups typically miss **only** volume confirmation (`unclear`) or
one other pillar (e.g. phase not aligned in borderline cases).

## What creates C or No Trade

**C:**

- Exactly 3/5 pillars pass
- **Or** low volume with 3–4 pillars (Phase 8)
- Bias forced to `watch`

**No Trade:**

- Price action conflicts with trend (without reversal setup)
- Actionable bias but no invalidation
- Counter-trend without reversal
- Sideways + low trend strength
- Missing OHLCV

## Missing data generosity

Previously, `data_confidence_score` could reach ~0.85 with candles + macro alone,
without sentiment, fundamentals, or earnings.

**Phase 8:** confidence is a **weighted sum** of explicit factors (candles, volume,
trend, phase, invalidation, risk plan, sentiment, macro) with a standing note that
fundamentals/earnings are not integrated. Missing sentiment **does not** inflate the score.

## Invalidation sanity (Phase 8)

Warnings are added when invalidation is:

- More than **15%** away from current price, or
- More than **4× ATR** away

Confidence earns full invalidation credit only when the level is structurally sane.

## Legacy scorer (unchanged)

The Excel legacy grader (A+/A/B/C/D) uses a separate weighted numeric model.
It remains for compatibility and is **not** the primary decision grade.
