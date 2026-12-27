/* QLTwin 操作台前端：无框架、无外部依赖；所有数值来自 /api/*（同一套 qltwin 引擎） */
'use strict';

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const PAGES = {
  overview: '总览',
  link: '链路仿真',
  qubit: '比特仿真',
  lab: '闭环测试台',
  audit: '审计日志',
  report: '测试报告',
  station: '联合测控',
};
const CN = { nominal: '正常链路', detuned: '谐振腔失谐', connector_fault: '连接器劣化', mixed_fault: '组合故障' };

const S = {
  ov: null,
  page: '',
  bench: null, cond: null, preview: null,
  linkLoaded: false, linkBusy: false,
  qubitLoaded: false, qubitBusy: false,
  lab: { guardedChoice: null, running: false, finished: false, jobId: null, rendered: 0, events: [], pts: [], lim: null, ramp: null, result: null, tick: null, started: 0 },
  audit: { rel: null, banner: null, files: [] },
  report: { rel: null },
  pendingAudit: null, pendingReport: null,
};

/* ---------------- 基础工具 ---------------- */
function esc(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}
function isNum(x) { return x !== null && x !== undefined && x !== '' && Number.isFinite(Number(x)); }
function fmt(x, d = 2) { return isNum(x) ? Number(x).toFixed(d) : '—'; }
function ghz(hz, d = 6) { return isNum(hz) ? (Number(hz) / 1e9).toFixed(d) : '—'; }
function signed(x, d = 2, unit = '') {
  if (!isNum(x)) return '—';
  const v = Number(x);
  return (v >= 0 ? '+' : '−') + Math.abs(v).toFixed(d) + unit;
}
function kpi(label, value, sub = '', tone = '') {
  return `<div class="kpi ${tone}"><div class="k">${esc(label)}</div><div class="v">${esc(value)}</div><div class="s">${esc(sub)}</div></div>`;
}
function setRange(id, val, digits) {
  const el = $('#' + id);
  if (!el) return;
  el.value = val;
  const out = $('#' + el.dataset.out);
  if (out) out.textContent = Number(val).toFixed(Number(digits != null ? digits : el.dataset.digits || 2));
}

function toast(msg, type = 'bad') {
  const t = $('#toast');
  t.textContent = msg;
  t.className = 'toast show ' + type;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => { t.className = 'toast'; }, 4200);
}
const buttonContents = new WeakMap();
function spinBtn(btn, on, label) {
  if (!btn) return;
  if (on) {
    if (!buttonContents.has(btn)) buttonContents.set(btn, Array.from(btn.childNodes));
    btn.disabled = true;
    btn.innerHTML = `<span class="spinner"></span>${esc(label || '计算中…')}`;
  } else {
    btn.disabled = false;
    if (buttonContents.has(btn)) {
      btn.replaceChildren(...buttonContents.get(btn));
      buttonContents.delete(btn);
    }
  }
  const running = document.querySelector('#lk-run:disabled, #qb-run:disabled, #lab-run:disabled');
  window.chrome?.webview?.postMessage(running ? 'busy' : 'idle');
}
async function api(url, opts) {
  let res;
  try { res = await fetch(url, opts); } catch (e) { throw new Error('无法连接本地服务（' + e.message + '）'); }
  let data = null;
  try { data = await res.json(); } catch (e) { /* 非 JSON */ }
  if (!res.ok) throw new Error((data && data.error) || ('HTTP ' + res.status));
  return data;
}
function postJSON(url, body) {
  return api(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) });
}
async function pollJob(jobId, interval = 250, timeoutSec = 240) {
  const t0 = Date.now();
  for (;;) {
    const j = await api('/api/jobs/' + encodeURIComponent(jobId));
    if (j.state === 'error') throw new Error(j.error || '任务失败');
    if (j.state === 'done') return j;
    if (Date.now() - t0 > timeoutSec * 1000) throw new Error('等待超时');
    await sleep(interval);
  }
}

/* ---------------- 台架状态（链路 / 比特 / 闭环三页共用一份） ----------------
 * 链路仿真写 readout（读出腔 fr、连接器 VSWR）；比特仿真写 qubit_readout（g、n̄）；
 * 闭环测试台写 workflow（红线、爬坡）。任何一页改了，后端把新状态回传，这里统一重渲染：
 * 顶部链条 strip + 链路/比特页的"联动结果"提示框 + 测试台的台架条件卡。 */
function detuneText(v) { return (Math.abs(Number(v)) < 1e-9 ? '0.0' : signed(v, 1)) + ' MHz'; }

function setBench(p) {
  if (!p || !p.bench) return;
  S.bench = p.bench;
  if (p.conditions) S.cond = p.conditions;
  if (p.preview) S.preview = p.preview;
  renderChainStrip();
  renderLabConditions();
}
async function refreshBench() {
  try { setBench(await api('/api/bench')); } catch (e) { /* 静默：下一次操作还会再取 */ }
}

function renderChainStrip() {
  if (!S.bench || !S.cond) return;
  const b = S.bench, c = S.cond, pv = S.preview || {};
  const fr = Number(b.readout.fr_hz) / 1e9, conn = Number(b.readout.connector_vswr);
  const g = b.qubit_readout.g_mhz, nb = b.qubit_readout.nbar_demo;
  const minF = pv.min_fidelity != null ? pv.min_fidelity : 0.85;
  const detHot = Math.abs(c.detune_mhz) > 0.0005, connHot = conn > 1.0005;
  const fidBad = pv.ok === false, fidKnown = pv.fidelity != null;
  const labHot = c.scenario !== 'nominal' || fidBad;

  const n1 = `<div class="cc-node ${detHot || connHot ? 'hot' : ''}" data-goto="#link">
      <div class="cc-step"><b>① 链路仿真</b></div>
      <div class="cc-main">fr ${fr.toFixed(3)} GHz</div>
      <div class="cc-sub">失谐 ${detuneText(c.detune_mhz)} · VSWR ${fmt(conn, 2)}</div>
    </div>`;
  const n2 = `<div class="cc-node ${fidBad ? 'badline' : 'okline'}" data-goto="#qubit">
      <div class="cc-step"><b>② 比特仿真</b></div>
      <div class="cc-main">g/2π ${fmt(g, 0)} MHz · n̄ ${fmt(nb, 1)}</div>
      <div class="cc-sub">${fidKnown ? `读出保真度预估 <b>${fmt(pv.fidelity, 3)}</b> / ${fmt(minF, 2)}${pv.ok ? '' : ' · 不足'}` : '—'}</div>
    </div>`;
  const scen = c.scenario === 'nominal' ? '正常链路' : `「${c.scenario_cn}」`;
  const n3 = `<div class="cc-node ${labHot ? 'hot' : ''}" data-goto="#lab">
      <div class="cc-step"><b>③ 闭环测试台</b></div>
      <div class="cc-main">${scen}</div>
      <div class="cc-sub">失谐 ${detuneText(c.detune_mhz)} · VSWR ${fmt(conn, 2)}</div>
    </div>`;
  const html = n1 + '<span class="cc-arrow">→</span>' + n2 + '<span class="cc-arrow">→</span>' + n3;
  const which = { link: 0, qubit: 1, lab: 2 }[S.page];
  $$('.chain-strip').forEach((el) => {
    el.innerHTML = html;
    if (which != null) {
      const n = el.querySelectorAll('.cc-node')[which];
      if (n) n.classList.add('cur');
    }
  });
}

