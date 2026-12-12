"""Step 1: the single-stock allow-list and the tracker ban. Fails closed.

A symbol is tradable here only if all of these hold:
- it is a bare US root (1-5 letters, optional one-letter class);
- protected.py does not map it to a guarded family (index futures, QQQ/SPY/IWM, their leveraged, inverse and sibling
  trackers, the index option roots such as SPX, SPXW, NDX, XSP and RUT, the Dow complex, gold);
- it is not in the config's extra ban list (sector, leveraged, volatility and single-stock ETFs that protected.py leaves
  as context);
- Massive's reference list has it as an active US common stock (type CS). ETFs, ETNs, funds, ADRs, units, warrants and
  preferreds are other types, so they never enter;
- its name does not read like a fund;
- its name does not read like a preferred share, a note or a unit. Massive types these CS too: the first real
  reference list (2026-12-07) held 89 of them among 5,289, and three depositary shares of convertible preferred
  stock (GOOGM, GOOGN, MCHPP) were liquid enough to be stored before this check existed.
Anything unknown is excluded. The owner's 1c audit bucket (index, ETF and leveraged trackers) cannot be planned.
"""
from __future__ import annotations

import re
from collections import Counter
from typing import Any, Iterable, Mapping

from src.data_acquisition import protected

BARE = re.compile(r"[A-Z]{1,5}(\.[A-Z])?")
FUND_NAME = re.compile(r"\b(ETF|ETN|ETFs|Fund|ProShares|Direxion|iShares|SPDR|GraniteShares|YieldMax|Roundhill|Defiance|"
                       r"Tradr|T-REX|Leverage Shares|Invesco QQQ|2X|3X)\b", re.I)
NOT_COMMON = re.compile(r"\b(Preferred (Stock|Shares?|Units?)|Pfd|Depositary Shares?|(Senior|Subordinated|Junior Subordinated|Unsecured) "
                        r"(Notes|Debentures)|Notes [Dd]ue|Debentures [Dd]ue|Warrants?|Bitcoin Trust|Ethereum Trust|"
                        r"Acquisition (Corp\.?|Company|Corporation),? Units?)\b", re.I)
OCC = re.compile(r"^([A-Z]{1,5})(\d{2})(\d{2})(\d{2})([CP])(\d{8})$")


class UniverseError(PermissionError):
    """The symbol is not a permitted single stock. Nothing was stored or planned."""


def banned_reason(symbol: str, extra_banned: Iterable[str] = ()) -> str | None:
    """Why a symbol is banned whatever the reference list says, or None."""
    s = str(symbol or "").strip().upper()
    if not BARE.fullmatch(s):
        return "not a bare US stock symbol"
    fam = protected.family(s)
    if fam != "context":
        return f"{fam} instrument or tracker (src/data_acquisition/protected.py)"
    if s in {str(x).upper() for x in extra_banned}:
        return "ETF or tracker on the CYBORG ban list"
    return None


def exclusion_reason(symbol: str, reference: Mapping[str, Mapping[str, Any]], cfg: Mapping[str, Any]) -> str | None:
    """Why a symbol is not in the universe, or None when it is an allowed single stock."""
    u = cfg["universe"]
    s = str(symbol or "").strip().upper()
    why = banned_reason(s, u["extra_banned"])
    if why:
        return why
    row = reference.get(s)
    if row is None:
        return "not in the common-stock reference list"
    if row.get("type") != u["massive_type"]:
        return f"type {row.get('type') or 'missing'}, not common stock"
    if str(row.get("locale") or "").lower() != u["massive_locale"] or row.get("active") is False:
        return "not an active US listing"
    if FUND_NAME.search(str(row.get("name") or "")):
        return "name reads like a fund"
    if NOT_COMMON.search(str(row.get("name") or "")):
        return "name reads like a preferred share, a note or a unit"
    return None


def allow_list(reference: Mapping[str, Mapping[str, Any]], cfg: Mapping[str, Any]) -> tuple[set[str], Counter]:
    """The allowed symbols of a reference list, and the count of each exclusion reason."""
    allowed, reasons = set(), Counter()
    for s in reference:
        why = exclusion_reason(s, reference, cfg)
        if why is None:
            allowed.add(str(s).upper())
        else:
            reasons[why.split(" (")[0]] += 1
    return allowed, reasons


def guard_symbols(symbols: Iterable[str], cfg: Mapping[str, Any]) -> None:
    """Refuse a set of symbols about to be stored if any is banned. Each symbol is checked by its own family."""
    bad = {s: why for s in symbols if (why := banned_reason(s, cfg["universe"]["extra_banned"]))}
    if bad:
        shown = ", ".join(f"{s} ({why})" for s, why in sorted(bad.items())[:8])
        raise UniverseError(f"{len(bad)} banned symbol(s) would be stored: {shown}")


def parse_call(occ_symbol: str) -> dict[str, Any]:
    """An OCC call contract as {root, expiry (ISO), strike, occ_symbol}. Puts and adjusted roots are refused."""
    occ = str(occ_symbol or "").replace(" ", "").upper()
    m = OCC.match(occ)
    if not m:
        raise UniverseError("contract must be an OCC symbol such as NVDA270115C00150000 (adjusted roots are refused)")
    root, yy, mm, dd, right, strike = m.groups()
    if right != "C":
        raise UniverseError("CYBORG-LEADER-v1 journals long calls only")
    from datetime import date
    return {"root": root, "expiry": date(2000 + int(yy), int(mm), int(dd)).isoformat(), "strike": int(strike) / 1000,
            "occ_symbol": occ}


def occ_call(root: str, expiry: str, strike: float) -> str:
    from datetime import date
    d = date.fromisoformat(expiry)
    return f"{root.upper()}{d:%y%m%d}C{int(round(float(strike) * 1000)):08d}"
