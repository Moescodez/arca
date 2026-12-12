"""
Phase 16 — Multi-universe opportunity scanner orchestrator.

Wraps DailyScanner, enriches records with category/score/grouping, exports tabbed output.
"""

from __future__ import annotations

from pathlib import Path
from pathlib import Path
from typing import Dict, List, Optional

import time

from configs.branding import ENGINE_NAME, ENGINE_TAGLINE
from configs.opportunity_universes import (
    OpportunityUniverse,
    all_opportunity_universes,
    get_opportunity_universe,
)
from src.app.daily_scan import DailyScanner
from src.app.scan_timing import ScanSectionTimer
from src.opportunity.category_mapping import enrich_opportunity_metadata
from src.opportunity.grouping import build_grouped_opportunities, format_grouped_console
from src.opportunity.options_scoring import format_options_console_line
from src.opportunity.scoring import rank_opportunities
from src.opportunity.research_board_export import export_research_board_csv, export_research_board_json
from src.output.excel_reporter import SOXLExcelReporter


class OpportunityScanner:
    """Scan one or more opportunity universes with categorized output."""

    def __init__(
        self,
        universe: OpportunityUniverse,
        *,
        mode: str = "universe",
        verbose_console: bool = False,
        skip_news: bool = False,
        fast_mode: bool = False,
        full_cycle_id: Optional[str] = None,
        apply_cache_enrichment: bool = True,
    ):
        self.universe = universe
        self.mode = mode
        self.verbose_console = verbose_console and not fast_mode
        self.skip_news = skip_news
        self.fast_mode = fast_mode
        self.full_cycle_id = full_cycle_id
        self.apply_cache_enrichment = apply_cache_enrichment
        self.scanner = DailyScanner(
            tickers=list(universe.tickers),
            mode=f"{mode}:{universe.key}",
            verbose_console=self.verbose_console,
            skip_news=self.skip_news,
            fast_mode=fast_mode,
        )
        self.reporter = SOXLExcelReporter()

    def run(self) -> Dict:
        scan_started = time.monotonic()
        if self.fast_mode:
            news_note = "no news" if self.skip_news else "news enabled"
            print(f"⚡ Fast scan mode — {news_note}, compact console, shorter OHLCV window\n")
        print(f"\n🌐 {ENGINE_NAME.upper()} — {self.universe.label}")
        print(f"   {ENGINE_TAGLINE}")
        print(f"   Universe: {self.universe.key} | Tickers: {len(self.universe.tickers)}")
        print(f"   Category: {self.universe.default_category}\n")

        result = self.scanner.run(
            emit_legacy_summary=False,
            verbose_console=self.verbose_console,
        )
        records = result.get("journal_records") or []
        if not records:
            print("\n⚠️  No scan records produced.")
            return {
                **result,
                "grouped_opportunities": {},
                "trade_ready_opportunities": [],
                "watchlist_candidates": [],
                "blocked_interesting": [],
                "options_ideas_to_monitor": [],
                "avoid_weak_setups": [],
                "top_opportunities": [],
            }

        timer = ScanSectionTimer(enabled=True)
        enriched = []
        for record in records:
            rec = enrich_opportunity_metadata(
                dict(record),
                universe_key=self.universe.key,
                universe_label=self.universe.label,
                default_category=self.universe.default_category,
            )
            if self.apply_cache_enrichment:
                from src.data.datafill.enrichment_bridge import enrich_record_full_cycle

                rec = enrich_record_full_cycle(rec, cycle_id=self.full_cycle_id)
            enriched.append(rec)

        timer.start("analyst reports")
        ranked = rank_opportunities(enriched)
        timer.finish("analyst reports")
        grouped_payload = build_grouped_opportunities(ranked)

        for rec in ranked:
            rec.update(
                {
                    "grouped_opportunities": grouped_payload["grouped_opportunities"],
                    "trade_ready_opportunities": grouped_payload["trade_ready_opportunities"],
                    "watchlist_candidates": grouped_payload["watchlist_candidates"],
                    "blocked_interesting": grouped_payload["blocked_interesting"],
                    "options_ideas_to_monitor": grouped_payload["options_ideas_to_monitor"],
                    "avoid_weak_setups": grouped_payload["avoid_weak_setups"],
                    "top_opportunities": grouped_payload["top_opportunities"],
                }
            )

        print(format_grouped_console(grouped_payload, verbose=self.verbose_console, ranked=ranked))

        if self.verbose_console:
            options_rows = []
            for bucket in (
                "trade_ready_opportunities",
                "watchlist_candidates",
                "blocked_interesting",
                "options_ideas_to_monitor",
            ):
                for row in grouped_payload.get(bucket) or []:
                    if row.get("options_label"):
                        options_rows.append(row)
            if options_rows:
                print("\n── OPTIONS SUMMARY ──")
                for row in options_rows[:12]:
                    print(format_options_console_line(row))

        pltr_driver_summary = None
        if self.universe.key == "pltr_drivers" and ranked:
            from src.opportunity.pltr_driver_summary import (
                build_pltr_driver_summary,
                format_pltr_driver_console,
            )

            pltr_driver_summary = build_pltr_driver_summary(ranked)
            print(format_pltr_driver_console(pltr_driver_summary))

        timer.start("export")
        category_excel = self.reporter.generate_category_workbook(
            ranked,
            grouped_payload,
            universe_key=self.universe.key,
            universe_label=self.universe.label,
            pltr_driver_summary=pltr_driver_summary,
        )
        print(f"✅ Category workbook: {category_excel}")

        research_board_csv = None
        research_board_json = None
        if ranked:
            research_board_csv = export_research_board_csv(ranked)
            research_board_json = export_research_board_json(
                ranked,
                source_watchlist=result.get("watchlist_path"),
                full_cycle_id=self.full_cycle_id,
            )
            print(f"✅ Research Board CSV: {research_board_csv}")
            print(f"✅ Research Board JSON: {research_board_json}")
            from src.integrations.notion_pipeline_audit import (
                format_pipeline_audit_console,
                run_notion_pipeline_audit,
            )

            audit = run_notion_pipeline_audit(Path(research_board_csv))
            print(format_pipeline_audit_console(audit))
        timer.finish("export")

        watchlist_path = result.get("watchlist_path")
        if watchlist_path:
            self._patch_watchlist(
                watchlist_path,
                ranked,
                grouped_payload,
                pltr_driver_summary=pltr_driver_summary,
            )

        learning_payload = self._run_learning_loop(ranked)

        if ranked:
            from src.strategy.sec_coverage_summary import format_sec_coverage_console

            sec_summary = format_sec_coverage_console(ranked)
            if sec_summary:
                print(sec_summary)

        combined_timing = dict(result.get("scan_timing_elapsed") or {})
        combined_timing.update(timer.elapsed)
        timer.elapsed = combined_timing
        timer.print_summary(total_elapsed=time.monotonic() - scan_started)

        return {
            **result,
            "journal_records": ranked,
            "grouped_opportunities": grouped_payload["grouped_opportunities"],
            "trade_ready_opportunities": grouped_payload["trade_ready_opportunities"],
            "watchlist_candidates": grouped_payload["watchlist_candidates"],
            "blocked_interesting": grouped_payload["blocked_interesting"],
            "options_ideas_to_monitor": grouped_payload["options_ideas_to_monitor"],
            "avoid_weak_setups": grouped_payload["avoid_weak_setups"],
            "top_opportunities": grouped_payload["top_opportunities"],
            "category_excel_path": category_excel,
            "research_board_csv_path": research_board_csv,
            "research_board_json_path": research_board_json,
            "learning": learning_payload,
            "pltr_driver_summary": pltr_driver_summary,
        }

    def _run_learning_loop(self, ranked: List[Dict]) -> Dict:
        from src.learning.learning_loop import LearningLoop

        try:
            payload = LearningLoop().process_scan(ranked)
            if payload.get("recent_ideas"):
                print("\n💡 LEARNING LOOP (manual research review only)")
                for idea in payload["recent_ideas"][:3]:
                    print(
                        f"   · {idea.get('ticker') or idea.get('sector')} — "
                        f"{idea.get('idea_type')}: {idea.get('recommended_next_action')}"
                    )
            return payload
        except Exception as exc:
            return {"error": str(exc)}

    def _patch_watchlist(
        self,
        path: str,
        records: List[Dict],
        grouped_payload: Dict,
        *,
        pltr_driver_summary: Optional[Dict] = None,
    ) -> None:
        import json
        from pathlib import Path

        p = Path(path)
        if not p.exists():
            return
        data = json.loads(p.read_text(encoding="utf-8"))
        data["watchlist"] = records
        data["grouped_opportunities"] = grouped_payload["grouped_opportunities"]
        data["trade_ready_opportunities"] = grouped_payload["trade_ready_opportunities"]
        data["watchlist_candidates"] = grouped_payload["watchlist_candidates"]
        data["blocked_interesting"] = grouped_payload["blocked_interesting"]
        data["options_ideas_to_monitor"] = grouped_payload["options_ideas_to_monitor"]
        data["avoid_weak_setups"] = grouped_payload["avoid_weak_setups"]
        data["top_opportunities"] = grouped_payload["top_opportunities"]
        data["universe"] = self.universe.key
        data["universe_label"] = self.universe.label
        if pltr_driver_summary is not None:
            data["pltr_driver_summary"] = pltr_driver_summary
        p.write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")


