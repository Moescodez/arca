"""Bridge from the Desk (Arca .venv) to the read-only Webull fetcher in its own environment (Stage W1).

Runs `src/desk/webull_fetch.py` with the configured interpreter as a short subprocess. It passes only WEBULL_APP_KEY and
WEBULL_APP_SECRET (read from the repository .env), plus a minimal PATH, never the rest of the environment. One request,
one JSON reply, a hard timeout, no background process. stderr is never returned (it could hold SDK diagnostics).
Results are DISPLAY_ONLY: nothing here writes the journal or any file.

    .venv/bin/python -m src.desk.webull_bridge --check        # owner's check: QQQ/TQQQ snapshot + TQQQ contracts
    .venv/bin/python -m src.desk.webull_bridge --setup-token  # first live run with 2FA: waits up to 5 min for app approval
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Optional

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "configs/desk_webull_v1.json"
FETCH = Path(__file__).resolve().parent / "webull_fetch.py"
ENV_FILE = ROOT / ".env"
KEYS = ("WEBULL_APP_KEY", "WEBULL_APP_SECRET")


def load_config(path: Path = CONFIG) -> Dict[str, Any]:
    return json.loads(Path(path).read_text())


def _credentials(env_file: Path = ENV_FILE) -> Dict[str, str]:
    """Only the two Webull keys from .env; every other line is ignored and never read into memory as a value."""
    out: Dict[str, str] = {}
    if not env_file.exists():
        return out
    for line in env_file.read_text(errors="ignore").splitlines():
        name, sep, value = line.partition("=")
        name = name.strip().removeprefix("export ").strip()
        if sep and name in KEYS:
            out[name] = value.strip().strip('"').strip("'")
    return out


def status(config: Optional[Dict[str, Any]] = None, env_file: Path = ENV_FILE) -> Dict[str, Any]:
    config = config or load_config()
    python = Path(os.path.expanduser(config["python"]))
    creds = _credentials(env_file)
    return {"environment": config["environment"], "python_found": python.exists(),
            "keys_present": all(creds.get(k) for k in KEYS), "storage": config["storage"],
            "note": "keys are never shown; only whether both are present"}


TOKEN_SETUP_TIMEOUT = 330  # the SDK waits up to 300 s for the owner to verify a new token in the Webull app


def fetch(request: Dict[str, Any], config: Optional[Dict[str, Any]] = None, env_file: Path = ENV_FILE,
          runner=subprocess.run, timeout: Optional[int] = None) -> Dict[str, Any]:
    config = config or load_config()
    timeout = timeout or config["timeout_seconds"]
    python = Path(os.path.expanduser(config["python"]))
    if request.get("action") not in config["actions"]:
        return {"refused": "action not allowed by configs/desk_webull_v1.json"}
    if not python.exists():
        return {"unavailable": f"Webull environment not found at {config['python']}"}
    creds = _credentials(env_file)
    if not all(creds.get(k) for k in KEYS):
        return {"unavailable": "WEBULL_APP_KEY and WEBULL_APP_SECRET are not set in .env"}
    payload = {**request, "environment": config["environment"]}  # the environment comes from config, never the caller
    child_env = {"PATH": "/usr/bin:/bin", "HOME": os.environ.get("HOME", ""), **creds}
    try:
        done = runner([str(python), "-I", str(FETCH), json.dumps(payload)], capture_output=True, text=True,
                      timeout=timeout, env=child_env, cwd=os.path.expanduser("~/.arca"))
    except subprocess.TimeoutExpired:
        return {"unavailable": f"Webull did not answer within {timeout} s (a new token may be waiting for verification "
                               "in the Webull app: run `python -m src.desk.webull_bridge --setup-token`)"}
    try:
        out = json.loads((done.stdout or "").strip().splitlines()[-1])
    except (IndexError, json.JSONDecodeError):
        return {"error": "the fetcher returned no JSON", "exit_code": done.returncode}
    for k, v in creds.items():  # belt and braces: no key or secret may ever leave this function
        if v and v in json.dumps(out):
            return {"error": "response contained a credential and was discarded"}
    out["exit_code"] = done.returncode
    return out


def _rows(data: Any) -> list:
    if isinstance(data, dict):
        data = data.get("data", data.get("items", []))
    return data if isinstance(data, list) else []


def near_the_money(contracts_data: Any, spot: float, *, today: Optional[str] = None, min_days: int = 7, count: int = 4) -> list:
    """From a contracts reply: the nearest expiry at least `min_days` away, then the `count` strikes closest to spot."""
    from datetime import date, timedelta
    floor = (date.fromisoformat(today) if today else date.today()) + timedelta(days=min_days)
    rows = [r for r in _rows(contracts_data) if r.get("expiration_date") and date.fromisoformat(r["expiration_date"]) >= floor]
    if not rows:
        return []
    expiry = min(r["expiration_date"] for r in rows)
    same = sorted((r for r in rows if r["expiration_date"] == expiry), key=lambda r: abs(float(r["strike_price"]) - spot))
    return [r["symbol"] for r in same[:count]]


def compact(result: Dict[str, Any], fields: tuple) -> Any:
    """A short view of a fetch result: status plus the named fields of each row, so the owner can paste it."""
    if "data" not in result:
        return result
    return {"status_code": result.get("status_code"), "rows": [{k: r.get(k) for k in fields if k in r} for r in _rows(result["data"])[:12]],
            "row_count": len(_rows(result["data"])), "fields_available": sorted({k for r in _rows(result["data"])[:3] for k in r})}


def _num(v: Any) -> Optional[float]:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if x == x else None


def assess_options(result: Dict[str, Any], *, mode: str = "live", now=None) -> list:
    """Normalise Webull option-snapshot rows and run the Desk's own quote gate and risk check on each.
    Display only: nothing is stored. Webull's Greeks and IV are labelled VENDOR (not Arca's model)."""
    from datetime import datetime, timezone
    from src.desk import options_math, risk
    out = []
    fetched = result.get("fetched_at")
    for r in _rows(result.get("data")):
        sym = str(r.get("symbol") or "")
        right = "call" if len(sym) > 9 and sym[-9] == "C" else "put" if len(sym) > 9 and sym[-9] == "P" else None
        bid, ask = _num(r.get("bid")), _num(r.get("ask"))
        qt = r.get("quote_time")
        quote_iso = datetime.fromtimestamp(qt / 1000, timezone.utc).isoformat() if isinstance(qt, (int, float)) else None
        delay = _num(r.get("delay_minutes"))
        quote = {"contract": sym, "source": "WEBULL_OPENAPI", "fetched_at": fetched, "bid": bid, "ask": ask,
                 "open_interest": int(_num(r.get("open_interest")) or 0) if r.get("open_interest") is not None else None,
                 "quote_time": quote_iso, "feed_delay_seconds": None if delay is None else delay * 60}
        gate = options_math.quote_quality(quote, now=now)
        check = risk.risk_check("long_call" if right == "call" else "long_put", premium=ask, mode=mode) if right and ask else None
        out.append({"symbol": sym, "right": right, "bid": bid, "ask": ask,
                    "mid": round((bid + ask) / 2, 4) if bid and ask else None,
                    "spread_pct_of_mid": options_math.spread_pct_of_mid(bid, ask) if bid and ask else None,
                    "last": _num(r.get("price")), "quote_time": quote_iso, "delay_minutes": delay,
                    "open_interest": quote["open_interest"], "volume": _num(r.get("volume")),
                    "vendor_greeks": {k: _num(r.get(k)) for k in ("imp_vol", "delta", "gamma", "theta", "vega", "rho")},
                    "vendor_label": "VENDOR (Webull) values: not Arca's model, not a forecast",
                    "quote_gate": gate.get("status"), "quote_gate_reasons": gate.get("reasons", []),
                    "risk_verdict": check.get("verdict") if check else None,
                    "max_loss_per_contract_usd": check.get("max_loss_per_contract_usd") if check else None,
                    "max_contracts": check.get("max_contracts") if check else None})
    return out


def auto_observations(*, now=None) -> Dict[str, Any]:
    """Checklist observations from Webull: QQQ levels from 5-minute bars, the QQQ snapshot price, and event risk from
    today's US economic calendar. Display and evaluation only; nothing is stored."""
    from datetime import datetime, timezone
    from src.desk import webull_levels as L
    now = now or datetime.now(timezone.utc)
    bars = fetch({"action": "stock_bars", "symbols": ["QQQ"], "timespan": "M5", "count": 1200})
    lv = L.levels(L.extract_bars(bars.get("data"), "QQQ")) if "data" in bars else {"observations": {}, "meta": {"error": bars}}
    obs = dict(lv["observations"])
    snap = fetch({"action": "stock_snapshot", "symbols": ["QQQ"]})
    row = next((r for r in _rows(snap.get("data")) if r.get("symbol") == "QQQ"), None)
    if row and _num(row.get("price")) and isinstance(row.get("quote_time"), (int, float)):
        obs["qqq_last"] = {"value": _num(row["price"]), "source": "WEBULL_OPENAPI",
                           "observed_at": datetime.fromtimestamp(row["quote_time"] / 1000, timezone.utc).isoformat()}
    day = now.astimezone(L.ET).date().isoformat()
    cal = fetch({"action": "economic_calendar", "start_date": day, "end_date": day})
    risk = L.event_risk(cal.get("data"), now) if "data" in cal else {"error": cal}
    if risk.get("observation"):
        obs["event_within_block"] = risk["observation"]
    return {"observations": obs, "levels_meta": lv.get("meta"), "event_risk": risk,
            "diagnostics": {"bars_fields_available": L.raw_bar_fields(bars.get("data")),
                            "bars_status": bars.get("status_code"), "calendar_status": cal.get("status_code")},
            "storage": "DISPLAY_ONLY: not stored"}