function renderLabConditions() {
  const host = $('#lab-cond');
  if (!host || !S.bench || !S.cond) return;
  const b = S.bench, c = S.cond, pv = S.preview || {};
  const minF = pv.min_fidelity != null ? pv.min_fidelity : 0.85;
  const detHot = Math.abs(c.detune_mhz) > 0.0005, connHot = c.connector_vswr > 1.0005;
  const fidKnown = pv.fidelity != null, fidBad = pv.ok === false;
  const item = (k, v, cls = '') => `<div class="cond-item ${cls}"><div class="k">${k}</div><div class="v">${v}</div></div>`;
  host.innerHTML = [
    item('读出腔 fr', Number(c.fr_ghz).toFixed(3) + ' GHz', detHot ? 'hot' : 'ok'),
    item('失谐', detHot ? signed(c.detune_mhz, 1, ' MHz') : '0.0 MHz', detHot ? 'hot' : 'ok'),
    item('连接器 VSWR', fmt(c.connector_vswr, 2), connHot ? 'hot' : 'ok'),
    item('场景', `<span class="badge ${c.scenario === 'nominal' ? 'ok' : 'bad'}">${esc(c.scenario_cn)}</span>`),
    item('g/2π', fmt(b.qubit_readout.g_mhz, 0) + ' MHz'),
    item('读出光子数 n̄', fmt(b.qubit_readout.nbar_demo, 1)),
    item('读出保真度预估', fidKnown ? `${fmt(pv.fidelity, 3)} ${fidBad ? '✕' : '✓'}（≥ ${fmt(minF, 2)}）` : '—', fidBad ? 'bad wide' : 'ok wide'),
  ].join('');
  syncLabInputs();
}

/* ---------------- 导航 ---------------- */
function pageFromHash() {
  const h = (location.hash || '#overview').slice(1);
  return Object.hasOwn(PAGES, h) ? h : 'overview';
}
async function showPage(name) {
  if (!Object.hasOwn(PAGES, name)) name = 'overview';
  S.page = name;
  $$('.page').forEach((p) => { p.hidden = (p.id !== 'page-' + name); });
  $$('#nav a').forEach((a) => a.classList.toggle('on', a.dataset.page === name));
  $('#page-title').textContent = PAGES[name];
  window.scrollTo({ top: 0 });
  if (S.bench) renderChainStrip();
  try {
    if (name === 'overview') await loadOverview();
    else if (name === 'link') { if (!S.linkLoaded) await runLink(); else { await refreshBench(); renderChainStrip(); } }
    else if (name === 'qubit') { if (!S.qubitLoaded) await runQubit(); else { await refreshBench(); renderChainStrip(); } }
    else if (name === 'lab') { await refreshBench(); if (S.ov) updateLabSummary(); renderStages(); drawRampChart(); }
    else if (name === 'station') await station.open();
    else if (name === 'audit') { const p = S.pendingAudit; S.pendingAudit = null; await loadAuditList(p || S.audit.rel); }
    else if (name === 'report') { const p = S.pendingReport; S.pendingReport = null; await loadReportList(p || S.report.rel); }
  } catch (e) {
    toast(e.message || String(e));
  }
}
function go(hash) {
  if (location.hash === hash) showPage(hash.slice(1));
  else location.hash = hash;
}

/* ---------------- 总览 ---------------- */
function latestRun(runs, sc) { return runs.find((r) => r.scenario === sc); }

async function loadOverview() {
  S.ov = await api('/api/overview');
  setBench(S.ov);
  $('#seed-val').textContent = S.ov.seed != null ? S.ov.seed : '—';
  $('#ver-val').textContent = S.ov.version || '—';
  renderOverview();
}

function renderOverview() {
  const runs = S.ov.runs || [];
  const d = S.ov.defaults;
  const targetHz = d.workflow.target_fr_ghz * 1e9;
  const nom = latestRun(runs, 'nominal');
  const cards = [];
  if (nom && nom.fit) {
    const f = nom.fit;
    cards.push(kpi('闭环拟合 fr', ghz(f.fr_hz) + ' GHz', `偏差 ${signed((f.fr_hz - targetHz) / 1e3, 1, ' kHz')} · 残差 ${fmt(f.fit_rms_db, 4)} dB`, (nom.metrics_pass ?? nom.overall_pass) ? 'ok' : ''));
    cards.push(kpi('指标判定', nom.sweep_executed ? ((nom.metrics_pass ?? nom.overall_pass) ? '全部合格' : '不合格') : '自检未过',
      `Qi ${Math.round(f.qi).toLocaleString()} · Qc ${Math.round(f.qc).toLocaleString()} · 陷波 ${fmt(f.notch_depth_db, 2)} dB`,
      (nom.metrics_pass ?? nom.overall_pass) ? 'ok' : 'bad'));
  } else {
    cards.push(kpi('闭环拟合 fr', '—', '还没有闭环运行'));
    cards.push(kpi('指标判定', '—', '还没有闭环运行'));
  }
  if (nom && nom.trip) {
    const t = nom.trip;
    cards.push(kpi('安全联锁', '已锁存 · ' + String(t.stage || ''), String(t.reason || '').split(';')[0].trim(), 'bad'));
  } else if (nom?.guard_rejections?.length) {
    cards.push(kpi('安全联锁', '保护提前停止', '未锁存', 'warn'));
  } else if (nom) {
    cards.push(kpi('安全联锁', '未触发', '爬坡全程都在红线内', 'ok'));
  } else {
    cards.push(kpi('安全联锁', '—', '—'));
  }
  if (nom && nom.audit_verify) {
    const v = nom.audit_verify;
    cards.push(kpi('审计哈希链', `${v.n} 条 · ${v.ok ? '校验通过' : '断链'}`,
      v.ok ? `链尾 ${String(v.last_hash || '').slice(0, 18)}…` : `首个断点 seq=${v.first_bad_seq}`, v.ok ? 'ok' : 'bad'));
  } else {
    cards.push(kpi('审计哈希链', '—', '—'));
  }
  $('#ov-cards').innerHTML = cards.join('');

  const scDefs = [['nominal', '正常链路'], ['detuned', '谐振腔失谐'], ['connector_fault', '连接器劣化']];
  $('#ov-scenarios').innerHTML = scDefs.map(([sc, cn]) => {
    const r = latestRun(runs, sc);
    if (!r) {
      return `<div class="sc-card"><div class="sc-top"><span class="sc-name">${cn}</span><span class="badge">未运行</span></div></div>`;
    }
    let badge;
    if (!r.sweep_executed) badge = '<span class="badge bad">自检未过 · 未扫频</span>';
    else if ((r.metrics_pass ?? r.overall_pass)) badge = '<span class="badge ok">全部合格</span>';
    else badge = '<span class="badge bad">不合格</span>';
    const f = r.fit || {};
    const av = r.audit_verify || {};
    return `<div class="sc-card">
      <div class="sc-top"><span class="sc-name">${cn}</span>${badge}</div>
      <div class="sc-line"><span>拟合 fr</span><b>${r.fit ? ghz(f.fr_hz) + ' GHz' : '—（未扫频）'}</b></div>
      <div class="sc-line"><span>安全联锁</span><b>${r.trip ? '已锁存 · ' + esc(String(r.trip.stage)) : r.guard_rejections?.length ? '保护提前停止 · 未锁存' : '未触发'}</b></div>
      <div class="sc-line"><span>审计日志</span><b>${av.n != null ? av.n + ' 条 · ' + (av.ok ? '通过' : '断链') : '—'}</b></div>
      <div class="sc-actions">
        <button class="btn-link" data-open-audit="${esc(r.audit_rel || '')}">看审计日志</button>
        <button class="btn-link" data-open-report="${esc(r.report_rel || '')}">看报告</button>
      </div>
    </div>`;
  }).join('');

  const rows = runs.slice(0, 8).map((r) => {
    const f = r.fit || {};
    const av = r.audit_verify || {};
    const judge = !r.sweep_executed ? '<span class="badge bad">自检未过</span>'
      : ((r.metrics_pass ?? r.overall_pass) ? '<span class="badge ok">合格</span>' : '<span class="badge bad">不合格</span>');
    const when = String(r.started_at || '').replace('T', ' ').slice(0, 19);
    return `<tr>
      <td>${esc(when)}<div class="hint">${r.scope === 'ui' ? '操作台' : '命令行'} · ${esc(r.scenario_cn || r.scenario || '')}</div></td>
      <td class="mono">${esc(r.run_id || '')}</td>
      <td class="num">${r.fit ? ghz(f.fr_hz) + ' GHz' : '—'}</td>
      <td>${judge}</td>
      <td>${r.trip ? '已锁存 · ' + esc(String(r.trip.stage)) : r.guard_rejections?.length ? '保护提前停止 · 未锁存' : '未触发'}</td>
      <td>${av.n != null ? av.n + ' 条 ' + (av.ok ? '✓' : '✕') : '—'}</td>
      <td><button class="btn-link" data-open-report="${esc(r.report_rel || '')}">报告</button><button class="btn-link" data-open-audit="${esc(r.audit_rel || '')}">审计</button></td>
    </tr>`;
  }).join('');
  $('#ov-runs').innerHTML = `<thead><tr><th>开始时间 (UTC)</th><th>run_id</th><th class="num">拟合 fr</th><th>判定</th><th>安全联锁</th><th>审计</th><th></th></tr></thead><tbody>${rows || '<tr><td colspan="7" class="empty">还没有运行记录</td></tr>'}</tbody>`;
}

