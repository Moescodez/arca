// Arca Desk page. Plain DOM only: every value is set with textContent, never innerHTML, so no record can inject markup.
"use strict";
const API = "/api/desk/v1";

function el(tag, text, cls) { const n = document.createElement(tag); if (text !== undefined && text !== null) n.textContent = String(text); if (cls) n.className = cls; return n; }
function clear(id) { const n = document.getElementById(id); n.replaceChildren(); return n; }
function show(id, value, verdictKey) {
  const box = clear(id);
  if (verdictKey && value && value[verdictKey] !== undefined) {
    const v = String(value[verdictKey]);
    box.append(el("div", v, "verdict " + (/REJECTED|BLOCKED|BROKEN|REFUSED/.test(v) ? "bad" : /WITHIN|COMPLETE|VERIFIED|PLAN$/.test(v) ? "good" : "warn")));
  }
  box.append(el("pre", JSON.stringify(value, null, 1)));
}
function fail(id, err) { const box = clear(id); box.append(el("div", "Refused: " + err, "verdict bad")); }
function num(v) { return v === "" || v === null || v === undefined ? undefined : Number(v); }
function iso(local) { return local ? new Date(local).toISOString() : new Date().toISOString(); }
function query(obj) { const p = new URLSearchParams(); for (const [k, v] of Object.entries(obj)) if (v !== undefined && v !== "") p.set(k, v); return p.toString(); }

async function get(path) {
  const r = await fetch(API + path, { headers: { Accept: "application/json" } });
  const body = await r.json();
  if (!r.ok) throw new Error(typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail));
  return body;
}
async function post(path, payload) {
  const clean = Object.fromEntries(Object.entries(payload).filter(([, v]) => v !== undefined && v !== ""));
  const r = await fetch(API + path, { method: "POST", headers: { "Content-Type": "application/json", "X-Desk-Request": "1" }, body: JSON.stringify(clean) });
  const body = await r.json();
  if (!r.ok) throw new Error(typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail));
  return body;
}

async function loadContext() {
  try {
    const c = await get("/context");
    const box = clear("context-out");
    box.append(el("div", `New York time ${c.now_et}. Desk window ${c.session.desk_window ? "open" : "closed"}; options hours ${c.session.options_hours ? "open" : "closed"} (holidays not modelled).`));
    const c1 = c.c1_forward || {};
    box.append(el("div", `MNQ-C1 v2: ${c1.status ?? "—"} · latest session ${c1.latest_admitted_session ?? "—"} · health ${c1.health?.overall ?? "—"}. ${c1.note ?? ""}`));
    const d = c.daily_live || {};
    box.append(el("div", `Live today: ${d.today?.trades_today ?? 0} of ${d.max_trades_per_day ?? "—"} trades, realised loss $${d.today?.realised_loss_usd ?? 0} of $${d.daily_loss_cap_usd ?? "—"} cap → ${d.verdict ?? "—"}`,
      d.verdict === "STOP_FOR_THE_DAY" ? "bad" : "good"));
    if (c.stale_or_invalid.length) box.append(el("div", "Stale or invalid observations: " + c.stale_or_invalid.join(", "), "warn"));
    const t = el("table"); const head = el("tr"); ["Observation", "Value", "Age (min)", "Status"].forEach((h) => head.append(el("th", h))); t.append(head);
    for (const [k, o] of Object.entries(c.observations)) { const tr = el("tr"); [k, o.value ?? "—", o.age_minutes ?? "—", o.status].forEach((v) => tr.append(el("td", v))); t.append(tr); }
    box.append(t);
    box.append(el("div", "Not available: " + c.not_available.join("; "), "warn"));
  } catch (e) { fail("context-out", e.message); }
}

async function loadKeys() {
  const sel = document.getElementById("obs-key");
  try {
    const o = await get("/observations");
    for (const [k, label] of Object.entries(o.keys)) { const opt = el("option", `${k}: ${label}`); opt.value = k; sel.append(opt); }
  } catch (e) { fail("obs-out", e.message); }
}

