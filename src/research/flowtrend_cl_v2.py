"""FLOWTREND-CL-v2 (Sleeve B, discovery only): v1's research rule, unchanged, on a purchase that can complete.

FLOWTREND-CL-v1 was registered on 2026-12-08 and never run. Its purchase stopped after four chunks: Databento answers
a chunk that holds a vendor-flagged day with an `x-warning` header, and v1 refuses any warning. v2 changes three things:

1. Acquisition DATA-DATABENTO-CL-FLOWTREND-DISC-v2. The four chunks v1 received are adopted by hash (ADOPTED, copied
   from v1's receipts in the registry). The other eight are downloaded, and a chunk is kept only when
   `warning_refusal` returns None.
2. Session calendar. The 19 days Databento lists as degraded (DEGRADED) are not decision sessions. Their bars still
   feed the EMA, ATR and held-contract state, as with every other excluded date.
3. Identity: ids, registry event names, the spec path and the pin list.

Every name this file does not define is v1's own object (module `__getattr__` below), so the bars, ranks, trend, risk
unit, twins, gate, simulator and its lock are the pinned v1 code. src/research/flowtrend_cl.py is not edited.
"""
from __future__ import annotations

import importlib.util
import json
import re
import sys
from datetime import date
from pathlib import Path

from src.research import flowtrend_cl as v1

ID = "FLOWTREND-CL-v2"
ACQUISITION = "DATA-DATABENTO-CL-FLOWTREND-DISC-v2"
ADOPTED_FROM = v1.ACQUISITION
STAGE0_EVENT = "FLOWTREND-CL-v2-STAGE0"
STAGE0_OWNER_GO = "FLOWTREND-CL-v2-STAGE0-OWNER-GO"
SPEC_REL = "docs/research/flowtrend_cl/SPEC_v2.json"
FETCH_REL = "scripts/research/flowtrend_cl_v2_fetch.py"
NORMALISED = (FETCH_REL, v1.FETCH_REL)      # both fetch scripts are pinned with their PURCHASE_APPROVAL line set to None

# Vendor quality metadata, queried before any engine read a bar (free endpoint metadata.get_dataset_condition).
CONDITION_REL = "reports/research/flowtrend_cl/databento_dataset_condition_2010-06-06_2021-06-30.json"
CONDITION_SHA256 = "f0c412475508bd97cde61f714a371512ad61f313cfc1ad9ce5a0560bf3f9a2ca"
CONDITION_QUERIED = "2026-12-08"
DEGRADED = ("2014-06-11", "2014-06-12", "2014-06-13", "2014-06-15", "2014-09-22", "2014-09-23", "2014-09-24", "2014-09-25",
            "2017-11-13", "2018-10-21", "2019-01-15", "2019-02-22", "2019-03-13", "2019-03-26", "2020-02-27", "2020-02-28",
            "2020-05-05", "2020-06-30", "2020-07-01")
DEGRADED_REASON = "vendor-flagged degraded quality"

# The four chunks v1's fetch received, keyed by chunk start: copied from v1's receipts in the registry, not from the files.
ADOPTED = {
    "2010-06-06": {"file": "ohlcv-1m_2010-06-06_2011-01-01.csv", "bytes": 36931179,
                   "sha256": "90e051b501d15df51b15eb6ab6061c61f54279e8e909744d0f151585ede74b52",
                   "v1_receipt_event_id": "5ea984a82436f489ec05e6d8ec53ffe1f71536aef38aa1b8d7ba59193bb4d176"},
    "2011-01-01": {"file": "ohlcv-1m_2011-01-01_2012-01-01.csv", "bytes": 64790672,
                   "sha256": "3bfe5ac91dfdfdf62581b996102cb3a7fe742cbd2b8fd4bac76ab356b91d6608",
                   "v1_receipt_event_id": "aa3e471a10c8a6caeb10a975182f55684659f7cba64f67987163691167d9a8a2"},
    "2012-01-01": {"file": "ohlcv-1m_2012-01-01_2013-01-01.csv", "bytes": 61309639,
                   "sha256": "eaee3eb5285b94b583d2f4de735e0fc66aeefc6985b3f381cfde0c5020e6e418",
                   "v1_receipt_event_id": "e9f17bc204538af11da41c4b3c8651eb8ad87bf05a902fe92a1845054ebd7a9e"},
    "2013-01-01": {"file": "ohlcv-1m_2013-01-01_2014-01-01.csv", "bytes": 61333266,
                   "sha256": "7303f4fa88834b3d258d85a88b37dc265adc3dbf11f9b608d89541050b1f89ce",
                   "v1_receipt_event_id": "a27995ed7bedb51368939a0ad9f016d17c81390646808652b3453664a9579767"},
}

