"""Phase NS1 — Notion Research Board sync tests (mocked API)."""

from __future__ import annotations

import csv
import os
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from src.integrations.notion_research_board_sync import (
    NotionSyncConfigError,
    NotionSyncTarget,
    diagnose_notion_token,
    dedupe_rows_by_ticker,
    find_latest_research_board_csv,
    load_notion_config,
    page_exists_in_database,
    page_exists_in_sync_target,
    resolve_notion_sync_target,
    resolve_notion_target,
    row_to_notion_properties,
    sync_research_board_csv,
)
from src.opportunity.research_board_export import RESEARCH_BOARD_EXPORT_COLUMNS

DATA_SOURCE_ID = "7ccd1a89-c32d-400e-95e0-177aa9bd63d7"
DATABASE_ID = "00000000000000000000000000000000"
PAGE_ID = "5b6f1271437f4a6fa498110c2bb36cb7"


def _sample_row() -> dict:
    return {
        "ticker": "PLTR",
        "universe": "custom",
        "category": "AI & Semiconductors",
        "sector": "Technology",
        "theme": "AI",
        "research_classification": "Strong Watchlist Candidate",
        "analyst_consensus": "Mixed",
        "fundamentals_label": "Good Speculative",
        "fundamentals_score": "78.5",
        "technical_grade": "B",
        "technical_score": "62.0",
        "catalyst_label": "Earnings",
        "catalyst_score": "55.0",
        "backtest_edge_label": "DEVELOPING",
        "options_label": "Needs Chain Check",
        "risk_label": "OK",
        "key_strengths": "strong foundation",
        "key_risks": "R/R weak",
        "confirmation_needed": "volume",
        "questions_to_answer_before_deciding": "Is move earnings-backed?",
        "final_research_summary": "PLTR worth watchlist research.",
        "generated_at": "2026-06-04T03:29:22+00:00",
    }


def _write_csv(path: Path, rows: list) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(RESEARCH_BOARD_EXPORT_COLUMNS))
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k, "") for k in RESEARCH_BOARD_EXPORT_COLUMNS})


def _mock_schema_properties():
    from src.integrations.notion_sync_schema import NOTION_SYNC_DATABASE_SCHEMA

    props = {}
    for name, defn in NOTION_SYNC_DATABASE_SCHEMA.items():
        if name == "ticker":
            continue
        kind = next(iter(defn.keys()))
        props[name] = {"type": kind}
    props["ticker"] = {"type": "title"}
    return props


def _mock_database_client(client: MagicMock, *, database_id: str = DATABASE_ID, data_source_id: str = DATA_SOURCE_ID):
    client.users.me.return_value = {"object": "user"}
    schema_props = _mock_schema_properties()

    expected_ds = data_source_id.replace("-", "")

    def _retrieve_data_source(data_source_id=None, **kwargs):
        if str(data_source_id or "").replace("-", "") == expected_ds:
            return {
                "object": "data_source",
                "id": data_source_id,
                "database_id": database_id,
                "properties": schema_props,
            }
        raise Exception("not a data source")

    client.data_sources.retrieve.side_effect = _retrieve_data_source
    client.databases.retrieve.return_value = {
        "object": "database",
        "id": database_id,
        "data_sources": [{"id": data_source_id, "name": "Default"}],
        "properties": {},
    }
    client.pages.retrieve.side_effect = Exception("not a page")
    client.data_sources.query.return_value = {"results": []}
    client.pages.create.return_value = {"id": "new-page"}


def _mock_data_source_client(client: MagicMock, *, data_source_id: str = DATA_SOURCE_ID):
    client.users.me.return_value = {"object": "user"}
    schema_props = _mock_schema_properties()
    expected_ds = data_source_id.replace("-", "")

    def _retrieve_db(database_id=None, **kwargs):
        raise Exception("not a database")

    def _retrieve_ds(data_source_id=None, **kwargs):
        if str(data_source_id or "").replace("-", "") == expected_ds:
            return {
                "object": "data_source",
                "id": data_source_id,
                "database_id": DATABASE_ID,
                "properties": schema_props,
            }
        raise Exception("not a data source")

    client.databases.retrieve.side_effect = _retrieve_db
    client.data_sources.retrieve.side_effect = _retrieve_ds
    client.pages.retrieve.side_effect = Exception("not a page")
    client.data_sources.query.return_value = {"results": []}
    client.pages.create.return_value = {"id": "new-page"}


