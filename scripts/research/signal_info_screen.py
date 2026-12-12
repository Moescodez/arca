"""ARCA-SIGNAL-INFO-SCREEN-v1: forward moves after saved signals, without exits, against matched random entries.

Spec: docs/research/signal_info_screen/SPEC_v1.json. Descriptive; tests no trading rule; every window is consumed.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/signal_info_screen.py register   # once, before any bar
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/signal_info_screen.py run        # once
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/signal_info_screen.py record     # registry decision, once
"""
from __future__ import annotations

import csv
import gc
import hashlib
import importlib.util
import json
import math
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.research.experiment_registry import append_event, read_registry, register_experiment  # noqa: E402

SPEC = ROOT / "docs/research/signal_info_screen/SPEC_v1.json"
OUT = ROOT / "reports/research/signal_info_screen_v1"
ID = "ARCA-SIGNAL-INFO-SCREEN-v1"
HORIZONS = (5, 15, 30, 60)
KEYS = ("5m", "15m", "30m", "60m", "flat")
N2_REPS, N1_REPS, BOOT = 200, 20, 10_000
SEED_N2, SEED_N1, SEED_BOOT = 20261113, 20261114, 20261113
C1_JOURNAL = ROOT / "reports/research/c1_hist_b_v1/runs/q_s1/journal.jsonl"
G3_TRADES = ROOT / "reports/futures/claude_research/gold_g3_quiet_v2/trades.csv"
GC_ADMISSION = "GOLD-GC-HIST-ADMISSION-v1-history"
SETS = {"C1_NQ": {"window": list(range(590, 691, 5)), "flat": 955},      # 5-minute bar ends 09:50..11:30; flat 15:55
        "G3_GC": {"window": list(range(540, 631, 5)), "flat": 690}}       # bar ends 09:00..10:30 (after 08:55); flat 11:30


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def rel(path: Path) -> str:
    return str(path.relative_to(ROOT))


def _ms(iso: str) -> int:
    return int(datetime.fromisoformat(iso).timestamp() * 1000)


# ------------------------------------------------------------------ registration
def _registered() -> list[dict]:
    return [r for r in read_registry() if r.get("event_type") == "experiment_registration" and r.get("strategy_id") == ID]


def register() -> int:
    if _registered():
        raise SystemExit("refused: already registered")
    spec_sha = sha(SPEC)
    ok = register_experiment(
        hypothesis="Descriptive screen: forward moves after saved C1 (NQ 2019-2022) and G3 (GC 2019-2024) signals, without exits, "
                   "against matched random entries, plus a random-direction bracket test. Tests no trading rule.",
        strategy_id=ID, spec_sha256=spec_sha,
        parameters={"kind": "descriptive_signal_information_screen", "plan_sha256": spec_sha, "sets": list(SETS),
                    "horizons_minutes": list(HORIZONS) + ["flat"], "n2_replications": N2_REPS, "n1_replications": N1_REPS},
        instrument="MNQ (NQ bars); GC", timeframe="1m",
        partition="consumed: Candidate B independent NQ 2019-06-04..2022-10-21; G3 GC validation 2019-01-02..2024-10-31",
        status="REGISTERED_BEFORE_BARS", timestamp=datetime.now(timezone.utc).isoformat(), source=rel(SPEC))
    print("registered" if ok else "not appended")
    return 0


