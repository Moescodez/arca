"""Screenshot of the results TABLE only, from the TradingView window (macOS `screencapture -l <window id>`). Sends no input.

Used by the native workflow's table presets (workflow v36) and by scripts/mac/volman_capture.py. The window id comes from the
read-only CoreGraphics window list (tradingview_window_geometry.window_ids). The full-window frame goes to a temporary file
and is deleted; only the crop of the white results table is kept, so the evidence never shows the live chart, its price axis
or its legend (current and therefore protected ES prices). Detection needs a dark chart background (TradingView's dark
theme): on a light background the white table cannot be isolated, and the capture fails closed.
Needs Screen Recording permission for the Terminal app that runs it (System Settings > Privacy & Security), granted once.
"""
from __future__ import annotations

import hashlib
import subprocess
import tempfile
from pathlib import Path

import numpy as np

from src.research.tradingview_window_geometry import window_ids

SCALE = 4             # block size for the white mask: 1-px cell borders and thin text strokes vanish at this scale


def table_box(gray: np.ndarray) -> tuple[int, int, int, int] | None:
    """(x0, y0, x1, y1) of the largest white rectangle in the upper-right part of a dark window; None if not isolatable."""
    from scipy import ndimage
    h, w = gray.shape
    right = gray[int(.04 * h):int(.96 * h), int(.30 * w):]
    if np.median(right) > 110:                        # light background: the white table cannot be separated from it
        return None
    hh, ww = h // SCALE, w // SCALE
    blocks = (gray[:hh * SCALE, :ww * SCALE] >= 235).reshape(hh, SCALE, ww, SCALE).mean(axis=(1, 3)) >= .5
    blocks[:, : int(.30 * ww)] = False                # the table sits top-right; the legend and toolbars sit left
    # v45 (run 142b666e): a thin white line at the window's right edge merged with a table that touches that edge, so the
    # merged box was mostly empty and rejected. An opening removes lines one block wide; every component is then tried,
    # largest first, and the first that passes the checks is the table.
    blocks = ndimage.binary_opening(blocks, structure=np.ones((3, 3), bool))
    lab, n = ndimage.label(blocks)
    if n == 0:
        return None
    sizes = ndimage.sum(blocks, lab, range(1, n + 1))
    for k in (np.argsort(sizes)[::-1] + 1):
        ys, xs = np.where(lab == k)
        x0, x1, y0, y1 = xs.min() * SCALE, (xs.max() + 1) * SCALE, ys.min() * SCALE, (ys.max() + 1) * SCALE
        fill = blocks[ys.min():ys.max() + 1, xs.min():xs.max() + 1].mean()
        if x1 - x0 >= 150 and y1 - y0 >= 60 and fill >= .6:
            break
    else:
        return None
    return int(max(0, x0 - 2)), int(max(0, y0 - 2)), int(min(w, x1 + 2)), int(min(h, y1 + 2))   # plain ints (JSON-safe)


