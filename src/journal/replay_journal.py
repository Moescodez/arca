"""
TradingView Market Replay backtest journal (Phase 13).

Manual entry / CSV import only — no TradingView connection, webhooks, or execution.
Structured records for later pattern and indicator accuracy analysis.
"""

from __future__ import annotations

import csv
import json
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Tuple, Union

Outcome = Literal["win", "loss", "breakeven"]
SOURCE_TRADINGVIEW_REPLAY = "tradingview_market_replay"

REPLAY_JOURNAL_FIELDS = [
    "ticker",
    "replay_date",
    "market_date",
    "timeframe",
    "market_phase",
    "trend_direction",
    "pattern_name",
    "pattern_direction",
    "indicators_present",
    "entry_trigger",
    "entry_price",
    "stop_price",
    "target_price",
    "exit_price",
    "outcome",
    "rr_planned",
    "rr_realized",
    "max_favorable_move",
    "max_adverse_move",
    "time_to_target",
    "false_breakout",
    "notes",
    "screenshot_path_or_url",
    "source",
]

VALID_OUTCOMES = {"win", "loss", "breakeven"}
DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")


@dataclass
class ReplayJournalEntry:
    ticker: str
    replay_date: str
    market_date: str
    timeframe: str
    market_phase: str
    trend_direction: str
    pattern_name: str
    pattern_direction: str
    indicators_present: List[str]
    entry_trigger: str
    entry_price: float
    stop_price: float
    target_price: float
    exit_price: float
    outcome: Outcome
    rr_planned: float
    rr_realized: float
    max_favorable_move: float
    max_adverse_move: float
    time_to_target: str
    false_breakout: bool
    notes: str
    screenshot_path_or_url: str
    source: str = SOURCE_TRADINGVIEW_REPLAY

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data["indicators_present"] = list(self.indicators_present)
        return data


@dataclass
class ReplayValidationError:
    row_number: int
    message: str
    raw: Optional[Dict[str, str]] = None


@dataclass
class PatternStats:
    pattern_name: str
    total: int = 0
    wins: int = 0
    losses: int = 0
    breakeven: int = 0
    avg_rr_realized: float = 0.0

    @property
    def win_rate(self) -> float:
        if self.total == 0:
            return 0.0
        return round(self.wins / self.total * 100, 2)


@dataclass
class ReplaySummaryReport:
    total_rows: int = 0
    valid_entries: int = 0
    invalid_rows: List[ReplayValidationError] = field(default_factory=list)
    outcomes: Dict[str, int] = field(default_factory=dict)
    by_pattern: Dict[str, PatternStats] = field(default_factory=dict)
    by_timeframe: Dict[str, PatternStats] = field(default_factory=dict)
    by_indicator: Dict[str, PatternStats] = field(default_factory=dict)
    average_rr_planned: float = 0.0
    average_rr_realized: float = 0.0
    best_patterns: List[str] = field(default_factory=list)
    worst_patterns: List[str] = field(default_factory=list)
    best_timeframes: List[str] = field(default_factory=list)
    top_winning_indicators: List[str] = field(default_factory=list)
    top_failing_setups: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "total_rows": self.total_rows,
            "valid_entries": self.valid_entries,
            "invalid_row_count": len(self.invalid_rows),
            "outcomes": self.outcomes,
            "average_rr_planned": self.average_rr_planned,
            "average_rr_realized": self.average_rr_realized,
            "by_pattern": {
                k: {
                    "total": v.total,
                    "wins": v.wins,
                    "losses": v.losses,
                    "breakeven": v.breakeven,
                    "win_rate_pct": v.win_rate,
                    "avg_rr_realized": v.avg_rr_realized,
                }
                for k, v in self.by_pattern.items()
            },
            "by_timeframe": {
                k: {
                    "total": v.total,
                    "wins": v.wins,
                    "losses": v.losses,
                    "win_rate_pct": v.win_rate,
                }
                for k, v in self.by_timeframe.items()
            },
            "by_indicator": {
                k: {
                    "total": v.total,
                    "wins": v.wins,
                    "losses": v.losses,
                    "win_rate_pct": v.win_rate,
                }
                for k, v in self.by_indicator.items()
            },
            "best_patterns": self.best_patterns,
            "worst_patterns": self.worst_patterns,
            "best_timeframes": self.best_timeframes,
            "top_winning_indicators": self.top_winning_indicators,
            "top_failing_setups": self.top_failing_setups,
        }


def _parse_bool(value: str) -> bool:
    text = str(value or "").strip().lower()
    if text in ("true", "1", "yes", "y"):
        return True
    if text in ("false", "0", "no", "n", ""):
        return False
    raise ValueError(f"invalid boolean: {value}")


def _parse_float(value: str, field_name: str) -> float:
    try:
        return float(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} must be numeric") from exc


def _parse_date(value: str, field_name: str) -> str:
    text = str(value or "").strip()
    if not DATE_PATTERN.match(text):
        raise ValueError(f"{field_name} must be YYYY-MM-DD")
    datetime.strptime(text, "%Y-%m-%d")
    return text


