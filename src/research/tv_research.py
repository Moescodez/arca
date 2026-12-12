"""Storage-light TradingView research pipeline: package -> operator native run -> official export -> import -> analysis.

Policy: configs/tradingview_research_v1.json and configs/research_storage_v1.json. Reuses the List-of-trades parser in
src/research/tradingview_packet.py (the C1 packet itself is unchanged). No TradingView automation, scraping or candle
downloads: the operator runs the Strategy Tester and exports; Arca stores the exports once, by hash, with a compact record.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from src.research.bounded_io import read_bounded_regular_file
from src.research import storage_guard
from src.research.experiment_registry import append_event, read_registry
from src.research.tradingview_packet import _native_trades

ROOT = Path(__file__).resolve().parents[2]
POLICY = ROOT / "configs" / "tradingview_research_v1.json"
PACKAGES = ROOT / "tradingview" / "packages"
RUNS = ROOT / "reports" / "research" / "tv_runs"
REQUIRED = ("package_id", "strategy_id", "version", "hypothesis", "rules", "pine_path", "symbol", "market", "timeframe", "start", "end",
            "session", "timezone", "rollover", "warmup", "commission_per_contract_per_side", "slippage_ticks", "limit_verify_ticks",
            "order_size", "tick_value", "deep_backtesting", "bar_magnifier", "partition")
FINGERPRINT_FIELDS = ("strategy_id", "version", "pine_sha256", "symbol", "timeframe", "start", "end", "session", "timezone", "rollover",
                      "commission_per_contract_per_side", "slippage_ticks", "limit_verify_ticks", "order_size", "deep_backtesting",
                      "bar_magnifier", "scenario")


class ResearchRefused(ValueError):
    pass


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def policy() -> dict[str, Any]:
    return json.loads(POLICY.read_text())


def fingerprint(pkg: dict[str, Any]) -> str:
    return _sha(json.dumps({k: pkg.get(k) for k in FINGERPRINT_FIELDS}, sort_keys=True).encode())


def check_window(market: str, start: str, end: str, pol: dict | None = None) -> None:
    p = pol or policy()
    if not start or not end:
        raise ResearchRefused("an explicit start and end date is required")
    s, e = date.fromisoformat(start), date.fromisoformat(end)
    if e < s:
        raise ResearchRefused("end is before start")
    if market.upper() in p["index_futures"]:
        for w in p["protected_windows"]:
            if s <= date.fromisoformat(w["to"]) and e >= date.fromisoformat(w["from"]):
                raise ResearchRefused(f"{start}..{end} overlaps a protected window {w['from']}..{w['to']} ({w['reason']})")


def prior_runs(fp: str) -> list[dict[str, Any]]:
    return [r for r in read_registry() if r.get("event_type") == "research_decision"
            and (r.get("payload") or {}).get("fingerprint") == fp]


def make_package(pkg: dict[str, Any], *, write: bool = True) -> dict[str, Any]:
    missing = [k for k in REQUIRED if pkg.get(k) in (None, "")]
    if missing:
        raise ResearchRefused("package is missing: " + ", ".join(missing))
    check_window(pkg["market"], pkg["start"], pkg["end"])
    pine = (ROOT / pkg["pine_path"]).read_bytes()
    out = {**pkg, "pine_sha256": _sha(pine), "scenario": pkg.get("scenario", "base")}
    out["fingerprint"] = fingerprint(out)
    out["duplicates"] = [r["name"] for r in prior_runs(out["fingerprint"])]
    if write:
        PACKAGES.mkdir(parents=True, exist_ok=True)
        target = PACKAGES / f"{pkg['package_id']}.json"
        if target.exists() and json.loads(target.read_text()).get("fingerprint") != out["fingerprint"]:
            raise ResearchRefused(f"{target.name} exists with a different configuration; use a new package_id or version")
        target.write_text(json.dumps(out, indent=1) + "\n")
    return out


def read_properties(xlsx: Path) -> dict[str, str]:
    """The 'Properties' sheet of a Strategy Tester XLSX export, as name -> value."""
    import openpyxl
    wb = openpyxl.load_workbook(xlsx, read_only=True, data_only=True)
    name = next((n for n in wb.sheetnames if n.lower().startswith("propert")), None)
    if name is None:
        return {}
    return {str(r[0]).strip(): str(r[1]).strip() for r in wb[name].iter_rows(values_only=True) if r and r[0] is not None and len(r) > 1}


def analyze(trades: list[dict[str, Any]], tick_value: float, *, seed: int = 20261113) -> dict[str, Any]:
    if not trades:
        return {"trades": 0}
    net = np.array([t["net"] for t in trades])
    fees = np.array([t["fees"] for t in trades])
    qty = np.array([t["quantity"] for t in trades])
    days = [t["entry_time"][:10] for t in trades]
    years = sorted({d[:4] for d in days})
    cum = np.cumsum(net)
    peak = np.maximum.accumulate(np.concatenate(([0.0], cum)))[1:]
    streak = run = 0
    for x in net:
        run = run + 1 if x < 0 else 0
        streak = max(streak, run)
    wins, losses = net[net > 0], net[net <= 0]
    by_day: dict[str, float] = {}
    for d, x in zip(days, net):
        by_day[d] = by_day.get(d, 0.0) + x
    dvals = np.array(list(by_day.values()))
    rng = np.random.default_rng(seed)
    # Preserve the RNG sequence without allocating 2000 x session-count arrays.
    boot = np.empty(2000)
    for i in range(2000):
        idx = rng.integers(0, len(dvals), size=len(dvals))
        boot[i] = dvals[idx].sum() / len(net)
    top = np.sort(net)[::-1][:max(1, int(np.ceil(.05 * len(net))))]
    span = (date.fromisoformat(max(days)) - date.fromisoformat(min(days))).days / 365.25 or 1 / 252
    return {
        "trades": len(net), "first": min(days), "last": max(days), "trades_a_year": len(net) / span,
        "gross_usd": float((net + fees).sum()), "fees_usd": float(fees.sum()), "net_usd": float(net.sum()),
        "win_rate": float((net > 0).mean()), "avg_win_usd": float(wins.mean()) if len(wins) else None,
        "avg_loss_usd": float(losses.mean()) if len(losses) else None, "expectancy_usd": float(net.mean()),
        "profit_factor": float(wins.sum() / -losses.sum()) if losses.sum() < 0 else None,
        "max_closed_drawdown_usd": float((peak - cum).max()), "worst_losing_streak": streak, "worst_day_usd": float(dvals.min()),
        "best_5pct_share_of_net": float(top.sum() / net.sum()) if net.sum() > 0 else None,
        "by_year_net_usd": {y: float(sum(x for d, x in zip(days, net) if d[:4] == y)) for y in years},
        "net_with_extra_ticks_each_side": {k: float((net - 2 * k * tick_value * qty).sum()) for k in (1, 2, 3)},
        "expectancy_ci90_day_block": [float(np.quantile(boot, .05)), float(np.quantile(boot, .95))],
        "not_verifiable_from_exports": ["intraday equity path and funded-account floor breaches (closed trades only)",
                                        "fill realism (TradingView broker emulator)", "R multiples (no stop distance in the export)",
                                        "data the Strategy Tester used (no candles retained)"],
    }


def import_run(package_path: Path, exports: list[Path], operator: dict[str, Any], *, record: bool = True,
               fixture: bool = False) -> dict[str, Any]:
    pkg = json.loads(read_bounded_regular_file(package_path, maximum_bytes=256_000, label="package"))
    if not all(re.fullmatch(r"[A-Za-z0-9_-]{1,100}", str(pkg.get(k, ""))) for k in ("package_id", "scenario")):
        raise ResearchRefused("package_id and scenario must be simple names")
    if fingerprint(pkg) != pkg.get("fingerprint"):
        raise ResearchRefused("package fingerprint mismatch")
    if not exports or len(exports) > 16:
        raise ResearchRefused("provide between 1 and 16 exports")
    check_window(pkg["market"], pkg["start"], pkg["end"])
    blobs = []
    remaining = 24_000_000
    for p in exports:
        blob = read_bounded_regular_file(p, maximum_bytes=remaining, label="export")
        remaining -= len(blob)
        blobs.append((p, blob))
    if len({_sha(b) for _, b in blobs}) != len(blobs):
        raise ResearchRefused("duplicate export content in the same request")
    storage = storage_guard.check(sum(len(b) for _, b in blobs) / 1e6 + .05)
    trades, cum_ok = [], {}
    for p, b in blobs:
        part = _native_trades(b.decode("utf-8-sig"))
        cum_ok[Path(p).name] = all(abs(c - t["cumulative"]) < .02 for c, t in zip(np.cumsum([t["net"] for t in part]), part))
        trades.extend(part)
    if not all(cum_ok.values()):
        raise ResearchRefused("export cumulative P&L does not reconcile")
    if not trades:
        raise ResearchRefused("no closed trades to ingest; empty-run evidence needs a separate receipt")
    trades.sort(key=lambda t: t["entry_time"])
    for t in trades:                                      # trades must stay inside the package dates and outside protected windows
        check_window(pkg["market"], t["entry_time"][:10], t["exit_time"][:10])
        if not (pkg["start"] <= t["entry_time"][:10] <= t["exit_time"][:10] <= pkg["end"]):
            raise ResearchRefused(f"trade on {t['entry_time'][:10]} is outside the package dates")
    hashes = sorted(_sha(b) for _, b in blobs)
    fp = pkg["fingerprint"]
    run_id = f"TV-RUN-{pkg['package_id']}-{pkg.get('scenario', 'base')}-{fp[:12]}" + ("-FIXTURE" if fixture else "")
    for prior in prior_runs(fp):
        if fixture:
            continue
        if sorted((prior.get("payload") or {}).get("export_sha256", [])) == hashes:
            return {"run_id": prior["name"], "duplicate_of": prior["name"], "note": "these exports were already imported; nothing written"}
        raise ResearchRefused(f"{prior['name']} already holds a different run for this exact configuration; never overwritten")
    props_check = None
    xlsx = operator.get("xlsx")
    if xlsx:
        props = read_properties(Path(xlsx))
        props_check = {"properties": props}
    result = {"run_id": run_id, "package_id": pkg["package_id"], "fingerprint": fp, "fixture": fixture,
              "label": "TEST FIXTURE: not a real backtest" if fixture else policy()["label"],
              "export_sha256": hashes, "operator": {k: v for k, v in operator.items() if k != "xlsx"}, "properties_check": props_check,
              "metrics": {**analyze(trades, pkg["tick_value"]), "checks": {"cumulative_matches_running_sum_per_export": cum_ok}}, "storage": storage, "imported_at": datetime.now(timezone.utc).isoformat()}
    if record and not fixture:
        run_dir = RUNS / run_id
        # Never replace evidence left by an interrupted import. Reconcile it explicitly.
        run_dir.parent.mkdir(parents=True, exist_ok=True)
        try:
            run_dir.mkdir()
        except FileExistsError as exc:
            raise ResearchRefused("run directory already exists; preserve and reconcile it") from exc
        (run_dir / "exports").mkdir()
        for p, b in blobs:
            dest = run_dir / "exports" / f"{_sha(b)[:16]}_{Path(p).name}"
            if not dest.exists():
                dest.write_bytes(b)
        (run_dir / "RECORD.json").write_text(json.dumps(result, indent=1) + "\n")
        m = result["metrics"]
        append_event({"event_id": _sha(run_id.encode()), "event_type": "research_decision", "name": run_id,
                      "instrument": pkg["symbol"], "recorded_at": result["imported_at"],
                      "payload": {"fingerprint": fp, "package": pkg["package_id"], "export_sha256": hashes, "label": result["label"],
                                  "partition": pkg["partition"], "trades": m["trades"], "net_usd": m["net_usd"],
                                  "lookahead_banner": operator.get("lookahead_banner", "UNKNOWN")},
                      "source": "src/research/tv_research.py", "broker_execution_enabled": False})
    return result