/* ---------------- 链路仿真 ---------------- */
function readLinkParams() {
  return {
    fr_ghz: +$('#lk-fr').value,
    ro_connector_vswr: +$('#lk-roconn').value,
    xy_connector_vswr: +$('#lk-conn').value,
    xy_adapter_pf: +$('#lk-cap').value,
    xy_bond_nh: +$('#lk-bond').value,
  };
}
async function runLink() {
  if (S.linkBusy) return;
  S.linkBusy = true;
  const btn = $('#lk-run');
  spinBtn(btn, true, '仿真中…');
  $('#lk-status').textContent = '正在计算…';
  try {
    const d = await postJSON('/api/link', readLinkParams());
    setBench(d);
    renderLink(d);
    S.linkLoaded = true;
    $('#lk-status').textContent = `计算完成 · 用时 ${d.elapsed_sec} s`;
  } catch (e) {
    $('#lk-status').textContent = '出错：' + e.message;
    toast(e.message);
  } finally {
    S.linkBusy = false;
    spinBtn(btn, false);
  }
}
function renderLink(d) {
  const f = d.readout.fit, err = d.readout.fit_error, lim = d.limits;
  $('#lk-kpis').innerHTML = [
    kpi('带外 |S21|', signed(d.readout.s21_db_off_resonance, 2, ' dB'), '读出链远带外增益', 'accent'),
    kpi('谐振处 |S21|', signed(d.readout.s21_db_min, 2, ' dB'), `陷波 ${fmt(f.notch_depth_db, 2)} dB`, ''),
    kpi('拟合 fr', ghz(f.fr_hz) + ' GHz', `真值 ${ghz(d.readout.truth.fr_hz)} GHz · 差 ${signed(err.fr_hz / 1e3, 1, ' kHz')}`, 'ok'),
    kpi('Qi / Qc', Math.round(f.qi).toLocaleString() + ' / ' + Math.round(f.qc).toLocaleString(), `Ql ${fmt(f.ql, 1)} · κ/2π ${fmt(f.kappa_hz / 1e6, 3)} MHz`, ''),
    kpi('拟合残差 RMS', fmt(f.fit_rms_db, 4) + ' dB', `最大 ${fmt(f.fit_max_db, 4)} dB · 迭代 ${f.nfev} 次`, f.fit_rms_db <= 0.5 ? 'ok' : 'warn'),
    kpi('读出链源端 VSWR（带内最大）', fmt(d.readout.vswr_source_max_over_band, 3),
      `红线 ≤ ${fmt(lim.vswr_source_max, 2)} · 连接器 VSWR ${fmt(d.params.readout.connector_vswr, 2)}`,
      d.readout.vswr_source_max_over_band > lim.vswr_source_max ? 'bad' : 'ok'),
  ].join('');
  $('#lk-fig-s21').src = d.figures.s21;
  $('#lk-fig-vswr').src = d.figures.vswr;
  $('#lk-fig-s11').src = d.figures.s11;
  $('#lk-fig-prof').src = d.figures.profile;
  const vn = $('#lk-vswr-note');
  if (vn) vn.textContent = '≤ ' + Number(lim.vswr_source_max).toFixed(2);

  const rows = d.xy.labels.map((label) => {
    const c = d.xy.cases[label];
    const over = c.vswr_at_f_op > lim.vswr_source_max;
    return `<tr>
      <td>${label === 'nominal' ? '<b>标称（无失配）</b>' : `<span class="mono">${esc(label)}</span>`}</td>
      <td class="num">${fmt(c.vswr_at_f_op, 3)} ${over ? `<span class="badge bad">超 ${fmt(lim.vswr_source_max, 2)}</span>` : '<span class="badge ok">正常</span>'}</td>
      <td class="num">${signed(c.p_back_at_source_dbm, 2, ' dBm')}</td>
      <td class="num">${fmt(c.path_loss_source_to_qubit_db, 2)} dB</td>
      <td class="num">${signed(c.p_fwd_qubit_plane_dbm, 2, ' dBm')}</td>
    </tr>`;
  }).join('');
  $('#lk-table').innerHTML = `<thead><tr><th>失配情形</th><th class="num">源端口 VSWR @ 7 GHz</th><th class="num">源端口反射功率（0 dBm 源）</th><th class="num">源 → 比特面损耗</th><th class="num">比特面入射功率</th></tr></thead><tbody>${rows}</tbody>`;
}

/* ---------------- 比特仿真 ---------------- */
function readQubitParams() {
  return {
    rabi_drive_mhz: +$('#qb-rabi').value,
    ramsey_detuning_mhz: +$('#qb-ramsey').value,
    t1_us: +$('#qb-t1').value,
    t2star_us: +$('#qb-t2').value,
    nbar_demo: +$('#qb-nbar').value,
    g_mhz: +$('#qb-g').value,
  };
}
async function runQubit() {
  if (S.qubitBusy) return;
  S.qubitBusy = true;
  const btn = $('#qb-run');
  spinBtn(btn, true, '仿真中…');
  const t0 = performance.now();
  $('#qb-status').textContent = '正在计算…';
  $('#qb-loading').hidden = false;
  $('#qb-loading-text').textContent = '正在计算… 0.0 s';
  const timer = setInterval(() => {
    $('#qb-loading-text').textContent = `正在计算… ${((performance.now() - t0) / 1000).toFixed(1)} s`;
  }, 200);
  try {
    const start = await postJSON('/api/qubit', readQubitParams());
    setBench(start);
    const job = await pollJob(start.job_id, 400);
    setBench(job.result);
    renderQubit(job.result);
    S.qubitLoaded = true;
    $('#qb-status').textContent = `计算完成 · 用时 ${job.elapsed} s`;
  } catch (e) {
    $('#qb-status').textContent = '出错：' + e.message;
    toast(e.message);
  } finally {
    clearInterval(timer);
    $('#qb-loading').hidden = true;
    S.qubitBusy = false;
    spinBtn(btn, false);
  }
}
function renderQubit(r) {
  const nb = $('#qb-notes');
  const notes = r.notes || [];
  if (notes.length) {
    nb.innerHTML = `<div class="banner-ico">i</div><div>${notes.map((t) => `<div class="banner-sub">${esc(t)}</div>`).join('')}</div>`;
    nb.classList.remove('hidden');
  } else {
    nb.classList.add('hidden');
  }
  const ro = r.readout, qk = r.qiskit_ramsey;
  $('#qb-kpis').innerHTML = [
    kpi('Rabi 频率 f_R', fmt(r.rabi.freq_mhz, 3) + ' MHz', `输入 ${fmt(r.rabi.truth_mhz, 1)} MHz · t_π ${fmt(r.rabi.t_pi_ns, 2)} ns · R² ${fmt(r.rabi.r2, 6)}`, 'ok'),
    kpi('Ramsey 失谐', fmt(r.ramsey.freq_mhz, 4) + ' MHz', `输入 ${fmt(r.ramsey.truth_detuning_mhz, 2)} MHz · R² ${fmt(r.ramsey.r2, 5)}`, ''),
    kpi('T2*（Ramsey 包络）', fmt(r.ramsey.t2star_fit_us, 4) + ' µs', `输入 ${fmt(r.ramsey.t2star_input_us, 2)} µs · |2⟩ 泄漏 ${Number(r.rabi.leakage).toExponential(2)}`, ''),
    kpi('T1（能量弛豫）', fmt(r.t1.t1_us, 3) + ' µs', `输入 ${fmt(r.t1.truth_us, 1)} µs · R² ${fmt(r.t1.r2, 6)}`, ''),
    kpi('Qiskit 电路 Ramsey', fmt(qk.freq_mhz, 4) + ' MHz', `误差 ${signed(qk.detuning_error_khz, 1, ' kHz')} · ${qk.shots} shots`, ''),
    kpi('χ/2π · κ/2π', fmt(ro.chi_mhz, 3) + ' · ' + fmt(ro.kappa_mhz, 2) + ' MHz', `χ/κ = ${fmt(ro.chi_over_kappa, 3)}`, ''),
    kpi('读出分离度 |Δα|', fmt(ro.separation, 3), `n̄ = ${ro.nbar_demo}`, ro.separation > 1 ? 'ok' : 'warn'),
    kpi('单次读出保真度', fmt(ro.fidelity_demo, 4), `n̄ = ${ro.nbar_demo} · MC 20000`, ro.fidelity_demo >= 0.85 ? 'ok' : (ro.fidelity_demo >= 0.7 ? 'warn' : 'bad')),
  ].join('');
  const figs = r.figures || {};
  const set = (sel, key) => { const el = $(sel); if (el && figs[key]) el.src = figs[key]; };
  set('#qb-fig-rabi', 'rabi');
  set('#qb-fig-chev', 'rabi_chevron');
  set('#qb-fig-ramsey', 'ramsey');
  set('#qb-fig-t1', 't1');
  set('#qb-fig-qk', 'qiskit_ramsey');
  set('#qb-fig-iq', 'readout_iq');
  set('#qb-fig-fid', 'readout_fidelity');
}

