/* Replay page. Holds no strategy logic. It draws what the server has released so far. */
(function () {
  "use strict";
  const API = "/api/futures-research/replay";
  const LW = window.LightweightCharts;
  const $ = (id) => document.getElementById(id);
  const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  const COLORS = { gain: css("--gain"), loss: css("--loss"), gold: css("--gold"), blue: css("--stress"), ink: css("--ink-2"), faint: css("--ink-3"), grid: css("--grid"), line: css("--line") };
  const OUTCOME = {
    FILLED: "Filled", ORDER_SUBMITTED: "Order sent", ROLL_SESSION_EXCLUDED: "Skipped: contract roll session", ACCOUNT_CLOSED: "Skipped: account limit reached",
    POSITION_OPEN: "Skipped: position open", DAILY_TRADE_CAP: "Skipped: two trades today", DAILY_RISK_LOCK: "Skipped: daily loss lock",
    NONPOSITIVE_STOP_DISTANCE: "Skipped: stop on wrong side", RISK_OR_LIQUIDITY_CAP: "Skipped: stop too wide for $250 risk", LIQUIDITY_CAP_REJECTED: "Skipped: size over 1% of bar volume",
    GAP_INVALIDATED_STOP: "Cancelled: open beyond stop", IOC_PRICE_LIMIT_NOT_FILLED: "Cancelled: open beyond limit", ENTRY_BAR_MISSING: "Cancelled: no next minute", DATA_GAP_SESSION_BLOCKED: "Skipped: data gap today",
  };
  const FLAG = { AMBIGUOUS_STOP_TARGET_SAME_MINUTE: "Stop and target in one minute", TARGET_TOUCHED_NOT_TRADED_THROUGH: "Target touched, not traded through", EXIT_IN_ENTRY_MINUTE: "Exit in entry minute", EXIT_DATA_MISSING: "Exit data missing" };

  const S = { catalog: null, id: null, setup: null, context: { minutes: [], bars: [] }, minutes: [], events: [], equity: [], trades: [], decisions: [], state: null, progress: null, done: false, playing: false, busy: false, chosen: null, uncertain: [] };
  let chart, candles, volume, ema20, ema50, markers, equityChart, equityLine, lines = [], lastLinesKey = "", shown = [], logBuffer = [];

  const when = (iso) => Date.parse(iso.slice(0, 19) + "Z") / 1000; // Wall-clock New York time, as the chart's axis shows it.
  const hhmm = (iso) => iso ? iso.slice(11, 16) : "—";
  const money = (v) => v === null || v === undefined ? "—" : (v < 0 ? "-$" : "$") + Math.abs(v).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const px = (v) => v === null || v === undefined ? "—" : Number(v).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const side = (d) => d === 1 ? "Long" : d === -1 ? "Short" : "—";

  function say(text, bad) { const s = $("status"); s.textContent = text; s.classList.toggle("bad", !!bad); }
  async function call(path, body) {
    const options = body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json", "X-ThesisForge-Request": "1" }, body: JSON.stringify(body) };
    const response = await fetch(API + path, options);
    if (!response.ok) {
      let detail = response.statusText;
      try {
        const body = (await response.json()).detail;
        detail = typeof body === "string" ? body : Array.isArray(body) ? "The request was refused: " + body.map((row) => row.msg).join("; ") : detail;
      } catch (_) { /* keep the status text */ }
      throw new Error(detail);
    }
    return response.json();
  }
  function facts(el, rows) {
    el.replaceChildren(...rows.flatMap(([k, v, cls]) => {
      const dt = document.createElement("dt"); dt.textContent = k;
      const dd = document.createElement("dd"); dd.textContent = v; if (cls) dd.className = cls;
      return [dt, dd];
    }));
  }

  // Setup
  function fillPresets() {
    const label = { OR_RETEST: "Opening-range retest", TREND_PULLBACK: "Trend pullback", STRUCTURE_RECLAIM: "Structure reclaim" };
    $("preset").replaceChildren(...S.catalog.presets.map((p) => new Option(`${label[p.family]}, ${p.timeframe}m entry, ${p.exit}`, p.id)));
    const start = S.catalog.presets.find((p) => p.family === "TREND_PULLBACK" && p.timeframe === 15 && p.exit === "2R");
    if (start) $("preset").value = start.id;
    fillSessions(true);
  }
  function fillSessions(pickFirstTraded) {
    const preset = S.catalog.presets.find((p) => p.id === $("preset").value);
    const data = S.catalog.dataset;
    const traded = new Set(preset.saved_trade_sessions);
    const keep = $("session").value;
    $("session").replaceChildren(...data.evaluation_sessions.map((day) => {
      const notes = [traded.has(day) ? "traded in saved run" : "", data.roll_sessions.includes(day) ? "roll, no trades" : ""].filter(Boolean).join(", ");
      return new Option(day + (notes ? ` · ${notes}` : ""), day);
    }));
    $("session").value = pickFirstTraded && preset.saved_trade_sessions.length ? preset.saved_trade_sessions[0] : keep || data.evaluation_sessions[0];
    if (!$("session").value) $("session").value = data.evaluation_sessions[0];
    showContract();
  }
  function showContract() { $("contract").value = S.catalog.dataset.session_contracts[$("session").value] || ""; }

  // Chart
  function buildCharts() {
    if (chart) { chart.remove(); equityChart.remove(); }
    const base = { autoSize: true, layout: { background: { type: "solid", color: "transparent" }, textColor: COLORS.ink, fontSize: 11, panes: { separatorColor: COLORS.line } }, grid: { vertLines: { color: COLORS.grid }, horzLines: { color: COLORS.grid } }, rightPriceScale: { borderColor: COLORS.line }, timeScale: { borderColor: COLORS.line, timeVisible: true, secondsVisible: false, rightOffset: 6 }, crosshair: { mode: 0 } };
    chart = LW.createChart($("chart"), base);
    candles = chart.addSeries(LW.CandlestickSeries, { upColor: COLORS.gain, downColor: COLORS.loss, wickUpColor: COLORS.gain, wickDownColor: COLORS.loss, borderVisible: false, priceFormat: { type: "price", precision: 2, minMove: 0.25 } });
    ema20 = chart.addSeries(LW.LineSeries, { color: COLORS.gold, lineWidth: 1, priceLineVisible: false, lastValueVisible: false, title: "EMA20" });
    ema50 = chart.addSeries(LW.LineSeries, { color: COLORS.blue, lineWidth: 1, priceLineVisible: false, lastValueVisible: false, title: "EMA50" });
    volume = chart.addSeries(LW.HistogramSeries, { color: COLORS.faint, priceFormat: { type: "volume" }, priceLineVisible: false, lastValueVisible: false }, 1);
    chart.panes()[1].setHeight(90);
    markers = LW.createSeriesMarkers(candles, []);
    equityChart = LW.createChart($("equity-chart"), { ...base, timeScale: { ...base.timeScale, rightOffset: 2 } });
    equityLine = equityChart.addSeries(LW.LineSeries, { color: COLORS.gold, lineWidth: 2, priceLineVisible: false, priceFormat: { type: "price", precision: 2, minMove: 0.01 } });
    lines = []; lastLinesKey = "";
  }
  const displayTf = () => Number($("display").value);
  function bucket(t, tf) { const open = Math.floor(t / 86400) * 86400 + 570 * 60; return open + Math.floor((t - open) / (tf * 60)) * tf * 60; }
  function merge(rows, m, tf) {
    const time = bucket(m.t, tf);
    const last = rows[rows.length - 1];
    if (last && last.time === time) {
      last.high = Math.max(last.high, m.h); last.low = Math.min(last.low, m.l); last.close = m.c; last.volume += m.v;
    } else {
      rows.push({ time, open: m.o, high: m.h, low: m.l, close: m.c, volume: m.v });
    }
    return rows[rows.length - 1];
  }
  const volBar = (c) => ({ time: c.time, value: c.volume, color: c.close >= c.open ? "rgba(63,166,107,.45)" : "rgba(210,90,80,.45)" });
  const emaOnGrid = () => S.setup.preset.tf % displayTf() === 0;
  function emaPoint(e, key) { return { time: when(e.end) - displayTf() * 60, value: e[key] }; }
  function redraw() {
    shown = [];
    for (const m of S.context.minutes) merge(shown, m, displayTf());
    for (const m of S.minutes) merge(shown, m, displayTf());
    candles.setData(shown.map((c) => ({ time: c.time, open: c.open, high: c.high, low: c.low, close: c.close })));
    volume.setData(shown.map(volBar));
    const tf = S.setup.preset.tf;
    const bars = S.context.bars.concat(S.events.filter((e) => e.type === "BAR_CLOSED" && e.tf === tf));
    ema20.setData(emaOnGrid() ? bars.map((e) => emaPoint(e, "ema20")) : []);
    ema50.setData(emaOnGrid() ? bars.map((e) => emaPoint(e, "ema50")) : []);
    equityLine.setData(S.equity.map((e) => ({ time: e.t, value: e.equity })));
    $("chart-note").textContent = (emaOnGrid() ? `EMAs are the ${tf}-minute values the rules use, drawn when each bar completes.` : `EMAs hidden on this chart. The rules use ${tf}-minute values, which do not fit a ${displayTf()}-minute grid.`) + " The last candle on a chart above 1m is still forming and holds only minutes already elapsed. Times are New York.";
    refreshMarks();
    focusLatest();
  }
  function focusLatest() {
    const n = shown.length;
    const span = { 1: 150, 5: 90, 15: 60, 60: 30 }[displayTf()];
    if (n) chart.timeScale().setVisibleLogicalRange({ from: n - span, to: n + 6 });
    if (S.equity.length) equityChart.timeScale().fitContent();
  }
  function applyMinutes(rows) {
    const tf = displayTf();
    for (const m of rows) {
      const c = merge(shown, m, tf);
      candles.update({ time: c.time, open: c.open, high: c.high, low: c.low, close: c.close });
      volume.update(volBar(c));
    }
  }
  function applyEvents(rows) {
    const tf = S.setup.preset.tf;
    if (!emaOnGrid()) return;
    for (const e of rows) {
      if (e.type === "BAR_CLOSED" && e.tf === tf) { ema20.update(emaPoint(e, "ema20")); ema50.update(emaPoint(e, "ema50")); }
    }
  }
  function refreshMarks() {
    const tf = displayTf(), list = [];
    const put = (t, mark) => list.push({ time: bucket(t, tf), ...mark });
    const first = shown.length ? shown[0].time : Infinity;
    const label = (t) => t.direction === 1 ? "Long" : "Short";
    for (const t of S.trades) {
      if (when(t.exit_time) < first) continue;
      const up = t.direction === 1;
      put(when(t.entry_time), { position: up ? "belowBar" : "aboveBar", shape: up ? "arrowUp" : "arrowDown", color: up ? COLORS.gain : COLORS.loss, text: `${label(t)} ${t.quantity} @ ${px(t.entry)}` });
      put(when(t.exit_time), { position: up ? "aboveBar" : "belowBar", shape: "square", color: COLORS.gold, text: `${t.exit_reason.replace(/_/g, " ")} ${money(t.net_pnl)}` });
    }
    const p = S.state && S.state.position;
    if (p) { const up = p.direction === 1; put(when(p.entry_time), { position: up ? "belowBar" : "aboveBar", shape: up ? "arrowUp" : "arrowDown", color: up ? COLORS.gain : COLORS.loss, text: `${up ? "Long" : "Short"} ${p.quantity} @ ${px(p.entry)}` }); }
    for (const d of S.decisions) {
      if (d.disposition === "FILLED" || d.disposition === "ORDER_SUBMITTED") continue;
      put(when(d.signal_time) - 60, { position: d.direction === 1 ? "belowBar" : "aboveBar", shape: "circle", color: COLORS.faint, text: "No trade" });
    }
    list.sort((a, b) => a.time - b.time);
    markers.setMarkers(list);
    const structure = S.state && S.state.structure;
    const key = JSON.stringify([p && [p.entry, p.stop, p.target], structure && [structure.support, structure.resistance]]);
    if (key === lastLinesKey) return;
    lastLinesKey = key;
    lines.forEach((l) => candles.removePriceLine(l)); lines = [];
    const add = (price, color, title, style) => { if (price !== null && price !== undefined) lines.push(candles.createPriceLine({ price, color, title, lineStyle: style, lineWidth: 1, axisLabelVisible: true })); };
    if (structure) { add(structure.support, COLORS.faint, "Support", 3); add(structure.resistance, COLORS.faint, "Resistance", 3); }
    if (p) { add(p.entry, COLORS.ink, "Entry", 0); add(p.stop, COLORS.loss, "Stop", 2); add(p.target, COLORS.gain, "Target", 2); }
  }

  // Panels
  function drawPanels() {
    const s = S.state, a = s.account, p = s.position, h = s.hour, st = s.structure;
    const open = S.progress.minute > 0;
    $("clock").textContent = open ? hhmm(s.clock_et) + " ET" : "09:30 ET";
    $("clock-note").textContent = `${S.setup.session} · minute ${S.progress.minute} of ${S.progress.total}${S.done ? " · session complete" : ""}`;
    $("timeline-fill").style.width = (100 * S.progress.minute / S.progress.total) + "%";
    facts($("position"), p ? [["Side", side(p.direction), p.direction === 1 ? "up" : "down"], ["Quantity", p.quantity], ["Entry", `${px(p.entry)} at ${hhmm(p.entry_time)}`], ["Stop", px(p.stop)], ["Target", px(p.target)], ["Open net, last close", money(p.unrealized_net), p.unrealized_net >= 0 ? "up" : "down"]]
      : s.pending_order ? [["Order", `${side(s.pending_order.direction)} ${s.pending_order.quantity}, next minute's open`], ["Limit", px(s.pending_order.limit)], ["Stop", px(s.pending_order.stop)]] : [["State", "Flat"]]);
    facts($("account"), [["Closed net", money(s.closed_net), s.closed_net >= 0 ? "up" : "down"], ["Session net", money(s.session_net), s.session_net >= 0 ? "up" : "down"], ["Trades today", `${s.trades_today} of 2`], ["Trades in total", s.trades_total], ["Status", a.status], ["Loss floor", money(a.floor)], ["Daily floor", money(a.daily_floor)]]);
    facts($("hour"), h ? [["Completed at", hhmm(h.source_end) + " ET, " + h.source_end.slice(0, 10)], ["Close", px(h.close)], ["EMA20", px(h.ema20)], ["EMA50", px(h.ema50)], ["Trend", h.warmup ? "Warm-up" : h.trend === 1 ? "Up" : h.trend === -1 ? "Down" : "None", h.trend === 1 ? "up" : h.trend === -1 ? "down" : ""]] : [["State", "None yet"]]);
    facts($("structure"), st ? [["Completed at", hhmm(st.source_end) + " ET"], ["Support", px(st.support)], ["Resistance", px(st.resistance)], ["Long structure", st.structure_long ? "Yes" : "No"], ["Short structure", st.structure_short ? "Yes" : "No"]] : [["State", "None yet"]]);
    facts($("evidence"), [["Preset", S.setup.preset.id], ["Dataset", S.catalog.dataset.id], ["Dataset hash", S.catalog.dataset.sha256.slice(0, 16) + "…", "hash"], ["Execution model", S.catalog.execution_model], ["Events so far", s.events], ["Evidence chain", s.chain_hash.slice(0, 24) + "…", "hash"], ["Warm-up to session open", S.setup.prepare_seconds + " s"]]);
    $("export-json").href = `${API}/sessions/${S.id}/report.json`;
    $("export-csv").href = `${API}/sessions/${S.id}/trades.csv`;
    $("play").textContent = S.playing ? "Pause" : "Play";
    for (const id of ["step-minute", "step-bar", "step-event"]) $(id).disabled = S.done || S.playing;
    $("play").disabled = S.done;
    drawDecisions(); drawTrades();
  }
  function cell(row, text, cls) { const td = document.createElement("td"); td.textContent = text; if (cls) td.className = cls; row.append(td); }
  function drawDecisions() {
    const body = $("decisions");
    if (!S.decisions.length) { body.innerHTML = '<tr><td colspan="7" class="empty">No signal has fired yet this session.</td></tr>'; return; }
    body.replaceChildren(...S.decisions.map((d) => {
      const row = document.createElement("tr");
      cell(row, hhmm(d.signal_time)); cell(row, side(d.direction), d.direction === 1 ? "up" : "down"); cell(row, px(d.signal_close)); cell(row, px(d.stop)); cell(row, px(d.limit)); cell(row, d.planned_quantity ?? "—"); cell(row, OUTCOME[d.disposition] || d.disposition);
      return row;
    }));
  }
  function drawTrades() {
    const body = $("trades");
    if (!S.trades.length) { body.innerHTML = '<tr><td colspan="11" class="empty">This preset has made no trade up to the clock.</td></tr>'; return; }
    body.replaceChildren(...S.trades.map((t, i) => {
      const row = document.createElement("tr");
      row.className = "pick" + (t.session === S.setup.session ? " today" : "") + (S.chosen === i ? " chosen" : "");
      row.tabIndex = 0;
      row.onclick = () => chooseTrade(i);
      row.onkeydown = (e) => { if (e.key === "Enter") chooseTrade(i); };
      cell(row, t.session); cell(row, side(t.direction), t.direction === 1 ? "up" : "down"); cell(row, px(t.entry)); cell(row, px(t.initial_stop)); cell(row, px(t.target)); cell(row, px(t.exit)); cell(row, t.exit_reason.replace(/_/g, " ")); cell(row, t.quantity); cell(row, money(t.net_pnl), t.net_pnl >= 0 ? "up" : "down"); cell(row, t.net_r.toFixed(2)); cell(row, t.uncertainty.length ? `${t.uncertainty.length} uncertain` : "—");
      return row;
    }));
  }
  function chooseTrade(i) {
    S.chosen = i; const t = S.trades[i]; const box = $("trade-detail"); box.hidden = false; drawTrades();
    const h = document.createElement("h3"); h.textContent = `${side(t.direction)} ${t.contract}, ${t.session}`;
    const dl = document.createElement("dl"); dl.className = "facts";
    facts(dl, [["Signal bar ended", hhmm(t.signal_time)], ["Entry fill", `${px(t.entry)} at ${hhmm(t.entry_time)} open`], ["Initial stop", px(t.initial_stop)], ["Target", px(t.target)], ["Exit", `${px(t.exit)} in the ${hhmm(t.exit_time)} minute`], ["Exit reason", t.exit_reason.replace(/_/g, " ")], ["Quantity", t.quantity], ["Planned risk", money(t.initial_risk_usd)], ["Gross", money(t.gross_pnl)], ["Fees", money(t.fees)], ["Net", money(t.net_pnl)], ["Net R", t.net_r.toFixed(2)], ["Best excursion while open, bounds", `${px(t.mfe_lower_points)} to ${px(t.mfe_upper_points)} pts`], ["Worst excursion while open, at least", `${px(t.mae_lower_points)} pts`], ["Cumulative net", money(t.cumulative_net)]]);
    const notes = t.uncertainty.map((u) => { const p = document.createElement("p"); p.className = "cap"; p.textContent = `${FLAG[u.code] || u.code} (${hhmm(u.time)}): ${u.note}`; return p; });
    if (!notes.length) { const p = document.createElement("p"); p.className = "cap"; p.textContent = "No execution flag on this trade. It still rests on one-minute bars, so its intrabar path is unknown."; notes.push(p); }
    box.replaceChildren(h, dl, ...notes);
    const target = bucket(when(t.entry_time), displayTf());
    const index = shown.findIndex((c) => c.time >= target);
    if (index >= 0) chart.timeScale().setVisibleLogicalRange({ from: index - 40, to: index + 80 });
  }
  function drawRule(e) {
    const box = $("rule");
    const result = { SIGNAL: "Signal", FILTERED: "Setup seen, filtered out", NO_SETUP: "No setup" }[e.result];
    const head = document.createElement("p"); head.className = "rule-result"; head.textContent = `${hhmm(e.bar_start)} to ${hhmm(e.bar_end)} bar: ${result}`;
    const checks = e.checks.map((c) => { const d = document.createElement("div"); d.className = "rule-check " + (c.pass ? "pass" : "fail"); const m = document.createElement("span"); m.textContent = c.pass ? "✓" : "–"; const t = document.createElement("div"); t.textContent = c.rule; const s = document.createElement("small"); s.textContent = c.detail; d.append(m, t, s); return d; });
    const blockers = e.blockers.map((b) => { const p = document.createElement("p"); p.className = "cap"; p.textContent = "Blocked: " + b; return p; });
    const source = document.createElement("p"); source.className = "cap"; source.textContent = `Hourly bar used: ${hhmm(e.hour_source_end)}. 15-minute bar used: ${hhmm(e.structure_source_end)}.`;
    box.replaceChildren(head, ...checks, ...blockers, source);
  }
  function logLine(e) {
    const skip = ["seq", "at", "type", "checks", "source_end_utc", "bar_start_utc", "bar_end_utc", "hour_source_end_utc", "structure_source_end_utc"];
    const rest = Object.entries(e).filter(([k, v]) => !skip.includes(k) && v !== null).map(([k, v]) => `${k}=${typeof v === "number" ? +v.toFixed(4) : Array.isArray(v) ? v.join("|") : v}`).join(" ");
    const d = document.createElement("div"); const b = document.createElement("b"); b.textContent = e.type;
    d.append(`${hhmm(e.at)} `, b, ` ${rest}`);
    return d;
  }
  function drawLog() {
    const withBars = $("log-bars").checked;
    const rows = S.events.filter((e) => withBars || !["BAR_CLOSED", "HTF_UPDATE"].includes(e.type)).slice(-400);
    $("log").replaceChildren(...rows.map(logLine));
    $("log").scrollTop = $("log").scrollHeight;
  }
  function addTicks(rows) {
    for (const e of rows) {
      const kind = { ORDER_FILLED: "fill-event", POSITION_EXIT: "exit-event", EXECUTION_UNCERTAIN: "uncertain-event", SIGNAL: "" }[e.type];
      if (kind === undefined) continue;
      const i = document.createElement("i"); i.className = kind; i.title = `${hhmm(e.at)} ${e.type.replace(/_/g, " ")}`;
      const minutes = (when(e.at) - (Math.floor(when(e.at) / 86400) * 86400 + 570 * 60)) / 60;
      i.style.left = (100 * minutes / 390) + "%";
      $("timeline-ticks").append(i);
    }
  }
  function drawUncertain() {
    const rows = S.events.filter((e) => e.type === "EXECUTION_UNCERTAIN" || e.type === "DATA_GAP");
    $("panel-uncertain").hidden = !rows.length;
    $("uncertain").replaceChildren(...rows.slice(-4).map((e) => { const p = document.createElement("p"); const b = document.createElement("b"); b.textContent = `${hhmm(e.at)} ${FLAG[e.code] || e.type}. `; p.append(b, e.note); return p; }));
  }

  // Applying server state
  function take(view) {
    S.state = view.state; S.progress = view.progress; S.done = view.done; S.trades = view.trades; S.decisions = view.decisions;
    if (view.minutes.length) { S.minutes.push(...view.minutes); }
    if (view.events.length) { S.events.push(...view.events); }
    if (view.equity.length) { S.equity.push(...view.equity); }
    applyMinutes(view.minutes);
    applyEvents(view.events);
    for (const e of view.equity) equityLine.update({ time: e.t, value: e.equity });
    const rules = view.events.filter((e) => e.type === "RULE_EVAL");
    if (rules.length) drawRule(rules[rules.length - 1]);
    addTicks(view.events);
    if (view.events.some((e) => !["BAR_CLOSED", "HTF_UPDATE"].includes(e.type)) || $("log-bars").checked) drawLog();
    drawUncertain();
    refreshMarks();
    drawPanels();
    if (S.done && S.playing) stop();
    if (S.done) say(`Session complete. Trades today: ${S.state.trades_today}. Session net ${money(S.state.session_net)}. Development result only.`);
    if (view.minutes.length) keepInView();
  }
  function keepInView() {
    const scale = chart.timeScale(), range = scale.getVisibleLogicalRange();
    if (range && shown.length - 1 > range.to - 3) scale.scrollToRealTime();
    if (S.equity.length) equityChart.timeScale().fitContent();
  }
  function begin(first, keepDisplay) {
    Object.assign(S, { id: first.id, setup: first.setup, context: first.context, minutes: [], events: [], equity: [], trades: [], decisions: [], chosen: null, state: first.state, progress: first.progress, done: first.done, playing: false });
    try { sessionStorage.setItem("arcaReplay", first.id); } catch (_) { /* Reload resume is optional. */ }
    $("stage").hidden = false;
    $("timeline-ticks").replaceChildren();
    $("rule").textContent = "The first rule check runs when a bar closes inside the signal window.";
    $("trade-detail").hidden = true;
    $("verify-result").textContent = "";
    $("verify-result").className = "";
    if (!keepDisplay) $("display").value = String(first.setup.preset.tf);
    buildCharts();
    redraw();
    take({ ...first, minutes: first.minutes, events: first.events, equity: first.equity });
    if (first.minutes.length) redraw();
    drawLog();
    say(first.setup.roll_session ? "This is a contract roll session. Signals are recorded and no trade is allowed." : `Loaded at the session open. Candles from ${first.setup.session} appear only as the clock reaches them. ${first.setup.account_note}`);
  }

  // Controls
  async function advance(ticks, until) {
    if (S.busy || S.done) return;
    S.busy = true;
    try { take(await call(`/sessions/${S.id}/step`, { ticks, until })); }
    catch (error) { stop(); say(error.message, true); }
    finally { S.busy = false; }
  }
  function stop() { S.playing = false; if (S.state) drawPanels(); }
  async function playLoop() {
    while (S.playing && !S.done) {
      const speed = Number($("speed").value);
      const gap = speed >= 15 ? 250 : Math.max(200, 1000 / speed);
      const ticks = Math.max(1, Math.round(speed * gap / 1000));
      const began = performance.now();
      await advance(ticks);
      const waited = gap - (performance.now() - began);
      if (waited > 0) await new Promise((resolve) => setTimeout(resolve, waited));
    }
  }
  $("play").onclick = () => { if (S.playing) { stop(); return; } S.playing = true; drawPanels(); playLoop(); };
  $("step-minute").onclick = () => advance(1);
  $("step-bar").onclick = () => advance(S.setup.preset.tf - (S.progress.minute % S.setup.preset.tf), undefined);
  $("step-event").onclick = () => advance(390, "event");
  $("reset").onclick = async () => { stop(); try { begin(await call(`/sessions/${S.id}/reset`, {}), true); } catch (error) { say(error.message, true); } };
  $("display").onchange = () => { if (S.setup) redraw(); };
  $("log-bars").onchange = drawLog;
  $("preset").onchange = () => fillSessions(true);
  $("session").onchange = showContract;
  $("setup").onsubmit = async (event) => {
    event.preventDefault();
    stop();
    $("load").disabled = true;
    say("Replaying every earlier session up to the open…");
    try { begin(await call("/sessions", { preset: $("preset").value, session: $("session").value, slip: Number($("slip").value) })); }
    catch (error) { say(error.message, true); }
    finally { $("load").disabled = false; }
  };
  $("verify-playback").onclick = async () => {
    const out = $("verify-result");
    out.textContent = "Replaying headless to this minute…"; out.className = "";
    try {
      const r = await call(`/sessions/${S.id}/verify`, {});
      out.textContent = r.identical ? `Identical. A headless run to this minute gives the same chain, trades and decisions, after ${r.api_calls} playback calls with step sizes ${r.distinct_step_sizes.join(", ") || "none"}.` : "Different. Playback and the headless run disagree. Do not use this result.";
      out.className = r.identical ? "good" : "bad";
    } catch (error) { out.textContent = error.message; out.className = "bad"; }
  };
  $("verify-saved").onclick = async () => {
    const out = $("verify-result");
    out.textContent = "Replaying the whole dataset and comparing every saved field…"; out.className = "";
    try {
      const r = await call("/verify", { preset: S.setup.preset.id, slip: S.setup.slip });
      out.textContent = r.identical_to_saved_run && r.repeat_chain_identical ? `Identical to the saved run: ${r.trades} trades, ${r.decisions} decisions, ${r.sessions} sessions, net ${money(r.net_usd)}. A reproduction of a registered result, not validation and not TradingView parity.` : `${r.difference_count} differences from the saved run. Do not use this result.`;
      out.className = r.identical_to_saved_run && r.repeat_chain_identical ? "good" : "bad";
    } catch (error) { out.textContent = error.message; out.className = "bad"; }
  };
  document.addEventListener("keydown", (e) => {
    if (!S.id || ["INPUT", "SELECT", "TEXTAREA", "BUTTON"].includes(e.target.tagName)) return;
    if (e.code === "Space") { e.preventDefault(); $("play").click(); }
    if (e.code === "ArrowRight") { e.preventDefault(); $("step-minute").click(); }
  });

  // Start
  async function start() {
    try {
      S.catalog = await call("/catalog");
      $("labels").replaceChildren(...S.catalog.classification.concat(["SIMULATION ONLY"]).map((text) => { const s = document.createElement("span"); s.className = "label"; s.textContent = text; return s; }));
      $("resolution").textContent = `${S.catalog.data_resolution} Where a bar cannot settle a fill, the engine uses the conservative rule and flags the trade. This is not a TradingView simulation.`;
      $("setup-note").textContent = `Admitted development data, already studied: ${S.catalog.dataset.evaluation_sessions.length} evaluation sessions after ${S.catalog.dataset.warmup_sessions} warm-up sessions. Replaying a registered preset adds no new trial. "Traded in saved run" comes from saved results to help you find a session, and never reaches the engine.`;
      $("assumptions").replaceChildren(...S.catalog.assumptions.map((text) => { const li = document.createElement("li"); li.textContent = text; return li; }));
      fillPresets();
      let saved = null;
      try { saved = sessionStorage.getItem("arcaReplay"); } catch (_) { /* Reload resume is optional. */ }
      if (saved) {
        try { begin(await call(`/sessions/${saved}`)); } catch (_) { try { sessionStorage.removeItem("arcaReplay"); } catch (__) { /* Nothing to clear. */ } }
      }
    } catch (error) { say(error.message, true); }
  }
  start();
})();
