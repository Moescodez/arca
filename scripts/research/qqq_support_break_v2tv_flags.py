"""Turn the connector's run_pine_indicator output (plot "flag_code" = yyyymmdd*10 + 2H + U, or +9 when not enough
history) into VIX_FLAGS_TV.json. Input: a text file with the codes separated by commas or whitespace."""
from __future__ import annotations
import hashlib, json, re, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "reports/research/qqq_support_break_v2_tv/VIX_FLAGS_TV.json"


def parse(text: str) -> dict:
    flags = {}
    for tok in re.findall(r"\d{9}", text):
        v = int(tok); ymd, code = divmod(v, 10)
        d = f"{ymd // 10000:04d}-{ymd // 100 % 100:02d}-{ymd % 100:02d}"
        if code not in (0, 1, 2, 3, 9):
            raise ValueError(f"bad code {tok}")
        val = {"VIX_HIGH": None, "VIX_UP": None} if code == 9 else {"VIX_HIGH": code >= 2, "VIX_UP": code % 2 == 1}
        if d in flags and flags[d] != val:
            raise ValueError(f"conflict {d}")
        flags[d] = val
    return dict(sorted(flags.items()))


def main(path: str) -> int:
    flags = parse(Path(path).read_text())
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"source": "TradingView CBOE:VIX via tradingview/pine/research/arca_vix_flags_v1.pine (run_pine_indicator, server-side)",
                               "pine_sha256": hashlib.sha256((ROOT / "tradingview/pine/research/arca_vix_flags_v1.pine").read_bytes()).hexdigest(),
                               "input_sha256": hashlib.sha256(Path(path).read_bytes()).hexdigest(), "flags": flags}, indent=1))
    print(len(flags), "sessions; first", min(flags), "last", max(flags)); return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