async function loadJournal() {
  try {
    const j = await get("/journal?limit=50");
    const box = clear("journal-out");
    box.append(el("div", `Journal ${j.verify.status}: ${j.verify.events ?? 0} events, ${j.verify.live_trades ?? 0} live and ${j.verify.paper_trades ?? 0} paper trades. Latest backup with the journal: ${j.verify.latest_backup_with_journal?.generation ?? "none yet"}.`,
      j.verify.status === "VERIFIED" ? "good" : "bad"));
    const t = el("table"); const head = el("tr"); ["#", "Mode", "Trade", "Event", "Detail"].forEach((h) => head.append(el("th", h))); t.append(head);
    for (const r of j.events.slice().reverse()) {
      const p = r.payload; const detail = r.event_type === "OBSERVATION" ? `${p.key} = ${p.value}` : r.event_type.startsWith("PLAN")
        ? `${p.contract.occ_symbol} x${p.quantity} @ ${p.limit_price} · risk ${p.risk.verdict}` : JSON.stringify(p);
      const tr = el("tr"); [r.seq, r.mode, r.trade_id ?? "—", r.event_type, detail].forEach((v) => tr.append(el("td", v))); t.append(tr);
    }
    box.append(t);
  } catch (e) { fail("journal-out", e.message); }
}

function form(id, handler) {
  document.getElementById(id).addEventListener("submit", async (ev) => { ev.preventDefault(); await handler(Object.fromEntries(new FormData(ev.target).entries())); });
}

form("obs-form", async (f) => {
  const value = ["trend", "event_within_block"].includes(f.key) ? f.value.trim().toLowerCase() : num(f.value);
  try { show("obs-out", await post("/observations", { key: f.key, value, observed_at: iso(f.observed_at), source: "MANUAL_OBSERVATION" }), "event_type"); loadContext(); loadJournal(); }
  catch (e) { fail("obs-out", e.message); }
});

form("chk-form", async (f) => {
  try { show("chk-out", await get("/checklist?" + query(f)), "verdict"); } catch (e) { fail("chk-out", e.message); }
});

document.getElementById("chk-webull").addEventListener("click", async () => {
  const f = Object.fromEntries(new FormData(document.getElementById("chk-form")).entries());
  const body = { underlying: f.underlying, structure: f.structure, premium: num(f.premium), quantity: num(f.quantity), days_to_expiry: num(f.days_to_expiry), with_sec: true };
  try { const out = await post("/webull/checklist", body);
        show("chk-out", out, "verdict");
        const box = document.getElementById("chk-out");
        for (const w of (out.warnings || [])) box.prepend(el("div", "Warning (not a block): " + w, "warn"));
        box.prepend(el("div", "Levels and event risk from Webull, 8-K warnings from SEC EDGAR (shown only, not stored); trend still comes from your observations.", "warn")); }
  catch (e) { fail("chk-out", e.message); }
});

form("risk-form", async (f) => {
  try {
    const risk = await get("/risk-check?" + query({ structure: f.structure, premium: f.premium, quantity: f.quantity, days_to_expiry: f.days_to_expiry, mode: f.mode }));
    const out = { risk };
    if (f.spot && f.strike) {
      out.option = await get("/option-profile?" + query({ spot: f.spot, strike: f.strike, premium: f.premium, right: f.structure === "long_call" ? "call" : "put", days: f.days_to_expiry, iv: f.iv }));
    }
    show("risk-out", out); const box = document.getElementById("risk-out"); box.prepend(el("div", risk.verdict, "verdict " + (risk.verdict === "WITHIN_BUDGET" ? "good" : "bad")));
  } catch (e) { fail("risk-out", e.message); }
});

form("plan-form", async (f) => {
  const payload = {
    mode: f.mode, underlying: f.underlying, structure: f.structure, contract: { occ_symbol: f.occ_symbol.trim().toUpperCase() },
    quantity: num(f.quantity), limit_price: num(f.limit_price),
    quote: { source: "MANUAL_OBSERVATION", quote_time: iso(f.quote_time), bid: num(f.bid), ask: num(f.ask) },
    exits: { stop_premium: num(f.stop_premium), target_premium: num(f.target_premium) },
    setup_tags: f.setup_tags ? f.setup_tags.split(",").map((s) => s.trim()).filter(Boolean) : [], thesis: f.thesis,
    conviction: num(f.conviction), conviction_reason: f.conviction_reason,
  };
  try { show("plan-out", await post("/journal/plan", payload), "event_type"); loadJournal(); } catch (e) { fail("plan-out", e.message); }
});

