"""Reproduce saved stage-3 study outputs from their saved event and label files through the engine's own summariser
(acceptance test 4). Control rows were never saved, so control-side statistics cannot be recomputed without rebuilding the
price-feature frame; the Holm column is recomputed from the saved raw bootstrap p-values."""
from __future__ import annotations

import gzip
import json
from pathlib import Path

import pandas as pd

from src.research.advanced_price_action.stage234_common import apply_holm
from src.research.advanced_price_action.stage234_spec import build_stage234_spec
from src.research.event_study.engine import summarize_group
from src.research.event_study.outcomes import from_stage234_label


def _jsonl(path: Path) -> list[dict]:
    with gzip.open(path, "rt") as h:
        return [json.loads(x) for x in h if x.strip()]


def reproduce_stage3_summary(study_dir: Path, kind: str) -> pd.DataFrame:
    spec = build_stage234_spec()
    events = _jsonl(study_dir / "events.jsonl.gz")
    labels = {r["event_id"]: from_stage234_label(r) for r in _jsonl(study_dir / "outcome_labels.jsonl.gz")}
    rows = [{"event_id": e["event_id"], "instrument": e["instrument"], "timeframe": e["timeframe"],
             "pattern": e["evidence"]["pattern"], "session": e["evidence"]["session_end_date"],
             "volume_state": e["evidence"]["volume_state"], **{k: v for k, v in labels[e["event_id"]].items() if k != "event_id"}}
            for e in events]
    data = pd.DataFrame(rows)
    patterns = spec["stage3"]["candle_patterns"] if kind == "candles" else spec["stage3"]["chart_patterns"]
    timeframes = spec["stage3"]["timeframes_minutes"] if kind == "candles" else [5]
    out = []
    for product in spec["products"]:
        for tf in timeframes:
            for pattern in patterns:
                g = data[(data.instrument == product) & (data.timeframe == f"{tf}m") & (data.pattern == pattern)]
                s = summarize_group(g, "volume_state", ("ELEVATED_VOLUME", "EXCEPTIONAL_VOLUME"))
                out.append({"instrument": product, "timeframe": f"{tf}m", "pattern": pattern, "events": s["events"],
                            "sessions": s["sessions"], "success_rate": s["success_rate"],
                            "success_rate_wilson95": s["success_rate_wilson95"], "mean_signed_return_atr": s["mean_signed_return_atr"],
                            "mean_mfe_atr": s["mean_mfe_atr"], "mean_mae_atr": s["mean_mae_atr"],
                            "elevated_or_exceptional_share": s["volume_state_share"]})
    return pd.DataFrame(out)


def reproduce_holm(matched_csv: Path) -> pd.DataFrame:
    saved = pd.read_csv(matched_csv)
    rows = [{"bootstrap_sign_p": (None if pd.isna(p) else float(p)), "minimum_sample_met": bool(m)}
            for p, m in zip(saved.bootstrap_sign_p, saved.minimum_sample_met)]
    apply_holm(rows)
    return pd.DataFrame(rows)
