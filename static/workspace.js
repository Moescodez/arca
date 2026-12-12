'use strict';
const $ = s => document.querySelector(s);
const esc = v => String(v ?? '—').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmt = (v, digits=2) => v == null ? 'Unavailable' : Number(v).toLocaleString(undefined,{maximumFractionDigits:digits});
let state={}, packet=null, selected='', loadVersion=0, marketRows=[];
const planDrafts=new Map();
const money=v=>v==null?'Unavailable':'$'+Number(v).toLocaleString(undefined,{minimumFractionDigits:2,maximumFractionDigits:2});
const dateLabel=v=>!v?'Not dated':String(v).slice(0,10);
async function api(path, body, method) {
 const controller=new AbortController();
 const timer=setTimeout(()=>controller.abort(),30000);
 try {
  const response=await fetch('/api/workspace/'+path,{method:method||(body?'POST':'GET'),headers:{'Content-Type':'application/json','X-Workspace-Request':'1'},body:body?JSON.stringify(body):undefined,signal:controller.signal});
  const isJSON=(response.headers.get('content-type')||'').includes('application/json');
  const data=isJSON?await response.json():{};
  if(!response.ok){
   const detail=Array.isArray(data.detail)?data.detail.map(x=>`${x.loc?.slice(1).join(' ')||'Input'}: ${x.msg}`).join('\n'):data.detail||data.error;
   throw new Error(detail||(response.status===401?'Sign in to access this workspace.':`Request failed (${response.status}). Try again.`));
  }
  if(!isJSON)throw new Error('The server returned an unexpected response. Reload the page and try again.');
  return data;
 } catch(e){
  if(e.name==='AbortError')throw new Error('The request took too long. Your input is still here; check the server and retry.');
  if(e instanceof TypeError)throw new Error('Cannot reach the local server. Check that the app is running, then retry.');
  throw e;
 } finally {clearTimeout(timer);}
}
function message(text,kind='success'){const box=$('#message');box.textContent=text;box.hidden=!text;box.dataset.kind=kind;}
async function action(work,control){
 const button=control||document.activeElement;
 if(button?.dataset?.busy==='1')return;
 const isButton=button?.tagName==='BUTTON';
 if(isButton){button.dataset.busy='1';button.disabled=true;button.setAttribute('aria-busy','true');}
 try{message('');await work();}catch(e){message(e.message,'error');}
 finally{if(isButton){delete button.dataset.busy;button.disabled=false;button.removeAttribute('aria-busy');}}
}
function card(title, body){return `<article><h3>${esc(title)}</h3>${body}</article>`;}
function badge(v){const text=String(v??'Unavailable');const tone=/^(recent|available|closed)$/i.test(text)?'good':/stale|missing|blocked|unknown|unverified|invalidated/i.test(text)?'warning':'muted';return `<span class="badge" data-tone="${tone}">${esc(text.replaceAll('_',' '))}</span>`;}
function table(headers,rows){return `<div class="table-wrap"><table><thead><tr>${headers.map(h=>`<th>${esc(h)}</th>`).join('')}</tr></thead><tbody>${rows.length?rows.map(r=>`<tr>${r.map(v=>`<td>${esc(v)}</td>`).join('')}</tr>`).join(''):`<tr><td class="empty-table" colspan="${headers.length}">No records to display.</td></tr>`}</tbody></table></div>`;}
function evidenceValue(value,depth=0){
 if(value==null||value==='')return '<span class="muted">Not available</span>';
 if(typeof value==='boolean')return value?'Yes':'No';
 if(Array.isArray(value))return value.length?`<ul>${value.map(v=>`<li>${evidenceValue(v,depth+1)}</li>`).join('')}</ul>`:'<span class="muted">None recorded</span>';
 if(typeof value==='object')return depth<5?objectView(value,depth+1):'<span class="muted">Nested evidence requires source review.</span>';
 return esc(value);
}
function objectView(data,depth=0){return `<dl class="evidence-fields">${Object.entries(data||{}).map(([key,value])=>`<div class="evidence-field"><dt>${esc(key.replaceAll('_',' '))}</dt><dd>${evidenceValue(value,depth)}</dd></div>`).join('')}</dl>`;}
function requireTicker(){if(!selected)throw new Error('Open a ticker first.');return selected;}
function showTab(name){
 const panel=document.getElementById(name);
 if(!panel?.classList.contains('panel'))name='overview';
 document.querySelectorAll('.panel').forEach(p=>p.hidden=p.id!==name);
 document.querySelectorAll('[data-tab]').forEach(b=>{b.classList.toggle('active',b.dataset.tab===name);b.setAttribute('aria-pressed',String(b.dataset.tab===name));});
 history.replaceState(null,'',location.pathname+location.search+'#'+name);
}
function saveDraft(){if(selected)planDrafts.set(selected,Object.fromEntries(new FormData($('#plan-form'))));}
function restoreDraft(){const form=$('#plan-form');form.reset();form.elements.namedItem('id').value='';for(const [k,v] of Object.entries(planDrafts.get(selected)||{})){const field=form.elements.namedItem(k);if(field)field.value=v??'';}updatePlanPreview();}
function updatePlanPreview(){
 const f=$('#plan-form').elements,entry=Number(f.entry.value),stop=Number(f.stop.value),target=Number(f.target.value),budget=Number(f.risk_budget.value);
 $('#plan-ticker').textContent=selected?`Scenario for ${selected} · Unsaved drafts are retained while switching tickers in this tab.`:'Select a ticker first.';
 const valid=entry>0&&stop>0&&target>0&&budget>0&&(f.direction.value==='long'?stop<entry&&entry<target:target<entry&&entry<stop);
 $('#plan-preview').innerHTML=valid?`<div><span>Reward / risk</span><strong>${fmt(Math.abs(target-entry)/Math.abs(entry-stop))}×</strong></div><div><span>Hypothetical shares</span><strong>${fmt(Math.floor(budget/Math.abs(entry-stop)),0)}</strong></div><div><span>Notional exposure</span><strong>${money(Math.floor(budget/Math.abs(entry-stop))*entry)}</strong></div>`:'Enter an ordered entry, stop and target to calculate the scenario.';
}
async function reload(){state=await api('state');renderState();}
function renderState(){
 $('#watchlist').innerHTML=(state.watchlist||[]).map(x=>`<div class="ticker-row"><button data-symbol="${esc(x.ticker)}">${esc(x.ticker)}</button><button class="secondary" data-remove="watch" data-id="${esc(x.id)}" aria-label="Remove ${esc(x.ticker)}">×</button></div>`).join('')||'<p class="muted">Add stocks and ETFs you follow.</p>';
 $('#universe').innerHTML=(state.available_tickers||[]).map(t=>`<button class="${t===selected?'selected':''}" data-symbol="${esc(t)}">${esc(t)}</button>`).join('');
 const plans=(state.plans||[]).filter(p=>!selected||p.ticker===selected);
 $('#plans').innerHTML=plans.map(p=>card(`${p.ticker} · ${p.direction} scenario`,badge(p.status)+badge(`R/R ${fmt(p.reward_risk)}`)+`<p>${esc(p.thesis)}</p><p>Entry ${fmt(p.entry)} · Stop ${fmt(p.stop)} · Target ${fmt(p.target)}</p><p>Hypothetical shares ${fmt(p.hypothetical_shares,0)} · Notional $${fmt(p.notional)} · Outcome ${p.realized_r==null?'Pending':fmt(p.realized_r)+' R before costs'}</p><p class="muted">Evidence as of ${esc(p.evidence?.as_of)} · ${esc(p.evidence?.status)} · Review ${esc(p.review_date||'not set')}</p><p>${esc(p.outcome)}</p><button class="secondary" data-edit-plan="${esc(p.id)}">Review / update</button>`)).join('')||'<p class="muted">No scenarios for this ticker yet.</p>';
 $('#alerts-list').innerHTML=(state.alerts||[]).map(a=>card(`${a.ticker} · ${a.field}`,`<p>${esc(a.operator)} ${fmt(a.threshold)}</p><button class="secondary" data-remove="alert" data-id="${esc(a.id)}">Remove condition</button>`)).join('');
 $('#filings').innerHTML=(state.filings||[]).filter(f=>f.ticker===selected).map(f=>card(`${f.document_type} · ${f.ticker} · ${f.period_of_report||'Report date unavailable'}`,`<p>${esc(f.owners.join(', '))}</p><p class="muted">${esc(f.verification)}</p>${table(['Date','Kind','Code','Meaning','Shares','Price','Direction'],f.transactions.map(t=>[t.date,t.kind,t.code,t.description,fmt(t.shares),fmt(t.price),t.direction]))}<details><summary>Footnotes</summary>${f.footnotes.map(t=>`<p>${esc(t)}</p>`).join('')}</details><a href="${esc(f.source_url)}" target="_blank" rel="noopener noreferrer">Original filing ↗</a>`)).join('')||'<p class="muted">No public disclosures imported for this symbol.</p>';
}
async function openTicker(ticker){
 if($('#plan-form').dataset.busy==='1')throw new Error('Wait for the scenario to finish saving before switching tickers.');
 saveDraft();
 const version=++loadVersion;
 const next=await api('research/'+encodeURIComponent(ticker.trim()));
 if(version!==loadVersion)return;
 packet=next;selected=next.ticker;$('#symbol').value=selected;
 history.replaceState(null,'','?ticker='+encodeURIComponent(selected)+location.hash);
 $('#heading').textContent=selected+' · Research workspace';
 $('#snapshot-title').textContent=selected+' research overview';
 $('#snapshot-detail').textContent='Review the saved market snapshot, compare desk evidence, and record your scenario with its source date.';
 $('#legacy').href='/research/ticker/'+encodeURIComponent(selected);
 $('#forge-context-link').href='/api/workspace/vp/context/'+encodeURIComponent(selected);
 $('#sec-search').href='https://www.sec.gov/edgar/search/#/q='+encodeURIComponent(selected)+'&filter_forms=4%252C4%252FA';
 const s=packet.source,m=packet.technicals;
 $('#source').dataset.status=s.status;
 $('#source').textContent=`Daily data: ${s.status} · Last bar: ${s.as_of||'unavailable'} · Source: ${s.provider||'unavailable'}. Opening this page does not refresh market data.`;
 $('#metrics').innerHTML=[['Daily close',money(m.close)],['Relative volume',m.rvol==null?'Unavailable':fmt(m.rvol)+'×'],['Prior range low',money(m.support)],['Prior range high',money(m.resistance)]].map(([k,v])=>`<div class="metric"><span>${esc(k)}</span><strong>${esc(v)}</strong></div>`).join('');
 $('#guidance').innerHTML=packet.guidance.map((g,i)=>card(`${i+1}. ${g.step}`,badge(g.status)+`<p>${esc(g.detail)}</p>`)).join('');
 $('#context').innerHTML=badge(packet.market_context.status)+`<p class="muted">As of ${esc(packet.market_context.as_of)}</p>`+objectView(packet.market_context.data);
 $('#technical-details').innerHTML=card('Trend',objectView({SMA20:m.sma_20==null?null:fmt(m.sma_20),SMA50:m.sma_50==null?null:fmt(m.sma_50),SMA200:m.sma_200==null?null:fmt(m.sma_200)}))+card('Participation',objectView({volume:fmt(m.volume,0),'prior 20 average':fmt(m.prior_20_average_volume,0),'RVOL':fmt(m.rvol),'close location':m.close_location==null?'Unavailable':fmt(m.close_location*100)+'% from bar low'}))+card('Range review',objectView({'close above prior range':m.above_prior_range,'volume >= 1.5×':m.volume_expansion,'method':m.level_method}));
 $('#company-sections').innerHTML=Object.entries(packet.sections).map(([k,s])=>card(k.replaceAll('_',' '),badge(s.status)+`<p class="muted">As of ${esc(s.as_of)} · ${esc(s.verification)}</p>`+(Object.keys(s.data).length?sectionContent(k,s.data):'<p>Evidence unavailable.</p>'))).join('');
 restoreDraft();
 $('#backtest-results').replaceChildren();$('#backtest-evidence').replaceChildren();$('#alert-results').replaceChildren();
 drawChart();renderState();renderAgents();
}
function drawChart(){
 const rows=(packet?.bars||[]).slice(-Number($('#chart-window').value));
 if(!rows.length){$('#chart').textContent='No valid daily OHLCV cache. No synthetic chart is displayed.';$('#chart-note').textContent='';return;}
 const w=1000,h=420,left=65,right=20,top=18,bottom=275,volTop=320,volBottom=390;
 const lo=Math.min(...rows.map(b=>b.low)),hi=Math.max(...rows.map(b=>b.high)),range=hi-lo||1;
 const maxVol=Math.max(...rows.map(b=>b.volume))||1;
 const x=i=>left+(i+.5)*(w-left-right)/rows.length,y=p=>bottom-(p-lo)/range*(bottom-top);
 const candle=Math.max(1,Math.min(9,(w-left-right)/rows.length*.65));
 let svg=`<svg viewBox="0 0 ${w} ${h}" role="img" aria-label="${esc(selected)} daily candlestick and volume chart"><title>${esc(selected)} daily OHLCV · ${esc(rows[0].date)} to ${esc(rows.at(-1).date)}</title>`;
 for(let i=0;i<5;i++){const p=lo+range*i/4;svg+=`<line x1="${left}" x2="${w-right}" y1="${y(p)}" y2="${y(p)}" stroke="#29384b"/><text x="0" y="${y(p)+4}" fill="#a4b3c6" font-size="12">${fmt(p)}</text>`;}
 rows.forEach((b,i)=>{const c=b.close>=b.open?'#67dec3':'#f29292';svg+=`<g><title>${esc(b.date)} O ${fmt(b.open)} H ${fmt(b.high)} L ${fmt(b.low)} C ${fmt(b.close)} V ${fmt(b.volume,0)}</title><line x1="${x(i)}" x2="${x(i)}" y1="${y(b.high)}" y2="${y(b.low)}" stroke="${c}"/><rect x="${x(i)-candle/2}" y="${Math.min(y(b.open),y(b.close))}" width="${candle}" height="${Math.max(1,Math.abs(y(b.open)-y(b.close)))}" fill="${c}"/><rect x="${x(i)-candle/2}" y="${volBottom-b.volume/maxVol*(volBottom-volTop)}" width="${candle}" height="${b.volume/maxVol*(volBottom-volTop)}" fill="${c}" opacity=".55"/></g>`;});
 svg+=`<text x="${left}" y="310" fill="#a4b3c6" font-size="12">Daily volume</text><text x="${left}" y="412" fill="#a4b3c6" font-size="12">${esc(rows[0].date)}</text><text x="${w-100}" y="412" fill="#a4b3c6" font-size="12">${esc(rows.at(-1).date)}</text></svg>`;
 $('#chart').innerHTML=svg;$('#chart-note').textContent=`${rows.length} saved sessions · ${packet.source.provider}. Hover a candle for OHLCV. ${packet.technicals.limitations}`;
}
document.addEventListener('click',e=>{const b=e.target.closest('button');if(!b)return;
 if(b.dataset.tab)showTab(b.dataset.tab);
 if(b.dataset.question)action(()=>askForge(forgePrompts[b.dataset.question]||b.dataset.question),b);
 if(b.dataset.symbol)action(()=>openTicker(b.dataset.symbol));
 if(b.dataset.remove)action(async()=>{await api(b.dataset.remove+'/'+encodeURIComponent(b.dataset.id),null,'DELETE');await reload();});
 if(b.dataset.editPlan){const p=state.plans.find(x=>x.id===b.dataset.editPlan);const f=$('#plan-form');for(const [k,v] of Object.entries(p))if(f.elements.namedItem(k))f.elements.namedItem(k).value=v??'';updatePlanPreview();f.scrollIntoView({behavior:'smooth'});}
});
$('#symbol').oninput=()=>{loadVersion++;};
$('#search').onsubmit=e=>{e.preventDefault();action(()=>openTicker($('#symbol').value));};
$('#forge-form').onsubmit=e=>{e.preventDefault();action(()=>askForge($('#forge-question').value),e.submitter);};
$('#watch-add').onclick=()=>action(async()=>{await api('watchlist',{ticker:requireTicker()});await reload();});
$('#chart-window').onchange=drawChart;
$('#plan-reset').onclick=()=>{if(selected)planDrafts.delete(selected);restoreDraft();};
$('#plan-form').oninput=()=>{saveDraft();updatePlanPreview();};
$('#plan-form').onsubmit=e=>{e.preventDefault();if(e.target.dataset.busy==='1')return;const form=e.target;action(async()=>{form.dataset.busy='1';try{const values=Object.fromEntries(new FormData(e.target));values.ticker=requireTicker();values.id=values.id||null;for(const key of ['entry','stop','target','risk_budget'])values[key]=Number(values[key]);values.exit_price=values.exit_price?Number(values.exit_price):null;await api('plans',values);planDrafts.delete(selected);restoreDraft();await reload();message('Scenario saved with its dated evidence snapshot.');}finally{delete form.dataset.busy;}},e.submitter);};
$('#alert-form').onsubmit=e=>{e.preventDefault();action(async()=>{const values=Object.fromEntries(new FormData(e.target));await api('alerts',{...values,ticker:requireTicker(),threshold:Number(values.threshold)});await reload();message('Condition saved. Use Check saved conditions to evaluate it.');});};
$('#evaluate-alerts').onclick=()=>action(async()=>{const d=await api('alerts/evaluate',{});$('#alert-results').innerHTML=card('Condition check',`<p>${esc(d.mode)}</p>`+table(['Ticker','Measure','Value','As of','Result'],d.results.map(r=>[r.ticker,r.field,fmt(r.value),r.as_of,r.matched==null?'Unavailable: '+r.data_status:r.matched?'Matched':'Not matched'])));});
$('#filing-form').onsubmit=e=>{e.preventDefault();action(async()=>{const result=await api('filings',Object.fromEntries(new FormData(e.target)));await reload();await openTicker(result.ticker);message('Public filing imported. Review its source and footnotes.');});};
$('#backtest-form').onsubmit=e=>{e.preventDefault();action(async()=>{const v=Object.fromEntries(new FormData(e.target));const d=await api('backtest',{ticker:requireTicker(),stop_pct:Number(v.stop_pct)/100,reward_risk:Number(v.reward_risk),cost_bps:Number(v.cost_bps)});$('#backtest-results').innerHTML=card('Exploratory result',badge(d.status)+`<p>Sample through ${esc(d.source.as_of)} · ${esc(d.source.status)}</p><p>Trades: ${d.trades.length} · Total return: ${fmt(d.total_return_pct)}% · Daily close drawdown: ${fmt(d.drawdown_pct)}%</p><p>${esc(d.limitations||'At least 22 daily bars required.')}</p><details><summary>Execution assumptions</summary>${objectView(d.assumptions||{})}</details>`+table(['Entry date','Entry','Exit date','Exit','Return %','Exit reason'],d.trades.map(t=>[t.entry_date,fmt(t.entry),t.exit_date,fmt(t.exit),fmt(t.return_pct),t.reason])));});};
$('#export-journal').onclick=()=>{const a=document.createElement('a');a.href='/api/workspace/export';a.download='thesisiq-workspace.json';a.click();};
showTab(location.hash.slice(1)||'overview');
action(async()=>{const results=await Promise.allSettled([reload(),loadMarkets(),loadNexus(),openTicker(new URLSearchParams(location.search).get('ticker')||'QQQ')]);const errors=results.filter(r=>r.status==='rejected');if(errors.length)throw errors[0].reason;});

