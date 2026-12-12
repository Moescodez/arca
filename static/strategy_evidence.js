'use strict';
(() => {
  const SVG = 'http://www.w3.org/2000/svg';
  const COLORS = {base: '#b8892b', stress: '#3e8fd8', grid: '#23272c', axis: '#3a3f46', gain: '#3fa66b', loss: '#d2564f', ink: '#ece7dd'};
  const TIER_LABEL = {base: 'Base (1 tick)', stress: 'Stress (3 ticks)'};
  const GATE_LABEL = {sample: 'too few trades', positive_base: 'not positive at base cost', base_pf: 'profit factor below 1.15', positive_stress: 'not positive under stress', chronology: 'fewer than two positive chronological thirds', survival: 'breached the modeled loss limit'};
  const state = {library: null, product: 'All', selected: null, detail: null, tier: 'base', overlap: null, month: null};
  const $ = (id) => document.getElementById(id);
  const tooltip = $('tooltip');

  const esc = (value) => String(value).replace(/[&<>"']/g, (c) => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
  const money = (value, signed = true) => {
    if (value === null || value === undefined) return '—';
    const text = '$' + Math.abs(value).toLocaleString('en-US', {maximumFractionDigits: Math.abs(value) < 100 ? 2 : 0});
    return value < 0 ? '−' + text : (signed && value > 0 ? '+' + text : text);
  };
  const fixed = (value, digits = 2) => (value === null || value === undefined ? '—' : value.toFixed(digits).replace('-', '−'));
  const negClass = (value) => (value < 0 ? 'neg' : '');

  const el = (name, attrs = {}, parent) => {
    const node = document.createElementNS(SVG, name);
    Object.entries(attrs).forEach(([k, v]) => node.setAttribute(k, v));
    if (parent) parent.appendChild(node);
    return node;
  };
  const showTip = (html, event) => {
    tooltip.innerHTML = html;
    tooltip.hidden = false;
    const box = tooltip.getBoundingClientRect();
    tooltip.style.left = Math.min(window.innerWidth - box.width - 8, event.clientX + 14) + 'px';
    tooltip.style.top = Math.max(8, event.clientY - box.height - 10) + 'px';
  };
  const hideTip = () => { tooltip.hidden = true; };
  const tipOn = (node, html) => {
    node.addEventListener('mousemove', (event) => showTip(html, event));
    node.addEventListener('mouseleave', hideTip);
  };
  const niceStep = (span, count) => {
    const raw = span / Math.max(count, 1);
    const power = 10 ** Math.floor(Math.log10(raw || 1));
    const unit = raw / power;
    return (unit <= 1 ? 1 : unit <= 2 ? 2 : unit <= 5 ? 5 : 10) * power;
  };
  const ticks = (min, max, count = 5) => {
    const step = niceStep(max - min || 1, count);
    const out = [];
    for (let v = Math.floor(min / step) * step; v <= Math.ceil(max / step) * step + step / 2; v += step) out.push(Math.round(v * 1e6) / 1e6);
    return out;
  };
  const axisMoney = (v) => (v === 0 ? '$0' : (v < 0 ? '−' : '') + '$' + (Math.abs(v) >= 1000 ? (Math.abs(v) / 1000).toLocaleString('en-US', {maximumFractionDigits: 1}) + 'k' : Math.abs(v)));
  const MONTH = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  const WEEKDAY = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri'];
  const MIN_GROUP = 10;

  // Mean net per trade with a 95% interval clustered by session: trades on the same day share
  // that day's conditions, so they are not independent. Degrees of freedom = sessions - 1.
  const T95 = [[1, 12.71], [2, 4.3], [3, 3.18], [4, 2.78], [5, 2.57], [6, 2.45], [7, 2.36], [8, 2.31], [9, 2.26], [10, 2.23], [12, 2.18], [15, 2.13], [20, 2.09], [25, 2.06], [30, 2.04], [40, 2.02], [60, 2], [120, 1.98]];
  function interval(trades) {
    const n = trades.length;
    const mean = n ? trades.reduce((a, t) => a + t.net, 0) / n : 0;
    const clusters = new Map();
    trades.forEach((t) => clusters.set(t.session, (clusters.get(t.session) || 0) + t.net - mean));
    const g = clusters.size;
    if (g < 2) return {n, sessions: g, mean, low: null, high: null};
    const variance = g / (g - 1) * [...clusters.values()].reduce((a, e) => a + e * e, 0) / (n * n);
    const t = g - 1 > 120 ? 1.96 : (T95.filter(([df]) => df <= g - 1).pop() || [0, 1.96])[1];
    const half = t * Math.sqrt(variance);
    return {n, sessions: g, mean, low: mean - half, high: mean + half};
  }
  const intervalText = (s) => (s.low === null ? 'Too few sessions for an interval' : `95% interval ${money(s.low)} to ${money(s.high)} across ${s.sessions} sessions${s.low < 0 && s.high > 0 ? ', includes zero' : ''}`);
  const weekdayOf = (session) => (new Date(session + 'T12:00:00Z').getUTCDay() + 6) % 7;

  // Shared session-axis line chart with crosshair. One y-axis only.
  function lineChart(host, lines, {height = 260, label, format = money, floorZero = false, area = false}) {
    host.textContent = '';
    const width = Math.max(host.clientWidth, 280);
    const margin = {top: 10, right: 16, bottom: 24, left: 48};
    const sessions = lines[0].points.map((p) => p.session);
    const values = lines.flatMap((l) => l.points.map((p) => p.value));
    const scaleTicks = ticks(Math.min(0, ...values), floorZero ? 0 : Math.max(0, ...values));
    const low = scaleTicks[0], high = scaleTicks[scaleTicks.length - 1];
    const x = (i) => margin.left + i / Math.max(sessions.length - 1, 1) * (width - margin.left - margin.right);
    const y = (v) => margin.top + (high - v) / (high - low || 1) * (height - margin.top - margin.bottom);
    const svg = el('svg', {viewBox: `0 0 ${width} ${height}`, role: 'img', 'aria-label': label}, host);
    scaleTicks.forEach((tick) => {
      el('line', {x1: margin.left, x2: width - margin.right, y1: y(tick), y2: y(tick), stroke: tick === 0 ? COLORS.axis : COLORS.grid, 'stroke-width': 1}, svg);
      const text = el('text', {x: margin.left - 8, y: y(tick) + 4, 'text-anchor': 'end'}, svg);
      text.textContent = axisMoney(tick);
    });
    let lastMonth = null;
    sessions.forEach((session, i) => {
      const month = session.slice(0, 7);
      if (month !== lastMonth) {
        lastMonth = month;
        if (x(i) < width - 24 && (width > 560 || +month.slice(5) % 2 === 0)) {
          const text = el('text', {x: x(i), y: height - 6, 'text-anchor': 'middle'}, svg);
          text.textContent = MONTH[+month.slice(5) - 1];
        }
      }
    });
    lines.forEach((line) => {
      const d = line.points.map((p, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)} ${y(p.value).toFixed(1)}`).join('');
      if (area && line === lines[0]) el('path', {d: `${d}L${x(sessions.length - 1)} ${y(0)}L${x(0)} ${y(0)}Z`, fill: line.color, opacity: .12}, svg);
      el('path', {d, fill: 'none', stroke: line.color, 'stroke-width': 2, 'stroke-linejoin': 'round', 'stroke-dasharray': line.dash || ''}, svg);
    });
    const cross = el('line', {y1: margin.top, y2: height - margin.bottom, stroke: COLORS.axis, 'stroke-width': 1, visibility: 'hidden'}, svg);
    const dots = lines.map((line) => el('circle', {r: 4, fill: line.color, stroke: '#16191d', 'stroke-width': 2, visibility: 'hidden'}, svg));
    const hit = el('rect', {x: margin.left, y: margin.top, width: width - margin.left - margin.right, height: height - margin.top - margin.bottom, fill: 'transparent'}, svg);
    hit.addEventListener('mousemove', (event) => {
      const box = svg.getBoundingClientRect();
      const px = (event.clientX - box.left) * width / box.width;
      const i = Math.max(0, Math.min(sessions.length - 1, Math.round((px - margin.left) / (width - margin.left - margin.right) * (sessions.length - 1))));
      cross.setAttribute('x1', x(i)); cross.setAttribute('x2', x(i)); cross.setAttribute('visibility', 'visible');
      dots.forEach((dot, n) => { dot.setAttribute('cx', x(i)); dot.setAttribute('cy', y(lines[n].points[i].value)); dot.setAttribute('visibility', 'visible'); });
      showTip(`<strong>${esc(sessions[i])}</strong>` + lines.map((l) => `${esc(l.name)}: ${format(l.points[i].value)}`).join('<br>'), event);
    });
    hit.addEventListener('mouseleave', () => { cross.setAttribute('visibility', 'hidden'); dots.forEach((dot) => dot.setAttribute('visibility', 'hidden')); hideTip(); });
  }

  // Vertical bars around a zero line, colored by sign.
  function barChart(host, bars, {height = 200, label}) {
    host.textContent = '';
    const width = Math.max(host.clientWidth, 240);
    const margin = {top: 18, right: 8, bottom: 24, left: 44};
    const values = bars.flatMap((b) => [b.value, b.low ?? b.value, b.high ?? b.value]);
    const scaleTicks = ticks(Math.min(0, ...values), Math.max(0, ...values), 4);
    const low = scaleTicks[0], high = scaleTicks[scaleTicks.length - 1];
    const y = (v) => margin.top + (high - v) / (high - low || 1) * (height - margin.top - margin.bottom);
    const band = (width - margin.left - margin.right) / bars.length;
    const svg = el('svg', {viewBox: `0 0 ${width} ${height}`, role: 'img', 'aria-label': label}, host);
    scaleTicks.forEach((tick) => {
      el('line', {x1: margin.left, x2: width - margin.right, y1: y(tick), y2: y(tick), stroke: tick === 0 ? COLORS.axis : COLORS.grid}, svg);
      el('text', {x: margin.left - 8, y: y(tick) + 4, 'text-anchor': 'end'}, svg).textContent = bars[0].axis ? bars[0].axis(tick) : tick;
    });
    bars.forEach((bar, i) => {
      const w = Math.max(Math.min(band - 2, 34), 3);
      const bx = margin.left + i * band + (band - w) / 2;
      const top = y(Math.max(bar.value, 0)), bottom = y(Math.min(bar.value, 0));
      if (bar.value !== 0) {
        const h = Math.max(bottom - top, 1);
        const r = Math.min(4, h, w / 2);
        const d = bar.value > 0
          ? `M${bx} ${bottom}V${top + r}Q${bx} ${top} ${bx + r} ${top}H${bx + w - r}Q${bx + w} ${top} ${bx + w} ${top + r}V${bottom}Z`
          : `M${bx} ${top}V${bottom - r}Q${bx} ${bottom} ${bx + r} ${bottom}H${bx + w - r}Q${bx + w} ${bottom} ${bx + w} ${bottom - r}V${top}Z`;
        el('path', {d, fill: bar.color || (bar.value > 0 ? COLORS.gain : COLORS.loss), opacity: bar.faint ? .45 : 1}, svg);
      }
      if (bar.low !== undefined && bar.low !== null) {
        const cx = bx + w / 2;
        el('path', {d: `M${cx} ${y(bar.low)}V${y(bar.high)}M${cx - 4} ${y(bar.low)}H${cx + 4}M${cx - 4} ${y(bar.high)}H${cx + 4}`, stroke: COLORS.ink, 'stroke-width': 1, opacity: .55, fill: 'none'}, svg);
      }
      if (bar.note) el('text', {x: bx + w / 2, y: y(Math.max(bar.value, bar.high ?? 0, 0)) - 5, 'text-anchor': 'middle'}, svg).textContent = bar.note;
      const text = el('text', {x: margin.left + i * band + band / 2, y: height - 6, 'text-anchor': 'middle'}, svg);
      text.textContent = bar.label;
      const hit = el('rect', {x: margin.left + i * band, y: margin.top, width: band, height: height - margin.top - margin.bottom, fill: 'transparent'}, svg);
      tipOn(hit, bar.tip);
    });
  }

  function cellColor(value, max) {
    if (!value) return '';
    const strength = Math.min(Math.abs(value) / (max || 1), 1);
    return `rgba(var(--${value > 0 ? 'gain' : 'loss'}-rgb),${(.14 + strength * .5).toFixed(2)})`;
  }

  const inView = (name) => {
    const view = document.querySelector(`[data-view="${name}"]`);
    return view && !view.hidden;
  };

  function renderLibrary() {
    const data = state.library;
    $('scope-note').textContent = `${data.scope.note} Window: ${data.scope.window}.`;
    $('library-stats').innerHTML = [
      ['Configurations tested', data.registered],
      ['Positive at both cost levels', data.positive_both],
      ['Passed the research gate', data.qualified],
      ['Independently validated', 0],
    ].map(([k, v]) => `<div><dt>${esc(k)}</dt><dd>${esc(v)}</dd></div>`).join('');
    const products = ['All', ...new Set(data.strategies.map((s) => s.product))];
    $('product-filter').innerHTML = products.map((p) => `<button type="button" data-product="${esc(p)}" aria-pressed="${p === state.product}">${esc(p)}</button>`).join('');
    const scoped = data.strategies.filter((s) => state.product === 'All' || s.product === state.product);
    const traded = scoped.filter((s) => s.trades || s.stress_trades).sort((a, b) => b.stress_net - a.stress_net);
    const empty = scoped.filter((s) => !s.trades && !s.stress_trades);
    const allTraded = data.strategies.flatMap((s) => (s.trades || s.stress_trades ? [s.net, s.stress_net] : []));
    const limit = Math.max(...allTraded.map(Math.abs));
    const body = document.querySelector('#library-table tbody');
    body.textContent = '';
    traded.forEach((s) => {
      const row = document.createElement('tr');
      row.tabIndex = 0;
      row.dataset.id = s.id;
      row.className = s.id === state.selected ? 'selected' : '';
      const worst = Math.max(s.intrabar_drawdown, s.stress_intrabar_drawdown);
      row.innerHTML = `<td><span class="id">${esc(s.id)}</span><span class="name">${esc(s.setup)}</span></td>
        <td class="num">${s.trades}</td><td class="plot"></td>
        <td class="num ${negClass(s.net)}">${money(s.net)}</td><td class="num ${negClass(s.stress_net)}">${money(s.stress_net)}</td>
        <td class="num">${fixed(s.profit_factor)}</td><td class="num">${money(worst, false)}</td>
        <td><span class="tag ${s.qualified ? 'pass' : ''}">${s.qualified ? 'Candidate, unvalidated' : (s.net > 0 && s.stress_net > 0 ? 'Positive, gate failed' : 'Failed gates')}</span></td>`;
      const svg = el('svg', {viewBox: '0 0 200 26', preserveAspectRatio: 'none', 'aria-hidden': 'true'}, row.querySelector('.plot'));
      const px = (v) => 100 + v / limit * 94;
      el('line', {x1: 100, x2: 100, y1: 0, y2: 26, stroke: COLORS.axis, 'vector-effect': 'non-scaling-stroke'}, svg);
      el('line', {x1: px(s.net), x2: px(s.stress_net), y1: 13, y2: 13, stroke: '#5a5f66', 'stroke-width': 2, 'vector-effect': 'non-scaling-stroke'}, svg);
      el('rect', {x: px(s.net) - 2, y: 8, width: 4, height: 10, rx: 1.5, fill: COLORS.base}, svg);
      el('rect', {x: px(s.stress_net) - 2, y: 8, width: 4, height: 10, rx: 1.5, fill: COLORS.stress}, svg);
      tipOn(row.querySelector('.plot'), `<strong>${esc(s.id)}</strong>Base: ${money(s.net)}<br>Stress: ${money(s.stress_net)}`);
      const open = () => select(s.id);
      row.addEventListener('click', open);
      row.addEventListener('keydown', (event) => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); open(); } });
      body.appendChild(row);
    });
    $('no-fills').hidden = !empty.length;
    $('no-fills').querySelector('summary').textContent = `${empty.length} configurations had no risk-eligible fills`;
    $('no-fills-list').textContent = `${empty.map((s) => s.id).join(', ')}. These never traded under the fixed risk policy. They are not break-even results.`;
  }

  function verdict(summary) {
    if (summary.qualified) {
      const receipt = state.library.c1_independent_evaluation;
      const blocked = receipt.startsWith('BLOCKED') ? ' The independent evaluation has not run: official historical CME matching hours for its exception dates remain unverified.' : '';
      return `<strong>Candidate for independent testing. Not a proven edge.</strong> It passed the frozen research gate, but the 40-test adjusted p-value is ${fixed(summary.holm_p)} and the 95% interval for mean daily net spans ${money(summary.ci_low)} to ${money(summary.ci_high)}.${blocked} TradingView parity is not established.`;
    }
    const gates = summary.failed_gates.map((g) => GATE_LABEL[g] || g).join('; ');
    return `<strong>Did not pass the research gate.</strong> ${esc(gates || 'See saved report')}. Shown so the result is not repeated.`;
  }

  function renderDetail() {
    const host = $('detail');
    const {summary, tiers, empty_reason: emptyReason} = state.detail;
    const tierControl = tiers ? `<div class="segments" role="group" aria-label="Cost scenario">${Object.keys(TIER_LABEL).map((t) => `<button type="button" data-tier="${t}" aria-pressed="${t === state.tier}">${esc(TIER_LABEL[t])}</button>`).join('')}</div>` : '';
    host.innerHTML = `<div class="title-row"><div><h2>${esc(summary.id)}</h2><span class="tag">${esc(summary.setup)} · ${esc(summary.product)}</span></div>${tierControl}</div>
      <p class="verdict">${verdict(summary)}</p>`;
    const charts = $('analytics-detail');
    const picker = $('analytics-strategy');
    picker.innerHTML = state.library.strategies.filter((s) => s.trades || s.stress_trades).map((s) => `<option value="${esc(s.id)}">${esc(s.id)}, ${esc(s.setup)}</option>`).join('');
    picker.value = summary.id;
    if (!tiers) {
      host.insertAdjacentHTML('beforeend', `<div class="card empty">${esc(emptyReason)}</div>`);
      charts.innerHTML = `<div class="card empty">${esc(emptyReason)}</div>`;
      return;
    }
    const tier = tiers[state.tier];
    const m = tier.metrics;
    host.insertAdjacentHTML('beforeend', `<dl class="stats">${[
      ['Net after costs', money(m.net_profit)], ['Trades / sessions', `${m.trades} / ${m.distinct_sessions}`],
      ['Profit factor', fixed(m.profit_factor)], ['Expectancy per trade', money(m.average_expectancy)],
      ['Max drawdown (intrabar bound)', money(m.intrabar_max_drawdown_upper_bound, false)], ['Worst losing streak', m.worst_losing_streak],
      ['Modeled loss limit', m.topstep_mll_status === 'SURVIVED' ? 'Not breached' : 'Breached'],
    ].map(([k, v]) => `<div><dt>${esc(k)}</dt><dd>${esc(v)}</dd></div>`).join('')}</dl>
    <p class="links spaced"><a href="#strategies/${esc(summary.id)}" data-charts>See the charts for ${esc(summary.id)}</a></p>`);
    charts.innerHTML = `<div class="grid">
      <div class="card w12"><h3>Equity, net of modeled costs</h3><div class="legend"><span><span class="key line"></span>Base (1 tick)</span><span><span class="key line stress"></span>Stress (3 ticks)</span></div><div class="chart" id="c-equity"></div></div>
      <div class="card w12"><h3>Drawdown from peak</h3><p class="cap">Conservative intrabar upper bound. Closed-trade figures understate intratrade risk.</p><div class="legend"><span><span class="key line"></span>Base (1 tick)</span><span><span class="key line stress"></span>Stress (3 ticks)</span></div><div class="chart" id="c-dd"></div></div>
      <div class="card w12"><div class="head"><h3>Daily P&amp;L calendar</h3><div class="segments" id="c-cal-nav"></div></div><p class="cap">${esc(TIER_LABEL[state.tier])}. Every evaluated session, including days with no trade. Blank days were holidays, weekends or excluded sessions.</p><div id="c-calendar"></div></div>
      <div class="card w7"><h3>Monthly net</h3><p class="cap">${esc(TIER_LABEL[state.tier])}. Months without trades are empty, not zero-return evidence.</p><div id="c-months"></div></div>
      <div class="card w5"><h3>Chronological thirds</h3><p class="cap">Net by equal thirds of the sample, at each cost level.</p><div class="legend"><span><span class="key base"></span>Base (1 tick)</span><span><span class="key stress"></span>Stress (3 ticks)</span></div><div class="chart" id="c-thirds"></div></div>
      <div class="card w6"><h3>Trade outcomes in R</h3><p class="cap">${esc(TIER_LABEL[state.tier])}. Net R per trade, in half-R bins.</p><div class="chart" id="c-dist"></div></div>
      <div class="card w6"><h3>Expectancy by holding time</h3><p class="cap">Mean net per trade. Faded bars have under 10 trades and are not meaningful.</p><div class="chart" id="c-hold"></div></div>
      <div class="card w12"><p class="cap groups-note"><strong>Groups below are post hoc and descriptive.</strong> They were not chosen in advance, so a strong group can be luck. Whiskers are 95% intervals for mean net per trade, treating trades on the same session as one cluster; faded bars have fewer than ${MIN_GROUP} trades. A pattern here is a question for a new registered test, not a filter.</p></div>
      <div class="card w6"><h3>By entry time</h3><p class="cap">Mean net per trade by 30-minute entry window, New York time.</p><div class="chart" id="c-hour"></div></div>
      <div class="card w6"><h3>By weekday</h3><p class="cap">Mean net per trade by session weekday.</p><div class="chart" id="c-weekday"></div></div>
      <div class="card w5"><h3>By side</h3><p class="cap">Long and short, with the share of trades that made money.</p><div id="c-side"></div></div>
      <div class="card w7"><h3>How far trades went, in R</h3><p class="cap" id="c-excursion-cap">Worst move against each trade (MAE) and best move in its favor (MFE), as multiples of the initial risk. Lower bounds from 1-minute bars.</p><div class="chart" id="c-excursion"></div></div>
      <div class="card w5"><h3>By volatility regime</h3><p class="cap">Descriptive, not a filter. Regimes were labeled causally.</p><div id="c-regime"></div></div>
      <div class="card w7"><h3>Fills and rejections</h3><p class="cap">Why signals did or did not become trades.</p><div id="c-reject"></div></div>
    </div>
    <details><summary>All ${tier.trades.length} trades and provenance</summary><div class="table-wrap" id="c-trades"></div><p class="sub" id="c-prov"></p></details>`;
    drawCharts();
  }

  function drawCharts() {
    if (!inView('strategies') || !state.detail || !state.detail.tiers) return;
    const {tiers} = state.detail;
    const tier = tiers[state.tier];
    const lineSets = (field) => [
      {name: 'Base', color: COLORS.base, points: tiers.base.curve.map((p) => ({session: p.session, value: p[field]}))},
      {name: 'Stress', color: COLORS.stress, dash: '6 4', points: tiers.stress.curve.map((p) => ({session: p.session, value: p[field]}))},
    ];
    lineChart($('c-equity'), lineSets('equity'), {height: 280, label: 'Equity curve for base and stress costs'});
    lineChart($('c-dd'), lineSets('drawdown_intrabar'), {height: 180, label: 'Drawdown from peak', floorZero: true, area: true});

    const byMonth = new Map(tier.months.map((m) => [m.month, m]));
    const years = [...new Set(tier.months.map((m) => m.month.slice(0, 4)))];
    const maxMonth = Math.max(...tier.months.map((m) => Math.abs(m.net)), 1);
    const months = document.createElement('div');
    months.className = 'months';
    months.style.gridTemplateColumns = '38px repeat(12,minmax(0,1fr))';
    months.innerHTML = '<span></span>' + MONTH.map((m) => `<span class="label">${m}</span>`).join('');
    years.forEach((year) => {
      months.insertAdjacentHTML('beforeend', `<span class="year">${year}</span>`);
      MONTH.forEach((_, i) => {
        const key = `${year}-${String(i + 1).padStart(2, '0')}`;
        const month = byMonth.get(key);
        const cell = document.createElement('div');
        cell.className = month ? 'cell' : 'cell blank';
        if (month) {
          cell.style.background = cellColor(month.net, maxMonth);
          cell.innerHTML = month.trades ? `<b>${axisMoney(Math.round(month.net))}</b><small>${month.trades}t</small>` : '<small>none</small>';
          tipOn(cell, `<strong>${key}</strong>Net ${money(month.net)}<br>${month.trades} trades`);
        }
        months.appendChild(cell);
      });
    });
    const monthsHost = $('c-months');
    monthsHost.textContent = '';
    monthsHost.appendChild(months);

    const thirdBars = [];
    tiers.base.metrics.chronological_thirds.forEach((third, i) => {
      [['base', COLORS.base], ['stress', COLORS.stress]].forEach(([name, color]) => {
        const item = tiers[name].metrics.chronological_thirds[i];
        thirdBars.push({value: item.net_profit, color, label: name === 'base' ? `T${third.third}` : '', axis: axisMoney,
          tip: `<strong>Third ${third.third}, ${esc(name)}</strong>${esc(item.start)} to ${esc(item.end)}<br>Net ${money(item.net_profit)}<br>${item.trades} trades`});
      });
    });
    barChart($('c-thirds'), thirdBars, {height: 210, label: 'Net profit by chronological third and cost level'});

    const width = .5, floor = -2, ceiling = 4;
    const bins = new Map();
    for (let edge = floor; edge < ceiling; edge += width) bins.set(edge, 0);
    tier.trades.forEach((t) => {
      const edge = Math.max(floor, Math.min(ceiling - width, Math.floor(t.net_r / width) * width));
      bins.set(edge, bins.get(edge) + 1);
    });
    barChart($('c-dist'), [...bins].map(([edge, count]) => ({
      value: count, color: edge < 0 ? COLORS.loss : COLORS.gain, label: Number.isInteger(edge) ? `${edge}R`.replace('-', '−') : '', note: count || '',
      tip: `<strong>${fixed(edge, 1)}R to ${fixed(edge + width, 1)}R</strong>${count} trades`,
    })), {height: 210, label: 'Distribution of trade outcomes in R'});

    const buckets = [['<15m', 0, 15], ['15–30m', 15, 30], ['30–60m', 30, 60], ['1–2h', 60, 120], ['2h+', 120, Infinity]];
    barChart($('c-hold'), buckets.map(([label, lo, hi]) => {
      const inside = tier.trades.filter((t) => t.minutes >= lo && t.minutes < hi);
      const mean = inside.length ? inside.reduce((a, t) => a + t.net, 0) / inside.length : 0;
      return {value: mean, label, note: `n=${inside.length}`, faint: inside.length < 10, axis: axisMoney,
        tip: `<strong>${esc(label)}</strong>${inside.length} trades<br>Mean net ${money(mean)}<br>Total ${money(inside.reduce((a, t) => a + t.net, 0))}`};
    }), {height: 210, label: 'Mean net per trade by holding time'});

    drawCalendar(tier);
    drawGroups(tier);
    drawExcursion(tier);

    $('c-regime').innerHTML = `<table class="mini"><thead><tr><th>Regime</th><th class="num">Trades</th><th class="num">Net</th></tr></thead><tbody>${(tier.metrics.regimes || []).map((r) => `<tr><td>${esc(r.regime[0] + r.regime.slice(1).toLowerCase())}</td><td class="num">${r.trades}</td><td class="num ${negClass(r.net_profit)}">${money(r.net_profit)}</td></tr>`).join('')}</tbody></table>`;
    $('c-reject').innerHTML = `<table class="mini"><thead><tr><th>Outcome</th><th class="num">Signals</th></tr></thead><tbody>${Object.entries(tier.metrics.rejection_counts || {}).sort((a, b) => b[1] - a[1]).map(([k, v]) => `<tr><td>${esc(k.replace(/_/g, ' ').toLowerCase().replace(/^./, (c) => c.toUpperCase()))}</td><td class="num">${v}</td></tr>`).join('')}</tbody></table>`;
    $('c-trades').innerHTML = `<table><thead><tr><th>Session</th><th>Contract</th><th>Side</th><th>Entry</th><th>Exit</th><th class="num">Qty</th><th class="num">Entry px</th><th class="num">Exit px</th><th>Reason</th><th class="num">Fees</th><th class="num">Net</th><th class="num">R</th></tr></thead><tbody>${tier.trades.map((t) => `<tr><td>${esc(t.session)}</td><td>${esc(t.contract)}</td><td>${t.direction > 0 ? 'Long' : 'Short'}</td><td>${esc(t.entry_time.slice(11, 16))}</td><td>${esc(t.exit_time.slice(11, 16))}</td><td class="num">${t.quantity}</td><td class="num">${t.entry}</td><td class="num">${t.exit}</td><td>${esc(t.reason)}</td><td class="num">${money(t.fees, false)}</td><td class="num ${negClass(t.net)}">${money(t.net)}</td><td class="num">${fixed(t.net_r)}</td></tr>`).join('')}</tbody></table>`;
    const m = tier.metrics, s = state.detail.summary;
    $('c-prov').textContent = `Trial ${m.trial_id}. Evidence status ${s.evidence_status}. Bootstrap p ${fixed(s.bootstrap_p, 3)}; Holm-adjusted across 40 tests ${fixed(s.holm_p, 3)}. Daily Sharpe (annualized) ${fixed(m.daily_sharpe_annualized)} is on a small development sample. Fees ${money(m.fees, false)}. Files verified against the sealed checksum manifest.`;
  }

  // One month at a time, Monday to Friday plus a week total, like a trading journal calendar.
  function drawCalendar(tier) {
    const months = [...new Set(tier.curve.map((p) => p.session.slice(0, 7)))];
    if (!months.includes(state.month)) {
      // Open on the latest month with a fair number of sessions, not a one-day stub.
      const counts = months.map((m) => tier.curve.filter((p) => p.session.startsWith(m)).length);
      state.month = months[counts.map((c, i) => (c >= 10 ? i : -1)).filter((i) => i >= 0).pop() ?? months.length - 1];
    }
    const at = months.indexOf(state.month);
    const [year, month] = state.month.split('-').map(Number);
    $('c-cal-nav').innerHTML = `<button type="button" data-month="${esc(months[at - 1] || '')}" ${at ? '' : 'disabled'} aria-label="Previous month">‹</button><button type="button" aria-pressed="true">${MONTH[month - 1]} ${year}</button><button type="button" data-month="${esc(months[at + 1] || '')}" ${at < months.length - 1 ? '' : 'disabled'} aria-label="Next month">›</button>`;
    const sessions = new Map(tier.curve.filter((p) => p.session.startsWith(state.month)).map((p) => [p.session, p]));
    const trades = new Map();
    tier.trades.forEach((t) => { if (t.session.startsWith(state.month)) trades.set(t.session, [...(trades.get(t.session) || []), t]); });
    const max = Math.max(...[...sessions.values()].map((p) => Math.abs(p.net)), 1);
    const grid = document.createElement('div');
    grid.className = 'calendar';
    grid.innerHTML = [...WEEKDAY, 'Week'].map((d) => `<span class="label">${d}</span>`).join('');
    const last = new Date(Date.UTC(year, month, 0)).getUTCDate();
    let week = [];
    const flush = () => {
      if (!week.length) return;
      const lead = weekdayOf(week[0]);
      for (let i = 0; i < lead; i++) grid.insertAdjacentHTML('beforeend', '<div class="cell blank"></div>');
      week.forEach((day) => {
        const cell = document.createElement('div');
        const point = sessions.get(day);
        const dayTrades = trades.get(day) || [];
        const wins = dayTrades.filter((t) => t.net > 0).length;
        cell.className = point ? 'cell' : 'cell blank';
        cell.innerHTML = `<i>${+day.slice(8)}</i>` + (point ? (point.trades ? `<b>${money(point.net)}</b><small>${wins}W ${dayTrades.length - wins}L</small>` : '<small>no trade</small>') : '');
        if (point) {
          cell.style.background = cellColor(point.net, max);
          tipOn(cell, `<strong>${esc(day)}</strong>` + (dayTrades.length ? dayTrades.map((t) => `${t.direction > 0 ? 'Long' : 'Short'} ${esc(t.entry_time.slice(11, 16))}–${esc(t.exit_time.slice(11, 16))}, ${esc(t.reason.replace(/_/g, ' ').toLowerCase())}, ${money(t.net)}`).join('<br>') : 'Evaluated, no trade'));
        }
        grid.appendChild(cell);
      });
      for (let i = lead + week.length; i < 5; i++) grid.insertAdjacentHTML('beforeend', '<div class="cell blank"></div>');
      const inWeek = week.filter((d) => sessions.has(d));
      const net = inWeek.reduce((a, d) => a + sessions.get(d).net, 0);
      const count = inWeek.reduce((a, d) => a + sessions.get(d).trades, 0);
      grid.insertAdjacentHTML('beforeend', `<div class="cell week" style="background:${cellColor(net, max)}">${inWeek.length ? `<b>${money(net)}</b><small>${count} trade${count === 1 ? '' : 's'}</small>` : ''}</div>`);
      week = [];
    };
    for (let d = 1; d <= last; d++) {
      const day = `${state.month}-${String(d).padStart(2, '0')}`;
      const weekday = new Date(day + 'T12:00:00Z').getUTCDay();
      if (weekday === 0 || weekday === 6) { if (weekday === 6) flush(); continue; }
      week.push(day);
    }
    flush();
    const host = $('c-calendar');
    host.textContent = '';
    host.appendChild(grid);
  }

  function groupBars(groups) {
    return groups.map(({label, trades}) => {
      const s = interval(trades);
      return {value: s.mean, low: s.low, high: s.high, label, note: `n=${s.n}`, faint: s.n < MIN_GROUP, axis: axisMoney,
        tip: `<strong>${esc(label)}</strong>${s.n} trades<br>Mean net ${money(s.mean)}<br>${intervalText(s)}<br>Total ${money(trades.reduce((a, t) => a + t.net, 0))}`};
    });
  }

  function drawGroups(tier) {
    const byWindow = new Map();
    tier.trades.forEach((t) => {
      const minutes = +t.entry_time.slice(11, 13) * 60 + +t.entry_time.slice(14, 16);
      const start = Math.floor(minutes / 30) * 30;
      const key = `${String(Math.floor(start / 60)).padStart(2, '0')}:${String(start % 60).padStart(2, '0')}`;
      byWindow.set(key, [...(byWindow.get(key) || []), t]);
    });
    barChart($('c-hour'), groupBars([...byWindow].sort(([a], [b]) => a.localeCompare(b)).map(([label, trades]) => ({label, trades}))), {height: 220, label: 'Mean net per trade by entry time'});
    barChart($('c-weekday'), groupBars(WEEKDAY.map((label, i) => ({label, trades: tier.trades.filter((t) => weekdayOf(t.session) === i)})).filter((g) => g.trades.length)), {height: 220, label: 'Mean net per trade by weekday'});
    const sides = [['Long', 1], ['Short', -1]].map(([label, d]) => {
      const trades = tier.trades.filter((t) => t.direction === d);
      return {label, trades, s: interval(trades)};
    });
    $('c-side').innerHTML = `<table class="mini"><thead><tr><th>Side</th><th class="num">Trades</th><th class="num">Net</th><th class="num">Mean</th><th class="num">Won</th></tr></thead><tbody>${sides.map(({label, trades, s}) => `<tr title="${esc(intervalText(s))}"><td>${label}</td><td class="num">${s.n}</td><td class="num ${negClass(s.mean * s.n)}">${money(s.mean * s.n)}</td><td class="num ${negClass(s.mean)}">${money(s.mean)}</td><td class="num">${s.n ? Math.round(100 * trades.filter((t) => t.net > 0).length / s.n) + '%' : '—'}</td></tr>`).join('')}</tbody></table><p class="cap spaced">${sides.map(({label, s}) => `${label}: ${esc(intervalText(s))}.`).join(' ')}</p>`;
  }

  function drawExcursion(tier) {
    const host = $('c-excursion');
    host.textContent = '';
    const points = tier.trades.filter((t) => t.mae_r != null && t.mfe_r != null);
    if (!points.length) { host.innerHTML = '<div class="empty">This run did not record excursions.</div>'; return; }
    const losers = points.filter((t) => t.net < 0);
    const gaveBack = losers.filter((t) => t.mfe_r >= 1).length;
    $('c-excursion-cap').textContent = `Worst move against each trade (MAE) and best move in its favor (MFE), as multiples of the initial risk. Lower bounds from 1-minute bars. ${gaveBack} of ${losers.length} losing trades were at least +1R in profit first.`;
    const width = Math.max(host.clientWidth, 280), height = 240;
    const margin = {top: 10, right: 12, bottom: 30, left: 40};
    const xMax = Math.max(1.2, ...points.map((t) => Math.min(t.mae_r, 3))), yMax = Math.max(2.5, ...points.map((t) => Math.min(t.mfe_r, 6)));
    const x = (v) => margin.left + Math.min(v, xMax) / xMax * (width - margin.left - margin.right);
    const y = (v) => height - margin.bottom - Math.min(v, yMax) / yMax * (height - margin.top - margin.bottom);
    const svg = el('svg', {viewBox: `0 0 ${width} ${height}`, role: 'img', 'aria-label': 'Adverse and favorable excursion per trade in R'}, host);
    ticks(0, xMax, 4).filter((v) => v <= xMax).forEach((v) => {
      el('line', {x1: x(v), x2: x(v), y1: margin.top, y2: height - margin.bottom, stroke: v === 1 ? COLORS.axis : COLORS.grid}, svg);
      el('text', {x: x(v), y: height - margin.bottom + 14, 'text-anchor': 'middle'}, svg).textContent = `${v}R`;
    });
    ticks(0, yMax, 4).filter((v) => v <= yMax).forEach((v) => {
      el('line', {x1: margin.left, x2: width - margin.right, y1: y(v), y2: y(v), stroke: COLORS.grid}, svg);
      el('text', {x: margin.left - 6, y: y(v) + 4, 'text-anchor': 'end'}, svg).textContent = `${v}R`;
    });
    el('text', {x: width - margin.right, y: height - 2, 'text-anchor': 'end', class: 'ink'}, svg).textContent = 'Against (MAE) →';
    el('text', {x: margin.left + 4, y: margin.top + 10, class: 'ink'}, svg).textContent = '↑ In favor (MFE)';
    points.forEach((t) => {
      const dot = el('circle', {cx: x(t.mae_r), cy: y(t.mfe_r), r: 4, fill: t.net > 0 ? COLORS.gain : COLORS.loss, opacity: .75}, svg);
      tipOn(dot, `<strong>${esc(t.session)} ${t.direction > 0 ? 'long' : 'short'}</strong>${esc(t.reason.replace(/_/g, ' ').toLowerCase())}, ${money(t.net)}<br>Against ${fixed(t.mae_r)}R, in favor ${fixed(t.mfe_r)}R`);
    });
  }

  function renderOverlap() {
    const {ids, cells, sessions, note} = state.overlap;
    $('overlap-note').textContent = `Correlation of daily net at stress costs across ${sessions} sessions, counting sessions where either one traded. ${note} Sparse strategies produce low correlations by construction, so low values here do not establish diversification.`;
    const lookup = new Map(cells.map((c) => [`${c.row}|${c.column}`, c]));
    const grid = document.createElement('div');
    grid.className = 'matrix';
    grid.style.gridTemplateColumns = `76px repeat(${ids.length},minmax(0,1fr))`;
    grid.innerHTML = '<span></span>' + ids.map((id) => `<span class="label col">${esc(id)}</span>`).join('');
    ids.forEach((row) => {
      grid.insertAdjacentHTML('beforeend', `<span class="label">${esc(row)}</span>`);
      ids.forEach((column) => {
        const cell = lookup.get(`${row}|${column}`);
        const node = document.createElement('div');
        node.className = 'cell';
        if (row === column) { node.innerHTML = '<small>—</small>'; }
        else {
          node.style.background = cell.correlation === null ? '' : cellColor(-cell.correlation, 1);
          node.innerHTML = `<b>${fixed(cell.correlation)}</b><small>${cell.both_lost} shared</small>`;
          tipOn(node, `<strong>${esc(row)} / ${esc(column)}</strong>Correlation ${fixed(cell.correlation)}<br>Both lost on ${cell.both_lost} sessions<br>${cell.active_sessions} active sessions`);
        }
        grid.appendChild(node);
      });
    });
    const host = $('overlap');
    host.textContent = '';
    host.appendChild(grid);
  }

  async function fetchJson(url) {
    const response = await fetch(url);
    if (!response.ok) throw new Error((await response.json().catch(() => ({}))).detail || `HTTP ${response.status}`);
    return response.json();
  }
  function fail(host, error) {
    host.innerHTML = `<div class="error"><strong>Evidence unavailable.</strong> ${esc(error.message)}. Nothing is shown because saved results could not be verified.</div>`;
  }

  async function select(id) {
    state.selected = id;
    renderLibrary();
    try {
      state.detail = await fetchJson(`/api/futures-research/evidence/${encodeURIComponent(id)}`);
      renderDetail();
      const view = location.hash.slice(1).split('/')[0];
      if (view === 'strategies') history.replaceState(null, '', `#${view}/${id}`);
    } catch (error) { fail($('detail'), error); }
  }

  document.addEventListener('click', (event) => {
    const product = event.target.closest('[data-product]');
    if (product) { state.product = product.dataset.product; renderLibrary(); return; }
    const tier = event.target.closest('[data-tier]');
    if (tier) { state.tier = tier.dataset.tier; renderDetail(); return; }
    const month = event.target.closest('[data-month]');
    if (month && month.dataset.month) { state.month = month.dataset.month; drawCalendar(state.detail.tiers[state.tier]); }
  });
  $('analytics-strategy').addEventListener('change', (event) => select(event.target.value));
  window.ThesisEvidence = {
    select: (id) => { if (state.library && id !== state.selected) select(id); else drawCharts(); },
    redraw: () => drawCharts(),
    lineChart,
  };
  let resizing;
  window.addEventListener('resize', () => {
    clearTimeout(resizing);
    resizing = setTimeout(() => { if (state.detail && state.detail.tiers) drawCharts(); }, 150);
  });

  (async () => {
    try {
      state.library = await fetchJson('/api/futures-research/evidence');
      const wanted = decodeURIComponent(location.hash.slice(1)).split('/')[1];
      const first = state.library.strategies.find((s) => s.id === wanted) || state.library.strategies.find((s) => s.qualified) || state.library.strategies[0];
      await select(first.id);
      window.dispatchEvent(new CustomEvent('thesis-evidence-ready', {detail: state.library}));
    } catch (error) { fail($('detail'), error); }
    try {
      state.overlap = await fetchJson('/api/futures-research/evidence/overlap');
      renderOverlap();
    } catch (error) { fail($('overlap'), error); }
  })();
})();