# The owner's $26.50 limit, less the $7.73 quoted for the four delivered chunks.
LIMITS = {"full_window_usd": 26.50, "delivered_quoted_usd": 7.73, "remaining_usd": 18.77}
WARNING_PREFIX = "Warning: The streaming request contained one or more days which have reduced quality"


def __getattr__(name: str):
    """Everything v2 does not change is v1's own object."""
    if name.startswith("__"):
        raise AttributeError(name)
    return getattr(v1, name)


# ---------------------------------------------------------------------------------------------------------------------
# Session calendar

def non_decision_reason(d: date) -> str | None:
    """v1's reason, else the vendor flag. A trade date equal to a listed date is not a decision session."""
    return v1.non_decision_reason(d) or (DEGRADED_REASON if d.isoformat() in DEGRADED else None)


def prepare(minute, with_minutes: bool = True):
    """v1's prepared bars with the v2 session calendar. Only `reasons` changes: the listed dates' bars stay in the
    trend, ATR and held-contract state, and the decision table drops the dates from signals, ranks and twins."""
    prep = v1.prepare(minute, with_minutes=with_minutes)
    prep.reasons = [non_decision_reason(d) for d in prep.dates.astype(object)]
    return prep


def stage0(table, roll_bounds: tuple[int, int] | None = tuple(v1.GATE["roll_bounds"])) -> dict:
    return {**v1.stage0(table, roll_bounds), "id": ID}


def run_discovery(prep, table, cache: dict | None = None) -> dict:
    return {**v1.run_discovery(prep, table, cache), "id": ID}


# ---------------------------------------------------------------------------------------------------------------------
# Purchase: which answers are kept

def degraded_days_in(start: str, end: str) -> list[str]:
    """The frozen degraded days inside a chunk's range (start inclusive, end exclusive, UTC)."""
    return [d for d in DEGRADED if start[:10] <= d < end]


def warning_refusal(status: int, header: str | None, start: str, end: str) -> str | None:
    """Why a chunk's answer is refused, or None when the chunk is kept. Kept: HTTP 200 and either no `x-warning`
    header, or a header that is a JSON list of warnings which ALL begin with the vendor's reduced-quality-days text
    and name only frozen degraded dates, on a chunk whose own range holds at least one frozen degraded day."""
    if status != 200:
        return f"HTTP {status}"
    if header is None:
        return None
    try:
        warnings = json.loads(header)
    except ValueError:
        warnings = None
    if not (isinstance(warnings, list) and warnings and all(isinstance(w, str) for w in warnings)):
        return "the x-warning header is not a JSON list of warning texts"
    for text in warnings:
        if not text.startswith(WARNING_PREFIX):
            return "a warning that is not the vendor's reduced-quality-days warning"
        unknown = [d for d in re.findall(r"\d{4}-\d{2}-\d{2}", text) if d not in DEGRADED]
        if unknown:
            return f"the warning names {unknown[0]}, which is not in the frozen degraded list"
    if not degraded_days_in(start, end):
        return "a reduced-quality warning on a chunk with no frozen degraded day"
    return None


# ---------------------------------------------------------------------------------------------------------------------
# Freeze pins and registry checks under the v2 names

