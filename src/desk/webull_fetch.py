"""Read-only Webull market-data fetch for the Desk (Stage W1). Runs ONLY in the separate Webull environment:

    ~/.arca/webull-venv/bin/python src/desk/webull_fetch.py '<request json>'

Standard library plus `webull.core` and `webull.data` only. It never imports `webull.trade`, never streams, and writes no
file except the SDK's own access-token cache, pinned to ~/.arca/webull-token (mode 0700, outside the repository). The
SDK's default log file is suppressed. It prints one JSON object to stdout. Keys come from the environment
variables WEBULL_APP_KEY and WEBULL_APP_SECRET, passed in by src/desk/webull_bridge.py, and are never printed.
Read actions only: stock_snapshot, option_contracts, option_snapshot, stock_bars (QQQ/TQQQ/SQQQ, <= 1200 bars),
economic_calendar (US, <= 7 days), and the order-flow reads added 2026-11-24 (owner: "add webull order flow to the desk"):
footprint (buy/sell volume per bar), trade_ticks (latest trades), capital_flow (order-size inflow/outflow),
auction_imbalance (Nasdaq NOII, opening or closing cross), futures_footprint, futures_depth and futures_ticks
(MNQ/NQ/MES/ES/MGC/GC contracts). All display only.
"""
from __future__ import annotations

import io
import json
import logging
import os
import re
import sys
from datetime import date, datetime, timezone

HOSTS = {"sandbox": "api.sandbox.webull.com", "production": "api.webull.com"}
UNDERLYINGS = {"QQQ", "TQQQ", "SQQQ"}
OPTION_UNDERLYINGS = {"TQQQ", "SQQQ"}
OCC = re.compile(r"^(TQQQ|SQQQ)\d{6}[CP]\d{8}$")
MAX_SYMBOLS = 20
TIMESPANS = {"M1", "M5", "M15", "D"}
FLOW_TIMESPANS = {"S5", "S15", "M1", "M5", "M15"}
SESSIONS = {"RTH", "PRE", "ATH"}
FUTURES = re.compile(r"^(MNQ|NQ|MES|ES|MGC|GC)[FGHJKMNQUVXZ]\d{1,2}$")
ACTIONS = ("stock_snapshot", "option_contracts", "option_snapshot", "stock_bars", "economic_calendar", "footprint",
           "trade_ticks", "capital_flow", "auction_imbalance", "futures_footprint", "futures_depth", "futures_ticks")


class Refused(ValueError):
    pass


