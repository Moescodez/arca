#!/usr/bin/env python3
"""Export TF-MNQ-C1-INDEPENDENT-02's bound admitted bars once, for read-only display in the Trading Desk.

Re-admits the raw Databento files with the bound implementation (src/research/c1_hist_b.py: admit, canonical) and writes
reports/research/c1_hist_b_v1/inputs/canonical_bars.csv.gz. It refuses unless the sha256 of the decompressed content
equals the admission binding's canonical_bars.sha256, so the desk can prove it shows exactly the bars B ran on. Nothing
is run, scored or changed; the file stays private and local (Databento §1.1), like the raw files it comes from.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/c1_hist_b_export_bars.py
"""
from __future__ import annotations

import gzip
import hashlib
import importlib.util
import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

_spec = importlib.util.spec_from_file_location("c1_hist_b_cli", ROOT / "scripts/research/c1_hist_b.py")
cli = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cli)

from src.research import c1_hist_b as B  # noqa: E402

TARGET = cli.OUT / "inputs/canonical_bars.csv.gz"
COLUMNS = ["window_start", "open", "high", "low", "close", "volume", "session_end_date", "selected_contract"]


def main() -> int:
    spec, spec_sha, binding, cal = cli.bound()
    want = binding["canonical_bars"]["sha256"]
    if TARGET.exists():
        have = hashlib.sha256(gzip.decompress(TARGET.read_bytes())).hexdigest()
        print(json.dumps({"exists": str(TARGET.relative_to(ROOT)), "content_sha256": have, "matches_binding": have == want}))
        return 0 if have == want else 1
    cli.raw_files_checked()
    adm = B.admit(B.load_raw(cli.RAW, cli.SYMBOLS), cal["scheduled_sessions"], cal["early_close"])
    frame, frame_sha = B.canonical(adm["frames"])
    buf = io.StringIO()
    frame[COLUMNS].to_csv(buf, index=False, float_format="%.6f")        # the exact text B.canonical hashes
    content = buf.getvalue().encode()
    if frame_sha != want or hashlib.sha256(content).hexdigest() != want:
        raise SystemExit("refused: re-admitted bars do not match the admission binding")
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    TARGET.write_bytes(gzip.compress(content, mtime=0))
    print(json.dumps({"written": str(TARGET.relative_to(ROOT)), "rows": len(frame), "content_sha256": want, "gz_bytes": TARGET.stat().st_size}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