def verify_pins(root: Path) -> tuple[dict, str]:
    """The frozen v2 spec and its digest, after checking the spec's own hash, every pinned file (v1's engine and
    scripts included) and the EIA calendar reused from v1. Refuses otherwise."""
    spec_path = Path(root) / SPEC_REL
    if not spec_path.exists():
        raise SystemExit(f"refused: {SPEC_REL} does not exist; the spec is not frozen")
    digest = v1.sha(spec_path)
    if digest != spec_path.with_suffix(".sha256").read_text().split()[0]:
        raise SystemExit("refused: the spec differs from SPEC_v2.sha256")
    spec = json.loads(spec_path.read_text())
    for rel, want in spec["code_sha256"].items():
        got = v1.approval_normalised_sha(Path(root) / rel) if rel in NORMALISED else v1.sha(Path(root) / rel)
        if got != want:
            raise SystemExit(f"refused: {rel} differs from the hash pinned in the frozen spec")
    if v1.sha(Path(root) / v1.CALENDAR_REL) != spec["calendar"]["sha256"]:
        raise SystemExit("refused: the EIA fallback calendar differs from the hash pinned in the frozen spec")
    return spec, digest


def require_registration(rows: list[dict], digest: str) -> dict:
    hits = [r for r in rows if r.get("event_type") == "experiment_registration" and r.get("strategy_id") == ID
            and r.get("spec_sha256") == digest]
    if len(hits) != 1:
        raise SystemExit(f"refused: {ID} is not registered with the frozen spec's hash (found {len(hits)} rows)")
    return hits[0]


def receipts(rows: list[dict]) -> dict[str, dict]:
    """v2 acquisition receipts by file name. v1's receipts do not count."""
    return {r["payload"]["file"]: r["payload"] for r in rows
            if r.get("event_type") == "dataset_acquisition_receipt" and r.get("payload", {}).get("acquisition") == ACQUISITION}


def verify_raw(root: Path, rows: list[dict]) -> dict[str, str]:
    """Every frozen chunk must have a v2 receipt and its file, and nothing else may be in the raw folder; then every
    file must match its receipt's sha256. Names are compared first, so a refusal on names reads no file."""
    spec_path = Path(root) / SPEC_REL
    if not spec_path.exists():
        raise SystemExit(f"refused: {SPEC_REL} does not exist; the spec is not frozen")
    want = sorted(json.loads(spec_path.read_text())["data"]["chunk_files"])
    got = receipts(rows)
    names = sorted(f.name for f in (Path(root) / v1.RAW_REL).glob("ohlcv-1m_*.csv"))
    if sorted(got) != want or names != want:
        raise SystemExit(f"refused: raw files under {v1.RAW_REL} do not match the acquisition receipts "
                         f"({len(names)} files, {len(got)} v2 receipts, {len(want)} frozen chunks)")
    files = {name: v1.sha(Path(root) / v1.RAW_REL / name) for name in names}
    if files != {name: got[name]["sha256"] for name in names}:
        raise SystemExit("refused: a raw file's sha256 differs from its v2 acquisition receipt")
    return files


def run_permitted(rows: list[dict]) -> dict:
    """The recorded v2 stage-0 result, if it permits the discovery run. Refuses otherwise."""
    hits = v1.named_rows(rows, "research_decision", STAGE0_EVENT)
    if len(hits) != 1:
        raise SystemExit(f"refused: no recorded stage-0 result ({STAGE0_EVENT})")
    verdict = hits[0]["payload"]["verdict"]
    if verdict == "RUN" or (verdict == "OWNER_DECIDES" and len(v1.named_rows(rows, "research_decision", STAGE0_OWNER_GO)) == 1):
        return hits[0]
    raise SystemExit(f"refused: stage 0 recorded {verdict}; the discovery run is not permitted")


def v1_script(root: Path, name: str, as_name: str):
    """A private copy of a pinned v1 script with its engine reference `ft` bound to this module, so its code runs
    under the v2 names and session calendar. The v1 file is read, not changed, and no other importer sees the copy."""
    spec = importlib.util.spec_from_file_location(as_name, Path(root) / "scripts/research" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    module.ft = sys.modules[__name__]
    return module
