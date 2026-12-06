(() => {
const $ = s => document.querySelector(s);
const state = { session: localStorage.getItem('nx_session') || newId(), busy: false, runs: {}, apQueue: [], agents: [] };
const KEYS = {}; // tool/agent key -> agent name
function newId() { return Math.random().toString(36).slice(2, 10); }
const esc = s => String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const api = async (p, o) => { const r = await fetch('/api' + p, o); if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText); return r.json(); };
const post = (p, b) => api(p, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(b || {}) });
function toast(m) { const t = $('#toast'); t.textContent = m; t.classList.add('show'); setTimeout(() => t.classList.remove('show'), 3000); }

// ---- minimal safe markdown
function inline(t) {
  return t.replace(/`([^`]+)`/g, '<code>$1</code>').replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>')
    .replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
}
function md(src) {
  const blocks = [];
  let t = esc(src).replace(/```\w*\n([\s\S]*?)```/g, (_, c) => { blocks.push(`<pre><code>${c}</code></pre>`); return `\u0000${blocks.length - 1}\u0000`; });
  t = t.split(/\n{2,}/).map(p => {
    p = p.trim();
    if (/^\u0000\d+\u0000$/.test(p)) return p;
    if (/^#{1,4} /.test(p)) { const n = p.match(/^#+/)[0].length + 1; return `<h${n}>${inline(p.replace(/^#+ /, ''))}</h${n}>`; }
    if (/^\s*[-*] /.test(p)) return '<ul>' + p.split('\n').map(l => `<li>${inline(l.replace(/^\s*[-*] /, ''))}</li>`).join('') + '</ul>';
    return `<p>${inline(p).replace(/\n/g, '<br>')}</p>`;
  }).join('');
  return t.replace(/\u0000(\d+)\u0000/g, (_, i) => blocks[i]);
}

// ---- agents panel
function renderAgents() {
  $('#agents').innerHTML = state.agents.map(a =>
    `<li data-name="${esc(a.name)}"><span class="dot"></span><div><b>${esc(a.name)}</b><span>${esc(a.role)}</span></div></li>`).join('');
}
function setAgent(name, st) {
  const li = [...document.querySelectorAll('#agents li')].find(l => l.dataset.name === name);
  if (li) li.className = st;
}
const resetAgents = () => document.querySelectorAll('#agents li').forEach(l => l.className = '');
function setStatus(kind, text) { const p = $('#status'); p.className = 'pill ' + kind; p.querySelector('span').textContent = text; }

// ---- live log parsing (matches progress strings emitted by the backend hooks)
function onLog(msg) {
  let cls = '', m;
  if ((m = msg.match(/delegating to (\S+)/))) { cls = 'deleg'; setAgent(KEYS[m[1]], 'working'); }
  else if ((m = msg.match(/✓ (\S+) finished/))) { cls = 'fin'; setAgent(KEYS[m[1]], 'done'); }
  else if ((m = msg.match(/handoff: (.+) → (.+)/))) { cls = 'hand'; setAgent(m[1].trim(), 'done'); setAgent(m[2].trim(), 'working'); }
  else if ((m = msg.match(/^\s*\[(.+?)\] tool: (.+)/))) setAgent(m[1], 'working');
  else if (/approved|rejected/.test(msg)) cls = 'appr';
  const ol = $('#activity'); ol.querySelector('.muted')?.remove();
  const li = document.createElement('li'); li.className = cls;
  li.innerHTML = `<small>${new Date().toLocaleTimeString()}</small><br>${esc(msg.trim())}`;
  ol.prepend(li);
}

// ---- feed
function addMsg(cls, html) {
  $('#empty')?.remove();
  const d = document.createElement('div'); d.className = 'msg ' + cls; d.innerHTML = html;
  $('#feed').append(d); d.scrollIntoView({ behavior: 'smooth', block: 'end' }); return d;
}
function renderResult(el, ev) {
  el.className = 'msg bot' + (ev.ok ? '' : ' err');
  const tags = (ev.agents || []).map(a => `<span class="tag">${esc(KEYS[a] || a)}</span>`).join('');
  const qa = ev.qa_verdict ? `<span class="tag ${/APPROVED/.test(ev.qa_verdict) ? 'ok' : 'warn'}">QA: ${esc(ev.qa_verdict)}</span>` : '';
  el.innerHTML = `<div class="md">${md(ev.output || '')}</div><div class="meta"><span class="tag">Task #${ev.task_id}</span>${tags}${qa}</div>`;
  el.scrollIntoView({ behavior: 'smooth', block: 'end' });
}

