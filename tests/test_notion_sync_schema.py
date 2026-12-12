"""Notion sync schema lock tests (mocked API)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from src.integrations.notion_sync_schema import (
    NOTION_SYNC_DATABASE_SCHEMA,
    NotionSchemaValidationError,
    SchemaValidationResult,
    fetch_notion_database_properties,
    format_schema_validation_console,
    repair_notion_sync_schema,
    require_valid_schema_for_live_sync,
    resolve_title_property_name,
    validate_notion_sync_schema,
    validate_payload_against_schema,
)
from src.integrations.notion_research_board_sync import (
    row_to_notion_properties,
    sync_research_board_csv,
)

DATABASE_ID = "00000000000000000000000000000000"
DATA_SOURCE_ID = "7ccd1a89-c32d-400e-95e0-177aa9bd63d7"
SECRET = "ntn_super_secret_schema_token_12345"


def _notion_props_from_schema(*, title_name: str = "ticker") -> dict:
    props = {}
    for name, defn in NOTION_SYNC_DATABASE_SCHEMA.items():
        if name == "ticker":
            continue
        kind = next(iter(defn.keys()))
        props[name] = {"type": kind}
    props[title_name] = {"type": "title"}
    return props


def _mock_client(
    *,
    title_name: str = "ticker",
    missing: list | None = None,
    api_2025_shape: bool = False,
):
    client = MagicMock()
    client.users.me.return_value = {"object": "user"}
    schema_props = {
        k: v
        for k, v in _notion_props_from_schema(title_name=title_name).items()
        if missing is None or k not in missing
    }
    expected_db = DATABASE_ID.replace("-", "")
    expected_ds = DATA_SOURCE_ID.replace("-", "")

    def _retrieve_db(database_id=None, **kw):
        if str(database_id or "").replace("-", "") == expected_db:
            return {
                "object": "database",
                "id": database_id or DATABASE_ID,
                "data_sources": [{"id": DATA_SOURCE_ID, "name": "Default"}],
                "properties": {} if api_2025_shape else schema_props,
            }
        raise Exception("not a database")

    def _retrieve_ds(data_source_id=None, **kw):
        if str(data_source_id or "").replace("-", "") == expected_ds:
            return {
                "object": "data_source",
                "id": data_source_id or DATA_SOURCE_ID,
                "database_id": DATABASE_ID,
                "properties": schema_props,
            }
        raise Exception("not a data source")

    client.databases.retrieve.side_effect = _retrieve_db
    client.data_sources.retrieve.side_effect = _retrieve_ds
    client.data_sources.query.return_value = {"results": []}
    client.pages.create.return_value = {"id": "new-page"}
    return client


class TestTitleMapping:
    def test_prefers_ticker_title(self):
        props = _notion_props_from_schema(title_name="ticker")
        assert resolve_title_property_name(props) == "ticker"

    def test_maps_name_title(self):
        props = _notion_props_from_schema(title_name="Name")
        assert "ticker" not in props
        assert resolve_title_property_name(props) == "Name"

    def test_row_maps_to_name_title(self):
        built = row_to_notion_properties(
            {"ticker": "AMD", "generated_at": "2026-06-04"},
            title_property_name="Name",
        )
        assert "Name" in built
        assert built["Name"]["title"][0]["text"]["content"] == "AMD"
        assert "ticker" not in built


class TestSchemaValidation:
    def test_detects_missing_properties(self):
        client = _mock_client(missing=["watch_reason", "status"])
        result = validate_notion_sync_schema(
            client=client,
            api_key=SECRET,
            database_id=DATABASE_ID,
            sample_row={"ticker": "AMD", "generated_at": "2026-06-04"},
        )
        assert not result.valid
        assert "watch_reason" in result.missing_properties
        assert "status" in result.missing_properties
        assert "repair-notion-sync-schema" in result.suggested_fix

    def test_detects_wrong_type(self):
        client = _mock_client()
        props = _notion_props_from_schema()
        props["risk_label"] = {"type": "rich_text"}
        expected_ds = DATA_SOURCE_ID.replace("-", "")

        def _retrieve_ds(data_source_id=None, **kw):
            if str(data_source_id or "").replace("-", "") == expected_ds:
                return {
                    "object": "data_source",
                    "id": data_source_id or DATA_SOURCE_ID,
                    "database_id": DATABASE_ID,
                    "properties": props,
                }
            raise Exception("not a data source")

        client.data_sources.retrieve.side_effect = _retrieve_ds
        result = validate_notion_sync_schema(
            client=client,
            api_key=SECRET,
            database_id=DATABASE_ID,
            sample_row={"ticker": "AMD", "generated_at": "2026-06-04"},
        )
        assert not result.valid
        assert any(
            item["property"] == "risk_label" for item in result.wrong_type_properties
        )

    def test_valid_schema_passes(self):
        client = _mock_client()
        result = validate_notion_sync_schema(
            client=client,
            api_key=SECRET,
            database_id=DATABASE_ID,
            sample_row={
                "ticker": "AMD",
                "generated_at": "2026-06-04",
                "research_classification": "Watchlist",
            },
        )
        assert result.valid
        assert result.title_property_name == "ticker"
        assert result.payload_valid

    def test_console_no_secrets(self):
        result = SchemaValidationResult(
            valid=False,
            title_property_name="ticker",
            suggested_fix="check token",
        )
        text = format_schema_validation_console(result, action="validate")
        assert SECRET not in text


class TestPayloadValidation:
    def test_payload_wrong_type_detected(self):
        notion_props = _notion_props_from_schema()
        notion_props["risk_label"] = {"type": "rich_text"}
        built = row_to_notion_properties(
            {"ticker": "AMD", "generated_at": "2026-06-04", "risk_label": "OK"}
        )
        ok, errors = validate_payload_against_schema(
            built, notion_props, title_property_name="ticker"
        )
        assert not ok
        assert any("risk_label" in e for e in errors)


class TestRepair:
    def test_repair_adds_missing_without_new_database(self):
        client = _mock_client(missing=["status", "watch_reason"], api_2025_shape=True)
        result = repair_notion_sync_schema(
            client=client,
            api_key=SECRET,
            database_id=DATABASE_ID,
        )
        client.databases.create.assert_not_called()
        assert client.data_sources.update.called
        added = client.data_sources.update.call_args.kwargs.get("properties") or {}
        assert "status" in added or "watch_reason" in added


class TestFlexibleRichText:
    def test_dashboard_row_sync_properties_documented(self):
        from src.integrations.notion_sync_schema import DASHBOARD_ROW_SYNC_PROPERTIES

        assert "research_page_handle" in DASHBOARD_ROW_SYNC_PROPERTIES
        assert "latest_audit_status" in DASHBOARD_ROW_SYNC_PROPERTIES
        assert "fundamentals_label" not in DASHBOARD_ROW_SYNC_PROPERTIES
        built = row_to_notion_properties(
            {
                "ticker": "AMD",
                "generated_at": "2026-06-04",
                "research_classification": "Watchlist",
                "watch_reason": "manual review",
            }
        )
        assert "watch_reason" in built
        assert "category" not in built


class TestApi2025DataSourceSchema:
    def test_reads_properties_from_data_source_not_database(self):
        client = _mock_client(api_2025_shape=True)
        result = validate_notion_sync_schema(
            client=client,
            api_key=SECRET,
            database_id=DATABASE_ID,
            sample_row={"ticker": "AMD", "generated_at": "2026-06-04"},
        )
        assert result.valid
        assert result.schema_source in ("database_resolved_data_source", "data_source")
        assert result.title_property_name == "ticker"
        client.data_sources.retrieve.assert_called()


class TestLiveSyncGate:
    def test_live_sync_blocked_when_schema_invalid(self, tmp_path):
        csv_path = tmp_path / "export.csv"
        csv_path.write_text("ticker,generated_at\nAMD,2026-06-04\n", encoding="utf-8")
        client = _mock_client(missing=["status"])

        with pytest.raises(NotionSchemaValidationError, match="missing_properties"):
            sync_research_board_csv(
                csv_path,
                dry_run=False,
                api_key=SECRET,
                database_id=DATABASE_ID,
                client=client,
            )
        client.pages.create.assert_not_called()

    def test_live_one_row_sync_mocked_with_valid_schema(self, tmp_path):
        csv_path = tmp_path / "export.csv"
        csv_path.write_text(
            "ticker,generated_at,research_classification\nPLTR,2026-06-04,Watchlist\n",
            encoding="utf-8",
        )
        client = _mock_client()
        result = sync_research_board_csv(
            csv_path,
            dry_run=False,
            api_key=SECRET,
            database_id=DATABASE_ID,
            client=client,
        )
        assert result.created == 1
        client.pages.create.assert_called_once()

    def test_dry_run_skips_schema_gate(self, tmp_path):
        csv_path = tmp_path / "export.csv"
        csv_path.write_text("ticker,generated_at\nAMD,2026-06-04\n", encoding="utf-8")
        client = _mock_client(missing=["status"])
        result = sync_research_board_csv(
            csv_path,
            dry_run=True,
            api_key=SECRET,
            database_id=DATA_SOURCE_ID,
            client=client,
        )
        assert result.dry_run is True
        assert result.created == 1
        client.databases.retrieve.assert_not_called()


class TestRequireValidSchema:
    def test_raises_with_actionable_message(self, tmp_path):
        csv_path = tmp_path / "export.csv"
        csv_path.write_text("ticker,generated_at\nAMD,2026-06-04\n", encoding="utf-8")
        client = _mock_client(missing=["manual_review_priority"])
        with pytest.raises(NotionSchemaValidationError) as exc:
            require_valid_schema_for_live_sync(
                client=client,
                api_key=SECRET,
                database_id=DATABASE_ID,
                csv_path=csv_path,
            )
        msg = str(exc.value)
        assert "title_property_name" in msg
        assert "missing_properties" in msg
        assert SECRET not in msg


class TestMainWiring:
    def test_handlers_importable(self):
        from main import run_repair_notion_sync_schema, run_validate_notion_sync_schema

        assert callable(run_validate_notion_sync_schema)
        assert callable(run_repair_notion_sync_schema)
