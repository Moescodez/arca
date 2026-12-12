"""ThesisIQ /research — UI Rescue professional command center."""

from __future__ import annotations

from src.ui.ticker_logo import ticker_logo_html
from src.ui.thesisiq_theme import CSS_MARKER, THEME_CSS, app_nav, thesisiq_css_href

_CHIP_TICKERS = ("AMD", "PLTR", "NVDA", "TSLA", "QQQ")


def _ticker_chips_html() -> str:
    parts = []
    for sym in _CHIP_TICKERS:
        logo = ticker_logo_html(sym, size=18, css_class="ticker-logo ticker-logo-sm")
        parts.append(f'<a class="ticker-chip" href="/research/ticker/{sym}">{logo}{sym}</a>')
    return "".join(parts)


def render_markets_panel_body(*, spa: bool = False) -> str:
    pulse_href = 'href="#" onclick="switchTab(\'pulse\');return false;"' if spa else 'href="/research/market-pulse"'
    assistant_href = 'href="#" onclick="switchTab(\'assistant\');return false;"' if spa else 'href="/research/assistant"'
    supervisor_href = 'href="#" onclick="switchTab(\'supervisor\');return false;"' if spa else 'href="/research/supervisor"'
    return f"""
  <section class="hero-compact" id="heroSection">
    <div class="screener-header">
      <div>
        <h1 class="screener-title">Research Terminal</h1>
        <p class="screener-subtitle">Stock screener · evidence gates · rules-only AI · research-only (no execution)</p>
      </div>
    </div>
    <div class="hero-badges" id="headerBadges"></div>
    <p class="muted" id="meta" style="margin-top:10px">Loading board…</p>
    <div class="ticker-chips" id="tickerChips">
      {_ticker_chips_html()}
    </div>
  </section>

  <div class="market-summary-grid">
    <div class="market-summary-card" id="marketSummaryMain">
      <div class="section-label" style="margin-top:0">Market summary</div>
      <div class="market-movers-strip" id="marketMoversStrip"><div class="mover-card"><span class="muted">Loading benchmarks…</span></div></div>
      <div class="market-context-bar" id="marketContextBar"></div>
    </div>
    <div class="market-summary-card">
      <div class="section-label" style="margin-top:0">Major indices</div>
      <div class="market-indices-list" id="majorIndicesList"><div class="muted" style="padding:12px 0">Loading…</div></div>
    </div>
  </div>

  <div class="section-label">Gate summary</div>
  <div class="card" id="gateSummaryPanel" style="margin-bottom:20px"><h2>Why no candidates?</h2><p class="muted">Loading gate counts…</p></div>

  <div class="section-label">Intelligence summary</div>
  <div class="metric-strip" id="summaryCards"></div>

  <div class="section-label">Workspace freshness <span class="muted" style="font-weight:400;font-size:12px">· local artifact ages</span></div>
  <div class="metric-strip freshness-strip" id="freshnessCards"><div class="metric-card"><div class="metric-sub muted">Loading freshness…</div></div></div>

  <div class="section-label">Edge Workflow <span class="muted" style="font-weight:400;font-size:12px">· research-only · manual review required</span></div>
  <p class="muted" id="edgeDisclaimer" style="margin:0 0 12px;font-size:13px">ARCA shows fewer candidates by design. Missing data is separated from rejected setups.</p>
  <div class="metric-strip" id="edgeWorkflowCards"></div>
  <div class="table-panel" id="edgeReviewQueue" style="margin-bottom:20px">
    <div class="table-toolbar"><strong>Today&rsquo;s Review Queue</strong></div>
    <div class="table-wrap">
      <table class="screener-table">
        <thead>
          <tr>
            <th>Symbol</th><th>Universe</th><th>Status</th><th>Confidence</th>
            <th>Setup</th><th>TI</th><th>Blocker</th><th>Next action</th>
          </tr>
        </thead>
        <tbody id="edgeQueueRows"><tr><td colspan="8" class="empty-table">Loading edge workflow…</td></tr></tbody>
      </table>
    </div>
  </div>

  <div class="section-label">Canonical Reliability <span class="muted" style="font-weight:400;font-size:12px">· legacy live-readiness route retired · no execution authority</span></div>
  <p class="muted" id="liveReadinessDisclaimer" style="margin:0 0 12px;font-size:13px">The legacy eight-gate promotion path is retired. Canonical 43-gate research evidence never grants broker, evaluation-account, or live-trading authority.</p>
  <div class="metric-strip" id="liveReadinessCards"></div>

  <div class="section-label">Stock screener</div>
  <div class="table-panel screener-panel" id="researchTable">
    <div class="table-toolbar screener-toolbar">
      <input id="search" type="search" class="tv-search-inline" placeholder="Filter symbol, name, or sector…" style="min-width:220px;padding:8px 12px 8px 32px;border-radius:999px;border:1px solid var(--border);background:var(--surface);color:var(--text)">
      <button type="button" class="btn btn-primary btn-sm" id="refreshBtn">Refresh</button>
      <button type="button" class="btn btn-sm" id="manualReviewBtn">Manual review</button>
      <button type="button" class="btn btn-sm" id="blockedOnlyBtn">Blocked</button>
    </div>
    <div class="tv-filter-bar" id="gradeFilterBar">
      <button type="button" class="tv-filter-pill active" data-grade="">All statuses</button>
      <button type="button" class="tv-filter-pill" data-grade="High Conviction">High Conviction</button>
      <button type="button" class="tv-filter-pill" data-grade="Mixed / Research">Mixed / Research</button>
      <button type="button" class="tv-filter-pill" data-grade="Weak / Pass">Weak / Pass</button>
    </div>
    <div class="tv-view-tabs" id="screenerViewTabs">
      <button type="button" class="active" data-view="overview">Overview</button>
      <button type="button" data-view="risk">Risk Plan</button>
      <button type="button" data-view="options">Options</button>
      <button type="button" data-view="earnings">Earnings</button>
    </div>
    <div class="table-wrap">
      <table class="screener-table">
        <thead id="screenerHead">
          <tr>
            <th>Symbol</th><th class="col-num">Price</th><th class="col-num">Chg %</th><th class="col-sparkline">1M</th><th>Status</th><th class="col-num">Confluence</th><th>Setup</th>
            <th class="col-num">Strategy</th><th>Risk Plan</th><th>Options</th><th>Earnings</th><th>Sector</th>
            <th>Blocker</th>
          </tr>
        </thead>
        <tbody id="rows"><tr><td colspan="13" class="empty-table">Loading…</td></tr></tbody>
      </table>
    </div>
  </div>

  <div class="grid-2" style="margin-top:20px">
    <div class="card action-panel" id="actionPanel"><h2>What to do now</h2><p class="muted">Loading…</p></div>
    <div class="card" id="supervisorPanel"><h2>Supervisor</h2><p class="muted">Loading…</p></div>
  </div>

  <div class="feature-grid" id="productCards">
    <a class="feature-card" {pulse_href} style="text-decoration:none;color:inherit">
      <h3>Market Pulse</h3>
      <p>Lightweight rules-only market mood — indices, volatility, sectors, crypto risk. No company research.</p>
      <p class="cmd-chip" style="margin-top:10px">python main.py market-pulse --save</p>
    </a>
    <a class="feature-card" {assistant_href} style="text-decoration:none;color:inherit">
      <h3>Ask ARCA</h3>
      <p>Rules-only assistant over local artifacts with source citations.</p>
    </a>
    <div class="feature-card" id="dailyBriefCard">
      <h3>Daily Brief</h3>
      <p>Watchlist briefing with blockers, stale data warnings, and suggested commands.</p>
      <p class="cmd-chip" style="margin-top:10px">python main.py daily-report</p>
    </div>
    <a class="feature-card" {supervisor_href} style="text-decoration:none;color:inherit">
      <h3>Supervisor Health</h3>
      <p>System readiness, action plan, and deployment posture.</p>
    </a>
    <div class="feature-card">
      <h3>Refresh Data</h3>
      <p>Update board records and ticker artifacts from local research pipeline.</p>
      <p class="cmd-chip" style="margin-top:10px">python main.py board-sync --tickers AMD PLTR</p>
    </div>
  </div>

  <div class="section-label">Market context</div>
  <div class="grid" id="intelPanels"></div>
"""