def check() -> Dict[str, Any]:
    stock = fetch({"action": "stock_snapshot", "symbols": ["TQQQ", "QQQ"]})
    spot = next((float(r["price"]) for r in _rows(stock.get("data")) if r.get("symbol") == "TQQQ" and r.get("price")), None)
    out = {"status": status(), "stock_snapshot": compact(stock, ("symbol", "price", "bid", "ask", "quote_time"))}
    if spot is None:
        return out
    contracts = fetch({"action": "option_contracts", "underlying": "TQQQ", "option_type": "CALL",
                       "strike_gte": round(spot * 0.85, 2), "strike_lte": round(spot * 1.15, 2)})
    symbols = near_the_money(contracts.get("data"), spot)
    out["option_contracts"] = {**compact(contracts, ("symbol", "expiration_date", "strike_price")), "picked": symbols}
    if symbols:
        snap = fetch({"action": "option_snapshot", "symbols": symbols})
        out["option_snapshot"] = compact(snap, ("symbol", "bid", "ask", "price", "imp_vol", "delta", "gamma", "theta",
                                                 "vega", "open_interest", "volume", "quote_time", "delay_minutes"))
        out["desk_assessment"] = assess_options(snap)
    auto = auto_observations()
    out["auto_checklist"] = {"observations": {k: v["value"] for k, v in auto["observations"].items()},
                             "levels_meta": auto["levels_meta"], "diagnostics": auto["diagnostics"],
                             "event_risk": {k: auto["event_risk"].get(k) for k in ("events_total", "events_parsed", "near", "near_but_not_high_impact", "fields_available", "error")}}
    return out


