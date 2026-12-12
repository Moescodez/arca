"""QQQ-LEVEL-ATLAS-v1 stage 1: level census with TradingView seed zones (as of 2024-11-01), the 20-level check list and
per-level charts. Descriptive; no comparison is computed."""
from __future__ import annotations

import html
import json
import os
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("MPLCONFIGDIR", os.environ.get("TMPDIR", "/tmp") + "/mpl")

from src.data_acquisition.protected import assert_permitted  # noqa: E402
from src.research import level_atlas as A  # noqa: E402
from src.research import qqq_mtf_data as D  # noqa: E402

OUT = ROOT / "reports/research/level_atlas_v1"


SEED_FILE = OUT / "TV_SEED_ZONES_v2_2024-11-04.json"   # AMENDMENT-2: candidates, ages and ATR state (export v2)


def seeds(tf: str):
    """TradingView zones at the cutoff, continued exactly: ACTIVE and CANDIDATE, last rejection and last touch carried as
    offsets before bar 0 (TradingView's snapshot bar is Python's bar -1)."""
    block = json.loads(SEED_FILE.read_text())["weekly_2_2" if tf == "1W" else "h4_5_5"]
    out = []
    for k, z in enumerate(block["zones"]):
        role = "SUPPORT" if z["role"] == 1 else "RESISTANCE"
        origin = role if not z["flipped"] else ("RESISTANCE" if role == "SUPPORT" else "SUPPORT")
        last_rej = -1 - z["bars_since_last_rejection"]
        price = z["top"] if origin == "RESISTANCE" else z["bottom"]
        active = z["state"] == "ACTIVE"
        zz = A.Zone(f"{tf}-SEED-{k}-{z['active'] or 'cand'}", tf, role, z["top"], z["bottom"], origin,
                    [(last_rej, "before 2024-11", price)] * z["rejections"], z["state"],
                    active_from=z["active"] if active else None, active_from_utc=0 if active else None,
                    flipped=bool(z["flipped"]), source="TV_SEED_2024-11-04")
        zz.last_touch_session = -z["sessions_since_last_touch"]
        out.append(zz)
    return out, block["atr14_at_snapshot"]


