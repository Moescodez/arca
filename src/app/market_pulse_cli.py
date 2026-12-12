"""Phase 13-Lite — Market Pulse CLI handlers."""

from __future__ import annotations

import json
import sys
import webbrowser
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REPORTS_DIR = ROOT / "reports"


def _parse_flag(name: str, default: str = "") -> str:
    if name in sys.argv:
        idx = sys.argv.index(name)
        if idx + 1 < len(sys.argv):
            return sys.argv[idx + 1]
    return default


def _has_flag(name: str) -> bool:
    return name in sys.argv


def _parse_groups() -> list[str] | None:
    if "--groups" not in sys.argv:
        return None
    idx = sys.argv.index("--groups")
    groups: list[str] = []
    for arg in sys.argv[idx + 1 :]:
        if arg.startswith("-"):
            break
        groups.append(arg)
    return groups or None


def run_market_pulse_cmd() -> None:
    from src.research.market_pulse import format_market_pulse_console, run_market_pulse

    payload = run_market_pulse(
        groups=_parse_groups(),
        fast=not _has_flag("--full"),
        save=_has_flag("--save"),
    )
    print(format_market_pulse_console(payload))
    if _has_flag("--save"):
        print("✅ Saved to data/research/market_pulse/latest.json")
    if _has_flag("--open-browser"):
        webbrowser.open("http://127.0.0.1:8000/research/market-pulse")


def run_market_pulse_backtest_cmd() -> None:
    from src.research.market_pulse import format_backtest_console, run_market_pulse_backtest

    symbol = _parse_flag("--symbol", "SPY")
    years = int(_parse_flag("--years", "3") or "3")
    report = run_market_pulse_backtest(symbol=symbol, years=years)
    print(format_backtest_console(report))


def write_phase13_report(payload: dict | None = None) -> dict[str, str]:
    from src.research.market_pulse import load_latest_market_pulse

    data = payload or load_latest_market_pulse() or {}
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    md_path = REPORTS_DIR / f"phase13_lite_market_pulse_report_{ts}.md"
    json_path = REPORTS_DIR / f"phase13_lite_market_pulse_report_{ts}.json"

    compact = {
        "generated_at": data.get("generated_at"),
        "market_mood": data.get("market_mood"),
        "risk_mode": data.get("risk_mode"),
        "final_label": data.get("final_label"),
        "what_to_watch": data.get("what_to_watch"),
        "groups_summary": {
            k: v.get("read_label") for k, v in (data.get("groups") or {}).items()
        },
    }
    json_path.write_text(json.dumps(compact, indent=2), encoding="utf-8")

    lines = [
        "# Phase 13 Lite — Market Pulse Report",
        "",
        f"- Generated: {data.get('generated_at', '—')}",
        f"- Market mood: **{data.get('market_mood', '—')}**",
        f"- Risk mode: **{data.get('risk_mode', '—')}**",
        f"- Final label: **{data.get('final_label', '—')}**",
        "",
        "## Group reads",
        "",
    ]
    for gkey, grp in (data.get("groups") or {}).items():
        lines.append(f"- **{grp.get('label') or gkey}**: {grp.get('read_label')}")
    lines.extend(["", "## What to watch", ""])
    for w in data.get("what_to_watch") or []:
        lines.append(f"- {w}")
    lines.extend([
        "",
        "## Limitations",
        "",
        "- Rules-only context — no LLM, no trade advice, no broker execution",
        "- Refresh with `python main.py market-pulse --save` before relying on reads",
        "",
    ])
    md_path.write_text("\n".join(lines), encoding="utf-8")
    return {"markdown": str(md_path), "json": str(json_path)}