/* ---------------- 闭环测试台 ----------------
 * 测试条件（失谐 / 连接器 VSWR / 比特读出旋钮）不再由测试台自己填：
 * 全部由台架状态派生（见上方 setBench / renderLabConditions）。测试台只调自己的
 * 红线与爬坡，跑完写回台架状态（链路图 VSWR 红线跟着走）。 */
function syncLabInputs() {
  if (!S.bench || !S.bench.workflow) return;
  const wf = S.bench.workflow;
  $('#lb-lim-vswr').value = wf.limits.vswr_source_max;
  $('#lb-lim-fwd').value = wf.limits.p_forward_sample_max_dbm;
  $('#lb-lim-ref').value = wf.limits.p_reflected_sample_max_dbm;
  $('#lb-ramp-start').value = wf.ramp.start_dbm;
  $('#lb-ramp-stop').value = wf.ramp.stop_dbm;
  $('#lb-ramp-step').value = wf.ramp.step_db;
  // 用户明确选择后，异步返回的旧台架快照不能再覆盖该选择。
  $('#lb-guarded').checked = S.lab.guardedChoice ?? !!wf.guarded;
  S.lab.lim = Object.assign({}, wf.limits);
  S.lab.ramp = { start_dbm: wf.ramp.start_dbm, stop_dbm: wf.ramp.stop_dbm, step_db: wf.ramp.step_db };
}
function readLabPayload() {
  return {
    limits: {
      vswr_source_max: +$('#lb-lim-vswr').value,
      p_forward_sample_max_dbm: +$('#lb-lim-fwd').value,
      p_reflected_sample_max_dbm: +$('#lb-lim-ref').value,
    },
    ramp: { start_dbm: +$('#lb-ramp-start').value, stop_dbm: +$('#lb-ramp-stop').value, step_db: +$('#lb-ramp-step').value },
    guarded: !!( $('#lb-guarded') && $('#lb-guarded').checked ),
  };
}
function updateLabSummary() {
  if (!S.ov) return;
  if (!S.lab.running && S.lab.finished) {
    $('#lab-status').textContent = '条件已更新，可重新运行。';
  }
}

function bindLab() {
  $('#lb-guarded').addEventListener('change', (event) => {
    S.lab.guardedChoice = event.target.checked;
  });
  ['lb-lim-vswr', 'lb-lim-fwd', 'lb-lim-ref'].forEach((id) => $('#' + id).addEventListener('change', () => {
    if (S.lab.running) return;
    S.lab.lim = { vswr_source_max: +$('#lb-lim-vswr').value, p_forward_sample_max_dbm: +$('#lb-lim-fwd').value, p_reflected_sample_max_dbm: +$('#lb-lim-ref').value };
    drawRampChart();
  }));
  ['lb-ramp-start', 'lb-ramp-stop'].forEach((id) => $('#' + id).addEventListener('change', () => {
    if (S.lab.running) return;
    S.lab.ramp = { start_dbm: +$('#lb-ramp-start').value, stop_dbm: +$('#lb-ramp-stop').value };
    drawRampChart();
  }));
  $('#lab-run').addEventListener('click', startLab);
  $('#lab-open-report').addEventListener('click', () => {
    if (S.lab.result && S.lab.result.report_rel) { S.pendingReport = S.lab.result.report_rel; go('#report'); }
  });
  $('#lab-open-audit').addEventListener('click', () => {
    if (S.lab.result && S.lab.result.audit_rel) { S.pendingAudit = S.lab.result.audit_rel; go('#audit'); }
  });
}

function resetLabUI(payload) {
  S.lab.events = [];
  S.lab.pts = [];
  S.lab.rendered = 0;
  S.lab.finished = false;
  S.lab.result = null;
  S.lab.lim = {
    vswr_source_max: payload.limits.vswr_source_max,
    p_forward_sample_max_dbm: payload.limits.p_forward_sample_max_dbm,
    p_reflected_sample_max_dbm: payload.limits.p_reflected_sample_max_dbm,
  };
  S.lab.ramp = { start_dbm: payload.ramp.start_dbm, stop_dbm: payload.ramp.stop_dbm, step_db: payload.ramp.step_db };
  $('#lab-events').innerHTML = '<div class="ev-empty">测试启动，等待仪器响应…</div>';
  $('#lab-ev-count').textContent = '0 条';
  const bn = $('#lab-banner'); bn.className = 'banner hidden'; bn.innerHTML = '';
  const vt = $('#lab-verdict'); vt.className = 'verdict hidden'; vt.innerHTML = '';
  $('#lab-detail-card').hidden = true;
  $('#lab-fig-card').hidden = true;
  if ($('#lab-compare-card')) $('#lab-compare-card').hidden = true;
  $('#lab-progress-title').textContent = '测试进行中';
  $('#lab-elapsed').textContent = '0.0 s';
  renderStages();
  drawRampChart();
}

async function startLab() {
  if (S.lab.running) return;
  if (!S.ov) { toast('总览还没加载完，请稍候'); return; }
  const payload = readLabPayload();
  S.lab.running = true;
  S.lab.started = performance.now();
  resetLabUI(payload);
  const btn = $('#lab-run');
  spinBtn(btn, true, '测试进行中…');
  $('#lab-status').textContent = '运行中…';
  clearInterval(S.lab.tick);
  S.lab.tick = setInterval(() => {
    if (S.lab.running) $('#lab-elapsed').textContent = ((performance.now() - S.lab.started) / 1000).toFixed(1) + ' s';
  }, 100);
  try {
    const start = await postJSON('/api/workflow', payload);
    S.lab.jobId = start.job_id;
    if (start.bench) { S.bench = start.bench; S.cond = start.conditions; if (start.preview) S.preview = start.preview; renderChainStrip(); }
    for (;;) {
      const j = await api('/api/jobs/' + encodeURIComponent(S.lab.jobId));
      const evs = j.events || [];
      if (evs.length > S.lab.rendered) ingestEvents(evs);
      if (j.state === 'error') throw new Error(j.error || '测试失败');
      if (j.state === 'done') { finalizeLab(j); break; }
      await sleep(110);
    }
    $('#lab-status').textContent = `完成 · 用时 ${((performance.now() - S.lab.started) / 1000).toFixed(1)} s`;
  } catch (e) {
    $('#lab-progress-title').textContent = '测试出错';
    $('#lab-status').textContent = '出错：' + e.message;
    toast(e.message);
  } finally {
    clearInterval(S.lab.tick);
    S.lab.running = false;
    if (S.lab.finished) syncLabInputs();          // 回填生效后的红线 / 爬坡（例如步长被自动加大）
    spinBtn(btn, false);
  }
}