def check_flow(contract: str = "MNQZ6", fetcher=None) -> Dict[str, Any]:
    """One owner-run probe of every order-flow read: status code, what parsed, and the fields Webull returned.
    Nothing is stored; the printout is for confirming the reply layouts and data permissions."""
    from src.desk import webull_orderflow
    fetcher = fetcher or fetch
    probes = {"footprint QQQ M1": {"action": "footprint", "symbols": ["QQQ"], "timespan": "M1", "count": 30},
              "trades QQQ": {"action": "trade_ticks", "symbol": "QQQ", "count": 50},
              "capital flow QQQ": {"action": "capital_flow", "symbol": "QQQ"},
              "closing auction QQQ": {"action": "auction_imbalance", "symbol": "QQQ", "auction": "PRE_CLOSE"},
              f"futures footprint {contract}": {"action": "futures_footprint", "symbols": [contract], "timespan": "M1", "count": 30},
              f"futures depth {contract}": {"action": "futures_depth", "symbol": contract},
              f"futures trades {contract}": {"action": "futures_ticks", "symbol": contract, "count": 50}}
    out = {}
    for name, req in probes.items():
        res = fetcher(req)
        flow = webull_orderflow.summarize(res) or {}
        out[name] = {"status_code": res.get("status_code"), "problem": res.get("refused") or res.get("unavailable") or res.get("error"),
                     "webull_error": res.get("webull_error"),
                     "fields_available": flow.get("fields_available"),
                     "parsed": {k: flow[k] for k in ("bars_returned", "bars_with_buy_sell", "totals", "trades_returned", "delta",
                                                     "neutral_volume", "unclassified_volume", "volume_by_side_value", "row_count", "note") if k in flow}}
        if res.get("status_code") not in (None, 200) and isinstance(res.get("data"), dict):
            out[name]["webull_message"] = {k: res["data"].get(k) for k in ("code", "msg", "message", "error_code") if k in res["data"]}
    return {"environment": load_config()["environment"], "storage": "DISPLAY_ONLY: not stored", "probes": out}


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["--check-flow"]:
        print(json.dumps(check_flow(*(argv[1:2] or [])), indent=1, default=str))
        return 0
    if argv[:1] == ["--setup-token"]:
        print("Connecting to Webull. If the Webull app asks you to verify (SMS code), approve it now; waiting up to 5 minutes...")
        out = fetch({"action": "stock_snapshot", "symbols": ["QQQ"]}, timeout=TOKEN_SETUP_TIMEOUT)
        print(json.dumps({"status": status(), "result": out}, indent=1, default=str)[:20000])
        return 0
    if argv[:1] != ["--check"]:
        print(json.dumps(status(), indent=1))
        return 0
    print(json.dumps(check(), indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
