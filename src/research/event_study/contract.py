"""Event, feature and label contracts with fail-closed leakage refusals (design §3)."""
from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any, Callable

import pandas as pd

from src.data_acquisition import protected

OUTCOME_NAMES = re.compile(r"(^|_)(ret|return|mfe|mae|label|outcome|success|pnl|future|forward|horizon)(_|$)", re.I)
EVENT_COLUMNS = ("event_id", "instrument", "session", "available_at")


class Refused(ValueError):
    """The engine refused its inputs. Nothing was computed."""


def _ts(value) -> pd.Timestamp:
    t = pd.Timestamp(value)
    return t if t.tzinfo else t.tz_localize("UTC")


def validate_events(events: pd.DataFrame) -> pd.DataFrame:
    missing = [c for c in EVENT_COLUMNS if c not in events.columns]
    if missing:
        raise Refused(f"event table lacks {missing}")
    if events.event_id.duplicated().any():
        raise Refused("duplicate event ids")
    for inst, sess in events[["instrument", "session"]].drop_duplicates().itertuples(index=False):
        d = date.fromisoformat(str(sess)[:10])
        try:
            protected.assert_permitted(str(inst), d, d)
        except protected.ProtectedWindow as exc:
            raise Refused(f"protected session: {exc}") from exc
    return events


def validate_features(events: pd.DataFrame, features: pd.DataFrame) -> pd.DataFrame:
    """features: one row per (event_id, feature) with value and feature_available_at."""
    need = {"event_id", "feature", "value", "feature_available_at"}
    if not need <= set(features.columns):
        raise Refused(f"feature table lacks {sorted(need - set(features.columns))}")
    named = sorted({f for f in features.feature.unique() if OUTCOME_NAMES.search(str(f))})
    if named:
        raise Refused(f"outcome-named features are refused as conditions: {named}")
    avail = events.set_index("event_id").available_at.map(_ts)
    late = features[[(_ts(t) > avail.get(e, pd.Timestamp.max.tz_localize("UTC")))
                     for e, t in zip(features.event_id, features.feature_available_at)]]
    if not late.empty:
        raise Refused(f"{len(late)} feature value(s) become available after their event (first: {late.iloc[0].feature} "
                      f"for {late.iloc[0].event_id})")
    unknown = set(features.event_id) - set(events.event_id)
    if unknown:
        raise Refused(f"features reference unknown events: {sorted(unknown)[:3]}")
    return features


def check_prefix_invariance(detector: Callable[[pd.DataFrame], pd.DataFrame], frame: pd.DataFrame, cuts: list[int],
                            time_column: str = "available_at") -> None:
    """Refuse a detector whose events up to a cut change when later bars are removed (it uses future data)."""
    full = detector(frame)
    for cut in cuts:
        end = frame.index[cut - 1]
        a = full[[_ts(t) <= _ts(end) for t in full[time_column]]].reset_index(drop=True)
        b = detector(frame.iloc[:cut])
        b = b[[_ts(t) <= _ts(end) for t in b[time_column]]].reset_index(drop=True)
        if not a.equals(b):
            raise Refused(f"detector is not prefix-invariant at cut {cut}: it uses data after the event")


def validate_labels(events: pd.DataFrame, labels: pd.DataFrame) -> pd.DataFrame:
    """labels: event_id, outcome_class (see outcomes.CLASSES), signed_return_atr, mfe_atr, mae_atr, horizon_end."""
    from src.research.event_study.outcomes import CLASSES
    if not {"event_id", "outcome_class"} <= set(labels.columns):
        raise Refused("labels need event_id and outcome_class")
    bad = set(labels.outcome_class) - set(CLASSES)
    if bad:
        raise Refused(f"unknown outcome classes {sorted(bad)}")
    if set(labels.event_id) - set(events.event_id):
        raise Refused("labels reference unknown events")
    return labels


def parse_time(value: Any) -> datetime:
    return _ts(value).to_pydatetime()