class TestTokenDiagnose:
    def test_database_id_mistaken_for_token(self):
        hints = diagnose_notion_token("00000000000000000000000000000000")
        assert any("database ID" in h for h in hints)

    def test_placeholder_detected(self):
        assert diagnose_notion_token("your_notion_key_here")


class TestNotionConfig:
    def _patch_settings(self, monkeypatch, *, api_key: str, database_id: str):
        from src.config import settings as settings_mod

        fake = settings_mod.Settings(
            notion_api_key=api_key,
            notion_research_database_id=database_id,
        )
        monkeypatch.setattr(settings_mod, "settings", fake)
        monkeypatch.setattr(settings_mod, "get_settings", lambda: fake)

    def test_missing_api_key_raises(self, monkeypatch):
        self._patch_settings(
            monkeypatch,
            api_key="",
            database_id="abc123def4567890abc123def4567890",
        )
        with pytest.raises(NotionSyncConfigError, match="NOTION_API_KEY"):
            load_notion_config()

    def test_missing_database_id_raises(self, monkeypatch):
        self._patch_settings(
            monkeypatch,
            api_key="secret_test_key_12345",
            database_id="",
        )
        with pytest.raises(NotionSyncConfigError, match="NOTION_RESEARCH_DATABASE_ID"):
            load_notion_config()


class TestRowMapping:
    def test_row_maps_dashboard_operational_fields(self):
        row = {
            **_sample_row(),
            "manual_review_priority": "High",
            "watch_reason": "strong evidence",
            "status": "Review",
            "source_confidence_score": "85.0",
            "source_agreement_status": "Strong",
            "research_page_handle": "https://www.notion.so/pltr-dossier",
            "latest_audit_status": "PASS",
            "analyst_tabs_status": "Ready",
        }
        props = row_to_notion_properties(row)
        assert "title" in props["ticker"]
        assert props["ticker"]["title"][0]["text"]["content"] == "PLTR"
        assert props["research_classification"]["select"]["name"] == "Strong Watchlist Candidate"
        assert props["source_confidence_score"]["number"] == 85.0
        assert "rich_text" in props["research_page_handle"]
        assert props["latest_audit_status"]["select"]["name"] == "PASS"
        assert "date" in props["generated_at"]
        assert "fundamentals_score" not in props
        assert "final_research_summary" not in props

    def test_missing_columns_do_not_crash(self):
        props = row_to_notion_properties({"ticker": "AMD"})
        assert props["ticker"]["title"][0]["text"]["content"] == "AMD"
        assert "fundamentals_score" not in props


class TestLatestCsv:
    def test_find_latest_by_mtime(self, tmp_path):
        older = tmp_path / "research_board_export_20260101_120000.csv"
        newer = tmp_path / "research_board_export_20260201_120000.csv"
        _write_csv(older, [_sample_row()])
        _write_csv(newer, [_sample_row()])
        found = find_latest_research_board_csv(tmp_path)
        assert found == newer


