"""Save one TradingView connector get_ohlcv result as a CARRY-PORTFOLIO raw page, checked and hashed.

    .venv/bin/python scripts/research/carry_save_page.py <result.json> CME_6E2_p1

Checks: valid JSON with columns bars; the response symbol matches the name (exchange and root, k = 1/2/3); counts the
bars after the cutoff (trade-dated) and reports them, so a late session is visible before it is used. Refuses to
overwrite an existing page. Appends "<sha256>  <name>.json" to raw_sha256.txt. Prints no prices.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.research import carry_portfolio as C  # noqa: E402

RAW = ROOT / "reports/research/carry_portfolio_v1/data_check/raw"


def main(src: str, name: str) -> int:
    src_p, dst = Path(src), RAW / f"{name}.json"
    m = C._NAME.match(name)
    if not m:
        raise SystemExit(f"bad page name {name!r}: expected like CME_6E2_p1")
    if dst.exists():
        raise SystemExit(f"{dst.name} exists; raw pages are never overwritten")
    obj = json.loads(src_p.read_text())
    if not isinstance(obj.get("bars"), dict) or "t" not in obj["bars"]:
        raise SystemExit("not a columns-format get_ohlcv result")
    sym = str(obj.get("symbol", ""))
    expect = f"{m['root']}{m['k']}!"
    if not sym.endswith(":" + expect):
        raise SystemExit(f"response symbol {sym!r} does not match {expect}")
    days = sorted(C.trade_date(int(t)) for t in obj["bars"]["t"])
    late = [d for d in days if d > C.DATA_CUTOFF]
    RAW.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src_p, dst)
    digest = hashlib.sha256(dst.read_bytes()).hexdigest()
    with (RAW.parent / "raw_sha256.txt").open("a") as fh:
        fh.write(f"{digest}  {dst.name}\n")
    print(json.dumps({"saved": dst.name, "symbol": sym, "bars": len(days), "first": days[0], "last": days[-1],
                      "after_cutoff": late, "has_more": obj.get("has_more"), "sha256": digest[:16]}))
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    raise SystemExit(main(sys.argv[1], sys.argv[2]))