function sectionContent(name,data){
 if(name==='news')return (data.items||[]).slice(0,12).map(n=>`<div class="news-item"><h4>${esc(n.headline||n.title)}</h4><p>${esc(n.date||n.published_at)} · ${esc(n.source)} · saved headline</p></div>`).join('')||'<p>No saved headlines.</p>';
 return objectView(data);
}
function sparkline(values){
 if(!values.length)return '<div class="sparkline muted">No price history</div>';
 const lo=Math.min(...values),range=Math.max(...values)-lo||1;
 const color=values.at(-1)>=values[0]?'#67dec3':'#f58ea4';
 const points=values.map((v,i)=>`${i*180/Math.max(1,values.length-1)},${35-(v-lo)/range*30}`).join(' ');
 return `<svg class="sparkline" viewBox="0 0 180 40" preserveAspectRatio="none" aria-label="Last 30 saved closes"><polyline points="${points}" fill="none" stroke="${color}" stroke-width="2" vector-effect="non-scaling-stroke"/></svg>`;
}
async function loadMarkets(){
 const board=await api('markets');marketRows=board.rows;
 $('#market-tape').innerHTML=board.rows.map(r=>`<button class="tape-item" data-symbol="${esc(r.ticker)}" title="Saved daily close as of ${esc(r.as_of)} · ${esc(r.status)}"><strong>${esc(r.ticker)}</strong><span>${fmt(r.price)}</span><span class="${r.change_pct>=0?'positive':'negative'}">${r.change_pct==null?'—':(r.change_pct>=0?'+':'')+fmt(r.change_pct)+'%'}</span></button>`).join('');
 $('#market-radar').innerHTML=board.rows.slice(0,3).map(r=>`<article class="radar-card"><h3><button class="ticker-link" data-symbol="${esc(r.ticker)}">${esc(r.ticker)} ↗</button>${badge(r.status)}</h3><strong>${fmt(r.price)}</strong> <span class="${r.change_pct>=0?'positive':'negative'}">${r.change_pct==null?'—':fmt(r.change_pct)+'%'}</span>${sparkline(r.sparkline)}<span class="muted small">As of ${esc(r.as_of)}</span></article>`).join('');
 renderScreener();
}
function renderScreener(){
 const query=$('#universe-search').value.trim().toUpperCase();
 const rows=marketRows.filter(r=>r.ticker.includes(query));
 const sort=$('#universe-sort').value;
 if(sort==='ticker')rows.sort((a,b)=>a.ticker.localeCompare(b.ticker));
 if(sort==='rvol'||sort==='change'){const key=sort==='rvol'?'rvol':'change_pct';rows.sort((a,b)=>(b[key]??-Infinity)-(a[key]??-Infinity));}
 $('#market-screener').innerHTML='<div class="table-wrap"><table><thead><tr><th>Company / ETF</th><th>Daily close</th><th>Change</th><th>30 sessions</th><th>RVOL</th><th>Trend context</th><th>As of</th></tr></thead><tbody>'+rows.map(r=>`<tr><td><button class="ticker-link" data-symbol="${esc(r.ticker)}"><span class="ticker-avatar">${esc(r.ticker.slice(0,3))}</span>${esc(r.ticker)}</button></td><td>${fmt(r.price)}</td><td class="${r.change_pct>=0?'positive':'negative'}">${r.change_pct==null?'—':fmt(r.change_pct)+'%'}</td><td style="min-width:100px">${sparkline(r.sparkline)}</td><td>${fmt(r.rvol)}</td><td>${esc(r.trend)}</td><td>${esc(r.as_of)}<br><span class="muted small">${esc(r.status)}</span></td></tr>`).join('')+'</tbody></table></div>';
 if(!rows.length)$('#market-screener').innerHTML='<p class="empty-table">No matching symbols. Use the ticker search to inspect another stock or ETF.</p>';
}
$('#universe-search').oninput=renderScreener;
$('#universe-sort').onchange=renderScreener;
function renderAgents(){
 const colors=['#72d6f3','#ac9afb','#73dfbb','#f1c57f','#f493b1','#9cbaff'];
 const symbols=['⌁','◈','▦','✧','◇','✦'];
 $('#agent-grid').innerHTML=packet.agents.map((a,i)=>{
  const report=a.report||{};
  const summary=report.technical_summary||report.summary||report.trend_signal||report.macro_bias||report.risk_profile||report.concentration_risk||report.overall_bias||report.status||'No saved analysis available.';
  return `<article class="agent-card" style="--desk:${colors[i]}"><div class="agent-top"><div class="bot-icon" aria-hidden="true">${symbols[i]}</div><div><h3>${esc(a.name)}</h3><p>${esc(a.role)}</p></div></div>${badge(a.status)}<p class="agent-summary">${esc(summary)}</p><p class="muted small">${esc(a.mode)} · ${esc(a.as_of||'undated')}</p><details><summary>Inspect desk evidence</summary>${objectView(report)}</details></article>`;
 }).join('');
 const thesis=packet.sections.ai_thesis;
 $('#ai-synthesis').innerHTML=`<article class="synthesis-card"><div class="eyebrow">AI THESIS & EVIDENCE GATES</div><h3>${esc(selected)} · Research synthesis</h3>${badge(thesis.status)}${badge(thesis.data.mode||'No saved AI mode')}<p class="muted small">As of ${esc(thesis.as_of)}. Generation time does not establish the freshness of underlying evidence.</p>${Object.keys(thesis.data).length?objectView(thesis.data):'<p>No saved AI thesis for this ticker. The analyst cards above show any available desk output.</p>'}</article>`;
 $('#assistant-answer').replaceChildren();
}