// ---- submit
async function submit(e) {
  e?.preventDefault();
  const text = $('#input').value.trim(), wf = $('#workflow').value;
  if (!text || state.busy) return;
  addMsg('user', esc(wf ? `[${wf}] ${text}` : text));
  $('#input').value = ''; autosize();
  const bot = addMsg('bot', '<div class="typing"><i></i><i></i><i></i></div>');
  setBusy(true); resetAgents(); $('#activity').innerHTML = '<li class="muted">Starting…</li>';
  if ($('#title').textContent === 'New session') $('#title').textContent = text.slice(0, 60);
  try {
    const body = { request: text, session_id: state.session, workflow: wf || null };
    if (!wf) {
      const selected = [...document.querySelectorAll('input[name="selectedAgent"]:checked')].map(x => x.value);
      body.selected_agents = selected.length ? selected : null;
    }
    const { run_id } = await post('/tasks', body);
    state.runs[run_id] = bot;
  } catch (err) { renderResult(bot, { ok: false, output: 'Could not start task: ' + err.message }); setBusy(false); }
}
function setBusy(b) { state.busy = b; $('#send').disabled = b; setStatus(b ? 'busy' : '', b ? 'Working…' : 'Idle'); }

// ---- events (SSE)
function connect() {
  const es = new EventSource('/api/events');
  es.onopen = () => { loadHealth(); api('/approvals').then(l => l.forEach(enqueueApproval)).catch(() => {}); };
  es.onerror = () => setStatus('err', 'Reconnecting…');
  es.onmessage = m => {
    const ev = JSON.parse(m.data);
    if (ev.type === 'log') onLog(ev.msg);
    else if (ev.type === 'approval') enqueueApproval(ev);
    else if (ev.type === 'approval_closed') closeApproval(ev.id);
    else if (ev.type === 'start') setStatus('busy', 'Working…');
    else if (ev.type === 'done') {
      const el = state.runs[ev.run_id]; if (el) renderResult(el, ev);
      setBusy(false); setStatus(ev.ok ? 'ok' : 'err', ev.ok ? 'Completed' : 'Failed'); loadHistory();
    }
  };
}

// ---- approvals (queued, one dialog at a time)
function enqueueApproval(a) { if (!state.apQueue.some(x => x.id === a.id)) state.apQueue.push(a); showApproval(); }
function closeApproval(id) { state.apQueue = state.apQueue.filter(x => x.id !== id); if (state.apShown === id) $('#approval').close('stale'); }
function showApproval() {
  const d = $('#approval'); if (d.open || !state.apQueue.length) return;
  const a = state.apQueue[0]; state.apShown = a.id;
  $('#apWho').textContent = `${a.agent} wants to run “${a.tool}”.`; $('#apArgs').textContent = a.args; d.showModal();
}
$('#approval').addEventListener('close', async e => {
  const d = e.target, id = state.apShown; state.apShown = null;
  state.apQueue = state.apQueue.filter(x => x.id !== id);
  if (d.returnValue && d.returnValue !== 'stale') { try { await post('/approvals/' + id, { decision: d.returnValue }); } catch (err) { toast(err.message); } }
  showApproval();
});

