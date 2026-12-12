# Arca — Quantitative Research & Data Governance Platform

[![CI](https://github.com/Moescodez/arca/actions/workflows/ci.yml/badge.svg)](https://github.com/Moescodez/arca/actions/workflows/ci.yml)

Arca is a systematic market-research engine built around one rule: **a result only counts if the process that produced it can be audited.** It combines a backtesting and replay engine, automated data-integrity controls that block look-ahead and data leakage, a tamper-evident experiment registry, and a daily paper-tracking pipeline.

Python 3.12 · Pine Script v6 · Pytest · Ruff · REST APIs · Git

---

## Overview

| Layer | What it does |
|---|---|
| **Research engine** | Registers a hypothesis, freezes its spec and code by hash, replays it on admitted data with modelled fees and slippage, and records the outcome, including failures. |
| **Data governance** | Every data request passes a date-and-symbol access guard first. Reserved and sealed evaluation windows can't be read until they are released, so evaluation data stays unseen. |
| **Paper-tracking pipeline** | A daily job pulls market data from a vendor REST API, filters the stock universe, screens it, and writes append-only, hash-chained JSONL journals. |
| **Strategy prototyping** | TradingView Pine Script v6 templates with cost modelling and a locked out-of-sample switch, checked by a static look-ahead linter. |

## Key engineering and governance highlights

### Look-ahead and data-leakage prevention — [`src/data_acquisition/protected.py`](src/data_acquisition/protected.py)
- A single source of truth for protected date windows, by instrument family (index, gold, everything else).
- Every symbol maps to a family, including ETFs, leveraged trackers, option roots and volatility indices. A request that overlaps a protected window is refused before any data is fetched.
- Mixed-symbol requests are checked per instrument, and inputs that are not bare symbols are rejected. Owner releases are narrow and named, and recorded exposures are disclosed without unlocking anything.
- **184 dedicated tests**, plus a test that fails if any new market-data fetcher has no documented protection.

### Reproducible experiment registry — [`src/research/experiment_registry.py`](src/research/experiment_registry.py)
- An append-only ledger in which each event carries the SHA-256 checksum of the one before it, so any edit breaks the chain.
- A trial is registered with its spec hash before any price data is opened. Re-running an identical configuration is refused, and every changed configuration gets a new versioned ID.
- In the private research deployment: **2,403 events and 906 registered trials** so far, with outcomes, corrections and dispositions all recorded.
- Failures are recorded, not buried: the private deployment keeps a closed-research log of every failed family, with its best real figures and the condition under which it may be reopened, which prevents cherry-picking and repeat testing. The log is part of the unpublished research record.
- Written admission gates ([`docs/research/RESEARCH_ADMISSION_GATES_v2.md`](docs/research/RESEARCH_ADMISSION_GATES_v2.md)) separate exploratory results from validated ones.

### Automated daily paper-tracking pipeline — [`src/cyborg/`](src/cyborg/)
- Daily market-data ingestion from a vendor REST API, gated by a recorded authorization before any request is made.
- Universe filtering keeps only liquid US common stocks. Each symbol is re-checked against the access guard, so no index tracker, ETF or fund reaches disk.
- Screening, a paper-trade ledger and a decision journal, all **append-only, hash-chained JSONL**.
- Frozen rules are pinned by hash, and the tracker disables itself if a pinned file changes.
- **193 tests** across 11 test modules.

### Arca Command Portal v2.2 — [`src/portal/`](src/portal/) · [`tools/vscode-arca-portal/`](tools/vscode-arca-portal/)
- A zero-dependency local command center: a Python standard-library HTTP server on 127.0.0.1 (no web framework, no build step) and a vanilla-JS UI with inline SVG visuals and ⌘K search.
- Five views: Overview, Desk, Sleeves, Research and Governance. Every read passes a path guard that refuses secrets files, raw vendor data and protected logs, and desk rows are reduced to ratios, sizes and statuses.
- The only write actions (append a paper-journal entry, size a position, start a desk data fetch) are CSRF- and origin-guarded POST endpoints: a same-origin `Origin` and `Sec-Fetch-Site` check, a per-start session token, JSON-only bodies capped at 16 KB, and no CORS. Audit-hook tests prove each action writes only the file it is allowed to.
- A zero-dependency VS Code launcher (status-bar item and Activity Bar view) starts the portal, waits for its health check and opens it.

### 5-Agent Trading Desk — [`src/desk/`](src/desk/) · [`docs/desk/ARCA_DESK_PLAYBOOK.md`](docs/desk/ARCA_DESK_PLAYBOOK.md)
- A deterministic decision checklist for a personal account: catalyst grade, market regime and structure, position sizing, red-team bear case, and a hash-chained journal that keeps process score and P&L apart. Sizes come only from the formula; no caller can pass one.
- Live inputs from free sources, each verified and labelled: end-of-day bars, the 09:30–09:35 bar with same-source relative volume, option chains with IV and delta solved from the bid/ask mid (Black-Scholes), SEC 8-K filings, and earnings actual vs estimate.
- A rule-based catalyst grader and three-bullet critic run on every fetch. AI reviewer roles may overwrite them, but cannot size or approve a trade.
- Fetches write only inside a path-guarded cache, and broker execution is disabled. **323 desk and portal tests.**

### Adversarial review architecture
- Separation of duties: a **design** role proposes, an **engineering** role implements an approved spec, and an independent **integrity reviewer** audits both the spec and the result.
- The reviewer can veto integrity and arithmetic defects: look-ahead, protected-window reads, impossible fills, cost errors, uncounted trials, or edits to frozen files. Weaker objections go on a risk scorecard for the decision-maker.
- Every registration and run requires explicit owner approval. Role specifications live in [`docs/review_roles/`](docs/review_roles/).

### TradingView Pine Script v6 module — [`pinescript/`](pinescript/)
- Strategy templates that fill on bar close only, with no intrabar recalculation and no future-bar access.
- Commission and slippage are modelled per side, with a documented stress setting.
- A benchmark table is drawn on the chart. It compares the signal with same-length "twin" entries at offset dates. The **out-of-sample window stays locked** until its approval toggle is set.
- Each script is checked by [`src/research/pine_lookahead.py`](src/research/pine_lookahead.py) before registration.

## Architecture

```text
src/
  data_acquisition/   access guard (protected.py), data catalog, vendor fetchers
  research/           experiment registry, admission gates, risk scenarios, study modules
  backtest/           replay engine, execution and cost models
  cyborg/             daily data store, universe filter, screen, paper ledger, journals
  portal/             local command portal: stdlib HTTP server, guarded actions, vanilla-JS UI
  desk/               5-agent trading desk: checklist, live $0 fetch, baseline agents, journal
  app/, ui/           local research dashboard (FastAPI)
scripts/              one-command study runners: freeze → register → run → verify → record
tests/                4,800+ pytest tests, run offline
pinescript/           Pine Script v6 strategy templates
tradingview/          Pine research packages and indicator sources
configs/              frozen rule sets and risk policies (JSON)
tools/                zero-dependency VS Code launcher for the command portal
docs/                 research policy, admission gates, desk playbook, review roles, pipeline design
legacy_archive/       the original single-ticker scanner, kept for the modules that still import it
static/, templates/   dashboard front end and CSV templates
```

**Integrity conventions (written research policy, enforced in code and tests where possible):** register before opening data · freeze specs and code by SHA-256 · never rerun a consumed evaluation · results are reported in risk units at modelled costs *and* doubled costs · a zero-fill stress run counts as untested, not passed · broker execution stays disabled.

## Verification / quickstart

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt

# Access guard and paper-tracking pipeline (offline, ~20 s)
OMP_NUM_THREADS=1 python -m pytest tests/test_protected_*.py tests/test_cyborg_*.py -q

# Full offline suite (4,992 tests)
OMP_NUM_THREADS=1 python -m pytest -q

# Lint the governance core (rule set pinned in ruff.toml)
ruff check src/data_acquisition/protected.py tests/test_protected_*.py
```

Ruff runs on every edited file. Its configuration excludes two hash-keyed engine modules, whose content keys saved results.

## Public edition

This repository is the public edition of a private research system. The research record itself is not published: the experiment registry, the closed-research log, evidence reports, vendor market data, frozen study specs, desktop-automation logs, and the desk's live data cache and decision journal. The command portal and the desk therefore start empty here: every view shows an empty state until you run a fetch or log a paper entry. 173 tests that read that record are listed in [`tests/private_evidence_tests.txt`](tests/private_evidence_tests.txt) and reported as skipped, so nothing is hidden. Each one passes in the private repository.

## Further documentation

- Command portal and VS Code launcher: [`src/portal/`](src/portal/) · [`tools/vscode-arca-portal/README.md`](tools/vscode-arca-portal/README.md) · desk playbook: [`docs/desk/ARCA_DESK_PLAYBOOK.md`](docs/desk/ARCA_DESK_PLAYBOOK.md)
- Admission gates: [v2](docs/research/RESEARCH_ADMISSION_GATES_v2.md) · [v3](docs/research/RESEARCH_ADMISSION_GATES_v3.md) · risk scenario: [`RESEARCH_RISK_SCENARIO_v1.md`](docs/research/RESEARCH_RISK_SCENARIO_v1.md) · deflated Sharpe: [`DEFLATED_SHARPE_METHOD.md`](docs/research/DEFLATED_SHARPE_METHOD.md)
- Replay execution validation: [`docs/REPLAY_EXECUTION_VALIDATION.md`](docs/REPLAY_EXECUTION_VALIDATION.md) · safety guardrails: [`docs/SAFETY_GUARDRAILS.md`](docs/SAFETY_GUARDRAILS.md)
- Paper-tracking pipeline design: [`docs/cyborg/`](docs/cyborg/)

Built with AI-assisted engineering. Every change is test-gated, and every research trial is approved by the owner.

## Disclaimer

Arca is a research and paper-tracking system: it does not place orders, and broker execution is disabled. Nothing here is investment advice.