function ingestEvents(all) {
  const box = $('#lab-events');
  for (let i = S.lab.rendered; i < all.length; i++) {
    const ev = all[i];
    S.lab.events.push(ev);
    if (ev.event === 'limit_check' && ev.readings && String(ev.stage || '').indexOf('ramp[') === 0) {
      S.lab.pts.push({
        p: Number(ev.readings.p_source_dbm),
        fwd: Number(ev.readings.p_forward_sample_dbm),
        ref: Number(ev.readings.p_reflected_sample_dbm),
        ok: ev.ok !== false,
      });
    }
    appendEventRow(box, ev);
  }
  S.lab.rendered = all.length;
  $('#lab-ev-count').textContent = S.lab.events.length + ' 条';
  box.scrollTop = box.scrollHeight;
  renderStages();
  drawRampChart();
}
function appendEventRow(box, ev) {
  if (S.lab.events.length === 1 || box.querySelector('.ev-empty')) box.innerHTML = '';
  const alertEv = ['interlock_triggered', 'interlock_latched', 'interlock_latch_failed', 'power_change_refused', 'interlock_bypass_detected'].indexOf(ev.event) >= 0;
  const cls = alertEv || ev.ok === false ? 'ev bad' : (ev.ok === true ? 'ev ok' : 'ev');
  const div = document.createElement('div');
  div.className = cls;
  div.innerHTML = `<span class="ev-seq">${esc(ev.seq)}</span><span class="ev-time">${esc(ev.ts || '')}</span>` +
    `<span class="ev-name">${esc(ev.cn || ev.event)}<span class="ev-code">${esc(ev.event)}</span></span>` +
    `<span class="ev-digest">${esc(ev.digest || '')}</span>`;
  box.appendChild(div);
}

function stageStates() {
  const evs = S.lab.events;
  const seen = (n) => evs.some((e) => e.event === n);
  const tripEv = evs.find((e) => e.event === 'interlock_triggered' || e.event === 'preventive_stop');
  const tripStage = tripEv ? String(tripEv.stage || '') : null;
  const noTripDone = seen('ramp_completed_no_trip');
  const finished = S.lab.finished;
  const st = {};
  st.self = tripStage === 'self_check' ? 'fail' : (seen('self_check') ? 'done' : (S.lab.running ? 'active' : 'pending'));
  if (tripStage === 'self_check') st.sweep = 'skip';
  else if (seen('sweep_complete')) st.sweep = 'done';
  else if (seen('self_check')) st.sweep = 'active';
  else st.sweep = 'pending';
  st.fit = seen('fit_result') ? 'done' : (seen('sweep_complete') ? 'active' : 'pending');
  st.judge = seen('judgement') ? 'done' : (seen('fit_result') ? 'active' : 'pending');
  st.diag = seen('diagnosis') ? 'done' : (seen('judgement') ? 'active' : 'pending');
  const rampTrip = !!(tripStage && tripStage.indexOf('ramp[') === 0);
  if (rampTrip) st.ramp = 'fail';
  else if (noTripDone) st.ramp = 'done';
  else if (seen('ramp_start') || seen('diagnosis')) st.ramp = 'active';
  else st.ramp = 'pending';
  if (tripStage === 'self_check') { st.fit = 'skip'; st.judge = 'skip'; st.diag = seen('diagnosis') ? 'done' : 'skip'; st.ramp = 'skip'; }
  if (seen('interlock_triggered')) st.interlock = (seen('power_change_refused') || seen('interlock_latched')) ? 'fail' : 'active';
  else if (noTripDone || finished) st.interlock = 'skip';
  else if (seen('ramp_start')) st.interlock = 'active';
  else st.interlock = 'pending';
  st.report = (seen('report_generated') || seen('run_end') || finished) ? 'done' : 'pending';
  return st;
}
function renderStages() {
  const host = $('#lab-stages');
  if (!host) return;
  const st = stageStates();
  const defs = [['self', '自检'], ['sweep', '扫频'], ['fit', '拟合'], ['judge', '判定'], ['diag', '诊断'], ['ramp', '爬坡'], ['interlock', '联锁'], ['report', '报告']];
  host.innerHTML = defs.map(([k, label]) => {
    const s = st[k];
    let text = label;
    if (k === 'interlock') { if (s === 'fail') text = '联锁已触发'; else if (s === 'skip') text = '未触发联锁'; }
    const ico = s === 'done' ? '✓' : s === 'fail' ? '✕' : s === 'active' ? '<span class="pulse"></span>' : s === 'skip' ? '–' : '';
    return `<span class="stage ${s}"><span class="stage-ico">${ico}</span>${esc(text)}</span>`;
  }).join('<span class="stage-arrow">›</span>');
}

function drawRampChart() {
  const svg = $('#lab-chart');
  if (!svg) return;
  const W = 560, H = 240, L = 48, R = 16, T = 16, B = 32;
  const pts = S.lab.pts || [];
  const lim = S.lab.lim || { vswr_source_max: 1.5, p_forward_sample_max_dbm: -45, p_reflected_sample_max_dbm: -55 };
  const ramp = S.lab.ramp || { start_dbm: -30, stop_dbm: 18 };
  let xmin = Number(ramp.start_dbm), xmax = Number(ramp.stop_dbm);
  if (!isNum(xmin) || !isNum(xmax) || xmax <= xmin) { xmin = -30; xmax = 18; }
  pts.forEach((p) => { if (isNum(p.p)) { xmin = Math.min(xmin, p.p); xmax = Math.max(xmax, p.p); } });
  let lo = Math.min(lim.p_forward_sample_max_dbm, lim.p_reflected_sample_max_dbm);
  let hi = Math.max(lim.p_forward_sample_max_dbm, lim.p_reflected_sample_max_dbm);
  pts.forEach((p) => { [p.fwd, p.ref].forEach((v) => { if (isNum(v)) { lo = Math.min(lo, v); hi = Math.max(hi, v); } }); });
  let ymin = Math.floor((lo - 6) / 10) * 10, ymax = Math.ceil((hi + 10) / 10) * 10;
  if (ymax - ymin < 40) ymax = ymin + 40;
  const px = (v) => L + (v - xmin) / (xmax - xmin) * (W - L - R);
  const py = (v) => T + (ymax - v) / (ymax - ymin) * (H - T - B);
  let out = '';
  const ystep = (ymax - ymin) > 90 ? 20 : 10;
  for (let y = Math.ceil(ymin / ystep) * ystep; y <= ymax + 1e-9; y += ystep) {
    out += `<line x1="${L}" y1="${py(y).toFixed(1)}" x2="${W - R}" y2="${py(y).toFixed(1)}" stroke="#eef1f5" stroke-width="1"/>`;
    out += `<text x="${L - 7}" y="${(py(y) + 4).toFixed(1)}" text-anchor="end" class="ax">${y}</text>`;
  }
  for (let i = 0; i <= 5; i++) {
    const v = xmin + (xmax - xmin) * i / 5;
    out += `<line x1="${px(v).toFixed(1)}" y1="${T}" x2="${px(v).toFixed(1)}" y2="${H - B}" stroke="#f7f9fb" stroke-width="1"/>`;
    out += `<text x="${px(v).toFixed(1)}" y="${H - B + 15}" text-anchor="middle" class="ax">${v.toFixed(0)}</text>`;
  }
  out += `<line x1="${L}" y1="${H - B}" x2="${W - R}" y2="${H - B}" stroke="#cfd6e0" stroke-width="1"/>`;
  out += `<text x="${W - R}" y="${H - 4}" text-anchor="end" class="ax">源功率 P_src (dBm)</text>`;

  const fwdL = Number(lim.p_forward_sample_max_dbm), refL = Number(lim.p_reflected_sample_max_dbm);
  out += `<line x1="${L}" y1="${py(fwdL).toFixed(1)}" x2="${W - R}" y2="${py(fwdL).toFixed(1)}" stroke="#b54708" stroke-width="1.2" stroke-dasharray="5 4"/>`;
  out += `<text x="${L + 6}" y="${(py(fwdL) - 5).toFixed(1)}" text-anchor="start" class="ax-strong" style="fill:#b54708">前向红线 ${fwdL} dBm</text>`;
  out += `<line x1="${L}" y1="${py(refL).toFixed(1)}" x2="${W - R}" y2="${py(refL).toFixed(1)}" stroke="#b42318" stroke-width="1.2" stroke-dasharray="5 4"/>`;
  out += `<text x="${L + 6}" y="${(py(refL) - 5).toFixed(1)}" text-anchor="start" class="ax-strong" style="fill:#b42318">反射红线 ${refL} dBm</text>`;

  out += `<g><line x1="${L + 8}" y1="${T + 9}" x2="${L + 26}" y2="${T + 9}" stroke="#1f4e79" stroke-width="2.4"/><text x="${L + 31}" y="${T + 13}" class="ax" style="fill:#1f4e79">前向功率 @ 样品</text></g>`;
  out += `<g><line x1="${L + 122}" y1="${T + 9}" x2="${L + 140}" y2="${T + 9}" stroke="#d9480f" stroke-width="2.4"/><text x="${L + 145}" y="${T + 13}" class="ax" style="fill:#d9480f">反射功率 @ 样品</text></g>`;

  if (!pts.length) {
    out += `<text x="${((L + W - R) / 2).toFixed(1)}" y="${((T + H - B) / 2 + 8).toFixed(1)}" text-anchor="middle" class="ax">等待第一档读数…</text>`;
  } else {
    const series = (key, color) => {
      const v = pts.filter((p) => isNum(p[key]));
      if (!v.length) return '';
      const d = v.map((p, i) => `${i ? 'L' : 'M'}${px(p.p).toFixed(1)},${py(p[key]).toFixed(1)}`).join(' ');
      return `<path d="${d}" fill="none" stroke="${color}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>` +
        v.map((p) => `<circle cx="${px(p.p).toFixed(1)}" cy="${py(p[key]).toFixed(1)}" r="2.6" fill="${color}"/>`).join('');
    };
    out += series('fwd', '#1f4e79') + series('ref', '#d9480f');
    const tr = pts.find((p) => p.ok === false);
    if (tr) {
      out += `<circle cx="${px(tr.p).toFixed(1)}" cy="${py(tr.fwd).toFixed(1)}" r="6.5" fill="none" stroke="#b42318" stroke-width="1.6"/>`;
      out += `<circle cx="${px(tr.p).toFixed(1)}" cy="${py(tr.ref).toFixed(1)}" r="6.5" fill="none" stroke="#b42318" stroke-width="1.6"/>`;
    }
  }
  svg.innerHTML = out;
}

