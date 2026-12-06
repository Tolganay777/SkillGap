'use strict';
// SkillGap: профиль, құпия сөз, TOPSIS, есептер, пошта, тарих және серверлік іздеу.
// app.js ішіндегі $, esc, api, toast, data, saveQueue, accountName айнымалыларын қолданады.

let mailReady = false, tableTimer = null, tableSeq = 0, historyTimer = null, weightsMeta = null;
const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[A-Za-z]{2,}$/;
const money = n => n ? n.toLocaleString('ru-RU') + ' ₸' : '—';
const localTime = s => { const d = new Date(String(s).replace(' ', 'T') + (String(s).includes('+') ? '' : 'Z')); return isNaN(d) ? s : d.toLocaleString('kk-KZ'); };
const passwordProblem = p => p.length < 8 ? 'Құпия сөз кемінде 8 таңба болуы керек' : (!/\d/.test(p) || !/\p{L}/u.test(p)) ? 'Құпия сөзде әріп пен сан болуы керек' : '';

// ---------------------------------------------------------------- пошта бапталған ба?
api('health').then(r => { mailReady = !!r.mail; $('reg-code-box').classList.toggle('hidden', !mailReady); updateMailState(); }).catch(() => {});
function updateMailState() {
  $('mail-state').textContent = mailReady ? 'Хатқа CSV файлы тіркеледі. Хат Gmail арқылы нақты жіберіледі.'
    : 'Пошта бапталмаған: server.py жанына mail_config.json файлын қосыңыз (README).';
}

// ---------------------------------------------------------------- кіру беті: формалар
function authMode(mode) {
  $('login-form').classList.toggle('hidden', mode !== 'login');
  $('reg-form').classList.toggle('hidden', mode !== 'register');
  $('forgot-form').classList.toggle('hidden', mode !== 'forgot');
  $('auth-title').textContent = { login: 'Қош келдіңіз!', register: 'Аккаунт ашу', forgot: 'Құпия сөзді қалпына келтіру' }[mode];
}
$('show-forgot').addEventListener('click', () => { $('forgot-email').value = $('login-email').value; authMode('forgot'); });
$('forgot-back').addEventListener('click', () => authMode('login'));
$('show-login').addEventListener('click', () => authMode('login'));
$('show-register').addEventListener('click', () => authMode('register'));

// Тіркелу: құпия сөздерді клиентте де тексереміз
$('reg-form').addEventListener('submit', e => {
  const p1 = $('reg-password').value, p2 = $('reg-password2').value;
  const problem = passwordProblem(p1) || (p1 !== p2 ? 'Құпия сөздер сәйкес келмейді' : '') ||
    (mailReady && !/^\d{6}$/.test($('reg-code').value.trim()) ? 'Поштаға келген 6 таңбалы кодты енгізіңіз' : '');
  if (problem) { e.preventDefault(); e.stopImmediatePropagation(); toast(problem, true); }
});
$('reg-send-code').addEventListener('click', async () => {
  const email = $('reg-email').value.trim();
  if (!EMAIL_RE.test(email)) return toast('Алдымен дұрыс поштаны енгізіңіз', true);
  try { await api('register/code', { email }); toast('Код поштаға жіберілді. «Спам» қалтасын да тексеріңіз'); $('reg-code').focus(); }
  catch (err) { toast(err.message, true); }
});

// Құпия сөзді ұмыттыңыз ба?
$('forgot-send').addEventListener('click', async () => {
  const email = $('forgot-email').value.trim();
  if (!EMAIL_RE.test(email)) return toast('Дұрыс поштаны енгізіңіз', true);
  try { await api('password/forgot', { email }); toast('Егер пошта тіркелген болса, оған код жіберілді'); $('forgot-code').focus(); }
  catch (err) { toast(err.message, true); }
});
$('forgot-form').addEventListener('submit', async e => {
  e.preventDefault();
  const p1 = $('forgot-password').value, p2 = $('forgot-password2').value;
  const problem = passwordProblem(p1) || (p1 !== p2 ? 'Құпия сөздер сәйкес келмейді' : '');
  if (problem) return toast(problem, true);
  try {
    await api('password/reset', { email: $('forgot-email').value.trim(), code: $('forgot-code').value.trim(), password: p1, password2: p2 });
    toast('Құпия сөз өзгертілді. Жаңа құпия сөзбен кіріңіз');
    $('login-email').value = $('forgot-email').value.trim(); $('forgot-form').reset(); authMode('login');
  } catch (err) { toast(err.message, true); }
});