def _parse_indicators(value: str) -> List[str]:
    if not value or not str(value).strip():
        return []
    parts = [p.strip().lower() for p in str(value).split(",") if p.strip()]
    return parts


def validate_replay_row(row: Dict[str, str], *, row_number: int = 0) -> Tuple[Optional[ReplayJournalEntry], Optional[ReplayValidationError]]:
    """Validate one CSV/JSON row and return entry or error."""
    errors: List[str] = []
    data = {k: (v or "").strip() for k, v in row.items()}

    ticker = data.get("ticker", "").upper()
    if not ticker:
        errors.append("ticker is required")

    for date_field in ("replay_date", "market_date"):
        try:
            if data.get(date_field):
                _parse_date(data[date_field], date_field)
            else:
                errors.append(f"{date_field} is required")
        except ValueError as exc:
            errors.append(str(exc))

    if not data.get("timeframe"):
        errors.append("timeframe is required")
    if not data.get("pattern_name"):
        errors.append("pattern_name is required")

    outcome = data.get("outcome", "").lower()
    if outcome not in VALID_OUTCOMES:
        errors.append("outcome must be win, loss, or breakeven")

    price_fields = ("entry_price", "stop_price", "target_price", "exit_price")
    parsed_prices: Dict[str, float] = {}
    for pf in price_fields:
        try:
            if not data.get(pf):
                errors.append(f"{pf} is required")
            else:
                val = _parse_float(data[pf], pf)
                if val <= 0:
                    errors.append(f"{pf} must be positive")
                parsed_prices[pf] = val
        except ValueError as exc:
            errors.append(str(exc))

    rr_fields = ("rr_planned", "rr_realized")
    parsed_rr: Dict[str, float] = {}
    for rf in rr_fields:
        try:
            if data.get(rf) == "":
                errors.append(f"{rf} is required")
            else:
                parsed_rr[rf] = _parse_float(data[rf], rf)
        except ValueError as exc:
            errors.append(str(exc))

    move_fields = ("max_favorable_move", "max_adverse_move")
    parsed_moves: Dict[str, float] = {}
    for mf in move_fields:
        try:
            if data.get(mf) == "":
                errors.append(f"{mf} is required")
            else:
                parsed_moves[mf] = _parse_float(data[mf], mf)
        except ValueError as exc:
            errors.append(str(exc))

    try:
        false_breakout = _parse_bool(data.get("false_breakout", "false"))
    except ValueError as exc:
        errors.append(str(exc))
        false_breakout = False

    source = data.get("source") or SOURCE_TRADINGVIEW_REPLAY
    if source != SOURCE_TRADINGVIEW_REPLAY:
        errors.append(f"source must be {SOURCE_TRADINGVIEW_REPLAY}")

    if errors:
        return None, ReplayValidationError(row_number=row_number, message="; ".join(errors), raw=data)

    return ReplayJournalEntry(
        ticker=ticker,
        replay_date=_parse_date(data["replay_date"], "replay_date"),
        market_date=_parse_date(data["market_date"], "market_date"),
        timeframe=data["timeframe"],
        market_phase=data.get("market_phase", ""),
        trend_direction=data.get("trend_direction", ""),
        pattern_name=data["pattern_name"],
        pattern_direction=data.get("pattern_direction", ""),
        indicators_present=_parse_indicators(data.get("indicators_present", "")),
        entry_trigger=data.get("entry_trigger", ""),
        entry_price=parsed_prices["entry_price"],
        stop_price=parsed_prices["stop_price"],
        target_price=parsed_prices["target_price"],
        exit_price=parsed_prices["exit_price"],
        outcome=outcome,  # type: ignore[arg-type]
        rr_planned=parsed_rr["rr_planned"],
        rr_realized=parsed_rr["rr_realized"],
        max_favorable_move=parsed_moves["max_favorable_move"],
        max_adverse_move=parsed_moves["max_adverse_move"],
        time_to_target=data.get("time_to_target", ""),
        false_breakout=false_breakout,
        notes=data.get("notes", ""),
        screenshot_path_or_url=data.get("screenshot_path_or_url", ""),
        source=source,
    ), None


def import_replay_csv(path: Union[str, Path]) -> Tuple[List[ReplayJournalEntry], List[ReplayValidationError]]:
    """Read replay journal CSV and validate each row."""
    path = Path(path)
    entries: List[ReplayJournalEntry] = []
    invalid: List[ReplayValidationError] = []

    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        if reader.fieldnames is None:
            invalid.append(ReplayValidationError(row_number=0, message="CSV has no header row"))
            return entries, invalid

        missing = [col for col in REPLAY_JOURNAL_FIELDS if col not in reader.fieldnames]
        if missing:
            invalid.append(
                ReplayValidationError(
                    row_number=0,
                    message=f"Missing required columns: {', '.join(missing)}",
                )
            )
            return entries, invalid

        for idx, row in enumerate(reader, start=2):
            if not any(str(v or "").strip() for v in row.values()):
                continue
            entry, err = validate_replay_row(row, row_number=idx)
            if entry:
                entries.append(entry)
            elif err:
                invalid.append(err)

    return entries, invalid