form("fill-form", async (f) => {
  const live = f.trade_id.startsWith("L-");
  try {
    let out;
    if (f.action === "cancel") out = await post("/journal/cancel", { trade_id: f.trade_id, reason: f.text });
    else {
      const base = { trade_id: f.trade_id, quantity: num(f.quantity), avg_price: num(f.avg_price), fill_time: iso(f.fill_time),
                     source: live ? "BROKER_CONFIRMATION" : "PAPER_ASSUMED", fees_usd: num(f.fees_usd) };
      out = f.action === "entry" ? await post("/journal/entry", live ? base : { ...base, fill_rule: f.text })
                                 : await post("/journal/exit", { ...base, reason: f.reason });
    }
    show("fill-out", out, "event_type"); loadJournal();
  } catch (e) { fail("fill-out", e.message); }
});

document.querySelectorAll(".perf-btn").forEach((b) => b.addEventListener("click", async () => {
  try { const r = await get("/performance?mode=" + b.dataset.mode); show("perf-out", r); } catch (e) { fail("perf-out", e.message); }
}));

async function loadWebull() {
  try {
    const s = await get("/webull/status");
    const box = clear("wb-status");
    box.append(el("div", `Webull ${s.environment}: environment ${s.python_found ? "found" : "missing"}, keys ${s.keys_present ? "present" : "not set"}. ${s.storage}`,
      s.python_found && s.keys_present ? "good" : "warn"));
  } catch (e) { fail("wb-status", e.message); }
}

form("wb-form", async (f) => {
  const symbols = f.symbols ? f.symbols.split(",").map((s) => s.trim()).filter(Boolean) : undefined;
  const one = (f.symbol || (symbols && symbols[0]) || "").trim().toUpperCase();
  const count = num(f.count);
  let body;
  if (f.action === "option_contracts") body = { action: f.action, underlying: f.underlying, expiry: f.expiry, option_type: f.option_type };
  else if (f.action === "footprint" || f.action === "futures_footprint")
    body = { action: f.action, symbols: symbols || (one ? [one] : undefined), timespan: f.timespan, session: f.session, count };
  else if (["trade_ticks", "futures_ticks", "capital_flow"].includes(f.action)) body = { action: f.action, symbol: one, count };
  else if (f.action === "futures_depth") body = { action: f.action, symbol: one };
  else if (f.action === "auction_imbalance") body = { action: f.action, symbol: one, auction: f.auction };
  else body = { action: f.action, symbols };
  try {
    const out = await post("/webull/fetch", body);
    show("wb-out", out);
    const box = document.getElementById("wb-out");
    if (Array.isArray(out.assessment) && out.assessment.length) {
      const t = el("table"); const head = el("tr");
      ["Contract", "Bid", "Ask", "Spread % mid", "IV (Webull)", "Delta (Webull)", "OI", "Quote time", "Delay min", "Quote gate", "Risk (live)", "Max loss / contract"].forEach((h) => head.append(el("th", h)));
      t.append(head);
      for (const a of out.assessment) {
        const tr = el("tr");
        [a.symbol, a.bid, a.ask, a.spread_pct_of_mid, a.vendor_greeks.imp_vol, a.vendor_greeks.delta, a.open_interest, a.quote_time, a.delay_minutes,
         a.quote_gate, a.risk_verdict, a.max_loss_per_contract_usd].forEach((v) => tr.append(el("td", v ?? "—")));
        t.append(tr);
      }
      box.prepend(t);
    }
    if (out.order_flow) renderFlow(box, out.order_flow);
    box.prepend(el("div", "Shown only: not stored. Webull Greeks/IV are vendor values, not forecasts.", "warn"));
  }
  catch (e) { fail("wb-out", e.message); }
});
document.getElementById("sec-btn").addEventListener("click", async () => {
  const raw = document.getElementById("sec-tickers").value;
  const tickers = raw ? raw.split(",").map((t) => t.trim().toUpperCase()).filter(Boolean) : undefined;
  try {
    const out = await post("/sec/events", tickers ? { tickers } : {});
    const box = clear("sec-out");
    box.append(el("div", `${out.status} · filings dated ${out.window?.[0] ?? "—"} to ${out.window?.[1] ?? "—"} · ${out.high_impact_count ?? 0} high-impact`,
      out.status === "OK" ? (out.high_impact_count ? "warn" : "good") : "warn"));
    if (out.message) box.append(el("div", out.message, "warn"));
    if (Array.isArray(out.filings) && out.filings.length) {
      const t = el("table"); const head = el("tr");
      ["Ticker", "Form", "Filed", "Items", "High impact", "Link"].forEach((h) => head.append(el("th", h)));
      t.append(head);
      for (const f of out.filings) {
        const tr = el("tr");
        [f.ticker, f.form, f.filing_date, f.items.map((i) => `${i.item} ${i.label}`).join("; "), f.high_impact ? "YES" : "no"].forEach((v) => tr.append(el("td", v)));
        const td = el("td"); if (f.link) { const a = el("a", "filing"); a.href = f.link; a.target = "_blank"; a.rel = "noopener noreferrer"; td.append(a); } tr.append(td);
        t.append(tr);
      }
      box.append(t);
    } else if (out.status === "OK") box.append(el("div", "No 8-K filings in the window for these tickers."));
    for (const e of (out.errors || [])) box.append(el("div", e, "warn"));
    box.append(el("div", out.reading || "", "warn"));
  } catch (e) { fail("sec-out", e.message); }
});