// ---- sidebar data
async function loadHealth() {
  try {
    const h = await api('/health');
    $('#models').textContent = h.provider + ' · ' + h.model + (h.auto_approve ? ' · auto-approve' : '');
    const all = [...h.mcp_active.map(n => [n, 1]), ...Object.keys(h.mcp_failed).map(n => [n, 0])];
    $('#servers').innerHTML = all.map(([n, ok]) => `<li><span>${esc(n)}</span><span class="${ok ? 'ok' : 'bad'}">${ok ? '● online' : '● failed'}</span></li>`).join('');
  } catch { $('#models').textContent = 'backend offline'; }
}
async function loadHistory() {
  try {
    const l = await api('/tasks?limit=30');
    $('#history').innerHTML = l.length ? l.map(t => `<li class="${t.status}" data-id="${t.id}"><b>#${t.id}</b> ${esc(t.request.slice(0, 70))}<div class="s">${t.status} · ${esc(t.created_at.slice(0, 16).replace('T', ' '))}</div></li>`).join('') : '<li class="muted">No tasks yet.</li>';
  } catch {}
}
$('#history').addEventListener('click', async e => {
  const li = e.target.closest('li[data-id]'); if (!li) return;
  try {
    const t = await api('/tasks/' + li.dataset.id);
    addMsg('user', esc(t.request));
    const b = addMsg('bot', ''); renderResult(b, { ok: t.status !== 'failed', output: t.final_output || t.error || '(no output)', task_id: t.id, agents: [...new Set(t.subtasks.map(s => s.assigned_agent))] });
  } catch (err) { toast(err.message); }
});
document.querySelector('.tabs').addEventListener('click', e => {
  const b = e.target.closest('button'); if (!b) return;
  document.querySelectorAll('.tabs button').forEach(x => x.classList.toggle('on', x === b));
  $('#activity').hidden = b.dataset.tab !== 'activity'; $('#history').hidden = b.dataset.tab !== 'history';
});
$('#reconnect').onclick = async () => { toast('Retrying servers…'); try { await post('/servers/reconnect'); await loadHealth(); } catch (e) { toast(e.message); } };
$('#newBtn').onclick = () => { state.session = newId(); localStorage.setItem('nx_session', state.session); location.reload(); };

function autosize() { const t = $('#input'); t.style.height = 'auto'; t.style.height = Math.min(t.scrollHeight, 180) + 'px'; }
$('#input').addEventListener('input', autosize);
$('#input').addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey) submit(e); });
$('#form').addEventListener('submit', submit);

// ---- responsive navigation panels
const mobilePanelButtons = { agents: $('#agentsToggle'), activity: $('#activityToggle') };
const panelBackdrop = $('#panelBackdrop');
function closeMobilePanels() {
  document.body.classList.remove('panel-open-agents', 'panel-open-activity');
  Object.values(mobilePanelButtons).forEach(button => button.setAttribute('aria-expanded', 'false'));
  panelBackdrop.hidden = true;
}
Object.entries(mobilePanelButtons).forEach(([name, button]) => {
  button.addEventListener('click', () => {
    const wasOpen = document.body.classList.contains(`panel-open-${name}`);
    closeMobilePanels();
    if (!wasOpen) {
      document.body.classList.add(`panel-open-${name}`);
      button.setAttribute('aria-expanded', 'true');
      panelBackdrop.hidden = false;
    }
  });
});
panelBackdrop.addEventListener('click', closeMobilePanels);
document.addEventListener('keydown', e => {
  if (e.key === 'Escape') closeMobilePanels();
});

// ---- init
(async () => {
  localStorage.setItem('nx_session', state.session); $('#sessionId').textContent = 'Session ' + state.session;
  try {
    state.agents = await api('/agents'); state.agents.forEach(a => KEYS[a.key] = a.name); renderAgents();
    const wfs = await api('/workflows');
    $('#workflow').innerHTML += wfs.map(w => `<option value="${esc(w.name)}" title="${esc(w.description)}">${esc(w.name)}</option>`).join('');
    $('#chips').innerHTML = wfs.map(w => `<button class="chip" data-wf="${esc(w.name)}" data-hint="${esc(w.arg_hint)}">${esc(w.name)} <small>${esc(w.arg_hint)}</small></button>`).join('');
    $('#chips').onclick = e => { const c = e.target.closest('.chip'); if (!c) return; $('#workflow').value = c.dataset.wf; $('#input').placeholder = c.dataset.hint; $('#input').focus(); };
    $('#workflow').onchange = e => {
      const o = wfs.find(w => w.name === e.target.value);
      $('#input').placeholder = o ? o.arg_hint : 'Describe a task…';
      $('#agentOptions').hidden = Boolean(o);
    };
  } catch { toast('Backend not reachable — start it with: uvicorn nexus.api:app'); }
  loadHealth(); loadHistory(); connect();
})();
})();
