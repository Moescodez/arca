"""Read-only TradingView window geometry (workflow v32). No input, no Accessibility, no screen capture.

Operator v19 snapshots the TradingView window frame when a run begins and refuses every later step if the frame changes
("Original window moved or resized; intervention required", run b6ad2066: the frame changed ~8 s into the run while the
layout entry still had no geometry). The workflow therefore waits, before the run begins, until the window's on-screen
bounds have been identical for a few consecutive reads. Bounds come from CoreGraphics' public window list
(CGWindowListCopyWindowInfo) through ctypes: the same data the Dock and Mission Control read, window titles excluded.
"""
from __future__ import annotations

import ctypes
import ctypes.util
import time

_CG = _CF = None


def _libs():
    global _CG, _CF
    if _CG is None:
        _CG = ctypes.cdll.LoadLibrary(ctypes.util.find_library("CoreGraphics") or
                                      "/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        _CF = ctypes.cdll.LoadLibrary(ctypes.util.find_library("CoreFoundation") or
                                      "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        vp, cl, ci = ctypes.c_void_p, ctypes.c_long, ctypes.c_int
        _CG.CGWindowListCopyWindowInfo.restype, _CG.CGWindowListCopyWindowInfo.argtypes = vp, [ctypes.c_uint32, ctypes.c_uint32]
        _CF.CFArrayGetCount.restype, _CF.CFArrayGetCount.argtypes = cl, [vp]
        _CF.CFArrayGetValueAtIndex.restype, _CF.CFArrayGetValueAtIndex.argtypes = vp, [vp, cl]
        _CF.CFDictionaryGetValue.restype, _CF.CFDictionaryGetValue.argtypes = vp, [vp, vp]
        _CF.CFStringCreateWithCString.restype, _CF.CFStringCreateWithCString.argtypes = vp, [vp, ctypes.c_char_p, ctypes.c_uint32]
        _CF.CFStringGetCString.restype, _CF.CFStringGetCString.argtypes = ctypes.c_bool, [vp, ctypes.c_char_p, cl, ctypes.c_uint32]
        _CF.CFNumberGetValue.restype, _CF.CFNumberGetValue.argtypes = ctypes.c_bool, [vp, ci, vp]
        _CF.CFRelease.restype, _CF.CFRelease.argtypes = None, [vp]
    return _CG, _CF


def _key(cf, name: str):
    return cf.CFStringCreateWithCString(None, name.encode(), 0x08000100)      # kCFStringEncodingUTF8


def _num(cf, dct, key, kind=4):                                               # 4 kCFNumberSInt64Type, 6 kCFNumberFloat64Type
    v = cf.CFDictionaryGetValue(dct, key)
    if not v:
        return None
    out = ctypes.c_double() if kind == 6 else ctypes.c_int64()
    return out.value if cf.CFNumberGetValue(v, kind, ctypes.byref(out)) else None


def frames(owner: str = "TradingView") -> list[tuple]:
    """(x, y, width, height) of every on-screen, normal-layer window owned by `owner`, sorted."""
    cg, cf = _libs()
    arr = cg.CGWindowListCopyWindowInfo(1 | 16, 0)                             # OnScreenOnly | ExcludeDesktopElements
    if not arr:
        return []
    keys = {k: _key(cf, k) for k in ("kCGWindowOwnerName", "kCGWindowLayer", "kCGWindowBounds", "X", "Y", "Width", "Height")}
    out = []
    try:
        for i in range(cf.CFArrayGetCount(arr)):
            d = cf.CFArrayGetValueAtIndex(arr, i)
            name = cf.CFDictionaryGetValue(d, keys["kCGWindowOwnerName"])
            buf = ctypes.create_string_buffer(256)
            if not name or not cf.CFStringGetCString(name, buf, 256, 0x08000100) or buf.value.decode() != owner:
                continue
            if _num(cf, d, keys["kCGWindowLayer"]) != 0:
                continue
            b = cf.CFDictionaryGetValue(d, keys["kCGWindowBounds"])
            if not b:
                continue
            out.append(tuple(_num(cf, b, keys[k], 6) for k in ("X", "Y", "Width", "Height")))
    finally:
        for k in keys.values():
            cf.CFRelease(k)
        cf.CFRelease(arr)
    return sorted(out)


def wait_stable(read=frames, reads: int = 4, interval: float = 1.0, timeout: float = 30.0, sleep=time.sleep) -> dict:
    """Wait until `reads` consecutive reads (interval apart) show exactly one window with an identical frame.
    Returns {'stable': bool, 'frame', 'reads', 'changes', 'seconds'}; never raises on a read failure (fails open to the
    Operator's own guard, which still refuses any later change)."""
    start, last, same, changes, n = time.monotonic(), None, 0, 0, 0
    while time.monotonic() - start <= timeout:
        try:
            f = read()
        except OSError as exc:
            return {"stable": None, "frame": None, "reads": n, "changes": changes, "seconds": round(time.monotonic() - start, 1), "error": str(exc)[:200]}
        n += 1
        if not f and n >= 3 and last is None and changes == 0:
            return {"stable": None, "frame": None, "reads": n, "changes": 0, "seconds": round(time.monotonic() - start, 1),
                    "error": "window list unavailable (no TradingView window visible to CoreGraphics)"}
        cur = f[0] if len(f) == 1 else None
        if cur is not None and cur == last:
            same += 1
        else:
            if last is not None and cur != last:
                changes += 1
            same = 1 if cur is not None else 0
        last = cur
        if same >= reads:
            return {"stable": True, "frame": cur, "reads": n, "changes": changes, "seconds": round(time.monotonic() - start, 1)}
        sleep(interval)
    return {"stable": False, "frame": last, "reads": n, "changes": changes, "seconds": round(time.monotonic() - start, 1)}


def window_ids(owner: str = "TradingView") -> list[int]:
    """CoreGraphics window numbers of every on-screen, normal-layer window owned by `owner` (read-only; used to aim
    macOS `screencapture -l` at the TradingView window only)."""
    cg, cf = _libs()
    arr = cg.CGWindowListCopyWindowInfo(1 | 16, 0)
    if not arr:
        return []
    keys = {k: _key(cf, k) for k in ("kCGWindowOwnerName", "kCGWindowLayer", "kCGWindowNumber")}
    out = []
    try:
        for i in range(cf.CFArrayGetCount(arr)):
            d = cf.CFArrayGetValueAtIndex(arr, i)
            name = cf.CFDictionaryGetValue(d, keys["kCGWindowOwnerName"])
            buf = ctypes.create_string_buffer(256)
            if not name or not cf.CFStringGetCString(name, buf, 256, 0x08000100) or buf.value.decode() != owner:
                continue
            if _num(cf, d, keys["kCGWindowLayer"]) != 0:
                continue
            n = _num(cf, d, keys["kCGWindowNumber"])
            if n is not None:
                out.append(int(n))
    finally:
        for k in keys.values():
            cf.CFRelease(k)
        cf.CFRelease(arr)
    return sorted(out)
