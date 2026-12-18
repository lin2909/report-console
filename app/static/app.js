/* report-console 前端（原生 JS，无构建依赖） */
const $ = (id) => document.getElementById(id);
const state = { status: null, schedule: null, report: null, brief: null, mail: null, llm: null, console: null, tab: 'dashboard' };
let dashTimer = null;

function esc(v) {
  return String(v == null ? '' : v).replace(/[&<>"']/g, (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}

function toast(msg, isErr) {
  const el = $('toast');
  el.textContent = msg;
  el.className = 'toast' + (isErr ? ' err' : '');
  el.classList.remove('hidden');
  clearTimeout(toast._t);
  toast._t = setTimeout(() => el.classList.add('hidden'), isErr ? 5000 : 2600);
}

async function api(path, opts = {}) {
  const init = { method: opts.method || 'GET', credentials: 'same-origin', headers: {} };
  if (opts.body !== undefined) {
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(opts.body);
  }
  const res = await fetch(path, init);
  let data = {};
  try { data = await res.json(); } catch (e) { data = { ok: false, error: '服务器返回了非 JSON 内容' }; }
  if (res.status === 401) { showLogin(); throw new Error('需要登录'); }
  if (!res.ok || data.ok === false) throw new Error(data.error || ('HTTP ' + res.status));
  return data;
}

function showLogin() {
  $('login').classList.remove('hidden');
  $('app').classList.add('hidden');
  if (dashTimer) { clearInterval(dashTimer); dashTimer = null; }
  setTimeout(() => { try { $('login-pin').focus(); } catch (e) {} }, 80);
}

function showApp() {
  $('login').classList.add('hidden');
  $('app').classList.remove('hidden');
}

async function boot() {
  try {
    const ping = await fetch('/api/ping').then((r) => r.json());
    $('login-version').textContent = 'v' + ping.version;
    const res = await fetch('/api/status', { credentials: 'same-origin' });
    if (res.status === 401) { showLogin(); return; }
    if (res.ok) {
      state.status = await res.json();
      showApp();
      $('subtitle').textContent = '个人情报台 · v' + (ping.version || '');
      switchTab('dashboard');
    } else showLogin();
  } catch (e) {
    showLogin();
    $('login-err').textContent = '无法连接控制台服务';
  }
}

async function doLogin() {
  const err = $('login-err');
  err.textContent = '';
  const pin = $('login-pin').value;
  try {
    await api('/api/login', { method: 'POST', body: { pin } });
    $('login-pin').value = '';
    showApp();
    switchTab('dashboard');
  } catch (e) { err.textContent = e.message; }
}

function switchTab(tab) {
  state.tab = tab;
  document.querySelectorAll('.tab').forEach((b) => b.classList.toggle('active', b.dataset.tab === tab));
  document.querySelectorAll('.tab-pane').forEach((p) => p.classList.toggle('hidden', p.id !== 'tab-' + tab));
  if (tab === 'dashboard') { refreshDashboard(); } 
  if (tab === 'schedule') { loadSchedule(); }
  if (tab === 'content') { loadBrief(); }
  if (tab === 'recipients') { loadMail(); }
  if (tab === 'watch') { loadWatch(); }
  if (tab === 'sources') { loadSources(); }
  if (tab === 'ai') { loadAI(); }
  if (tab === 'logs') { loadLog(); }
  if (tab === 'dashboard' && !dashTimer) {
    dashTimer = setInterval(() => { if (state.tab === 'dashboard') refreshDashboard(true); }, 8000);
  }
}

function kv(rows) {
  return '<dl class="kv">' + rows.map(([k, v]) => '<dt>' + esc(k) + '</dt><dd>' + v + '</dd>').join('') + '</dl>';
}
function statCard(title, body) {
  return '<div class="stat-card"><h3>' + esc(title) + '</h3>' + body + '</div>';
}
function tickValue(v) {
  if (v == null || v === '') return '—';
  if (typeof v === 'number' && v > 1e9) {
    try { return new Date(v * 1000).toLocaleString('zh-CN'); } catch (e) { return String(v); }
  }
  return String(v);
}

async function refreshDashboard(silent) {
  try {
    const st = await api('/api/status');
    state.status = st;
    const h = st.health || {};
    const net = st.net || {};
    const sc = st.scheduler_state || {};
    const cards = [];
    cards.push(statCard('运行版本', '<div class="stat-big">v' + esc(st.version) + '</div><div class="muted small">' + esc(st.time) + '</div>'));
    cards.push(statCard('手机状态', kv([
      ['电量', (h.battery == null ? '—' : esc(h.battery) + '%')],
      ['温度', (h.temperature_c == null ? '—' : esc(h.temperature_c) + '°C')],
      ['充电', h.charge_status ? esc(h.charge_status) : '—'],
    ])));
    cards.push(statCard('网络探针（24h）', kv([
      ['探测次数', esc(net.count == null ? 0 : net.count)],
      ['异常次数', esc(net.abnormal == null ? 0 : net.abnormal)],
      ['DNS 平均', net.dns_avg_ms == null ? '—' : esc(Math.round(net.dns_avg_ms)) + ' ms'],
      ['最近状态', esc(net.last_status || '—')],
    ])));
    cards.push(statCard('调度器', kv([
      ['最近状态', esc(st.scheduler_last_log || '—')],
      ['最近归档', esc(sc.archive_hour || '—')],
      ['上周报', esc(sc.weekly_date || '—')],
      ['早报/午报', esc((sc.digest_am_date || '—') + ' / ' + (sc.digest_noon_date || '—'))],
    ])));
    $('dashboard-cards').innerHTML = cards.join('');
    $('online-dot').className = 'dot ok';
    $('online-text').textContent = '在线';

    const rr = await api('/api/run');
    const runs = rr.runs || [];
    $('runs-list').innerHTML = runs.length ? runs.map((r) => (
      '<div class="run-row"><span class="badge ' + esc(r.status) + '">' + esc(r.status) + '</span>' +
      '<b>' + esc(r.job) + '</b><span class="muted small">' + esc(r.started || '') + (r.ended ? ' → ' + esc(r.ended) : '') + '</span>' +
      (r.rc != null ? '<span class="muted small">rc=' + esc(r.rc) + '</span>' : '') + '</div>'
    )).join('') : '<div class="empty">还没有手动运行记录</div>';
  } catch (e) {
    if (!silent) toast(e.message, true);
  }
}

async function runJob(job) {
  try {
    const r = await api('/api/run', { method: 'POST', body: { job } });
    toast('已启动：' + r.job);
    refreshDashboard();
  } catch (e) { toast(e.message, true); }
}

async function testMail() {
  try {
    toast('正在发送测试邮件…');
    const r = await api('/api/test-mail', { method: 'POST', body: {} });
    if (r.ok) toast('测试邮件已发送');
  } catch (e) { toast(e.message, true); }
}

// ---------------- 日程 ----------------
function schedRow(name, title, inner) {
  return '<div class="sched-row"><div class="sched-name">' + esc(title) +
    '</div><label class="inline-check"><input id="s-' + name + '-enabled" type="checkbox">启用</label>' + inner + '</div>';
}

function renderSchedule(s) {
  const html = [
    schedRow('archive', '新闻归档', '<label>每小时第几分钟<input id="s-archive-minute" type="number" min="0" max="59"></label><div></div>'),
    schedRow('digest_am', '早间日报', '<label>发送时间<input id="s-digest_am-time" type="time"></label><label class="inline-check"><input id="s-digest_am-brief" type="checkbox">含每日简报</label>'),
    schedRow('digest_noon', '午间日报', '<label>发送时间<input id="s-digest_noon-time" type="time"></label><label class="inline-check"><input id="s-digest_noon-brief" type="checkbox">含每日简报</label>'),
    schedRow('signal', '大盘信号', '<label>发送时间<input id="s-signal-time" type="time"></label><div></div>'),
    schedRow('weekly', '每周周报', '<label>周几<select id="s-weekly-weekday"><option value="0">周一</option><option value="1">周二</option><option value="2">周三</option><option value="3">周四</option><option value="4">周五</option><option value="5">周六</option><option value="6">周日</option></select></label><label>发送时间<input id="s-weekly-time" type="time"></label>'),
    schedRow('netprobe', '网络探针', '<label>间隔（分钟）<input id="s-netprobe-every" type="number" min="1" max="1440"></label><div></div>'),
    schedRow('watch', '自选检查', '<label>间隔（分钟）<input id="s-watch-every" type="number" min="1" max="1440"></label><label>开始小时<input id="s-watch-start" type="number" min="0" max="23"></label><label>结束小时<input id="s-watch-end" type="number" min="1" max="24"></label>'),
  ].join('');
  $('schedule-fields').innerHTML = html;
  $('s-archive-enabled').checked = !!s.archive.enabled;
  $('s-archive-minute').value = s.archive.minute;
  for (const key of ['digest_am', 'digest_noon', 'signal', 'weekly']) {
    $('s-' + key + '-enabled').checked = !!s[key].enabled;
    $('s-' + key + '-time').value = s[key].time || '';
  }
  $('s-digest_am-brief').checked = !!s.digest_am.brief;
  $('s-digest_noon-brief').checked = !!s.digest_noon.brief;
  $('s-weekly-weekday').value = String(s.weekly.weekday);
  $('s-netprobe-enabled').checked = !!s.netprobe.enabled;
  $('s-netprobe-every').value = s.netprobe.every_minutes;
  $('s-watch-enabled').checked = !!s.watch.enabled;
  $('s-watch-every').value = s.watch.every_minutes;
  $('s-watch-start').value = s.watch.start_hour;
  $('s-watch-end').value = s.watch.end_hour;
}

async function loadSchedule() {
  try {
    const s = await api('/api/schedule');
    const r = await api('/api/report');
    state.schedule = s; state.report = r;
    renderSchedule(s);
    $('r-per-section').value = r.digest.per_section;
    $('r-window-hours').value = r.digest.window_hours;
    $('r-min-conf').value = r.digest.min_confidence;
    $('r-weekly-days').value = r.weekly.days;
    $('r-weekly-conf').value = r.weekly.min_confidence;
    $('r-title').value = r.digest.title;
    $('r-digest-mail').checked = !!r.digest.send_mail;
    $('r-weekly-mail').checked = !!r.weekly.send_mail;
  } catch (e) { toast(e.message, true); }
}

function numVal(id) { return Number($(id).value); }
async function saveSchedule(ev) {
  ev.preventDefault();
  try {
    const s = {
      archive: { enabled: $('s-archive-enabled').checked, minute: numVal('s-archive-minute') },
      digest_am: { enabled: $('s-digest_am-enabled').checked, time: $('s-digest_am-time').value, brief: $('s-digest_am-brief').checked },
      digest_noon: { enabled: $('s-digest_noon-enabled').checked, time: $('s-digest_noon-time').value, brief: $('s-digest_noon-brief').checked },
      signal: { enabled: $('s-signal-enabled').checked, time: $('s-signal-time').value },
      weekly: { enabled: $('s-weekly-enabled').checked, weekday: Number($('s-weekly-weekday').value), time: $('s-weekly-time').value },
      netprobe: { enabled: $('s-netprobe-enabled').checked, every_minutes: numVal('s-netprobe-every') },
      watch: { enabled: $('s-watch-enabled').checked, every_minutes: numVal('s-watch-every'), start_hour: numVal('s-watch-start'), end_hour: numVal('s-watch-end') },
    };
    const r = await api('/api/schedule', { method: 'POST', body: s });
    state.schedule = r.config;
    toast('日程已保存');
  } catch (e) { toast(e.message, true); }
}
async function saveReport(ev) {
  ev.preventDefault();
  try {
    const r = {
      digest: { per_section: numVal('r-per-section'), window_hours: numVal('r-window-hours'), min_confidence: numVal('r-min-conf'), title: $('r-title').value, send_mail: $('r-digest-mail').checked },
      weekly: { days: numVal('r-weekly-days'), min_confidence: numVal('r-weekly-conf'), send_mail: $('r-weekly-mail').checked },
    };
    const res = await api('/api/report', { method: 'POST', body: r });
    state.report = res.config;
    toast('报告参数已保存');
  } catch (e) { toast(e.message, true); }
}

// ---------------- 日报内容 ----------------
async function loadBrief() {
  try {
    const b = await api('/api/brief');
    state.brief = b;
    document.querySelectorAll('#brief-modules input[data-module]').forEach((el) => { el.checked = !!(b.modules && b.modules[el.dataset.module]); });
    $('b-city').value = (b.location && b.location.city) || '';
    $('b-lat').value = b.location ? b.location.latitude : '';
    $('b-lon').value = b.location ? b.location.longitude : '';
    $('b-cal-url').value = b.calendar_url || '';
  } catch (e) { toast(e.message, true); }
}
async function saveBrief(ev) {
  ev.preventDefault();
  try {
    const b = Object.assign({}, state.brief || {});
    b.location = { city: $('b-city').value, latitude: Number($('b-lat').value), longitude: Number($('b-lon').value) };
    b.modules = {};
    document.querySelectorAll('#brief-modules input[data-module]').forEach((el) => { b.modules[el.dataset.module] = el.checked; });
    b.calendar_url = $('b-cal-url').value;
    b.include_netprobe = true;
    const res = await api('/api/brief', { method: 'POST', body: b });
    state.brief = res.config;
    toast('日报内容已保存');
  } catch (e) { toast(e.message, true); }
}

// ---------------- 收件人 ----------------
function splitList(v) { return String(v || '').split(/[\s,;，；\n]+/).map((x) => x.trim()).filter(Boolean); }
async function loadMail() {
  try {
    const d = await api('/api/recipients');
    const c = d.config || {};
    state.mail = c;
    $('m-smtp').value = c.smtp || '';
    $('m-port').value = c.port || 587;
    $('m-user').value = c.user || '';
    $('m-from-name').value = c.from_name || '';
    $('m-code').value = '';
    $('m-code').placeholder = c.has_code ? '已保存，留空保持不变' : '输入 SMTP 授权码';
    $('m-to').value = (c.to || []).join('\n');
    $('m-cc').value = (c.cc || []).join('\n');
    $('m-bcc').value = (c.bcc || []).join('\n');
    $('m-secret-hint').textContent = c.has_code ? '授权码已保存（不会回显）。' : '还没有保存授权码。';
  } catch (e) { toast(e.message, true); }
}
async function saveMail(ev) {
  ev.preventDefault();
  try {
    const body = {
      smtp: $('m-smtp').value.trim(), port: numVal('m-port'), user: $('m-user').value.trim(),
      code: $('m-code').value, from_name: $('m-from-name').value.trim(),
      to: splitList($('m-to').value), cc: splitList($('m-cc').value), bcc: splitList($('m-bcc').value),
    };
    if (!body.to.length) throw new Error('至少填一个收件人');
    const r = await api('/api/recipients', { method: 'POST', body });
    state.mail = r.config;
    $('m-code').value = '';
    toast('收件人已保存');
    await loadMail();
  } catch (e) { toast(e.message, true); }
}

// ---------------- 自选与提醒 ----------------
async function loadWatch() {
  try {
    const w = await api('/api/watchlist');
    const r = await api('/api/reminders');
    $('watch-json').value = JSON.stringify(w, null, 2);
    $('rem-json').value = JSON.stringify(r, null, 2);
  } catch (e) { toast(e.message, true); }
}
function parseEditor(id) {
  try { return JSON.parse($(id).value); }
  catch (e) { throw new Error('JSON 格式错误: ' + e.message); }
}
async function formatJson(id) {
  try { $(id).value = JSON.stringify(parseEditor(id), null, 2); }
  catch (e) { toast(e.message, true); }
}
async function saveWatch() {
  try {
    const r = await api('/api/watchlist', { method: 'POST', body: parseEditor('watch-json') });
    $('watch-json').value = JSON.stringify(r.config, null, 2);
    toast('自选设置已保存');
  } catch (e) { toast(e.message, true); }
}
async function saveReminders() {
  try {
    const r = await api('/api/reminders', { method: 'POST', body: parseEditor('rem-json') });
    $('rem-json').value = JSON.stringify(r.config, null, 2);
    toast('日程已保存');
  } catch (e) { toast(e.message, true); }
}

// ---------------- 数据源 ----------------
async function loadSources() {
  try {
    const s = await api('/api/sources');
    $('src-json').value = JSON.stringify(s, null, 2);
  } catch (e) { toast(e.message, true); }
}
async function saveSources() {
  try {
    const r = await api('/api/sources', { method: 'POST', body: parseEditor('src-json') });
    $('src-json').value = JSON.stringify(r.config, null, 2);
    toast('数据源配置已保存');
  } catch (e) { toast(e.message, true); }
}

// ---------------- AI 与安全 ----------------
async function loadAI() {
  try {
    const l = await api('/api/llm');
    const c = await api('/api/console');
    state.llm = l; state.console = c;
    $('l-base').value = l.baseUrl || '';
    $('l-model').value = l.model || '';
    $('l-key').value = '';
    $('l-key').placeholder = l.has_apiKey ? '已保存，留空保持不变' : '输入 API Key';
    $('l-python').value = l.python || '';
    $('pin-new').value = c.pin_set ? '' : '';
  } catch (e) { toast(e.message, true); }
}
async function saveLLM(ev) {
  ev.preventDefault();
  try {
    const body = { baseUrl: $('l-base').value.trim(), model: $('l-model').value.trim(), apiKey: $('l-key').value };
    const r = await api('/api/llm', { method: 'POST', body });
    state.llm = r.config;
    $('l-key').value = '';
    toast('AI 设置已保存');
    await loadAI();
  } catch (e) { toast(e.message, true); }
}
async function savePin(ev) {
  ev.preventDefault();
  try {
    const pin = $('pin-new').value;
    if (pin.length < 4) throw new Error('PIN 至少 4 个字符');
    await api('/api/console', { method: 'POST', body: { pin } });
    $('pin-new').value = '';
    toast('PIN 已更新');
  } catch (e) { toast(e.message, true); }
}

// ---------------- 日志 ----------------
async function loadLog() {
  try {
    const name = $('log-name').value;
    const lines = Math.max(10, Math.min(2000, Number($('log-lines').value) || 200));
    const d = await api('/api/logs?name=' + encodeURIComponent(name) + '&lines=' + lines);
    $('log-output').textContent = (d.lines && d.lines.length) ? d.lines.join('\n') : '（暂无日志）';
    $('log-output').scrollTop = $('log-output').scrollHeight;
  } catch (e) { toast(e.message, true); }
}

// ---------------- 启动 ----------------
document.addEventListener('DOMContentLoaded', () => {
  document.querySelectorAll('.tab').forEach((b) => b.addEventListener('click', () => switchTab(b.dataset.tab)));
  $('login-btn').addEventListener('click', doLogin);
  $('login-pin').addEventListener('keydown', (e) => { if (e.key === 'Enter') doLogin(); });
  $('logout-btn').addEventListener('click', async () => {
    try { await api('/api/logout', { method: 'POST', body: {} }); } catch (e) {}
    showLogin();
  });
  $('log-name').addEventListener('change', loadLog);
  boot();
});
