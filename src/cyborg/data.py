"""The CYBORG-LEADER-v1 daily-bar store: collection from Massive and reading for the screen.

Every session is checked against the owner's forward-collection authorization before any request, and again before the
store is read (forward_collection.assert_collection_authorized; dates before the authorized first session and future
dates are refused). The label US-COMMON-STOCKS belongs to no sealed family, so that gate's sealed-window check does not
bite here. This module therefore makes its own two checks before any request or read:
- a session on a sealed M2K or MGC holdout date needs the owner's own words for exactly that, on the registry's
  exposure record (scripts/cyborg/cyborg_records.py --sealed-dates);
- protected.py must record the store as an exposure of the index, gold and context families, from the authorized
  first session or earlier.
The authorization covers screening for this tool. It is not research access: nothing stored here may be used to
discover, tune or judge a rule. One further use exists only on the owner's own words, recorded as their own registry
row: the baseline leg of the registered forward trial (trial_use_granted).

Only allowed common stocks are ever written (src/cyborg/universe.py). The whole-market response is filtered in memory
and each kept symbol is checked by its own family, so no index tracker, ETF or fund reaches the disk. Illiquid rows
(config universe.store_min_*) are dropped too: the screen cannot use them, and without them the small-cap index cannot
be rebuilt from this store.
"""
from __future__ import annotations

import gzip
import json
import time
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from src.cyborg import rules, screen, universe

ROOT = rules.ROOT
DATA = ROOT / "data/cyborg/leader_v1"
BASE = "https://api.massive.com"
EXPOSURE_PREFIX, EXPOSURE_FAMILIES = "CYBORG-LEADER-v1-", ("index", "gold", "context")
EXPOSURE_RECORD = "CYBORG-LEADER-v1-2026H2-DAILY-EXPOSURE-1"      # the registry row written by scripts/cyborg/cyborg_records.py
TRIAL_USE_RECORD = "CYBORG-LEADER-v1-TRIAL-USE-GRANT-1"           # the owner's words letting the forward trial read the store
PAPER_USE_RECORD = "CYBORG-LEADER-v1-PAPER-USE-GRANT-1"           # the owner's words of 2026-12-07 for the two paper uses below
PAPER_USES = ("paper_tracker", "paper_exit_comparison")
# The sealed holdouts inside protected 2026-H2 (src/data_acquisition/protected.py: its docstring and FAMILIES["gold"]).
SEALED_HOLDOUT_ENDS = {"M2K (index family)": date(2026, 10, 23), "MGC (gold family)": date(2026, 10, 30)}


def paper_use_granted(use: str, cfg: Mapping[str, Any], rows: list[dict[str, Any]] | None = None) -> bool:
    """Has the owner let this paper use read the stored bars? `use` is one of PAPER_USES: the auto-paper tracker scoring
    the watchlist, or the paper journal's exit comparison. The grant is the registry row PAPER_USE_RECORD
    (scripts/cyborg/paper_records.py) and carries the owner's words for each use. Screening needs no grant."""
    if use not in PAPER_USES:
        raise ValueError(f"unknown paper use {use!r}")
    if rows is None:
        from src.research import experiment_registry as registry
        rows = registry.read_registry()
    name = cfg["data"]["collection_authorization"]
    for r in rows:
        p = r.get("payload") if isinstance(r.get("payload"), dict) else {}
        words = (p.get("uses") or {}).get(use) if isinstance(p.get("uses"), dict) else None
        if (r.get("event_type") == "research_decision" and r.get("name") == PAPER_USE_RECORD and p.get("authorization") == name
                and isinstance(words, dict) and len(str(words.get("owner_statement") or "").strip()) >= 12):
            return True
    return False


class DataError(RuntimeError):
    """The store or the source is not usable as it stands. Nothing was guessed."""


