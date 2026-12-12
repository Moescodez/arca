#!/usr/bin/env python3
"""Arca Command Portal: local command center and desk workstation (configs/arca_portal_v1.json).

    .venv/bin/python scripts/arca_portal.py            # serve http://127.0.0.1:8740 until Ctrl-C
    .venv/bin/python scripts/arca_portal.py --open     # same, and open the browser
    .venv/bin/python scripts/arca_portal.py --check    # build every endpoint once, print sizes, exit (no server)

Standard library server, loopback only. GET views read saved repo files. v2.1 adds three CSRF-guarded POST actions
(src/portal/actions.py): append a PAPER entry to data/journal/arca_desk_v1.jsonl, size a setup (no write), and run
scripts/arca_desk.py --fetch (writes data/desk/live_cache only). It calls no paid API, places no order and registers
nothing.
"""
from __future__ import annotations

import argparse
import errno
import json
import os
import sys
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("OMP_NUM_THREADS", "1")

from src.portal import collect as C, server as S  # noqa: E402


def main(argv=None) -> int:
    cfg = C.load_config()
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--port", type=int, default=cfg["port"])
    p.add_argument("--open", action="store_true", help="open the portal in the default browser")
    p.add_argument("--check", action="store_true", help="build every endpoint once and exit")
    a = p.parse_args(argv)
    if a.check:
        rd = C.Reader()
        for ep, fn in C.ENDPOINTS.items():
            t = time.time()
            body = json.dumps(fn(rd), default=str)
            print(f"{ep:16} OK  {len(body):>7} bytes  {(time.time() - t) * 1000:6.0f} ms")
        return 0
    try:
        srv = S.serve(a.port)
    except OSError as exc:
        if exc.errno == errno.EADDRINUSE:
            print(f"port {a.port} is busy; is the portal already running? open http://127.0.0.1:{a.port}")
        else:
            print(f"could not bind 127.0.0.1:{a.port}: {exc.strerror} (a sandbox that forbids local binding gives this)")
        return 1
    url = f"http://127.0.0.1:{a.port}"
    print(f"Arca Command Portal v{C.VERSION} on {url}  — Ctrl-C to stop", flush=True)
    if a.open:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