// Webull errors (for example no data permission) come back with webull_error {http_status, code, message} and are shown as-is.

function renderFlow(box, flow) {
  const wrap = el("div");
  if (flow.totals) wrap.append(el("div", `Footprint totals: buy ${flow.totals.buy_volume}, sell ${flow.totals.sell_volume}, delta ${flow.totals.delta}, buy share ${flow.totals.buy_share ?? "—"} (${flow.bars_with_buy_sell} of ${flow.bars_returned} bars parsed)`, "good"));
  if (flow.kind === "ticks") wrap.append(el("div", `Latest ${flow.trades_returned} trades: buy ${flow.buy_volume}, sell ${flow.sell_volume}, neutral ${flow.neutral_volume}, unclassified ${flow.unclassified_volume}, delta ${flow.delta}`, "good"));
  if (flow.kind === "ticks" && flow.volume_by_side_value) wrap.append(el("div", "Volume by Webull side value: " + JSON.stringify(flow.volume_by_side_value)));
  if (flow.kind === "capital_flow" && Array.isArray(flow.days)) {
    if (flow.totals) wrap.append(el("div", `Capital flow over ${flow.row_count} days: net ${flow.totals.net.toFixed(0)} (large ${flow.totals.large_net.toFixed(0)}, medium ${flow.totals.medium_net.toFixed(0)}, small ${flow.totals.small_net.toFixed(0)})`, flow.totals.net >= 0 ? "good" : "bad"));
    const t = el("table"); const head = el("tr");
    ["Date", "Large net", "Medium net", "Small net", "Net", "Large share of gross"].forEach((h) => head.append(el("th", h))); t.append(head);
    for (const d of flow.days) { const tr = el("tr"); [d.date, d.large_net, d.medium_net, d.small_net, d.net, d.large_share_of_gross].forEach((v) => tr.append(el("td", typeof v === "number" ? Math.round(v * 10000) / 10000 : v ?? "—"))); t.append(tr); }
    wrap.append(t);
    wrap.append(el("div", flow.definition, "warn"));
  }
  if (flow.note) wrap.append(el("div", flow.note, "warn"));
  if (Array.isArray(flow.bars) && flow.bars.some((b) => b.delta !== undefined)) {
    const t = el("table"); const head = el("tr");
    ["Symbol", "Bar time", "Buy", "Sell", "Delta", "Cum. delta", "Buy share", "POC"].forEach((h) => head.append(el("th", h))); t.append(head);
    for (const b of flow.bars.slice().reverse()) {
      const tr = el("tr");
      [b.symbol, b.time, b.buy_volume, b.sell_volume, b.delta, b.cumulative_delta, b.buy_share, b.point_of_control].forEach((v) => tr.append(el("td", v ?? "—")));
      t.append(tr);
    }
    wrap.append(t);
  }
  wrap.append(el("div", "Fields Webull returned: " + (flow.fields_available || []).join(", "), "warn"));
  wrap.append(el("div", flow.reading, "warn"));
  box.prepend(wrap);
}

async function loadVocabulary() {
  try {
    const v = await get("/journal/vocabulary");
    const sel = document.getElementById("mistake-tags");
    for (const [k, label] of Object.entries(v.mistake_tags)) { const o = el("option", `${k}: ${label}`); o.value = k; sel.append(o); }
  } catch (e) { fail("review-out", e.message); }
}

document.getElementById("review-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const fd = new FormData(ev.target);
  const body = { trade_id: fd.get("trade_id"), mfe_premium: num(fd.get("mfe_premium")), mae_premium: num(fd.get("mae_premium")),
                 mistake_tags: fd.getAll("mistake_tags"), notes: fd.get("notes") };
  try { show("review-out", await post("/journal/review", body), "event_type"); loadJournal(); } catch (e) { fail("review-out", e.message); }
});

loadKeys(); loadContext(); loadJournal(); loadWebull(); loadVocabulary();
