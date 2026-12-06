'use strict';
// SkillGap: жасанды интеллект бөлімі — ЖИ кеңесші (чат), вакансияны талдау, ЖИ оқу жоспары.
// app.js ішіндегі $, esc, api, toast, data, save, render, uid, saveQueue айнымалыларын қолданады.
// ЖИ кілті тек серверде сақталады; браузер тек /api/ai/... маршруттарына сұрау жібереді.

let aiInfo = null, aiChat = [], aiBusy = false, aiPlan = null;

// Қауіпсіз «жеңіл markdown»: алдымен HTML экрандалады, содан кейін қалың мәтін мен тізімдер
function mdLite(text) {
  const lines = esc(text).split(/\r?\n/);
  let html = '', list = null;
  const close = () => { if (list) { html += `</${list}>`; list = null; } };
  for (const raw of lines) {
    const line = raw.replace(/\*\*(.+?)\*\*/g, '<b>$1</b>').replace(/`([^`]+)`/g, '<code>$1</code>');
    const bullet = line.match(/^\s*[-*•]\s+(.*)/), num = line.match(/^\s*\d+[.)]\s+(.*)/), head = line.match(/^\s*#{1,4}\s+(.*)/);
    if (bullet || num) {
      const tag = bullet ? 'ul' : 'ol';
      if (list !== tag) { close(); html += `<${tag}>`; list = tag; }
      html += `<li>${(bullet || num)[1]}</li>`;
    } else {
      close();
      if (head) html += `<p class="ai-h">${head[1]}</p>`;
      else if (line.trim()) html += `<p>${line}</p>`;
    }
  }
  close();
  return html;
}

// ---------------------------------------------------------------- бөлім ашылғанда
const prevOnTab = window.onTab;
window.onTab = tab => { if (prevOnTab) prevOnTab(tab); if (tab === 'ai') openAI(); };

async function openAI() {
  if (!aiInfo) {
    try { aiInfo = await api('ai'); } catch (err) { return toast(err.message, true); }
  }
  const ready = aiInfo.configured;
  $('ai-status').textContent = ready ? `ЖИ қосулы · ${aiInfo.model}` : 'ЖИ бапталмаған';
  $('ai-status').className = 'mini-pill ' + (ready ? 'ai-on' : 'ai-off');
  $('ai-setup').classList.toggle('hidden', ready);
  document.querySelectorAll('.ai-needs-key').forEach(el => el.disabled = !ready);
  if ($('ai-mode').options.length === 0)
    $('ai-mode').innerHTML = Object.entries(aiInfo.modes).map(([k, t]) => `<option value="${k}">${esc(t)}</option>`).join('');
  const prev = $('ai-vacancy').value;
  $('ai-vacancy').innerHTML = data.vacancies.length
    ? data.vacancies.map(v => `<option value="${esc(v.id)}">${esc(v.company)} — ${esc(v.role)}</option>`).join('')
    : '<option value="">Алдымен вакансия қосыңыз</option>';
  if (data.vacancies.some(v => v.id === prev)) $('ai-vacancy').value = prev;
  renderChat();
}

function setBusy(on, button, label) {
  aiBusy = on;
  if (button) { button.disabled = on || !aiInfo?.configured; if (label) button.innerHTML = on ? '<span class="ai-spin"></span> ЖИ ойлануда...' : label; }
}

// ---------------------------------------------------------------- 1. ЖИ кеңесші (чат)
function renderChat() {
  const box = $('ai-messages');
  if (!aiChat.length) {
    box.innerHTML = `<div class="ai-empty"><span>✦</span><strong>Мансап туралы кез келген сұрақ қойыңыз</strong><p>ЖИ сіздің дағдыларыңызды, вакансияларыңызды және оқу жоспарыңызды ескеріп жауап береді.</p></div>`;
    return;
  }
  box.innerHTML = aiChat.map(m => m.role === 'user'
    ? `<div class="ai-msg ai-user">${esc(m.text).replace(/\n/g, '<br>')}</div>`
    : `<div class="ai-msg ai-bot${m.error ? ' ai-error' : ''}"><span class="ai-avatar">✦</span><div>${m.error ? esc(m.text) : mdLite(m.text)}</div></div>`).join('')
    + (aiBusy ? '<div class="ai-msg ai-bot"><span class="ai-avatar">✦</span><div class="ai-typing"><i></i><i></i><i></i></div></div>' : '');
  box.scrollTop = box.scrollHeight;
}

async function sendChat(text) {
  text = (text || '').trim();
  if (!text || aiBusy) return;
  if (text.length > 2000) return toast('Сұрақ тым ұзын (ең көбі 2000 таңба)', true);
  aiChat.push({ role: 'user', text });
  $('ai-input').value = '';
  setBusy(true, $('ai-send'));
  renderChat();
  try {
    await saveQueue.catch(() => {});
    const history = aiChat.filter(m => !m.error).slice(-20).map(({ role, text }) => ({ role, text }));
    const res = await api('ai/chat', { messages: history });
    aiChat.push({ role: 'assistant', text: res.reply });
  } catch (err) {
    aiChat.push({ role: 'assistant', text: '✕ ' + err.message, error: true });
  } finally {
    setBusy(false, $('ai-send'));
    renderChat();
    $('ai-input').focus();
  }
}

$('ai-chat-form').addEventListener('submit', e => { e.preventDefault(); sendChat($('ai-input').value); });
$('ai-input').addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); sendChat($('ai-input').value); } });
$('ai-chips').addEventListener('click', e => { const b = e.target.closest('[data-q]'); if (b && aiInfo?.configured) sendChat(b.dataset.q); });
$('ai-clear').addEventListener('click', () => { if (!aiBusy) { aiChat = []; renderChat(); } });

// ---------------------------------------------------------------- 2. Вакансияны талдау / хат / сұхбат
$('ai-analyze').addEventListener('click', async () => {
  const id = $('ai-vacancy').value, btn = $('ai-analyze');
  if (!id) return toast('Алдымен вакансия қосыңыз', true);
  if (aiBusy) return;
  const out = $('ai-vacancy-result');
  setBusy(true, btn, '✦ ЖИ талдауы');
  out.classList.remove('hidden');
  out.innerHTML = '<div class="ai-typing"><i></i><i></i><i></i></div>';
  $('ai-copy').classList.add('hidden');
  try {
    await saveQueue.catch(() => {});
    const res = await api('ai/vacancy', { id, mode: $('ai-mode').value });
    out.innerHTML = `<p class="ai-h">${esc(res.title)}</p>` + mdLite(res.reply);
    out.dataset.text = res.reply;
    $('ai-copy').classList.remove('hidden');
  } catch (err) {
    out.innerHTML = `<p class="error-text">✕ ${esc(err.message)}</p>`;
  } finally { setBusy(false, btn, '✦ ЖИ талдауы'); }
});
$('ai-copy').addEventListener('click', async () => {
  try { await navigator.clipboard.writeText($('ai-vacancy-result').dataset.text || ''); toast('Мәтін көшірілді'); }
  catch { toast('Көшіру мүмкін болмады', true); }
});

// ---------------------------------------------------------------- 3. ЖИ оқу жоспары
$('ai-plan-btn').addEventListener('click', async () => {
  const btn = $('ai-plan-btn');
  if (aiBusy) return;
  setBusy(true, btn, '✦ Оқу жоспарын құру');
  $('ai-plan-result').innerHTML = '<div class="ai-typing"><i></i><i></i><i></i></div>';
  try {
    await saveQueue.catch(() => {});
    aiPlan = await api('ai/plan', {});
    renderPlan();
  } catch (err) {
    $('ai-plan-result').innerHTML = `<p class="error-text">✕ ${esc(err.message)}</p>`;
  } finally { setBusy(false, btn, '✦ Оқу жоспарын құру'); }
});

const hasPlan = skill => data.plans.some(p => p.skill.toLowerCase() === skill.toLowerCase());
function renderPlan() {
  if (!aiPlan) return;
  $('ai-plan-result').innerHTML = (aiPlan.summary ? `<p class="ai-summary">${esc(aiPlan.summary)}</p>` : '')
    + aiPlan.goals.map((g, i) => `<div class="ai-goal"><div class="ai-goal-head"><strong>${esc(g.skill)}</strong><span class="mini-pill">${g.weeks} апта · ${esc(g.deadline)}</span></div>`
      + (g.why ? `<p>${esc(g.why)}</p>` : '')
      + (g.steps.length ? `<ol>${g.steps.map(s => `<li>${esc(s)}</li>`).join('')}</ol>` : '')
      + (g.resource ? `<small>Ресурс: ${esc(g.resource)}</small>` : '')
      + `<button class="btn btn-secondary ai-add-goal" data-goal="${i}" ${hasPlan(g.skill) ? 'disabled' : ''}>${hasPlan(g.skill) ? '✓ Жоспарда бар' : '＋ Оқу жоспарына қосу'}</button></div>`).join('')
    + `<button class="btn btn-primary" id="ai-add-all" type="button">＋ Барлығын оқу жоспарына қосу</button>`;
}
function addGoals(goals) {
  const fresh = goals.filter(g => !hasPlan(g.skill));
  if (!fresh.length) return toast('Бұл мақсаттар жоспарда бар');
  data.plans = [...data.plans, ...fresh.map(g => ({ id: uid(), skill: g.skill, progress: 0, deadline: g.deadline, resource: '' }))];
  save(); render(); renderPlan();
  toast(`${fresh.length} мақсат «Талдау және оқу» бөліміндегі жоспарға қосылды`);
}
$('ai-plan-result').addEventListener('click', e => {
  const one = e.target.closest('[data-goal]');
  if (one) return addGoals([aiPlan.goals[Number(one.dataset.goal)]]);
  if (e.target.closest('#ai-add-all')) addGoals(aiPlan.goals);
});
