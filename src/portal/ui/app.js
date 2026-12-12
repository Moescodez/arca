/* Arca Command Portal v2.1 UI. Vanilla JS, no build step, no third-party code. Requests go to this origin only.
   Every figure comes from the /api/* JSON. A missing value says why (or shows an em dash); it is never shown as zero.
   Visuals are inline SVG drawn from those figures: no chart library, no mock data.
   v2.1 desk workstation: three POST actions (log a PAPER decision, size a setup, run the live desk fetch), each sent with
   the per-start session token from /api/session. The server enforces every scope; this file only asks. */
(() => {
  "use strict";
  const $ = (s, el = document) => el.querySelector(s);
  const content = $("#content");
  const cache = {};
  const drawers = new Map();
  let drawerSeq = 0;

  // ------------------------------------------------------------------ helpers
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const isNum = (x) => typeof x === "number" && Number.isFinite(x);
  const dash = "—";
  const num = (x, d = 2) => (isNum(x) ? x.toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d }) : dash);
  const int = (x) => (isNum(x) ? x.toLocaleString("en-US") : dash);
  const usd = (x, d = 2) => (isNum(x) ? "$" + num(x, d) : dash);
  const capCell = (x) => (isNum(x) ? usd(x) : `<span class="muted">no cap set</span>`);
  const usdSmart = (x) => (!isNum(x) ? dash : x === 0 ? "$0" : x < 0.01 ? "$" + x.toFixed(6) : "$" + num(x, 2));
  const pct = (x, d = 1) => (isNum(x) ? (x > 0 ? "+" : "") + num(x, d) + "%" : dash);
  const bps = (x, d = 1) => (isNum(x) ? (x > 0 ? "+" : "") + num(x, d) + " bps" : dash);
  const txt = (x) => (x === null || x === undefined || x === "" ? dash : esc(x));
  const badge = (label, kind = "", extra = "") => `<span class="badge ${esc(kind)} ${extra}">${esc(label)}</span>`;
  const kindOf = (s) => {
    const u = String(s || "").toUpperCase();
    if (/^(SETUP|CANDIDATE|TRADE_DAY|PINNED_OK|VERIFIED|OK|UNDER_CAP|PASS|ON|DELIVERED|SUPPORTED)/.test(u)) return "pass";
    if (/(PENDING|NEEDS|WARM|INTERIM|PARKED|PREVIEW|UNKNOWN|QUOTE_ONLY|UNDERPOWERED|FORWARD_PAPER|EXPOSURE)/.test(u)) return "pending";
    if (/(SKIP|FAIL|BROKEN|MISMATCH|MISSING|KILL|DEAD|BLOCK|OVER_CAP|NO_TRADE|CLOSED|STARVED|NOT_ESTABLISHED|INCONCLUSIVE|NOT_SUPPORTED|WITHDRAWN)/.test(u)) return "fail";
    return "";
  };
  const short = (s, n = 12) => (s ? esc(String(s).slice(0, n)) : dash);
  const empty = (title, body) => `<div class="empty"><b>${esc(title)}</b>${esc(body || "")}</div>`;
  const kv = (pairs) => `<dl class="kv">${pairs.filter(Boolean).map(([k, v]) => `<dt>${esc(k)}</dt><dd>${v}</dd>`).join("")}</dl>`;
  const regDrawer = (fn) => { const k = "d" + (++drawerSeq); drawers.set(k, fn); return k; };
  const section = (title, sub, body) => `<div class="section"><div class="section-head"><h2>${esc(title)}</h2>${sub ? `<span class="muted">${sub}</span>` : ""}</div>${body}</div>`;
  const table = (head, rows, emptyMsg) => (rows ? `<div class="table-wrap"><table><thead><tr>${head}</tr></thead><tbody>${rows}</tbody></table></div>` : empty(emptyMsg || "Nothing on file", ""));
  const VERDICT_ORDER = ["killed", "starved", "parked", "pending", "blocked", "decayed", "other"];

  // ------------------------------------------------------------------ inline SVG visuals
  function ring(have, need, size = 112, kind = "") {
    if (!isNum(have) || !isNum(need) || need <= 0) return `<div class="empty">no warm-up figures</div>`;
    const r = size / 2 - 8, c = 2 * Math.PI * r, f = Math.max(0, Math.min(1, have / need));
    return `<svg width="${size}" height="${size}" viewBox="0 0 ${size} ${size}" role="img" aria-label="${have} of ${need}">
      <circle class="ring-track" cx="${size / 2}" cy="${size / 2}" r="${r}" fill="none" stroke-width="7"/>
      <circle class="ring-val ${kind}" cx="${size / 2}" cy="${size / 2}" r="${r}" fill="none" stroke-width="7" stroke-linecap="round"
        stroke-dasharray="${c.toFixed(2)}" stroke-dashoffset="${(c * (1 - f)).toFixed(2)}" transform="rotate(-90 ${size / 2} ${size / 2})"/>
      <text class="ring-txt" x="50%" y="48%" text-anchor="middle" dominant-baseline="middle">${int(have)}</text>
      <text class="ring-sub" x="50%" y="66%" text-anchor="middle">OF ${int(need)}</text></svg>`;
  }
  function hbar(value, max, cls = "fbar", h = 10) {
    const w = isNum(value) && isNum(max) && max > 0 ? Math.max(0.6, (value / max) * 100) : 0;
    return `<svg width="100%" height="${h}" viewBox="0 0 100 ${h}" preserveAspectRatio="none"><rect class="fbar-bg" width="100" height="${h}" rx="2"/><rect class="${cls}" width="${w.toFixed(2)}" height="${h}" rx="2"/></svg>`;
  }
  function stackBar(counts, h = 12) {
    const total = VERDICT_ORDER.reduce((a, k) => a + (counts?.[k] || 0), 0);
    if (!total) return "";
    let x = 0;
    const rects = VERDICT_ORDER.filter((k) => counts[k]).map((k) => { const w = (counts[k] / total) * 100; const r = `<rect class="seg-${k}" x="${x.toFixed(3)}" width="${w.toFixed(3)}" height="${h}"><title>${k}: ${counts[k]}</title></rect>`; x += w; return r; }).join("");
    return `<svg class="stack" width="100%" height="${h}" viewBox="0 0 100 ${h}" preserveAspectRatio="none">${rects}</svg>`;
  }
  const legend = (counts) => `<div class="legend">${VERDICT_ORDER.filter((k) => counts?.[k]).map((k) => `<span><i class="lg-${k}"></i>${k} ${int(counts[k])}</span>`).join("")}</div>`;
  function rsBar(v, maxAbs, w = 84, h = 10) {
    if (!isNum(v) || !maxAbs) return "";
    const mid = w / 2, len = Math.min(1, Math.abs(v) / maxAbs) * (mid - 1);
    const x = v >= 0 ? mid : mid - len;
    return `<svg width="${w}" height="${h}" viewBox="0 0 ${w} ${h}"><rect class="fbar-bg" width="${w}" height="${h}" rx="2"/><rect class="${v >= 0 ? "rs-pos" : "rs-neg"}" x="${x.toFixed(2)}" y="1" width="${Math.max(0.8, len).toFixed(2)}" height="${h - 2}" rx="1.5"/><line class="rs-axis" x1="${mid}" x2="${mid}" y1="0" y2="${h}"/></svg>`;
  }
  function gauge(v, limit, lo = 0, hi = 2, w = 70, h = 10) {
    if (!isNum(v) || !isNum(limit)) return "";
    const sx = (x) => ((Math.max(lo, Math.min(hi, x)) - lo) / (hi - lo)) * w;
    return `<svg width="${w}" height="${h}" viewBox="0 0 ${w} ${h}"><rect class="gauge-bg" width="${w}" height="${h}" rx="2"/><rect class="${v <= limit ? "gauge-ok" : "gauge-bad"}" width="${Math.max(0.8, sx(v)).toFixed(2)}" height="${h}" rx="2"/><line class="gauge-tick" x1="${sx(limit).toFixed(2)}" x2="${sx(limit).toFixed(2)}" y1="-1" y2="${h + 1}"/></svg>`;
  }
  const pills = (ps) => `<span class="pills">${(ps || []).map((p) => `<span class="pill ${p.ok === true ? "on" : p.ok === false ? "off" : "na"}" data-tip="${esc(p.label)} · ${p.ok === true ? "pass" : p.ok === false ? "FAIL" : "n/a"} · ${esc(p.tip)}"></span>`).join("")}</span>`;

  async function get(path, force = false) {
    if (!force && cache[path]) return cache[path];
    const res = await fetch(path, { headers: { Accept: "application/json" }, cache: "no-store" });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(`${path}: HTTP ${res.status}${body.error ? " " + body.error : ""}`);
    cache[path] = body;
    return body;
  }

  // ------------------------------------------------------------------ views
  const VIEWS = {
    overview: { eyebrow: "01 · Command", title: "Command Overview", sub: "Live repo state · every figure is read from saved files at request time", render: renderOverview },
    desk: { eyebrow: "02 · Desk", title: "5-Agent Desk Workstation", sub: "Saved swing and day runs · log PAPER decisions · size a setup · run the live $0 fetch", render: renderDesk },
    sleeves: { eyebrow: "03 · Sleeve A", title: "Active Sleeves & Forward Trackers", sub: "Forward paper work · countdowns computed from today (ET)", render: renderSleeves },
    research: { eyebrow: "04 · Ledger", title: "Research & DEAD_ENDS Ledger", sub: "DEAD_ENDS.md joined to the hash-chained registry and every spend receipt", render: renderResearch },
    governance: { eyebrow: "05 · Governance", title: "Governance & Pipeline", sub: "Integrity flags, research pipeline, protected windows, checkpoint and storage", render: renderGovernance },
  };

  // ---------------------------------------------------------------- overview
  async function renderOverview(force) {
    const [o, r] = await Promise.all([get("/api/overview", force), get("/api/research", force)]);
    const reg = o.registry || {}, de = o.dead_ends || {}, sp = o.spend || {}, disk = o.disk || {}, dk = o.desk || {};
    const fwd = o.sleeves || [];
    const c = de.counts || {};
    const sc = de.spend_counts || {};
    const tiles = [
      `<div class="card glow-pass"><div class="label">Registry rows ${badge(reg.chain || "—", kindOf(reg.chain), "live")}</div>
        <div class="hero">${int(reg.rows)}</div>
        <div class="sub">last <span class="mono">${txt(reg.last_name)}</span></div><div class="sub date">${txt(reg.last_at)} · ${short(reg.last_event)}</div></div>`,
      `<div class="card click" data-go="research"><div class="label">Dead ends audited <span class="muted">${int(c.killed)} killed</span></div>
        <div class="hero">${int(de.rows)}</div><div class="gap-top">${stackBar(c, 8)}</div>${legend(c)}</div>`,
      `<div class="card click" data-go="research"><div class="label">Total research spend <span class="muted">${int(sp.counted)} of ${int(sp.sources)} sources</span></div>
        <div class="hero">${usd(sp.total_usd)}</div>
        <div class="sub">${int(sc.receipt)} families with receipts · ${int(sc.paper)} killed on paper at $0</div>
        ${sp.unmapped ? `<div class="sub warn">${int(sp.unmapped)} unmapped ledger(s)</div>` : ""}</div>`,
      `<div class="card click glow-pend" data-go="sleeves"><div class="label">Active forward sleeves ${badge("Sleeve A", "accent")}</div>
        <div class="hero">${int(o.forward_active)}</div>
        ${fwd.map((f) => `<div class="sub"><span class="mono">${esc(f.id.replace("-v1", ""))}</span> · ${isNum(f.countdown_days) ? `<span class="mono warn">${int(f.countdown_days)}d</span> to ${esc(f.countdown_label)}` : "no date"}</div>`).join("")}</div>`,
      `<div class="card click" data-go="governance"><div class="label">Storage & backup ${badge(disk.flag || "—", kindOf(disk.flag))}</div>
        <div class="hero">${num(disk.free_gb, 1)}<small>GB free</small></div>
        <div class="sub">backup ${disk.latest_verified ? badge(disk.latest_verified.status, kindOf(disk.latest_verified.status)) : dash} <span class="mono">${txt(disk.latest_verified?.name?.slice(0, 15))}</span></div>
        <div class="sub">${int(disk.generations)} generations · ${num(disk.free_after_next_backup_gb, 1)} GB after next</div></div>`,
    ];
    const cy = fwd[0] || {}, tl = fwd[1] || {};
    const p = cy.progress || [];
    const sleevesRow = `<div class="grid g2">
      <div class="card click glow-pend" data-go="sleeves"><div class="label"><span>${esc(cy.id || "CYBORG")} · Sleeve A</span>${badge(cy.state || "—", cy.kind)}</div>
        <div class="ring-wrap">${ring(p[0], p[1], 104)}<div><div class="hero">${int(cy.countdown_days)}<small>days</small></div><div class="sub">to the full 63-session rule · <span class="mono">${txt(cy.countdown_to)}</span></div><div class="sub">${esc(cy.detail || "")}</div></div></div></div>
      <div class="card click glow-pass" data-go="sleeves"><div class="label"><span>${esc(tl.id || "TLT")} · Sleeve A</span>${badge(tl.state || "—", tl.kind, "live")}</div>
        <div class="hero">${int(tl.countdown_days)}<small>days</small></div><div class="sub">to the first forward paper entry · <span class="mono">${txt(tl.countdown_to)}</span></div><div class="sub">${esc(tl.detail || "")}</div></div></div>`;
    const sw = dk.swing, dy = dk.day;
    const deskRow = `<div class="grid g3">
      <div class="card click" data-go="desk"><div class="label">Swing desk <span class="mono muted">${txt(sw?.date)}</span></div>${sw ? `<div class="stat-row"><div class="stat"><b class="ok">${int(sw.counts?.pass)}</b><span>setups</span></div><div class="stat"><b class="warn">${int(sw.counts?.pending)}</b><span>pending</span></div><div class="stat"><b class="bad">${int(sw.counts?.fail)}</b><span>skipped</span></div></div>` : empty("No swing run saved", "")}</div>
      <div class="card click" data-go="desk"><div class="label">Day desk ${dy ? badge(dy.gate || "—", kindOf(dy.gate)) : ""}</div>${dy ? `<div class="stat-row"><div class="stat"><b class="ok">${int(dy.counts?.pass)}</b><span>candidates</span></div><div class="stat"><b class="warn">${int(dy.counts?.pending)}</b><span>pending</span></div><div class="stat"><b class="bad">${int(dy.counts?.fail)}</b><span>out</span></div></div>` : empty("No day run saved", "")}</div>
      <div class="card click" data-go="desk"><div class="label">Decision journal ${dk.journal?.chain ? badge(dk.journal.chain, kindOf(dk.journal.chain)) : badge("not started")}</div><div class="big">${dk.journal?.exists ? int(dk.journal.entries) : "0"}<small> entries</small></div><div class="sub">${dk.journal?.exists ? "hash-chained desk journal" : "starts with the first logged TAKEN / SKIPPED decision"}</div></div></div>`;
    const dec = (r.decisions || []).slice(0, 10);
    const decRows = dec.map((d) => `<tr><td class="num">${int(d.row)}</td><td class="date">${txt(d.recorded_at)}</td><td class="mono">${txt(d.name)}</td><td class="dim nowrap">${txt(d.event_type)}</td><td>${d.sleeve ? badge("Sleeve " + d.sleeve, "accent") : '<span class="muted">programme</span>'}</td><td>${badge(d.status || "—", kindOf(d.status))}</td><td class="hash muted">${short(d.event_id)}</td></tr>`).join("");
    content.innerHTML = `<div class="grid g5">${tiles.join("")}</div>
      ${section("Forward trackers", `as of <span class="mono">${esc(o.today)}</span> ET`, sleevesRow)}
      ${section("Desk", "latest saved runs", deskRow)}
      ${section("Latest registry events", "decisions, registrations and outcomes · newest first", table(`<th class="num">Row</th><th class="date">Date</th><th>Name</th><th>Type</th><th>Sleeve</th><th>Status</th><th>Event</th>`, decRows, "No registry decisions"))}`;
  }

  // ---------------------------------------------------------------- desk
  let deskTab = "swing";
  let deskData = null;
  async function renderDesk(force) {
    const d = await get("/api/desk", force);
    deskData = d;
    const tabs = `<div class="toolbar"><div class="seg">${["swing", "day", "journal"].map((t) => `<button data-desk-tab="${t}" class="${t === deskTab ? "on" : ""}">${t[0].toUpperCase() + t.slice(1)}</button>`).join("")}</div>
      ${d.evidence_label ? badge(d.evidence_label, "pending") : ""}<span class="muted mono">${esc(d.live_cache)}</span></div>`;
    const body = deskTab === "swing" ? deskSwing(d.swing, d.thresholds || {}) : deskTab === "day" ? deskDay(d.day) : deskJournal(d.journal);
    content.innerHTML = deskHead(d) + calcPanel() + tabs + body;
    paintFetch();
    if (calcOpen && calcRes === null) sizeNow();
  }

  const metaBlock = (m) => {
    const req = m.requests ? Object.entries(m.requests).map(([src, c]) => `${esc(src)} ${Object.entries(c).map(([k, v]) => `${int(v)} ${esc(k)}`).join("/")}`).join(" · ") : dash;
    const gk = regDrawer(() => ({ title: "Data gaps and source caveats", html: `<h4>Missing after every source</h4>${(m.gaps || []).length ? `<ul class="plain">${m.gaps.map((g) => `<li>${esc(g)}</li>`).join("")}</ul>` : `<span class="muted">none: every required field was fetched</span>`}
      <h4>Source caveats</h4><ul class="plain">${(m.caveats || []).map((g) => `<li>${esc(g)}</li>`).join("")}</ul>` }));
    const criticBadge = m.critic_saved ? (String(m.critic_author || "").startsWith("baseline") ? badge("baseline", "pending") : badge("subagent", "pass")) : badge("not saved", "pending");
    return `<div class="card"><div class="grid g4">
      <div>${kv([["Run", `<span class="date">${txt(m.date)}</span>`], ["Config", `<span class="hash">${txt(m.config_sha256)}</span>`]])}</div>
      <div>${kv([["Requests", `<span class="mono">${req}</span>`], ["Errors", (m.source_errors || []).length ? badge((m.source_errors || []).length + " errors", "fail") : badge("none", "pass")]])}</div>
      <div>${kv([["Manual fields", int((m.manual_fields_set || []).length)], ["Critic", criticBadge]])}</div>
      <div>${kv([["Known gaps", `<a href="#" data-drawer="${gk}" class="dim">${int((m.gaps || []).length)} gaps · ${int((m.caveats || []).length)} caveats ›</a>`], ["File", `<span class="mono muted">${txt(m.file)}</span>`]])}</div>
    </div>${m.stale_premarket ? `<div class="note warn">This day run was made at ${txt(m.as_of_et || "an unknown time")}, before the 09:30-09:35 bar was final (09:36 ET). Press Fetch day: the unfinished intraday cache is refetched automatically.</div>` : ""}</div>`;
  };
  const countBadges = (c) => `${badge(int(c?.pass) + " pass", "pass")} ${badge(int(c?.pending) + " pending", "pending")} ${badge(int(c?.fail) + " skip", "fail")}`;
  const checkBadges = (checks) => `<div class="checks">${Object.entries(checks || {}).map(([k, v]) => badge(k.replace(/_/g, " "), v === true ? "pass" : v === false ? "fail" : "pending")).join("")}</div>`;

  function deskSwing(s, th) {
    if (!s) return empty("No swing result saved", "Run /desk-swing after the close; results land in data/desk/live_cache/<date>/.");
    const maxAbs = Math.max(1, ...s.rows.map((r) => Math.abs(r.metrics.rs_vs_spy_pct || 0)));
    const cmax = th.contraction_atr_ratio_max;
    const rows = s.rows.map((r) => {
      const key = regDrawer(() => swingDrawer(r, th));
      const m = r.metrics;
      return `<tr class="click" tabindex="0" data-drawer="${key}"><td class="tick">${esc(r.ticker)}</td><td class="dim nowrap">${txt(r.source)}</td>
        <td>${badge(r.status.split(" (")[0], r.kind)}</td>
        <td>${pills(r.pills)}${r.failed.length ? `<div class="failed-list">✕ ${esc(r.failed.join(" · "))}</div>` : ""}</td>
        <td><div class="cell-viz"><span class="num">${pct(m.rs_vs_spy_pct)}</span>${rsBar(m.rs_vs_spy_pct, maxAbs)}</div></td>
        <td><div class="cell-viz"><span class="num">${num(m.atr5_to_atr14, 2)}</span>${gauge(m.atr5_to_atr14, cmax)}</div></td>
        <td class="num">${num(m.pullback_atr)}<span class="muted"> ATR</span></td>
        <td>${r.earnings?.status ? badge(r.earnings.status, kindOf(r.earnings.status)) : dash}</td>
        <td class="act">${logBtn("swing", r, s.date)}</td></tr>`;
    }).join("");
    const open = (s.open_swings || []).length ? `<div class="note warn">${int(s.open_swings.length)} open swing(s) on file.</div>` : "";
    return `${metaBlock(s)}
      ${section("Swing candidates", `${countBadges(s.counts)} · universe <span class="mono">${txt(s.cyborg_label)}</span> · contraction max ${num(cmax, 2)} · pullback band ${esc((th.pullback_atr_band || []).join("–"))} ATR`,
        open + table(`<th>Ticker</th><th>Source</th><th>Status</th><th title="SMA50>200 · SMA60>200 · Close>50 · RS>SPY · Pullback · Contract · Earnings">7 gates <span class="muted">(hover)</span></th><th class="num">RS vs SPY</th><th class="num">ATR5/14</th><th class="num">Pullback</th><th>Earnings</th><th class="act">Journal</th>`, rows, "No candidates in the saved run"))}`;
  }

  function sizingHtml(o, sh) {
    const parts = [];
    if (o) parts.push(`<div><h4>Option leg ${badge(o.status || "—", kindOf(o.status))}</h4>${kv([["Contracts", int(o.contracts)], ["R per contract", usd(o.r_per_contract_usd)], ["Budget", usd(o.budget_usd)], ["DTE", int(o.dte)], ["Delta", num(o.delta)], ["Spread", isNum(o.spread_pct) ? num(o.spread_pct, 1) + "%" : dash]])}</div>`);
    if (sh) parts.push(`<div><h4>Share fallback ${badge(sh.status || "—", kindOf(sh.status))}</h4>${kv([["Shares", int(sh.shares)], ["Risk", usd(sh.risk_usd)], ["Budget", usd(sh.budget_usd)], ["Notional", usd(sh.notional_usd, 0)], ["Stop distance", isNum(sh.stop_pct) ? num(sh.stop_pct) + "%" : dash], ["Stop basis", txt(sh.stop_basis)], ["Capped by notional", txt(sh.capped_by_notional)], sh.reason ? ["Reason", txt(sh.reason)] : null])}</div>`);
    return parts.length ? parts.join("") : `<div><h4>Sizing</h4><span class="muted">Not sized: sizing runs only for names that pass Agents 1 and 2.</span></div>`;
  }
  const critic = (c, bear) => {
    const b = (bear || []).length ? `<ul class="plain">${bear.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : `<span class="muted">none recorded</span>`;
    const cc = Array.isArray(c) ? `<ul class="plain">${c.map((x) => `<li>${esc(typeof x === "string" ? x : JSON.stringify(x))}</li>`).join("")}</ul>`
      : c ? `<pre class="md">${esc(typeof c === "string" ? c : JSON.stringify(c, null, 2))}</pre>` : `<span class="muted">No critic file saved for this run (critic_&lt;mode&gt;.json).</span>`;
    return `<div><h4>Bear case (deterministic)</h4>${b}</div><div><h4>Red-team critic (Agent 4)</h4>${cc}</div>`;
  };

  function swingDrawer(r, th) {
    const m = r.metrics || {};
    return { title: `${badge(r.status.split(" (")[0], r.kind)} <span class="mono">${esc(r.ticker)}</span>`,
      html: `<div class="note">${esc(r.status)}</div>
      <div><h4>Seven gates</h4>${kv(r.pills.map((p) => [p.label, `${p.ok === true ? badge("pass", "pass") : p.ok === false ? badge("fail", "fail") : badge("n/a")} <span class="dim">${esc(p.tip)}</span>`]))}</div>
      <div><h4>All Agent 2 checks ${r.trend_status ? badge(r.trend_status, kindOf(r.trend_status)) : ""}</h4>${checkBadges(r.checks)}${r.needs ? `<div class="note warn">${esc(r.needs)}</div>` : ""}</div>
      <div><h4>Relative metrics</h4>${kv([["RS vs SPY", pct(m.rs_vs_spy_pct)], ["Pullback", `${num(m.pullback_atr)} ATR · ${pct(m.pullback_pct)} (band ${esc((th.pullback_atr_band || []).join("–"))} ATR)`], ["ATR5 / ATR14", `${num(m.atr5_to_atr14, 3)} (max ${num(th.contraction_atr_ratio_max, 2)})`], ["5-day range", `${num(m.range5_atr)} ATR`], ["SMA50 vs SMA200", pct(m.sma50_vs_sma200_pct)], ["Close vs SMA50", pct(m.close_vs_sma50_pct)], ["Sector", txt(r.sector)]])}</div>
      <div><h4>Agent 1 earnings ${r.earnings?.status ? badge(r.earnings.status, kindOf(r.earnings.status)) : ""}</h4>${kv([["Next", `<span class="date">${txt(r.earnings?.next)}</span>`], ["Reason", txt(r.earnings?.reason)]])}</div>
      ${sizingHtml(r.option, r.shares)}${critic(r.critic, r.bear_case)}` };
  }

  function deskDay(d) {
    if (!d) return empty("No day result saved", "Run /desk-day pre-market or at 09:35 ET.");
    const g = d.gate || {};
    const tone = Object.entries(g.tone || {});
    const gate = `<div class="card ${g.verdict === "TRADE_DAY" ? "glow-pass" : "glow-pend"}"><div class="label">Agent 0 · Trade Day gate ${badge(g.verdict || "—", kindOf(g.verdict), "live")}</div>
      ${(g.reasons || []).length ? `<ul class="plain">${g.reasons.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : `<span class="muted">no reasons recorded</span>`}
      ${tone.length ? `<div class="checks gap-top">${tone.map(([k, v]) => badge(`${k}: ${typeof v === "number" ? num(v) : v}`)).join("")}</div>` : ""}</div>`;
    const rows = d.rows.map((r) => {
      const key = regDrawer(() => dayDrawer(r));
      const z = r.size || {};
      return `<tr class="click" tabindex="0" data-drawer="${key}"><td class="tick">${esc(r.ticker)}</td><td>${badge(r.status.split(":")[0], r.kind)}</td>
        <td>${r.grade ? badge(r.grade, kindOf(r.grade)) : '<span class="muted">ungraded</span>'}</td><td class="num">${isNum(r.gap_atr) ? num(r.gap_atr) : '<span class="muted">at 09:35</span>'}</td><td class="num">${isNum(r.rvol_5m) ? num(r.rvol_5m) : '<span class="muted">at 09:35</span>'}</td><td class="num">${isNum(r.room_atr) ? num(r.room_atr) : '<span class="muted">at 09:35</span>'}</td>
        <td class="num">${int(z.shares)}${z.preview ? ' <span class="muted">preview</span>' : ""}</td><td class="num">${usd(z.risk_usd)}</td><td class="num">${num(z.stop_bps, 0)}</td>
        <td class="act">${logBtn("day", r, d.date)}</td></tr>`;
    }).join("");
    return `${metaBlock(d)}<div class="section">${gate}</div>
      ${section("Day candidates", countBadges(d.counts), table(`<th>Ticker</th><th>Status</th><th>Catalyst</th><th class="num">Gap ATR</th><th class="num">RVOL 5m</th><th class="num">Room ATR</th><th class="num">Shares</th><th class="num">Risk</th><th class="num">Stop bps</th><th class="act">Journal</th>`, rows, "No stocks in the saved run"))}`;
  }

  function dayDrawer(r) {
    const z = r.size;
    return { title: `${badge(r.status.split(":")[0], r.kind)} <span class="mono">${esc(r.ticker)}</span>`,
      html: `<div class="note">${esc(r.status)}</div>
      <div><h4>Agent 1 catalyst</h4>${kv([["Grade", r.grade ? badge(r.grade, kindOf(r.grade)) : "ungraded"], ["Type", txt(r.catalyst)], ["Evidence", txt(r.catalyst_headline)], ["Primary source", txt(r.catalyst_confirmed)], ["Graded by", txt(r.catalyst_author)]])}</div>
      <div><h4>Agent 2 tape</h4>${kv([["Gap", isNum(r.gap_atr) ? `${num(r.gap_atr)} ATR` : "needs the 09:35 fields"], ["RVOL (5m)", isNum(r.rvol_5m) ? num(r.rvol_5m) : "needs the 09:35 fields"], ["Room to level", isNum(r.room_atr) ? `${num(r.room_atr)} ATR` : "needs the 09:35 fields"]])}
        ${(r.fails || []).length ? `<div class="checks">${r.fails.map((f) => badge(f, "fail")).join("")}</div>` : ""}${(r.flags || []).length ? `<div class="checks">${r.flags.map((f) => badge(f, "pending")).join("")}</div>` : ""}</div>
      <div><h4>Agent 3 sizing ${z?.preview ? badge("PREVIEW", "pending") : ""}</h4>${z ? kv([["Shares", int(z.shares)], ["Risk", usd(z.risk_usd)], ["Stop", `${num(z.stop_bps, 1)} bps`], ["Risk of account", isNum(z.risk_pct_of_account) ? num(z.risk_pct_of_account) + "%" : dash], ["IML cushion", isNum(z.iml_cushion_pct) ? num(z.iml_cushion_pct) + "%" : dash], ["Capped by IML", txt(z.capped_by_iml)]]) : `<span class="muted">Not sized</span>`}</div>
      ${critic(r.critic, r.bear_case)}` };
  }

  function deskJournal(j) {
    const newBtn = `<button class="btn btn-accent" data-log-new="1">＋ Log a PAPER entry</button>`;
    if (!j || !j.exists) return section("Decision journal", esc(j?.path || ""), `<div class="toolbar">${newBtn}</div>` + empty("No journal entries yet", "The hash-chained desk journal starts with the first logged decision: use Log on any candidate row, or the button above."));
    const s = j.summary || {};
    const sumPairs = Object.entries(s).filter(([, v]) => typeof v !== "object").map(([k, v]) => [k.replace(/_/g, " "), isNum(v) ? `<span class="mono">${num(v, Number.isInteger(v) ? 0 : 2)}</span>` : txt(v)]);
    const rows = (j.recent || []).map((r) => `<tr><td class="num">${int(r.seq)}</td><td class="date">${txt(String(r.recorded_at || "").slice(0, 16))}</td><td>${txt(r.book)}</td><td>${txt(r.mode)}</td><td class="tick">${txt(r.ticker)}</td><td>${r.decision ? badge(r.decision, kindOf(r.decision)) : dash}</td><td>${txt(r.grade)}</td><td>${r.rules_followed === true ? badge("followed", "pass") : r.rules_followed === false ? badge("broken", "fail") : dash}</td><td class="num">${usd(r.pnl_usd)}</td><td class="num">${isNum(r.r_multiple) ? num(r.r_multiple) + "R" : dash}</td></tr>`).join("");
    return `<div class="toolbar">${newBtn}<span class="muted">appends through five_agent.journal_log · PAPER book only · the chain is re-verified on every read</span></div>
      <div class="card"><div class="label">Journal ${badge(j.chain || "—", kindOf(j.chain))}</div>${kv(sumPairs)}</div>
      ${section("Recent entries", "newest first, last 25", table(`<th class="num">Seq</th><th class="date">Recorded</th><th>Book</th><th>Mode</th><th>Ticker</th><th>Decision</th><th>Grade</th><th>Rules</th><th class="num">P&amp;L</th><th class="num">R</th>`, rows, "No entries"))}`;
  }


  // ---------------------------------------------------------------- v2.1 desk workstation: POST actions
  let session = null;
  async function getSession(force = false) {
    if (!session || force) session = await get("/api/session", true);
    return session;
  }
  async function post(path, body, retry = true) {
    const s = await getSession();
    const res = await fetch(path, { method: "POST", cache: "no-store", headers: { "Content-Type": "application/json", Accept: "application/json", "X-Arca-Token": s.token }, body: JSON.stringify(body) });
    const out = await res.json().catch(() => ({}));
    if (res.status === 403 && retry && /token/.test(out.reason || "")) { await getSession(true); return post(path, body, false); }
    if (!res.ok) { const e = new Error(out.reason || out.error || `HTTP ${res.status}`); e.status = res.status; throw e; }
    return out;
  }
  const invalidate = (...paths) => paths.forEach((p) => delete cache[p]);
  const numIn = (v) => { const n = Number(String(v).replace(/[$,\s]/g, "")); return Number.isFinite(n) ? n : String(v); };

  function toast(kind, titleHtml, bodyHtml = "", actionHtml = "") {
    const box = $("#toasts");
    if (!box) return;
    const el = document.createElement("div");
    el.className = `toast ${kind}`;
    el.setAttribute("role", kind === "fail" ? "alert" : "status");
    el.innerHTML = `<div class="toast-title">${titleHtml}</div>${bodyHtml ? `<div class="toast-body">${bodyHtml}</div>` : ""}${actionHtml ? `<div class="toast-act">${actionHtml}</div>` : ""}`;
    box.appendChild(el);
    setTimeout(() => { el.classList.add("out"); setTimeout(() => el.remove(), 240); }, kind === "fail" ? 7000 : 5200);
  }

  function meter(v, min, max = 100, h = 8) {
    if (!isNum(v)) return "";
    const sx = (x) => (Math.max(0, Math.min(max, x)) / max) * 100;
    return `<svg class="meter" width="100%" height="${h}" viewBox="0 0 100 ${h}" preserveAspectRatio="none"><rect class="gauge-bg" width="100" height="${h}" rx="2"/><rect class="${v >= min ? "gauge-ok" : "gauge-bad"}" width="${Math.max(0.6, sx(v)).toFixed(2)}" height="${h}" rx="2"/><line class="gauge-tick" x1="${sx(min).toFixed(2)}" x2="${sx(min).toFixed(2)}" y1="0" y2="${h}"/></svg>`;
  }

  // ------------------------------------------- desk header: journal strip + live fetch
  function deskHead(d) {
    const j = d.journal || {}, s = j.summary || {};
    const chain = j.chain || (j.exists ? "—" : "NOT STARTED");
    const rate = isNum(s.rule_following_rate) ? num(s.rule_following_rate * 100, 0) + "%" : '<span class="muted">no entries</span>';
    return `<div class="desk-head">
      <div class="card glow-accent"><div class="label">PAPER journal ${badge(chain, j.chain ? kindOf(j.chain) : "pending", j.chain === "VERIFIED" ? "live" : "")}</div>
        <div class="stat-row tight">
          <div class="stat"><b>${int(s.entries ?? 0)}</b><span>entries</span></div>
          <div class="stat"><b class="ok">${int(s.taken ?? 0)}</b><span>taken</span></div>
          <div class="stat"><b>${int(s.skipped ?? 0)}</b><span>skipped</span></div>
          <div class="stat"><b>${int(s.closed ?? 0)}</b><span>closed</span></div>
          <div class="stat"><b>${rate}</b><span>rules kept</span></div>
          <div class="stat"><b>${s.pnl_usd_total === null || s.pnl_usd_total === undefined ? '<span class="muted">none closed</span>' : usd(s.pnl_usd_total)}</b><span>closed P&amp;L</span></div>
          <button class="btn btn-accent push" data-log-new="1">＋ Log entry</button></div></div>
      <div class="card"><div class="label">Live $0 fetch <span id="fetch-pill" class="fpill idle">idle</span></div>
        <div class="fetch-btns"><button class="btn" data-fetch="swing">Fetch swing</button><button class="btn" data-fetch="day">Fetch day</button></div>
        <div class="sub" id="fetch-sub">runs scripts/arca_desk.py --mode … --fetch · writes data/desk/live_cache only</div></div></div>`;
  }

  let fetchState = { state: "idle", last_done: {} }, fetchPoll = null, fetchArm = null, armTimer = null;
  function paintFetch() {
    const f = fetchState;
    const pill = $("#fetch-pill");
    if (pill) {
      pill.className = `fpill ${f.state}`;
      pill.textContent = f.state === "running" ? `running ${f.mode} · ${Math.round(f.elapsed_s || 0)}s`
        : f.state === "done" ? `done ${f.mode} · ${String(f.finished_at || "").slice(11, 16)}`
          : f.state === "error" ? `error · ${f.mode}` : "idle";
    }
    document.querySelectorAll("[data-fetch]").forEach((b) => {
      const m = b.dataset.fetch;
      b.disabled = f.state === "running";
      b.classList.toggle("armed", fetchArm === m);
      b.textContent = fetchArm === m ? `Confirm ${m} fetch` : `Fetch ${m}`;
    });
    const sub = $("#fetch-sub");
    if (sub) {
      const ld = f.last_done || {};
      const last = ["swing", "day"].map((m) => `${m} ${ld[m] ? String(ld[m]).slice(5, 16).replace("T", " ") : "not run this session"}`).join(" · ");
      sub.textContent = f.state === "running" ? `arca_desk.py --mode ${f.mode} --fetch · started ${String(f.started_at || "").slice(11, 19)} ET · the desk table refreshes when it finishes`
        : f.state === "error" ? `last run failed: ${f.error || "exit " + f.exit_code} · ${last}`
          : f.state === "done" && f.summary ? `${f.summary} · ${last}` : `last done: ${last} · writes data/desk/live_cache only`;
    }
  }
  async function pollFetch() {
    clearTimeout(fetchPoll);
    try {
      const prev = fetchState.state;
      fetchState = await get("/api/desk/fetch-status", true);
      paintFetch();
      if (fetchState.state === "running") fetchPoll = setTimeout(pollFetch, 2000);
      else if (prev === "running") {
        invalidate("/api/desk", "/api/overview");
        if (fetchState.state === "done") toast("pass", `Live ${esc(fetchState.mode)} fetch done`, esc(fetchState.summary || "desk table refreshed"));
        else toast("fail", `Live ${esc(fetchState.mode)} fetch failed`, esc(fetchState.error || "see the terminal"));
        if (current === "desk") await renderDesk(true);
      }
    } catch { /* unreachable server: the sidebar health row says so */ }
  }
  async function startFetch(mode) {
    if (fetchArm !== mode) {
      fetchArm = mode;
      paintFetch();
      clearTimeout(armTimer);
      armTimer = setTimeout(() => { fetchArm = null; paintFetch(); }, 4000);
      return;
    }
    fetchArm = null;
    clearTimeout(armTimer);
    try {
      fetchState = await post("/api/desk/fetch", { mode });
      paintFetch();
      toast("accent", `Live ${esc(mode)} fetch started`, "Massive end-of-day bars · Finnhub quotes and news · SEC 8-Ks · $0 sources");
      fetchPoll = setTimeout(pollFetch, 1500);
    } catch (e) { toast("fail", "Fetch refused", esc(e.message)); pollFetch(); }
  }

  // ------------------------------------------- sizing calculator
  let calcOpen = false, calcRes = null, calcErr = "", calcTimer = null;
  const calc = { mode: "day", ticker: "", account: "", entry: "", atr14: "", stop: "", sma50: "", call_ask: "", open_notional: "" };
  const CALC_FIELDS = { day: ["ticker", "account", "entry", "atr14", "stop", "open_notional"], swing: ["ticker", "account", "entry", "atr14", "sma50", "stop", "call_ask"] };
  const field = (k, label, ph, hint = "") => `<label class="field"><span>${esc(label)}</span><input class="input sm" data-calc="${k}" ${k === "ticker" ? "" : 'inputmode="decimal"'} autocomplete="off" spellcheck="false" placeholder="${esc(ph)}" value="${esc(calc[k])}">${hint ? `<em>${esc(hint)}</em>` : ""}</label>`;
  function calcPanel() {
    const acct = String(session?.defaults?.account_usd ?? "25000");
    const labels = { ticker: ["Ticker", "NVDA"], account: ["Account $", acct, "blank = desk config"], entry: ["Entry", "0.00"], atr14: ["ATR14", "0.00"],
      stop: calc.mode === "day" ? ["Custom stop", "optional", "replaces 0.25 × ATR14"] : ["Custom stop", "optional", "used when no 50-DMA"],
      open_notional: ["Open notional $", "0", "for the IML cushion"], sma50: ["50-DMA", "0.00", "the swing stop line"], call_ask: ["70Δ call ask", "optional", "per share, at the ask"] };
    const fields = CALC_FIELDS[calc.mode].map((k) => field(k, ...labels[k])).join("");
    return `<div class="card calc ${calcOpen ? "open glow-accent" : ""}" id="calc-panel">
      <button class="calc-toggle" data-calc-toggle="1" aria-expanded="${calcOpen}" aria-controls="calc-body"><span class="chev">${calcOpen ? "▾" : "▸"}</span><span class="calc-title">Sizing calculator</span><span class="muted">Sosnoff day sizer · swing share fallback · 70Δ call affordability</span></button>
      ${calcOpen ? `<div class="calc-body" id="calc-body"><div class="calc-in"><div class="seg">${["day", "swing"].map((m) => `<button data-calc-mode="${m}" class="${calc.mode === m ? "on" : ""}">${m === "day" ? "Day · Sosnoff" : "Swing · shares + call"}</button>`).join("")}</div>
        <div class="fields">${fields}</div><div class="sub">Your typed inputs only: nothing is saved, no repo price is read and no order is placed. Same functions as the desk: five_agent.size_day / size_shares_swing, risk.max_loss.</div></div>
        <div class="calc-out" id="calc-out" aria-live="polite">${calcOut()}</div></div>` : ""}</div>`;
  }
  function calcOut() {
    if (calcErr) return `<div class="note warn">${esc(calcErr)}</div>`;
    const r = calcRes;
    if (!r) return `<div class="empty"><b>Type an entry and ATR14</b>${calc.mode === "swing" ? "plus the 50-DMA (or a stop). " : ""}Sizes update as you type.</div>`;
    if (r.day) {
      const z = r.day;
      return `<div class="grid g4">
        <div class="card ${z.shares > 0 ? "glow-pass" : "glow-pend"}"><div class="label">Shares ${badge(z.verdict, z.shares > 0 ? "pass" : "fail")}</div><div class="hero">${int(z.shares)}</div><div class="sub mono">${esc(z.formula)}</div></div>
        <div class="card"><div class="label">Risk</div><div class="big">${usd(z.position_risk_usd)}</div><div class="sub">${num(z.risk_pct_of_account, 2)}% of account · budget ${usd(z.risk_usd)}${z.below_min_risk_pct ? ' · <span class="warn">below the 0.5% floor</span>' : ""}</div></div>
        <div class="card"><div class="label">Stop width</div><div class="big">${num(z.stop_bps, 1)}<small> bps</small></div><div class="sub">${usd(z.stop_distance, 4)}/sh · ${esc(z.stop_basis)} · stop <span class="mono">${num(z.stop_price, 2)}</span></div></div>
        <div class="card ${z.iml_ok ? "glow-pass" : "glow-pend"}"><div class="label">IML cushion ${badge(z.iml_ok ? "OK" : z.shares > 0 ? "BELOW MIN" : "N/A", z.iml_ok ? "pass" : "fail")}</div><div class="big">${num(z.iml_cushion_pct, 1)}<small>% · min ${num(z.iml_min_cushion_pct, 0)}%</small></div>${meter(z.iml_cushion_pct, z.iml_min_cushion_pct)}
          <div class="sub">notional ${usd(z.notional_usd, 0)} · buying power ${usd(z.buying_power_usd, 0)}${z.size_capped_by_iml ? ' · <span class="warn">capped by the cushion</span>' : ""}</div></div></div>`;
    }
    const z = r.shares || {}, o = r.option || {}, ru = o.rules || {};
    const sharesCards = z.status === "REJECTED_BELOW_50DMA" ? `<div class="card glow-pend"><div class="label">Shares ${badge(z.status, "fail")}</div><div class="sub">${esc(z.reason)}</div></div>`
      : `<div class="card ${z.shares > 0 ? "glow-pass" : "glow-pend"}"><div class="label">Shares ${badge(z.status || "—", z.shares > 0 ? "pass" : "fail")}</div><div class="hero">${int(z.shares)}</div><div class="sub">stop <span class="mono">${num(z.stop_price, 2)}</span> · ${esc(z.stop_basis)} · ${usd(z.stop_distance, 2)}/sh</div></div>
        <div class="card"><div class="label">Risk</div><div class="big">${usd(z.position_risk_usd)}</div><div class="sub">of the ${usd(z.budget_usd)} budget (2% of account)</div>${meter(z.position_risk_usd, 0, z.budget_usd || 1)}</div>
        <div class="card"><div class="label">Notional ${z.capped_by_notional ? badge("CAPPED", "pending") : ""}</div><div class="big">${usd(z.notional_usd, 0)}</div><div class="sub">cap ${num(z.max_notional_pct, 0)}% of account · floor ${num(z.min_stop_atr, 1)} × ATR14</div></div>`;
    const optStatus = o.status ? badge(o.status, o.status === "SIZED" ? "pass" : "fail") : badge("enter an ask", "pending");
    const optCard = `<div class="card glow-accent"><div class="label">70Δ call · affordability ${optStatus}</div>
      <div class="big">${isNum(o.max_ask_per_share) ? usd(o.max_ask_per_share) : dash}<small> max ask / share</small></div>
      <div class="sub">= ${usd(o.max_contract_cost_usd, 0)} premium per contract + fees within the ${usd(o.budget_usd)} budget · ${esc(o.fill_assumption || "")}</div>
      ${isNum(o.call_ask) ? `<div class="stat-row"><div class="stat"><b>${int(o.contracts)}</b><span>contracts</span></div><div class="stat"><b>${usd(o.r_per_contract_usd)}</b><span>R / contract</span></div><div class="stat"><b>${usd(o.premium_stop)}</b><span>premium stop −${num(ru.premium_stop_pct, 0)}%</span></div></div>` : ""}
      <div class="checks gap-top">${badge(`DTE ${(ru.dte || []).join("–")} (max ${ru.dte_hard_max})`)}${badge(`Δ ${num(ru.delta_target, 2)} (${(ru.delta_band || []).join("–")})`)}${badge(`spread ≤ ${num(ru.max_spread_pct_of_mid, 0)}% of mid`)}${badge(`OI ≥ ${int(ru.min_open_interest)}`)}${badge(`exit at ${int(ru.time_exit_dte)} DTE`)}</div></div>`;
    return `<div class="grid g4">${sharesCards}${optCard}</div>`;
  }
  const paintCalc = () => { const o = $("#calc-out"); if (o) o.innerHTML = calcOut(); };
  const repaintCalcPanel = () => { const el = $("#calc-panel"); if (el) el.outerHTML = calcPanel(); };
  async function sizeNow() {
    const body = { mode: calc.mode };
    for (const k of CALC_FIELDS[calc.mode]) if (String(calc[k]).trim() !== "") body[k] = k === "ticker" ? calc[k].trim() : numIn(calc[k]);
    if (!("entry" in body)) { calcRes = null; calcErr = ""; paintCalc(); return; }
    try { calcRes = await post("/api/desk/size", body); calcErr = ""; } catch (e) { calcRes = null; calcErr = e.message; }
    paintCalc();
  }

  // ------------------------------------------- log decision modal
  let lf = null, modalFocus = null;
  const logBtn = (mode, r) => `<button class="btn btn-xs" data-log="${esc(mode)}:${esc(r.ticker)}" title="Log a PAPER decision for ${esc(r.ticker)}">Log</button>`;
  function openLog(mode, ticker) {
    const blk = mode ? deskData?.[mode] : null;
    const r = ticker && blk ? (blk.rows || []).find((x) => x.ticker === ticker) : null;
    const critic = Array.isArray(r?.critic) && r.critic.length >= 3 && r.critic.every((x) => typeof x === "string") ? r.critic : null;
    const bear = (critic || r?.bear_case || []).slice(0, 3).map(String);
    while (bear.length < 3) bear.push("");
    lf = { mode: mode || (deskTab === "day" ? "day" : "swing"), ticker: ticker || "", lock: !!ticker, date: blk?.date || "",
      decision: r && r.kind !== "pass" ? "SKIPPED" : "", rules: "followed", broken: "", grade: "",
      setup: r ? `${mode} desk ${blk?.date || ""} · ${r.status}`.slice(0, 200) : "", bear, pnl: "", r: "", note: "", err: "", busy: false };
    modalFocus = document.activeElement;
    $("#modal-backdrop").hidden = false;
    drawLog();
    ($("#modal [data-lf='ticker']") || $("#modal .seg-decision button"))?.focus();
  }
  function closeLog() {
    $("#modal-backdrop").hidden = true;
    $("#modal").innerHTML = "";
    lf = null;
    if (modalFocus && document.contains(modalFocus)) modalFocus.focus();
  }
  function drawLog() {
    const segs = (key, opts, cls = "") => `<div class="seg ${cls}" role="group">${opts.map(([v, lab]) => `<button type="button" data-lf-set="${key}" data-v="${v}" aria-pressed="${lf[key] === v}" class="${lf[key] === v ? "on" : ""} ${key === "decision" ? "d-" + v.toLowerCase() : ""}">${lab}</button>`).join("")}</div>`;
    $("#modal").innerHTML = `<form id="log-form" novalidate>
      <div class="modal-head"><div><div class="eyebrow">Agent 5 · Auditor</div><h3 id="modal-title">Log decision${lf.lock ? ` · <span class="mono">${esc(lf.ticker)}</span>` : ""}</h3>
        <div class="sub">${badge(lf.mode, "accent")} ${lf.date ? `desk run <span class="mono date">${esc(lf.date)}</span> · ` : ""}recorded at submit time</div></div>
        <button type="button" class="btn btn-ghost" data-modal-close="1">Close</button></div>
      <div class="modal-body">
        ${lf.lock ? "" : `<div class="frow"><label class="field"><span>Ticker</span><input class="input sm" data-lf="ticker" value="${esc(lf.ticker)}" placeholder="NVDA" autocomplete="off" spellcheck="false" maxlength="10"></label><div class="field"><span>Mode</span>${segs("mode", [["swing", "Swing"], ["day", "Day"]])}</div></div>`}
        <div class="frow">
          <div class="field"><span>Decision</span>${segs("decision", [["TAKEN", "Taken"], ["SKIPPED", "Skipped"], ["CLOSED", "Closed"]], "seg-decision")}</div>
          <div class="field"><span>Rules</span>${segs("rules", [["followed", "Followed"], ["broken", "Broken"]])}</div>
          <div class="field"><span>Grade</span>${segs("grade", [["A", "A"], ["B", "B"], ["C", "C"]])}</div>
          <div class="field"><span>Book</span><div class="locked">${badge("PAPER", "pending")}<em>locked</em></div></div></div>
        ${lf.rules === "broken" ? `<label class="field"><span>Broken rule <b class="req">required</b></span><input class="input" data-lf="broken" value="${esc(lf.broken)}" maxlength="200" placeholder="e.g. entered before the 09:35 bar closed"></label>` : ""}
        ${lf.decision === "CLOSED" ? `<div class="frow"><label class="field"><span>P&amp;L $</span><input class="input sm" data-lf="pnl" inputmode="decimal" value="${esc(lf.pnl)}" placeholder="-120.50"></label><label class="field"><span>R multiple</span><input class="input sm" data-lf="r" inputmode="decimal" value="${esc(lf.r)}" placeholder="-0.30"></label></div>` : ""}
        <div class="field"><span>Bear case · three reasons to skip <b class="req">all three required</b></span>
          ${lf.bear.map((b, i) => `<div class="bear"><span class="bear-n">${i + 1}</span><textarea class="input" rows="2" maxlength="300" data-lf-bear="${i}" placeholder="Reason ${i + 1}">${esc(b)}</textarea></div>`).join("")}</div>
        <div class="frow"><label class="field grow"><span>Setup</span><input class="input" data-lf="setup" value="${esc(lf.setup)}" maxlength="200"></label>
          <label class="field grow"><span>Note</span><input class="input" data-lf="note" value="${esc(lf.note)}" maxlength="500" placeholder="optional"></label></div>
        <div class="note bad" id="log-err" ${lf.err ? "" : "hidden"}>${esc(lf.err)}</div>
      </div>
      <div class="modal-foot"><span class="muted">Appends one hash-chained line to data/journal/arca_desk_v1.jsonl through the desk's own validator. Entries cannot be edited afterwards.</span>
        <button type="submit" class="btn btn-accent" ${lf.busy ? "disabled" : ""}>${lf.busy ? "Appending…" : "Append to journal"}</button></div></form>`;
  }
  async function submitLog() {
    const errs = [];
    if (!lf.ticker.trim()) errs.push("enter a ticker");
    if (!lf.decision) errs.push("choose Taken, Skipped or Closed");
    if (lf.rules === "broken" && !lf.broken.trim()) errs.push("name the broken rule");
    if (lf.bear.some((b) => !b.trim())) errs.push("write all three bear-case bullets");
    if (errs.length) { lf.err = errs.join(" · "); drawLog(); return; }
    const body = { mode: lf.mode, ticker: lf.ticker.trim(), decision: lf.decision, rules: lf.rules, grade: lf.grade, book: "PAPER",
      bear_case: lf.bear.map((b) => b.trim()), broken_rules: lf.rules === "broken" ? [lf.broken.trim()] : [], setup: lf.setup.trim(), note: lf.note.trim() };
    if (lf.decision === "CLOSED") {
      if (String(lf.pnl).trim() !== "") body.pnl_usd = numIn(lf.pnl);
      if (String(lf.r).trim() !== "") body.r_multiple = numIn(lf.r);
    }
    lf.busy = true; lf.err = ""; drawLog();
    try {
      const res = await post("/api/desk/log", body);
      closeLog();
      invalidate("/api/desk", "/api/overview");
      toast("pass", `Logged #${int(res.logged)} · ${esc(res.ticker)} ${esc(res.decision)}`,
        `${esc(res.book)} · chain ${esc(res.chain)} · sha <span class="mono">${esc(res.sha256)}</span> · ${int(res.summary?.entries)} entries`,
        `<button class="btn btn-xs" data-go-journal="1">View journal</button>`);
      if (current === "desk") await renderDesk(true);
    } catch (e) {
      if (lf) { lf.busy = false; lf.err = e.message; drawLog(); }
    }
  }

  // ---------------------------------------------------------------- sleeves
  async function renderSleeves(force) {
    const s = await get("/api/sleeves", force);
    const cy = s.cyborg || {}, tl = s.tlt || {};
    let cyHtml;
    if (!cy.present) cyHtml = empty("No CYBORG watchlist saved", "reports/cyborg/leader_v1/watchlist_<date>.json is missing.");
    else {
      const tr = cy.tracker || {}, c = cy.counts || {};
      const funnelKeys = [["tickers_in_store", "Tickers in store"], ["with_complete_windows", "Complete windows"], ["liquid", "Liquid"], ["in_uptrend", "In uptrend"], ["shown", "Shown (top 10)"]];
      const fmax = Math.max(...funnelKeys.map(([k]) => c[k] || 0));
      const funnel = funnelKeys.map(([k, lab], i) => `<div class="funnel-row"><span class="lab">${esc(lab)}</span>${hbar(c[k], fmax, i === funnelKeys.length - 1 ? "fbar last" : "fbar")}<span class="num">${int(c[k])}</span></div>`).join("");
      const maxRs = Math.max(1, ...(cy.top10 || []).map((r) => Math.abs(r.rs_return_pct || 0)));
      const top = (cy.top10 || []).map((r) => `<tr><td class="num">${int(r.rank)}</td><td class="tick">${esc(r.ticker)}</td><td><div class="cell-viz"><span class="num">${pct(r.rs_return_pct)}</span>${rsBar(r.rs_return_pct, maxRs, 96)}</div></td><td class="num">${num(r.rs_percentile, 1)}</td><td class="num">${isNum(r.atr20_pct) ? num(r.atr20_pct) + "%" : dash}</td><td class="num">${num(r.dollar_volume_musd, 1)}</td><td class="date">${r.next_earnings ? esc(r.next_earnings) : '<span class="muted">none listed</span>'}</td><td class="wrap"><span class="clamp">${txt(r.earnings)}</span></td></tr>`).join("");
      const lk = regDrawer(() => ({ title: "CYBORG-LEADER-v1 · limits", html: `<ul class="plain">${(cy.limits || []).map((x) => `<li>${esc(x)}</li>`).join("")}</ul>${kv([["Rules SHA-256", `<span class="hash">${txt(cy.rules_sha256)}</span>`], ["File", `<span class="mono">${txt(cy.file)}</span>`], ["Book", txt(cy.book)]])}` }));
      cyHtml = `<div class="grid g3">
        <div class="card glow-pend"><div class="label">Warm-up ${badge(cy.ranking_mode || "—", cy.warmup_complete ? "pass" : "pending")}</div>
          <div class="ring-wrap">${ring(cy.sessions_stored, cy.sessions_for_full_rule, 120, cy.warmup_complete ? "pass" : "")}<div><div class="sub">sessions stored of the ${int(cy.sessions_for_full_rule)} the 63-session ranking needs</div><div class="sub">list for <span class="date mono">${txt(cy.list_for)}</span></div><div class="sub">as of <span class="date mono">${txt(cy.as_of)}</span></div></div></div></div>
        <div class="card glow-accent"><div class="label">Full-rule countdown</div><div class="hero">${int(cy.days_to_full_rule)}<small>days</small></div><div class="sub">first full-rule list for <span class="mono">${txt(cy.full_rule_from)}</span></div><div class="sub">${badge(cy.evidence_label || "—", "pending")}</div></div>
        <div class="card click" data-drawer="${lk}"><div class="label">Paper tracker ${badge(tr.tracker || tr.status || "—", kindOf(tr.tracker || tr.status), "live")}</div>
          ${kv([["Ledger", tr.ledger ? badge(tr.ledger, kindOf(tr.ledger)) : dash], ["Scored through", `<span class="date mono">${txt(tr.scored_through)}</span>`], ["Clear entries", `<span class="mono">${int(tr.clear_entries)}</span>`], ["Closed", `<span class="mono">${int(tr.clear_closed)}</span>`], ["Mean R (closed)", isNum(tr.clear_mean_r) ? `<span class="mono">${num(tr.clear_mean_r, 3)}R</span> <span class="muted">(n=${int(tr.clear_closed)})</span>` : dash]])}<div class="sub">limits and rule hash ›</div></div>
      </div>
      <div class="grid g-13 section"><div class="card"><div class="label">Screen funnel <span class="muted mono">${esc(cy.list_for || "")}</span></div>${funnel}</div>
        <div>${table(`<th class="num">#</th><th>Ticker</th><th class="num">RS return</th><th class="num">Pctile</th><th class="num">ATR20</th><th class="num">$Vol M</th><th class="date">Next earn.</th><th>Earnings note</th>`, top, "Empty watchlist")}<div class="sub">Relative metrics only. An untested screen that narrows what to look at; not a signal.</div></div></div>`;
    }
    let tlHtml;
    if (!tl.rule_present) tlHtml = empty("TLT verdict rule missing", tl.rule_file || "");
    else {
      const rk = regDrawer(() => ({ title: `${badge(tl.pin, kindOf(tl.pin))} ${esc(tl.title || "TLT rule")}`, html: `${kv([["SHA-256 (file)", `<span class="hash">${txt(tl.sha256)}</span>`], ["SHA-256 (pin)", `<span class="hash">${txt(tl.pinned_sha256)}</span>`], ["File", `<span class="mono">${txt(tl.rule_file)}</span>`]])}<pre class="md">${esc(tl.rule_markdown || "")}</pre>` }));
      const ev = tl.evidence || [];
      const evCol = (e, title) => !e || !e.present ? `<div><h5>${esc(title)}</h5><span class="muted">no outcome row</span></div>`
        : `<div><h5><span>${esc(title)}</span>${badge(e.verdict || "—", kindOf(e.verdict))}</h5>
          <div class="big">${bps(e.net_bps)}</div><div class="sub">net mean · t <span class="mono">${num(e.net_t, 2)}</span> · <span class="mono">${int(e.trades)}</span> trades</div>
          <div class="stat-row">${isNum(e.paired_bps) ? `<div class="stat"><b>${bps(e.paired_bps)}</b><span>paired t ${num(e.paired_t, 2)}</span></div>` : ""}
          ${e.positive_years ? `<div class="stat"><b>${esc(e.positive_years)}</b><span>positive years</span></div>` : ""}
          ${isNum(e.win_rate) ? `<div class="stat"><b>${num(e.win_rate * 100, 1)}%</b><span>win rate</span></div>` : ""}
          ${Array.isArray(e.ci95_net_bps) ? `<div class="stat"><b>${e.ci95_net_bps.map((x) => num(x, 0)).join(" … ")}</b><span>95% CI bps</span></div>` : ""}
          ${isNum(e.cost_stress_bps) ? `<div class="stat"><b>${bps(e.cost_stress_bps)}</b><span>2-tick stress ${e.cost_fragile === false ? "· robust" : ""}</span></div>` : ""}</div>
          <div class="sub mono">${esc(e.window || "")} · rows ${int(e.registration_row)}/${int(e.outcome_row)}</div></div>`;
      const sched = (tl.schedule_2027 || []).map((x) => `<tr><td class="date">${esc(x.entry_date)}</td><td class="date">${esc(x.exit_date)}</td><td>${x.entry_date === tl.next_entry ? badge("next", "pending", "live") : ""}</td></tr>`).join("");
      const regRows = (tl.registry || []).map((r) => `<tr><td class="num">${int(r.row)}</td><td class="date">${txt(r.recorded_at)}</td><td class="mono">${txt(r.name)}</td><td class="dim nowrap">${txt(r.event_type)}</td><td class="hash muted">${short(r.event_id)}</td></tr>`).join("");
      tlHtml = `<div class="grid g3">
        <div class="card glow-accent"><div class="label">First forward paper entry</div><div class="hero">${int(tl.days_to_entry)}<small>days</small></div><div class="sub">entry <span class="mono">${txt(tl.next_entry)}</span> · exit <span class="mono">${txt(tl.next_exit)}</span></div></div>
        <div class="card click glow-pass" data-drawer="${rk}"><div class="label">Verdict rule ${badge(tl.pin, kindOf(tl.pin), "live")}</div><div class="hash dim">${short(tl.sha256, 24)}…</div><div class="sub">${esc(tl.title || "")}</div><div class="sub">${int((tl.sections || []).length)} sections · read the rule ›</div></div>
        <div class="card"><div class="label">Forward journal</div><div class="big">${tl.journal_rows === null ? "0" : int(tl.journal_rows)}<small> rows</small></div><div class="sub">${tl.journal_rows === null ? "the journal file is created at the first paper entry" : "reports/research/tlt_monthend/forward_paper/journal.csv"}</div></div>
      </div>
      <div class="card section"><div class="label">Recorded evidence <span class="muted">native TradingView, exploratory · not validation</span></div><div class="evi">${evCol(ev[0], "Discovery")}${evCol(ev[1], "Out-of-sample")}</div></div>
      <div class="grid g2 section">
        <div>${section("2027 paper schedule", "registry FORWARD-PAPER-1", table(`<th class="date">Entry</th><th class="date">Exit</th><th></th>`, sched, "No schedule on file"))}</div>
        <div>${section("Registry rows", "TLT-MONTHEND-FLOW-v1*", table(`<th class="num">Row</th><th class="date">Date</th><th>Name</th><th>Type</th><th>Event</th>`, regRows, "No rows"))}</div>
      </div>`;
    }
    content.innerHTML = section("CYBORG-LEADER-v1 · Sleeve A", `today <span class="mono">${esc(s.today)}</span>`, cyHtml) + section("TLT-MONTHEND-FLOW-v1 · Sleeve A forward paper", "", tlHtml);
  }

  // ---------------------------------------------------------------- research
  let rFilter = "all", rQuery = "", rRefocus = false;
  const spendCell = (x) => (x.spend_kind === "receipt" ? `<span class="spend receipt" title="${esc(x.spend_sources.join(", "))}">${usdSmart(x.spend_usd)}</span>`
    : x.spend_kind === "paper" ? `<span class="spend paper" title="killed in a read-only screen; no data bought">$0 (paper)</span>`
      : `<span class="spend none" title="no purchase receipt on file">no receipt</span>`);
  const regCell = (x) => (x.registry.length ? `<div class="reg-chips">${x.registry.slice(0, 3).map((g) => `<span class="reg-chip">#${g.row}</span>`).join("")}${x.registry.length > 3 ? `<span class="muted mono">+${x.registry.length - 3}</span>` : ""}</div>` : `<span class="muted">${esc(x.registry_note || "")}</span>`);

  async function renderResearch(force) {
    const r = await get("/api/research", force);
    const de = r.dead_ends || {}, c = de.counts || {}, sp = r.spend || {}, sc = de.spend_counts || {};
    const head = `<div class="grid g4">
      <div class="card"><div class="label">Dead ends audited <span class="muted mono">seeded ${txt(de.seeded)}</span></div><div class="hero">${int((de.rows || []).length)}</div><div class="gap-top">${stackBar(c, 10)}</div>${legend(c)}</div>
      <div class="card glow-pass"><div class="label">Registry ${badge(r.registry?.chain || "—", kindOf(r.registry?.chain), "live")}</div><div class="hero">${int(r.registry?.rows)}</div><div class="sub">rows, every link and checksum re-verified</div></div>
      <div class="card"><div class="label">Research spend</div><div class="hero">${usd(sp.total_usd)}</div><div class="sub">${int((sp.sources || []).filter((x) => x.counted).length)} receipted sources · ${int((sp.unmapped_ledgers || []).length)} unmapped</div></div>
      <div class="card"><div class="label">Spend coverage</div><div class="stat-row"><div class="stat"><b>${int(sc.receipt)}</b><span>with receipts</span></div><div class="stat"><b>${int(sc.paper)}</b><span>$0 paper</span></div><div class="stat"><b>${int(sc.none)}</b><span>no receipt</span></div></div></div></div>`;
    if (!de.present) { content.innerHTML = head + section("DEAD_ENDS", "", empty("DEAD_ENDS.md not found", "")); return; }
    const q = rQuery.toLowerCase();
    const list = de.rows.filter((x) => (rFilter === "all" || x.kind === rFilter) && (!q || JSON.stringify(x).toLowerCase().includes(q)));
    const rows = list.map((x) => {
      const key = regDrawer(() => deDrawer(x));
      return `<tr class="click" tabindex="0" data-drawer="${key}"><td class="wrap"><span class="clamp">${esc(x.family)}</span></td><td>${x.sleeve ? badge("Sleeve " + x.sleeve, "accent") : '<span class="muted">programme</span>'}</td><td><span class="verdict ${esc(x.kind)}">${esc(x.verdict)}</span></td><td class="wrap"><span class="clamp">${txt(x.figures)}</span></td><td class="num">${spendCell(x)}</td><td>${regCell(x)}</td><td class="muted wrap"><span class="clamp">${esc(x.section || "")}</span></td></tr>`;
    }).join("");
    const cats = ["all", ...VERDICT_ORDER.filter((k) => c[k])];
    const tb = `<div class="toolbar"><input class="input" id="r-q" placeholder="Filter dead ends…" value="${esc(rQuery)}"><div class="seg">${cats.map((k) => `<button data-rf="${k}" class="${k === rFilter ? "on" : ""}">${k}${k === "all" ? "" : " " + int(c[k])}</button>`).join("")}</div><span class="muted mono">${int(list.length)} / ${int(de.rows.length)}</span></div>`;
    const decRows = (r.decisions || []).map((d) => `<tr><td class="num">${int(d.row)}</td><td class="date">${txt(d.recorded_at)}</td><td class="mono">${txt(d.name)}</td><td class="dim nowrap">${txt(d.event_type)}</td><td>${d.sleeve ? badge("Sleeve " + d.sleeve, "accent") : '<span class="muted">programme</span>'}</td><td>${badge(d.status || "—", kindOf(d.status))}</td><td class="hash muted">${short(d.event_id)}</td></tr>`).join("");
    const spRows = (sp.sources || []).map((x) => {
      const k = regDrawer(() => ({ title: `${badge(x.status, kindOf(x.status))} ${esc(x.study)}`, html: kv([["Amount", usdSmart(x.spent_usd)], ["Cap / limit", capCell(x.cap_usd)], ["Counted in total", x.counted ? badge("yes", "pass") : badge("no", "pending")], ["Kind", txt(x.kind)], ["Entries / receipts", int(x.entries)], ["File", `<span class="mono">${txt(x.path)}</span>`], ["Registry rows", (x.registry_rows || []).length ? `<span class="mono">${x.registry_rows.slice(0, 20).join(", ")}${x.registry_rows.length > 20 ? " …" : ""}</span>` : dash], ["Basis", txt(x.basis)]]) }));
      return `<tr class="click" tabindex="0" data-drawer="${k}"><td class="mono">${esc(x.study)}</td><td class="dim">${esc(x.kind)}</td><td class="num">${usdSmart(x.spent_usd)}</td><td class="num">${capCell(x.cap_usd)}</td><td class="num">${int(x.entries)}</td><td>${badge(x.status, kindOf(x.status))}</td><td class="mono dim nowrap">${(x.registry_rows || []).length ? `${int(x.registry_rows.length)} rows` : dash}</td></tr>`;
    }).join("");
    content.innerHTML = head + section("DEAD_ENDS ledger", esc(de.file || ""), tb + table(`<th>Family / idea</th><th>Sleeve</th><th>Verdict</th><th>Figures / kill reason</th><th class="num">Spend</th><th>Registry</th><th>Section</th>`, rows, "No matching rows"))
      + section("Spend receipts", esc(sp.note || ""), table(`<th>Source</th><th>Kind</th><th class="num">Amount</th><th class="num">Cap</th><th class="num">Entries</th><th>Status</th><th>Registry</th>`, spRows, "No spend sources") + ((sp.unmapped_ledgers || []).length ? `<div class="note warn">Unmapped ledgers: ${sp.unmapped_ledgers.map(esc).join(", ")}</div>` : ""))
      + section("Registry decisions", "newest first", table(`<th class="num">Row</th><th class="date">Date</th><th>Name</th><th>Type</th><th>Sleeve</th><th>Status</th><th>Event</th>`, decRows, "No decisions"));
    const qi = $("#r-q");
    if (qi && rRefocus) { rRefocus = false; qi.focus(); qi.setSelectionRange(rQuery.length, rQuery.length); }
  }

  function deDrawer(x) {
    const reg = x.registry.length ? table(`<th class="num">Row</th><th class="date">Date</th><th>Name</th><th>Type</th><th>Event</th>`, x.registry.map((g) => `<tr><td class="num">${int(g.row)}</td><td class="date">${txt(g.recorded_at)}</td><td class="mono">${txt(g.name)}</td><td class="dim nowrap">${txt(g.event_type)}</td><td class="hash muted">${short(g.event_id)}</td></tr>`).join("")) : `<span class="muted">${esc(x.registry_note || "")}</span>`;
    return { title: `<span class="verdict ${esc(x.kind)}">${esc(x.kind)}</span> <span>${esc(x.family.slice(0, 64))}${x.family.length > 64 ? "…" : ""}</span>`,
      html: `<div><h4>Family / idea</h4><div>${esc(x.family)}</div></div>
      ${kv([["Verdict", `<span class="verdict ${esc(x.kind)}">${esc(x.status)}</span>`], ["Sleeve", x.sleeve ? badge("Sleeve " + x.sleeve, "accent") : "programme-wide"], ["Section", txt(x.section)], ["Spend", `${spendCell(x)}${x.spend_sources.length ? ` <span class="muted">(${esc(x.spend_sources.join(", "))})</span>` : ""}`]])}
      <div><h4>Figures / kill reason</h4><div class="dim">${txt(x.figures)}</div></div>
      <div><h4>Source</h4><div class="mono dim">${txt(x.source)}</div></div>
      <div><h4>Reopen only if</h4><div class="dim">${txt(x.reopen)}</div></div>
      <div><h4>Registry rows (cited, or matched by study ID)</h4>${reg}</div>` };
  }

  // ---------------------------------------------------------------- governance
  let stepSel = 3;
  async function renderGovernance(force) {
    const g = await get("/api/governance", force);
    const f = g.flags || {};
    const broker = Object.entries(f.broker_execution_enabled || {});
    const brokerOff = broker.length && broker.every(([, v]) => v === false);
    const reg = g.registry || {}, disk = g.disk || {}, sealed = g.sealed || {}, pipe = g.pipeline || {}, sp = g.spend || {};
    const cards = `<div class="grid g4">
      <div class="card ${f.tradingview_automation_stopped ? "glow-pass" : ""}"><div class="label">TradingView automation ${badge(f.tradingview_automation_stopped ? "STOPPED" : "NOT STOPPED", f.tradingview_automation_stopped ? "pass" : "fail", "live")}</div><div class="sub">STOP_TRADINGVIEW_AUTOMATION ${f.tradingview_automation_stopped ? "present" : "absent"}; connector use is data fetch only</div></div>
      <div class="card ${brokerOff ? "glow-pass" : ""}"><div class="label">Broker execution ${badge(brokerOff ? "DISABLED" : "CHECK", brokerOff ? "pass" : "fail", "live")}</div>${kv(broker.map(([k, v]) => [k.replace("configs/", ""), `<span class="mono">${txt(String(v))}</span>`]))}</div>
      <div class="card glow-pass"><div class="label">Registry chain ${badge(reg.chain || "—", kindOf(reg.chain), "live")}</div><div class="big">${int(reg.rows)}<small> rows</small></div><div class="sub mono">${txt(reg.last_name)}</div></div>
      <div class="card"><div class="label">Storage ${badge(disk.flag || "—", kindOf(disk.flag))}</div><div class="big">${num(disk.free_gb, 1)}<small> GB free</small></div><div class="sub">backup ${txt(disk.latest_verified?.status)} · <span class="mono">${txt(disk.latest_verified?.name)}</span></div></div></div>`;
    const steps = pipe.steps || [];
    const stepper = steps.length ? `<div class="card"><div class="stepper">${steps.map((s, i) => `<button class="step ${s.gate ? "gate" : ""} ${i === stepSel ? "sel" : ""}" data-step="${i}"><span class="node">${i + 1}</span><span class="name">${esc(s.step)}</span><span class="who">${esc(s.who)}</span></button>`).join("")}</div>
      <div class="step-detail note ${steps[stepSel]?.gate ? "warn" : ""}"><b>${int(stepSel + 1)} · ${esc(steps[stepSel]?.step)}</b> <span class="muted">(${esc(steps[stepSel]?.who)})</span><br>${esc(steps[stepSel]?.detail)}</div></div>` : empty("No pipeline in the config", "");
    const fams = Object.entries(sealed.families || {});
    const winRows = fams.flatMap(([fam, ws]) => ws.map((w) => {
      const key = regDrawer(() => ({ title: `${badge("protected", "fail")} <span class="mono">${esc(fam)} ${esc(w.from)} → ${esc(w.to || "open")}</span>`, html: `${kv([["Family", txt(fam)], ["From", `<span class="date">${txt(w.from)}</span>`], ["To", `<span class="date">${w.to ? esc(w.to) : "open-ended"}</span>`], ["Reason", txt(w.reason)]])}<div><h4>Exposure records (records, not unlocks)</h4>${w.exposures.length ? `<ul class="plain">${w.exposures.map((e) => `<li class="mono">${esc(e)}</li>`).join("")}</ul>` : `<span class="muted">none</span>`}</div>` }));
      return `<tr class="click" tabindex="0" data-drawer="${key}"><td class="mono">${esc(fam)}</td><td class="date">${esc(w.from)}</td><td class="date">${w.to ? esc(w.to) : '<span class="muted">open-ended</span>'}</td><td class="wrap">${esc(w.reason)}</td><td class="num">${int(w.exposures.length)}</td></tr>`;
    })).join("");
    const cp = g.checkpoint || {};
    const cpRows = (cp.items || []).map((i) => `<tr><td class="wrap"><b>${esc(i.title)}</b>${i.detail ? `<div class="muted clamp">${esc(i.detail)}</div>` : ""}</td></tr>`).join("");
    const spRows = (sp.sources || []).map((x) => `<tr><td class="mono">${esc(x.study)}</td><td class="num">${usdSmart(x.spent_usd)}</td><td class="num">${capCell(x.cap_usd)}</td><td>${badge(x.status, kindOf(x.status))}</td></tr>`).join("");
    content.innerHTML = cards
      + section("Research pipeline", `${esc(pipe.source || "")} · only the main session registers or runs, after owner approval`, stepper)
      + section("Protected windows", `${esc(sealed.guard || "")} · ${int(sealed.exposure_records)} exposure records · ${int((sealed.releases || []).length)} releases`, table(`<th>Family</th><th class="date">From</th><th class="date">To</th><th>Reason</th><th class="num">Exposures</th>`, winRows, "No windows"))
      + `<div class="grid g2 section"><div>${section("Checkpoint headlines", `last updated <span class="mono">${txt(cp.last_updated)}</span>`, cp.present ? table("<th>Item</th>", cpRows) : empty("Checkpoint not found", ""))}</div>
         <div>${section("Spend caps", `${usd(sp.total_usd)} counted`, table(`<th>Source</th><th class="num">Amount</th><th class="num">Cap</th><th>Status</th>`, spRows))}</div></div>`;
  }

  // ------------------------------------------------------------------ router
  let current = "overview";
  async function route(force = false) {
    const name = (location.hash.replace(/^#\/?/, "") || "overview").split("/")[0];
    const changed = name !== current;
    current = VIEWS[name] ? name : "overview";
    const v = VIEWS[current];
    $("#view-eyebrow").textContent = v.eyebrow;
    $("#view-title").textContent = v.title;
    $("#view-sub").textContent = v.sub;
    document.title = `${v.title} · Arca`;
    document.querySelectorAll("#nav a").forEach((a) => a.classList.toggle("active", a.dataset.view === current));
    drawers.clear();
    if (!content.innerHTML || force) content.innerHTML = `<div class="empty"><b>Loading…</b>reading repo files</div>`;
    try {
      await v.render(force);
      if (changed || force) { content.classList.remove("stagger"); void content.offsetWidth; content.classList.add("stagger"); }
      $("#refreshed").textContent = "read " + new Date().toLocaleTimeString("en-US", { hour12: false });
    } catch (e) {
      content.innerHTML = `<div class="note bad">Could not load this view: ${esc(e.message)}</div>${empty("Is the portal server running?", ".venv/bin/python scripts/arca_portal.py")}`;
    }
  }

  // ------------------------------------------------------------------ drawer
  const drawer = $("#drawer"), backdrop = $("#drawer-backdrop");
  let lastFocus = null;
  function openDrawer(key) {
    const fn = drawers.get(key);
    if (!fn) return;
    const d = fn();
    lastFocus = document.activeElement;
    $("#drawer-title").innerHTML = d.title;
    $("#drawer-body").innerHTML = d.html;
    backdrop.hidden = false;
    drawer.classList.add("open");
    drawer.setAttribute("aria-hidden", "false");
    $("#drawer-close").focus();
  }
  function closeDrawer() {
    drawer.classList.remove("open");
    drawer.setAttribute("aria-hidden", "true");
    backdrop.hidden = true;
    if (lastFocus) lastFocus.focus();
  }

  // ------------------------------------------------------------------ palette (⌘K)
  const pal = $("#palette-backdrop"), pin = $("#palette-input"), plist = $("#palette-list");
  let palItems = [], palShown = [], palSel = 0;
  async function buildIndex() {
    const items = Object.entries(VIEWS).map(([k, v]) => ({ type: "view", label: v.title, go: k }));
    const settle = async (p) => { try { return await get(p); } catch { return null; } };
    const [r, s, d] = await Promise.all([settle("/api/research"), settle("/api/sleeves"), settle("/api/desk")]);
    (r?.dead_ends?.rows || []).forEach((x) => items.push({ type: "dead end", label: x.family, hint: x.verdict, kind: x.kind === "killed" ? "fail" : "pending", go: "research", drawer: () => deDrawer(x) }));
    (r?.decisions || []).forEach((x) => items.push({ type: "registry", label: `#${x.row} ${x.name}`, hint: x.status, kind: kindOf(x.status), go: "research" }));
    (s?.cyborg?.top10 || []).forEach((x) => items.push({ type: "cyborg", label: `${x.ticker} · rank ${x.rank}`, hint: pct(x.rs_return_pct), go: "sleeves" }));
    (d?.swing?.rows || []).forEach((x) => items.push({ type: "swing", label: x.ticker, hint: x.failed?.length ? "✕ " + x.failed.join(" · ") : x.status, kind: x.kind, go: "desk", tab: "swing", drawer: () => swingDrawer(x, d.thresholds || {}) }));
    (d?.day?.rows || []).forEach((x) => items.push({ type: "day", label: x.ticker, hint: x.status.split(":")[0], kind: x.kind, go: "desk", tab: "day", drawer: () => dayDrawer(x) }));
    return items;
  }
  function drawPalette() {
    const terms = pin.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
    palShown = palItems.filter((i) => { const h = `${i.type} ${i.label} ${i.hint || ""}`.toLowerCase(); return terms.every((t) => h.includes(t)); }).slice(0, 60);
    palSel = Math.min(palSel, Math.max(0, palShown.length - 1));
    plist.innerHTML = palShown.length ? palShown.map((i, n) => `<li data-pi="${n}" class="${n === palSel ? "sel" : ""}"><span class="p-type">${esc(i.type)}</span><span class="p-main">${esc(i.label)}</span>${i.hint ? badge(String(i.hint), i.kind || "") : ""}</li>`).join("") : `<li class="muted">No match</li>`;
    plist.querySelector(".sel")?.scrollIntoView({ block: "nearest" });
  }
  async function openPalette() {
    pal.hidden = false;
    pin.value = "";
    palSel = 0;
    plist.innerHTML = `<li class="muted">Indexing…</li>`;
    pin.focus();
    palItems = await buildIndex();
    drawPalette();
  }
  const closePalette = () => { pal.hidden = true; };
  async function choose(i) {
    if (!i) return;
    closePalette();
    if (i.tab) deskTab = i.tab;
    if (location.hash !== `#/${i.go}`) { location.hash = `#/${i.go}`; await new Promise((r) => setTimeout(r, 0)); await route(); }
    else if (i.tab) await route();
    if (i.drawer) openDrawer(regDrawer(i.drawer));
  }

  // ------------------------------------------------------------------ events
  document.addEventListener("click", (e) => {
    const t = e.target.closest("[data-log],[data-log-new],[data-lf-set],[data-modal-close],[data-fetch],[data-calc-toggle],[data-calc-mode],[data-go-journal],[data-drawer],[data-go],[data-desk-tab],[data-rf],[data-pi],[data-step]");
    if (!t) return;
    if (t.dataset.log) { e.preventDefault(); e.stopPropagation(); const [m, tk] = t.dataset.log.split(":"); openLog(m, tk); }
    else if (t.dataset.logNew) openLog(null, "");
    else if (t.dataset.lfSet && lf) {
      const k = t.dataset.lfSet, v = t.dataset.v;
      lf[k] = k === "grade" && lf.grade === v ? "" : v;
      if (k === "decision" && v !== "CLOSED") { lf.pnl = ""; lf.r = ""; }
      lf.err = "";
      drawLog();
      $(`#modal [data-lf-set="${k}"][data-v="${v}"]`)?.focus();
    }
    else if (t.dataset.modalClose) closeLog();
    else if (t.dataset.fetch) startFetch(t.dataset.fetch);
    else if (t.dataset.calcToggle) { calcOpen = !calcOpen; repaintCalcPanel(); if (calcOpen) { $("#calc-panel [data-calc='entry']")?.focus(); sizeNow(); } }
    else if (t.dataset.calcMode) { calc.mode = t.dataset.calcMode; calcRes = null; calcErr = ""; repaintCalcPanel(); sizeNow(); }
    else if (t.dataset.goJournal) { deskTab = "journal"; if (current !== "desk") location.hash = "#/desk"; else route(); }
    else if (t.dataset.drawer) { e.preventDefault(); openDrawer(t.dataset.drawer); }
    else if (t.dataset.go) location.hash = `#/${t.dataset.go}`;
    else if (t.dataset.deskTab) { deskTab = t.dataset.deskTab; route(); }
    else if (t.dataset.rf) { rFilter = t.dataset.rf; route(); }
    else if (t.dataset.pi) choose(palShown[Number(t.dataset.pi)]);
    else if (t.dataset.step) { stepSel = Number(t.dataset.step); route(); }
  });
  document.addEventListener("input", (e) => {
    if (e.target.id === "r-q") { rQuery = e.target.value; rRefocus = true; clearTimeout(window.__rq); window.__rq = setTimeout(route, 140); }
    if (e.target === pin) { palSel = 0; drawPalette(); }
    const ds = e.target.dataset || {};
    if (ds.calc) { calc[ds.calc] = e.target.value; clearTimeout(calcTimer); calcTimer = setTimeout(sizeNow, 160); }
    if (ds.lf && lf) lf[ds.lf] = e.target.value;
    if (ds.lfBear && lf) lf.bear[Number(ds.lfBear)] = e.target.value;
  });
  document.addEventListener("submit", (e) => { if (e.target.id === "log-form") { e.preventDefault(); if (lf && !lf.busy) submitLog(); } });
  document.addEventListener("keydown", (e) => {
    const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName || "");
    if (!$("#modal-backdrop").hidden) {
      if (e.key === "Escape") { e.preventDefault(); closeLog(); }
      else if (e.key === "Tab") {
        const f = [...document.querySelectorAll("#modal button:not([disabled]), #modal input, #modal textarea")];
        if (f.length) {
          const i = f.indexOf(document.activeElement);
          if (e.shiftKey && i <= 0) { e.preventDefault(); f[f.length - 1].focus(); }
          else if (!e.shiftKey && i === f.length - 1) { e.preventDefault(); f[0].focus(); }
        }
      }
      return;
    }
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") { e.preventDefault(); pal.hidden ? openPalette() : closePalette(); return; }
    if (!pal.hidden) {
      if (e.key === "Escape") closePalette();
      else if (e.key === "ArrowDown") { e.preventDefault(); palSel = Math.min(palSel + 1, palShown.length - 1); drawPalette(); }
      else if (e.key === "ArrowUp") { e.preventDefault(); palSel = Math.max(palSel - 1, 0); drawPalette(); }
      else if (e.key === "Enter") { e.preventDefault(); choose(palShown[palSel]); }
      return;
    }
    if (e.key === "Escape" && drawer.classList.contains("open")) { closeDrawer(); return; }
    if (e.key === "Enter" && document.activeElement?.dataset?.drawer) { openDrawer(document.activeElement.dataset.drawer); return; }
    if (typing || e.metaKey || e.ctrlKey || e.altKey) return;
    const keys = Object.keys(VIEWS);
    if (/^[1-5]$/.test(e.key)) location.hash = `#/${keys[Number(e.key) - 1]}`;
    else if (e.key.toLowerCase() === "r") refresh();
    else if (e.key === "/") { e.preventDefault(); openPalette(); }
  });
  pal.addEventListener("click", (e) => { if (e.target === pal) closePalette(); });
  $("#modal-backdrop").addEventListener("mousedown", (e) => { if (e.target.id === "modal-backdrop") closeLog(); });
  backdrop.addEventListener("click", closeDrawer);
  $("#drawer-close").addEventListener("click", closeDrawer);
  $("#open-palette").addEventListener("click", openPalette);
  $("#refresh").addEventListener("click", () => refresh());
  window.addEventListener("hashchange", () => route());

  function refresh() { Object.keys(cache).forEach((k) => delete cache[k]); route(true); health(); }

  async function health() {
    const foot = $("#sidebar-foot");
    try {
      const h = await get("/api/health", true);
      foot.innerHTML = `<div class="foot-row"><span class="dot dot-pass"></span><span>server ${esc(h.status)} · v${esc(h.version)}</span></div>
        <div class="foot-row"><span class="dot dot-muted"></span><span>scoped writes · 127.0.0.1</span></div>
        <div class="foot-row">${esc(String(h.time_et).replace("T", " ").slice(0, 16))} ET</div>`;
    } catch {
      foot.innerHTML = `<div class="foot-row"><span class="dot dot-fail"></span><span>server unreachable</span></div>`;
    }
  }

  current = "";
  health();
  getSession().catch(() => null);
  pollFetch();
  route();
  setInterval(health, 60000);
})();
