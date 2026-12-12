#!/usr/bin/env bash
# Push split branches and open stacked PRs on GitHub.
# Requires: gh auth login  OR  GITHUB_TOKEN with repo scope
set -euo pipefail
cd "$(dirname "$0")/.."
REPO="Moescodez/OSINT-Recon-Tool"

branches=(
  chore/import-soxl-codebase
  feat/sec-edgar-catalyst
  feat/notion-sync-pipeline-audit
  feat/analyst-execution-audit
  feat/pipeline-cli-wiring
  feat/scan-hardening
  feat/notion-ops-tooling
  feat/pro-dashboard
  feat/weekly-brief
  feat/research-pipeline-archive
)

echo "Pushing branches..."
for b in "${branches[@]}"; do
  git push -u origin "$b"
done

if ! command -v gh >/dev/null 2>&1; then
  echo "Install gh (https://cli.github.com/) then re-run, or open PRs manually on GitHub."
  exit 0
fi

create_pr() {
  local title=$1 head=$2 base=$3 body=$4
  gh pr create --repo "$REPO" --title "$title" --head "$head" --base "$base" --body "$body"
}

create_pr "Import SOXL Ultimate research codebase baseline" \
  chore/import-soxl-codebase main \
  "Bootstrap PR: replaces README-only history with full research codebase through professional lab release."

create_pr "Add SEC EDGAR catalyst fetcher and enrichment" \
  feat/sec-edgar-catalyst chore/import-soxl-codebase \
  "Data/strategy layer: EDGAR fetcher, catalyst enrichment, document source wiring."

create_pr "Add Notion sync schema and pipeline audit gate" \
  feat/notion-sync-pipeline-audit chore/import-soxl-codebase \
  "Integrations: sync schema, export fixes, PASS/FAIL pipeline audit before Notion sync."

create_pr "Add analyst execution audit desk" \
  feat/analyst-execution-audit chore/import-soxl-codebase \
  "Analyst desk: validates fundamentals/catalyst/technical/backtest readiness from exports."

create_pr "Wire Notion pipeline validation into CLI and scan export" \
  feat/pipeline-cli-wiring chore/import-soxl-codebase \
  "CLI: notion-pipeline-audit, schema validate/repair, analyst-audit, export/sync wiring. Merge after PRs 1–3 or as combined integration."

create_pr "Harden large-universe scans for pipeline validation" \
  feat/scan-hardening feat/notion-sync-pipeline-audit \
  "Scan reliability (parallel review): fd limits, Polygon 429, batched journaling. Also merged into feat/pipeline-cli-wiring for the stacked PRs 6–9."

create_pr "Add Notion operations and page tooling" \
  feat/notion-ops-tooling feat/pipeline-cli-wiring \
  "Notion ops: health, debug, sync DB setup, agent handoff, ticker pages. Base includes scan hardening merge."

create_pr "Add pro dashboard and top-5 research modules" \
  feat/pro-dashboard feat/notion-ops-tooling \
  "Dashboard: top-5 candidates, market summary, dossiers, ranker utilities."

create_pr "Add weekly research brief with optional OpenAI validator" \
  feat/weekly-brief feat/pro-dashboard \
  "Weekly brief generator + optional OpenAI validation; adds openai to requirements.txt."

create_pr "Add research pipeline orchestration and reports archive" \
  feat/research-pipeline-archive feat/weekly-brief \
  "End-to-end research pipeline CLI, reports archive, source handles."

echo "Done. Merge order: PR0 → main, then review parallel PRs 1–3, then stack 4→9."
