'use strict';

const $ = selector => document.querySelector(selector);
const $$ = selector => [...document.querySelectorAll(selector)];
const state = { ticker: 'QQQ', status: null, agents: null, installPrompt: null, agentRefreshPending: false };

function cleanTicker(value) {
  const ticker = String(value || '').trim().toUpperCase().replace(/^\$/, '');
  if (!/^[A-Z][A-Z0-9.-]{0,9}$/.test(ticker)) throw new Error('Enter a stock or ETF symbol.');
  return ticker;
}

function text(node, value) {
  if (node) node.textContent = value == null || value === '' ? 'Unavailable' : String(value);
}

function clear(node) {
  while (node?.firstChild) node.removeChild(node.firstChild);
}

function toast(message, tone = 'normal') {
  const box = $('#toast');
  text(box, message);
  box.dataset.tone = tone;
  box.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { box.hidden = true; }, 5000);
}

async function request(path, options = {}) {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 45000);
  try {
    const response = await fetch(path, { ...options, signal: controller.signal });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) {
      const error = new Error(body.message || body.detail || `Request failed (${response.status})`);
      error.payload = body;
      error.status = response.status;
      throw error;
    }
    return body;
  } catch (error) {
    if (error.name === 'AbortError') throw new Error('The local app timed out. Check the server and try again.');
    if (error instanceof TypeError) throw new Error('Cannot reach the local ARCA server.');
    throw error;
  } finally {
    clearTimeout(timeout);
  }
}

function setView(name) {
  const target = document.getElementById(name) || $('#nexus');
  $$('.view').forEach(panel => {
    const active = panel === target;
    panel.hidden = !active;
    panel.classList.toggle('active', active);
  });
  $$('.nav-item').forEach(button => {
    const active = button.dataset.view === target.id;
    button.classList.toggle('active', active);
    if (active) button.setAttribute('aria-current', 'page');
    else button.removeAttribute('aria-current');
  });
  history.replaceState(null, '', `${location.pathname}${location.search}#${target.id}`);
  target.focus({ preventScroll: true });
}

function statusTone(status) {
  const value = String(status || '').toUpperCase();
  if (/READY|PASS|VALID/.test(value) && !/NOT_READY|INVALID/.test(value)) return 'good';
  if (/FAIL|INVALID|ERROR/.test(value)) return 'bad';
  return 'warn';
}

function addList(container, values, emptyMessage) {
  clear(container);
  const rows = Array.isArray(values) ? values.filter(Boolean) : [];
  if (!rows.length) {
    const li = document.createElement('li');
    li.textContent = emptyMessage;
    container.append(li);
    return;
  }
  rows.forEach(value => {
    const li = document.createElement('li');
    li.textContent = String(value);
    container.append(li);
  });
}

function definitionList(container, rows) {
  clear(container);
  rows.forEach(([label, value]) => {
    const row = document.createElement('div');
    const dt = document.createElement('dt');
    const dd = document.createElement('dd');
    dt.textContent = label;
    dd.textContent = value;
    row.append(dt, dd);
    container.append(row);
  });
}

function providerDisplayName(provider) {
  const value = String(provider || '').toLowerCase();
  if (value.includes('gemini') || value.includes('google_genai')) return 'Gemini';
  if (value.includes('openai')) return 'OpenAI';
  if (value.includes('local') || value.includes('deterministic') || value === 'rules') return 'Rules';
  return 'AI';
}

function formatTimestamp(value) {
  if (!value) return 'Unavailable';
  const stamp = new Date(value);
  if (Number.isNaN(stamp.getTime())) return 'Unavailable';
  return new Intl.DateTimeFormat(undefined, {
    month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit', timeZoneName: 'short',
  }).format(stamp);
}

function formatScheduledTimestamp(value) {
  if (!value) return 'Unavailable';
  const stamp = new Date(value);
  if (Number.isNaN(stamp.getTime())) return 'Unavailable';
  return `${formatTimestamp(value)}${stamp.getTime() < Date.now() ? ' · due' : ''}`;
}

function shortDigest(value) {
  const digest = String(value || '');
  return digest.length >= 16 ? `${digest.slice(0, 12)}…${digest.slice(-6)}` : 'Unavailable';
}

