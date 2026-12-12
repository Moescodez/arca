"""Bounded ownership map over the existing ThesisForge agent catalog."""

from __future__ import annotations

import importlib
from pathlib import Path
from typing import Any

from src.orchestration.catalog import load_agent_catalog


ROOT = Path(__file__).resolve().parents[3]

ASSIGNMENTS = (
    ("A", "Trend Lifecycle", "trend_strength_analyst", "STAGE1_ACTIVE"),
    ("B", "Retracement & Reversal", "market_structure_analyst", "STAGE1_ACTIVE"),
    ("C", "Volume Intelligence", "relative_volume_analyst", "STAGE1_ACTIVE"),
    ("D", "Order Flow", "order_flow_data_auditor", "STAGE2_DEFERRED"),
    ("E", "Levels & EMAs", "support_resistance_analyst", "STAGE2_DEFERRED"),
    ("F", "Candlestick Formations", "technical_analysis_synthesist", "STAGE2_DEFERRED"),
    ("G", "Chart Patterns", "chart_pattern_analyst", "STAGE3_DEFERRED"),
    ("H", "Trade Management", "benchmark_comparison_analyst", "STAGE1_ACTIVE"),
    ("I", "Research Integration", "nexus_vp", "STAGE1_ACTIVE"),
    ("J", "Independent Verification", "experiment_reproducibility_auditor", "STAGE1_ACTIVE"),
)

SUPPORTING_IMPLEMENTATIONS = {
    "A": ["src.research.advanced_price_action.stage1_analysis"],
    "B": ["src.research.advanced_price_action.stage1_analysis"],
    "C": ["src.research.advanced_price_action.stage1_analysis"],
    "D": ["src.research.order_flow_capability"],
    "E": ["src.research.tradingview_reproducible_indicators"],
    "F": ["src.processors.patterns"],
    "G": ["src.processors.patterns"],
    "H": ["src.research.advanced_price_action.trade_management"],
    "I": ["src.research.advanced_price_action.integration", "src.research.experiment_registry"],
    "J": ["src.research.advanced_price_action.stage1_reference"],
}


def build_agent_inventory() -> dict[str, Any]:
    catalog = load_agent_catalog()
    rows = []
    for letter, responsibility, role_id, stage_status in ASSIGNMENTS:
        role = catalog.get(role_id)
        modules = SUPPORTING_IMPLEMENTATIONS[letter]
        loadable = []
        errors = []
        for name in modules:
            try:
                importlib.import_module(name)
                loadable.append(name)
            except (ImportError, AttributeError) as exc:
                errors.append(f"{name}:{type(exc).__name__}")
        namespace = f"{letter.lower()}_{responsibility.lower().replace(' ', '_').replace('&', 'and')}"
        rows.append({
            "agent": letter,
            "responsibility": responsibility,
            "existing_role_id": role.role_id,
            "existing_role_name": role.name,
            "catalog_registered": True,
            "runtime_module_loadable": len(loadable) == len(modules),
            "supporting_modules": modules,
            "load_errors": errors,
            "stage_status": stage_status,
            "spec_namespace": f"advanced_price_action/{namespace}/v1",
            "test_namespace": f"tests/test_advanced_price_action_{letter.lower()}.py",
            "output_namespace": f"reports/futures/advanced_price_action/{namespace}/v1",
            "new_agent_created": False,
        })
    return {
        "schema_version": "advanced_price_action_agent_inventory_v1",
        "catalog_schema_version": catalog.schema_version,
        "catalog_role_count": len(catalog.roles),
        "catalog_runtime_max_concurrency": catalog.policy.max_concurrency,
        "selected_agents": rows,
        "selected_role_ids_unique": len({row["existing_role_id"] for row in rows}) == len(rows),
        "all_selected_registered": all(row["catalog_registered"] for row in rows),
        "all_selected_modules_loadable": all(row["runtime_module_loadable"] for row in rows),
        "new_agents_created": 0,
        "broker_execution_enabled": False,
    }