def assert_authorized(first: date, last: date, cfg: Mapping[str, Any], *, today: date | None = None,
                      rows: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """The owner authorization covering these sessions, or ForwardCollectionRefused before any byte moves."""
    from src.data_acquisition import forward_collection as fc
    if rows is None:
        from src.research import experiment_registry as registry
        rows = registry.read_registry()
    d = cfg["data"]
    auth = fc.assert_collection_authorized(d["authorization_instrument"], d["source"], first, last, today=today, rows=rows)
    if auth["name"] != d["collection_authorization"]:
        raise fc.ForwardCollectionRefused(f"{auth['name']} is not the CYBORG authorization {d['collection_authorization']}")
    sealed = [name for name, end in SEALED_HOLDOUT_ENDS.items() if first <= end]
    if sealed:
        record = [r for r in rows if r.get("event_type") == "research_decision" and r.get("name") == EXPOSURE_RECORD]
        words = str(record[0]["payload"].get("owner_statement_on_sealed_dates") or "") if record else ""
        if len(words.strip()) < 12:
            raise fc.ForwardCollectionRefused(
                f"{first} is a date of a sealed holdout ({'; '.join(sealed)}); storing it needs the owner's own words on the "
                f"exposure record {EXPOSURE_RECORD}, and none are recorded")
    missing = exposures_missing(date.fromisoformat(auth["payload"]["first_session"]), last)
    if missing:
        raise fc.ForwardCollectionRefused(
            f"src/data_acquisition/protected.py does not record the CYBORG store as a daily-information exposure of the "
            f"{' and '.join(missing)} famil{'ies' if len(missing) > 1 else 'y'} from {auth['payload']['first_session']} through "
            f"{last}; the owner approves those entries before the first request")
    return auth


def trial_use_granted(trial: str, cfg: Mapping[str, Any], rows: list[dict[str, Any]] | None = None) -> bool:
    """Has the owner let the baseline leg of the forward trial `trial` read these bars?

    The grant is a registry row of its own (scripts/cyborg/cyborg_records.py --trial-use): it names the trial and the
    data authorization and carries the owner's words. Screening needs no grant. Settling a closed trade and the
    trial's evaluation both do."""
    if rows is None:
        from src.research import experiment_registry as registry
        rows = registry.read_registry()
    name = cfg["data"]["collection_authorization"]
    for r in rows:
        p = r.get("payload") if isinstance(r.get("payload"), dict) else {}
        if (r.get("event_type") == "research_decision" and r.get("name") == TRIAL_USE_RECORD and p.get("trial") == trial
                and p.get("authorization") == name and len(str(p.get("owner_statement") or "").strip()) >= 12):
            return True
    return False


def exposures_missing(first_session: date, last: date) -> list[str]:
    """Families whose protected-window record does not cover this store from its first session through `last`.
    The store holds no index or gold instrument, but large-cap and gold-miner daily bars carry their daily information
    for protected 2026-H2, and the bars themselves are context-family data, so later studies must be able to see that
    (protected.EXPOSURES, ids starting CYBORG-LEADER-v1-). An entry that starts after the first stored session, or
    ends before the session asked for, does not count."""
    from src.data_acquisition import protected
    return [f for f in EXPOSURE_FAMILIES
            if not any(k.startswith(EXPOSURE_PREFIX) and e["family"] == f and e["start"] <= first_session and e["end"] >= last
                       for k, e in protected.EXPOSURES.items())]


def client(cfg: Mapping[str, Any]):
    """A paced Massive client. The key is read from .env and never printed, logged or stored."""
    from dotenv import dotenv_values
    from src.backtest.futures_acquisition import MassiveClient
    env = dotenv_values(ROOT / ".env")
    key = (env.get("MASSIVE_API_KEY") or env.get("POLYGON_API_KEY") or "").strip()
    if not key:
        raise DataError("no Massive key in .env (MASSIVE_API_KEY)")

    class Client(MassiveClient):
        """As MassiveClient, but a DELAYED answer is returned with its status, for _get to accept or refuse."""

        def get(self, url, params=None):
            elapsed = time.monotonic() - self.last_request
            if elapsed < self.min_interval_seconds:
                time.sleep(self.min_interval_seconds - elapsed)
            response = self.session.get(url, params={**(params or {}), "apiKey": self.api_key}, timeout=60)
            self.last_request = time.monotonic()
            if response.status_code == 429:
                raise RuntimeError("Massive rate limit reached; rerun to resume from preserved pages")
            response.raise_for_status()
            payload = response.json()
            if payload.get("status") not in ("OK", "DELAYED"):
                raise RuntimeError(str(payload.get("error") or payload.get("message") or "Massive API error"))
            return payload

    return Client(key, min_interval_seconds=float(cfg["data"]["massive_interval_seconds"]))


def _get(cl, url: str, params: dict[str, Any], sleep: Callable[[float], None] = time.sleep,
         statuses: tuple[str, ...] = ("OK",)) -> dict[str, Any]:
    for attempt in range(6):
        try:
            payload = cl.get(url, params)
            if payload.get("status", "OK") not in statuses:
                raise DataError(f"Massive answered with status {payload.get('status')}: nothing was saved")
            return payload
        except RuntimeError as exc:
            if "rate limit" not in str(exc).lower() or attempt == 5:
                raise
            sleep(65)
    raise DataError("unreachable")


def _write(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".partial")
    with gzip.open(tmp, "wt", encoding="utf-8") as handle:
        json.dump(payload, handle, separators=(",", ":"))
    tmp.replace(path)


def _read(path: Path) -> Any:
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        return json.load(handle)


def _paged(cl, url: str, params: dict[str, Any], sleep: Callable[[float], None]) -> list[dict[str, Any]]:
    out, next_url, query = [], url, dict(params)
    while next_url:
        payload = _get(cl, next_url, query, sleep)
        out += payload.get("results") or []
        next_url, query = payload.get("next_url"), {}
    return out


# ------------------------------------------------------------------------------------------------ reference and splits

def fetch_reference(cl, cfg: Mapping[str, Any], *, root: Path = DATA, now: datetime | None = None,
                    sleep: Callable[[float], None] = time.sleep) -> dict[str, dict[str, Any]]:
    """Massive's active US common stocks (names and types only; no prices)."""
    u = cfg["universe"]
    rows = _paged(cl, f"{BASE}/v3/reference/tickers", {"market": u["massive_market"], "type": u["massive_type"], "active": "true",
                                                        "limit": 1000, "order": "asc", "sort": "ticker"}, sleep)
    ref = {str(r["ticker"]).upper(): {k: r.get(k) for k in ("name", "type", "locale", "active", "primary_exchange", "cik")}
           for r in rows if r.get("ticker")}
    if len(ref) < 2000:
        raise DataError(f"the reference list returned {len(ref)} common stocks; expected thousands. Nothing was saved")
    _write(root / "reference" / "common_stocks.json.gz",
           {"fetched_utc": (now or datetime.now(timezone.utc)).isoformat(), "count": len(ref), "tickers": ref})
    return ref


def load_reference(root: Path = DATA) -> tuple[dict[str, dict[str, Any]], datetime] | None:
    path = root / "reference" / "common_stocks.json.gz"
    if not path.exists():
        return None
    payload = _read(path)
    return payload["tickers"], datetime.fromisoformat(payload["fetched_utc"])


def fetch_splits(cl, since: date, *, root: Path = DATA, now: datetime | None = None,
                 sleep: Callable[[float], None] = time.sleep) -> list[dict[str, Any]]:
    """Add the splits executed since `since` to the stored list. A split once stored is never dropped: the forward
    trial settles a trade with this list and must be able to settle it again, the same way, a year later."""
    rows = _paged(cl, f"{BASE}/v3/reference/splits", {"execution_date.gte": since.isoformat(), "limit": 1000, "order": "asc",
                                                       "sort": "execution_date"}, sleep)
    path = root / "splits.json.gz"
    old = _read(path) if path.exists() else {"since": since.isoformat(), "splits": []}
    seen, keep = set(), []
    for r in list(old["splits"]) + [{k: r.get(k) for k in ("ticker", "execution_date", "split_from", "split_to")} for r in rows]:
        key = (str(r.get("ticker")), str(r.get("execution_date")), str(r.get("split_from")), str(r.get("split_to")))
        if key not in seen:
            seen.add(key)
            keep.append(r)
    keep.sort(key=lambda r: (str(r.get("execution_date")), str(r.get("ticker"))))
    _write(path, {"fetched_utc": (now or datetime.now(timezone.utc)).isoformat(), "since": min(old["since"], since.isoformat()),
                  "splits": keep})
    return keep


def load_splits(root: Path = DATA) -> list[dict[str, Any]]:
    path = root / "splits.json.gz"
    return _read(path)["splits"] if path.exists() else []


# ------------------------------------------------------------------------------------------------ daily bars

def keep_rows(results: Iterable[Mapping[str, Any]], allowed: set[str], cfg: Mapping[str, Any],
              always: Iterable[str] = ()) -> tuple[list[dict[str, Any]], Counter]:
    """The rows of one whole-market response that may be stored, and why the rest were dropped.

    `always` names journaled underlyings: an allowed stock with a trade on record keeps its bar on a thin day too, so
    its guard checks and its baseline never lose a session."""
    held = {str(x).upper() for x in always}
    u = cfg["universe"]
    rows, counts = [], Counter()
    for r in results:
        t = str(r.get("T") or "").upper()
        if t not in allowed:
            counts["not an allowed common stock"] += 1
            continue
        try:
            o, h, l, c, v = (float(r[k]) for k in "ohlcv")
        except (KeyError, TypeError, ValueError):
            counts["incomplete bar"] += 1
            continue
        if t not in held and not (c >= float(u["store_min_close"]) and c * v >= float(u["store_min_dollar_volume"])):
            counts["below the storage floor"] += 1
            continue
        rows.append({"T": t, "o": o, "h": h, "l": l, "c": c, "v": v})
    universe.guard_symbols([r["T"] for r in rows], cfg)
    counts["stored"] = len(rows)
    return rows, counts


def bars_path(day: date, root: Path = DATA) -> Path:
    return root / "bars" / f"{day.isoformat()}.json.gz"


def stored_sessions(root: Path = DATA) -> list[date]:
    return sorted(date.fromisoformat(p.name[:10]) for p in (root / "bars").glob("????-??-??.json.gz"))


def collect(cl, days: list[date], cfg: Mapping[str, Any], *, root: Path = DATA, today: date | None = None,
            rows: list[dict[str, Any]] | None = None, sleep: Callable[[float], None] = time.sleep,
            log: Callable[[str], None] = print, always: Iterable[str] = ()) -> dict[str, Any]:
    """Store the missing sessions. Idempotent; a session already on disk is never requested again."""
    missing = [d for d in days if not bars_path(d, root).exists()]
    for d in missing:                                   # every date is checked before the first request
        assert_authorized(d, d, cfg, today=today, rows=rows)
    if not missing:
        return {"requested": 0, "stored_sessions": len(stored_sessions(root))}
    ref = load_reference(root)
    if ref is None:
        raise DataError("no reference list yet: fetch_reference first")
    allowed, _ = universe.allow_list(ref[0], cfg)
    u = cfg["universe"]
    done = 0
    for d in missing:
        # Massive labels the newest finished session DELAYED on this plan (seen 2026-12-08 for 2026-12-07, while
        # 2026-12-04 was OK). Owner, 2026-12-08: accept it once the session's own end-of-day cut-off has passed. A
        # session before today's UTC date is always past it. The status is kept in the stored file.
        ok = ("OK", "DELAYED") if today is not None and d < today else ("OK",)
        payload = _get(cl, f"{BASE}/v2/aggs/grouped/locale/us/market/stocks/{d.isoformat()}",
                       {"adjusted": "false", "include_otc": "false"}, sleep, ok)
        count = int(payload.get("resultsCount") or 0)
        if count < int(u["min_tickers_in_grouped_response"]):
            raise DataError(f"{d} returned {count} tickers (fewer than {u['min_tickers_in_grouped_response']}): not a full "
                            "session, or the plan does not serve it yet. Nothing was saved for it")
        kept, counts = keep_rows(payload.get("results") or [], allowed, cfg, always)
        _write(bars_path(d, root), {"session": d.isoformat(), "source": "massive grouped daily, unadjusted",
                                    "vendor_status": payload.get("status", "OK"), "received": count,
                                    "counts": dict(counts), "rows": kept})
        done += 1
        log(f"{d}: stored {len(kept)} of {count}")
    return {"requested": done, "stored_sessions": len(stored_sessions(root))}


def load_panel(days: list[date], cfg: Mapping[str, Any], *, root: Path = DATA, today: date | None = None,
               rows: list[dict[str, Any]] | None = None) -> screen.Panel:
    """The stored bars of these sessions. Refuses unless the authorization covers them and every session is on disk."""
    if not days:
        raise DataError("no sessions requested")
    assert_authorized(days[0], days[-1], cfg, today=today, rows=rows)
    absent = [d for d in days if not bars_path(d, root).exists()]
    if absent:
        raise DataError(f"{len(absent)} session(s) not in the store, first {absent[0]}: run the collection")
    panel = screen.panel_from_rows({d: _read(bars_path(d, root))["rows"] for d in days})
    universe.guard_symbols(panel.tickers, cfg)          # a banned symbol in the store is refused on the way out as well
    return panel
