"""`python main.py research-operator <command>`: the v0.3 operator CLI wired to ARCA's canonical pieces.

Delegates to `arca_operator.cli.main` after:
* defaulting the state directory to `reports/research/arca_operator/state` (local, outside iCloud);
* regenerating `sealed_holdouts.json` from `src/data_acquisition/protected.py` on every start;
* replacing the kit's standalone JSONL memory with `CanonicalRegistry`;
* exposing ARCA's frozen engine through `ARCA_REPLAY_EXECUTOR` and adding the engine reproduction specs
  (`c1-replay-<contract>-<variant>`) to the catalog;
* refusing paid Claude API use unless the owner has approved it (`ARCA_PAID_API_APPROVED=1`).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from src.research import arca_operator_bridge as bridge

PAID_COMMANDS = {"llm-smoke", "select", "explain"}


def tv_probe() -> int:
    """Non-interactive TradingView check for ARCA's own (Python) MCP route.

    The kit's probe builds its token store before it checks for tokens, which creates ~/.arca/secrets. A fresh
    machine, or the sandbox, then fails with a raw traceback. This probe checks first, creates nothing, and maps
    every failure to one line in the kit's failure taxonomy. Exit codes: 0 authenticated, 3 owner login needed,
    4 other failure."""
    import asyncio
    import json
    from arca_operator import tv_mcp
    tokens = tv_mcp.DEFAULT_SECRET_DIR / "tradingview_mcp.tokens.json"
    if not tokens.is_file():
        print(json.dumps({"authenticated": False, "reason": "no ARCA TradingView login stored",
                          "owner_action": "run in a normal terminal: .venv/bin/python main.py research-operator tv-login"}))
        return 3

    async def go() -> dict:
        async with tv_mcp.connect_direct(interactive=False) as tv:
            v = await tv.call("validate-pine-script", {"code": '//@version=6\nindicator("ARCA connectivity probe")\nplot(close)\n'})
            return {"authenticated": True, "pine_validates": v.get("valid"), "tools": len(await tv.tool_names())}
    try:
        print(json.dumps(asyncio.run(go())))
        return 0
    except BaseException as exc:  # noqa: BLE001 - reported, never re-raised with tokens in a traceback
        err = tv_mcp.map_transport_error(exc)
        login = isinstance(err, tv_mcp.AuthError)
        print(json.dumps({"authenticated": False, "error": type(err).__name__, "detail": str(err)[:300],
                          **({"owner_action": "rerun tv-login"} if login else {})}))
        return 3 if login else 4


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["tv-probe"]:
        return tv_probe()
    if os.environ.get("ARCA_PAID_API_APPROVED") != "1":
        if os.environ.get("ARCA_LLM_ENABLED") == "1" or (argv and argv[0] in PAID_COMMANDS):
            print("refused: paid Claude API use is disabled by the owner (set ARCA_PAID_API_APPROVED=1 only after approval)")
            return 2
        os.environ["ARCA_LLM_ENABLED"] = "0"
    state = Path(os.environ.setdefault("ARCA_OPERATOR_STATE", str(bridge.DEFAULT_STATE)))
    os.environ.setdefault("ARCA_REPLAY_EXECUTOR", "src.research.arca_operator_bridge:replay_executor_factory")
    os.environ.pop("ARCA_SEALED_HOLDOUTS", None)  # the repository is the single source of protected windows
    bridge.write_sealed_holdouts(state)

    from arca_operator import cli as kit_cli
    kit_cli.DEFAULT_STATE = state
    kit_cli._registry = lambda _state: bridge.CanonicalRegistry()
    bridge.register_engines()
    bridge.apply_engine_confirmations()
    kit_cli.CATALOG.update(bridge.REPLAY_CATALOG)
    from src.research.arca_operator_gold import GOLD_CATALOG
    kit_cli.CATALOG.update(GOLD_CATALOG)
    if argv and not any(a == "--state-dir" or a.startswith("--state-dir=") for a in argv):
        argv = ["--state-dir", str(state), *argv]
    return kit_cli.main(argv)


if __name__ == "__main__":
    raise SystemExit(main())
