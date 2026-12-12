"""
Append-only decision journal and prioritized watchlist export.

Research / decision-support only — no execution.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

from configs.branding import ENGINE_NAME, ENGINE_TAGLINE, ENGINE_VERSION, WATCHLIST_JSON_PREFIX
from src.journal.records import grade_rank
from src.journal.scan_summary import build_scan_summary


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


class DecisionLogger:
    """Write per-ticker decisions to JSONL and batch watchlists to outputs/."""

    def __init__(self, base_dir: Optional[Path] = None):
        root = Path(base_dir) if base_dir else _repo_root()
        self.outputs_dir = root / "outputs"
        from src.app.storage import runtime_path

        self.journal_dir = runtime_path(root / "logs" / "journal")  # THESIQ_LOGS_DIR moves it when set
        self.outputs_dir.mkdir(parents=True, exist_ok=True)
        self.journal_dir.mkdir(parents=True, exist_ok=True)
        self._session_id = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        self._journal_path = self.journal_dir / f"decisions_{self._session_id}.jsonl"
        self._journal_buffer: List[Dict] = []

    @property
    def journal_path(self) -> Path:
        return self._journal_path

    def append_decision(self, record: Dict) -> None:
        """Buffer one decision record (flushed once before watchlist write)."""
        entry = {
            "logged_at": datetime.now(timezone.utc).isoformat(),
            "session_id": self._session_id,
            **record,
        }
        self._journal_buffer.append(entry)

    def flush_journal(self) -> None:
        """Write buffered decisions to JSONL in a single file open."""
        if not self._journal_buffer:
            return
        with open(self._journal_path, "a", encoding="utf-8") as f:
            for entry in self._journal_buffer:
                f.write(json.dumps(entry, default=str) + "\n")
        self._journal_buffer.clear()

    def write_watchlist(
        self,
        records: List[Dict],
        *,
        mode: str = "full",
        macro_ctx: Optional[dict] = None,
        tickers_scanned: Optional[int] = None,
        scan_summary: Optional[dict] = None,
    ) -> str:
        """
        Write prioritized watchlist JSON sorted by rules grade (A first).

        Returns absolute path to the written file.
        """
        sorted_records = sorted(
            records,
            key=lambda r: (-grade_rank(r.get("setup_label", "No Trade")), r.get("ticker", "")),
        )

        summary: Dict[str, int] = {"A": 0, "B": 0, "C": 0, "No Trade": 0}
        group_summary: Dict[str, Dict[str, int]] = {}
        grouped: Dict[str, List[Dict]] = {}

        for r in sorted_records:
            label = r.get("setup_label", "No Trade")
            if label in summary:
                summary[label] += 1

            group = r.get("scan_group", "other")
            grouped.setdefault(group, []).append(r)
            group_summary.setdefault(group, {"A": 0, "B": 0, "C": 0, "No Trade": 0})
            if label in group_summary[group]:
                group_summary[group][label] += 1

        vix = float((macro_ctx or {}).get("vix", 20))
        if scan_summary is None:
            scan_summary = build_scan_summary(
                sorted_records,
                macro_ctx=macro_ctx,
                vix=vix,
                group_summary=group_summary,
            )

        group_order = [
            "primary_leveraged_etfs",
            "semiconductor_leaders",
            "market_context",
            "extended_holdings",
            "other",
            "custom",
        ]
        grouped_watchlist = {
            key: grouped[key]
            for key in group_order
            if key in grouped
        }
        for key in grouped:
            if key not in grouped_watchlist:
                grouped_watchlist[key] = grouped[key]

        payload = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "session_id": self._session_id,
            "engine": ENGINE_NAME,
            "engine_version": ENGINE_VERSION,
            "engine_tagline": ENGINE_TAGLINE,
            "mode": mode,
            "tickers_scanned": tickers_scanned or len(sorted_records),
            "macro": macro_ctx or {},
            "primary_grade": "rules",
            "legacy_grade_note": "legacy_grade fields are Excel compatibility only",
            "summary": summary,
            "group_summary": group_summary,
            "final_action": scan_summary["final_action"],
            "primary_soxl_soxs_read": scan_summary["primary_soxl_soxs_read"],
            "semiconductor_bias": scan_summary["semiconductor_bias"],
            "market_context_summary": scan_summary["market_context"],
            "top_setups": scan_summary["top_setups"],
            "blocked_interesting": scan_summary["blocked_interesting"],
            "best_valid_setups": scan_summary["best_valid_setups"],
            "blocked_ab_setups": scan_summary["blocked_ab_setups"],
            "data_warnings": scan_summary["data_warnings"],
            "risk_warnings": scan_summary["risk_warnings"],
            "accuracy_report_source": scan_summary.get("accuracy_report_source", ""),
            "backtest_report_available": scan_summary.get("backtest_report_available", False),
            "strongest_historically_supported_setup": scan_summary.get(
                "strongest_historically_supported_setup"
            ),
            "historically_weak_avoid_patterns": scan_summary.get(
                "historically_weak_avoid_patterns", []
            ),
            "setups_needing_more_sample_size": scan_summary.get(
                "setups_needing_more_sample_size", []
            ),
            "best_timeframes": scan_summary.get("best_timeframes", []),
            "best_pattern_combos": scan_summary.get("best_pattern_combos", []),
            "watchlist": sorted_records,
            "watchlist_by_group": grouped_watchlist,
            "disclaimer": "Research and decision-support only. Not live trading.",
        }

        self.flush_journal()

        filename = self.outputs_dir / f"{WATCHLIST_JSON_PREFIX}_{self._session_id}.json"
        filename.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")

        return str(filename)


def load_journal_records(journal_path: Path) -> List[Dict]:
    """Load decision records from a JSONL journal file."""
    records: List[Dict] = []
    for line in journal_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        entry.pop("logged_at", None)
        entry.pop("session_id", None)
        records.append(entry)
    return records


def recover_watchlist_from_journal(
    journal_path: Path,
    *,
    mode: str = "recovered",
) -> str:
    """Rebuild opportunity watchlist JSON from a decisions JSONL file."""
    records = load_journal_records(journal_path)
    if not records:
        raise ValueError(f"No records found in journal: {journal_path}")
    logger = DecisionLogger()
    return logger.write_watchlist(
        records,
        mode=mode,
        tickers_scanned=len(records),
    )