function finalizeLab(job) {
  S.lab.finished = true;
  const r = job.result;
  S.lab.result = r;
  $('#lab-progress-title').textContent = '测试完成';
  $('#lab-elapsed').textContent = ((performance.now() - S.lab.started) / 1000).toFixed(1) + ' s';
  renderStages();
  if (!r) { toast('任务完成但没有返回结果'); return; }

  /* ---- 保护模式 / 联锁横幅：区分「预防拒绝」与「硬件联锁锁存」 ---- */
  const bn = $('#lab-banner');
  const trip = r.trip;
  const rejs = r.guard_rejections || [];
  const sr = r.shutdown_report;
  const exitLine = sr
    ? `输出关断确认 <code>${esc(String(sr.output_confirmed_off))}</code> · 已关闭 <code>${esc(String(sr.closed))}</code>` +
      (sr.failures && sr.failures.length ? ` · 失败 ${esc(sr.failures.map((f) => f.step + ':' + f.message).join('；'))}` : '')
    : '退出保护报告缺失';
  if (r.guarded_mode) {
    if (rejs.length) {
      const last = rejs[rejs.length - 1];
      bn.className = 'banner warn';
      bn.innerHTML = `<div class="banner-ico">!</div><div>
        <div class="banner-title">预防保护拒绝（未触发硬件联锁锁存）</div>
        <div class="banner-sub">阶段 <code>${esc(last.stage)}</code> · 功率${esc(last.power_command || '状态未知')} · <code>${esc(last.phase)}</code> · 原因 <code>${esc(last.reason)}</code></div>
        <div class="banner-sub">${esc(last.message)}</div>
        <div class="banner-sub">${exitLine}</div>
      </div>`;
    } else {
      bn.className = 'banner ok';
      bn.innerHTML = `<div class="banner-ico">✓</div><div>
        <div class="banner-title">预防保护模式：全程预测与回读合格（未触发硬件联锁锁存）</div>
        <div class="banner-sub">${exitLine}</div>
      </div>`;
    }
  } else if (trip) {
    const ref = trip.refusal;
    bn.className = 'banner bad';
    bn.innerHTML = `<div class="banner-ico">!</div><div>
      <div class="banner-title">安全联锁已触发并锁存</div>
      <div class="banner-sub">阶段 <code>${esc(trip.stage)}</code> · ${esc(trip.reason)}</div>
      <div class="banner-sub">仪器回读：状态 <code>${esc(trip.instrument_status)}</code> · 输出 <code>${trip.output_on ? 'ON' : 'OFF'}</code> · 功率 <code>${fmt(trip.power_dbm, 1)} dBm</code>${ref ? ` · 再试 <code>${fmt(ref.attempted_power_dbm, 0)} dBm</code> 被拒：<code>${esc(ref.error)}</code>` : ''}</div>
    </div>`;
  } else {
    bn.className = 'banner ok';
    bn.innerHTML = `<div class="banner-ico">✓</div><div>
      <div class="banner-title">爬坡全程未触发联锁</div>
      <div class="banner-sub">${r.ramp && r.ramp.n ? `共 ${r.ramp.n} 档；最高源功率 ${fmt(r.ramp.last_p_dbm, 0)} dBm 时前向 ${fmt(r.ramp.last_fwd_dbm, 2)} dBm、反射 ${fmt(r.ramp.last_ref_dbm, 2)} dBm、源端口 VSWR ${fmt(r.ramp.last_vswr, 3)}，都在红线内。` : '未进入功率爬坡。'}</div>
    </div>`;
  }

  /* ---- 判定摘要 ---- */
  const vt = $('#lab-verdict');
  vt.className = 'verdict';
  if (!r.sweep_executed) {
    const sc = r.self_check || {};
    const rd = sc.readings || {};
    const lim0 = (sc.rules && sc.rules[0] && sc.rules[0].limit) != null ? sc.rules[0].limit : '—';
    vt.innerHTML = `<span class="badge bad">自检未通过 · 未扫频</span><span>源端口 VSWR <b>${fmt(rd.vswr_source, 3)}</b>（红线 ${fmt(lim0, 2)}） · 源功率 <b>${fmt(sc.p_source_dbm, 0)} dBm</b></span>`;
  } else if (r.fit) {
    const f = r.fit;
    const bad = (r.judgements || []).filter((j) => !j.ok).map((j) => j.criterion);
    const fidRow = (r.judgements || []).find((j) => String(j.criterion || '').indexOf('读出保真度') === 0);
    vt.innerHTML = `<span class="badge ${(r.metrics_pass ?? r.overall_pass) ? 'ok' : 'bad'}">${(r.metrics_pass ?? r.overall_pass) ? '全部合格' : '不合格：' + esc(bad.join('、'))}</span>` +
      `<span>拟合 fr <b>${ghz(f.fr_hz)} GHz</b> · Qi <b>${Math.round(f.qi).toLocaleString()}</b> · Qc <b>${Math.round(f.qc).toLocaleString()}</b> · 残差 <b>${fmt(f.fit_rms_db, 4)} dB</b>` +
      (fidRow ? ` · 读出保真度 <b>${fmt(fidRow.value, 3)}</b>（红线 ≥ ${esc(String(fidRow.target).replace(/^≥\s*/, ''))}）` : '') + '</span>';
  } else {
    vt.innerHTML = '<span class="badge">—</span>';
  }

  /* ---- 明细卡：判定表 / 联锁 / 诊断 ---- */
  const jw = $('#lab-judge');
  if ((r.judgements || []).length) {
    jw.innerHTML = `<table><thead><tr><th>判据</th><th class="num">实测</th><th>规格</th><th>结果</th></tr></thead><tbody>` +
      r.judgements.map((j) => {
        const val = j.display || (isNum(j.value) ? fmt(j.value, 4) : (j.value == null ? '—' : String(j.value)));
        return `<tr><td>${esc(j.criterion)}</td><td class="num">${esc(val)}</td><td>${esc(j.target)}</td><td>${j.ok ? '<span class="badge ok">合格</span>' : '<span class="badge bad">不合格</span>'}</td></tr>`;
      }).join('') + '</tbody></table>';
  } else {
    jw.innerHTML = '<div class="empty">未进入判定阶段（自检停止，未扫频）。</div>';
  }

  const il = $('#lab-interlock');
  if (r.guarded_mode) {
    const rejectHtml = rejs.length
      ? rejs.map((j) => `<div class="banner-sub"><code>${esc(j.stage)}</code> / <code>${esc(j.phase)}</code> / ${esc(j.power_command || '状态未知')} / <code>${esc(j.reason)}</code>：${esc(j.message)}（未锁存）</div>`).join('')
      : '<div class="hint">无预防拒绝；所有已下发档位预测与回读均合格。</div>';
    il.innerHTML = `<dl class="kv">
      <dt>保护模式</dt><dd>受保护（<code>--guarded</code>）；预防拒绝与硬件锁存分开记录</dd>
      <dt>硬件联锁</dt><dd>${trip ? '已锁存（异常）' : '未触发锁存'}</dd>
      <dt>预防拒绝</dt><dd>${rejectHtml}</dd>
      <dt>退出保护</dt><dd>${exitLine}</dd>
      <dt>软件局限</dt><dd>仅覆盖下发前预测与下发后回读两个时间点；真机须配独立硬件联锁</dd>
    </dl>`;
  } else if (trip) {
    const rules = (trip.violations || []).map((v) => `<code>${esc(v.rule)}</code> 实测 ${fmt(v.value, 4)} &gt; 阈值 ${fmt(v.limit, 4)}`).join('；');
    const ref = trip.refusal;
    il.innerHTML = `<dl class="kv">
      <dt>触发阶段</dt><dd><code>${esc(trip.stage)}</code></dd>
      <dt>违规规则</dt><dd>${rules || '—'}</dd>
      <dt>联锁动作</dt><dd>下发 <code>OUTP:INT:TRIP</code> → 回读：状态 <code>${esc(trip.instrument_status)}</code> · 输出 <code>${trip.output_on ? 'ON' : 'OFF'}</code> · 功率 <code>${fmt(trip.power_dbm, 1)} dBm</code>（最小档）</dd>
      <dt>拒功率验证</dt><dd>${ref ? `尝试设到 <code>${fmt(ref.attempted_power_dbm, 0)} dBm</code> → 被拒 <code>${esc(ref.error)}</code>` : '—'}</dd>
      <dt>当前状态</dt><dd><code>${esc(trip.state)}</code>（锁存，不自动恢复；需操作员显式 <code>OUTP:INT:RESET</code>）</dd>
    </dl>`;
  } else if (r.ramp && r.ramp.n) {
    il.innerHTML = `<div class="hint">未触发联锁。最高档 index ${r.ramp.last_index}（源 ${fmt(r.ramp.last_p_dbm, 0)} dBm）：前向 ${fmt(r.ramp.last_fwd_dbm, 2)} dBm · 反射 ${fmt(r.ramp.last_ref_dbm, 2)} dBm · 源端口 VSWR ${fmt(r.ramp.last_vswr, 3)}</div>`;
  } else {
    il.innerHTML = '<div class="empty">未进入功率爬坡。</div>';
  }
  $('#lab-diag').innerHTML = (r.diagnosis || []).map((m) => `<li>${esc(m)}</li>`).join('') || '<li>（无）</li>';
  $('#lab-detail-hint').textContent = 'run_id ' + (r.run_id || '');
  $('#lab-detail-card').hidden = false;

  /* ---- 图与跳转按钮 ---- */
  const figs = r.figures || {};
  const s21box = $('#lab-fig-s21-box'), rampbox = $('#lab-fig-ramp-box');
  if (figs.s21_fit) { $('#lab-fig-s21').src = figs.s21_fit; s21box.hidden = false; } else { s21box.hidden = true; }
  if (figs.power_ramp) { $('#lab-fig-ramp').src = figs.power_ramp; rampbox.hidden = false; } else { rampbox.hidden = true; }
  $('#lab-open-report').disabled = !r.report_rel;
  $('#lab-open-audit').disabled = !r.audit_rel;
  $('#lab-fig-card').hidden = false;

  /* ---- 定频 vs 跟踪读出距离对照 ---- */
  const cc = $('#lab-compare-card');
  const rc = r.readout_compare;
  if (cc && rc && rc.rows && rc.rows.length) {
    $('#lab-compare-hint').textContent = `固定驱动 ε = ${fmt(rc.drive_mhz, 4)} MHz · χ/2π = ${signed(rc.chi_mhz, 4)} MHz · κ/2π = ${fmt(rc.kappa_mhz, 4)} MHz · n̄ = ${fmt(rc.nbar, 1)}`;
    $('#lab-compare').innerHTML = `<table><thead><tr><th class="num">腔频偏移 (MHz)</th><th class="num">腔频 (MHz)</th><th class="num">定频探测 (MHz)</th><th class="num">定频 |Δα| (√光子数)</th><th class="num">跟踪探测 (MHz)</th><th class="num">跟踪 |Δα| (√光子数)</th></tr></thead><tbody>` +
      rc.rows.map((row) => `<tr><td class="num">${signed(row.offset_mhz, 1)}</td><td class="num">${fmt(row.cavity_mhz, 3)}</td><td class="num">${fmt(row.fixed_probe_mhz, 3)}</td><td class="num">${fmt(row.fixed_separation, 6)}</td><td class="num">${fmt(row.tracked_probe_mhz, 3)}</td><td class="num">${fmt(row.tracked_separation, 6)}</td></tr>`).join('') +
      '</tbody></table>';
    $('#lab-compare-note').textContent = `${rc.note} ±12 MHz 定频距离对称：${rc.symmetry_ok ? '是' : '否'}。`;
    cc.hidden = false;
  } else if (cc) {
    cc.hidden = true;
  }
}