def scan_opportunity_universe(
    universe_key: str,
    *,
    custom_tickers: Optional[List[str]] = None,
    verbose_console: bool = False,
    skip_news: bool = False,
    fast_mode: bool = False,
    full_cycle_id: Optional[str] = None,
    apply_cache_enrichment: bool = True,
) -> Dict:
    universe = get_opportunity_universe(universe_key, custom_tickers=custom_tickers)
    return OpportunityScanner(
        universe,
        verbose_console=verbose_console,
        skip_news=skip_news,
        fast_mode=fast_mode,
        full_cycle_id=full_cycle_id,
        apply_cache_enrichment=apply_cache_enrichment,
    ).run()


def scan_default_opportunities(**kwargs) -> Dict:
    """Default broad opportunity scan (Phase A primary command)."""
    return scan_opportunity_universe("opportunity_scan", **kwargs)


def scan_all_opportunity_universes(*, verbose_console: bool = False) -> Dict:
    """Run all predefined universes (excluding custom) and merge categorized output."""
    all_records: List[Dict] = []
    per_universe: Dict[str, Dict] = {}

    for universe in all_opportunity_universes(exclude_custom=True):
        print(f"\n{'#' * 60}\n# ALL-UNIVERSE PASS: {universe.label}\n{'#' * 60}")
        scanner = OpportunityScanner(universe, verbose_console=verbose_console)
        result = scanner.run()
        per_universe[universe.key] = {
            "tickers_scanned": len(universe.tickers),
            "records": len(result.get("journal_records") or []),
        }
        for rec in result.get("journal_records") or []:
            if not any(r.get("ticker") == rec.get("ticker") and r.get("universe") == rec.get("universe") for r in all_records):
                all_records.append(rec)

    ranked = rank_opportunities(all_records)
    grouped_payload = build_grouped_opportunities(ranked)
    print("\n" + format_grouped_console(grouped_payload, verbose=verbose_console, ranked=ranked))

    reporter = SOXLExcelReporter()
    excel_path = reporter.generate_category_workbook(
        ranked,
        grouped_payload,
        universe_key="all_universes",
        universe_label="All Universes",
    )
    print(f"✅ Combined category workbook: {excel_path}")

    research_board_csv = None
    if ranked:
        research_board_csv = export_research_board_csv(ranked)
        print(f"✅ Research Board CSV: {research_board_csv}")

    return {
        "journal_records": ranked,
        "grouped_opportunities": grouped_payload["grouped_opportunities"],
        "trade_ready_opportunities": grouped_payload["trade_ready_opportunities"],
        "watchlist_candidates": grouped_payload["watchlist_candidates"],
        "blocked_interesting": grouped_payload["blocked_interesting"],
        "avoid_weak_setups": grouped_payload["avoid_weak_setups"],
        "top_opportunities": grouped_payload["top_opportunities"],
        "per_universe": per_universe,
        "category_excel_path": excel_path,
        "research_board_csv_path": research_board_csv,
    }