def save_replay_json(entries: List[ReplayJournalEntry], path: Union[str, Path]) -> str:
    """Write validated entries to JSON."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "source": SOURCE_TRADINGVIEW_REPLAY,
        "generated_at": datetime.now().isoformat(),
        "entry_count": len(entries),
        "entries": [e.to_dict() for e in entries],
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    return str(path)


def _accumulate_stats(bucket: Dict[str, PatternStats], key: str, entry: ReplayJournalEntry) -> None:
    stats = bucket.setdefault(key, PatternStats(pattern_name=key))
    stats.total += 1
    if entry.outcome == "win":
        stats.wins += 1
    elif entry.outcome == "loss":
        stats.losses += 1
    else:
        stats.breakeven += 1
    stats.avg_rr_realized = round(
        ((stats.avg_rr_realized * (stats.total - 1)) + entry.rr_realized) / stats.total,
        4,
    )


def summarize_replay_entries(
    entries: List[ReplayJournalEntry],
    *,
    invalid_rows: Optional[List[ReplayValidationError]] = None,
    total_rows: Optional[int] = None,
) -> ReplaySummaryReport:
    """Build accuracy summary for replay journal entries."""
    report = ReplaySummaryReport(
        total_rows=total_rows if total_rows is not None else len(entries),
        valid_entries=len(entries),
        invalid_rows=list(invalid_rows or []),
    )

    if not entries:
        return report

    rr_planned: List[float] = []
    rr_realized: List[float] = []

    for entry in entries:
        report.outcomes[entry.outcome] = report.outcomes.get(entry.outcome, 0) + 1
        _accumulate_stats(report.by_pattern, entry.pattern_name, entry)
        _accumulate_stats(report.by_timeframe, entry.timeframe, entry)
        for indicator in entry.indicators_present or ["none"]:
            _accumulate_stats(report.by_indicator, indicator, entry)
        rr_planned.append(entry.rr_planned)
        rr_realized.append(entry.rr_realized)

    report.average_rr_planned = round(sum(rr_planned) / len(rr_planned), 4)
    report.average_rr_realized = round(sum(rr_realized) / len(rr_realized), 4)

    patterns_ranked = sorted(
        report.by_pattern.values(),
        key=lambda s: (s.win_rate, s.total),
        reverse=True,
    )
    report.best_patterns = [s.pattern_name for s in patterns_ranked if s.total >= 1][:5]
    report.worst_patterns = [
        s.pattern_name
        for s in sorted(report.by_pattern.values(), key=lambda s: (s.losses, -s.win_rate), reverse=True)
        if s.losses > 0
    ][:5]

    tf_ranked = sorted(report.by_timeframe.values(), key=lambda s: (s.win_rate, s.total), reverse=True)
    report.best_timeframes = [s.pattern_name for s in tf_ranked][:5]

    ind_ranked = sorted(
        [s for s in report.by_indicator.values() if s.pattern_name != "none"],
        key=lambda s: (s.win_rate, s.wins),
        reverse=True,
    )
    report.top_winning_indicators = [s.pattern_name for s in ind_ranked][:5]

    failing = sorted(
        report.by_pattern.values(),
        key=lambda s: (s.losses, s.total),
        reverse=True,
    )
    report.top_failing_setups = [
        f"{s.pattern_name} ({s.losses} losses / {s.total} trades)"
        for s in failing
        if s.losses > 0
    ][:5]

    return report


def format_replay_summary(report: ReplaySummaryReport) -> str:
    """Human-readable accuracy summary."""
    lines = [
        "=" * 60,
        "TRADINGVIEW REPLAY ACCURACY SUMMARY",
        "=" * 60,
        f"Valid entries: {report.valid_entries} | Invalid rows: {len(report.invalid_rows)}",
        f"Outcomes: {report.outcomes}",
        f"Average R/R planned:   {report.average_rr_planned}",
        f"Average R/R realized:  {report.average_rr_realized}",
        "",
        "Best patterns (win rate):",
    ]
    for name in report.best_patterns:
        stats = report.by_pattern[name]
        lines.append(f"  · {name}: {stats.win_rate}% ({stats.wins}/{stats.total})")

    lines.extend(["", "Best timeframes:"])
    for name in report.best_timeframes:
        stats = report.by_timeframe[name]
        lines.append(f"  · {name}: {stats.win_rate}% ({stats.wins}/{stats.total})")

    lines.extend(["", "Indicators in winning setups:"])
    for name in report.top_winning_indicators:
        stats = report.by_indicator[name]
        lines.append(f"  · {name}: {stats.win_rate}% ({stats.wins}/{stats.total})")

    lines.extend(["", "Setups that failed most often:"])
    if report.top_failing_setups:
        for item in report.top_failing_setups:
            lines.append(f"  · {item}")
    else:
        lines.append("  · (none)")

    if report.invalid_rows:
        lines.extend(["", "Invalid rows:"])
        for err in report.invalid_rows[:5]:
            lines.append(f"  · row {err.row_number}: {err.message}")

    lines.append("=" * 60)
    return "\n".join(lines)
