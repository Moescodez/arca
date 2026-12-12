"""Forward-only MGC prediction journal: append-only, hash-chained, never edited.

Two event kinds. A FORECAST is written from frozen F1 models using only minutes before the 08:20 ET decision time,
and must be appended before its horizon ends (13:30 ET). An OUTCOME is appended only after the horizon ends and
links one forecast. Nothing is rewritten; a wrong record is answered by a later CORRECTION event.

The Gold Strategist text is a fixed template over the record's numbers. It cannot change a number, add a
confidence score, or alter a past record. Directional actions stay WAIT until F1 direction skill is demonstrated.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from scipy.stats import norm

from src.backtest.gold import f1_features as ff
from src.backtest.gold.session_engine import ET, at, iso

JOURNAL_VERSION = "GOLD-FORECAST-JOURNAL-v1"
ROOT = Path(__file__).resolve().parents[3]
PATH = ROOT / "data/research/gold_forecast_journal.jsonl"
ACTION_RULE = ("WAIT unless F1 direction skill is DIRECTION_SKILL_DEMONSTRATED; then LONG if p_up >= 0.60, SHORT if p_up <= 0.40, else WAIT. "
               "Frozen with the journal version")


def _hash(v) -> str:
    return hashlib.sha256(json.dumps(v, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def read(path: Path = PATH) -> list[dict]:
    rows, prev = [], "0" * 64
    if not path.exists():
        return rows
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        r = json.loads(line)
        if r["previous_checksum"] != prev or _hash({k: v for k, v in r.items() if k != "event_checksum"}) != r["event_checksum"]:
            raise RuntimeError("forecast journal chain is broken")
        rows.append(r)
        prev = r["event_checksum"]
    return rows


def _append(event: dict, path: Path = PATH) -> dict:
    rows = read(path)
    if any(r["event_id"] == event["event_id"] for r in rows):
        raise RuntimeError("duplicate journal event")
    row = {**event, "previous_checksum": rows[-1]["event_checksum"] if rows else "0" * 64}
    row["event_checksum"] = _hash(row)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as h:
        h.write(json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n")
        h.flush()
        os.fsync(h.fileno())
    return row


def regime(row: dict, dev_atr_ratio_median: float) -> str:
    vol = "high_volatility" if row["f4_atr_ratio"] >= dev_atr_ratio_median else "normal_volatility"
    trend = "up_momentum" if row["f3_prior_window_return"] > 0 else "down_momentum"
    return f"{vol}_{trend}"


def make_forecast(m, s: str, row: dict, coef: dict, frozen: dict, direction_verdict: str, mag_resid_sd: float,
                  dev_atr_ratio_median: float, data_snapshot_sha256: str, now: datetime | None = None) -> dict:
    """Build a FORECAST record from a causal feature row. Raises if inputs reach the decision time."""
    from src.backtest.gold import f1_eval
    T, horizon_end = at(s, "08:20", ET), at(s, "13:30", ET)
    if row["max_input_ts_ns"] >= T:
        raise ff.CausalityError("input at or after the decision time")
    now = now or datetime.now(timezone.utc)
    if int(now.timestamp() * 1e9) >= horizon_end:
        raise RuntimeError("too late: the horizon has ended, so this would not be a forecast")
    pred = {k: float(v[0]) for k, v in f1_eval.predict(coef, [row]).items()}
    p_up, mag = pred["p_model"], pred["mag_model"]
    lo, hi = mag + norm.ppf(0.10) * mag_resid_sd, mag + norm.ppf(0.90) * mag_resid_sd
    rng = lambda v: math.exp(v) * row["p0"]
    skilled = direction_verdict == "DIRECTION_SKILL_DEMONSTRATED"
    action = ("LONG" if p_up >= 0.60 else "SHORT" if p_up <= 0.40 else "WAIT") if skilled else "WAIT"
    d = 1 if p_up >= 0.5 else -1
    forecast = {
        "kind": "FORECAST", "mode": "PROSPECTIVE", "journal_version": JOURNAL_VERSION, "market": "MGC", "session": s,
        "decision_time": iso(T), "horizon_end": iso(horizon_end), "created_at": now.isoformat(),
        "latency_minutes_after_decision": max(0.0, (int(now.timestamp() * 1e9) - T) / 6e10),
        "model": {"spec": frozen["spec_sha256"], "coefficients": frozen["coefficients_sha256"], "f1_direction_verdict": direction_verdict},
        "information": {"max_input_minute": iso(row["max_input_ts_ns"]), "data_snapshot_sha256": data_snapshot_sha256,
                        "features": {k: row[k] for k in ff.DIRECTION_FEATURES + ff.MAGNITUDE_FEATURES}, "p0": row["p0"], "atr20": row["atr20"]},
        "regime": regime(row, dev_atr_ratio_median),
        "direction": {"p_up": p_up, "lean": "BULLISH" if d == 1 else "BEARISH", "skill_status": direction_verdict},
        "magnitude": {"log_range": mag, "expected_range_price": rng(mag), "interval_80_price": [rng(lo), rng(hi)],
                      "expected_range_usd_per_contract": rng(mag) * 10.0},
        "uncertainty": {"direction_distance_from_coin_flip": abs(p_up - 0.5), "log_range_residual_sd": mag_resid_sd},
        "invalidation": (f"Directional lean void if price trades beyond P0 {'-' if d == 1 else '+'} half the expected range "
                         f"({row['p0'] - d * rng(mag) / 2:.1f}) before 13:30 ET"),
        "action": action, "action_rule": ACTION_RULE,
        "baselines": {"p_B1": pred["p_B1"], "p_B2": pred["p_B2"], "p_B3": pred["p_B3"], "mag_M1": pred["mag_M1"], "mag_M2": pred["mag_M2"], "mag_M3": pred["mag_M3"]},
        "label": "EXPERIMENTAL: NOT VALIDATED",
    }
    forecast["strategist_note"] = strategist_text(forecast)
    forecast["event_id"] = _hash({"kind": "FORECAST", "session": s, "model": forecast["model"]})
    return forecast


def strategist_text(f: dict) -> str:
    """Fixed template. It restates the record's numbers; it adds none."""
    lo, hi = f["magnitude"]["interval_80_price"]
    return (f"{f['session']} 08:20 ET. Regime {f['regime']}. Expected 08:20-13:30 range {f['magnitude']['expected_range_price']:.1f} "
            f"(80% interval {lo:.1f} to {hi:.1f}). Directional lean {f['direction']['lean']} at p_up {f['direction']['p_up']:.2f}; "
            f"direction skill is {f['direction']['skill_status']}, so the action is {f['action']}. Experimental and not validated.")