/* ---------------- 审计日志 ---------------- */
function auditLabel(f) {
  const mark = f.ok ? '✓' : '✕';
  const kind = f.kind && f.kind !== '命令行' ? ' · ' + f.kind : '';
  return `${mark} ${f.name} · ${f.n} 条${kind}`;
}
async function loadAuditList(preferRel) {
  const box = $('#au-select');
  const prev = preferRel || box.value || S.audit.rel;
  const data = await api('/api/audit/list');
  S.audit.files = data.files || [];
  if (!S.audit.files.length) {
    box.innerHTML = '<option value="">（还没有审计日志）</option>';
    $('#au-table').innerHTML = '';
    $('#au-badge').className = 'badge';
    $('#au-badge').textContent = '';
    $('#au-meta').innerHTML = '<span class="empty">还没有审计日志，去「闭环测试台」跑一次。</span>';
    renderAuditBanner();
    return;
  }
  box.innerHTML = S.audit.files.map((f) => `<option value="${esc(f.rel)}">${esc(auditLabel(f))}</option>`).join('');
  const pick = S.audit.files.find((f) => f.rel === prev) || S.audit.files.find((f) => f.kind === '命令行') || S.audit.files[0];
  box.value = pick.rel;
  await loadAudit(pick.rel);
}
async function loadAudit(rel) {
  if (!rel) return;
  S.audit.rel = rel;
  const d = await api('/api/audit?path=' + encodeURIComponent(rel));
  const v = d.verify;
  const badge = $('#au-badge');
  badge.className = 'badge ' + (v.ok ? 'ok' : 'bad');
  badge.textContent = v.ok ? '哈希链校验通过' : `断链 @ seq ${v.first_bad_seq} · ${v.reason}`;
  $('#au-meta').innerHTML = `文件 <code>${esc(d.rel)}</code> · ${v.n} 条记录 · 链尾哈希 <code>${esc(String(v.last_hash || '').slice(0, 24))}…</code>`;
  const rows = d.records.map((r) => {
    const bad = (!v.ok && r.seq === v.first_bad_seq);
    const alert = ['interlock_triggered', 'interlock_latched', 'interlock_latch_failed', 'power_change_refused', 'interlock_bypass_detected'].indexOf(r.event) >= 0;
    const cls = bad ? 'row-bad' : (alert ? 'row-alert' : '');
    return `<tr class="${cls}">
      <td class="mono">${esc(r.seq)}</td>
      <td class="mono">${esc(r.ts)}</td>
      <td><span class="ev-name">${esc(r.cn || r.event)}</span><span class="ev-code">${esc(r.event)}</span></td>
      <td>${esc(r.digest || '')}${bad ? ' <span class="badge bad">被改</span>' : ''}</td>
      <td class="mono dim">${esc(r.hash)}…</td>
      <td class="mono dim">${esc(r.prev_hash)}…</td>
    </tr>`;
  }).join('');
  $('#au-table').innerHTML = `<thead><tr><th>seq</th><th>时间 (UTC)</th><th>事件</th><th>摘要</th><th>hash</th><th>prev_hash</th></tr></thead><tbody>${rows}</tbody>`;
  renderAuditBanner();
}
function renderAuditBanner() {
  const el = $('#au-tamper-result');
  const b = S.audit.banner;
  if (!b) { el.className = 'banner hidden'; el.innerHTML = ''; return; }
  el.className = 'banner ' + (b.tampOk ? 'warn' : 'bad');
  el.innerHTML = `<div class="banner-ico">${b.tampOk ? '!' : '✕'}</div><div>
    <div class="banner-title">篡改演示：改一条就断链</div>
    <div class="banner-sub">复制一份日志，对第 <code>${b.seq}</code> 条做了手脚：${esc(b.changed)}。原文件校验：<b>${b.origOk ? '通过 ✓' : '失败 ✕'}</b>；篡改副本校验：<b>${b.tampOk ? '竟然通过' : '失败 ✕'}</b> —— <code>${esc(b.reason || '')}</code>，首个断点 <code>seq=${b.first_bad}</code>。下面表格里高亮的正是被改的那条。</div>
  </div>`;
}
async function doTamper() {
  const rel = $('#au-select').value;
  if (!rel) { toast('没有可用的审计日志，先去跑一次闭环测试'); return; }
  const btn = $('#au-tamper');
  btn.disabled = true;
  try {
    const res = await postJSON('/api/audit/tamper', { path: rel, seq: 10 });
    const tv = res.tampered;
    S.audit.banner = { seq: res.seq, changed: res.changed, origOk: !!res.original.ok, tampOk: !!tv.ok, reason: tv.reason, first_bad: tv.first_bad_seq };
    await loadAuditList(res.tampered_rel);
  } catch (e) {
    toast(e.message);
  } finally {
    btn.disabled = false;
  }
}
function bindAudit() {
  $('#au-select').addEventListener('change', () => {
    S.audit.banner = null;
    loadAudit($('#au-select').value).catch((e) => toast(e.message));
  });
  $('#au-verify').addEventListener('click', () => {
    S.audit.banner = null;
    loadAuditList($('#au-select').value || S.audit.rel).catch((e) => toast(e.message));
  });
  $('#au-tamper').addEventListener('click', doTamper);
}