function ensureNexusCard(){
 if($('#nexus-steward'))return;
 $('#forge-vp').insertAdjacentHTML('beforebegin',`<article class="nexus-card" id="nexus-steward"><div class="nexus-identity"><div class="nexus-avatar" aria-hidden="true"><img src="/static/nexus-improvement-steward.png" alt=""><span class="nexus-core"></span></div><div><div class="eyebrow">NEXUS / CONTINUOUS IMPROVEMENT STEWARD</div><h3>Upgrade Foundry</h3><div class="forge-meta"><span>FOUR-HOUR AUDIT LOOP</span><span id="nexus-status">LOADING</span></div></div></div><p class="muted" id="nexus-mission">Auditing goals, evidence jobs, research connections, and official AI capability changes.</p><div class="nexus-route" aria-label="NEXUS responsibility route. This animation illustrates the workflow and is not live activity telemetry."><div class="nexus-track"><span class="nexus-runner"><img src="/static/nexus-improvement-steward.png" alt=""></span></div><div class="nexus-stations"><span>Goals</span><span>Evidence</span><span>Connections</span><span>Upgrades</span></div></div><p class="muted small nexus-truth">The moving avatar illustrates NEXUS's assigned route. Actual activity is represented only by the dated saved report below.</p><div class="nexus-metrics" id="nexus-metrics" aria-live="polite"></div><div class="nexus-queue"><div class="title-row"><h4>Human-review queue</h4><span class="muted small" id="nexus-last-cycle">No cycle loaded</span></div><div id="nexus-proposals"><p class="muted">Loading bounded improvement proposals…</p></div></div><details><summary>Inspect steward evidence and authority</summary><div id="nexus-evidence"></div></details><p class="muted small">NEXUS may audit and propose. It cannot auto-edit code, change rules or gates, install providers, spend, deploy, handle credentials, or trade.</p></article>`);
}
function renderNexus(d){
 ensureNexusCard();
 const goals=d.goal_alignment||{},cycle=d.cycle||{},connections=d.connections||{},capability=d.capability_watch||{},queue=d.improvement_queue||[],authority=d.authority||{},receipt=d.execution_receipt||{};
 $('#nexus-status').textContent=String(d.status||'UNKNOWN').replaceAll('_',' ').toUpperCase();
 $('#nexus-mission').textContent=d.mission||'Keep ARCA aligned with its documented goals through bounded, human-governed improvement.';
 $('#nexus-last-cycle').textContent=cycle.last_completed_at?`Cycle ${dateLabel(cycle.last_completed_at)}`:'Cycle not completed yet';
 $('#nexus-metrics').innerHTML=[['Goal monitors',`${goals.observed_goal_count??0} / ${goals.goal_count??0} observed`],['Required jobs',cycle.missing_required_jobs?.length?`${cycle.missing_required_jobs.length} missing`:'All recorded'],['Connections',`${connections.connected_count??0} / ${connections.total_count??0}`],['AI changes',`${capability.pending_change_count??0} pending · ${capability.status||'not run'}`]].map(([label,value])=>`<div><span>${esc(label)}</span><strong>${esc(value)}</strong></div>`).join('');
 $('#nexus-proposals').innerHTML=queue.length?queue.slice(0,4).map(item=>`<div class="nexus-proposal"><span class="badge">${esc(item.priority||'P2')}</span><div><strong>${esc(item.title||'Review improvement')}</strong><p>${esc(item.reason||'No reason recorded.')}</p><span class="muted small">${esc(item.owner_action||'Human review required.')} · auto-apply ${item.auto_apply?'enabled':'disabled'}</span></div></div>`).join(''):'<p class="muted">No saved proposal is available.</p>';
 const forbidden=Object.entries(authority).filter(([,allowed])=>allowed===false).map(([name])=>name.replaceAll('_',' '));
 $('#nexus-evidence').innerHTML=objectView({generated_at:d.generated_at,goal_manifest_sha256:goals.source_sha256,cycle_status:cycle.status,recorded_jobs:cycle.recorded_jobs,attention_jobs:cycle.attention_jobs,required_connections_missing:connections.required_missing,capability_watch:{status:capability.status,last_checked_at:capability.last_checked_at,pending_change_count:capability.pending_change_count},forbidden_authority:forbidden,execution_receipt:receipt,limitations:d.limitations});
 const visualState=String(d.status||'unknown').toLowerCase();const card=$('#nexus-steward');if(card)card.dataset.state=visualState;const runner=$('.nexus-runner');if(runner)runner.dataset.state=visualState;
}
async function loadNexus(){ensureNexusCard();const report=await api('improvement-steward');renderNexus(report);}
const forgePrompts={thesis:'What is the saved thesis and what evidence is missing?',reliability:'Is this strategy reliable enough to advance?',regime:'Where does the strategy edge fail across regimes and stability windows?',relationship:'How are QQQ and NVDA related after controlling for SPY?',flow:'What order-flow and ICT evidence actually exists?',authority:'Can you trade or control an evaluation account?'};
async function askForge(question){
 const ticker=requireTicker();
 const d=await api('vp/query',{ticker,question,mode:'rules_only'});
 const ev=d.evidence||{},sources=(ev.sources||[]).slice(0,6),limits=(d.limitations||[]).slice(0,6);
 $('#forge-avatar-status').textContent=ev.reliability_status||'NOT_EVALUATED';
 $('#assistant-answer').innerHTML=`<div class="forge-verdict">${badge(d.agent?.name||'FORGE')}${badge(ev.reliability_status||'NOT_EVALUATED')}<span class="muted small">${esc(ev.passed_gate_count)} / ${esc(ev.total_gate_count)} gates · receipt ${ev.reliability_receipt_verified?'verified':'not verified'}</span></div><p>${esc(d.answer)}</p>${limits.length?`<h4>Limits and blockers</h4><ul>${limits.map(x=>`<li>${esc(x)}</li>`).join('')}</ul>`:''}<details><summary>Evidence receipt</summary>${sources.length?table(['Local source','SHA-256 / receipt'],sources.map(s=>[s.path,s.sha256||s.receipt_sha256||'Not independently verified'])):'<p>No canonical sources verified.</p>'}<p class="muted small">Context ${esc(ev.context_sha256)} · deterministic rules only · zero provider, broker, write, or order calls</p></details><p class="muted small">Research only · human approval required · evaluation and live trading unauthorized.</p>`;
}