// ---------------------------------------------------------------- вакансиялар кестесі (серверде іздеу)
function renderTable(delay = 0) { clearTimeout(tableTimer); tableTimer = setTimeout(loadTable, delay); }
async function loadTable() {
  if (!data) return;
  const seq = ++tableSeq;
  await saveQueue.catch(() => {});
  const query = new URLSearchParams({ q: $('vac-search').value, status: $('status-filter').value, sort: $('vac-sort').value });
  let rows;
  try { rows = (await api('vacancies?' + query)).rows; } catch (err) { if (err.status !== 401) toast(err.message, true); return; }
  if (seq !== tableSeq) return;
  $('table-count').textContent = rows.length + ' жазба';
  $('vac-empty').classList.toggle('hidden', rows.length > 0);
  $('vac-table').innerHTML = rows.map(v => `<tr><td class="company-cell"><strong>${esc(v.company)}</strong><small>${esc(v.role)}${v.demo ? ' · Демо' : ''}</small></td><td>${esc(v.city)}</td><td>${esc(v.salary)}</td><td><b>${v.match}%</b><div class="progress-track"><div class="progress-fill" style="width:${v.match}%"></div></div></td><td><span class="badge ${statusClass(v.status)}">${esc(v.status)}</span></td><td>${esc(v.date || '—')}</td><td><div class="action-buttons"><button class="small-action" data-edit="${esc(v.id)}">Өңдеу</button><button class="small-action danger" data-delete="${esc(v.id)}">Жою</button></div></td></tr>`).join('');
}

// ---------------------------------------------------------------- бөлімдер ашылғанда
window.onTab = tab => {
  if (tab === 'decision') openDecision();
  if (tab === 'history') loadHistory();
  if (tab === 'profile') loadProfile();
  if (tab === 'reports') updateMailState();
};

// ---------------------------------------------------------------- TOPSIS
async function openDecision() {
  if (!weightsMeta) {
    try { weightsMeta = await api('decision'); } catch (err) { return toast(err.message, true); }
    $('weight-list').innerHTML = weightsMeta.criteria.map(c => `<label class="weight-row"><span>${esc(c.title)} <b>${c.benefit ? '↑' : '↓'}</b></span><input type="range" min="0" max="100" value="${Math.round(weightsMeta.weights[c.key] * 100)}" data-weight="${c.key}"><output id="w-${c.key}"></output></label>`).join('');
    $('weight-list').addEventListener('input', showWeights);
  }
  showWeights();
  runTopsis();
}
function currentWeights() {
  const w = {};
  document.querySelectorAll('[data-weight]').forEach(r => w[r.dataset.weight] = Number(r.value));
  return w;
}
function showWeights() {
  const w = currentWeights(), total = Object.values(w).reduce((a, b) => a + b, 0);
  Object.entries(w).forEach(([k, v]) => $('w-' + k).textContent = total ? (v / total).toFixed(2) : '0');
  $('weight-sum').textContent = total ? 'Салмақтар автоматты түрде қалыпталады (қосындысы 1).' : 'Кемінде бір критерийдің салмағы нөлден үлкен болуы керек.';
}
async function runTopsis() {
  const w = currentWeights();
  if (!Object.values(w).some(v => v > 0)) return toast('Кемінде бір критерийге салмақ беріңіз', true);
  if (!data.vacancies.length) { $('best-option').innerHTML = '<p class="muted-message">Салыстыру үшін вакансия қосыңыз.</p>'; $('topsis-table').innerHTML = ''; return; }
  await saveQueue.catch(() => {});
  let res;
  try { res = await api('decision', { weights: w }); } catch (err) { return toast(err.message, true); }
  const best = res.rows[0];
  $('best-option').innerHTML = `<span class="badge badge-success">1-орын</span><h3>${esc(best.company)}</h3><p>${esc(best.role)}</p><div class="best-metrics"><span>Сәйкестік <b>${best.values.match}%</b></span><span>Жалақы <b>${money(best.values.salary)}</b></span><span>Олқылық <b>${best.values.gaps}</b></span><span>C <b>${best.closeness.toFixed(3)}</b></span></div><p class="field-help">Бұл вакансия идеал шешімге ең жақын (D⁺ = ${best.d_plus.toFixed(3)}) және ең нашар шешімнен алыс (D⁻ = ${best.d_minus.toFixed(3)}).</p>`;
  $('topsis-count').textContent = res.rows.length + ' балама';
  $('topsis-table').innerHTML = res.rows.map(r => `<tr${r.place === 1 ? ' class="best-row"' : ''}><td><b>${r.place}</b></td><td class="company-cell"><strong>${esc(r.company)}</strong><small>${esc(r.role)}</small></td><td>${r.values.match}%</td><td>${money(r.values.salary)}</td><td>${r.values.gaps}</td><td>${r.values.stage}/5</td><td>${r.d_plus.toFixed(3)}</td><td>${r.d_minus.toFixed(3)}</td><td><b>${r.closeness.toFixed(3)}</b><div class="progress-track"><div class="progress-fill" style="width:${Math.round(r.closeness * 100)}%"></div></div></td></tr>`).join('');
}
$('run-topsis').addEventListener('click', () => runTopsis().then(() => toast('TOPSIS есептелді, нәтиже тарихқа жазылды')));

