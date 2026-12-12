"""F1 delayed out-of-sample replay: the frozen F1 model scored chronologically on forward MGC sessions.

LABEL: DELAYED OUT-OF-SAMPLE REPLAY. The data feed arrives after the 13:30 ET horizon, so forecasts are generated
after the real-world outcome exists. They are still out of sample: the model was frozen (2026-11-04) before any
forward session's outcome was collected. Every record states the simulated decision time and the actual
generation time. Nothing here claims a prediction was made before its real-world outcome.

Per session, in order: (1) build features from a market truncated to minutes starting before the simulated
08:20 ET cutoff; (2) append the FORECAST with its input hash; (3) only then build the session's full minutes and
append the OUTCOME. The outcome step refuses a session without an earlier forecast, and re-derives the input
hash from the truncated data to prove the forecast inputs excluded the horizon.
"""

from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import norm

from src.backtest.gold import f1_eval, f1_features as ff, release_calendar
from src.backtest.gold import forecast_journal as fj
from src.backtest.gold.session_engine import ET, Market, at, iso

VERSION = "GOLD-F1-DELAYED-REPLAY-v2"
# v2 (owner approved 2026-11-05) differs from v1 only in the release-day calendar: v1 used F1's frozen list, which ends
# 2026-06-10, so every forward session got ann = 0. v2 uses GOLD-RELEASE-CALENDAR-v2 (BLS schedules read 2026-11-04).
# v1 produced no forecast before it was superseded. The F1 model and coefficients are unchanged.
LABEL = "DELAYED OUT-OF-SAMPLE REPLAY"
ROOT = Path(__file__).resolve().parents[3]
PATH = ROOT / "data/research/gold_f1_delayed_replay.jsonl"