function renderImprovementSteward(steward) {
  if (!steward || !$('#improvement-steward')) return;
  const identity = steward.identity || {};
  const cycle = steward.cycle || {};
  const engine = steward.engine_agent || {};
  const scheduler = steward.scheduler || {};
  const knowledge = steward.knowledge_state || {};
  const receipt = steward.cycle_receipt || {};
  const progress = steward.goal_progress || {};
  const approval = steward.approval_boundary || {};
  const aiCall = engine.ai_call_occurred === true && Number(engine.provider_calls || 0) > 0;
  const effectiveProvider = providerDisplayName(engine.effective_provider);
  const requestedProvider = providerDisplayName(engine.requested_provider);
  const model = engine.effective_model || engine.requested_model;

  text($('#steward-title'), `${identity.name || 'NEXUS'} · ${identity.workplace || 'Upgrade Foundry'}`);
  text($('#steward-mission'), steward.mission || 'Audit the research system and propose bounded, verifiable improvements.');
  text($('#steward-status'), String(steward.status || 'UNKNOWN').replaceAll('_', ' '));
  $('#steward-status').dataset.tone = statusTone(steward.status);
  text($('#steward-last-cycle'), formatTimestamp(cycle.last_completed_at || engine.completed_at || steward.generated_at));
  text($('#steward-mode'), aiCall ? `${effectiveProvider} AI` : 'Rules fallback');
  const providerCalls = Number(engine.provider_calls || 0);
  const providerLimit = Number(engine.max_provider_calls || 0);
  text($('#steward-budget'), providerLimit > 0
    ? `${providerCalls} / ${providerLimit} verified calls`
    : `${providerCalls} verified calls`);
  text($('#steward-next-run'), formatScheduledTimestamp(scheduler.next_scheduled_at));
  text($('#steward-goals'), `${progress.observed || 0} / ${progress.total || 0} goals observed`);
  text($('#steward-knowledge-state'), String(knowledge.validation_status || 'NOT_EVALUATED').replaceAll('_', ' '));

  const providerDetail = $('#steward-provider-detail');
  providerDetail.dataset.ai = String(aiCall);
  providerDetail.textContent = aiCall
    ? `Verified cycle receipt: ${effectiveProvider}${model ? ` · ${model}` : ''} completed ${providerCalls} bounded model call${providerCalls === 1 ? '' : 's'}.`
    : `No model call occurred in the last cycle. ${requestedProvider !== 'Rules' ? `${requestedProvider} was requested; ` : ''}${engine.fallback_reason || 'deterministic rules completed the audit.'}`;

  const jobsBox = $('#steward-jobs');
  clear(jobsBox);
  const attention = new Map((cycle.attention_jobs || []).map(row => [row.job, row.status]));
  const jobs = Array.isArray(cycle.recorded_jobs) ? cycle.recorded_jobs : [];
  if (!jobs.length) {
    const empty = document.createElement('span');
    empty.textContent = 'No completed engine work is recorded';
    jobsBox.append(empty);
  } else {
    jobs.forEach(job => {
      const item = document.createElement('span');
      const attentionState = attention.get(job);
      item.textContent = attentionState ? `${job} · ${attentionState}` : job;
      item.dataset.attention = String(Boolean(attentionState));
      jobsBox.append(item);
    });
  }

  const gaps = $('#steward-gaps');
  clear(gaps);
  const gapRows = [
    ...(Array.isArray(knowledge.gaps) ? knowledge.gaps : []),
    ...(Array.isArray(steward.evidence_gaps) ? steward.evidence_gaps : []),
  ];
  if (!gapRows.length) {
    const item = document.createElement('li');
    item.textContent = 'No saved gap entries are present in the latest receipt.';
    gaps.append(item);
  } else {
    gapRows.forEach(gap => {
      const item = document.createElement('li');
      const title = document.createElement('strong');
      const detail = document.createElement('span');
      title.textContent = gap.title || 'Unresolved gap';
      detail.textContent = gap.detail || 'No detail recorded.';
      item.append(title, detail);
      gaps.append(item);
    });
  }

  const proposals = $('#steward-proposal-list');
  clear(proposals);
  const queue = Array.isArray(steward.queue) ? steward.queue : [];
  if (!queue.length) {
    const empty = document.createElement('p');
    empty.className = 'muted';
    empty.textContent = 'No saved proposals are available.';
    proposals.append(empty);
  } else {
    queue.forEach(proposal => {
      const row = document.createElement('article');
      row.className = 'steward-proposal';
      const priority = document.createElement('span');
      priority.className = 'proposal-priority';
      priority.textContent = proposal.priority || 'P2';
      const body = document.createElement('div');
      const title = document.createElement('strong');
      const reason = document.createElement('p');
      const action = document.createElement('span');
      title.textContent = proposal.title || 'Review improvement';
      reason.textContent = proposal.reason || 'No reason recorded.';
      action.textContent = `Your decision: ${proposal.owner_action || 'Human review required.'}`;
      body.append(title, reason, action);
      row.append(priority, body);
      proposals.append(row);
    });
  }

  const receiptList = $('#steward-receipt');
  definitionList(receiptList, [
    ['Cycle owner', engine.process_owner || receipt.process_owner || 'thesisforge_engine_agent'],
    ['Scheduler role', `${scheduler.mechanism || 'External scheduler'} · wake-up only`],
    ['Codex recurring automation', (engine.codex_automation_used || receipt.codex_automation_used) ? 'Recorded — review required' : 'No'],
    ['Cycle receipt', receipt.verified ? 'Verified' : (receipt.status || 'Not verified')],
    ['Cycle digest', shortDigest(receipt.cycle_sha256)],
    ['Knowledge digest', shortDigest(receipt.knowledge_state_sha256 || knowledge.pack_sha256)],
    ['Knowledge activated', knowledge.activated ? 'Yes' : 'No — review required'],
    ['Automatic application', approval.auto_apply ? 'Enabled — review required' : 'Disabled'],
  ]);
  text($('#steward-boundary'),
    'The ARCA engine agent owns this loop. The scheduler only wakes it; Codex is not the recurring worker. '
    + 'Human approval is required before code, strategy, provider, deployment, spending, knowledge activation, or trading changes.');
}