class TestResolveTarget:
    def test_data_source_id_path(self):
        client = MagicMock()
        _mock_data_source_client(client)
        target = resolve_notion_sync_target(client, DATA_SOURCE_ID)
        assert target.id_kind == "data_source"
        assert target.sync_parent == {
            "type": "data_source_id",
            "data_source_id": DATA_SOURCE_ID,
        }
        assert target.query_kind == "data_source"

    def test_database_id_resolves_data_source(self):
        client = MagicMock()
        _mock_database_client(client)
        target = resolve_notion_sync_target(client, DATABASE_ID)
        assert target.id_kind == "database_resolved_data_source"
        assert target.sync_parent["type"] == "data_source_id"
        assert target.sync_parent["data_source_id"] == DATA_SOURCE_ID

    def test_page_id_raises_clear_message(self):
        client = MagicMock()
        client.data_sources.retrieve.side_effect = Exception("nf")
        client.databases.retrieve.side_effect = Exception("nf")
        client.pages.retrieve.return_value = {"object": "page", "id": PAGE_ID}
        client.blocks.children.list.return_value = {"results": [], "has_more": False}
        with pytest.raises(NotionSyncConfigError, match="page"):
            resolve_notion_target(client, PAGE_ID)

    def test_page_with_child_database_resolves(self):
        client = MagicMock()
        _mock_database_client(client)
        client.pages.retrieve.return_value = {"object": "page", "id": PAGE_ID}
        client.blocks.children.list.return_value = {
            "results": [{"type": "child_database", "id": DATABASE_ID}],
            "has_more": False,
        }
        target = resolve_notion_target(client, PAGE_ID)
        assert target.id_kind == "database_resolved_data_source"
        assert target.sync_parent["data_source_id"] == DATA_SOURCE_ID

    def test_resolve_alias_matches(self):
        client = MagicMock()
        _mock_data_source_client(client)
        a = resolve_notion_target(client, DATA_SOURCE_ID)
        b = resolve_notion_sync_target(client, DATA_SOURCE_ID)
        assert a.id_kind == b.id_kind
        assert a.sync_parent == b.sync_parent

    def test_invalid_id_not_found_message(self):
        client = MagicMock()
        client.data_sources.retrieve.side_effect = Exception("nf")
        client.databases.retrieve.side_effect = Exception("nf")
        client.pages.retrieve.side_effect = Exception("nf")
        with pytest.raises(NotionSyncConfigError, match="Could not resolve"):
            resolve_notion_sync_target(client, "deadbeefdeadbeefdeadbeefdeadbeef")


class TestSyncDryRun:
    def test_dry_run_does_not_call_pages_create(self, tmp_path, monkeypatch):
        csv_path = tmp_path / "research_board_export_test.csv"
        _write_csv(csv_path, [_sample_row()])
        mock_client = MagicMock()
        result = sync_research_board_csv(
            csv_path,
            dry_run=True,
            api_key="test_key",
            database_id=DATABASE_ID,
            client=mock_client,
        )
        assert result.created == 1
        assert result.dry_run is True
        assert len(result.preview_properties) == 1
        mock_client.pages.create.assert_not_called()
        mock_client.databases.query.assert_not_called()
        mock_client.data_sources.query.assert_not_called()


class TestDuplicateSkip:
    def test_skips_existing_ticker_and_date_database_path(self, tmp_path):
        csv_path = tmp_path / "research_board_export_test.csv"
        _write_csv(csv_path, [_sample_row()])

        mock_client = MagicMock()
        _mock_database_client(mock_client)
        mock_client.data_sources.query.return_value = {"results": [{"id": "existing"}]}

        result = sync_research_board_csv(
            csv_path,
            dry_run=False,
            api_key="test_key",
            database_id=DATABASE_ID,
            client=mock_client,
        )
        assert result.skipped == 1
        assert result.created == 0
        mock_client.pages.create.assert_not_called()

    def test_creates_with_data_source_parent(self, tmp_path):
        csv_path = tmp_path / "research_board_export_test.csv"
        _write_csv(csv_path, [_sample_row()])

        mock_client = MagicMock()
        _mock_data_source_client(mock_client)

        result = sync_research_board_csv(
            csv_path,
            dry_run=False,
            api_key="test_key",
            database_id=DATA_SOURCE_ID,
            client=mock_client,
        )
        assert result.created == 1
        mock_client.pages.create.assert_called_once()
        parent = mock_client.pages.create.call_args.kwargs.get("parent") or mock_client.pages.create.call_args[1].get("parent")
        if parent is None and mock_client.pages.create.call_args[0]:
            parent = mock_client.pages.create.call_args[0][0]
        assert parent == {"type": "data_source_id", "data_source_id": DATA_SOURCE_ID}

    def test_creates_when_not_duplicate_legacy_database(self, tmp_path):
        csv_path = tmp_path / "research_board_export_test.csv"
        _write_csv(csv_path, [_sample_row()])

        mock_client = MagicMock()
        _mock_database_client(mock_client)

        result = sync_research_board_csv(
            csv_path,
            dry_run=False,
            api_key="test_key",
            database_id=DATABASE_ID,
            client=mock_client,
        )
        assert result.created == 1
        assert result.skipped == 0
        parent = mock_client.pages.create.call_args.kwargs["parent"]
        assert parent["type"] == "data_source_id"


