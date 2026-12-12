"""Small explicit downloads of existing research summaries; no bars, jobs or registry writes."""
from __future__ import annotations

import hashlib
import html
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from src.research.bounded_io import read_bounded_regular_file
from src.utils.log_sanitize import mask_secrets

ROOT = Path(__file__).resolve().parents[2]
OPTIONS = ROOT / "docs/research/arca_options"
MAX_BYTES = 1_000_000


def options_brief() -> dict:
    """Read a saved owner brief, without fetching quotes or upgrading its evidence."""
    candidates = sorted(p for p in OPTIONS.glob("WEEKLY_BRIEF_*.md")
                        if re.fullmatch(r"WEEKLY_BRIEF_\d{4}-\d{2}-\d{2}\.md", p.name))
    if not candidates:
        return {"available": False, "classification": "SAVED_RESEARCH_NOT_LIVE_QUOTES",
                "text": "No saved options brief is available.", "source": None, "sha256": None}
    path = candidates[-1]
    body = read_bounded_regular_file(path, maximum_bytes=128_000, label="saved options brief", root=OPTIONS)
    return {"available": True, "classification": "SAVED_RESEARCH_NOT_LIVE_QUOTES",
            "text": mask_secrets(body.decode("utf-8")), "source": str(path.relative_to(ROOT)),
            "sha256": hashlib.sha256(body).hexdigest()}


def _text(value) -> str:
    return html.escape(mask_secrets(str(value if value is not None else "—")))


def report(brief: dict, results: dict, *, now: datetime | None = None) -> bytes:
    """Only explicit summary fields enter the download. It remains an offline snapshot."""
    now = now or datetime.now(timezone.utc)
    snapshot = {
        "exported_at": now.isoformat(), "brief_as_of": brief.get("generated_at"),
        "insights": [{k: item.get(k) for k in ("headline", "explanation", "source_time", "next_action", "verification", "evidence_class")}
                     for item in brief.get("brief", {}).values() if item],
        "health": {k: ((brief.get("status") or {}).get("health") or {}).get(k) for k in ("overall", "checks", "not_ok", "checked_at")},
        "results": [{k: row.get(k) for k in ("title", "market", "evidence_class", "verdict_text", "verification", "as_of", "window")}
                    | {"stats": {k: (row.get("stats") or {}).get(k) for k in ("trades", "net_cents", "stress_net_cents")}}
                    for row in results.get("entries", [])[:2000]],
        "unavailable": sorted({str(row.get("source", "unknown")) for row in brief.get("unavailable", []) + results.get("unavailable", [])}),
    }
    canonical = json.dumps(snapshot, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()
    if len(canonical) > MAX_BYTES:
        raise ValueError("Portable summary exceeds its size budget")
    if len(results.get("entries", [])) > 2000:
        raise ValueError("Portable summary exceeds its row budget; no partial export")
    digest = hashlib.sha256(canonical).hexdigest()
    def money(value):
        return "—" if value is None else f"${value / 100:,.2f}"
    insights = "".join(f"<article><h3>{_text(i['headline'])}</h3><p>{_text(i['explanation'])}</p><p>Next: {_text(i['next_action'])}</p><small>Source recorded: {_text(i['source_time'])}</small></article>" for i in snapshot["insights"])
    rows = "".join("<tr>" + "".join(f"<td>{_text(v)}</td>" for v in (
        row['title'], row['market'], row['evidence_class'], row['verdict_text'],
        row['stats']['trades'], money(row['stats']['net_cents']), money(row['stats']['stress_net_cents']), row['verification'])) + "</tr>"
        for row in snapshot["results"])
    content = f'''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>ARCA saved research report</title><style>body{{font:17px system-ui;line-height:1.5;max-width:1100px;margin:24px auto;padding:0 18px;color:#17212b;background:#fff}}article{{border-bottom:1px solid #bbb;padding:14px 0}}table{{border-collapse:collapse;width:100%;font-size:14px}}td,th{{padding:10px;text-align:left;border-bottom:1px solid #ccc}}.scroll{{overflow-x:auto}}small,footer{{overflow-wrap:anywhere}}@media print{{body{{max-width:none}}}}</style>
<h1>ARCA saved research report</h1><p><strong>Offline snapshot — not live system health or current quotes.</strong></p>
<p>Exported {_text(snapshot['exported_at'])}. Brief generated {_text(snapshot['brief_as_of'])}.</p>
<p>Private owner copy. Development results are not independent validation. No strategy was run for this report.</p>
<h2>Today</h2>{insights}<p>Health at capture: {_text(json.dumps(snapshot['health'], sort_keys=True))}</p>
<p>Unavailable at capture: {_text(', '.join(snapshot['unavailable']) or 'None reported')}</p>
<h2>Results</h2><div class="scroll"><table><thead><tr><th>Strategy</th><th>Market</th><th>Evidence</th><th>Verdict</th><th>Trades</th><th>Net</th><th>Stress net</th><th>Verification</th></tr></thead><tbody>{rows}</tbody></table></div>
<h2>ARCA Options</h2><p>Saved options briefs are available through the authenticated ARCA interface. This export omits quote-level and third-party narrative content. A saved brief is not a current contract recommendation.</p>
<h2>Operation</h2><p>This file remains readable without the Mac. It cannot monitor, approve research or execute Python. The current ARCA private endpoint and scheduled jobs depend on the Mac. Remote research writes are disabled and the new-trial hold remains active.</p>
<footer><p>Summary SHA-256: {_text(digest)}</p><p>Export contains summary text only; no raw market data, credentials or live registry.</p></footer></html>'''
    body = content.encode("utf-8")
    if len(body) > MAX_BYTES:
        raise ValueError("Portable report exceeds its size budget")
    return body
