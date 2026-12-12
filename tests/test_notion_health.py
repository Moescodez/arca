"""Tests for notion-health report builder."""

from unittest.mock import MagicMock, patch

from src.integrations.notion_health import build_notion_health_report


def test_sync_target_uses_schema_title_not_target_attr():
    mock_client = MagicMock()
    mock_client.users.me.return_value = {"id": "user-1", "name": "Bot", "type": "bot"}

    mock_target = MagicMock()
    mock_target.id_kind = "database_resolved_data_source"
    mock_target.data_source_id = "0eeb2190-3485-4d7e-8052-78c0650724c6"
    mock_target.sync_parent_label.return_value = "data_source_id (0eeb…24c6)"

    mock_schema = MagicMock()
    mock_schema.valid = True
    mock_schema.title_property_name = "Name"
    mock_schema.type_adaptations = ["category: rich_text"]
    mock_schema.missing_properties = []
    mock_schema.wrong_type_properties = []

    with patch("src.integrations.notion_health._create_notion_client", return_value=mock_client):
        with patch("src.integrations.notion_health.diagnose_notion_token", return_value=[]):
            with patch("src.config.settings.get_settings") as mock_settings:
                mock_settings.return_value.notion_api_key = "ntn_test"
                mock_settings.return_value.notion_research_database_id = "00000000000000000000000000000000"
                with patch("src.integrations.notion_health._load_dashboard_page_id", return_value="dash-id"):
                    with patch("src.integrations.notion_health.resolve_notion_target", return_value=mock_target):
                        with patch(
                            "src.integrations.notion_health.validate_notion_sync_schema",
                            return_value=mock_schema,
                        ):
                            with patch(
                                "src.integrations.notion_health.load_notion_config",
                                return_value=("ntn_test", "db"),
                            ):
                                with patch("src.integrations.notion_health._list_child_blocks", return_value=[]):
                                    with patch(
                                        "src.integrations.notion_health.list_notion_dashboard_inventory",
                                        return_value=[],
                                    ):
                                        mock_client.pages.retrieve.return_value = {"object": "page"}
                                        mock_client.data_sources.retrieve.return_value = {}
                                        mock_client.data_sources.query.return_value = {"results": []}
                                        report = build_notion_health_report()

    assert "error" not in (report.get("sync_target") or {})
    assert report["sync_target"]["title_property"] == "Name"