def table_box_fullres(gray: np.ndarray) -> tuple[int, int, int, int] | None:
    """Dark chart: the largest connected white (>= 235) region at full resolution in the right 70% of the window, if it is
    table-shaped (>= 150 x 60 px, at least 60% white). This is exactly what the diagnostics measured as the 529 x 462 table
    in run 142b666e."""
    from scipy import ndimage
    h, w = gray.shape
    top, left = int(.04 * h), int(.30 * w)
    right = gray[top:int(.96 * h), left:]
    # v49 (run ab72b190): a large study table can fill more than half of this region, so its median is white even on a
    # dark chart. The dark-chart test is therefore made on a ring just OUTSIDE each candidate region (below).
    white = right >= 235
    lab, n = ndimage.label(white)
    if n == 0:
        return None
    sizes = ndimage.sum(white, lab, range(1, n + 1))
    objs = ndimage.find_objects(lab)
    for k in (np.argsort(sizes)[::-1][:5] + 1):
        sl = objs[int(k) - 1]
        y0, y1, x0, x1 = sl[0].start, sl[0].stop, sl[1].start, sl[1].stop
        if x1 - x0 >= 150 and y1 - y0 >= 60 and white[y0:y1, x0:x1].mean() >= .6:
            gy0, gy1, gx0, gx1 = top + y0, top + y1, left + x0, left + x1
            ring = np.concatenate([gray[max(0, gy0 - 8):gy0, gx0:gx1].ravel(), gray[gy1:gy1 + 8, gx0:gx1].ravel(),
                                   gray[gy0:gy1, max(0, gx0 - 8):gx0].ravel(), gray[gy0:gy1, gx1:gx1 + 8].ravel()])
            if ring.size and np.median(ring) > 110:
                continue                               # surrounded by light pixels: chart background, not a table
            # The table is FOUND in the right 70% but may extend further left (wide study pages): take the full extent of the
            # same white region across the whole window width, seeded at the found region.
            full = gray[top:int(.96 * h)] >= 235
            flab, _ = ndimage.label(full)
            seed = flab[(y0 + y1) // 2, left + (x0 + x1) // 2]
            if seed == 0:
                ys, xs = np.nonzero(lab == k)
                seed = flab[ys[0], left + xs[0]]
            fsl = ndimage.find_objects(flab)[int(seed) - 1] if seed else None
            if fsl is not None:
                fy0, fy1, fx0, fx1 = fsl[0].start, fsl[0].stop, fsl[1].start, fsl[1].stop
                if (fx1 - fx0) * (fy1 - fy0) <= 4 * (x1 - x0) * (y1 - y0) and full[fy0:fy1, fx0:fx1].mean() >= .6:
                    y0, y1, x0, x1 = fy0, fy1, fx0 - left, fx1 - left
            return (int(max(0, left + x0 - 2)), int(max(0, top + y0 - 2)), int(min(w, left + x1 + 2)), int(min(h, top + y1 + 2)))
    return None


def _runs(mask_row: np.ndarray, minlen: int) -> list[tuple[int, int]]:
    """(start, end) of every run of True at least `minlen` long in a 1-D boolean array."""
    d = np.diff(np.concatenate(([0], mask_row.astype(np.int8), [0])))
    starts, ends = np.where(d == 1)[0], np.where(d == -1)[0]
    return [(int(a), int(b)) for a, b in zip(starts, ends) if b - a >= minlen]


def table_box_bordered(gray: np.ndarray) -> tuple[int, int, int, int] | None:
    """Light chart background (v42 run 026d2807: a fresh layout's chart is light): find the table by its 1-px dark grid.
    The table's top and bottom border lines are long dark horizontal runs with the same x-extent; its left and right
    borders are dark vertical runs between them; the inside is mostly white."""
    h, w = gray.shape
    x_lo, x_hi, y_lo, y_hi = int(.30 * w), w - 40, int(.03 * h), int(.97 * h)
    dark = gray < 150          # black or grey border lines; light-theme grid lines are ~240
    lines: dict[tuple[int, int], list[int]] = {}
    for y in range(y_lo, y_hi):
        for a, b in _runs(dark[y, x_lo:x_hi], 150):
            key = next((k for k in lines if abs(k[0] - (a + x_lo)) <= 3 and abs(k[1] - (b + x_lo)) <= 3), (a + x_lo, b + x_lo))
            lines.setdefault(key, []).append(y)
    best = None
    for (x0, x1), ys in lines.items():
        y0, y1 = min(ys), max(ys)
        if y1 - y0 < 60 or len(ys) < 2:
            continue
        left, right = dark[y0:y1 + 1, max(0, x0 - 1):x0 + 2].any(axis=1).mean(), dark[y0:y1 + 1, max(0, x1 - 2):x1 + 1].any(axis=1).mean()
        inside = (gray[y0 + 1:y1, x0 + 1:x1 - 1] >= 235).mean() if x1 - x0 > 4 and y1 - y0 > 4 else 0
        if left >= .9 and right >= .9 and inside >= .6:
            area = (x1 - x0) * (y1 - y0)
            if best is None or area > best[0]:
                best = (area, (x0, y0, x1, y1))
    if best is None:
        return None
    x0, y0, x1, y1 = best[1]
    return int(max(0, x0 - 2)), int(max(0, y0 - 2)), int(min(w, x1 + 3)), int(min(h, y1 + 3))


def table_box_text(gray: np.ndarray) -> tuple[int, int, int, int] | None:
    """Light chart, borderless table (Pine tables have no border unless border_color is set): the table is a dense block of
    black text on white in the upper-right of the chart. Light-theme candles and volume are coloured (grey level ~110-180),
    so only near-black pixels count; the price-axis labels form a narrow column at the right edge and are excluded by
    width and edge contact."""
    from scipy import ndimage
    h, w = gray.shape
    ink = gray < 70
    ink[:, : int(.30 * w)] = False
    ink[: int(.06 * h)] = False
    ink[int(.94 * h):] = False
    grown = ndimage.binary_dilation(ink, structure=np.ones((27, 41), bool))
    lab, n = ndimage.label(grown)
    boxes = []
    for sl in ndimage.find_objects(lab):
        y0, y1, x0, x1 = sl[0].start, sl[0].stop, sl[1].start, sl[1].stop
        if x1 >= w - 3 or (x1 - x0 < 100 and x0 >= .88 * w):
            continue                                   # price-axis labels: narrow blocks at the right edge
        boxes.append([x0, y0, x1, y1])
    # Table columns can be far apart (label column, value column): merge blocks that overlap vertically and sit close.
    merged = True
    while merged:
        merged = False
        for i in range(len(boxes)):
            for j in range(i + 1, len(boxes)):
                a_, b_ = boxes[i], boxes[j]
                vov = min(a_[3], b_[3]) - max(a_[1], b_[1])
                gap = max(a_[0], b_[0]) - min(a_[2], b_[2])
                if vov >= .5 * min(a_[3] - a_[1], b_[3] - b_[1]) and gap <= 120:
                    boxes[i] = [min(a_[0], b_[0]), min(a_[1], b_[1]), max(a_[2], b_[2]), max(a_[3], b_[3])]
                    boxes.pop(j)
                    merged = True
                    break
            if merged:
                break
    best = None
    for x0, y0, x1, y1 in boxes:
        if x1 - x0 < 150 or y1 - y0 < 60:
            continue
        inside = gray[y0:y1, x0:x1]
        if (inside >= 235).mean() < .6 or (inside < 70).mean() < .005:
            continue
        area = (x1 - x0) * (y1 - y0)
        if best is None or area > best[0]:
            best = (area, (x0, y0, x1, y1))
    if best is None:
        return None
    x0, y0, x1, y1 = best[1]
    return int(max(0, x0 - 4)), int(max(0, y0 - 4)), int(min(w, x1 + 4)), int(min(h, y1 + 4))


def diagnose(gray: np.ndarray) -> dict:
    """Numbers only (no image is kept): why no table was found."""
    from scipy import ndimage
    h, w = gray.shape
    right = gray[int(.04 * h):int(.96 * h), int(.30 * w):]
    white = right >= 235
    lab, n = ndimage.label(white)
    big = (0, 0)
    for sl in ndimage.find_objects(lab) if n else []:
        size = (sl[1].stop - sl[1].start, sl[0].stop - sl[0].start)
        if size[0] * size[1] > big[0] * big[1]:
            big = size
    return {"background_median": int(np.median(right)), "window_size": [int(w), int(h)],
            "white_fraction_right": round(float(white.mean()), 4), "largest_white_block_wh": [int(big[0]), int(big[1])],
            "ink_fraction_right": round(float((right < 70).mean()), 4)}


def capture(out: Path) -> dict:
    ids = window_ids()
    if len(ids) != 1:
        return {"ok": False, "error": f"expected exactly one TradingView window on screen, found {len(ids)}"}
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp()) / "frame.png"
    try:
        r = subprocess.run(["screencapture", "-x", "-o", "-l", str(ids[0]), str(tmp)], capture_output=True, text=True)
        if r.returncode != 0 or not tmp.exists():
            return {"ok": False, "error": f"screencapture failed: {r.stderr.strip()[:200]}", "window_id": ids[0]}
        from PIL import Image
        with Image.open(tmp) as im:
            rgb = im.convert("RGB")
        gray = np.asarray(rgb.convert("L"))
        if gray.shape[1] < 800 or gray.shape[0] < 500 or int(gray.max()) - int(gray.min()) <= 60:
            return {"ok": False, "error": "window image looks blank: grant Screen Recording to this Terminal", "window_id": ids[0]}
        box = table_box_fullres(gray) or table_box(gray) or table_box_bordered(gray) or table_box_text(gray)
        if box is None:
            return {"ok": False, "window_id": ids[0], **diagnose(gray),
                    "error": "results table not isolated (no white table found top-right)"}
        rgb.crop(box).save(out)
        return {"ok": True, "sha256": hashlib.sha256(out.read_bytes()).hexdigest(), "width": box[2] - box[0],
                "height": box[3] - box[1], "window_id": ids[0], "crop_box": list(box), "window_size": [int(gray.shape[1]), int(gray.shape[0])]}
    finally:
        tmp.unlink(missing_ok=True)
        try:
            tmp.parent.rmdir()
        except OSError:
            pass