$('#load-backtest-evidence').onclick=()=>action(async()=>{
 const ticker=requireTicker();const version=loadVersion;
 const d=await api('backtest-evidence/'+encodeURIComponent(ticker));
 if(ticker!==selected||version!==loadVersion)return;
 const v=d.validation||{}, windows=Object.entries(v.windows||{}), failures=Object.entries(v.checks||{}).filter(([,ok])=>!ok).map(([name])=>name.replaceAll('_',' '));
 const rows=windows.map(([name,w])=>[name.replaceAll('_',' '),String(w.start||'').slice(0,10)+' to '+String(w.end||'').slice(0,10),w.sample_size,fmt(w.win_rate==null?null:w.win_rate*100)+'%',fmt(w.expectancy_r)+' R',w.expectancy_ci95?w.expectancy_ci95.map(x=>fmt(x,3)).join(' to ')+' R':'Insufficient sample',fmt(w.net_return_pct)+'%']);
 $('#backtest-evidence').innerHTML=card(ticker+' · fixed-policy evidence',badge(d.status)+`<p>${d.promotion_eligible?'Passed current evidence checks; further prospective research is still required.':'Not eligible for promotion. Completed evaluation does not establish a dependable edge.'}</p><p>Saved ${esc(d.generated_at||'date unavailable')} · ${esc(d.sample_size??'No')} total trades · Stocks/ETFs only.</p>`+(rows.length?table(['Period','Dates','Trades','Win rate','Net expectancy','95% block interval','Closed-trade return'],rows):'<p>No temporal validation saved yet.</p>')+(failures.length?`<h4>Checks requiring more evidence</h4><ul>${failures.map(x=>`<li>${esc(x)}</li>`).join('')}</ul>`:'')+(v.cost_sensitivity?.length?table(['Costs per side (bps)','Holdout net expectancy'],v.cost_sensitivity.map(x=>[x.cost_bps_per_side,fmt(x.expectancy_r)+' R'])):'')+`<p>Returns compound closed-trade outcomes; they are not a daily portfolio curve. Cost assumptions are illustrative. This does not simulate options contracts.</p><details><summary>Source and execution assumptions</summary>${objectView({methodology:d.methodology_version,data_hash:v.data_hash,purge_bars:v.purge_bars,configuration:v.configuration,limitations:v.limitations})}</details>`);
});