def _h(v) -> str:
    return hashlib.sha256(json.dumps(v, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def truncated(frame: pd.DataFrame, session: str) -> pd.DataFrame:
    """All earlier sessions in full, and this session only before its 08:20 ET cutoff. Later sessions dropped."""
    T = at(session, "08:20", ET)
    earlier = frame[frame.session.astype(str) < session]
    today = frame[(frame.session.astype(str) == session) & (frame.ts_ns < T)]
    return pd.concat([earlier, today], ignore_index=True)


def input_hash(frame: pd.DataFrame) -> str:
    cols = ["ts_ns", "session", "contract", "open", "high", "low", "close", "volume"]
    return hashlib.sha256(pd.util.hash_pandas_object(frame[cols].reset_index(drop=True), index=False).values.tobytes()).hexdigest()


def forecast_record(frame: pd.DataFrame, table: pd.DataFrame, session: str, coef: dict, frozen: dict, extra: dict,
                    direction_verdict: str, now: datetime | None = None):
    """Build the forecast for `session` from pre-cutoff data only. Returns (record, None) or (None, reason)."""
    cut = truncated(frame, session)
    if cut.ts_ns.max() >= at(session, "08:20", ET):
        raise ff.CausalityError("truncated frame reaches the cutoff")
    m = Market(cut, table[table.session.isin(cut.session.unique())])
    covered = [x for x in m.order if x < session and ff.horizon_stats(m, x) is not None]
    if session not in m.data:
        return None, "NO_PRE_CUTOFF_DATA"
    row, why = ff.build_row(m, session, release_calendar.announcement_days(), covered)
    if row is None:
        return None, why
    pred = {k: float(v[0]) for k, v in f1_eval.predict(coef, [row]).items()}
    p_up, mag, sd = pred["p_model"], pred["mag_model"], extra["mag_resid_sd"]
    rng = lambda v: math.exp(v) * row["p0"]
    now = now or datetime.now(timezone.utc)
    T = at(session, "08:20", ET)
    rec = {"kind": "FORECAST", "label": LABEL, "version": VERSION, "market": "MGC", "session": session,
           "simulated_decision_time": iso(T), "horizon_end": iso(at(session, "13:30", ET)), "generated_at": now.isoformat(),
           "generated_after_horizon_end": int(now.timestamp() * 1e9) >= at(session, "13:30", ET),
           "model": {"spec_sha256": frozen["spec_sha256"], "coefficients_sha256": frozen["coefficients_sha256"], "f1_direction_verdict": direction_verdict},
           "inputs": {"truncated_frame_sha256": input_hash(cut), "rows": int(len(cut)), "max_input_minute": iso(row["max_input_ts_ns"]),
                      "features": {k: row[k] for k in ff.DIRECTION_FEATURES + ff.MAGNITUDE_FEATURES}, "p0": row["p0"], "atr20": row["atr20"],
                      "history_sessions": len(covered)},
           "regime": fj.regime(row, extra["dev_atr_ratio_median"]),
           "direction": {"p_up": p_up, "lean": "BULLISH" if p_up >= 0.5 else "BEARISH", "skill_status": direction_verdict},
           "magnitude": {"log_range": mag, "expected_range_price": rng(mag),
                         "interval_80_price": [rng(mag + norm.ppf(0.1) * sd), rng(mag + norm.ppf(0.9) * sd)]},
           "action": "WAIT", "action_basis": "F1 direction skill not demonstrated; frozen journal action rule",
           "baselines": {k: pred[k] for k in ("p_B1", "p_B2", "p_B3", "mag_M1", "mag_M2", "mag_M3")}}
    rec["strategist_note"] = (f"[{LABEL}] {session}, simulated 08:20 ET, generated {now.strftime('%Y-%m-%d %H:%M UTC')}. "
                              f"Expected 08:20-13:30 range {rec['magnitude']['expected_range_price']:.1f}; regime {rec['regime']}; "
                              f"direction skill {direction_verdict}, so WAIT. Experimental.")
    rec["event_id"] = _h({"kind": "FORECAST", "version": VERSION, "session": session})
    return rec, None


def outcome_record(frame: pd.DataFrame, table: pd.DataFrame, forecast: dict, now: datetime | None = None) -> dict:
    s = forecast["session"]
    if input_hash(truncated(frame, s)) != forecast["inputs"]["truncated_frame_sha256"]:
        raise RuntimeError(f"{s}: pre-cutoff data differs from what the forecast used")
    m = Market(frame[frame.session.astype(str) <= s], table)
    t = ff.targets(m, s)
    now = now or datetime.now(timezone.utc)
    base = {"kind": "OUTCOME", "label": LABEL, "version": VERSION, "session": s, "forecast_event_id": forecast["event_id"], "scored_at": now.isoformat()}
    if t is None:
        out = {**base, "status": "NO_OUTCOME_COVERAGE"}
    else:
        p, b = forecast["direction"]["p_up"], forecast["baselines"]
        out = {**base, "status": "SCORED", "y_mag": t["y_mag"], "y_dir": t["y_dir"], "realised_range_price": math.exp(t["y_mag"]) * forecast["inputs"]["p0"],
               "sq_err": {"model": (forecast["magnitude"]["log_range"] - t["y_mag"]) ** 2, **{k: (b[f"mag_{k}"] - t["y_mag"]) ** 2 for k in ("M1", "M2", "M3")}},
               "bias_log": forecast["magnitude"]["log_range"] - t["y_mag"],
               "brier": {"model": (p - t["y_dir"]) ** 2, **{k: (b[f"p_{k}"] - t["y_dir"]) ** 2 for k in ("B1", "B2", "B3")}},
               "directional_hit": int((p >= 0.5) == (t["y_dir"] == 1))}
    out["event_id"] = _h({"kind": "OUTCOME", "forecast": forecast["event_id"]})
    return out


def scorecard(rows: list[dict], confirm_at: int) -> dict:
    fc = {r["event_id"]: r for r in rows if r["kind"] == "FORECAST"}
    pairs = [(fc[o["forecast_event_id"]], o) for o in rows if o["kind"] == "OUTCOME" and o["status"] == "SCORED" and o["forecast_event_id"] in fc]
    n = len(pairs)
    card = {"label": LABEL, "evaluated_sessions": n, "confirmatory_test_at": confirm_at}
    if n == 0:
        return {**card, "statement": "No forward sessions evaluated yet."}
    se_ = {k: np.array([o["sq_err"][k] for _, o in pairs]) for k in ("model", "M1", "M2", "M3")}
    br = {k: np.array([o["brier"][k] for _, o in pairs]) for k in ("model", "B1", "B2", "B3")}
    bias = np.array([o["bias_log"] for _, o in pairs])
    card.update({"magnitude_mse": {k: float(v.mean()) for k, v in se_.items()},
                 "forecast_bias_log_mean": float(bias.mean()), "forecast_bias_note": "negative = forecasts ran low",
                 "realised_over_forecast_median": float(np.median([o["realised_range_price"] / f["magnitude"]["expected_range_price"] for f, o in pairs])),
                 "by_regime": {g: {"n": len(ix), "mse_model": float(se_["model"][ix].mean()), "mse_M2": float(se_["M2"][ix].mean())}
                               for g in sorted({f["regime"] for f, _ in pairs}) for ix in [np.array([i for i, (f, _) in enumerate(pairs) if f["regime"] == g])]},
                 "direction": {"accuracy": float(np.mean([o["directional_hit"] for _, o in pairs])), "brier": {k: float(v.mean()) for k, v in br.items()}},
                 "stability_monthly_mse_ratio_model_over_M2": {mo: float(se_["model"][ix].mean() / se_["M2"][ix].mean())
                                                               for mo in sorted({f["session"][:7] for f, _ in pairs})
                                                               for ix in [np.array([i for i, (f, _) in enumerate(pairs) if f["session"][:7] == mo])]}})
    if n < confirm_at:
        card["statement"] = (f"Interim, descriptive only: {n} of {confirm_at} sessions before the preregistered test. "
                             "No claim of forward skill is made until then.")
    else:
        first = pairs[:confirm_at]
        mse = {k: np.array([o["sq_err"][k] for _, o in first]) for k in ("model", "M1", "M2", "M3")}
        dm = {b: f1_eval.dm_one_sided(mse[b], mse["model"]) for b in ("M1", "M2", "M3")}
        holm = f1_eval.holm({b: v["p_one_sided"] for b, v in dm.items()})
        ok = all(p < 0.05 for p in holm.values())
        card["confirmatory"] = {"n": confirm_at, "dm": dm, "holm": holm, "verdict": "FORWARD_MAGNITUDE_SKILL_CONFIRMED" if ok else "FORWARD_MAGNITUDE_SKILL_NOT_CONFIRMED"}
        card["statement"] = ("Forward magnitude forecasts beat all three baselines on the preregistered test." if ok
                             else "My forward magnitude forecasts have not demonstrated a statistically reliable advantage on the preregistered test.")
    return card
