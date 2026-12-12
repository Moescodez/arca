// Research record: renders the saved record.json. Every number shown is a field of that file.
(function () {
  const $ = (id) => document.getElementById(id);
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
  const money = (v) => (v === null || v === undefined ? "n/a" : (v < 0 ? "-$" : "$") + Math.abs(v).toLocaleString("en-US", { maximumFractionDigits: 0 }));
  const cell = (tr, text, cls) => { const td = document.createElement("td"); td.textContent = text; if (cls) td.className = cls; tr.appendChild(td); return td; };
  const sign = (v) => (v > 0 ? "num gain" : v < 0 ? "num loss" : "num");
  let record = null;

  function options(select, values, all) {
    select.textContent = "";
    if (all) { const o = document.createElement("option"); o.value = ""; o.textContent = "All"; select.appendChild(o); }
    values.forEach((v) => { const o = document.createElement("option"); o.value = v; o.textContent = v; select.appendChild(o); });
  }

  function standing(a) {
    const dl = $("answers");
    [["Tested", a.tested], ["Current rows with at least 30 trades, positive net and positive stress", a.found.length ? a.found : ["None"]], ["Across periods", a.persistence], ["Uncertain", a.uncertain], ["Next", a.next]].forEach(([k, v]) => {
      const dt = document.createElement("dt"); dt.textContent = k; const dd = document.createElement("dd");
      if (Array.isArray(v)) { const ul = document.createElement("ul"); v.forEach((x) => { const li = document.createElement("li"); li.textContent = x; ul.appendChild(li); }); dd.appendChild(ul); } else dd.textContent = v;
      dl.append(dt, dd);
    });
    $("standing").hidden = false;
  }

  function cross(rows) {
    const body = $("cross-rows");
    rows.forEach((c) => {
      const tr = document.createElement("tr");
      cell(tr, c.market); cell(tr, c.earlier_trades, "num"); cell(tr, money(c.earlier_net_usd), sign(c.earlier_net_usd)); cell(tr, c.earlier_disposition, "small");
      cell(tr, c.later_trades, "num"); cell(tr, money(c.later_net_usd), sign(c.later_net_usd)); cell(tr, c.later_disposition, "small");
      body.appendChild(tr);
    });
    $("cross").hidden = !rows.length;
  }

  function why(analysis) {
    if (!analysis) return;
    $("why-note").textContent = analysis.classification + " A 2R target breaks even at about a one-in-three target rate before costs.";
    const body = $("why-rows");
    Object.entries(analysis.splits).forEach(([name, split]) => {
      const verdict = split.degenerate ? "one group empty" : split.consistent ? "same group better in both windows" : "better group reverses";
      Object.entries(split.cells).forEach(([group, byWindow]) => {
        Object.entries(byWindow).forEach(([wdw, s]) => {
          const tr = document.createElement("tr");
          cell(tr, name + " (" + verdict + ")", "small"); cell(tr, group); cell(tr, wdw); cell(tr, s.trades, "num"); cell(tr, money(s.net_usd), sign(s.net_usd));
          cell(tr, s.mean_r === null ? "n/a" : s.mean_r.toFixed(3), sign(s.mean_r)); cell(tr, s.target_rate === null ? "n/a" : Math.round(s.target_rate * 100) + "%", "num");
          body.appendChild(tr);
        });
      });
    });
    $("why").hidden = false;
  }

  function table() {
    const market = $("f-market").value, model = $("f-model").value, family = $("f-family").value, min = Number($("f-min").value), current = $("f-current").checked;
    const rows = record.rows.filter((r) => (!market || r.market === market) && (!model || r.execution_model === model) && (!family || r.family === family) && r.trades >= min && (!current || r.current));
    const body = $("rows"); body.textContent = "";
    // Grouped by execution model and sorted by net inside each group, so no ranking crosses models.
    const groups = {};
    rows.forEach((r) => (groups[r.execution_model] = groups[r.execution_model] || []).push(r));
    Object.keys(groups).sort().forEach((m) => {
      const head = document.createElement("tr"); head.className = "model-head"; const td = cell(head, m + " · " + groups[m].length + " rows"); td.colSpan = 13; body.appendChild(head);
      groups[m].sort((a, b) => (b.net_usd || 0) - (a.net_usd || 0)).forEach((r) => {
        const tr = document.createElement("tr");
        cell(tr, r.market); cell(tr, r.experiment_id, "id"); cell(tr, r.family); cell(tr, r.timeframe); cell(tr, r.window.split(",")[0]); cell(tr, r.trades, "num");
        cell(tr, money(r.net_usd), sign(r.net_usd)); const s = cell(tr, money(r.stress_net_usd), sign(r.stress_net_usd)); const kind = document.createElement("div"); kind.className = "kind"; kind.textContent = r.stress_kind || ""; s.appendChild(kind);
        cell(tr, money(r.max_drawdown_usd), "num"); cell(tr, r.disposition || r.status, "small"); cell(tr, r.reproducibility, "small"); cell(tr, r.native_comparison, "small"); cell(tr, r.independent_validation, "small");
        body.appendChild(tr);
      });
    });
    $("count").textContent = rows.length + " of " + record.row_count + " rows. Within each model, sorted by net. Stress figures differ by study, so each states how it was computed.";
  }

  function coverage(items) {
    const body = $("coverage-rows");
    items.forEach((c) => { const tr = document.createElement("tr"); ["market", "asset", "data", "dates", "evaluation_sessions", "research_used", "status"].forEach((k) => cell(tr, c[k], k === "evaluation_sessions" ? "num" : "")); body.appendChild(tr); });
    $("coverage").hidden = false;
  }

  function intel(mi) {
    if (!mi) return;
    const s = mi.summary;
    $("intel-note").textContent = s.comparable_units + " comparable units: one frozen engine, one development window, " + s.markets.length + " markets. " +
      Object.entries(s.grades).map(([k, v]) => v + " " + k.replace(/_/g, " ").toLowerCase()).join(", ") + ". Development results only; nothing is independently validated, and no unit survives a multiple-testing correction.";
    $("intel-rows").innerHTML = mi.by_market.map((r) => "<tr><td>" + esc(r.market) + "</td><td>" + esc(r.strongest) + "</td><td>" + r.trades + "</td><td>" + r.expectancy_r.toFixed(3) + "</td><td>" + r.total_r.toFixed(1) + "</td><td>" + money(r.net_usd) + "</td><td>" + (r.stress_net_usd === null ? "—" : money(r.stress_net_usd) + " (" + esc(r.stress_kind) + ")") + "</td><td>" + esc(r.grade.replace(/_/g, " ").toLowerCase()) + "</td><td>" + esc(r.decision) + "</td></tr>").join("");
    $("intel").hidden = false;
  }

  fetch("/api/futures-research/record").then((r) => (r.ok ? r.json() : r.json().then((e) => Promise.reject(new Error(e.detail || r.status))))).then((data) => {
    record = data;
    $("meta").textContent = data.row_count + " result rows across " + data.registrations_total + " registered trials. Built " + data.created_at.slice(0, 16).replace("T", " ") + " UTC from saved files by scripts/build_strategy_market_record.py.";
    options($("f-market"), [...new Set(data.rows.map((r) => r.market))].sort(), true);
    options($("f-model"), Object.keys(data.counts_by_model).sort(), true);
    options($("f-family"), [...new Set(data.rows.map((r) => r.family))].sort(), true);
    $("f-model").value = "trade_first_ioc_atr_limit";
    ["f-market", "f-model", "f-family", "f-min", "f-current"].forEach((id) => $(id).addEventListener("change", table));
    intel(data.market_intelligence); standing(data.answers); cross(data.persistence || []); why(data.c1_trade_analysis); table(); coverage(data.coverage);
    $("all").hidden = false; $("status").textContent = "";
  }).catch((err) => { $("status").textContent = "Could not load the record: " + err.message; $("status").className = "bad"; });
})();
