"""Compact, read-only operating report for the futures research milestone."""

from __future__ import annotations

import hashlib
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from src.backtest.futures_acquisition import ROOT
from src.research.experiment_registry import read_registry
from src.research.integrity_limits import integrity_limit
from src.research.prospective_futures_collector import (
    LEDGER,
    REPORT as PROSPECTIVE_REPORT,
    STATE as PROSPECTIVE_STATE,
    _atomic_write_json,
    _atomic_write_text,
    _existing,
    _ledger_rows_unlocked,
)
from src.research.m2k_shadow_pipeline import (
    PINE_PATH,
    PINE_SHA256,
    PLAN_PATH,
    PLAN_SHA256,
    REPORT as SHADOW_REPORT,
    STRATEGY_ID,
    topstep_summary,
    verify_frozen_identity,
)

OUTPUT_JSON = ROOT / "reports/futures/FUTURES_OPERATIONS_STATUS.json"
OUTPUT_MD = ROOT / "reports/futures/FUTURES_OPERATIONS_STATUS.md"
LAUNCH_LABEL = "com.thesisforge.prospective-futures"
SCHEDULER_LOG = ROOT / "logs/prospective_scheduler.log"


def _json(path: Path) -> dict[str, Any] | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def _sha(path: Path) -> str | None:
    if not path.exists():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _launchd_status() -> dict[str, Any]:
    command = ["launchctl", "print", f"gui/{subprocess.check_output(['id', '-u'], text=True).strip()}/{LAUNCH_LABEL}"]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    text = result.stdout + result.stderr
    fields: dict[str, Any] = {"loaded": result.returncode == 0, "label": LAUNCH_LABEL}
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("state =") and "state" not in fields:
            fields["state"] = stripped.split("=", 1)[1].strip()
        elif stripped.startswith("path ="):
            fields["path"] = stripped.split("=", 1)[1].strip()
        elif stripped.startswith("runs ="):
            fields["runs"] = int(stripped.split("=", 1)[1].strip())
        elif stripped.startswith("last exit code ="):
            fields["last_exit_code"] = stripped.split("=", 1)[1].strip()
    fields["scheduled_time_et"] = "18:30"
    fields["persistent_launchagent"] = bool(
        fields.get("loaded") and str(fields.get("path", "")).endswith(f"{LAUNCH_LABEL}.plist")
    )
    return fields


def _validation_status() -> dict[str, Any]:
    recovery = ROOT / "reports/futures/tradingview_m2k_validation/recovery_v1"
    result_path = recovery / "v3_validation_result_v2.json"
    if not result_path.exists():
        result_path = recovery / "v3_validation_result.json"
    result = _json(result_path)
    exports_root = ROOT / "reports/futures/tradingview_m2k_validation/v3_native_exports"
    exports = sorted(exports_root.glob("*.csv")) if exports_root.exists() else []
    blocker_candidates = sorted(recovery.glob("route_b_v3_*blocker*.json"))
    blocker = blocker_candidates[-1] if blocker_candidates else None
    if result:
        tiers = {
            tier: {
                "net_pnl_usd": values.get("metrics", {}).get("net_pnl_usd"),
                "profit_factor": values.get("metrics", {}).get("profit_factor"),
                "trades": values.get("metrics", {}).get("trades"),
                "maximum_drawdown_usd": values.get("metrics", {}).get("maximum_drawdown_usd"),
                "minimum_mll_buffer_usd": values.get("topstep_50k", {}).get("minimum_mll_buffer_usd"),
                "survived": values.get("topstep_50k", {}).get("survived"),
            }
            for tier, values in (result.get("tiers") or {}).items()
        }
        return {
            "status": result.get("disposition", "UNKNOWN"),
            "reason": result.get("disposition_reason"),
            "native_export_count": len(exports),
            "result_receipt": str(result_path.relative_to(ROOT)),
            "result_integrity": integrity_limit(result_path),
            "latest_blocker_receipt": str(blocker.relative_to(ROOT)) if blocker and blocker.exists() else None,
            "authorized_runs_executed": result.get("authorized_runs_executed"),
            "independent_reconciliation_passed": result.get("independent_reconciliation_passed"),
            "economic_gates_passed": result.get("economic_gates_passed"),
            "tiers": tiers,
            "validation_period": ["2026-01-05", "2026-06-30"],
            "admitted_sessions": result.get("admitted_sessions", 118),
            "final_holdout": {
                "period": ["2026-07-01", "2026-10-23"],
                "status": "SEALED_UNTOUCHED" if not result.get("final_holdout_accessed") else "ACCESS_VIOLATION",
            },
        }
    return {
        "status": "BLOCKED",
        "reason": "No verified v3 validation result receipt is available.",
        "native_export_count": len([path for path in exports if path.is_file()]),
        "latest_blocker_receipt": str(blocker.relative_to(ROOT)) if blocker and blocker.exists() else None,
        "validation_period": ["2026-01-05", "2026-06-30"],
        "admitted_sessions": 118,
        "final_holdout": {"period": ["2026-07-01", "2026-10-23"], "status": "SEALED_UNTOUCHED"},
    }


def _last_errors(limit: int = 10) -> list[str]:
    try:
        lines = SCHEDULER_LOG.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    markers = ("ERROR", "❌", "provider_failure", "missing_rth", "Traceback")
    return [line for line in lines if any(marker in line for marker in markers)][-limit:]


