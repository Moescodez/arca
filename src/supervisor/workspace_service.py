"""Explicit, local evidence review. Page reads never launch provider work."""
import json
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock

from src.app.trading_workspace import read_object

ROOT = Path(__file__).resolve().parents[2]
REVIEW_PATH = ROOT / 'data/supervisor/workspace_review.json'
_review_lock = Lock()


def cycle_outcome(cycle):
    before, after = cycle.get('pre_scan_gap_total'), cycle.get('post_scan_gap_total')
    resolved = max(0, before - after) if isinstance(before, (int, float)) and isinstance(after, (int, float)) else None
    status = ('not_run' if not cycle else 'dry_run' if cycle.get('dry_run') else
              'unverified' if resolved is None else 'improved' if resolved > 0 else 'no_improvement')
    return {'status': status, 'actions_attempted': len(cycle.get('actions_taken') or []),
            'gaps_before': before, 'gaps_after': after, 'net_gaps_resolved': resolved,
            'errors': len(cycle.get('errors') or []), 'generated_at': cycle.get('generated_at')}


def freshness(value):
    try:
        stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
        age = (datetime.now(timezone.utc) - stamp).total_seconds() / 3600
        return 'unknown' if age < 0 else 'stale' if age > 24 else 'recent'
    except (ValueError, TypeError, AttributeError):
        return 'unknown'


def runtime_status():
    from src.ai.provider_registry import is_llm_enabled
    from src.research.research_scheduler import get_background_scheduler_status
    scheduler = get_background_scheduler_status()
    from src.supervisor.continuous_improvement import improvement_status
    return {'review_running': _review_lock.locked(), 'review_mode': 'rules_only',
            'llm_configured': is_llm_enabled(), 'scheduler': scheduler, 'maintenance': improvement_status(),
            'automation': 'running' if scheduler.get('thread_alive') else 'enabled_not_running' if scheduler.get('enabled') else 'disabled'}


def cached_payload():
    from src.supervisor.project_memory import load_action_queue, load_decision_log, load_roadmap
    from src.supervisor.supervisor_plan import build_action_plan
    from src.supervisor.upgrade_proposals import list_upgrade_proposals
    state = read_object(ROOT / 'data/supervisor/supervisor_state.json')
    review = read_object(REVIEW_PATH)
    cycle = read_object(ROOT / 'data/supervisor/improvement_cycle_latest.json')
    return {'available': True, 'state': state, 'roadmap': load_roadmap(),
            'action_plan': build_action_plan(state, persist=False),
            'action_queue': load_action_queue().get('items') or [],
            'decision_log': load_decision_log(limit=8), 'upgrade_proposals': list_upgrade_proposals()[:5],
            'bob_audit': review.get('bob_audit') or [],
            'supervision_hierarchy': review.get('supervision_hierarchy') or {},
            'desk_inspection_summary': review.get('desk_inspection_summary') or {},
            'system_operations': read_object(ROOT / 'reports/system_status_latest.json'),
            'review': review, 'runtime': runtime_status(), 'cycle_outcome': cycle_outcome(cycle),
            'state_freshness': freshness(state.get('generated_at')),
            'review_freshness': freshness(review.get('generated_at')), 'cached_only': True,
            'research_only_note': 'Saved evidence review. Refreshing this page does not refresh providers or execute repairs.'}


def run_review():
    """Review existing artifacts and persist a dated result; no LLM or repair calls."""
    if not _review_lock.acquire(blocking=False):
        raise RuntimeError('A review is already running')
    try:
        from src.supervisor.bob_audit import run_bob_audit
        from src.supervisor.supervision_hierarchy import build_supervision_hierarchy
        from src.research.analyst_inspection import inspect_ticker_desks, DESK_KEYS
        companies = ROOT / 'data/research/companies'
        tickers = sorted(p.name for p in companies.iterdir() if p.is_dir()
                         and p.name.replace('.', '').replace('-', '').isalnum()
                         and any((p / f).exists() for f in ('board_record.json', 'technicals.json', 'unified_state.json'))) if companies.exists() else []
        rows = []
        for sym in tickers:
            record = read_object(ROOT / 'data/research/companies' / sym / 'board_record.json')
            record['ticker'] = sym
            item = inspect_ticker_desks(record)
            rows.append({k: item.get(k) for k in ['ticker', 'overall_status', 'present_count', 'weak_count', 'missing_count', 'score']})
        audit = run_bob_audit(tickers=tickers) if tickers else []
        hierarchy = build_supervision_hierarchy(audit) if tickers else {}
        for manager in hierarchy.get("managers", []):
            for row in manager.get("tickers", []):
                if row.get("ticker") not in tickers:
                    row.update(status="warn", message=f"{row['ticker']}: not reviewed; no saved research")
                    manager["status"] = "warn"
                    manager["warnings"].append(row["message"])
        result = {'generated_at': datetime.now(timezone.utc).isoformat(), 'mode': 'rules_only',
                  'scope': 'Saved artifact checks only; no market-data refresh, LLM calls or repairs.',
                  'status': 'completed_with_gaps' if audit or any(r['missing_count'] or r['weak_count'] for r in rows) else 'completed' if rows else 'no_data',
                  'ticker_count': len(tickers), 'bob_audit': audit,
                  'supervision_hierarchy': hierarchy,
                  'desk_inspection_summary': {'ticker_count': len(rows), 'tickers': rows, 'desk_keys': list(DESK_KEYS),
                    'incomplete_tickers': [r for r in rows if r['overall_status'] != 'complete'],
                    'complete_count': sum(r['overall_status'] == 'complete' for r in rows)}}
        REVIEW_PATH.parent.mkdir(parents=True, exist_ok=True)
        temporary = REVIEW_PATH.with_suffix('.tmp')
        temporary.write_text(json.dumps(result, indent=2, default=str))
        temporary.replace(REVIEW_PATH)
        return result
    finally:
        _review_lock.release()
