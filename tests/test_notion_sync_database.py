"""Tests for Notion sync database creation and search."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from src.integrations.notion_research_board_sync import NotionSyncConfigError
from src.integrations.notion_sync_database import (
    PARENT_PAGE_ERROR,
    SYNC_DATABASE_TITLE,
    CreateSyncDatabaseResult,
    NotionSearchHit,
    create_and_configure_sync_database,
    create_sync_database,
    format_create_sync_database_console,
    format_notion_search_console,
    search_notion_workspace,
    update_env_database_id,
    verify_parent_page_accessible,
)

PARENT_PAGE_ID = "5b6f1271437f4a6fa498110c2bb36cb7"
DATABASE_ID = "a1b2c3d4e5f6478990a1b2c3d4e5f678"
DATA_SOURCE_ID = "7ccd1a89-c32d-400e-95e0-177aa9bd63d7"
SECRET = "ntn_super_secret_create_token_12345"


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


def _mock_client():
    client = MagicMock()
    client.users.me.return_value = {"object": "user"}
    client.pages.retrieve.return_value = {"object": "page", "id": PARENT_PAGE_ID}
    client.databases.create.return_value = {
        "object": "database",
        "id": DATABASE_ID,
        "url": f"https://www.notion.so/{DATABASE_ID}",
        "data_sources": [{"id": DATA_SOURCE_ID, "name": "Default"}],
    }
    schema_props = _mock_schema_properties()
    client.data_sources.retrieve.return_value = {
        "object": "data_source",
        "id": DATA_SOURCE_ID,
        "database_id": DATABASE_ID,
        "properties": schema_props,
    }
    client.databases.retrieve.return_value = {
        "object": "database",
        "id": DATABASE_ID,
        "data_sources": [{"id": DATA_SOURCE_ID, "name": "Default"}],
        "properties": {},
    }
    client.pages.retrieve.side_effect = lambda page_id=None, **kw: (
        {"object": "page", "id": PARENT_PAGE_ID}
        if page_id == PARENT_PAGE_ID or page_id == PARENT_PAGE_ID.replace("-", "")
        else {"object": "page", "id": page_id}
    )
    client.data_sources.query.return_value = {"results": []}
    client.pages.create.return_value = {"id": "new-row-page"}
    client.search.return_value = {
        "results": [
            {
                "object": "database",
                "id": DATABASE_ID,
                "title": [{"plain_text": "Research Board Sync — Engine Rows"}],
                "url": "https://www.notion.so/db",
            }
        ]
    }
    return client


class TestCreateDatabase:
    def test_create_sync_database_mocked(self):
        client = _mock_client()
        db = create_sync_database(
            parent_page_id=PARENT_PAGE_ID,
            api_key=SECRET,
            client=client,
        )
        assert db["id"] == DATABASE_ID
        client.databases.create.assert_called_once()
        call = client.databases.create.call_args.kwargs
        assert call["title"][0]["text"]["content"] == SYNC_DATABASE_TITLE
        assert "ticker" in call["properties"]
        assert call["properties"]["ticker"] == {"title": {}}
        assert call["properties"]["generated_at"] == {"date": {}}
        assert "number" in call["properties"]["fundamentals_score"]
        assert "select" in call["properties"]["research_classification"]
        assert "rich_text" in call["properties"]["final_research_summary"]

    def test_parent_not_accessible_raises_clear_error(self):
        client = MagicMock()
        client.pages.retrieve.side_effect = Exception("object_not_found restricted_resource")
        with pytest.raises(NotionSyncConfigError, match="Parent dashboard page"):
            verify_parent_page_accessible(client, PARENT_PAGE_ID)


class TestEnvUpdate:
    def test_update_env_database_id_safe(self, tmp_path):
        env = tmp_path / ".env"
        env.write_text(
            "NOTION_API_KEY=ntn_existing\nNOTION_RESEARCH_DATABASE_ID=old_id\n",
            encoding="utf-8",
        )
        assert update_env_database_id(DATABASE_ID, env_path=env) is True
        text = env.read_text(encoding="utf-8")
        assert "NOTION_RESEARCH_DATABASE_ID=a1b2c3d4e5f6478990a1b2c3d4e5f678" in text
        assert "NOTION_API_KEY=ntn_existing" in text
        assert "old_id" not in text

    def test_update_env_appends_if_missing(self, tmp_path):
        env = tmp_path / ".env"
        env.write_text("FOO=bar\n", encoding="utf-8")
        assert update_env_database_id(DATABASE_ID, env_path=env) is True
        assert "NOTION_RESEARCH_DATABASE_ID=" in env.read_text(encoding="utf-8")


class TestSearch:
    def test_search_command_works(self):
        client = _mock_client()
        hits = search_notion_workspace("Research Board Sync", api_key=SECRET, client=client)
        assert len(hits) == 1
        assert hits[0].title == "Research Board Sync — Engine Rows"
        assert hits[0].object_type == "database"
        client.search.assert_called_once()

    def test_search_console_no_secrets(self):
        hits = [
            NotionSearchHit(
                object_type="database",
                title="Research Board Sync",
                id=DATABASE_ID,
                id_masked="a1b2…5678",
            )
        ]
        text = format_notion_search_console(hits, query="Research Board Sync")
        assert SECRET not in text
        assert "Research Board Sync" in text


class TestCreateAndConfigure:
    def test_full_create_with_env_and_validation(self, tmp_path, monkeypatch):
        env = tmp_path / ".env"
        env.write_text(f"NOTION_API_KEY={SECRET}\n", encoding="utf-8")

        from src.config import settings as settings_mod

        fake = settings_mod.Settings(
            notion_api_key=SECRET,
            notion_research_database_id="",
        )
        monkeypatch.setattr(settings_mod, "settings", fake)
        monkeypatch.setattr(settings_mod, "get_settings", lambda: fake)

        client = _mock_client()
        csv = tmp_path / "reports" / "research_board_export_test.csv"
        csv.parent.mkdir(parents=True)
        csv.write_text(
            "ticker,generated_at,fundamentals_score\nPLTR,2026-06-04,80\n",
            encoding="utf-8",
        )

        with patch(
            "src.integrations.notion_sync_database.find_latest_research_board_csv",
            return_value=csv,
        ):
            result = create_and_configure_sync_database(
                parent_page_id=PARENT_PAGE_ID,
                write_env=True,
                api_key=SECRET,
                client=client,
                env_path=env,
                run_live_one_row=True,
            )

        assert result.env_updated is True
        assert result.sync_reachable is True
        assert result.dry_run_created == 1
        assert result.live_sync_created == 1
        assert SECRET not in format_create_sync_database_console(result)
        assert "NOTION_RESEARCH_DATABASE_ID=" in env.read_text(encoding="utf-8")

    def test_dry_run_path_unchanged_without_write_env(self, tmp_path, monkeypatch):
        from src.config import settings as settings_mod

        fake = settings_mod.Settings(notion_api_key=SECRET, notion_research_database_id="")
        monkeypatch.setattr(settings_mod, "settings", fake)
        monkeypatch.setattr(settings_mod, "get_settings", lambda: fake)

        client = _mock_client()
        csv = tmp_path / "export.csv"
        csv.write_text("ticker,generated_at\nAMD,2026-06-04\n", encoding="utf-8")

        with patch(
            "src.integrations.notion_sync_database.find_latest_research_board_csv",
            return_value=csv,
        ):
            result = create_and_configure_sync_database(
                parent_page_id=PARENT_PAGE_ID,
                write_env=False,
                api_key=SECRET,
                client=client,
                run_live_one_row=False,
            )

        assert result.env_updated is False
        assert result.dry_run_created == 1
        assert result.live_sync_created == 0
        client.pages.create.assert_not_called()


class TestMainWiring:
    def test_handlers_importable(self):
        from main import run_create_notion_sync_database, run_notion_search

        assert callable(run_create_notion_sync_database)
        assert callable(run_notion_search)