function renderStatus(data) {
  state.status = data;
  const runtime = data.runtime || {};
  const provider = data.provider || {};
  const evidence = data.evidence || {};
  const gates = data.gate_progress || {};
  const paper = data.paper || {};
  const status = String(data.status || 'NOT_EVALUATED');

  const providerVerified = provider.available === true;
  const providerStatus = String(provider.status || 'UNKNOWN');
  const providerName = providerDisplayName(provider.provider);
  const providerConfigured = providerStatus === 'CONFIGURED_NOT_VERIFIED';
  const providerUnavailable = providerStatus === 'PROVIDER_UNAVAILABLE';
  text($('#system-state'), runtime.chat_available
    ? (providerVerified
      ? `FORGE · ${providerName} verified`
      : providerConfigured
        ? `FORGE · ${providerName} configured`
        : providerUnavailable && providerName !== 'Rules'
          ? `FORGE · ${providerName} unavailable`
          : 'FORGE · rules only')
    : 'FORGE offline');
  $('#system-state').dataset.tone = runtime.chat_available && providerVerified ? 'good' : 'warn';
  text($('#chat-runtime'), `${runtime.message || 'Runtime status unavailable'} AI provider: ${providerName} · ${providerStatus}.`);
  $('#chat-runtime').dataset.tone = runtime.chat_available && provider.available ? 'good' : 'warn';

  text($('#readiness-label'), status.replaceAll('_', ' '));
  $('#readiness-label').dataset.tone = statusTone(status);
  text($('#readiness-copy'), status === 'READY' ? `${data.ticker} passed the current research gates.` : `${data.ticker} is not cleared to advance.`);
  text($('#readiness-detail'), evidence.receipt_verified ? 'The displayed result came from a path-verified local receipt.' : 'The canonical evidence receipt is missing or did not verify.');
  text($('#gate-count'), `${gates.passed || 0} / ${gates.total || 0}`);
  addList($('#next-actions'), data.next_actions, 'No verified next action is available.');
  definitionList($('#systems-list'), [
    ['FORGE runtime', runtime.status || 'UNKNOWN'],
    ['AI provider', `${providerName} · ${providerStatus}`],
    ['Paper research', paper.status || 'NOT_REGISTERED'],
    ['Improvement steward', (data.steward || {}).status || 'UNKNOWN'],
  ]);
  renderImprovementSteward(data.steward || {});

  const paperBox = $('#paper-status');
  clear(paperBox);
  const paperLines = [
    ['Status', paper.status || 'NOT_REGISTERED'],
    ['Valid ledgers', paper.valid_ledgers ?? 0],
    ['Invalid ledgers', paper.invalid_ledgers ?? 0],
    ['Boundary', paper.qualification_blocker || 'No paper qualification is available.'],
  ];
  const dl = document.createElement('dl');
  dl.className = 'compact-list';
  definitionList(dl, paperLines);
  paperBox.append(dl);

  text($('#receipt-state'), evidence.receipt_verified ? 'Verified' : 'Not verified');
  text($('#flow-state'), evidence.order_flow_status || 'NOT_EVALUATED');
  text($('#prospective-state'), evidence.prospective_status || 'NOT_EVALUATED');
  text($('#evidence-ticker'), data.ticker);
  addList($('#limitations'), evidence.limitations, 'No canonical limitation list is available.');

  const sources = $('#source-receipts');
  clear(sources);
  const sourceRows = Array.isArray(evidence.sources) ? evidence.sources : [];
  if (!sourceRows.length) {
    const empty = document.createElement('p');
    empty.textContent = 'No verified source receipts are available.';
    sources.append(empty);
  } else {
    sourceRows.forEach(source => {
      const row = document.createElement('div');
      row.className = 'source-row';
      const path = document.createElement('strong');
      const verification = document.createElement('span');
      const hash = document.createElement('span');
      path.textContent = source.path || 'Unknown source';
      verification.textContent = source.verification || 'Verification not recorded';
      hash.textContent = source.sha256 ? `SHA-256 ${source.sha256}` : 'No source digest';
      row.append(path, verification, hash);
      sources.append(row);
    });
  }

  const authority = $('#authority-list');
  clear(authority);
  const grid = document.createElement('div');
  grid.className = 'authority-grid';
  Object.entries(data.authority || {}).forEach(([key, value]) => {
    const row = document.createElement('div');
    row.className = 'authority-row';
    const label = document.createElement('span');
    const outcome = document.createElement('strong');
    label.textContent = key.replaceAll('_', ' ');
    outcome.textContent = value ? 'Yes' : 'No';
    row.append(label, outcome);
    grid.append(row);
  });
  authority.append(grid);
}