def main() -> int:
    assert_permitted("QQQ", date(2024, 11, 4), date(2026, 11, 26), release="QQQ-2026-PATTERN-EXPLORATION-v1")
    s = D.minutes_by_session(D.read_pages(), "2024-11-04", "2026-11-26")
    adm, _ = D.admit(s)
    agg = D.aggregate(s, adm)
    census, rows = {}, []
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    (OUT / "charts").mkdir(parents=True, exist_ok=True)
    for tf in ("4h", "1W"):
        bars = agg[tf]
        sd, atr0 = seeds(tf)
        zones, _ = A.detect_zones(bars, tf, seed=sd, atr_seed=atr0)
        act = [z for z in zones if z.active_from]
        census[tf] = {"bars": len(bars), "levels": len(act), "seeded": sum(z.source != "PYTHON" for z in act),
                      "broken_once": sum(1 for z in act if z.breaks), "broken_back": sum(1 for z in act if z.retired_reason == "BROKEN_BACK"),
                      "stale": sum(1 for z in act if z.retired_reason == "STALE"), "active_now": sum(1 for z in act if z.state == "ACTIVE")}
        (OUT / f"ZONES_{tf}.json").write_text(json.dumps([z.to_dict() for z in act], indent=1, default=str))
        for z in act:
            rej = [r for r in z.rejections if r[0] >= 0]
            rows.append({"tf": tf, "zid": z.zid, "source": z.source, "origin": z.origin, "role_now": z.role, "flipped": z.flipped, "zone": f"{z.bottom:.2f}-{z.top:.2f}",
                         "rejections": [r[1] for r in z.rejections], "active_from": z.active_from,
                         "breaks": [f"{b['date']} {'up' if b['direction'] == 1 else 'down'}" for b in z.breaks],
                         "status": z.retired_reason or z.state})
            first = rej[0][0] if rej else 0
            last = max([r[0] for r in rej] + [b["index"] for b in z.breaks] + [first])
            i0, i1 = max(0, first - 25), min(len(bars), last + 40)
            seg = bars[i0:i1]
            if len(seg) < 5:
                continue
            fig, ax = plt.subplots(figsize=(10, 4.2))
            for k, b in enumerate(seg):
                c = "#2e7d32" if b["close"] >= b["open"] else "#c62828"
                ax.plot([k, k], [b["low"], b["high"]], color=c, lw=0.8)
                ax.plot([k, k], [b["open"], b["close"]], color=c, lw=3)
            ax.axhspan(z.bottom, z.top, color="#1565c0", alpha=0.25)
            ax.axhline(z.mid(), color="#1565c0", lw=1.2, label=f"{z.origin.lower()} level ({tf}){' [TradingView seed]' if z.source != 'PYTHON' else ''}")
            for r in rej:
                ax.annotate("rejection", (r[0] - i0, r[2]), xytext=(0, 12 if z.origin == "RESISTANCE" else -16), textcoords="offset points",
                            ha="center", fontsize=7, color="#1565c0")
            for b in z.breaks:
                ax.axvline(b["index"] - i0, color="#6a1b9a", lw=1, ls="--")
                ax.annotate(f"break {'up' if b['direction'] == 1 else 'down'}", (b["index"] - i0, b["close"]), xytext=(4, 0),
                            textcoords="offset points", fontsize=7, color="#6a1b9a")
            ticks = list(range(0, len(seg), max(1, len(seg) // 6)))
            ax.set_xticks(ticks)
            ax.set_xticklabels([seg[t]["date"] for t in ticks], fontsize=7)
            ax.set_title(f"QQQ {tf} {z.origin.lower()} {z.bottom:.2f}-{z.top:.2f} | rejections {', '.join(r[1] for r in z.rejections)}", fontsize=9)
            ax.legend(fontsize=7, loc="best")
            fig.tight_layout()
            fig.savefig(OUT / "charts" / f"{z.zid}.png", dpi=110)
            plt.close(fig)
    rows.sort(key=lambda r: (r["source"] == "PYTHON", r["active_from"]), reverse=False)
    seeded = [r for r in rows if r["source"] != "PYTHON"]
    recent = sorted([r for r in rows if r["source"] == "PYTHON"], key=lambda r: r["active_from"], reverse=True)
    # the levels on the owner's chart now come first, then every weekly level, then seeds, then the most recent 4h levels
    pri = [r for r in rows if r["status"] == "ACTIVE"] + [r for r in rows if r["tf"] == "1W"] + seeded + recent
    check, seen = [], set()
    for r in pri:
        if r["zid"] not in seen and len(check) < 20:
            check.append(r)
            seen.add(r["zid"])
    (OUT / "LEVEL_CENSUS.json").write_text(json.dumps(census, indent=1))
    (OUT / "LEVEL_CHECK_LIST.json").write_text(json.dumps(check, indent=1))
    cards = "\n".join(f'<figure><img src="charts/{r["zid"]}.png" alt="{html.escape(r["zid"])}"><figcaption>#{i + 1} · {r["tf"]} {r["role_now"].lower()}{" (flipped from " + r["origin"].lower() + ")" if r["flipped"] else ""} {r["zone"]}'
                      f'{" · TradingView seed (formed before Nov 2024)" if r["source"] != "PYTHON" else ""} · rejections {", ".join(r["rejections"])} · '
                      f'breaks {html.escape("; ".join(r["breaks"]) or "none")} · {r["status"]}</figcaption></figure>' for i, r in enumerate(check))
    (OUT / "LEVEL_CHECK.html").write_text(f"""<!doctype html><meta charset="utf-8"><title>Arca level check</title>
<style>body{{font:14px system-ui;margin:16px;background:#fff;color:#111}}figure{{margin:0 0 24px}}img{{max-width:100%}}figcaption{{font-size:13px;color:#333}}</style>
<h1>Arca level check: QQQ 4h and weekly levels</h1>
<p>Blue band and line: the detected level. "rejection" marks the swing highs or lows that made it a level. The dashed purple lines are candle-close breaks.
Levels labelled TradingView seed were formed before Nov 2024; TradingView computed them server-side, and their chart starts at Nov 2024.</p>
{cards}""")
    print(json.dumps(census, indent=1))
    for r in check:
        print(f"{r['tf']:3} {r['role_now'][:3]}{'*' if r['flipped'] else ' '} {r['zone']:>15} {r['source'][:7]:7} active {r['active_from']} | breaks {'; '.join(r['breaks']) or '-'} | {r['status']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
