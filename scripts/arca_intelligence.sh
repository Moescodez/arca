#!/usr/bin/env bash
# Arca Intelligence launcher. Usage: scripts/arca_intelligence.sh {install|build|api|dev|test|start}
#   install  install frontend dependencies (npm ci when a lockfile exists)
#   build    typecheck and build the UI into apps/arca-intelligence/dist
#   api      run the read-only API (and the built UI) on http://127.0.0.1:8710
#   dev      run the Vite dev server on http://127.0.0.1:5173 (needs `api` running)
#   test     run the Python and frontend suites and record the result for the Command Center
#   start    build, then serve on :8710
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
APP="$ROOT/apps/arca-intelligence"
PY="$ROOT/.venv/bin/python"
export OMP_NUM_THREADS=1 PYTHONPATH="$ROOT"

case "${1:-start}" in
  install) cd "$APP" && if [ -f package-lock.json ]; then npm ci; else npm install; fi ;;
  build)   cd "$APP" && ./node_modules/.bin/tsc -b --noEmit && ./node_modules/.bin/vite build ;;
  api)     cd "$ROOT" && exec "$PY" -m src.arca_intelligence.server ;;
  dev)     cd "$APP" && exec npx vite ;;
  test)
    cd "$ROOT"
    set +e
    py_out=$("$PY" -m pytest tests/test_arca_intelligence_api.py tests/test_arca_paper_views.py tests/test_arca_experiments.py tests/test_arca_app_shell.py -q 2>&1); py_rc=$?
    js_out=$(cd "$APP" && ./node_modules/.bin/vitest run 2>&1); js_rc=$?
    set -e
    echo "$py_out" | tail -3; echo "$js_out" | grep -E "Tests|Test Files" || true
    "$PY" - "$py_out" "$js_out" <<'PY'
import json, re, sys, datetime, pathlib
def counts(text, passed_re, failed_re):
    p = re.search(passed_re, text); f = re.search(failed_re, text)
    return (int(p.group(1)) if p else 0, int(f.group(1)) if f else 0)
py = counts(sys.argv[1], r"(\d+) passed", r"(\d+) failed")
js = counts(re.sub(r"\x1b\[[0-9;]*m", "", sys.argv[2]), r"Tests\s+(\d+) passed", r"Tests\s+(?:.*?)(\d+) failed")
out = pathlib.Path("reports/arca_intelligence/test_runs.json"); out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(json.dumps({"recorded_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"), "suites": [
    {"name": "Python API (pytest)", "passed": py[0], "failed": py[1], "command": "pytest tests/test_arca_intelligence_api.py tests/test_arca_paper_views.py tests/test_arca_experiments.py tests/test_arca_app_shell.py"},
    {"name": "Frontend (vitest)", "passed": js[0], "failed": js[1], "command": "npx vitest run"}]}, indent=1))
print("recorded", out)
PY
    [ $py_rc -eq 0 ] && [ $js_rc -eq 0 ] ;;
  start)   "$0" build && exec "$0" api ;;
  *) echo "usage: $0 {install|build|api|dev|test|start}" >&2; exit 2 ;;
esac
