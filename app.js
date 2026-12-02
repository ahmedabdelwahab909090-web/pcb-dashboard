(() => {
  const $ = (id) => document.getElementById(id);
  const api = (url, opts) => fetch(url, opts).then(async (r) => {
    if (!r.ok) throw Object.assign(new Error((await r.json().catch(() => ({}))).error || r.statusText), { status: r.status });
    return r.json();
  });
  const post = (url, body) => api(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) });

  let reference = [];
  let muted = localStorage.getItem('muted') === '1';
  let page = 1, pages = 1, searchTimer = null;
  let audioCtx = null;

  /* ---------- helpers ---------- */
  const fmtTime = (iso) => iso ? iso.replace('T', ' ') : '—';
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const issueText = (r) => {
    const parts = [
      ...Object.entries(r.missing).map(([k, v]) => `${k} missing${v > 1 ? ' ×' + v : ''}`),
      ...Object.entries(r.extra).map(([k, v]) => `${k} extra${v > 1 ? ' ×' + v : ''}`),
    ];
    return parts.join(', ');
  };
  function toast(msg, kind = '') {
    const t = document.createElement('div');
    t.className = 'toast ' + kind; t.textContent = msg;
    $('toasts').appendChild(t); setTimeout(() => t.remove(), 4500);
  }
  function beep(fail) {
    if (muted) return;
    try {
      audioCtx = audioCtx || new (window.AudioContext || window.webkitAudioContext)();
      const seq = fail ? [[440, 0], [330, .18], [440, .36]] : [[880, 0]];
      seq.forEach(([f, t]) => {
        const o = audioCtx.createOscillator(), g = audioCtx.createGain();
        o.frequency.value = f; o.type = fail ? 'square' : 'sine'; g.gain.value = .06;
        o.connect(g); g.connect(audioCtx.destination);
        o.start(audioCtx.currentTime + t); o.stop(audioCtx.currentTime + t + .15);
      });
    } catch (e) { /* audio not allowed yet */ }
  }

  /* ---------- clock ---------- */
  setInterval(() => { $('clock').textContent = new Date().toLocaleTimeString('en-GB'); }, 1000);

  /* ---------- rendering ---------- */
  function renderComponents(tbody, comps, withLabel) {
    tbody.innerHTML = comps.map((c) => `
      <tr class="row-${c.status.toLowerCase()}">
        <td class="cname">${esc(c.name)}${withLabel ? `<small>${esc(c.label)} · ${esc(c.ref)}</small>` : ''}</td>
        <td class="num">${c.expected}</td>
        <td class="num">${c.detected}</td>
        <td><span class="chip ${c.status.toLowerCase()}">${c.status === 'OK' ? '✓ OK' : c.status === 'MISSING' ? '✕ MISSING ' + (c.expected - c.detected) : '＋ EXTRA ' + (c.detected - c.expected)}</span></td>
      </tr>`).join('');
  }

  function renderEmptyChecklist() {
    renderComponents($('compTable').tBodies[0],
      reference.map((r) => ({ name: r.name, label: r.label || '', ref: r.ref || '', expected: r.expected, detected: 0, status: 'OK' })), true);
    // blank detected as dash until first result
    $('compTable').tBodies[0].querySelectorAll('.chip').forEach((c) => { c.className = 'chip'; c.textContent = '—'; });
    $('compTable').tBodies[0].querySelectorAll('tr').forEach((tr) => { tr.className = ''; tr.children[2].textContent = '—'; });
  }

  function renderLatest(r, fresh) {
    if (!r) { renderEmptyChecklist(); return; }
    const pass = r.status === 'PASS';
    const b = $('statusBadge');
    b.className = 'badge ' + (pass ? 'pass' : 'fail');
    b.textContent = r.status;
    const img = $('liveImg');
    img.src = r.image + '?t=' + r.id; img.hidden = false; $('placeholder').hidden = true;
    $('boardId').textContent = r.board_id;
    $('mTime').textContent = fmtTime(r.iso);
    $('mMs').textContent = r.inference_ms ? Math.round(r.inference_ms) + ' ms' : '—';
    $('mComp').textContent = `${r.total_detected} / ${r.total_expected}`;
    $('mSrc').textContent = r.source;
    const al = $('alertLine');
    if (pass) { al.hidden = true; } else { al.hidden = false; al.textContent = '⚠ DEFECT: ' + issueText(r); }
    renderComponents($('compTable').tBodies[0], r.components, true);
    const bad = r.components.filter((c) => c.status !== 'OK').length;
    $('breakSummary').textContent = bad ? `${bad} issue${bad > 1 ? 's' : ''}` : 'all parts present';
    if (fresh) { beep(!pass); }
  }

  function renderStats(s) {
    $('kTotal').textContent = s.total;
    $('kPass').textContent = s.pass_rate + '%';
    $('kPassN').textContent = s.passed + ' passed';
    $('kDef').textContent = s.defect_rate + '%';
    $('kDefN').textContent = s.failed + ' failed';
    $('kMs').innerHTML = Math.round(s.avg_inference_ms) + '<small> ms</small>';
    const cells = s.recent.map((x) => `<i class="${x === 'PASS' ? '' : 'f'}" title="${x}"></i>`);
    while (cells.length < 40) cells.unshift('<i class="empty"></i>');
    $('strip').innerHTML = cells.join('');

    const rows = Object.entries(s.missing_boards).filter(([, n]) => n > 0).sort((a, b) => b[1] - a[1]);
    const max = rows.length ? rows[0][1] : 1;
    $('bars').innerHTML = rows.length ? rows.map(([k, n]) => `
      <div class="bar-row"><span class="n">${esc(k)}</span>
        <div class="bar-track" role="img" aria-label="${esc(k)} missing on ${n} boards"><div class="bar-fill" style="width:${(100 * n / max).toFixed(0)}%"></div></div>
        <span class="c">${n}</span></div>`).join('')
      : '<div class="empty-note">No missing components recorded 🎉</div>';
  }

  function renderConveyor(c) {
    $('lampBelt').className = 'dot ' + (c.running ? 'on-green' : '');
    $('beltTxt').textContent = c.running ? 'RUNNING' : 'STOPPED';
    $('dirTxt').textContent = c.direction === 'forward' ? 'FWD' : 'REV';
    $('lampAlert').className = 'dot ' + (c.alert ? 'on-red' : '');
    $('alertTxt').textContent = c.alert ? 'ACTIVE' : 'OFF';
    $('lampHw').className = 'dot ' + (c.hardware ? 'on-green' : 'on-amber');
    $('hwTxt').textContent = c.hardware ? 'GPIO' : 'SIM';
    $('speedTxt').textContent = c.speed;
    if (document.activeElement !== $('speed')) $('speed').value = c.speed;
  }

  function setBusy(b) {
    $('scanning').hidden = !b;
    $('inspectBtn').disabled = b;
    $('inspectBtn').lastChild.textContent = b ? ' Inspecting…' : ' Inspect Now';
  }

  /* ---------- history ---------- */
  async function loadHistory() {
    const qs = new URLSearchParams({ page, per_page: 12, q: $('q').value, status: $('statusFilter').value });
    const d = await api('/api/history?' + qs);
    pages = d.pages; if (page > pages) { page = pages; return loadHistory(); }
    $('histTable').tBodies[0].innerHTML = d.items.length ? d.items.map((r) => `
      <tr data-id="${r.id}">
        <td class="cname">${r.board_id}</td>
        <td>${fmtTime(r.iso).slice(5)}</td>
        <td><span class="chip ${r.status.toLowerCase()}">${r.status}</span></td>
        <td>${esc(issueText(r)) || '<span class="muted">—</span>'}</td>
        <td class="num">${Math.round(r.inference_ms || 0)}</td>
        <td class="thumb-btn">view</td>
      </tr>`).join('') : '<tr><td colspan="6" class="muted" style="text-align:center;padding:24px">No matching records</td></tr>';
    $('pageInfo').textContent = `Page ${d.page} / ${d.pages} · ${d.total} records`;
    $('prevBtn').disabled = page <= 1; $('nextBtn').disabled = page >= pages;
    $('csvBtn').href = '/api/export.csv?' + new URLSearchParams({ q: $('q').value, status: $('statusFilter').value });
  }

  async function openDetail(id) {
    const r = await api('/api/inspection/' + id);
    $('mTitle').innerHTML = `${r.board_id} · <span class="chip ${r.status.toLowerCase()}">${r.status}</span> <small class="muted">${fmtTime(r.iso)}</small>`;
    $('mImg').src = r.image;
    renderComponents($('mTable').tBodies[0], r.components, false);
    $('modal').hidden = false; $('modalClose').focus();
  }

  /* ---------- events ---------- */
  $('inspectBtn').onclick = async () => {
    try { await post('/api/inspect'); setBusy(true); }
    catch (e) { toast(e.message, 'err'); }
  };
  $('beltStart').onclick = () => post('/api/conveyor', { action: 'start' });
  $('beltStop').onclick = () => post('/api/conveyor', { action: 'stop' });
  $('beltJog').onclick = () => post('/api/conveyor', { action: 'jog', steps: 400 });
  $('beltRev').onclick = () => post('/api/conveyor', { action: 'reverse' });
  let speedTimer;
  $('speed').oninput = (e) => {
    $('speedTxt').textContent = e.target.value;
    clearTimeout(speedTimer);
    speedTimer = setTimeout(() => post('/api/conveyor', { action: 'speed', value: +e.target.value }), 150);
  };
  $('autoMode').onchange = (e) => post('/api/auto', { enabled: e.target.checked })
    .then((d) => toast(d.auto ? 'Auto cycle started' : 'Auto cycle stopped', 'ok'));
  $('q').oninput = () => { clearTimeout(searchTimer); searchTimer = setTimeout(() => { page = 1; loadHistory(); }, 250); };
  $('statusFilter').onchange = () => { page = 1; loadHistory(); };
  $('prevBtn').onclick = () => { if (page > 1) { page--; loadHistory(); } };
  $('nextBtn').onclick = () => { if (page < pages) { page++; loadHistory(); } };
  $('histTable').tBodies[0].onclick = (e) => { const tr = e.target.closest('tr[data-id]'); if (tr) openDetail(tr.dataset.id); };
  $('modalClose').onclick = () => { $('modal').hidden = true; };
  $('modal').onclick = (e) => { if (e.target === $('modal')) $('modal').hidden = true; };
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape') $('modal').hidden = true; });
  $('clearBtn').onclick = async () => {
    if (!confirm('Delete ALL inspection records and images? This cannot be undone.')) return;
    try { await api('/api/history', { method: 'DELETE' }); toast('History cleared', 'ok'); }
    catch (e) { toast(e.message, 'err'); }
  };
  const syncMute = () => { $('muteBtn').textContent = muted ? '🔕' : '🔔'; $('muteBtn').setAttribute('aria-pressed', muted); };
  $('muteBtn').onclick = () => { muted = !muted; localStorage.setItem('muted', muted ? '1' : '0'); syncMute(); };
  syncMute();

  /* ---------- live stream ---------- */
  function link(ok) {
    $('linkPill').className = 'pill';
    $('linkPill').querySelector('.dot').className = 'dot ' + (ok ? 'on-green' : 'on-red');
    $('linkPill').querySelector('span').textContent = ok ? 'live' : 'reconnecting…';
  }
  function connect() {
    const es = new EventSource('/api/events');
    es.onopen = () => { link(true); init(); };
    es.onerror = () => link(false);
    es.addEventListener('result', (e) => { const r = JSON.parse(e.data); renderLatest(r, true); loadHistory(); });
    es.addEventListener('stats', (e) => renderStats(JSON.parse(e.data)));
    es.addEventListener('busy', (e) => setBusy(JSON.parse(e.data).busy));
    es.addEventListener('conveyor', (e) => renderConveyor(JSON.parse(e.data)));
    es.addEventListener('auto', (e) => { $('autoMode').checked = JSON.parse(e.data).auto; });
    es.addEventListener('inspect_error', (e) => { toast('Inspection error: ' + JSON.parse(e.data).message, 'err'); });
    es.addEventListener('cleared', () => { page = 1; renderLatest(null); $('statusBadge').className = 'badge idle'; $('statusBadge').textContent = 'WAITING'; $('liveImg').hidden = true; $('placeholder').hidden = false; $('alertLine').hidden = true; loadHistory(); });
  }

  async function init() {
    const s = await api('/api/state');
    reference = s.reference;
    $('boardModel').textContent = s.model;
    $('confTxt').textContent = 'conf ' + s.conf.toFixed(2);
    $('modePill').textContent = s.mode + ' MODE';
    $('modePill').className = 'pill ' + s.mode.toLowerCase();
    $('autoMode').checked = s.auto;
    renderConveyor(s.conveyor); setBusy(s.busy); renderStats(s.stats);
    if (s.latest) renderLatest(s.latest, false); else renderEmptyChecklist();
    loadHistory();
  }

  connect();
})();