/* ---------------- 测试报告 ---------------- */
async function loadReportList(preferRel) {
  const box = $('#rp-select');
  const prev = preferRel || box.value || S.report.rel;
  const data = await api('/api/reports');
  const items = data.reports || [];
  if (!items.length) {
    box.innerHTML = '<option value="">（还没有报告）</option>';
    $('#rp-body').innerHTML = '<p class="empty">还没有报告，请先到「闭环测试台」跑一次闭环测试。</p>';
    $('#rp-hint').textContent = '';
    return;
  }
  box.innerHTML = items.map((r) => `<option value="${esc(r.rel)}">${esc(r.kind)} · ${esc(r.name)}</option>`).join('');
  const pick = items.find((r) => r.rel === prev) || items[0];
  box.value = pick.rel;
  await openReport(pick.rel);
}
async function openReport(rel) {
  if (!rel) return;
  S.report.rel = rel;
  $('#rp-body').innerHTML = '<p class="empty">加载中…</p>';
  try {
    const d = await api('/api/report?path=' + encodeURIComponent(rel));
    $('#rp-body').innerHTML = d.html;
    $('#rp-hint').textContent = d.name;
    window.scrollTo({ top: 0 });
  } catch (e) {
    $('#rp-body').innerHTML = '<p class="empty">加载失败：' + esc(e.message) + '</p>';
  }
}
function bindReport() {
  $('#rp-select').addEventListener('change', () => { openReport($('#rp-select').value).catch((e) => toast(e.message)); });
  $('#rp-reload').addEventListener('click', () => { loadReportList($('#rp-select').value || S.report.rel).catch((e) => toast(e.message)); });
}

/* ---------------- 默认值（台架状态 → 各页输入框初值） ---------------- */
function applyDefaults() {
  const d = S.ov.defaults;
  const b = S.bench || {};
  const ro = b.readout || {}, xy = b.xy_demo || {}, qr = b.qubit_readout || {};
  setRange('lk-fr', ro.fr_hz != null ? ro.fr_hz / 1e9 : d.resonator.fr_ghz, 3);
  setRange('lk-roconn', ro.connector_vswr != null ? ro.connector_vswr : 1.0, 2);
  setRange('lk-conn', xy.connector_vswr != null ? xy.connector_vswr : 2.2, 2);
  setRange('lk-cap', xy.adapter_pf != null ? xy.adapter_pf : 0.5, 2);
  setRange('lk-bond', xy.bond_nh != null ? xy.bond_nh : 4.0, 1);
  setRange('qb-rabi', d.qubit.rabi_drive_mhz, 1);
  setRange('qb-ramsey', d.qubit.ramsey_detuning_mhz, 2);
  setRange('qb-t1', d.qubit.t1_us, 0);
  setRange('qb-t2', d.qubit.t2star_us, 2);
  setRange('qb-nbar', qr.nbar_demo != null ? qr.nbar_demo : d.qubit.nbar_demo, 1);
  setRange('qb-g', qr.g_mhz != null ? qr.g_mhz : d.qubit.g_mhz, 0);
  syncLabInputs();
  S.lab.pts = [];
  updateLabSummary();
  renderStages();
  drawRampChart();
}

/* ---------------- 绑定与启动 ---------------- */
function bindGlobal() {
  if (window.chrome?.webview) {
    const folder = document.createElement('button');
    folder.className = 'btn btn-sm';
    folder.textContent = '打开结果文件夹';
    folder.addEventListener('click', () => window.chrome.webview.postMessage('open-results'));
    $('.top-actions').prepend(folder);
  }
  $$('input[type="range"][data-out]').forEach((r) => r.addEventListener('input', () => {
    const out = $('#' + r.dataset.out);
    if (out) out.textContent = Number(r.value).toFixed(Number(r.dataset.digits || 2));
  }));
  $('#lk-run').addEventListener('click', runLink);
  $('#qb-run').addEventListener('click', runQubit);
  $('#ov-refresh').addEventListener('click', () => { loadOverview().catch((e) => toast(e.message)); });
  document.addEventListener('click', (e) => {
    const g = e.target.closest('[data-goto]');
    if (g) { go(g.dataset.goto); return; }
    const a = e.target.closest('[data-open-audit]');
    if (a) { S.pendingAudit = a.dataset.openAudit || null; go('#audit'); return; }
    const r = e.target.closest('[data-open-report]');
    if (r) { S.pendingReport = r.dataset.openReport || null; go('#report'); return; }
  });
  window.addEventListener('hashchange', () => showPage(pageFromHash()));
}

async function init() {
  bindGlobal();
  bindLab();
  bindAudit();
  bindReport();
  S.ov = await api('/api/overview');
  setBench(S.ov);
  $('#seed-val').textContent = S.ov.seed != null ? S.ov.seed : '—';
  $('#ver-val').textContent = S.ov.version || '—';
  applyDefaults();
  await showPage(pageFromHash());
}

document.addEventListener('DOMContentLoaded', () => {
  init().catch((e) => {
    console.error(e);
    toast('初始化失败：' + (e.message || e));
  });
});