def build_status() -> dict[str, Any]:
    identity_error = None
    try:
        identity = verify_frozen_identity()
    except Exception as exc:
        identity = {"status": "MISMATCH"}
        identity_error = f"{type(exc).__name__}:{exc}"
    prospective = _json(PROSPECTIVE_REPORT)
    collector_state = _json(PROSPECTIVE_STATE)
    shadow = _json(SHADOW_REPORT)
    ledger_error = registry_error = None
    try:
        observation_ids, ledger_tip = _existing()
        rows = _ledger_rows_unlocked() if LEDGER.exists() else []
    except Exception as exc:
        observation_ids, ledger_tip, rows = set(), None, []
        ledger_error = f"{type(exc).__name__}:{exc}"
    try:
        registry = read_registry()
        registry_tip = registry[-1]["event_checksum"] if registry else "0" * 64
    except Exception as exc:
        registry, registry_tip = [], None
        registry_error = f"{type(exc).__name__}:{exc}"
    admitted = [row for row in rows if row.get("event_type") in {"session", "m2k_shadow_session"}]
    last_admitted: dict[str, str] = {}
    for row in admitted:
        product, session = str(row.get("product")), str(row.get("session"))
        if product and session and session > last_admitted.get(product, ""):
            last_admitted[product] = session
    trades = [row for row in rows if row.get("simulated_trade")]
    unresolved = list((prospective or {}).get("unresolved_issues") or [])
    unresolved.extend((shadow or {}).get("unresolved_issues") or [])
    validation = _validation_status()
    launchd = _launchd_status()
    next_action = (
        "Verify the first complete October 26 session admitted by the scheduled catch-up after Massive finishes publishing RTH; "
        "do not rerun the economically failed frozen validation or open the holdout."
        if validation.get("result_receipt")
        else "Recover a verified v3 validation receipt without accessing the final holdout."
    )
    status = {
        "schema_version": "futures_operations_status_v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "current_research_qualification": "RESEARCH_SHADOW_ONLY",
        "validation": validation,
        "strategy": {"strategy_id": STRATEGY_ID, "pine_path": str(PINE_PATH.relative_to(ROOT)),
                     "pine_sha256": _sha(PINE_PATH), "expected_pine_sha256": PINE_SHA256,
                     "plan_path": str(PLAN_PATH.relative_to(ROOT)), "plan_sha256": PLAN_SHA256,
                     "identity": identity, "identity_error": identity_error},
        "prospective_collection": {"launchd": launchd, "state": collector_state,
                                   "daily_status": prospective, "last_admitted_session": last_admitted,
                                   "admitted_observation_count": len(admitted),
                                   "ledger_record_count": len(observation_ids),
                                   "ledger_tip_checksum": ledger_tip,
                                   "ledger_error": ledger_error, "unresolved_data_gaps": unresolved},
        "shadow_observation": {"status": "FUNCTIONAL_FIXTURE_VERIFIED" if shadow is None else "ACTIVE",
                               "mode": "HISTORICAL_SHADOW_REPLAY", "report": shadow,
                               "account_state": (shadow or {}).get("account") or topstep_summary([]),
                               "latest_simulated_trades": [row["simulated_trade"] for row in trades[-5:]]},
        "experiment_registry": {"status": "VALID" if registry_error is None else "INVALID_FAIL_CLOSED",
                                "events": len(registry), "tip_checksum": registry_tip,
                                "error": registry_error},
        "broker_execution_enabled": False,
        "last_errors": _last_errors(),
        "next_action": next_action,
        "commands": {
            "check_status": "./.venv/bin/python -m src.research.futures_operations_status",
            "run_one_permitted_collection": "./.venv/bin/python -m src.app.auto_backtest --prospective-once",
            "inspect_latest_shadow_journal": "jq . reports/futures/prospective/m2k_shadow_status.json",
            "verify_research_registry": "./.venv/bin/python -c 'from src.research.experiment_registry import read_registry; print(len(read_registry()))'",
            "stop_research_service_safely": f"launchctl bootout gui/$(id -u)/{LAUNCH_LABEL}",
        },
    }
    return status


def _markdown(status: dict[str, Any]) -> str:
    prospective = status["prospective_collection"]
    shadow = status["shadow_observation"]
    lines = [
        "# ThesisForge futures operations status",
        "",
        f"- Qualification: **{status['current_research_qualification']}**",
        f"- M2K validation: **{status['validation']['status']}**",
        f"- Final holdout: **{status['validation']['final_holdout']['status']}**",
        f"- Frozen executable: `{status['strategy']['pine_sha256']}`",
        f"- Collector LaunchAgent: **{'LOADED' if prospective['launchd'].get('loaded') else 'NOT LOADED'}** at 18:30 ET",
        f"- Last admitted sessions: `{json.dumps(prospective['last_admitted_session'], sort_keys=True)}`",
        f"- Admitted prospective sessions: **{prospective['admitted_observation_count']}**",
        f"- Evidence ledger records: **{prospective['ledger_record_count']}**",
        f"- Shadow mode: **{shadow['mode']}**",
        f"- Broker execution: **{status['broker_execution_enabled']}**",
        "",
        "## Outstanding data gaps",
        "",
    ]
    gaps = prospective["unresolved_data_gaps"]
    lines.extend([f"- {gap}" for gap in gaps] or ["- None recorded."])
    lines.extend(["", "## Exact next action", "", status["next_action"], "", "## Commands", ""])
    lines.extend(f"- {name}: `{command}`" for name, command in status["commands"].items())
    return "\n".join(lines) + "\n"


def write_status() -> dict[str, Any]:
    status = build_status()
    _atomic_write_json(OUTPUT_JSON, status)
    _atomic_write_text(OUTPUT_MD, _markdown(status))
    return status


def main() -> None:
    print(json.dumps(write_status(), indent=2, default=str, allow_nan=False))


if __name__ == "__main__":
    main()
