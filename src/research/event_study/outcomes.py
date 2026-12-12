"""Outcome labelling, versioned (design §2). v2 reports what stage234 v1 folds into 'failure':
same-bar touches of both barriers (AMBIGUOUS) and no touch within the horizon (NEITHER)."""
from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd

LABEL_VERSION = "event_study_barrier_v2"
CLASSES = ("FAVORABLE_FIRST", "ADVERSE_FIRST", "SAME_BAR_AMBIGUOUS", "NEITHER", "CENSORED")


def directional_outcome_v2(frame: pd.DataFrame, index: int, direction: str, horizon: int, barrier_atr: float = 1.0) -> dict[str, Any]:
    """Same-session, same-contract bars after `index`; barriers at +/- barrier_atr x ATR14 from the event close."""
    current = frame.loc[index]
    later = frame.loc[(frame.index > index) & (frame.session_end_date == current.session_end_date)
                      & (frame.selected_contract == current.selected_contract)].head(horizon)
    atr = float(current.atr14)
    if later.empty or not math.isfinite(atr) or atr <= 0:
        return {"outcome_class": "CENSORED", "signed_return_atr": None, "mfe_atr": None, "mae_atr": None, "label_version": LABEL_VERSION}
    start, sign = float(current.close), (1 if direction == "BULLISH" else -1)
    fav = (later.high.to_numpy() - start) if sign == 1 else (start - later.low.to_numpy())
    adv = (start - later.low.to_numpy()) if sign == 1 else (later.high.to_numpy() - start)
    f_hit, a_hit = np.flatnonzero(fav >= barrier_atr * atr), np.flatnonzero(adv >= barrier_atr * atr)
    f0 = int(f_hit[0]) if len(f_hit) else math.inf
    a0 = int(a_hit[0]) if len(a_hit) else math.inf
    if f0 == a0 == math.inf:
        cls = "CENSORED" if len(later) < horizon else "NEITHER"
    elif f0 == a0:
        cls = "SAME_BAR_AMBIGUOUS"
    else:
        cls = "FAVORABLE_FIRST" if f0 < a0 else "ADVERSE_FIRST"
    return {"outcome_class": cls, "signed_return_atr": round(sign * (float(later.iloc[-1].close) - start) / atr, 8),
            "mfe_atr": round(float(fav.max() / atr), 8), "mae_atr": round(float(adv.max() / atr), 8),
            "horizon_end": str(later.iloc[-1].get("bar_end_utc", "")), "label_version": LABEL_VERSION,
            "censored": len(later) < horizon}


def from_stage234_label(label: dict[str, Any]) -> dict[str, Any]:
    """Map a saved stage234 v1 label (continuation_success bool) for reproduction. v1 cannot separate AMBIGUOUS or NEITHER
    from ADVERSE_FIRST, so reproduced studies inherit that limitation, stated in the report."""
    if label.get("censored") or label.get("continuation_success") is None:
        cls = "CENSORED"
    else:
        cls = "FAVORABLE_FIRST" if label["continuation_success"] else "ADVERSE_FIRST"
    return {"event_id": label["event_id"], "outcome_class": cls, "signed_return_atr": label.get("signed_return_atr"),
            "mfe_atr": label.get("maximum_favorable_excursion_atr"), "mae_atr": label.get("maximum_adverse_excursion_atr"),
            "label_version": "stage234_same_session_v1 (ambiguity not separable)"}