function workingStatus(value) {
  return ['working', 'running', 'active'].includes(String(value || '').toLowerCase());
}

function renderAgents(data) {
  state.agents = data;
  if (data.steward) renderImprovementSteward(data.steward);
  const counts = data.counts || {};
  text($('#agent-total'), counts.registered ?? 0);
  text($('#agent-working'), counts.working ?? 0);
  text($('#job-queued'), counts.queued_jobs ?? 0);
  text($('#village-truth'), data.truth_note || 'No runtime statement is available.');
  $('#village-truth').dataset.tone = data.runtime?.available ? 'good' : 'warn';

  const village = $('#agent-village');
  clear(village);
  const agents = Array.isArray(data.agents) ? data.agents : [];
  const departments = Array.isArray(data.departments) ? data.departments : [];
  const activeAgents = agents.filter(agent => workingStatus(agent.status) && agent.activity_verified === true);
  if (!activeAgents.length && departments.length) {
    departments.forEach(department => {
      const card = document.createElement('article');
      card.className = 'agent-card';
      card.dataset.working = 'false';
      const head = document.createElement('div');
      head.className = 'agent-head';
      const orb = document.createElement('div');
      orb.className = 'agent-orb';
      orb.setAttribute('aria-hidden', 'true');
      orb.textContent = String(department.name || 'D').slice(0, 1).toUpperCase();
      const identity = document.createElement('div');
      const name = document.createElement('h3');
      const meta = document.createElement('div');
      meta.className = 'department';
      name.textContent = department.name || 'Research department';
      meta.textContent = `${department.registered || 0} registered roles`;
      identity.append(name, meta);
      head.append(orb, identity);
      const role = document.createElement('p');
      role.className = 'agent-role';
      role.textContent = 'Department facility · select FORGE to start bounded work.';
      const status = document.createElement('span');
      status.className = 'agent-status';
      status.textContent = 'registered · activity unverified';
      card.append(head, role, status);
      village.append(card);
    });
  } else if (!activeAgents.length) {
    const empty = document.createElement('div');
    empty.className = 'empty-state';
    empty.textContent = 'No orchestration snapshot is connected. The village will remain still instead of inventing agent activity.';
    village.append(empty);
  } else {
    activeAgents.forEach(agent => {
      const card = document.createElement('article');
      card.className = 'agent-card';
      const working = workingStatus(agent.status) && agent.activity_verified === true;
      card.dataset.working = String(working);
      const head = document.createElement('div');
      head.className = 'agent-head';
      const orb = document.createElement('div');
      orb.className = 'agent-orb';
      orb.setAttribute('aria-hidden', 'true');
      orb.textContent = String(agent.name || 'A').slice(0, 1).toUpperCase();
      const identity = document.createElement('div');
      const name = document.createElement('h3');
      const department = document.createElement('div');
      department.className = 'department';
      name.textContent = agent.name || 'Specialist';
      department.textContent = agent.department || 'Research';
      identity.append(name, department);
      head.append(orb, identity);
      const role = document.createElement('p');
      role.className = 'agent-role';
      role.textContent = agent.current_job || agent.role || 'No active assignment';
      const status = document.createElement('span');
      status.className = 'agent-status';
      status.textContent = working ? `${agent.status} · verified` : agent.status || 'registered';
      card.append(head, role, status);
      village.append(card);
    });
  }

  const roster = $('#agent-roster');
  clear(roster);
  if (!agents.length) {
    const empty = document.createElement('p');
    empty.textContent = 'No validated role catalog is connected.';
    roster.append(empty);
  } else {
    agents.forEach(agent => {
      const row = document.createElement('div');
      row.className = 'roster-row';
      const identity = document.createElement('div');
      const name = document.createElement('strong');
      const role = document.createElement('span');
      const stateLabel = document.createElement('span');
      name.textContent = agent.name || 'Specialist';
      role.textContent = `${agent.department || 'Research'} · ${agent.role || 'Research specialist'}`;
      stateLabel.textContent = agent.status || 'registered';
      identity.append(name, role);
      row.append(identity, stateLabel);
      roster.append(row);
    });
  }

  const jobsBox = $('#jobs-list');
  clear(jobsBox);
  const jobs = Array.isArray(data.jobs) ? data.jobs : [];
  if (!jobs.length) {
    const empty = document.createElement('div');
    empty.className = 'empty-state';
    empty.textContent = 'No runtime jobs are recorded.';
    jobsBox.append(empty);
  } else {
    jobs.forEach(job => {
      const row = document.createElement('article');
      row.className = 'job-row';
      const content = document.createElement('div');
      const title = document.createElement('strong');
      const meta = document.createElement('p');
      title.textContent = job.title || 'Untitled job';
      meta.textContent = `${job.agent || 'Unassigned'}${job.updated_at ? ` · ${job.updated_at}` : ''}`;
      content.append(title, meta);
      const badge = document.createElement('span');
      badge.className = 'agent-status';
      badge.textContent = job.status || 'queued';
      row.append(content, badge);
      jobsBox.append(row);
    });
  }
}

