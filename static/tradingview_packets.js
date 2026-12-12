'use strict';
// Prepare → Test in TradingView → Record → Analyze. The owner runs the native test; Arca only records what they type.
(() => {
  const host = document.getElementById('tv-packet');
  if (!host) return;
  const state = {id: null, data: null, scenario: 'base', segment: 0};
  const esc = (value) => String(value ?? '').replace(/[&<>"']/g, (c) => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
  const money = (v) => (v === null || v === undefined ? '—' : (v < 0 ? '−$' : '$') + Math.abs(v).toLocaleString('en-US', {minimumFractionDigits: 2, maximumFractionDigits: 2}));
  // In the order the on-chart table shows them, so the owner types top to bottom.
  const FIELDS = [['trades', 'Total trades (Strategy report)'], ['net_profit', 'Net profit $ (Strategy report)', '0.01'], ['entry_fingerprint', 'Entry fingerprint'], ['exit_fingerprint', 'Exit fingerprint'],
    ['targets', 'Targets'], ['stops', 'Stops'], ['flats', 'Flats'], ['ioc_deviations', 'IOC deviations'], ['entry_minute_targets', 'Entry-minute targets missed'],
    ['incomplete_sessions', 'Incomplete sessions'], ['slippage_seen', 'Slippage seen (ticks)']];

  async function json(url, options) {
    const response = await fetch(url, options);
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`);
    return body;
  }

  function render() {
    const d = state.data;
    const spec = d.spec;
    const ref = d.reference[state.scenario][state.segment];
    const steps = d.procedure[state.scenario][state.segment];
    const rows = d.results.comparison;
    host.innerHTML = `
      <p><strong>${esc(spec.title)}</strong>. ${esc(spec.question)}</p>
      <p class="sub">Registered trial <code>${esc(spec.strategy_id)}</code>: ${d.registered ? 'yes' : '<strong>not yet</strong>'}. Pine <code>${esc(spec.pine)}</code>, ${d.pine_lines} lines, sha256 <code>${esc(d.pine_sha256.slice(0, 12))}…</code>.
        Source checks: ${d.lint.map((c) => `${c.ok ? '✓' : '✗'} ${esc(c.check)}`).join(' · ')}.</p>
      <div class="row spaced"><span class="tag">1 Prepare</span>
        <button type="button" id="tv-copy">Copy Pine source</button>
        <a href="/api/tradingview-packets/${esc(state.id)}/pine" download="arca_mnq_c1_native_v1.pine">Download source</a>
        ${d.registered ? '' : `<button type="button" class="primary" id="tv-register" ${d.lint_passed ? '' : 'disabled'}>Register this native trial</button>`}</div>
      <details><summary>Strategy Properties to set</summary><table class="mini"><tbody>${Object.entries(spec.properties).map(([k, v]) => `<tr><td>${esc(k)}</td><td>${esc(v)}</td></tr>`).join('')}</tbody></table>
        <p class="sub">Rules: ${Object.entries(spec.rules).map(([k, v]) => `<b>${esc(k.replace('_', ' '))}</b>: ${esc(v)}`).join('. ')}.</p></details>
      <div class="row spaced"><span class="tag">2 Test in TradingView</span>
        <div class="segments" role="group" aria-label="Cost scenario">${Object.keys(spec.scenarios).map((s) => `<button type="button" data-tv-scenario="${s}" aria-pressed="${s === state.scenario}">${s === 'base' ? 'Base, 1 tick' : 'Stress, 3 ticks'}</button>`).join('')}</div>
        <div class="segments" role="group" aria-label="Contract">${spec.segments.map((s, i) => `<button type="button" data-tv-segment="${i}" aria-pressed="${i === state.segment}">${esc(s.symbol.split(':')[1])}</button>`).join('')}</div></div>
      <details ${rows.some((r) => r.native) ? '' : 'open'}><summary>Once, before the first run</summary><ol class="steps-list">${d.setup.map((s) => `<li>${esc(s)}</li>`).join('')}</ol></details>
      <p><b>This run:</b></p><ol class="steps-list">${steps.map((s) => `<li>${esc(s)}</li>`).join('')}</ol>
      <p class="sub">Arca's own result, from licensed data: <strong>${ref.trades} trades, ${money(ref.net)}</strong>, entry fingerprint <code>${ref.entry_fingerprint}</code>, exit fingerprint <code>${ref.exit_fingerprint}</code>, ${ref.targets} targets, ${ref.stops} stops, ${ref.flats} flats.</p>
      <details><summary>Arca's ${ref.trades} trades, to find the first difference on TradingView's List of Trades</summary><div class="table-wrap"><table class="mini"><thead><tr><th>#</th><th>Session</th><th>Side</th><th>Entry</th><th class="num">Entry price</th><th>Exit</th><th>Reason</th><th class="num">Qty</th><th class="num">Net</th></tr></thead><tbody>
        ${ref.ledger.map((t, i) => `<tr><td>${i + 1}</td><td>${esc(t.session)}</td><td>${t.side}</td><td>${esc(t.entry)}</td><td class="num">${t.entry_price}</td><td>${esc(t.exit)}</td><td>${esc(t.reason)}</td><td class="num">${t.quantity}</td><td class="num">${money(t.net)}</td></tr>`).join('')}</tbody></table></div></details>
      <div class="row spaced"><span class="tag">3 Record</span>
        <button type="button" class="primary" id="tv-import" ${d.registered ? '' : 'disabled'}>Import latest CSV from Downloads</button>
        <label class="inline">or <input type="file" id="tv-file" accept=".csv" ${d.registered ? '' : 'disabled'}></label></div>
      <p class="sub">In TradingView's List of trades, click the download icon. Arca finds the contract from the file name and the cost scenario from the trades, then checks every trade against its own ledger.</p>
      <details><summary>No CSV? Type the receipt instead</summary>
      <form id="tv-form" class="steps"><fieldset><legend>Record what TradingView shows</legend><div class="fields">
        <label class="wide">Receipt: the Signal text on the top trade's Entry row in List of trades<input name="receipt" placeholder="C1 S|n=28|fe=24112|fx=466858|net=1062.82" required></label>
        <label>Net profit $ (Strategy report)<input name="net_profit" type="number" step="0.01" required></label>
        <label>Trades checked by eye, if any<input name="trades_inspected" placeholder="1-3, 26-28"></label></div>
        <details><summary>Chart-table values (optional; the chart table does not cover Deep Backtesting)</summary><div class="fields">
        ${FIELDS.filter(([name]) => !['trades', 'net_profit'].includes(name)).map(([name, label, step]) => `<label>${esc(label)}<input name="${name}" type="number" step="${step || '1'}"></label>`).join('')}</div></details>
        <label class="check"><input type="checkbox" name="lookahead_banner">TradingView showed a look-ahead or repainting warning</label>
        <label class="check"><input type="checkbox" name="source_unchanged" required>I ran Arca's source unchanged</label>
        <label class="wide">Notes<textarea name="notes" maxlength="500" rows="2"></textarea></label>
        <button class="primary" ${d.registered ? '' : 'disabled'}>Record ${esc(spec.segments[state.segment].symbol.split(':')[1])}, ${state.scenario}</button></fieldset></form></details>
      <p id="tv-message" role="status">${esc(state.message || '')}</p>
      <h3><span class="tag">4 Analyze</span> Native against Arca</h3>
      <div class="table-wrap"><table class="mini"><thead><tr><th>Scenario</th><th>Contract</th><th class="num">Arca trades</th><th class="num">Native trades</th><th class="num">Arca net</th><th class="num">Native net</th><th class="num">Difference</th><th>Finding</th></tr></thead><tbody>
        ${rows.map((r) => `<tr><td>${r.scenario}</td><td>${esc(r.symbol.split(':')[1])}</td><td class="num">${r.arca_trades}</td><td class="num">${r.native ? r.native.trades : '—'}</td><td class="num">${money(r.arca_net)}</td><td class="num">${r.native ? money(r.native.net_profit) : '—'}</td><td class="num">${r.native ? money(r.net_difference) : '—'}</td><td title="${esc(r.detail || '')}">${r.native ? esc(r.status.replace(/_/g, ' ').toLowerCase()) : 'not run'}</td></tr>`).join('')}</tbody></table></div>
      ${rows.filter((r) => r.differences && r.differences.length).map((r) => `<p class="sub">${esc(r.symbol.split(':')[1])} ${r.scenario} differences: ${r.differences.map((x) => `#${x.trade} ${esc(x.kind.replace(/_/g, ' ').toLowerCase())}${x.fields ? ' (' + Object.entries(x.fields).map(([k, v]) => `${esc(k)}: Arca ${esc(v[0])}, native ${esc(v[1])}`).join('; ') + ')' : ''}`).join('. ')}</p>`).join('')}
      <p class="sub">Known differences: ${spec.known_differences.map(esc).join(' ')}</p>
      <p class="sub">${esc(d.provenance)} Arca's own analysis of these trades, from licensed data: <a href="${esc(spec.arca_analysis)}">MNQ-C1 charts</a>.</p>`;
    document.getElementById('tv-copy').addEventListener('click', async (event) => {
      const text = await fetch(`/api/tradingview-packets/${state.id}/pine`).then((r) => r.text());
      try { await navigator.clipboard.writeText(text); event.target.textContent = 'Copied'; } catch { event.target.textContent = 'Copy blocked: use Download'; }
    });
    const register = document.getElementById('tv-register');
    if (register) register.addEventListener('click', async () => {
      try { await json(`/api/tradingview-packets/${state.id}/register`, {method: 'POST'}); await load(state.id); } catch (error) { message(error.message); }
    });
    const imported = (result) => {
      const r = result.imported, c = r.trade_comparison;
      message(`${r.symbol.split(':')[1]} ${r.scenario}: ${c.status.replace(/_/g, ' ').toLowerCase()}. ${c.identical} of ${c.trades_arca} trades identical; native net ${money(c.net_native)}, Arca ${money(c.net_arca)}.`);
    };
    document.getElementById('tv-import').addEventListener('click', async () => {
      try { const result = await json(`/api/tradingview-packets/${state.id}/import-latest`, {method: 'POST'}); await load(state.id); imported(result); } catch (error) { message(error.message); }
    });
    document.getElementById('tv-file').addEventListener('change', async (event) => {
      const file = event.target.files[0];
      if (!file) return;
      try { const result = await json(`/api/tradingview-packets/${state.id}/import`, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({filename: file.name, text: await file.text()})}); await load(state.id); imported(result); } catch (error) { message(error.message); }
    });
    document.getElementById('tv-form').addEventListener('submit', async (event) => {
      event.preventDefault();
      const form = new FormData(event.target);
      const payload = {scenario: state.scenario, segment: state.segment};
      FIELDS.forEach(([name]) => { const v = form.get(name); payload[name] = v === null || v === '' ? null : Number(v); });
      payload.receipt = form.get('receipt');
      payload.trades_inspected = form.get('trades_inspected');
      ['lookahead_banner', 'source_unchanged'].forEach((name) => { payload[name] = form.get(name) === 'on'; });
      payload.notes = form.get('notes');
      try { await json(`/api/tradingview-packets/${state.id}/results`, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload)}); await load(state.id); message('Recorded as owner-entered and unverified.'); } catch (error) { message(error.message); }
    });
  }

  function message(text) {
    state.message = text;
    const node = document.getElementById('tv-message');
    if (node) node.textContent = text;
  }

  async function load(id) {
    state.id = id;
    state.data = await json(`/api/tradingview-packets/${id}`);
    render();
  }

  host.addEventListener('click', (event) => {
    const scenario = event.target.closest('[data-tv-scenario]');
    const segment = event.target.closest('[data-tv-segment]');
    if (scenario) { state.scenario = scenario.dataset.tvScenario; render(); }
    if (segment) { state.segment = Number(segment.dataset.tvSegment); render(); }
  });

  (async () => {
    try {
      const list = await json('/api/tradingview-packets');
      if (!list.packets.length) { host.innerHTML = '<p class="sub">No packets yet.</p>'; return; }
      await load(list.packets[0].id);
    } catch (error) {
      host.innerHTML = `<div class="error"><strong>Packets unavailable.</strong> ${esc(error.message)}</div>`;
    }
  })();
})();
