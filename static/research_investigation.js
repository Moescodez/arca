(() => {
  const section = document.getElementById('investigation');
  if (!section) return;
  const usd = (v) => (v === null || v === undefined ? '–' : `${v < 0 ? '-' : '+'}$${Math.abs(v).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`);
  const tag = (name, text, className) => {
    const node = document.createElement(name);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
  };
  const table = (headers, rows, numeric = []) => {
    const wrap = tag('div', undefined, 'table-wrap');
    const grid = document.createElement('table');
    const head = document.createElement('tr');
    headers.forEach((h, i) => head.append(tag('th', h, numeric.includes(i) ? 'num' : '')));
    const thead = document.createElement('thead');
    thead.append(head);
    const body = document.createElement('tbody');
    rows.forEach((row) => {
      const line = document.createElement('tr');
      row.forEach((cell, i) => line.append(tag('td', String(cell), numeric.includes(i) ? 'num' : '')));
      body.append(line);
    });
    grid.append(thead, body);
    wrap.append(grid);
    return wrap;
  };
  const fold = (title, ...children) => {
    const box = document.createElement('details');
    box.append(tag('summary', title), ...children);
    return box;
  };
  const label = { M1_RESTING_LIMIT: 'M1', M2_TRAIL_EXIT: 'M2', M3_VOLATILITY_GATE: 'M3' };

  function render(data) {
    const s = data.status;
    const facts = [['Markets', s.markets.join(', ')], ['Dates', s.dates], ['Native runs this cycle', String(s.native_runs_this_cycle)], ['Trades reviewed', String(s.trades_reviewed)],
      ['Comparisons supported', `${s.supported} of ${s.comparisons}`], ['Registered trials', String(s.registered_trials_total)]];
    const metrics = tag('div', undefined, 'metrics');
    facts.forEach(([name, value]) => {
      const cell = tag('p', name);
      cell.append(tag('strong', value));
      metrics.append(cell);
    });
    section.append(tag('h2', 'Current investigation'), tag('p', s.timeframes, 'sub'), metrics, tag('p', s.native_status, 'sub'), tag('p', `${s.verification}. ${s.validation}`, 'sub'));

    const findings = document.createElement('div');
    data.investigations.forEach((item) => {
      findings.append(fold(`${item.title}: ${item.question}`, tag('p', item.answer), ...item.facts.map((f) => tag('p', f, 'sub'))));
    });
    section.append(tag('h3', 'What the trades show'), findings);

    const profile = document.createElement('div');
    Object.entries(data.markets).forEach(([market, m]) => {
      const answers = [['Strongest evidence', m.strongest], ['Favorable conditions', m.favorable], ['Repeated losses', m.losses], ['Entry timeframe', m.timeframe], ['Stops and exits', m.stops_exits],
        ['Cost sensitivity', m.costs], ['Disproven', m.disproven], ['Uncertain', m.uncertain], ['Next experiment', m.next]];
      const rows = data.preset_table.filter((r) => r.market === market);
      const parts = [tag('p', m.verdict), table(['Question', 'Evidence'], answers)];
      if (rows.length) {
        parts.push(tag('p', 'This family with resting-limit entry, 2R', 'sub'), table(['Preset', 'Trades', 'Net', 'At 3 ticks (fills)', 'Without best trade', 'Worst drawdown', 'Account'],
          rows.map((r) => [`${r.family} ${r.tf}m`, r.trades, usd(r.net_usd), `${usd(r.net_3_tick_usd)} (${r.fills_3_tick})`, usd(r.net_without_best_trade_usd), usd(r.max_drawdown_bound_usd).replace('+', ''), r.account]), [1, 2, 3, 4, 5]));
      }
      parts.push(tag('p', 'Library results for this market, base and 3 ticks', 'sub'), table(['Strategy', 'Trades', 'Net', 'At 3 ticks'], m.library.map((r) => [`${r.id} ${r.setup}`, r.trades, usd(r.net_usd), usd(r.stress_net_usd)]), [1, 2, 3]));
      profile.append(fold(`${market}: ${m.verdict}`, ...parts));
    });
    const differences = fold('How the markets differ', ...data.market_differences.map((d) => tag('p', d)));
    section.append(tag('h3', 'Market profiles'), profile, differences);

    const experiments = document.createElement('div');
    data.modifications.forEach((mod) => {
      const rows = data.comparisons.filter((r) => r.modification === mod.id);
      experiments.append(fold(`${label[mod.id]}: ${mod.title}. ${mod.decision}`, tag('p', mod.why), table(['Market', 'Preset', 'Before', 'After', 'Difference', 'Holm p'],
        rows.map((r) => [r.market, `${r.family} ${r.tf}m`, `${r.baseline_trades}, ${usd(r.baseline_net_usd)}`, `${r.modified_trades}, ${usd(r.modified_net_usd)}`, usd(r.total_difference_usd), r.holm_p]), [2, 3, 4, 5])));
    });
    section.append(tag('h3', 'Before and after'), tag('p', 'Registered before results, tested on development data. All figures are simulated, after modeled costs.', 'sub'), experiments);

    const examples = document.createElement('div');
    data.examples.forEach((e) => {
      const image = tag('img');
      image.src = `/api/research-investigation/chart/${encodeURIComponent(e.chart)}`;
      image.alt = `${e.market} ${e.family} ${e.tf} minute ${e.direction} trade on ${e.session}, net ${usd(e.net_usd)}`;
      image.loading = 'lazy';
      image.style.maxWidth = '100%';
      image.style.height = 'auto';
      const detail = `Entry ${e.entry} at ${e.entry_time.slice(11, 16)}, stop ${e.stop}, target ${e.target}, exit ${e.exit} at ${e.exit_time.slice(11, 16)} (${e.exit_reason}). ${e.quantity} contracts, gross ${usd(e.gross_usd)}, fees $${e.fees_usd}. In hindsight the trade reached ${e.mfe_r_hindsight}R. Mechanism: ${e.mechanism}.`;
      examples.append(fold(`${e.label}: ${e.market} ${e.family} ${e.tf}m, ${e.session}, ${usd(e.net_usd)}`, image, tag('p', detail, 'sub'), tag('p', e.chart_source, 'sub')));
    });
    section.append(tag('h3', 'Winning and losing examples'), examples);

    section.append(tag('h3', 'TradingView and Arca'), table(['Topic', 'Status', 'Evidence'], data.reconciliation.map((r) => [r.topic, r.status, r.evidence])));
    section.append(tag('h3', 'Next decisions'), table(['Priority', 'Hypothesis', 'Evidence needed'], data.next_decisions.map((n) => [n.priority, n.hypothesis, n.evidence])));
    section.append(fold('Limits of this evidence', ...data.limits.map((l) => tag('p', l))));
    section.hidden = false;
  }

  fetch('/api/research-investigation').then((response) => (response.ok ? response.json() : null)).then((data) => { if (data) render(data); }).catch(() => {});
})();
