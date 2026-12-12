'use strict';
// Guided research: objective, selection, limits, run, results. Figures come only from saved job cards.
(() => {
  const byId = (id) => document.getElementById(id);
  const esc = (value) => String(value).replace(/[&<>"']/g, (c) => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
  const money = (value) => (value == null ? 'n/a' : Number(value).toLocaleString('en-US', {style: 'currency', currency: 'USD'}));
  const checked = (name) => [...document.querySelectorAll(`input[name="${name}"]:checked`)].map((box) => box.value);
  const SECONDS = 600;
  const STATE = {waiting: 'Waiting for the worker', running: 'Running', paused: 'Paused', completed: 'Finished', cancelled: 'Cancelled', blocked: 'Stopped by a limit', failed: 'Failed', awaiting_approval: 'Needs approval'};
  const VERDICT = {FAILED_ECONOMICS: 'Failed after costs', INCONCLUSIVE: 'Too little evidence', INVESTIGATE_ONLY: 'Investigate only'};
  const OTHER_MARKET = /\b(MES|M2K|NQ|ES|RTY)\b/;
  let catalog = null;
  let filtersReady = false;
  let selected = '';
  let last = '';

  async function call(url, body) {
    const response = await fetch(url, body ? {method: 'POST', headers: {'Content-Type': 'application/json', 'X-ThesisForge-Request': '1'}, body: JSON.stringify(body)} : {});
    const result = await response.json();
    if (!response.ok) throw new Error(typeof result.detail === 'string' ? result.detail : JSON.stringify(result.detail));
    return result;
  }

  const presetCount = () => checked('run-tf').length * checked('run-family').length * checked('run-exit').length;

  function drawLimits() {
    const count = presetCount();
    const data = catalog && catalog.datasets[0];
    const rows = [
      ['Data', data ? `${data.instrument} admitted development data, ${data.start} to ${data.end}, ${data.sessions} evaluated sessions` : 'Checking admitted data…'],
      ['Tests', count ? `${count} registered ${count === 1 ? 'preset' : 'presets'}, each at 1 and 3 ticks of slippage` : 'Select at least one of each option'],
      ['Costs', '$1.22 round-turn fee per contract, fills on the next minute'],
      ['Limits', `Up to ${SECONDS / 60} minutes of compute, 512 MiB, 32 MiB of input data`],
      ['Account model', '$250 risk per trade, 2 trades a day, flat by 15:45 ET'],
      ['Off limits', 'Sealed periods, paid APIs and order placement'],
    ];
    byId('run-limits').innerHTML = rows.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join('');
    byId('run-start').disabled = !count || !catalog || !filtersReady;
  }

  const account = (risk) => {
    if (!risk || risk.status === 'NOT_ESTABLISHED') return 'Not established';
    if (risk.status === 'BREACHED') return `Breached ${risk.breach_rule === 'max_daily_loss' ? 'daily' : 'trailing'} limit`;
    if (risk.status === 'UNKNOWN') return 'Unclear at minute detail';
    return 'Within limits';
  };

  function row(experiment) {
    const name = esc(experiment.config.id);
    const card = experiment.card;
    if (!card) return `<tr><td class="name">${name}</td><td colspan="8" class="status">${experiment.state === 'registered' ? 'Registered, waiting to run' : esc(experiment.state)}</td></tr>`;
    const review = card.candidate_review;
    const pf = review.profit_factor == null ? 'n/a' : review.profit_factor.toFixed(2);
    const drawdown = review.intrabar_drawdown_upper_bound_usd ?? review.closed_trade_drawdown_usd;
    const risks = card.account_risk || {};
    // At 3 ticks the price limit can cancel entries, so a small loss may just mean fewer trades.
    const stressCell = card.stress_trades != null && card.stress_trades !== card.trades ? `${money(card.stress_net)}<br><small>${card.stress_trades} of ${card.trades} filled</small>` : money(card.stress_net);
    const verdict = card.net_profit > 0 && card.stress_trades === 0 ? 'No fills under stress' : VERDICT[card.disposition] || card.disposition;
    const worst = [risks.base, risks.stress].find((risk) => risk && risk.status !== 'SURVIVED') || risks.base;
    return `<tr><td class="name"><a href="/api/futures-research/runs/${esc(card.result_id)}" target="_blank" rel="noopener">${name}</a></td><td class="num">${card.trades}</td><td class="num">${money(card.net_profit)}</td><td class="num">${stressCell}</td><td class="num">${money(card.commission_usd)}</td><td class="num">${pf}</td><td class="num">${money(drawdown)}</td><td class="status">${esc(account(worst))}</td><td class="status">${esc(verdict)}<br><small>${esc(card.evidence.origin === 'LOCAL_REPLAY_RESULT' ? 'Local replay' : card.evidence.origin === 'VERIFIED_NATIVE_TRADINGVIEW_RESULT' ? 'Saved TradingView' : card.evidence.origin)}, exploratory</small></td></tr>`;
  }

  function summary(job) {
    const cards = job.experiments.map((e) => e.card).filter(Boolean);
    if (!cards.length) return '';
    const both = cards.filter((c) => c.net_profit > 0 && c.stress_net > 0);
    const trades = Math.max(...cards.map((c) => c.trades));
    const investigate = cards.filter((c) => c.disposition === 'INVESTIGATE_ONLY').length;
    const unfilled = cards.filter((c) => c.net_profit > 0 && c.stress_trades === 0).length;
    return `${both.length} of ${cards.length} reviewed presets ${both.length === 1 ? 'is' : 'are'} positive at both cost levels. The most active made ${trades} trades. ${unfilled ? `${unfilled} profitable at 1 tick had no fills at 3 ticks, so ${unfilled === 1 ? 'its' : 'their'} stress result is untested, not safe. ` : ''}${investigate ? `${investigate} earned further investigation` : 'None has enough evidence to pursue yet'}.`;
  }

  function draw(jobs) {
    // Guided batches only; local AI jobs stay in the All research jobs list.
    const runs = jobs.filter((job) => job.backend !== 'local_ai' && job.budget.adverse_cost_scenario && (job.experiments.length || job.id === selected));
    byId('run-results').hidden = !runs.length;
    if (!runs.length) return;
    const picker = byId('run-job');
    const options = runs.map((job) => `<option value="${job.id}">${esc(new Date((job.events[0]?.at ?? job.due) * 1000).toLocaleString())}, ${job.experiments.length} presets</option>`).join('');
    if (picker.innerHTML !== options) picker.innerHTML = options;
    if (!runs.some((job) => job.id === selected)) selected = runs[0].id;
    picker.value = selected;
    const job = runs.find((candidate) => candidate.id === selected);
    const done = job.experiments.filter((e) => e.card).length;
    const latest = job.events[job.events.length - 1];
    byId('run-state').textContent = `${STATE[job.state] || job.state}: ${done} of ${job.experiments.length} reviewed, ${Math.round(job.elapsed_seconds)} of ${job.budget.max_seconds} seconds used.${['blocked', 'failed'].includes(job.state) && latest ? ` ${latest.message}` : ''}`;
    byId('run-progress').max = job.experiments.length || 1;
    byId('run-progress').value = done;
    const finished = ['completed', 'cancelled'].includes(job.state);
    byId('run-pause').disabled = !['waiting', 'running'].includes(job.state);
    byId('run-resume').disabled = job.state !== 'paused';
    byId('run-cancel').disabled = finished;
    const report = byId('run-report');
    report.hidden = !done;
    report.href = `/api/futures-research/controller/${job.id}/report`;
    byId('run-summary').textContent = summary(job);
    byId('run-table').innerHTML = `<table><thead><tr><th>Preset</th><th class="num">Trades</th><th class="num">Net, 1 tick</th><th class="num">Net, 3 ticks</th><th class="num">Fees</th><th class="num">PF</th><th class="num">Max DD</th><th>Modeled account</th><th>Verdict</th></tr></thead><tbody>${job.experiments.map(row).join('')}</tbody></table>`;
  }

  async function refresh() {
    try {
      const status = await call('/api/futures-research/controller');
      filtersReady = Boolean(status.batch_filters);
      if (!filtersReady) byId('run-message').textContent = 'Restart the Arca service to enable this form.';
      else if (!status.worker_alive) byId('run-message').textContent = 'The research worker is offline. Runs will wait until the service is running.';
      else if (/^Restart|^The research worker/.test(byId('run-message').textContent)) byId('run-message').textContent = '';
      drawLimits();
      const serialized = JSON.stringify([selected, status.jobs]);
      if (serialized !== last) {
        last = serialized;
        draw(status.jobs);
      }
    } catch (error) {
      byId('run-message').textContent = `Research status unavailable: ${error.message}`;
    }
  }

  byId('run-form').addEventListener('change', drawLimits);
  byId('run-job').addEventListener('change', (event) => { selected = event.target.value; last = ''; refresh(); });

  byId('run-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    const objective = byId('run-objective').value.trim();
    const named = objective.match(OTHER_MARKET);
    if (named) {
      byId('run-message').textContent = `${named[1]} is not set up yet. Only MNQ presets can run, so rephrase the objective for MNQ.`;
      return;
    }
    byId('run-start').disabled = true;
    try {
      const job = await call('/api/futures-research/controller', {
        objective: /mnq/i.test(objective) ? objective : `MNQ: ${objective}`,
        approved: byId('run-approve').checked, mode: 'local_replay', max_experiments: presetCount(),
        max_seconds: SECONDS, max_memory_mb: 512, max_data_mb: 32, delay_minutes: 0, api_budget_usd: 0,
        timeframes: checked('run-tf').map(Number), families: checked('run-family'), exits: checked('run-exit'), adverse_cost_scenario: true,
      });
      byId('run-approve').checked = false;
      byId('run-message').textContent = job.state === 'blocked'
        ? 'Every selected preset was already reviewed, so nothing new ran. Choose others, or review the earlier run below.'
        : `Queued ${job.experiments.length} presets. Results appear below as each one finishes.`;
      selected = job.id;
      last = '';
      await refresh();
      byId('run-results').scrollIntoView({block: 'start', behavior: 'smooth'});
    } catch (error) {
      byId('run-message').textContent = `Not started: ${error.message}`;
      drawLimits();
    }
  });

  ['pause', 'resume', 'cancel'].forEach((action) => {
    byId(`run-${action}`).addEventListener('click', async () => {
      try {
        await call(`/api/futures-research/controller/${selected}/${action}`, {});
        last = '';
        await refresh();
      } catch (error) {
        byId('run-message').textContent = error.message;
      }
    });
  });

  call('/api/futures-research/catalog').then((result) => { catalog = result; drawLimits(); }).catch((error) => { byId('run-message').textContent = `Admitted data could not be verified: ${error.message}`; });
  drawLimits();
  refresh();
  setInterval(() => { if (!document.hidden) refresh(); }, 3000);
})();
