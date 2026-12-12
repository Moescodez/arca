#!/bin/bash
# Owner-run: first Desk journal backup and restoration drill (advisor item 3, 2026-11-24).
#   bash scripts/desk_journal_restore_drill.sh
# 1. makes a new backup generation (additive; never deletes);
# 2. verifies the live journal;
# 3. dry-run restore against the live journal (expected NOTHING_TO_RESTORE; nothing changes);
# 4. full restore into a throwaway copy under $TMPDIR (never the live journal), then verifies that copy
#    and compares its hash with the live journal.
# The live journal is never written. Prints only statuses, counts and hashes: no keys, no account data.
set -euo pipefail
cd "$(dirname "$0")/.."
PY=.venv/bin/python
LIVE=data/journal/desk_journal.jsonl
DRILL_DIR="$(mktemp -d "${TMPDIR:-/tmp}/desk_drill.XXXXXX")"
DRILL="$DRILL_DIR/desk_journal.jsonl"

echo "== 1/4 backup"
before="$(ls -1d ~/ThesisForge_Backups/2026* 2>/dev/null | tail -1 || true)"
"$PY" scripts/backup_thesisforge.py > "$DRILL_DIR/backup.out" 2>&1 || { echo "BACKUP FAILED (see $DRILL_DIR/backup.out)"; exit 1; }
GEN="$(ls -1d ~/ThesisForge_Backups/2026* | tail -1)"
[ "$GEN" != "$before" ] || { echo "NO NEW GENERATION"; exit 1; }
echo "generation: $(basename "$GEN")"
[ -f "$GEN/files/$LIVE" ] && echo "journal in backup: yes" || { echo "journal in backup: NO"; exit 1; }

echo "== 2/4 verify live journal"
"$PY" -m src.desk.journal verify

echo "== 3/4 dry-run restore against the live journal (expect NOTHING_TO_RESTORE)"
"$PY" -m src.desk.journal restore --from "$GEN"

echo "== 4/4 restore into a throwaway copy and verify it"
"$PY" -m src.desk.journal restore --from "$GEN" --to "$DRILL" --apply
"$PY" - "$DRILL" "$LIVE" <<'EOF'
import hashlib, sys
from pathlib import Path
from src.desk import journal as J
drill, live = Path(sys.argv[1]), Path(sys.argv[2])
rows = J.read(drill)  # raises on any chain or schema break
h = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
same = h(drill) == h(live)
print(f"drill copy: {len(rows)} events, chain OK; identical to live journal: {same}")
print("DRILL PASSED" if same else "DRILL: copy verified but differs from live (live journal gained events after the backup?)")
EOF
echo "throwaway copy left at $DRILL (safe to ignore; nothing else changed)"