def append_forecast(f: dict, path: Path = PATH) -> dict:
    return _append(f, path)


def append_outcome(m, forecast_row: dict, path: Path = PATH, now: datetime | None = None) -> dict:
    s = forecast_row["session"]
    now = now or datetime.now(timezone.utc)
    if int(now.timestamp() * 1e9) < at(s, "13:30", ET):
        raise RuntimeError("horizon not over")
    t = ff.targets(m, s)
    if t is None:
        out = {"status": "NO_OUTCOME_COVERAGE"}
    else:
        p = forecast_row["direction"]["p_up"]
        out = {"status": "SCORED", "y_dir": t["y_dir"], "y_mag": t["y_mag"], "range_price": math.exp(t["y_mag"]) * forecast_row["information"]["p0"],
               "brier_model": (p - t["y_dir"]) ** 2, "brier_baselines": {k: (forecast_row["baselines"][k] - t["y_dir"]) ** 2 for k in ("p_B1", "p_B2", "p_B3")},
               "sq_err_model": (forecast_row["magnitude"]["log_range"] - t["y_mag"]) ** 2,
               "sq_err_baselines": {k: (forecast_row["baselines"][k] - t["y_mag"]) ** 2 for k in ("mag_M1", "mag_M2", "mag_M3")},
               "directional_hit": int((p >= 0.5) == (t["y_dir"] == 1))}
    event = {"kind": "OUTCOME", "journal_version": JOURNAL_VERSION, "forecast_event_id": forecast_row["event_id"], "session": s,
             "created_at": now.isoformat(), **out}
    event["event_id"] = _hash({"kind": "OUTCOME", "forecast": forecast_row["event_id"]})
    return _append(event, path)


def scorecard(rows: list[dict]) -> dict:
    """Running prospective evaluation. Says plainly when no reliable advantage has been shown."""
    from src.backtest.gold import f1_eval
    pairs = [(f, o) for f in rows if f["kind"] == "FORECAST" for o in rows if o["kind"] == "OUTCOME" and o["forecast_event_id"] == f["event_id"] and o["status"] == "SCORED"]
    n = len(pairs)
    if n < 30:
        return {"n": n, "statement": f"Only {n} scored forward forecasts; no claim of skill is possible yet (minimum 30 for any test, about 620 for a 55% directional edge)."}
    sq_m = np.array([o["sq_err_model"] for _, o in pairs])
    br_m = np.array([o["brier_model"] for _, o in pairs])
    mag = {b: f1_eval.dm_one_sided(np.array([o["sq_err_baselines"][f"mag_{b}"] for _, o in pairs]), sq_m) for b in ("M1", "M2", "M3")}
    dirn = {b: f1_eval.dm_one_sided(np.array([o["brier_baselines"][f"p_{b}"] for _, o in pairs]), br_m) for b in ("B1", "B2", "B3")}
    mh, dh = f1_eval.holm({k: v["p_one_sided"] for k, v in mag.items()}), f1_eval.holm({k: v["p_one_sided"] for k, v in dirn.items()})
    say = lambda h, what: (f"Forward {what} forecasts beat all three baselines (Holm p < 0.05)." if all(p < 0.05 for p in h.values())
                           else f"My forward {what} forecasts have not demonstrated a statistically reliable advantage over simple baselines.")
    return {"n": n, "magnitude": {"dm": mag, "holm": mh, "statement": say(mh, "magnitude")},
            "direction": {"dm": dirn, "holm": dh, "hit_rate": float(np.mean([o["directional_hit"] for _, o in pairs])), "statement": say(dh, "direction")}}
