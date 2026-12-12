"""
Notion sync schema lock — backend-owned property definitions, validation, and repair.

Reads the latest Research Board export headers to align with live CSV columns.
Does not modify scoring, export, or scan logic.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from src.opportunity.research_board_export import RESEARCH_BOARD_EXPORT_COLUMNS


def _sync():
    """Lazy import to avoid circular dependency with notion_research_board_sync."""
    from src.integrations import notion_research_board_sync as nrb

    return nrb

CSV_TICKER_FIELD = "ticker"
CSV_DATE_FIELD = "generated_at"

# Single source of truth — exact snake_case schema for Research Board Sync.
NOTION_SYNC_DATABASE_SCHEMA: Dict[str, Dict[str, Any]] = {
    "ticker": {"title": {}},
    "generated_at": {"date": {}},
    "universe": {"select": {"options": []}},
    "category": {"select": {"options": []}},
    "sector": {"select": {"options": []}},
    "theme": {"select": {"options": []}},
    "status": {"select": {"options": []}},
    "manual_review_priority": {"select": {"options": []}},
    "watch_reason": {"rich_text": {}},
    "research_classification": {"select": {"options": []}},
    "analyst_consensus": {"select": {"options": []}},
    "key_strengths": {"rich_text": {}},
    "key_risks": {"rich_text": {}},
    "confirmation_needed": {"rich_text": {}},
    "questions_to_answer_before_deciding": {"rich_text": {}},
    "final_research_summary": {"rich_text": {}},
    "fundamentals_label": {"select": {"options": []}},
    "fundamentals_score": {"number": {"format": "number"}},
    "top_fundamental_strengths": {"rich_text": {}},
    "top_fundamental_risks": {"rich_text": {}},
    "missing_fundamental_inputs": {"rich_text": {}},
    "technical_grade": {"select": {"options": []}},
    "technical_score": {"number": {"format": "number"}},
    "technical_bias": {"select": {"options": []}},
    "top_technical_strengths": {"rich_text": {}},
    "top_technical_risks": {"rich_text": {}},
    "missing_technical_inputs": {"rich_text": {}},
    "catalyst_label": {"select": {"options": []}},
    "catalyst_score": {"number": {"format": "number"}},
    "move_driver": {"select": {"options": []}},
    "top_catalyst_strengths": {"rich_text": {}},
    "top_catalyst_risks": {"rich_text": {}},
    "missing_catalyst_inputs": {"rich_text": {}},
    "backtest_edge_label": {"select": {"options": []}},
    "options_label": {"select": {"options": []}},
    "risk_label": {"select": {"options": []}},
    "source_confidence_score": {"number": {"format": "number"}},
    "source_agreement_status": {"select": {"options": []}},
    "research_page_handle": {"rich_text": {}},
    "analyst_tabs_status": {"select": {"options": []}},
    "latest_audit_status": {"select": {"options": []}},
}

# Operational dashboard row — synced to Notion; full desk detail lives on dossier pages.
DASHBOARD_ROW_SYNC_PROPERTIES: Tuple[str, ...] = (
    "ticker",
    "generated_at",
    "research_classification",
    "analyst_consensus",
    "risk_label",
    "source_confidence_score",
    "source_agreement_status",
    "manual_review_priority",
    "watch_reason",
    "status",
    "research_page_handle",
    "latest_audit_status",
    "analyst_tabs_status",
)

TITLE_CANDIDATE_NAMES: Tuple[str, ...] = ("ticker", "Name", "name")

# Select fields that may exist as rich_text in Notion — sync adapts automatically.
FLEXIBLE_SELECT_AS_RICH_TEXT: frozenset[str] = frozenset({"category", "theme"})

# Export columns that sync as select (must match payload — not rich_text).
EXPORT_SELECT_COLUMNS: frozenset[str] = frozenset(
    {
        "universe",
        "category",
        "sector",
        "theme",
        "research_classification",
        "analyst_consensus",
        "fundamentals_label",
        "technical_grade",
        "technical_bias",
        "catalyst_label",
        "move_driver",
        "backtest_edge_label",
        "options_label",
        "risk_label",
        "manual_review_priority",
        "status",
        "source_agreement_status",
        "latest_audit_status",
        "analyst_tabs_status",
    }
)

NOTION_OPERATING_VIEWS: Tuple[Dict[str, Any], ...] = (
    {
        "name": "Daily Review",
        "filter": "status is Review OR manual_review_priority is High",
        "sort": "generated_at descending",
        "properties": (
            "ticker",
            "generated_at",
            "research_classification",
            "analyst_consensus",
            "risk_label",
            "source_confidence_score",
            "source_agreement_status",
            "manual_review_priority",
            "watch_reason",
            "status",
            "research_page_handle",
            "latest_audit_status",
            "analyst_tabs_status",
        ),
    },
    {
        "name": "High Priority",
        "filter": "manual_review_priority is High",
    },
    {
        "name": "Risk Problems",
        "filter": "risk_label is BAD_RISK",
    },
    {
        "name": "Data Confidence Issues",
        "filter": "source_agreement_status is Conflict OR Single Source OR Missing",
    },
    {
        "name": "Analyst Audit Warnings",
        "filter": "latest_audit_status is WARNING OR latest_audit_status is FAIL",
        "sort": "generated_at descending",
        "properties": (
            "ticker",
            "latest_audit_status",
            "analyst_tabs_status",
            "research_page_handle",
            "manual_review_priority",
            "research_classification",
            "risk_label",
            "source_confidence_score",
            "watch_reason",
        ),
    },
    {
        "name": "Needs Confirmation",
        "filter": "research_classification is Needs More Confirmation",
    },
    {
        "name": "Avoid / Poor Evidence",
        "filter": "research_classification is Avoid / Poor Evidence",
    },
    {
        "name": "By Classification",
        "group": "research_classification",
    },
    {
        "name": "Weekly Review",
        "sort": "generated_at descending",
        "group": "universe or category",
    },
)


def _property_kind(defn: Dict[str, Any]) -> str:
    return next(iter(defn.keys()))


def get_sync_property_groups() -> Tuple[Tuple[str, ...], Tuple[str, ...], Tuple[str, ...]]:
    """Return (select, number, rich_text) property names derived from locked schema."""
    select: List[str] = []
    number: List[str] = []
    rich_text: List[str] = []
    for name, defn in NOTION_SYNC_DATABASE_SCHEMA.items():
        kind = _property_kind(defn)
        if kind == "select":
            select.append(name)
        elif kind == "number":
            number.append(name)
        elif kind == "rich_text":
            rich_text.append(name)
    return tuple(select), tuple(number), tuple(rich_text)


SELECT_PROPERTIES, NUMBER_PROPERTIES, RICH_TEXT_PROPERTIES = get_sync_property_groups()

REQUIRED_SYNC_PROPERTIES: Tuple[str, ...] = tuple(
    k for k in DASHBOARD_ROW_SYNC_PROPERTIES if k != CSV_TICKER_FIELD
)


class NotionSchemaValidationError(Exception):
    """Schema validation failed — live sync must not proceed."""


@dataclass
class SchemaValidationResult:
    valid: bool
    token_valid: bool = False
    database_reachable: bool = False
    title_property_name: Optional[str] = None
    data_source_id_masked: Optional[str] = None
    schema_source: Optional[str] = None
    missing_properties: List[str] = field(default_factory=list)
    wrong_type_properties: List[Dict[str, str]] = field(default_factory=list)
    payload_valid: bool = False
    payload_errors: List[str] = field(default_factory=list)
    export_columns: List[str] = field(default_factory=list)
    export_csv_path: Optional[str] = None
    database_id_masked: Optional[str] = None
    repaired_properties: List[str] = field(default_factory=list)
    type_adaptations: List[str] = field(default_factory=list)
    notion_property_types: Dict[str, str] = field(default_factory=dict)
    live_property_audit: List[Dict[str, str]] = field(default_factory=list)
    suggested_fix: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "valid": self.valid,
            "token_valid": self.token_valid,
            "database_reachable": self.database_reachable,
            "title_property_name": self.title_property_name,
            "data_source_id_masked": self.data_source_id_masked,
            "schema_source": self.schema_source,
            "missing_properties": self.missing_properties,
            "wrong_type_properties": self.wrong_type_properties,
            "payload_valid": self.payload_valid,
            "payload_errors": self.payload_errors,
            "export_columns": self.export_columns,
            "export_csv_path": self.export_csv_path,
            "database_id_masked": self.database_id_masked,
            "repaired_properties": self.repaired_properties,
            "type_adaptations": self.type_adaptations,
            "notion_property_types": self.notion_property_types,
            "live_property_audit": self.live_property_audit,
            "suggested_fix": self.suggested_fix,
        }


def read_export_schema(
    csv_path: Optional[Path] = None,
) -> Tuple[List[str], Optional[Path]]:
    """Read column headers from latest or given Research Board export CSV."""
    path = csv_path or _sync().find_latest_research_board_csv()
    if not path or not path.exists():
        return list(RESEARCH_BOARD_EXPORT_COLUMNS), path
    with open(path, encoding="utf-8", newline="") as f:
        reader = csv.reader(f)
        try:
            headers = next(reader)
        except StopIteration:
            headers = list(RESEARCH_BOARD_EXPORT_COLUMNS)
    return [h.strip() for h in headers if h.strip()], path


def _notion_property_type(prop_def: Dict[str, Any]) -> str:
    return str(prop_def.get("type") or "")


def _resolve_schema_data_source_id(client: Any, target: Any) -> Tuple[Optional[str], str]:
    """
    Return (data_source_id, schema_source_label) for property fetch/repair.

    API 2025-09-03: always use GET /v1/data_sources/{data_source_id} for schema.
    Never call data_sources with a database ID.
    """
    nrb = _sync()
    ds_id = getattr(target, "data_source_id", None)
    if ds_id:
        label = (
            "database_resolved_data_source"
            if str(getattr(target, "id_kind", "") or "").startswith("database")
            else "data_source"
        )
        return str(ds_id), label

    db_id = target.database_id or (
        target.query_id if target.query_kind == "database" else None
    )
    if not db_id:
        return None, "unknown"

    try:
        db_obj = client.databases.retrieve(database_id=db_id)
    except Exception as exc:
        raise nrb.NotionSyncConfigError(nrb._notion_error_message(exc)) from exc

    ds_ids = nrb._extract_data_source_ids(db_obj)
    if ds_ids:
        return ds_ids[0], "database_resolved_data_source"
    return None, "database_legacy"


def fetch_notion_database_properties(
    client: Any,
    target: Any,
) -> Dict[str, Dict[str, Any]]:
    """
    Retrieve property definitions for sync schema validation.

    API 2025-09-03: properties live on data sources. Legacy databases may still
    expose properties on the database object.
    """
    nrb = _sync()
    ds_id, _ = _resolve_schema_data_source_id(client, target)

    if not ds_id:
        raise nrb.NotionSyncConfigError(
            "Could not resolve data_source_id for schema fetch. "
            "Set NOTION_RESEARCH_DATABASE_ID to the database ID; "
            "the engine resolves the child data source automatically."
        )

    if not hasattr(client, "data_sources"):
        raise nrb.NotionSyncConfigError(
            "notion-client too old for data source schema fetch — upgrade notion-client."
        )

    try:
        ds_obj = client.data_sources.retrieve(data_source_id=ds_id)
    except Exception as exc:
        raise nrb.NotionSyncConfigError(nrb._notion_error_message(exc)) from exc

    props = ds_obj.get("properties") or {}
    if isinstance(props, dict) and props:
        return props

    raise nrb.NotionSyncConfigError(
        f"No properties on data source {nrb.mask_database_id(ds_id.replace('-', ''))}. "
        "Share the database with your integration and run repair-notion-sync-schema."
    )


def _apply_schema_property_updates(
    client: Any,
    target: Any,
    properties: Dict[str, Dict[str, Any]],
) -> str:
    """Add properties via data source (2025-09-03) or legacy database update."""
    nrb = _sync()
    ds_id, source = _resolve_schema_data_source_id(client, target)
    if ds_id and hasattr(client, "data_sources") and hasattr(client.data_sources, "update"):
        try:
            client.data_sources.update(data_source_id=ds_id, properties=properties)
            return f"data_source ({nrb.mask_database_id(ds_id.replace('-', ''))})"
        except Exception as exc:
            raise nrb.NotionSyncConfigError(nrb._notion_error_message(exc)) from exc

    db_id = target.database_id or (
        target.query_id if target.query_kind == "database" else None
    )
    if not db_id:
        raise nrb.NotionSyncConfigError("Cannot repair schema — no update target resolved.")
    try:
        client.databases.update(database_id=db_id, properties=properties)
        return f"database ({nrb.mask_database_id(db_id.replace('-', ''))})"
    except Exception as exc:
        raise nrb.NotionSyncConfigError(nrb._notion_error_message(exc)) from exc


def resolve_title_property_name(
    notion_properties: Dict[str, Dict[str, Any]],
) -> Optional[str]:
    """
    Map CSV ticker to the Notion title property.
    Prefer `ticker`; fall back to first title-type property (e.g. Name).
    """
    if CSV_TICKER_FIELD in notion_properties:
        if _notion_property_type(notion_properties[CSV_TICKER_FIELD]) == "title":
            return CSV_TICKER_FIELD
    for candidate in TITLE_CANDIDATE_NAMES:
        if candidate in notion_properties:
            if _notion_property_type(notion_properties[candidate]) == "title":
                return candidate
    for name, defn in notion_properties.items():
        if _notion_property_type(defn) == "title":
            return name
    return None


def _expected_type_for_property(name: str) -> str:
    if name == CSV_TICKER_FIELD:
        return "title"
    defn = NOTION_SYNC_DATABASE_SCHEMA.get(name)
    if not defn:
        return "unknown"
    return _property_kind(defn)


def is_type_compatible(property_name: str, expected: str, actual: str) -> bool:
    """Return True when live Notion type is acceptable for sync."""
    if expected == actual:
        return True
    if (
        property_name in FLEXIBLE_SELECT_AS_RICH_TEXT
        and expected == "select"
        and actual == "rich_text"
    ):
        return True
    return False


def build_notion_property_type_map(
    notion_properties: Dict[str, Dict[str, Any]],
) -> Dict[str, str]:
    return {name: _notion_property_type(defn) for name, defn in notion_properties.items()}


def build_live_property_audit(
    notion_properties: Dict[str, Dict[str, Any]],
) -> List[Dict[str, str]]:
    """Human-readable property audit for --audit and Notion AI troubleshooting."""
    rows: List[Dict[str, str]] = []
    title_name = resolve_title_property_name(notion_properties)
    for name in sorted(notion_properties.keys()):
        actual = _notion_property_type(notion_properties[name])
        expected = "title" if name == title_name else _expected_type_for_property(name)
        status = "ok"
        if expected == "unknown":
            status = "extra"
        elif not is_type_compatible(name, expected, actual):
            status = "wrong_type"
        elif name in FLEXIBLE_SELECT_AS_RICH_TEXT and actual == "rich_text":
            status = "adapted"
        rows.append(
            {
                "property": name,
                "notion_type": actual,
                "expected_type": expected,
                "status": status,
            }
        )
    return rows


def _build_suggested_fix(result: SchemaValidationResult) -> str:
    parts: List[str] = []
    if not result.token_valid:
        parts.append(
            "Set NOTION_API_KEY to a valid integration secret (ntn_…) and share the "
            "database with your integration."
        )
    if not result.database_reachable:
        parts.append(
            "Verify NOTION_RESEARCH_DATABASE_ID points to Research Board Sync — Engine Rows."
        )
    if result.missing_properties:
        parts.append(
            "Run: python3 main.py repair-notion-sync-schema"
        )
    if result.wrong_type_properties:
        parts.append(
            "Wrong-type properties must be fixed manually in Notion "
            "(API cannot change property types). Recreate the property with the correct type "
            "or create a fresh database via create-notion-sync-database."
        )
    if result.title_property_name is None:
        parts.append(
            "Database must have a title property (ticker or Name). "
            "Run repair-notion-sync-schema or add a title column in Notion."
        )
    if not result.payload_valid and result.payload_errors:
        parts.append("Fix payload mapping: " + "; ".join(result.payload_errors[:3]))
    return " ".join(parts) if parts else "Schema is valid."


def validate_payload_against_schema(
    props: Dict[str, Any],
    notion_properties: Dict[str, Dict[str, Any]],
    *,
    title_property_name: str,
    notion_property_types: Optional[Dict[str, str]] = None,
) -> Tuple[bool, List[str]]:
    """Check one built Notion payload against live database property types."""
    type_map = notion_property_types or build_notion_property_type_map(notion_properties)
    errors: List[str] = []
    if title_property_name not in props:
        errors.append(f"missing title payload for {title_property_name}")
    else:
        title_type = _notion_property_type(notion_properties.get(title_property_name, {}))
        if title_type != "title":
            errors.append(f"{title_property_name}: expected title, got {title_type}")
        elif "title" not in props[title_property_name]:
            errors.append(f"{title_property_name}: payload missing title block")

    type_checks = {
        "select": "select",
        "number": "number",
        "rich_text": "rich_text",
        "date": "date",
    }
    for key, payload in props.items():
        if key == title_property_name:
            continue
        if key not in notion_properties:
            errors.append(f"{key}: not in Notion database")
            continue
        actual = type_map.get(key) or _notion_property_type(notion_properties[key])
        expected = _expected_type_for_property(key)
        if expected == "unknown":
            continue
        effective = actual if is_type_compatible(key, expected, actual) else expected
        payload_key = type_checks.get(effective)
        if payload_key and payload_key not in payload:
            errors.append(f"{key}: expected {effective} payload, got keys {list(payload.keys())}")
        if not is_type_compatible(key, expected, actual):
            errors.append(f"{key}: Notion type {actual}, expected {expected}")
    return len(errors) == 0, errors


def validate_notion_sync_schema(
    *,
    client: Optional[Any] = None,
    api_key: Optional[str] = None,
    database_id: Optional[str] = None,
    csv_path: Optional[Path] = None,
    sample_row: Optional[Dict[str, Any]] = None,
) -> SchemaValidationResult:
    """
    Full schema validation before live sync.
    Validates token, database reachability, title mapping, properties, types, and one-row payload.
    """
    result = SchemaValidationResult(valid=False)
    export_cols, export_path = read_export_schema(csv_path)
    result.export_columns = export_cols
    result.export_csv_path = str(export_path) if export_path else None

    nrb = _sync()
    key, db_id = api_key, database_id
    if not key or not db_id:
        key, db_id = nrb.load_notion_config()
    result.database_id_masked = nrb.mask_database_id(db_id.replace("-", ""))

    notion = client or nrb._create_notion_client(key)

    try:
        notion.users.me()
        result.token_valid = True
    except Exception as exc:
        result.suggested_fix = nrb._notion_error_message(exc)
        return result

    try:
        target = nrb.resolve_notion_sync_target(notion, db_id)
        result.database_reachable = True
        if target.data_source_id:
            result.data_source_id_masked = nrb.mask_database_id(
                str(target.data_source_id).replace("-", "")
            )
        _, result.schema_source = _resolve_schema_data_source_id(notion, target)
    except Exception as exc:
        result.suggested_fix = nrb._notion_error_message(exc)
        return result

    try:
        notion_props = fetch_notion_database_properties(notion, target)
    except nrb.NotionSyncConfigError as exc:
        result.suggested_fix = str(exc)
        return result

    title_name = resolve_title_property_name(notion_props)
    result.title_property_name = title_name
    result.notion_property_types = build_notion_property_type_map(notion_props)
    result.live_property_audit = build_live_property_audit(notion_props)

    if not title_name:
        result.missing_properties.append(CSV_TICKER_FIELD)
        result.suggested_fix = _build_suggested_fix(result)
        return result

    for name in REQUIRED_SYNC_PROPERTIES:
        if name not in notion_props:
            result.missing_properties.append(name)
            continue
        expected = _expected_type_for_property(name)
        actual = result.notion_property_types.get(name, "")
        if is_type_compatible(name, expected, actual):
            if (
                name in FLEXIBLE_SELECT_AS_RICH_TEXT
                and expected == "select"
                and actual == "rich_text"
            ):
                result.type_adaptations.append(
                    f"{name}: syncing as rich_text (Notion has Text; select preferred)"
                )
            continue
        result.wrong_type_properties.append(
            {"property": name, "expected": expected, "actual": actual}
        )

    if sample_row is None and export_path and export_path.exists():
        rows = nrb.load_csv_rows(export_path)
        sample_row = rows[0] if rows else None
    if sample_row is None:
        sample_row = {CSV_TICKER_FIELD: "SCHEMA_TEST", CSV_DATE_FIELD: "2026-06-07"}

    built = nrb.row_to_notion_properties(
        sample_row,
        title_property_name=title_name,
        notion_property_types=result.notion_property_types,
    )
    payload_ok, payload_errors = validate_payload_against_schema(
        built,
        notion_props,
        title_property_name=title_name,
        notion_property_types=result.notion_property_types,
    )
    result.payload_valid = payload_ok
    result.payload_errors = payload_errors

    result.valid = (
        result.token_valid
        and result.database_reachable
        and title_name is not None
        and not result.missing_properties
        and not result.wrong_type_properties
        and result.payload_valid
    )
    result.suggested_fix = _build_suggested_fix(result)
    return result


def repair_notion_sync_schema(
    *,
    client: Optional[Any] = None,
    api_key: Optional[str] = None,
    database_id: Optional[str] = None,
) -> SchemaValidationResult:
    """
    Add missing properties to the existing Notion database.
    Never creates a duplicate database.
    """
    nrb = _sync()
    key, db_id = api_key, database_id
    if not key or not db_id:
        key, db_id = nrb.load_notion_config()

    notion = client or nrb._create_notion_client(key)
    target = nrb.resolve_notion_sync_target(notion, db_id)

    notion_props = fetch_notion_database_properties(notion, target)
    title_name = resolve_title_property_name(notion_props)

    to_add: Dict[str, Dict[str, Any]] = {}
    repaired: List[str] = []

    if not title_name and CSV_TICKER_FIELD not in notion_props:
        to_add[CSV_TICKER_FIELD] = NOTION_SYNC_DATABASE_SCHEMA[CSV_TICKER_FIELD]
        repaired.append(CSV_TICKER_FIELD)

    for name in REQUIRED_SYNC_PROPERTIES:
        if name not in notion_props:
            to_add[name] = NOTION_SYNC_DATABASE_SCHEMA[name]
            repaired.append(name)

    if to_add:
        _apply_schema_property_updates(notion, target, to_add)

    validation = validate_notion_sync_schema(
        client=notion,
        api_key=key,
        database_id=db_id,
    )
    validation.repaired_properties = repaired
    return validation


def require_valid_schema_for_live_sync(
    *,
    client: Any,
    api_key: str,
    database_id: str,
    csv_path: Path,
) -> SchemaValidationResult:
    """Raise NotionSchemaValidationError if schema validation fails."""
    result = validate_notion_sync_schema(
        client=client,
        api_key=api_key,
        database_id=database_id,
        csv_path=csv_path,
    )
    if not result.valid:
        lines = [
            "Notion schema validation failed — live sync blocked.",
            f"title_property_name: {result.title_property_name or 'MISSING'}",
        ]
        if result.missing_properties:
            lines.append(f"missing_properties: {result.missing_properties}")
        if result.wrong_type_properties:
            lines.append(f"wrong_type_properties: {result.wrong_type_properties}")
        if result.payload_errors:
            lines.append(f"payload_errors: {result.payload_errors}")
        lines.append(f"suggested_fix: {result.suggested_fix}")
        raise NotionSchemaValidationError("\n".join(lines))
    return result


def format_schema_validation_console(result: SchemaValidationResult, *, action: str) -> str:
    lines = [
        "",
        f"NOTION SYNC SCHEMA — {action.upper()}",
        "=" * 50,
        f"Valid: {'yes' if result.valid else 'no'}",
        f"Token: {'valid' if result.token_valid else 'invalid'}",
        f"Database: {'reachable' if result.database_reachable else 'not reachable'}",
        f"Database ID: {result.database_id_masked or 'n/a'}",
        f"Title property: {result.title_property_name or 'MISSING'}",
    ]
    if result.data_source_id_masked:
        lines.append(f"Data source ID: {result.data_source_id_masked}")
    if result.schema_source:
        lines.append(f"Schema source: {result.schema_source}")
    if result.notion_property_types:
        cat = result.notion_property_types.get("category", "missing")
        theme = result.notion_property_types.get("theme", "missing")
        lines.append(f"Live types: category={cat}, theme={theme}")
    if result.export_csv_path:
        lines.append(f"Export CSV: {result.export_csv_path}")
        lines.append(f"Export columns: {len(result.export_columns)}")
    if result.repaired_properties:
        lines.append(f"Repaired (added): {', '.join(result.repaired_properties)}")
    if result.missing_properties:
        lines.append(f"Missing properties: {result.missing_properties}")
    if result.type_adaptations:
        lines.append("Type adaptations (sync will still work):")
        for note in result.type_adaptations:
            lines.append(f"  · {note}")
    if result.wrong_type_properties:
        lines.append("Wrong type properties:")
        for item in result.wrong_type_properties:
            lines.append(
                f"  · {item['property']}: expected {item['expected']}, got {item['actual']}"
            )
    lines.append(f"Payload sample valid: {'yes' if result.payload_valid else 'no'}")
    if result.payload_errors:
        lines.append("Payload errors:")
        for err in result.payload_errors[:5]:
            lines.append(f"  · {err}")
    lines.append(f"Suggested fix: {result.suggested_fix}")
    return "\n".join(lines)


def format_schema_audit_console(result: SchemaValidationResult) -> str:
    """Print every live Notion property with expected type and status."""
    lines = [
        "",
        "NOTION LIVE PROPERTY AUDIT",
        "=" * 50,
        f"Database ID: {result.database_id_masked or 'n/a'}",
        f"Data source ID: {result.data_source_id_masked or 'n/a'}",
        f"Title property: {result.title_property_name or 'MISSING'}",
        "",
        "property | notion_type | expected | status",
        "-" * 50,
    ]
    for row in result.live_property_audit:
        marker = ""
        if row["status"] == "wrong_type":
            marker = "  ← FIX IN NOTION"
        elif row["status"] == "adapted":
            marker = "  ← auto-adapted"
        lines.append(
            f"{row['property']} | {row['notion_type']} | {row['expected_type']} | {row['status']}{marker}"
        )
    wrong = [r for r in result.live_property_audit if r["status"] == "wrong_type"]
    if wrong:
        lines.append("")
        lines.append(
            "Connection is OK if Token=valid and Database=reachable. "
            "Wrong types must be fixed in Notion (delete Text column, add Select with same name)."
        )
    else:
        lines.append("")
        lines.append("No blocking type mismatches detected.")
    return "\n".join(lines)


def format_notion_views_console() -> str:
    lines = [
        "",
        "NOTION OPERATING VIEWS (create manually in Research Board Sync — Engine Rows)",
        "=" * 50,
    ]
    for view in NOTION_OPERATING_VIEWS:
        lines.append(f"\n{view['name']}")
        if view.get("filter"):
            lines.append(f"  Filter: {view['filter']}")
        if view.get("sort"):
            lines.append(f"  Sort: {view['sort']}")
        if view.get("group"):
            lines.append(f"  Group: {view['group']}")
        if view.get("properties"):
            lines.append(f"  Show: {', '.join(view['properties'])}")
    lines.append("")
    lines.append("Note: Notion API cannot create views — add these in the database UI.")
    return "\n".join(lines)