async function loadApp() {
  const query = encodeURIComponent(state.ticker);
  const results = await Promise.allSettled([
    request(`/api/standalone/status?ticker=${query}`),
    request('/api/standalone/agents'),
  ]);
  if (results[0].status === 'fulfilled') renderStatus(results[0].value);
  else {
    text($('#system-state'), 'Local API unavailable');
    $('#system-state').dataset.tone = 'bad';
    text($('#chat-runtime'), results[0].reason.message);
    $('#chat-runtime').dataset.tone = 'warn';
    toast(results[0].reason.message, 'bad');
  }
  if (results[1].status === 'fulfilled') renderAgents(results[1].value);
  else {
    renderAgents({ agents: [], jobs: [], counts: {}, runtime: { available: false }, truth_note: results[1].reason.message });
  }
}

async function refreshVillage() {
  if (state.agentRefreshPending || document.hidden || $('#village').hidden) return;
  state.agentRefreshPending = true;
  try {
    renderAgents(await request('/api/standalone/agents'));
  } catch (error) {
    text($('#village-truth'), error.message);
    $('#village-truth').dataset.tone = 'warn';
  } finally {
    state.agentRefreshPending = false;
  }
}

function addMessage(sender, message, kind) {
  const row = document.createElement('article');
  row.className = `message ${kind === 'user' ? 'user-message' : 'nexus-message'}`;
  const avatar = document.createElement('div');
  avatar.className = 'avatar';
  avatar.setAttribute('aria-hidden', 'true');
  if (kind === 'user') {
    avatar.textContent = 'Y';
  } else {
    avatar.classList.add('forge-avatar');
    const image = document.createElement('img');
    image.src = '/static/forge-vp-avatar.png';
    image.alt = '';
    image.width = 34;
    image.height = 34;
    avatar.append(image);
  }
  const body = document.createElement('div');
  const name = document.createElement('strong');
  const copy = document.createElement('p');
  name.textContent = sender;
  copy.textContent = message;
  body.append(name, copy);
  row.append(avatar, body);
  $('#conversation').append(row);
  row.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  return row;
}

