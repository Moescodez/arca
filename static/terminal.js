'use strict';
(() => {
  const VIEWS = ['home', 'research', 'strategies', 'library', 'settings'];
  const TITLES = {home: 'Home', research: 'Research', strategies: 'Strategies', library: 'Library', settings: 'Settings'};
  const byId = (id) => document.getElementById(id);
  const esc = (value) => String(value).replace(/[&<>"']/g, (c) => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));

  function route() {
    const [raw, strategy] = decodeURIComponent(location.hash.slice(1)).split('/');
    // Old analytics links now land on the charts inside Strategies.
    const requested = raw === 'analytics' ? 'strategies' : raw;
    const view = VIEWS.includes(requested) ? requested : 'home';
    document.querySelectorAll('[data-view]').forEach((node) => { node.hidden = node.dataset.view !== view; });
    document.querySelectorAll('[data-nav]').forEach((link) => {
      if (link.dataset.nav === view) link.setAttribute('aria-current', 'page');
      else link.removeAttribute('aria-current');
      link.classList.toggle('on', link.dataset.nav === view);
    });
    document.title = `${TITLES[view]} · Arca`;
    const evidence = window.ThesisEvidence;
    if (evidence) {
      if (strategy) evidence.select(strategy);
      else evidence.redraw();
    }
    if (view === 'home') drawCandidate();
    if (raw === 'analytics') byId('analytics').scrollIntoView({block: 'start'});
  }

  // The supervised native run stays hidden unless turned on and available.
  let nativeAvailable = false;
  function syncNative() {
    const on = byId('exp-native').checked;
    const option = byId('local-mode').querySelector('[value="native_development"]');
    option.hidden = !on;
    option.disabled = !nativeAvailable;
    if ((!on || !nativeAvailable) && byId('local-mode').value === 'native_development') byId('local-mode').value = 'local_replay';
  }
  try { byId('exp-native').checked = localStorage.getItem('arca-show-native') === '1'; } catch (error) { /* per-viewer convenience only */ }
  byId('exp-native').addEventListener('change', () => {
    try { localStorage.setItem('arca-show-native', byId('exp-native').checked ? '1' : '0'); } catch (error) { /* per-viewer convenience only */ }
    syncNative();
  });

  // Other ways to run; only one form shows at a time.
  document.addEventListener('click', (event) => {
    const mode = event.target.closest('[data-mode]');
    if (!mode) return;
    document.querySelectorAll('[data-mode]').forEach((button) => button.setAttribute('aria-pressed', String(button === mode)));
    document.querySelectorAll('[data-panel]').forEach((panel) => { panel.hidden = panel.dataset.panel !== mode.dataset.mode; });
  });

  // A report opened from Library or Strategies renders in Research.
  new MutationObserver(() => {
    if (byId('result-label').textContent && location.hash !== '#research') {
      location.hash = '#research';
      setTimeout(() => byId('result').scrollIntoView({block: 'start'}), 50);
    }
  }).observe(byId('result-label'), {childList: true});

  let candidate = null;
  function drawCandidate() {
    if (!candidate || !window.ThesisEvidence || byId('home-candidate').offsetParent === null) return;
    const lines = ['base', 'stress'].map((tier) => ({
      name: tier === 'base' ? 'Base' : 'Stress', color: tier === 'base' ? '#b8892b' : '#3e8fd8', dash: tier === 'base' ? '' : '6 4',
      points: candidate.tiers[tier].curve.map((point) => ({session: point.session, value: point.equity})),
    }));
    window.ThesisEvidence.lineChart(byId('home-candidate'), lines, {height: 220, label: `Equity curve for ${candidate.summary.id}`});
  }

  async function loadCandidate(library) {
    const leader = library.strategies.find((strategy) => strategy.qualified);
    if (!leader) {
      byId('home-candidate-note').textContent = 'No configuration currently passes the research gate.';
      return;
    }
    byId('home-candidate-title').textContent = `Leading candidate: ${leader.id}`;
    byId('home-candidate-note').textContent = `${leader.setup}, ${leader.trades} trades. Simulated development result, candidate for independent testing only. Its adjusted p-value is ${leader.holm_p.toFixed(2)}.`;
    const response = await fetch(`/api/futures-research/evidence/${encodeURIComponent(leader.id)}`);
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    candidate = await response.json();
    drawCandidate();
  }

  const MARK = {ok: '●', warn: '▲', stop: '■'};
  function readiness(items) {
    byId('home-readiness').innerHTML = items.map((item) => `<li class="${item.level}"><span class="mark" aria-hidden="true">${MARK[item.level]}</span><b>${esc(item.name)}: ${esc(item.state)}</b><small>${esc(item.detail)}</small></li>`).join('');
  }

  async function json(url) {
    const response = await fetch(url);
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    return response.json();
  }

  async function loadStatus() {
    const [status, native, ai] = await Promise.allSettled([json('/api/terminal/status'), json('/api/futures-research/native-capability'), json('/api/futures-research/local-ai')]);
    nativeAvailable = native.status === 'fulfilled' && Boolean(native.value.available);
    syncNative();
    const items = [];
    items.push(ai.status === 'fulfilled' && ai.value.state === 'local_ready'
      ? {name: 'Local AI', state: 'Ready', level: 'ok', detail: `${ai.value.model}, on this Mac, $0 API spend`}
      : {name: 'Local AI', state: 'Unavailable', level: 'stop', detail: 'AI research will not start. Backtests still run.'});
    items.push(native.status === 'fulfilled' && native.value.available
      ? {name: 'TradingView', state: 'Ready', level: 'warn', detail: 'Development only. The look-ahead warning blocks promotion.'}
      : {name: 'TradingView', state: 'Blocked', level: 'stop', detail: native.status === 'fulfilled' ? native.value.reason : 'Status unavailable'});
    if (status.status === 'fulfilled') {
      const {forward, backup, datasets} = status.value;
      items.push(forward.problems
        ? {name: 'Forward data', state: 'Last run had errors', level: 'warn', detail: `${forward.observations} observations through ${forward.target_session}. ${forward.problems} sessions pending retry.`}
        : {name: 'Forward data', state: 'Collecting', level: 'ok', detail: `${forward.observations} observations through ${forward.target_session}.`});
      items.push(backup.status !== 'VERIFIED'
        ? {name: 'Evidence backup', state: 'Missing', level: 'stop', detail: 'No verified backup found.'}
        : backup.covers_evidence
          ? {name: 'Evidence backup', state: 'Verified', level: 'ok', detail: `${backup.generation}, ${backup.files.toLocaleString('en-US')} files.`}
          : {name: 'Evidence backup', state: 'Partial', level: 'warn', detail: `${backup.generation} predates full evidence coverage. Run the backup again.`});
      byId('library-datasets').innerHTML = `<table><thead><tr><th>Markets</th><th>Window</th><th>Status</th><th>Use</th></tr></thead><tbody>${datasets.map((d) => `<tr><td>${esc(d.markets)}</td><td>${esc(d.window)}</td><td>${esc(d.status)}</td><td class="name">${esc(d.use)}</td></tr>`).join('')}</tbody></table>`;
      byId('library-backup').innerHTML = backup.status === 'VERIFIED'
        ? `<dl><dt>Latest</dt><dd>${esc(backup.generation)}</dd><dt>Status</dt><dd>Verified at creation, ${backup.files.toLocaleString('en-US')} files</dd><dt>Scope</dt><dd>${backup.covers_evidence ? 'Source and research evidence' : 'Source and part of the evidence'}</dd><dt>Off-machine</dt><dd>${backup.cloud_copy ? 'iCloud folder copy; upload not confirmed' : 'None'}</dd></dl>`
        : '<p class="notice">No verified backup found.</p>';
      byId('library-forward').innerHTML = `<dl><dt>Ledger</dt><dd>${forward.observations} observations through ${esc(forward.target_session)}</dd><dt>M2K shadow</dt><dd>${forward.shadow_trades} simulated trades, too few to interpret</dd><dt>Last run</dt><dd>${forward.problems ? `${forward.problems} sessions pending retry` : 'Clean'}</dd><dt>Holdout</dt><dd>${esc(forward.holdout === 'SEALED_UNTOUCHED' ? 'Sealed, untouched' : forward.holdout)}</dd><dt>Broker</dt><dd>${forward.broker_enabled ? 'Enabled' : 'Disabled'}</dd></dl>`;
    } else {
      items.push({name: 'Forward data and backup', state: 'Unavailable', level: 'stop', detail: 'Status could not be read.'});
    }
    readiness(items);
  }

  window.addEventListener('hashchange', route);
  document.addEventListener('click', (event) => {
    if (event.target.closest('[data-charts]')) setTimeout(() => byId('analytics').scrollIntoView({block: 'start'}), 0);
  });
  window.addEventListener('thesis-evidence-ready', (event) => {
    route();
    loadCandidate(event.detail).catch((error) => { byId('home-candidate-note').textContent = `Evidence unavailable: ${error.message}. Nothing is shown because saved results could not be verified.`; });
  });
  window.addEventListener('resize', () => { if (byId('home-candidate').offsetParent !== null) drawCandidate(); });
  route();
  loadStatus();
  setInterval(() => { if (!document.hidden) loadStatus(); }, 60000);
})();