def render_markets_panel_scripts(*, spa: bool = False) -> str:
    spa_flag = "true" if spa else "false"
    return f"""
<script>
const SPA_MODE = {spa_flag};
function openSupervisorPanel() {{
  if (SPA_MODE && typeof switchTab === 'function') {{ switchTab('supervisor'); return; }}
  location.href = '/research/supervisor';
}}
/* {CSS_MARKER} */
const esc = s => String(s ?? '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
let allRows = [], boardPayload = {{}}, tableFilter = 'all';
let confMap = {{}}, gradeFilter = '', screenerView = 'overview';

const TV_SLUGS = {{
  NVDA:'nvidia', AMD:'advanced-micro-devices', PLTR:'palantir', META:'meta-platforms',
  TSLA:'tesla', COIN:'coinbase', UNH:'unitedhealth', GOOG:'alphabet', GOOGL:'alphabet',
  'BRK.B':'berkshire-hathaway', 'BRK.A':'berkshire-hathaway', QQQ:'invesco-qqq-trust', SPY:'spdr-sp-500'
}};

function tvSlug(ticker) {{
  const sym = String(ticker || '').toUpperCase().trim();
  return TV_SLUGS[sym] || sym.toLowerCase().replace(/\\./g, '-');
}}

function tvLogoUrl(ticker, logoUrl) {{
  if (logoUrl) return logoUrl;
  return 'https://s3-symbol-logo.tradingview.com/' + tvSlug(ticker) + '--big.svg';
}}

function tickerInitials(ticker) {{
  const sym = String(ticker || '').toUpperCase().trim();
  if (sym.length <= 2) return sym;
  const letters = sym.replace(/[^A-Z]/g, '').slice(0, 2);
  return letters || sym.slice(0, 2);
}}

function initialsAvatar(ticker, size) {{
  const colors = ['#089981','#2962FF','#F23645','#FF9800','#9C27B0','#00BCD4','#795548'];
  const sym = String(ticker || '').toUpperCase();
  const color = colors[(sym.split('').reduce((a,c)=>a+c.charCodeAt(0),0)*37) % colors.length];
  const initials = tickerInitials(ticker);
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${{size}}" height="${{size}}"><circle cx="${{size/2}}" cy="${{size/2}}" r="${{size/2}}" fill="${{color}}"/><text x="50%" y="50%" text-anchor="middle" dominant-baseline="central" fill="#fff" font-family="system-ui,sans-serif" font-size="${{Math.max(10,size/3)}}" font-weight="600">${{initials}}</text></svg>`;
  return 'data:image/svg+xml,' + encodeURIComponent(svg);
}}

function tickerLogoImg(ticker, size, logoUrl) {{
  const sym = esc(String(ticker || '').toUpperCase());
  const url = esc(tvLogoUrl(ticker, logoUrl));
  const fb = initialsAvatar(ticker, size);
  return `<img class="ticker-logo" src="${{url}}" alt="${{sym}}" width="${{size}}" height="${{size}}" loading="lazy" onerror="this.onerror=null;this.src='${{fb}}';">`;
}}

function tickerSymbolCell(ticker, companyName, logoUrl, sector) {{
  const sym = esc(String(ticker || '').toUpperCase());
  const name = String(companyName || '').trim();
  const showName = name && name.toUpperCase() !== sym;
  const nameHtml = showName ? `<span class="ticker-company-name">${{esc(name)}}</span>` : '';
  const sec = String(sector || '').trim();
  const sectorHtml = sec && sec.toLowerCase() !== 'unknown' ? `<span class="ticker-sector-tag">${{esc(sec)}}</span>` : '';
  return `<div class="ticker-symbol-cell">${{tickerLogoImg(ticker, 32, logoUrl)}}<div class="ticker-symbol-meta"><div class="ticker-symbol-line"><a class="ticker-symbol-link" href="/research/ticker/${{sym}}">${{sym}}</a>${{nameHtml}}</div>${{sectorHtml}}</div></div>`;
}}

function thesisRating(grade) {{
  const g = String(grade || '');
  if (g.includes('High')) return `<span class="tv-rating tv-rating-strong">Strong research</span>`;
  if (g.includes('Mixed')) return `<span class="tv-rating tv-rating-watch">Watchlist</span>`;
  if (g.includes('Weak')) return `<span class="tv-rating tv-rating-weak">Weak evidence</span>`;
  return `<span class="tv-rating tv-rating-neutral">${{esc(g || '—')}}</span>`;
}}

function formatPrice(price) {{
  if (price === null || price === undefined || price === '') return '—';
  const n = Number(price);
  if (Number.isNaN(n)) return esc(price);
  return '$' + n.toFixed(2);
}}

function formatChangePct(chg) {{
  if (chg === null || chg === undefined || chg === '') return '<span class="ticker-change-cell tv-flat">—</span>';
  const n = Number(chg);
  if (Number.isNaN(n)) return '<span class="ticker-change-cell tv-flat">—</span>';
  const cls = n > 0.001 ? 'tv-up' : n < -0.001 ? 'tv-down' : 'tv-flat';
  const sign = n > 0 ? '+' : '';
  return `<span class="ticker-change-cell ${{cls}}">${{sign}}${{n.toFixed(2)}}%</span>`;
}}

function sparklineSvg(closes, chg) {{
  const w = 88, h = 28;
  if (!closes || closes.length < 2) {{
    return `<svg class="sparkline sparkline-empty" width="${{w}}" height="${{h}}" viewBox="0 0 ${{w}} ${{h}}"><line x1="4" y1="${{h/2}}" x2="${{w-4}}" y2="${{h/2}}" stroke="#e0e3eb"/></svg>`;
  }}
  const lo = Math.min(...closes), hi = Math.max(...closes), span = hi - lo || 1;
  const norm = closes.map(c => (c - lo) / span);
  let color = '#787b86';
  const n = Number(chg);
  if (!Number.isNaN(n)) color = n > 0.001 ? '#089981' : n < -0.001 ? '#f23645' : '#787b86';
  else color = closes[closes.length-1] >= closes[0] ? '#089981' : '#f23645';
  const pad = 2, iw = w - pad*2, ih = h - pad*2;
  const pts = norm.map((y,i) => `${{(pad + (i/(norm.length-1))*iw).toFixed(1)}},${{(pad + (1-y)*ih).toFixed(1)}}`).join(' ');
  const area = `${{pad}},${{h-pad}} ${{pts}} ${{pad+iw}},${{h-pad}}`;
  return `<svg class="sparkline" width="${{w}}" height="${{h}}" viewBox="0 0 ${{w}} ${{h}}"><polygon points="${{area}}" fill="${{color}}" fill-opacity="0.18"/><polyline points="${{pts}}" fill="none" stroke="${{color}}" stroke-width="1.5"/></svg>`;
}}

function sparklineCell(row) {{
  const closes = row.sparkline_closes || [];
  return `<td class="col-sparkline">${{sparklineSvg(closes, row.daily_change_pct)}}</td>`;
}}

function lookupRowMeta(ticker) {{
  const sym = String(ticker || '').toUpperCase();
  return allRows.find(r => String(r.ticker || '').toUpperCase() === sym) || {{}};
}}

function badge(text, kind) {{
  return `<span class="badge badge-${{kind}}">${{esc(text)}}</span>`;
}}

function pill(text, kind) {{
  return `<span class="pill pill-${{kind}}">${{esc(text)}}</span>`;
}}

function statusKind(grade, gate) {{
  if (gate === 'BLOCKED') return 'block';
  if (!grade) return 'neutral';
  if (grade.includes('High')) return 'ok';
  if (grade.includes('Mixed')) return 'warn';
  return 'neutral';
}}

function metricCard(title, value, sub, status) {{
  const st = status ? ` status-${{status}}` : '';
  return `<div class="metric-card${{st}}"><div class="metric-title">${{esc(title)}}</div><div class="metric-value">${{esc(value)}}</div><div class="metric-sub">${{esc(sub)}}</div></div>`;
}}

function cmdChip(cmd) {{
  const c = esc(cmd);
  return `<span class="cmd-chip" title="${{c}}">${{c.slice(0,48)}}${{c.length>48?'…':''}}</span>`;
}}

function buildConfMap(panel) {{
  const m = {{}};
  ['highest_confluence_candidates','confluence_watchlist','confluence_blocked','setup_quality_leaders'].forEach(k => {{
    (panel[k] || []).forEach(r => {{ m[r.ticker] = r.confluence_score ?? r.setup_quality_label ?? '—'; }});
  }});
  return m;
}}

function renderHeader(payload) {{
  const live = payload.live_data_status || {{}};
  const sh = payload.source_health_snapshot || {{}};
  document.getElementById('headerBadges').innerHTML = [
    badge('Research-only', 'research'),
    badge(live.source_health === 'OK' ? 'Sources OK' : 'Sources: check', live.source_health === 'OK' ? 'ok' : 'warn'),
  ].join('');
  document.getElementById('meta').textContent =
    (payload.record_count || 0) + ' tickers · ' + (payload.source_path || 'board').split('/').pop();
}}

function moverChangeBadge(chg, freshness) {{
  if (freshness === 'missing' || chg === null || chg === undefined) {{
    return `<span class="mover-change missing">—</span>`;
  }}
  const n = Number(chg);
  const cls = n > 0.02 ? 'up' : n < -0.02 ? 'down' : 'flat';
  const sign = n > 0 ? '+' : '';
  return `<span class="mover-change ${{cls}}">${{sign}}${{n.toFixed(2)}}%</span>`;
}}

function renderMajorIndices(movers) {{
  const el = document.getElementById('majorIndicesList');
  if (!el) return;
  const list = (movers || []).slice(0, 6);
  if (!list.length) {{
    el.innerHTML = '<div class="muted" style="padding:12px 0">Run market-movers</div>';
    return;
  }}
  el.innerHTML = list.map(m => {{
    const sym = String(m.symbol || '');
    const chg = m.change_pct;
    const chgHtml = moverChangeBadge(chg, m.freshness);
    return `<div class="index-row">${{tickerLogoImg(sym, 32, null)}}<div class="index-row-meta"><div class="index-row-name">${{esc(m.name || sym)}}</div><div class="index-row-symbol">${{esc(sym)}}</div></div><div class="index-row-price"><span class="price">${{esc(m.price_display || (m.price != null ? m.price : '—'))}}</span>${{chgHtml}}</div></div>`;
  }}).join('');
}}

function renderMarketMovers(payload) {{
  const mm = payload.market_movers || {{}};
  const movers = mm.movers || [];
  const strip = document.getElementById('marketMoversStrip');
  const bar = document.getElementById('marketContextBar');
  if (!movers.length) {{
    strip.innerHTML = '<div class="mover-card is-missing"><div class="mover-name">Unavailable</div><p class="muted" style="margin:0;font-size:12px">Run python main.py market-movers</p></div>';
    bar.innerHTML = '<span class="muted">Macro quotes not loaded.</span> <a href="#" onclick="openSupervisorPanel();return false;">Supervisor →</a>';
    renderMajorIndices([]);
    return;
  }}
  strip.innerHTML = movers.slice(0, 4).map(m => {{
    const miss = m.freshness === 'missing';
    const sym = String(m.symbol || '');
    return `<div class="mover-card${{miss ? ' is-missing' : ''}}" title="${{esc(m.name)}} · ${{esc(m.source||'yahoo')}}">
      ${{tickerLogoImg(sym, 28, null).replace('class="ticker-logo"', 'class="ticker-logo mover-logo"')}}
      <div class="mover-name">${{esc(m.name)}}</div>
      <div class="mover-symbol">${{esc(sym)}}</div>
      <div class="mover-price">${{esc(m.price_display || (m.price != null ? m.price : '—'))}}</div>
      ${{moverChangeBadge(m.change_pct, m.freshness)}}
    </div>`;
  }}).join('');
  renderMajorIndices(movers);
  const summary = (mm.context && mm.context.summary) || mm.summary || 'Benchmark context for research framing only.';
  const fresh = mm.freshness || '—';
  bar.innerHTML = `<span title="Rules-only macro read — not a trade signal">${{esc(summary)}}</span>
    <span class="badge badge-neutral">${{esc(fresh)}}</span>
    <a href="#" onclick="openSupervisorPanel();return false;" title="Supervisor health &amp; macro context">Supervisor →</a>`;
}}

function renderGateSummary(payload) {{
  const gs = payload.gate_summary || {{}};
  const c = gs.counts || {{}};
  const blockers = (gs.top_blockers || []).map(b => `<li><strong>${{esc(b.blocker)}}</strong> (${{b.count}})</li>`).join('') || '<li class="muted">Run gate-explain for details</li>';
  const cmd = gs.gate_explain_command || 'python main.py gate-explain --watchlist core';
  document.getElementById('gateSummaryPanel').innerHTML = `
    <h2>Why no candidates?</h2>
    <p class="muted">${{esc(gs.bottleneck_verdict || 'Gate transparency — research-only classification.')}}</p>
    <div class="metric-strip" style="margin:12px 0">
      ${{metricCard('Research', c.research_candidates||0, 'Candidates', c.research_candidates?'ok':'')}}
      ${{metricCard('Watchlist', c.watchlist_candidates||0, 'Candidates', c.watchlist_candidates?'info':'')}}
      ${{metricCard('Blocked', c.blocked||0, 'Strategy rejection', c.blocked?'block':'ok')}}
      ${{metricCard('Data Missing', c.data_missing||0, 'Not evaluated', c.data_missing?'warn':'ok')}}
    </div>
    <p style="font-size:13px;margin:8px 0 4px"><strong>Top blockers</strong></p>
    <ul style="margin:0;padding-left:18px;font-size:13px">${{blockers}}</ul>
    <div style="margin-top:12px">${{cmdChip(cmd)}}</div>`;
}}

function renderSummaryCards(payload) {{
  const cp = payload.confluence_panel || {{}};
  const op = payload.options_research_panel || {{}};
  const blocked = payload.blocked_candidates || (payload.top_blockers || {{}}).blocked_candidates || [];
  const watch = (payload.candidate_partitions || {{}}).watchlist || [];
  const cov = payload.data_coverage_snapshot || {{}};
  const topConf = (cp.highest_confluence_candidates || [])[0];
  const topWatch = watch[0];
  const topBlock = blocked[0];
  const topOpt = (op.options_research_candidates || [])[0];
  const cards = [
    metricCard('Highest Confluence', topConf ? topConf.ticker : '—', topConf ? String(topConf.confluence_score||'') : 'Run confluence-scan', topConf ? 'info' : ''),
    metricCard('Watchlist', topWatch ? topWatch.ticker : String(watch.length||0), watch.length ? watch.length + ' candidates' : 'No watchlist', watch.length ? 'ok' : ''),
    metricCard('Blocked', topBlock ? topBlock.ticker : String(blocked.length||0), blocked.length ? 'Review blockers' : 'None flagged', blocked.length ? 'block' : 'ok'),
    metricCard('Options Research', topOpt ? topOpt.ticker : '—', topOpt ? (topOpt.strategy_label||'Research') : 'Run options scan', topOpt ? 'info' : ''),
    metricCard('Data Warnings', String(cov.bad_data||0), 'BAD_DATA · Failed ' + (cov.failed||0), (cov.bad_data||cov.failed) ? 'warn' : 'ok'),
    metricCard('AI Mode', 'Rules-only', 'LLM disabled — source-grounded fallback', 'info'),
  ];
  document.getElementById('summaryCards').innerHTML = cards.join('');
}}

function renderEdgeWorkflow(edge) {{
  if (!edge) return;
  const cards = edge.cards || {{}};
  const disclaimer = edge.disclaimer || '';
  document.getElementById('edgeDisclaimer').textContent = disclaimer;
  const cardDefs = [
    ['worth_reviewing_today', 'Worth Reviewing Today', 'ok'],
    ['waiting_for_confirmation', 'Waiting for Confirmation', 'warn'],
    ['volatility_sandbox', 'Volatility Sandbox', 'block'],
    ['blocked_missing_data', 'Blocked / Missing Data', 'neutral'],
  ];
  document.getElementById('edgeWorkflowCards').innerHTML = cardDefs.map(([k, title, st]) => {{
    const items = cards[k] || [];
    const top = items[0];
    const sub = top ? `${{esc(top.ticker)}} · conf ${{esc(top.confidence_score||top.confidence||'—')}}` : `${{items.length}} tickers`;
    return metricCard(title, String(items.length), sub, items.length ? st : '');
  }}).join('') + metricCard('Backtest Confidence', String((cards.backtest_confidence||{{}}).backtest_evidence_available||0), 'available · weak ' + String((cards.backtest_confidence||{{}}).backtest_evidence_weak||0), 'info')
    + metricCard('Journal Confidence', String((cards.journal_confidence||[]).length||0), 'validation samples logged', 'info');
  const queue = edge.review_queue || [];
  const body = document.getElementById('edgeQueueRows');
  if (!queue.length) {{
    body.innerHTML = '<tr><td colspan="8" class="empty-table">No edge queue — run python main.py edge-dashboard</td></tr>';
    return;
  }}
  body.innerHTML = queue.slice(0, 20).map(r => {{
    const meta = lookupRowMeta(r.ticker);
    const ti = r.trading_intelligence || {{}};
    const tiMain = ti.final_grade ? `${{esc(ti.final_grade)}} / ${{esc(ti.final_score ?? '—')}}` : '—';
    const tiSub = ti.final_grade
      ? `T${{esc(ti.trend_score ?? '—')}} RS${{esc(ti.relative_strength_score ?? '—')}} V${{esc(ti.volume_score ?? '—')}} R${{esc(ti.risk_score ?? '—')}}`
      : '';
    return `<tr>
    <td>${{tickerSymbolCell(r.ticker, meta.company_name || r.company_name, meta.logo_url || r.logo_url, meta.sector || r.sector)}}</td>
    <td>${{esc(r.universe||'—')}}</td>
    <td>${{pill(r.status||'—','neutral')}}</td>
    <td>${{esc(r.confidence ?? '—')}}</td>
    <td>${{esc(r.setup||'—')}}</td>
    <td><div>${{tiMain}}</div>${{tiSub ? `<div class="muted" style="font-size:11px">${{tiSub}}</div>` : ''}}</td>
    <td class="muted">${{esc(String(r.blocker||'—').slice(0,40))}}</td>
    <td>${{cmdChip(String(r.next_action||''))}}</td>
  </tr>`;
  }}).join('');
}}

async function loadEdgeWorkflow() {{
  try {{
    const res = await fetch('/api/research/edge-workflow');
    renderEdgeWorkflow(await res.json());
  }} catch (e) {{
    document.getElementById('edgeQueueRows').innerHTML = '<tr><td colspan="8" class="empty-table">Edge workflow unavailable — run edge-dashboard</td></tr>';
  }}
}}

function renderFreshnessCards(payload) {{
  const wf = payload.workspace_freshness || {{}};
  const totals = wf.desk_status_totals || {{}};
  const tickerOverall = wf.ticker_overall_counts || {{}};
  const el = document.getElementById('freshnessCards');
  if (!wf.ticker_count) {{
    el.innerHTML = metricCard('Freshness', '—', 'Run populate-workspace', 'warn') +
      '<div class="freshness-cmd">' + cmdChip(wf.suggested_command || 'python main.py populate-workspace --watchlist --safe --fast') + '</div>';
    return;
  }}
  const cards = [
    metricCard('Fresh desks', String(totals.FRESH || 0), 'Across ' + (wf.ticker_count || 0) + ' tickers', 'ok'),
    metricCard('Stale', String(totals.STALE || 0), 'Needs refresh', (totals.STALE||0) ? 'warn' : 'ok'),
    metricCard('Missing', String(totals.MISSING || 0), 'No local artifact', (totals.MISSING||0) ? 'block' : 'ok'),
    metricCard('Rate limited', String(totals.RATE_LIMITED || 0), 'Retry later', (totals.RATE_LIMITED||0) ? 'warn' : ''),
    metricCard('Fresh tickers', String(tickerOverall.FRESH || 0), 'Fully current workspaces', (tickerOverall.FRESH||0) ? 'ok' : ''),
    metricCard('Partial', String(tickerOverall.PARTIAL || 0), 'Some desks stale', (tickerOverall.PARTIAL||0) ? 'warn' : ''),
  ];
  el.innerHTML = cards.join('') + '<div class="freshness-cmd">' + cmdChip(wf.suggested_command || 'python main.py freshness --watchlist') + '</div>';
}}

function renderLiveReadiness(lr) {{
  if (!lr) return;
  const cards = lr.cards || {{}};
  const cardDefs = [
    ['canonical_receipt', 'Canonical Receipt'],
    ['historical_research', 'Historical Research'],
    ['prospective_shadow', 'Prospective Shadow'],
    ['human_operated_paper', 'Human Paper Research'],
  ];
  let html = cardDefs.map(([k, title]) => {{
    const c = cards[k] || {{}};
    const sub = c.total ? `${{c.passed}} pass · ${{c.failed}} fail` : '—';
    const st = c.failed ? 'warn' : (c.passed ? 'ok' : '');
    return metricCard(title, String(c.passed ?? 0), sub, st);
  }}).join('');
  const auth = cards.external_human_authorization || {{}};
  html += metricCard('External Human Authorization', '0', `software cannot grant authority`, 'warn');
  document.getElementById('liveReadinessCards').innerHTML = html;
}}

async function loadLiveReadiness() {{
  try {{
    const res = await fetch('/api/research/live-readiness');
    renderLiveReadiness(await res.json());
  }} catch (e) {{
    document.getElementById('liveReadinessCards').innerHTML = metricCard('Canonical Reliability', '—', 'Run reliability-audit CLI', 'warn');
  }}
}}

function renderActionPanel(payload) {{
  const ab = payload.actionable_blockers || [];
  const refresh = payload.suggested_refresh_command || 'python main.py full-cycle-run --tickers PLTR AMD --safe --fast';
  const blockers = ab.slice(0,4).map(b => `<li><strong>${{esc(b.title)}}</strong> — ${{esc(b.cause)}}</li>`).join('') || '<li class="muted">No urgent blockers</li>';
  document.getElementById('actionPanel').innerHTML = `
    <h2>What to do now</h2>
    <p class="muted">Inspect highest-signal names first. Refresh stale artifacts before promoting research quality.</p>
    <ul style="margin:0;padding-left:18px;font-size:13px">${{blockers}}</ul>
    <p style="margin-top:14px;font-size:12px;color:var(--text-muted)">Refresh command</p>
    <div style="margin-top:6px">${{cmdChip(refresh)}}</div>`;
}}

function renderSupervisor(payload) {{
  const sup = payload.supervisor_panel || {{}};
  const st = sup.state || {{}};
  const plan = sup.action_plan || {{}};
  const dash = st.dashboard_readiness || {{}};
  const doNow = (plan.do_now || []).slice(0,3).map(i => `<li>${{esc(i.action)}}</li>`).join('') || '<li class="muted">Run supervisor-daily --safe</li>';
  document.getElementById('supervisorPanel').innerHTML = `
    <h2>Supervisor</h2>
    <div class="chip-row">${{badge('Ship: ' + (dash.label||'—'), dash.label==='PR Ready'?'ok':'warn')}} ${{badge('Usable: ' + (st.system_usable_today?'yes':'no'), st.system_usable_today?'ok':'block')}}</div>
    <p class="muted" style="margin:10px 0">Phase: ${{esc(st.current_phase||'—')}}</p>
    <ul style="margin:0;padding-left:18px;font-size:13px">${{doNow}}</ul>
    <p style="margin-top:12px"><a href="#" onclick="openSupervisorPanel();return false;">Open supervisor board →</a></p>`;
}}

function renderIntelPanels(payload) {{
  const mc = payload.market_context || {{}};
  document.getElementById('intelPanels').innerHTML = `<div class="card"><h2>Market context</h2>
    <div class="grid-2" style="gap:8px;font-size:13px">
      <div>SPY <strong>${{esc(mc.spy_trend||'—')}}</strong></div>
      <div>QQQ <strong>${{esc(mc.qqq_trend||'—')}}</strong></div>
      <div>VIX ${{esc(mc.vix_regime||'—')}}</div>
      <div>SMH ${{esc(mc.semiconductor_etf_trend||'—')}}</div>
    </div>
    <p class="muted" style="margin-top:10px">Macro context — does not override ticker evidence gates.</p></div>`;
}}

function filteredRows() {{
  const q = document.getElementById('search').value.trim().toLowerCase();
  return allRows.filter(r => {{
    if (tableFilter === 'manual' && !r.manual_review_required) return false;
    if (tableFilter === 'blocked' && r.daily_risk_gate !== 'BLOCKED') return false;
    if (gradeFilter && r.thesis_grade !== gradeFilter) return false;
    if (!q) return true;
    return [r.ticker, r.company_name, r.sector, r.thesis_summary].join(' ').toLowerCase().includes(q);
  }});
}}

function renderTable() {{
  const rows = filteredRows();
  const body = document.getElementById('rows');
  if (!rows.length) {{
    body.innerHTML = '<tr><td colspan="13" class="empty-table">No rows — run full-cycle-run or ticker-refresh first.</td></tr>';
    return;
  }}
  body.innerHTML = rows.map(r => {{
    const blocker = (r.risk_plan_blockers && r.risk_plan_blockers[0]) || (r.evidence_issues && r.evidence_issues[0]) || r.watch_reason || '—';
    const sector = r.sector && String(r.sector).toLowerCase() !== 'unknown' ? r.sector : '—';
    if (screenerView === 'risk') {{
      return `<tr>
        <td>${{tickerSymbolCell(r.ticker, r.company_name, r.logo_url, r.sector)}}</td>
        <td class="col-num ticker-price-cell">${{formatPrice(r.current_price)}}</td>
        <td class="col-num">${{formatChangePct(r.daily_change_pct)}}</td>
        ${{sparklineCell(r)}}
        <td>${{thesisRating(r.thesis_grade)}}</td>
        <td class="col-num">—</td><td>—</td><td class="col-num">—</td>
        <td>${{esc(r.risk_plan_type||'—')}} · R/R ${{esc(r.estimated_rr ?? '—')}}</td>
        <td>—</td><td>—</td><td>${{esc(sector)}}</td>
        <td class="muted" style="max-width:160px">${{esc(String(blocker).slice(0,50))}}</td>
      </tr>`;
    }}
    if (screenerView === 'options') {{
      return `<tr>
        <td>${{tickerSymbolCell(r.ticker, r.company_name, r.logo_url, r.sector)}}</td>
        <td class="col-num ticker-price-cell">${{formatPrice(r.current_price)}}</td>
        <td class="col-num">${{formatChangePct(r.daily_change_pct)}}</td>
        ${{sparklineCell(r)}}
        <td>${{thesisRating(r.thesis_grade)}}</td>
        <td class="col-num">${{esc(confMap[r.ticker] || '—')}}</td>
        <td>—</td><td class="col-num">—</td><td>—</td>
        <td>${{esc(r.options_label||'—')}}</td><td>—</td><td>${{esc(sector)}}</td>
        <td class="muted">${{esc(String(blocker).slice(0,50))}}</td>
      </tr>`;
    }}
    if (screenerView === 'earnings') {{
      return `<tr>
        <td>${{tickerSymbolCell(r.ticker, r.company_name, r.logo_url, r.sector)}}</td>
        <td class="col-num ticker-price-cell">${{formatPrice(r.current_price)}}</td>
        <td class="col-num">${{formatChangePct(r.daily_change_pct)}}</td>
        ${{sparklineCell(r)}}
        <td>${{thesisRating(r.thesis_grade)}}</td>
        <td class="col-num">—</td><td>—</td><td class="col-num">—</td><td>—</td><td>—</td>
        <td>${{esc(r.next_earnings_date||'—')}}</td><td>${{esc(sector)}}</td>
        <td class="muted">${{esc(String(blocker).slice(0,50))}}</td>
      </tr>`;
    }}
    return `<tr>
      <td>${{tickerSymbolCell(r.ticker, r.company_name, r.logo_url, r.sector)}}</td>
      <td class="col-num ticker-price-cell">${{formatPrice(r.current_price)}}</td>
      <td class="col-num">${{formatChangePct(r.daily_change_pct)}}</td>
      ${{sparklineCell(r)}}
      <td>${{thesisRating(r.thesis_grade)}}</td>
      <td class="col-num">${{esc(confMap[r.ticker] || '—')}}</td>
      <td>${{esc(r.backtest_edge_label || r.discount_label || '—')}}</td>
      <td class="col-num">${{esc(r.thesis_score)}}</td>
      <td>${{esc(r.risk_plan_type||'—')}} · R/R ${{esc(r.estimated_rr ?? '—')}}</td>
      <td>${{esc(r.options_label||'—')}}</td>
      <td>${{esc(r.next_earnings_date||'—')}}</td>
      <td>${{esc(sector)}}</td>
      <td class="muted" style="max-width:160px">${{esc(String(blocker).slice(0,50))}}</td>
    </tr>`;
  }}).join('');
}}

async function loadBoard() {{
  const res = await fetch('/api/research/board');
  boardPayload = await res.json();
  allRows = boardPayload.rows || [];
  confMap = buildConfMap(boardPayload.confluence_panel || {{}});
  renderHeader(boardPayload);
  renderMarketMovers(boardPayload);
  renderGateSummary(boardPayload);
  renderSummaryCards(boardPayload);
  renderFreshnessCards(boardPayload);
  loadEdgeWorkflow();
  loadLiveReadiness();
  renderActionPanel(boardPayload);
  renderSupervisor(boardPayload);
  renderIntelPanels(boardPayload);
  renderTable();
}}

document.getElementById('refreshBtn').addEventListener('click', loadBoard);
document.getElementById('search').addEventListener('input', renderTable);
document.querySelectorAll('#gradeFilterBar .tv-filter-pill').forEach(btn => {{
  btn.addEventListener('click', () => {{
    document.querySelectorAll('#gradeFilterBar .tv-filter-pill').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    gradeFilter = btn.dataset.grade || '';
    renderTable();
  }});
}});
document.querySelectorAll('#screenerViewTabs button').forEach(btn => {{
  btn.addEventListener('click', () => {{
    document.querySelectorAll('#screenerViewTabs button').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    screenerView = btn.dataset.view || 'overview';
    renderTable();
  }});
}});
document.getElementById('manualReviewBtn').addEventListener('click', () => {{ tableFilter = tableFilter==='manual'?'all':'manual'; renderTable(); }});
document.getElementById('blockedOnlyBtn').addEventListener('click', () => {{ tableFilter = tableFilter==='blocked'?'all':'blocked'; renderTable(); }});
loadBoard();
setInterval(loadBoard, 300000);
</script>"""


def render_research_dashboard_page() -> str:
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>ARCA Research Terminal</title>
  <link rel="stylesheet" href="{thesisiq_css_href()}">
  <style>{THEME_CSS}</style>
</head>
<body>
<div class="wrap">
  {app_nav("research")}
{render_markets_panel_body(spa=False)}
</div>
{render_markets_panel_scripts(spa=False)}
</body>
</html>"""