def validate(request: dict) -> dict:
    """Allow-list every field. Anything outside the three read actions and the Nasdaq symbols is refused."""
    if not isinstance(request, dict):
        raise Refused("request must be a JSON object")
    action, env = request.get("action"), request.get("environment", "sandbox")
    if env not in HOSTS:
        raise Refused("environment must be sandbox or production")
    if action == "stock_snapshot":
        symbols = [str(s).upper() for s in request.get("symbols") or []]
        if not symbols or len(symbols) > MAX_SYMBOLS or not set(symbols) <= UNDERLYINGS:
            raise Refused(f"stock_snapshot symbols must be 1-{MAX_SYMBOLS} of {sorted(UNDERLYINGS)}")
        return {"action": action, "environment": env, "symbols": symbols}
    if action == "option_contracts":
        underlying = str(request.get("underlying") or "").upper()
        if underlying not in OPTION_UNDERLYINGS:
            raise Refused(f"underlying must be one of {sorted(OPTION_UNDERLYINGS)}")
        out = {"action": action, "environment": env, "underlying": underlying}
        if request.get("expiry"):
            out["expiry"] = date.fromisoformat(str(request["expiry"])).isoformat()
        if request.get("option_type"):
            if request["option_type"] not in ("CALL", "PUT"):
                raise Refused("option_type must be CALL or PUT")
            out["option_type"] = request["option_type"]
        for k in ("strike_gte", "strike_lte"):
            if request.get(k) is not None:
                v = float(request[k])
                if not 0 < v < 100000:
                    raise Refused(f"{k} out of range")
                out[k] = v
        return out
    if action == "option_snapshot":
        symbols = [str(s).upper().replace(" ", "") for s in request.get("symbols") or []]
        if not symbols or len(symbols) > MAX_SYMBOLS or not all(OCC.match(s) for s in symbols):
            raise Refused(f"option_snapshot needs 1-{MAX_SYMBOLS} TQQQ/SQQQ OCC symbols like TQQQ261218C00080000")
        return {"action": action, "environment": env, "symbols": symbols}
    if action == "stock_bars":
        symbols = [str(s).upper() for s in request.get("symbols") or []]
        if not symbols or len(symbols) > 3 or not set(symbols) <= UNDERLYINGS:
            raise Refused(f"stock_bars symbols must be 1-3 of {sorted(UNDERLYINGS)}")
        timespan = request.get("timespan", "M5")
        if timespan not in TIMESPANS:
            raise Refused(f"timespan must be one of {sorted(TIMESPANS)}")
        count = request.get("count", 1200)
        if not isinstance(count, int) or isinstance(count, bool) or not 1 <= count <= 1200:
            raise Refused("count must be a whole number from 1 to 1200")
        return {"action": action, "environment": env, "symbols": symbols, "timespan": timespan, "count": count}
    if action == "economic_calendar":
        start = date.fromisoformat(str(request.get("start_date") or date.today().isoformat()))
        end = date.fromisoformat(str(request.get("end_date") or start.isoformat()))
        if not 0 <= (end - start).days <= 7:
            raise Refused("economic_calendar range must be 0-7 days")
        return {"action": action, "environment": env, "start_date": start.isoformat(), "end_date": end.isoformat()}
    if action in ("footprint", "futures_footprint"):
        futures = action == "futures_footprint"
        symbols = [str(s).upper() for s in request.get("symbols") or []]
        ok = all(FUTURES.match(s) for s in symbols) if futures else set(symbols) <= UNDERLYINGS
        if not symbols or len(symbols) > 3 or not ok:
            raise Refused("symbols must be 1-3 contracts like MNQZ6" if futures else f"symbols must be 1-3 of {sorted(UNDERLYINGS)}")
        timespan = request.get("timespan", "M1")
        if timespan not in FLOW_TIMESPANS:
            raise Refused(f"timespan must be one of {sorted(FLOW_TIMESPANS)}")
        session = request.get("session", "RTH")
        if session not in SESSIONS:
            raise Refused(f"session must be one of {sorted(SESSIONS)}")
        return {"action": action, "environment": env, "symbols": symbols, "timespan": timespan,
                "count": _count(request, 200, 1200), "session": session}
    if action in ("trade_ticks", "capital_flow", "auction_imbalance", "futures_depth", "futures_ticks"):
        symbol = str(request.get("symbol") or "").upper()
        if action.startswith("futures_"):
            if not FUTURES.match(symbol):
                raise Refused("symbol must be one contract like MNQZ6 (MNQ, NQ, MES, ES, MGC or GC)")
        elif symbol not in UNDERLYINGS:
            raise Refused(f"symbol must be one of {sorted(UNDERLYINGS)}")
        out = {"action": action, "environment": env, "symbol": symbol}
        if action == "trade_ticks":
            out["count"] = _count(request, 200, 1000)
        elif action == "futures_ticks":
            out["count"] = _count(request, 200, 1200)
        elif action == "capital_flow":
            out["count"] = _count(request, 5, 5)
        elif action == "futures_depth":
            out["depth"] = _count(request, 10, 20, key="depth")
        else:
            side = request.get("auction", "PRE_CLOSE")
            if side not in ("PRE_OPEN", "PRE_CLOSE"):
                raise Refused("auction must be PRE_OPEN or PRE_CLOSE")
            kind = request.get("kind", "snapshot")
            if kind not in ("snapshot", "bars"):
                raise Refused("kind must be snapshot or bars")
            out.update(auction=side, kind=kind)
        return out
    raise Refused("action must be one of " + ", ".join(ACTIONS))


def _count(request: dict, default: int, maximum: int, key: str = "count") -> int:
    value = request.get(key, default)
    if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= maximum:
        raise Refused(f"{key} must be a whole number from 1 to {maximum}")
    return value


