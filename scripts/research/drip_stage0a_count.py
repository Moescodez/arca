"""DRIP-OCP-DISCOUNT-v1 stage 0a: count plans, plan-months and N_eff from the coded plan terms (owner-approved 2026-12-10).

    .venv/bin/python scripts/research/drip_stage0a_count.py

Inputs are terms only: EDGAR full-text hits (`drip_stage0a_hits.py`), discount-term snippets (`drip_stage0a_extract.py`)
and the main session's reading of each candidate plan's prospectus and 8-K notices, coded in PLANS below with the
accession that supports each term. No price, plan proceeds or implied plan price is used.

Frozen rules (SCREEN_BRIEF.md section 5, approved with this stage):
- N_eff = sum(m_t) / (1 + (m_bar - 1) * rho), rho 0.3 primary, 0.5 alongside; m_t = plans with an investment date in month t.
- STARVED: fewer than 2 plans or N_eff < 100.
- Excluded before any price: no documented exit route, or a cost above 1.5% of a $1,000 cycle.
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "data/research/drip_ocp_v1/edgar_raw"
OUT = ROOT / "reports/research/drip_ocp_v1/stage0a"
W0, W1 = "2018-05", "2026-06"


def months(a: str, b: str, step: int = 1, only: tuple[int, ...] = ()) -> list[str]:
    y, m = map(int, a.split("-"))
    out = []
    while f"{y:04d}-{m:02d}" <= b:
        if not only or m in only:
            out.append(f"{y:04d}-{m:02d}")
        m += step
        while m > 12:
            y, m = y + 1, m - 12
    return [x for x in out if W0 <= x <= W1]


# Coded by the main session from the plan documents; quotes are abridged from the cited filing.
PLANS = [
    {"ticker": "UMH", "cik": "0000752642", "exchange": "NYSE", "discount": "5% fixed (higher of 95% of 4-day avg high-low or 95% of investment-day avg; round-up per prospectus)",
     "fixed": True, "small_purchase_cap": "$500-$1,000 a month without waiver", "schedule": "monthly (dividend payment date or the 15th)",
     "eligibility": "holders of record, or via a participating broker", "terms_source": "424B3 0001493152-21-002238 (prospectus dated 2019-06-17), filed 2021-02-01",
     "in_force_confirmed_to": "2021-02", "in_force_note": "no later DRIP prospectus or discount notice found; S-3ASR 2023-05-18 and 2026-05-11 carry no plan terms",
     "exit_route": "none stated in the plan: transfer out needs written instructions with a Medallion signature guarantee; no sale facility or days stated",
     "exit_documented": False, "sale_fee_usd": None,
     "months_generous": months("2018-05", "2026-06"), "months_confirmed": months("2018-05", "2021-02")},
    {"ticker": "MSEX", "cik": "0000066004", "exchange": "Nasdaq", "discount": "time-limited windows announced by 8-K: 5% (from 2019-01-02 to 200,000 shares or 2019-12-30; 'nearly fully subscribed' 2019-07-31), 3% (announced 2021-08-03, to 2022-08-01), 3% (2023-03-01 to 2023-12-01 or 200,000 shares)",
     "fixed": True, "small_purchase_cap": "per prospectus (quarterly limit, red team: $25,000)", "schedule": "assumed monthly (not verified)",
     "eligibility": "first-time investors and registered holders", "terms_source": "8-K EX-99.1 2018-12-18, 2019-01-29..2019-07-31, 2021-08-03..2022-07-22, 2023-02-08..2023-11-09; 424B3 2018-12-13; 424B5 2025-07-29",
     "in_force_confirmed_to": "window end dates as announced; actual end of the 2019 window (share cap) unknown",
     "exit_route": "plan sale within 10 trading days of the request; $15 administrative fee plus brokerage commission per sale; book-entry transfer allowed, days not stated",
     "exit_documented": True, "sale_fee_usd": 15.0,
     "months_generous": months("2019-01", "2019-12") + months("2021-08", "2022-07") + months("2023-03", "2023-11"),
     "months_confirmed": months("2019-01", "2019-07") + months("2021-08", "2022-07") + months("2023-03", "2023-11")},
    {"ticker": "RIVE", "cik": "0001590799", "exchange": "Nasdaq (listing start not verified; 25-NSE 2021-11-30)", "discount": "5% on all plan purchases, including voluntary cash",
     "fixed": True, "small_purchase_cap": "$40-$10,000 a month", "schedule": "monthly investment dates",
     "eligibility": "shareholders who enrol at least 10% of their shares in the plan", "terms_source": "S-3D 0000943374-19-000455 (2019-10-17); S-3DPOS 2019-05-13; 424B3 2013-08-19",
     "in_force_confirmed_to": "2021-11 (merger; plan deregistered 2021-12-01)",
     "exit_route": "plan sale, usually daily; $15.00 transaction fee plus a per-share charge",
     "exit_documented": True, "sale_fee_usd": 15.0,
     "months_generous": months("2018-05", "2021-11"), "months_confirmed": months("2018-05", "2021-11")},
    {"ticker": "FCCO", "cik": "0000932781", "exchange": "Nasdaq", "discount": "97% of market value, but only if shares are newly issued, which is at the company's option (open-market purchases get no discount)",
     "fixed": False, "small_purchase_cap": "up to $5,000 per dividend period", "schedule": "quarterly (dividend payment dates)",
     "eligibility": "holders of record only (street-name shares must be moved into own name)", "terms_source": "424B3 0001552781-21-000835 (2021-12-06); S-3D 2019-01-31",
     "in_force_confirmed_to": "2021-12 prospectus; later status not checked",
     "exit_route": "Computershare batch sale within 5 business days, or move to DRS and then a broker; sale fees not stated in dollars in the prospectus",
     "exit_documented": True, "sale_fee_usd": None,
     "months_generous": months("2018-05", "2026-06", only=(2, 5, 8, 11)), "months_confirmed": []},
    {"ticker": "PGC", "cik": "0001050743", "exchange": "Nasdaq", "discount": "3% on all plan purchases (S-3D 2018-07-13), eliminated by S-3DPOS 2019-01-30",
     "fixed": True, "small_purchase_cap": "optional cash only before dividend payment dates", "schedule": "quarterly (dividend payment dates)",
     "eligibility": "record holders and beneficial owners", "terms_source": "S-3D 0001193125-18-217572 (2018-07-13); S-3DPOS 2019-01-30",
     "in_force_confirmed_to": "2019-01-30",
     "exit_route": "batch sale within 5 business days; sale fees not stated in dollars",
     "exit_documented": True, "sale_fee_usd": None,
     "months_generous": ["2018-08", "2018-11"], "months_confirmed": ["2018-08", "2018-11"]},
]

# Main-session classification of every in-window issuer with a discount mention (72 read, plus pre-2018 fixed plans).
OTHER = {
    "discount_on_reinvested_dividends_only": ["TDS", "BPOP", "Stewardship Financial", "ENB", "BCE", "NNN", "INREIT (not listed)"],
    "discretionary_small_purchase_no_public_term": ["MAA", "OGS", "OKE", "WELL (currently 0%)", "DBRG", "FBRT", "Anworth", "HASI", "EVRG",
                                                     "VTRS", "X (0-3%)", "FNCB (0-10%; 2% announced 2016 for dividends)", "MFA", "HNNA",
                                                     "EBTC", "BRBS", "OHI", "KRG (none offered)", "SLG (none offered)", "DOC (none offered)",
                                                     "VRE (none offered)", "ONB (reserved)", "INDB (none currently)"],
    "waiver_only_large_purchases": ["LNT", "AGNC", "ARR", "NLY", "ARI", "BXMT", "Bryn Mawr", "BXP", "BRX", "COF", "CPK", "CTO", "CLDT", "CWEN",
                                    "Duke Realty", "EPR", "EXC", "Flagstar", "FLNG", "KIM", "MGEE", "NFG", "NJR", "NYCB", "OGE", "PNM", "PPL",
                                    "PREIT (>$5,000)", "RWT", "SFL", "STWD", "TRST", "WBS", "ZNOG", "Dynex", "IVR", "Cypress Sharpridge"],
    "not_open_to_owner": ["DGICA (agency stock purchase plan; DRIP has no discount wording)"],
}


def n_eff(month_lists: list[list[str]], rho: float) -> tuple[float, int, float]:
    c = Counter(m for ms in month_lists for m in ms)
    total = sum(c.values())
    if not c:
        return 0.0, 0, 0.0
    mbar = total / len(c)
    return total / (1 + (mbar - 1) * rho), total, mbar


def included(p: dict) -> tuple[bool, str]:
    if not p["fixed"]:
        return False, "discount not fixed (company option / discretionary)"
    if not p["exit_documented"]:
        return False, "no documented exit route"
    if p["sale_fee_usd"] is None:
        return False, "sale fee not stated in dollars (cost unverifiable)"
    if p["sale_fee_usd"] / 1000 >= 0.015:
        return False, f"sale cost >= 1.5% of a $1,000 cycle (${p['sale_fee_usd']:.0f} plus commission)"
    return True, ""


def main() -> None:
    hits = json.loads((RAW / "hits_all.json").read_text())
    snip = json.loads((RAW / "snippets_by_cik.json").read_text())
    rows, kept = [], []
    for p in PLANS:
        ok, why = included(p)
        rows.append({k: v for k, v in p.items() if not k.startswith("months")} |
                    {"plan_months_generous": len(p["months_generous"]), "plan_months_confirmed": len(p["months_confirmed"]),
                     "included_after_frozen_exclusions": ok, "exclusion_reason": why})
        if ok:
            kept.append(p)
    scen = {}
    for name, lists in {
        "A_generous_all_5_plans_no_exclusions": [p["months_generous"] for p in PLANS],
        "B_confirmed_terms_fixed_only_no_exclusions": [p["months_confirmed"] for p in PLANS if p["fixed"]],
        "C_frozen_rule_after_exclusions": [p["months_confirmed"] for p in kept],
    }.items():
        e3, tot, mbar = n_eff(lists, 0.3)
        e5, _, _ = n_eff(lists, 0.5)
        scen[name] = {"plans": sum(1 for x in lists if x), "plan_months": tot, "m_bar": round(mbar, 2),
                      "n_eff_rho_0.3": round(e3, 1), "n_eff_rho_0.5": round(e5, 1)}
    c = scen["C_frozen_rule_after_exclusions"]
    decision = "STARVED_FORWARD_ONLY" if (c["plans"] < 2 or c["n_eff_rho_0.3"] < 100) else "COUNT_OK"
    result = {
        "study": "DRIP-OCP-DISCOUNT-v1", "stage": "0a", "sleeve": "A",
        "approval": "Owner 2026-12-10: 'Approve DRIP-OCP-DISCOUNT-v1 stage 0a and add the kills to DEAD_ENDS'",
        "window": [W0, W1], "search_window_filed": ["2010-01-01", "2026-06-30"],
        "edgar": {"fts_hits": len(hits), "filings": len({h['adsh'] for h in hits}), "issuers": len({h['ciks'][0] for h in hits}),
                  "issuers_with_discount_snippets": len(snip)},
        "plans_with_fixed_or_conditional_small_purchase_discount": rows,
        "other_issuers_classified": OTHER,
        "scenarios": scen, "decision": decision,
        "frozen_rule": "STARVED if fewer than 2 plans or N_eff < 100 (rho 0.3) after exclusions; exclusions: no documented exit route, or cost above 1.5% of a $1,000 cycle",
        "no_prices_read": True,
        "disclosures": [
            "Six cover-page 'last reported/closing price' figures (UMH 2019-06-13, MSEX 2018-12-11 and 2025-07-28, FCCO 2021-12-03, RIVE 2019-10-15, PGC 2018-07-10) were printed unmasked while extracting fees; single prospectus-date quotes, not plan pricing or exit prices, and not used.",
            "Submissions metadata showed a PGC S-3D filed 2026-09-25 (after 2026-07-01); only its form and date were seen.",
            "Plan investment schedules for MSEX are assumed monthly; RIVE's listing start date is unverified.",
            "EDGAR full-text search only; plans whose documents avoid the query phrases are missed.",
        ],
    }
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / "STAGE0A_RESULT.json"
    path.write_text(json.dumps(result, indent=2))
    print(json.dumps({"scenarios": scen, "decision": decision}, indent=1))
    print("sha256", hashlib.sha256(path.read_bytes()).hexdigest())


if __name__ == "__main__":
    main()