# ------------------------------------------------------------------ bars
class Bars:
    def __init__(self, end_utc, close, high, low, sess):
        import pandas as pd

        end_ms = (end_utc.astype("int64") // 1_000_000).to_numpy()
        order = np.argsort(end_ms, kind="stable")
        et = end_utc.iloc[order].reset_index(drop=True).dt.tz_convert("America/New_York")
        self.end_ms = end_ms[order]
        self.close, self.high, self.low = (np.asarray(x, dtype=float)[order] for x in (close, high, low))
        self.sess = np.asarray(sess)[order]
        minute = (et.dt.hour * 60 + et.dt.minute).to_numpy()
        day = et.dt.strftime("%Y-%m-%d").to_numpy()
        keep = np.flatnonzero((minute >= 500) & (minute <= 960) & (day == self.sess))
        self.at = {(self.sess[i], int(minute[i])): int(i) for i in keep}

    def find(self, t_ms: int) -> int:
        i = int(np.searchsorted(self.end_ms, t_ms))
        return i if i < len(self.end_ms) and self.end_ms[i] == t_ms else -1


def _runner():
    spec = importlib.util.spec_from_file_location("fomcc_runner", ROOT / "scripts/research/mnq_fomcc.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def bars_c1() -> tuple[Bars, dict]:
    import pandas as pd

    runner = _runner()
    fspec, _ = runner.F.load_spec(runner.F.SPEC)
    frame, frame_sha, _, _ = runner._bars(fspec)                       # re-verifies the canonical sha256
    end = pd.to_datetime(frame["window_start"], utc=True) + pd.Timedelta(minutes=1)
    bars = Bars(end, frame["close"], frame["high"], frame["low"], frame["session_end_date"].astype(str).str[:10].to_numpy())
    return bars, {"canonical_bars_sha256": frame_sha}


def bars_g3(sessions: set[str]) -> tuple[Bars, dict]:
    import pandas as pd

    from src.backtest.gold import registry_events as events
    adm = events.require("dataset_admission", GC_ADMISSION)["payload"]
    snap = ROOT / adm["snapshot"]
    if sha(snap) != adm["snapshot_sha256"]:
        raise SystemExit("refused: GC snapshot differs from its admission")
    df = pd.read_csv(snap, usecols=["ts_ns", "session", "high", "low", "close"])
    df = df[df["session"].isin(sessions)].reset_index(drop=True)
    end = pd.to_datetime(df["ts_ns"] + 60_000_000_000, utc=True)
    bars = Bars(end, df["close"], df["high"], df["low"], df["session"].to_numpy())
    return bars, {"snapshot": adm["snapshot"], "snapshot_sha256": adm["snapshot_sha256"]}


# ------------------------------------------------------------------ signals
def signals_c1() -> list[dict]:
    out = []
    with C1_JOURNAL.open() as handle:
        for line in handle:
            e = json.loads(line)["event"]
            if e["type"] == "SIGNAL" and e["payload"].get("signal_eligible"):
                p = e["payload"]
                out.append({"session": p["session"], "t": _ms(p["signal_time"]), "dir": int(p["direction"]),
                            "stop": float(p["stop"]), "signal_close": float(p["signal_close"])})
    return out


def signals_g3() -> list[dict]:
    return [{"session": r["session"], "t": _ms(r["signal_time"]), "dir": int(r["direction"]), "stop": float(r["initial_stop"]),
             "signal_close": None} for r in csv.DictReader(G3_TRADES.open()) if r["arm"] == "A_unfiltered"]


# ------------------------------------------------------------------ measurement
def bracket(b: Bars, i0: int, iflat: int, p0: float, d: int, dist: float):
    if iflat <= i0:
        return None
    hi, lo = b.high[i0 + 1:iflat + 1], b.low[i0 + 1:iflat + 1]
    up = (hi >= p0 + 2 * dist) if d == 1 else (lo <= p0 - 2 * dist)
    dn = (lo <= p0 - dist) if d == 1 else (hi >= p0 + dist)
    iu = int(np.argmax(up)) if up.any() else math.inf
    idn = int(np.argmax(dn)) if dn.any() else math.inf
    if iu == math.inf and idn == math.inf:
        return d * (b.close[iflat] - p0) / dist, "flat", False
    if idn <= iu:
        return -1.0, "stop", idn == iu
    return 2.0, "target", False


def measure(name: str, b: Bars, sigs: list[dict]) -> dict:
    cfg = SETS[name]
    rng2, rng1 = np.random.default_rng(SEED_N2), np.random.default_rng(SEED_N1)
    cache, counts = {}, Counter()
    actual, n2, sessions, br_actual, br_n1 = [], [], [], [], []
    for s in sigs:
        i0 = b.find(s["t"])
        if i0 < 0 or b.sess[i0] != s["session"]:
            counts["reference_bar_missing"] += 1
            continue
        p0 = b.close[i0]
        dist = abs(p0 - s["stop"])
        if dist <= 0:
            counts["zero_stop_distance"] += 1
            continue
        if s["signal_close"] is not None and abs(p0 - s["signal_close"]) > 1e-6:
            counts["reference_differs_from_signal_close"] += 1
        iflat = b.at.get((s["session"], cfg["flat"]), -1)
        if s["session"] not in cache:
            w = [b.at[(s["session"], m)] for m in cfg["window"] if (s["session"], m) in b.at]
            deltas = np.full((len(w), len(KEYS)), np.nan)
            for k, j in enumerate(w):
                for h_i, h in enumerate(HORIZONS):
                    jh = b.find(int(b.end_ms[j]) + h * 60_000)
                    if jh >= 0 and b.sess[jh] == s["session"]:
                        deltas[k, h_i] = b.close[jh] - b.close[j]
                if iflat > j:
                    deltas[k, 4] = b.close[iflat] - b.close[j]
            cache[s["session"]] = (w, deltas)
        w, deltas = cache[s["session"]]
        if not w:
            counts["no_random_window_bars"] += 1
            continue
        row = np.full(len(KEYS), np.nan)
        for h_i, h in enumerate(HORIZONS):
            ih = b.find(s["t"] + h * 60_000)
            if ih >= 0 and b.sess[ih] == s["session"]:
                row[h_i] = s["dir"] * (b.close[ih] - p0) / dist
        if iflat > i0:
            row[4] = s["dir"] * (b.close[iflat] - p0) / dist
        counts.update(f"missing_{KEYS[k]}" for k in range(len(KEYS)) if np.isnan(row[k]))
        actual.append(row)
        sessions.append(s["session"])
        n2.append(s["dir"] * deltas[rng2.integers(len(w), size=N2_REPS)] / dist)          # (reps, horizons)
        br = bracket(b, i0, iflat, p0, s["dir"], dist)
        br_actual.append((s["session"], br))
        picks, dirs = rng1.integers(len(w), size=N1_REPS), rng1.choice([-1, 1], size=N1_REPS)
        for k, d in zip(picks, dirs):
            j = w[k]
            br_n1.append((s["session"], bracket(b, j, iflat, b.close[j], int(d), dist)))
    actual, n2 = np.array(actual), np.stack(n2)                                         # (n, H), (n, reps, H)
    out = {"signals": len(sigs), "measured": len(actual), "counts": dict(counts), "horizons": {}}
    for k, key in enumerate(KEYS):
        ok = ~np.isnan(actual[:, k])
        a = actual[ok, k]
        sess = [x for x, keep in zip(sessions, ok) if keep]
        rep_means = np.nanmean(n2[ok, :, k], axis=0)
        mean = float(a.mean())
        boot = _cluster_boot(sess, a)
        out["horizons"][key] = {
            "n": int(ok.sum()), "mean_r": mean, "sd_r": float(a.std(ddof=1)), "share_positive": float((a > 0).mean()),
            "A_p_one_sided": float((boot <= 0).mean()), "A_ci90": [float(np.quantile(boot, .05)), float(np.quantile(boot, .95))],
            "N2_mean_r": float(rep_means.mean()), "N2_p5_p95": [float(np.quantile(rep_means, .05)), float(np.quantile(rep_means, .95))],
            "minus_N2_r": mean - float(rep_means.mean()),
            "B_p_one_sided": float((1 + (rep_means >= mean).sum()) / (1 + N2_REPS))}
    out["bracket"] = {"actual": _bracket_summary(br_actual), "N1_random_direction": _bracket_summary(br_n1)}
    return out


def _cluster_boot(sessions: list[str], values: np.ndarray, seed: int = SEED_BOOT) -> np.ndarray:
    by = defaultdict(lambda: [0.0, 0])
    for s, v in zip(sessions, values):
        by[s][0] += float(v)
        by[s][1] += 1
    sums, cnt = np.array([x[0] for x in by.values()]), np.array([x[1] for x in by.values()])
    idx = np.random.default_rng(seed).integers(0, len(sums), size=(BOOT, len(sums)))
    return sums[idx].sum(axis=1) / cnt[idx].sum(axis=1)


def _bracket_summary(rows: list[tuple]) -> dict:
    rows = [(s, r) for s, r in rows if r is not None]
    out = {"paths": len(rows), "outcomes": dict(Counter(r[1] for _, r in rows)), "ambiguous_bars": sum(r[2] for _, r in rows)}
    for variant, keep in (("ambiguous_as_stop", lambda r: True), ("ambiguous_dropped", lambda r: not r[2])):
        sel = [(s, r) for s, r in rows if keep(r)]
        vals = np.array([r[0] for _, r in sel])
        boot = _cluster_boot([s for s, _ in sel], vals)
        resolved = [r for _, r in sel if r[1] != "flat"]
        out[variant] = {"paths": len(sel), "mean_r": float(vals.mean()),
                        "ci95": [float(np.quantile(boot, .025)), float(np.quantile(boot, .975))],
                        "target_first_share_of_resolved": (sum(r[1] == "target" for r in resolved) / len(resolved)) if resolved else None}
    return out


def holm(pvals: dict[str, float], alpha: float = .05) -> dict[str, float]:
    items = sorted(pvals.items(), key=lambda kv: kv[1])
    m, running, out = len(items), 0.0, {}
    for rank, (key, p) in enumerate(items):
        running = max(running, min(1.0, (m - rank) * p))
        out[key] = running
    return out


def run() -> int:
    if not _registered():
        raise SystemExit("refused: register before reading bars")
    target = OUT / "RESULT.json"
    if target.exists():
        raise SystemExit("refused: RESULT.json exists; the screen runs once")
    spec_sha = sha(SPEC)
    results, provenance = {}, {}
    sigs = signals_c1()
    b, provenance["C1_NQ"] = bars_c1()
    results["C1_NQ"] = measure("C1_NQ", b, sigs)
    del b
    gc.collect()
    g3 = signals_g3()
    b, provenance["G3_GC"] = bars_g3({s["session"] for s in g3})
    results["G3_GC"] = measure("G3_GC", b, g3)
    del b
    gc.collect()
    pvals = {f"{n}/{k}/{t}": results[n]["horizons"][k][f"{t}_p_one_sided"] for n in results for k in KEYS for t in ("A", "B")}
    adj = holm(pvals)
    labels = {}
    for n, r in results.items():
        for k in KEYS:
            r["horizons"][k]["A_p_holm"], r["horizons"][k]["B_p_holm"] = adj[f"{n}/{k}/A"], adj[f"{n}/{k}/B"]
        hs = r["horizons"].values()
        info = ("INFORMATION_WORTH_AN_EXIT" if any(h["mean_r"] >= .15 and h["A_p_holm"] < .05 and h["B_p_holm"] < .05 for h in hs)
                else "WEAK_INFORMATION" if any(h["mean_r"] >= .05 and h["B_p_one_sided"] < .05 for h in hs) else "NO_INFORMATION")
        n1 = r["bracket"]["N1_random_direction"]
        brk = ("BRACKET_FIGHTS_REVERSION" if n1["ambiguous_as_stop"]["ci95"][1] < 0 and n1["ambiguous_dropped"]["ci95"][1] < 0
               else "BRACKET_NEUTRAL")
        labels[n] = {"information": info, "bracket": brk}
    doc = {"id": ID, "spec_sha256": spec_sha, "class": "DESCRIPTIVE on consumed windows; validates nothing; changes no verdict",
           "results": results, "labels": labels, "holm_m": len(pvals), "provenance": provenance,
           "inputs": {rel(C1_JOURNAL): sha(C1_JOURNAL), rel(G3_TRADES): sha(G3_TRADES)},
           "written_at": datetime.now(timezone.utc).isoformat()}
    OUT.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(doc, indent=1, default=lambda x: x.item() if hasattr(x, "item") else str(x)) + "\n")
    print(json.dumps(labels))
    for n, r in results.items():
        print(n, "signals", r["signals"], "measured", r["measured"], r["counts"])
        for k, h in r["horizons"].items():
            print(f"  {k:>4} n={h['n']} mean={h['mean_r']:+.3f}R sd={h['sd_r']:.2f} pos={h['share_positive']:.2f} "
                  f"A p={h['A_p_one_sided']:.3f}/holm {h['A_p_holm']:.3f}  N2={h['N2_mean_r']:+.3f} "
                  f"[{h['N2_p5_p95'][0]:+.3f},{h['N2_p5_p95'][1]:+.3f}] diff={h['minus_N2_r']:+.3f} B p={h['B_p_one_sided']:.3f}/holm {h['B_p_holm']:.3f}")
        print("  bracket", json.dumps(r["bracket"]))
    print("sha256", sha(target))
    return 0


CAVEATS = [
    "Test B is unreliable by design (found after the run): N2 draws random times across the whole window, including before the "
    "signal, while keeping the signal's direction. Before a signal, price has mechanically moved in a way tied to that direction "
    "(C1's sweep against it, G3's breakout with it), so N2 carries look-ahead. C1's WEAK_INFORMATION label rests on test B and is "
    "not to be read as information. Tests A and the bracket test are unaffected.",
    "With 200 replications the smallest test-B p is 1/201, so the Holm-adjusted test-B p could not fall below 20/201 = 0.0995: "
    "INFORMATION_WORTH_AN_EXIT was unreachable through test B. Test A failed on its own (no horizon below raw p 0.15), so the "
    "conclusion does not depend on this.",
]


def record() -> int:
    path = OUT / "RESULT.json"
    doc = json.loads(path.read_text())
    name = f"{ID}-RESULT-1"
    event = {"event_id": hashlib.sha256(name.encode()).hexdigest(), "event_type": "research_decision", "name": name,
             "instrument": "MNQ (NQ bars); GC", "recorded_at": datetime.now(timezone.utc).isoformat(),
             "payload": {"spec_sha256": doc["spec_sha256"], "file": rel(path), "file_sha256": sha(path), "labels": doc["labels"],
                         "label": "DESCRIPTIVE on consumed windows. Validates nothing; changes no verdict.",
                         "caveats": CAVEATS},
             "source": rel(Path(__file__)), "broker_execution_enabled": False}
    print("appended" if append_event(event) else "already present", name)
    return 0


if __name__ == "__main__":
    steps = {"register": register, "run": run, "record": record}
    step = sys.argv[1] if len(sys.argv) > 1 else ""
    if step not in steps:
        raise SystemExit("usage: " + "|".join(steps))
    raise SystemExit(steps[step]())