def run(request: dict, environ=os.environ) -> dict:
    req = validate(request)
    key, secret = environ.get("WEBULL_APP_KEY"), environ.get("WEBULL_APP_SECRET")
    if not key or not secret:
        raise Refused("WEBULL_APP_KEY and WEBULL_APP_SECRET are not set in .env")
    from webull.core.client import ApiClient            # data side only; webull.trade is never imported
    from webull.data.common.category import Category
    from webull.data.data_client import DataClient
    client = ApiClient(key, secret, "us")
    client.add_endpoint("us", HOSTS[req["environment"]])
    token_dir = os.path.expanduser(environ.get("ARCA_WEBULL_TOKEN_DIR", "~/.arca/webull-token"))
    os.makedirs(token_dir, mode=0o700, exist_ok=True)
    os.chmod(token_dir, 0o700)
    client.set_token_dir(token_dir)
    # Setting a stream logger first stops DataClient from creating its default file log in the working directory.
    client.set_stream_logger(log_level=logging.ERROR, stream=io.StringIO())
    data = DataClient(client)
    if req["action"] == "stock_snapshot":
        res = data.market_data.get_snapshot(",".join(req["symbols"]), Category.US_ETF.name)
    elif req["action"] == "option_contracts":
        res = data.instrument.list_option_contracts(
            category=Category.US_OPTION.name, underlying_symbols=req["underlying"], start_date=req.get("expiry"),
            option_type=req.get("option_type"), strike_price_gte=req.get("strike_gte"), strike_price_lte=req.get("strike_lte"))
    elif req["action"] == "option_snapshot":
        res = data.option_market_data.get_option_snapshot(",".join(req["symbols"]), Category.US_OPTION.name)
    elif req["action"] == "stock_bars":
        res = data.market_data.get_batch_history_bar(req["symbols"], Category.US_ETF.name, req["timespan"], str(req["count"]))
    elif req["action"] == "economic_calendar":
        res = data.fundamentals.get_economic_calendars(region="US", start_date=req["start_date"], end_date=req["end_date"])
    elif req["action"] == "footprint":
        res = data.market_data.get_footprint(",".join(req["symbols"]), Category.US_ETF.name, req["timespan"],
                                             str(req["count"]), trading_sessions=req["session"])
    elif req["action"] == "trade_ticks":
        res = data.market_data.get_tick(req["symbol"], Category.US_ETF.name, str(req["count"]))
    elif req["action"] == "capital_flow":     # the SDK documents US_STOCK only; ETFs may be refused by Webull
        res = data.fundamentals.get_capital_flow(req["symbol"], Category.US_STOCK.name, req["count"])
    elif req["action"] == "auction_imbalance":  # Nasdaq NOII; the SDK documents US_STOCK only
        noii = data.market_data.get_noii_snapshot if req["kind"] == "snapshot" else data.market_data.get_noii_bars
        res = noii(req["symbol"], Category.US_STOCK.name, req["auction"])
    elif req["action"] == "futures_footprint":
        res = data.futures_market_data.get_futures_footprint(",".join(req["symbols"]), Category.US_FUTURES.name,
                                                             req["timespan"], str(req["count"]), trading_sessions=req["session"])
    elif req["action"] == "futures_depth":
        res = data.futures_market_data.get_futures_depth(req["symbol"], Category.US_FUTURES.name, str(req["depth"]))
    else:
        res = data.futures_market_data.get_futures_tick(req["symbol"], Category.US_FUTURES.name, str(req["count"]))
    try:
        body = res.json()
    except Exception:
        body = None
    if any(m == "webull.trade" or m.startswith("webull.trade.") for m in sys.modules):
        raise Refused("a trading module was loaded; refusing to return data")
    return {"source": "WEBULL_OPENAPI", "environment": req["environment"], "action": req["action"],
            "fetched_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "status_code": getattr(res, "status_code", None), "data": body,
            "storage": "DISPLAY_ONLY: not stored", "trade_modules_loaded": False}


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    try:
        out = run(json.loads(argv[0]) if argv else {})
        code = 0 if out.get("status_code") == 200 else 2
    except Refused as exc:
        out, code = {"refused": str(exc)}, 1
    except Exception as exc:  # never echo request internals, which can include signed headers
        out, code = {"error": type(exc).__name__}, 3
        if hasattr(exc, "error_code") or hasattr(exc, "http_status"):   # Webull ServerException: status, code, message only
            out["webull_error"] = {"http_status": getattr(exc, "http_status", None),
                                   "code": str(getattr(exc, "error_code", ""))[:80],
                                   "message": str(getattr(exc, "error_msg", ""))[:200]}
    print(json.dumps(out, default=str))
    return code


if __name__ == "__main__":
    sys.exit(main())