class TestDedupe:
    def test_dedupe_ticker_one_row(self, tmp_path):
        csv_path = tmp_path / "research_board_export_test.csv"
        row_a = _sample_row()
        row_b = {**_sample_row(), "fundamentals_score": "10.0"}
        _write_csv(csv_path, [row_a, row_b])

        mock_client = MagicMock()
        _mock_data_source_client(mock_client)

        result = sync_research_board_csv(
            csv_path,
            dry_run=False,
            dedupe_ticker=True,
            api_key="test_key",
            database_id=DATA_SOURCE_ID,
            client=mock_client,
        )
        assert result.total_rows == 1
        assert mock_client.pages.create.call_count == 1


class TestPageExists:
    def test_page_exists_data_source_query(self):
        client = MagicMock()
        client.data_sources.query.return_value = {"results": [{"id": "x"}]}
        target = NotionSyncTarget(
            configured_id_masked="****",
            id_kind="data_source",
            sync_parent={"type": "data_source_id", "data_source_id": DATA_SOURCE_ID},
            query_kind="data_source",
            query_id=DATA_SOURCE_ID,
        )
        assert page_exists_in_sync_target(
            client,
            target,
            ticker="PLTR",
            generated_at="2026-06-04T03:29:22+00:00",
        )
        assert client.data_sources.query.called

    def test_page_exists_duplicate_logic_legacy_wrapper(self):
        client = MagicMock()
        client.databases.query.return_value = {"results": [{"id": "x"}]}
        assert page_exists_in_database(
            client,
            DATABASE_ID,
            ticker="PLTR",
            generated_at="2026-06-04T03:29:22+00:00",
        )


class TestSecrets:
    def test_errors_do_not_include_api_key(self, tmp_path):
        csv_path = tmp_path / "research_board_export_test.csv"
        _write_csv(csv_path, [_sample_row()])
        secret = "ntn_super_secret_token_value_12345"
        mock_client = MagicMock()
        _mock_data_source_client(mock_client)
        mock_client.pages.create.side_effect = Exception(f"boom {secret}")

        result = sync_research_board_csv(
            csv_path,
            dry_run=False,
            api_key=secret,
            database_id=DATA_SOURCE_ID,
            client=mock_client,
        )
        assert result.failed == 1
        joined = " ".join(result.errors)
        assert secret not in joined


class TestNotionDebug:
    def test_debug_report_no_secrets(self, monkeypatch):
        from src.integrations.notion_debug import build_notion_debug_report, format_notion_debug_console

        secret = "ntn_super_secret_debug_token_12345"
        from src.config import settings as settings_mod

        fake = settings_mod.Settings(
            notion_api_key=secret,
            notion_research_database_id=DATA_SOURCE_ID,
        )
        monkeypatch.setattr(settings_mod, "settings", fake)
        monkeypatch.setattr(settings_mod, "get_settings", lambda: fake)

        mock_client = MagicMock()
        mock_client.users.me.return_value = {"object": "user"}
        _mock_data_source_client(mock_client)

        with patch(
            "src.integrations.notion_debug._create_notion_client",
            return_value=mock_client,
        ):
            report = build_notion_debug_report()
        text = format_notion_debug_console(report)
        assert secret not in text
        assert report.get("token_valid") is True
        assert report.get("resolved_target_type") == "data_source"


class TestMainCommandWiring:
    def test_sync_handler_importable(self):
        from main import run_sync_research_board

        assert callable(run_sync_research_board)

    def test_notion_debug_handler_importable(self):
        from main import run_notion_debug

        assert callable(run_notion_debug)

    def test_schema_handlers_importable(self):
        from main import run_repair_notion_sync_schema, run_validate_notion_sync_schema

        assert callable(run_validate_notion_sync_schema)
        assert callable(run_repair_notion_sync_schema)