// ---------------------------------------------------------------- есептер және пошта
$('open-report').addEventListener('click', () => window.open('/api/report', '_blank', 'noopener'));
$('save-export').addEventListener('click', async () => {
  await saveQueue.catch(() => {});
  const fmt = $('export-format').value;
  if (fmt === 'csv') { location.href = '/api/export.csv'; toast('CSV файлы жүктелуде'); }
  else if (fmt === 'pdf') { window.open('/api/report', '_blank', 'noopener'); toast('Ашылған беттегі «Басып шығару / PDF» батырмасын басыңыз'); }
  else $('export-data').click();
});
$('mail-form').addEventListener('submit', async e => {
  e.preventDefault();
  const to = $('mail-to').value.trim(), out = $('mail-result');
  out.className = 'field-help';
  if (!EMAIL_RE.test(to)) { out.classList.add('error-text'); out.textContent = 'Алушының поштасы қате (мысалы, name@mail.kz).'; return; }
  const btn = $('mail-send'); btn.disabled = true; out.textContent = 'Жіберілуде...';
  try {
    await saveQueue.catch(() => {});
    await api('email/report', { to, note: $('mail-note').value });
    out.classList.add('ok-text'); out.textContent = `✓ Есеп жіберілді: ${to}`; toast('Хат сәтті жіберілді');
  } catch (err) { out.classList.add('error-text'); out.textContent = '✕ ' + err.message; }
  finally { btn.disabled = false; }
});

// ---------------------------------------------------------------- әрекеттер тарихы
async function loadHistory() {
  const query = new URLSearchParams({ q: $('history-search').value, action: $('history-filter').value });
  let res;
  try { res = await api('history?' + query); } catch (err) { return toast(err.message, true); }
  const filter = $('history-filter');
  if (filter.options.length === 1) filter.insertAdjacentHTML('beforeend', Object.entries(res.actions).map(([k, t]) => `<option value="${k}">${esc(t)}</option>`).join(''));
  $('history-empty').classList.toggle('hidden', res.rows.length > 0);
  $('history-table').innerHTML = res.rows.map(r => `<tr><td>${esc(localTime(r.created_at))}</td><td><span class="badge ${/failed|locked/.test(r.action) ? 'badge-danger' : r.action === 'decision' ? 'badge-purple' : 'badge-info'}">${esc(r.title)}</span></td><td>${esc(r.details || '—')}</td></tr>`).join('');
}
$('history-refresh').addEventListener('click', loadHistory);
$('history-filter').addEventListener('change', loadHistory);
$('history-search').addEventListener('input', () => { clearTimeout(historyTimer); historyTimer = setTimeout(loadHistory, 250); });

// ---------------------------------------------------------------- жеке профиль
async function loadProfile() {
  let p;
  try { p = await api('profile'); } catch (err) { return toast(err.message, true); }
  $('pf-vac').textContent = p.vacancies; $('pf-skills').textContent = p.skills; $('pf-plans').textContent = p.plans;
  $('pf-created').textContent = new Date(String(p.created_at).replace(' ', 'T') + 'Z').toLocaleDateString('kk-KZ');
  $('pf-last').textContent = 'Соңғы кіру: ' + (p.last_login ? localTime(p.last_login) : 'алғашқы кіру');
  $('pf-name').value = p.name; $('pf-email').value = p.email;
  editProfile(false);
}
function editProfile(on) {
  $('pf-name').disabled = $('pf-email').disabled = !on;
  $('pf-actions').classList.toggle('hidden', !on);
  $('pf-edit').classList.toggle('hidden', on);
  if (on) $('pf-name').focus();
}
$('pf-edit').addEventListener('click', () => editProfile(true));
$('pf-cancel').addEventListener('click', loadProfile);
$('profile-form').addEventListener('submit', async e => {
  e.preventDefault();
  const name = $('pf-name').value.trim(), mail = $('pf-email').value.trim();
  if (!name) return toast('Атыңызды енгізіңіз', true);
  if (!EMAIL_RE.test(mail)) return toast('Электрондық пошта дұрыс емес', true);
  try {
    const res = await api('profile', { name, email: mail });
    accountName = res.profile.name; email = res.profile.email;
    $('side-user').textContent = $('welcome-name').textContent = accountName;
    $('side-avatar').textContent = $('top-avatar').textContent = accountName[0].toUpperCase();
    toast(res.changed ? 'Профиль сақталды' : 'Өзгеріс жоқ');
    loadProfile();
  } catch (err) { toast(err.message, true); }
});
$('password-form').addEventListener('submit', async e => {
  e.preventDefault();
  const p1 = $('pw-new').value, p2 = $('pw-new2').value;
  const problem = passwordProblem(p1) || (p1 !== p2 ? 'Жаңа құпия сөздер сәйкес келмейді' : '');
  if (problem) return toast(problem, true);
  try { await api('password/change', { old: $('pw-old').value, password: p1, password2: p2 }); $('password-form').reset(); toast('Құпия сөз өзгертілді'); }
  catch (err) { toast(err.message, true); }
});