async function askNexus(question) {
  const submit = $('#chat-form button');
  submit.disabled = true;
  addMessage('YOU', question, 'user');
  const pending = addMessage('FORGE', 'Working through the orchestration runtime…', 'nexus');
  try {
    const response = await request('/api/standalone/chat', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-ThesisForge-Request': '1' },
      body: JSON.stringify({ ticker: state.ticker, question }),
    });
    pending.querySelector('strong').textContent = response.ai_call_occurred
      ? `FORGE · ${providerDisplayName(response.provider)}`
      : 'FORGE · RULES ONLY';
    pending.querySelector('p').textContent = response.ai_call_occurred
      ? response.answer
      : `No model call occurred. ${response.answer}`;
  } catch (error) {
    pending.querySelector('p').textContent = error.payload?.message || error.message;
    pending.dataset.error = 'true';
    toast('FORGE is unavailable; no response was simulated.', 'bad');
  } finally {
    submit.disabled = false;
  }
}

async function applyTicker() {
  try {
    state.ticker = cleanTicker($('#ticker').value);
    $('#ticker').value = state.ticker;
    const params = new URLSearchParams(location.search);
    params.set('ticker', state.ticker);
    history.replaceState(null, '', `${location.pathname}?${params}${location.hash}`);
    await loadApp();
  } catch (error) {
    toast(error.message, 'bad');
  }
}

function bindEvents() {
  $$('.nav-item').forEach(button => button.addEventListener('click', () => setView(button.dataset.view)));
  $$('.refresh').forEach(button => button.addEventListener('click', () => loadApp().catch(error => toast(error.message, 'bad'))));
  $('#ticker-apply').addEventListener('click', applyTicker);
  $('#ticker').addEventListener('keydown', event => { if (event.key === 'Enter') applyTicker(); });
  $$('[data-prompt]').forEach(button => button.addEventListener('click', () => {
    $('#question').value = button.dataset.prompt;
    $('#question').focus();
  }));
  $('#chat-form').addEventListener('submit', async event => {
    event.preventDefault();
    const input = $('#question');
    const question = input.value.trim();
    if (!question) return;
    input.value = '';
    await askNexus(question);
  });
  $('#install-app').addEventListener('click', async () => {
    if (!state.installPrompt) return;
    state.installPrompt.prompt();
    await state.installPrompt.userChoice;
    state.installPrompt = null;
    $('#install-app').hidden = true;
  });
  window.addEventListener('beforeinstallprompt', event => {
    event.preventDefault();
    state.installPrompt = event;
    $('#install-app').hidden = false;
  });
}

async function boot() {
  const params = new URLSearchParams(location.search);
  try { state.ticker = cleanTicker(params.get('ticker') || 'QQQ'); } catch { state.ticker = 'QQQ'; }
  $('#ticker').value = state.ticker;
  bindEvents();
  setView(location.hash.slice(1) || 'nexus');
  if ('serviceWorker' in navigator) {
    const registrations = await navigator.serviceWorker.getRegistrations().catch(() => []);
    await Promise.all(registrations.map(registration => {
      const worker = registration.active || registration.waiting || registration.installing;
      const workerPath = worker ? new URL(worker.scriptURL).pathname : '';
      const scopePath = new URL(registration.scope).pathname;
      return workerPath === '/service-worker.js' && scopePath === '/'
        ? registration.unregister()
        : Promise.resolve(false);
    }));
    navigator.serviceWorker.register('/service-worker.js', { scope: '/app' }).catch(() => {
      toast('Installable offline shell is unavailable in this browser.', 'bad');
    });
  }
  await loadApp();
  window.setInterval(refreshVillage, 8000);
}

boot().catch(error => toast(error.message, 'bad'));
