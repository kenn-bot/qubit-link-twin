/* The instrument controls use a separate profile. Simulation controls never arm hardware. */
'use strict';
const station = (() => {
  const labels = {
    start_mhz: '起点 / MHz', stop_mhz: '终点 / MHz', points: '采样点数', target_mhz: '目标 / MHz',
    detune_mhz: '允许偏移 / MHz', min_dip_db: '最小陷波 / dB', vswr_max: '带边驻波比上限',
    loss_db: '插损基线 / dB', loss_tol_db: '插损容差 / dB', bias_v: '偏置目标 / V',
    tolerance_mv: '偏置容差 / mV', drift_mv: '波动上限 / mV',
  };
  const title = { demo: '开始演练', snapshot: '读取两台仪器的缓存', single: '确认并采集一次' };
  const phase = { before: '扫频前', after: '扫频后', cache: '仪器缓存' };
  let info, ready, busy = false, mode = 'demo', ticket = '', expiry;
  const panel = $('#st-result');
  const val = (id) => $(id).value.trim();
  const button = $('#st-run');

  function notice(s, error = false) {
    $('#st-state').textContent = s;
    $('#st-state').classList.toggle('st-error', error);
  }
  function lock(on) {
    busy = on;
    $('#st-fields').disabled = on;
    $$('#st-modes button').forEach(el => el.disabled = on || (!info.desktop && el.dataset.mode !== 'demo'));
    button.disabled = on || (mode !== 'demo' && (!ticket || !$('#st-ack').checked));
    $('#st-replay').disabled = on || !$('#st-history').value;
    $('#st-history').disabled = on || !$('#st-history').value;
    if (on) notice('正在核对参数…');
    window.chrome?.webview?.postMessage(on ? 'station-busy' : 'station-idle');
  }
  function invalidate() {
    clearTimeout(expiry);
    ticket = '';
    $('#st-ids').hidden = $('#st-accept').hidden = true;
    $('#st-ids').textContent = '';
    $('#st-ack').checked = false;
    button.disabled = busy || mode !== 'demo';
  }
  function fill(p) {
    $('#st-inputs').innerHTML = Object.entries(labels).map(([key, name]) =>
      `<label>${name}<input type="number" step="${key === 'points' ? '1' : 'any'}" data-key="${key}" value="${esc(p[key])}"></label>`
    ).join('');
  }
  function profile() {
    const p = {};
    for (const el of $$('#st-inputs input')) {
      if (!Number.isFinite(el.valueAsNumber)) {
        $('#st-params').open = true;
        throw new Error('请填写有效数值 · ' + labels[el.dataset.key]);
      }
      p[el.dataset.key] = el.valueAsNumber;
    }
    return p;
  }
  function config() {
    const limit = mode === 'single' ? $('#st-limit').valueAsNumber : null;
    if (mode === 'single' && !Number.isFinite(limit)) throw new Error('请填写现场批准的源功率上限。');
    return {profile: profile(), hosts: {vna: val('#st-vna'), dmm: val('#st-dmm')}, power_limit_dbm: limit};
  }
  function intro() {
    panel.removeAttribute('data-replay');
    const cached = mode === 'snapshot', demo = mode === 'demo';
    const steps = cached ? [
      ['核对身份', '核验两台设备的型号和序列号。'],
      ['读取缓存', '只读已有电压和冻结的 S11、S21，不发出触发命令。'],
      ['检查一致性', '重复读取曲线，拒绝变化中或缺少采样点的数据。'],
      ['对照阈值', '缓存时间无法核实，结果仅供排查。'],
    ] : [
      ['偏置预检', '万用表先读 3 次。任一读数超限或波动过大就停止。'],
      ['单次扫频', '核对分析仪设置，只触发一次。未收到完成确认就停止。'],
      ['偏置复测', '扫频后再读 3 次，检查前后变化。'],
      ['曲线诊断', '结合 S11 和 S21 分析反射、传输损耗及谐振频率。'],
    ];
    panel.innerHTML = `<div class="card st-intro"><div class="card-head"><h3>${cached ? '缓存检查' : '联合测量流程'}</h3>
      <span class="hint">${demo ? '不连接仪器' : '实验性适配 · 尚未真机验证'}</span></div>
      <ol>${steps.map(([a,b], i) => `<li><span>0${i+1}</span><div><b>${a}</b><p>${b}</p></div></li>`).join('')}</ol></div>
      <div class="card st-note"><h3>${demo ? '试一试' : '现场确认'}</h3><p>${demo ?
      '先运行正常链路，再选择「失配和失谐并存」。看频带两端反射如何变化，以及谐振凹陷向哪边移动。演练使用合成数据，与其他仿真页的旋钮相互独立。' :
      cached ? '两台设备的缓存可能来自不同时间。当前仪器设置不能证明缓存生成时的设置。' :
      '必须由现场人员核对接线、校准、获准功率和独立硬件保护。采集会覆盖万用表读数并查询错误队列。程序不修改射频开关，不会在结束时关断，也不提供连续监护。'}</p></div>`;
  }
  function select(modeName) {
    if (busy) return;
    const cross = (mode === 'demo') !== (modeName === 'demo');
    mode = modeName;
    const demo = mode === 'demo', single = mode === 'single';
    invalidate();
    if (cross) {
      fill(demo ? info.profile : (info.saved?.profile || info.profile));
      $('#st-limit').value = info.saved?.power_limit_dbm ?? '';
    }
    $$('#st-modes button').forEach(el => el.setAttribute('aria-pressed', String(el.dataset.mode === mode)));
    $$('.st-live').forEach(el => el.hidden = demo);
    $('#st-case-field').hidden = !demo;
    $('#st-limit-field').hidden = !single;
    $('#st-manual').open = !demo;
    $('#st-setup-help').textContent = single
      ? '仅显示通道 1。BUS 触发，范围 ACT，开启连续等待，关闭平均、功率斜率和频偏，端口功率耦合。万用表立即触发，触发与采样计数均为 1。'
      : '将通道 1 置于 Hold，万用表缓存保留 1 个读数。';
    $('#st-ack-text').textContent = single
      ? '仪器身份、接线和功率限制已核对，现场有独立硬件保护。我确认万用表读数将被覆盖，仪器可能发射射频。'
      : '已核对两台仪器和读数来源，同意读取缓存。';
    $('#st-tag').textContent = demo ? '合成数据' : single ? '真机 · 单次' : '真机 · 缓存';
    $('#st-tag').classList.toggle('st-real', !demo);
    $('#st-mode-tip').textContent = !info.desktop ? '浏览器仅支持演练，仪器连接请用桌面版'
      : demo ? '演练不访问网络' : '实验性适配 · 还未通过实物验证';
    button.textContent = title[mode];
    notice(demo ? '' : '确认参数后核验身份。核验只查询 *IDN?。');
    intro();
  }
  function history(items) {
    const list = $('#st-history');
    list.replaceChildren();
    if (!items.length) list.add(new Option('还没有采集记录', ''));
    for (const r of items) {
      const label = new Date(r.time).toLocaleString('zh-CN', {hour12: false});
      list.add(new Option(`${label} · ${r.source} · ${r.title} · ${r.status}`, r.id));
    }
  }
  async function run(action) {
    if (busy) return;
    const savedTicket = ticket, ack = $('#st-ack').checked;
    invalidate();
    lock(true);
    try {
      let body;
      if (action === 'replay') body = {id: $('#st-history').value};
      else if (action === 'demo') body = {profile: profile(), case: $('#st-case').value};
      else {
        body = config();
        if (action === 'identify') body.mode = mode;
        else if (action !== 'save') Object.assign(body, {ticket:savedTicket, acknowledged:ack});
      }
      if (action !== 'save') intro();
      const begin = await postJSON('/api/station/' + action, body);
      if (action === 'save') {
        info.saved = body;
        notice('台架配置已保存。下次启动仍默认进入演练。');
        return;
      }
      let j;
      for (let i=0; i<620; i++) {
        j = await api('/api/jobs/' + encodeURIComponent(begin.job_id));
        if (j.state === 'error') throw new Error(j.error || '操作未完成');
        if (j.state === 'done') break;
        notice(j.message + ' · ' + fmt(j.elapsed,1) + ' s');
        await sleep(200);
      }
      if (j?.state !== 'done') throw new Error('未收到结束状态，请核对仪器现场状态。');
      const r = j.result;
      if (action === 'identify') {
        ticket = r.ticket;
        $('#st-ids').innerHTML = Object.values(r.devices).map(d =>
          `<div><b>${esc(d.model)}</b> · ${esc(d.serial)} · ${esc(d.firmware)}</div>`).join('');
        $('#st-ids').hidden = $('#st-accept').hidden = false;
        expiry = setTimeout(() => { invalidate(); notice('核验已过期，请重新核验。', true); }, 120000);
        notice('请核对序列号，2 分钟内可操作一次。');
        return;
      }
      render(r);
      notice(r.replay ? '校验和回放已完成，未访问设备。' : '本次记录已保存。');
      if (!r.replay) {
        try { history((await api('/api/station')).history); }
        catch (e) { notice('已保存，刷新记录列表失败。', true); }
      }
    } catch (e) {
      notice(e.message, true);
    } finally { lock(false); }
  }

  function chart(data) {
    const box = $('#st-chart');
    const {mhz, s11, s21} = data;
    const w=720, h=244, l=48, t=14, right=695, bottom=208;
    const lo = Math.floor(Math.min(...s11,...s21,-10)/10)*10;
    const hi = Math.ceil(Math.max(0,...s11,...s21)/10)*10;
    const x = i => l + (right-l) * (mhz[i]-mhz[0])/(mhz.at(-1)-mhz[0]);
    const y = value => t + (hi-value)/(hi-lo)*(bottom-t);
    const points = a => a.map((v,i) => `${x(i).toFixed(2)},${y(v).toFixed(2)}`).join(' ');
    const ticks = [];
    for (let k=0; k<=4; k++) {
      const i=Math.round((mhz.length-1)*k/4), v=hi-(hi-lo)*k/4;
      ticks.push(`<path d="M${l} ${y(v)}H${right} M${x(i)} ${t}V${bottom}"/>
        <text x="${l-8}" y="${y(v)+4}" text-anchor="end">${v}</text>
        <text x="${x(i)}" y="231" text-anchor="${k===4?'end':k===0?'start':'middle'}">${Number(mhz[i].toFixed(6))}</text>`);
    }
    box.innerHTML = `<svg viewBox="0 0 ${w} ${h}" role="img" aria-label="反射和传输幅度，横轴频率 MHz，纵轴 dB">
      <g class="st-ticks">${ticks.join('')}</g><polyline points="${points(s11)}" stroke="#3972dd"/>
      <polyline points="${points(s21)}" stroke="#00877b"/><g id="st-cursor"><line y1="${t}" y2="${bottom}" stroke="#667085" stroke-dasharray="4 3"/>
      <circle r="4" fill="#3972dd"/><circle r="4" fill="#00877b"/></g></svg>`;
    const svg = $('svg', box), cursor = $('#st-cursor');
    function show(i) {
      cursor.setAttribute('transform', `translate(${x(i)} 0)`);
      $('circle', cursor).setAttribute('cy', y(s11[i]));
      $('circle:last-child', cursor).setAttribute('cy', y(s21[i]));
      $('#st-readout').innerHTML = `<b>${fmt(mhz[i],6)} MHz</b><span>S11　${fmt(s11[i])} dB</span><span>S21　${fmt(s21[i])} dB</span>`;
    }
    svg.onpointermove = ev => {
      const rect = svg.getBoundingClientRect();
      const u = ((ev.clientX-rect.left)*w/rect.width-l)/(right-l);
      show(Math.round(Math.max(0,Math.min(1,u))*(mhz.length-1)));
    };
    show(s21.indexOf(Math.min(...s21)));
  }

  function render(r) {
    const m = r.metrics, p = r.profile;
    const source = (r.replay ? '离线回放 · ' : '') + r.mode_label + (r.case ? ' · ' + info.cases[r.case] : '');
    const findings = r.findings.map(f =>
      `<div class="st-finding" data-finding="${esc(f.code)}" data-level="${esc(f.level)}"><b>${esc(f.area)}</b>
       <p>${esc(f.evidence)}</p><p>${esc(f.action)}</p></div>`).join('');
    const metrics = [
      ['偏置末值', m.bias_v, 'V', 5, `目标 ${p.bias_v} V ± ${p.tolerance_mv} mV`],
      ['采样峰峰值', m.drift_mv, 'mV', 3, `上限 ${p.drift_mv} mV`],
      ['带边驻波比', m.vswr, '', 3, `上限 ${p.vswr_max}`],
      ['带边插入损耗', m.loss_db, 'dB', 2, `基线 ${p.loss_db} ± ${p.loss_tol_db} dB`],
      ['谐振中心', m.fr_mhz, 'MHz', 4, `目标 ${p.target_mhz} MHz`],
      ['频率偏差', m.offset_mhz, 'MHz', 4, `容差 ±${p.detune_mhz} MHz`],
    ];
    const chips = metrics.filter(a => isNum(a[1])).map(([name, value, unit, digits, hint]) =>
      kpi(name, fmt(value,digits)+' '+unit, hint)).join('');
    panel.dataset.replay = r.replay ? 'yes' : 'no';
    panel.innerHTML = `<div class="card st-outcome" data-status="${esc(r.status)}">
      <div class="card-head"><h3>${esc(r.status_label)}</h3><span>${esc(source)}</span></div>
      <p>${esc(new Date(r.started_at).toLocaleString())} · 扫频触发${esc(r.trigger_label)}</p>
      ${findings || '<p>采样范围内未发现越限。分时抽样无法排除短时波动。</p>'}
      ${r.mode!=='demo'?'<p>程序不控制射频开关，请在仪器端确认输出状态。</p>':''}</div>
      ${chips ? `<div class="st-metrics">${chips}</div>` : ''}
      ${r.plot ? '<div class="card st-plot"><div class="card-head"><h3>反射与传输</h3><span class="hint">幅度 dB · 频率 MHz</span></div><div id="st-readout"></div><div id="st-chart"></div></div>' : ''}
      <div class="card st-note"><h3>测量记录</h3>
      <p>${r.steps.map(x=>esc(x.label)).join(' → ')}</p>
      ${r.samples.length ? `<details><summary>电压采样 · ${r.samples.length} 个读数</summary>
        <div class="table-wrap"><table><thead><tr><th>阶段</th><th>接收时间 / ms</th><th>电压 / V</th></tr></thead><tbody>
        ${r.samples.map(s=>`<tr><td>${phase[s.phase]}</td><td>${s.elapsed_ms}</td><td>${fmt(s.volts,7)}</td></tr>`).join('')}</tbody></table></div></details>` : ''}
      <p>结果文件夹 → station → <code>${esc(r.run_id)}</code></p>
      <p>报告、原始响应与判定参数保存在本机。记录摘要 <code>${esc(r.audit_hash.slice(0,12))}…</code></p></div>`;
    if (r.plot) chart(r.plot);
  }

  async function init() {
    info = await api('/api/station');
    for (const [key,label] of Object.entries(info.cases)) $('#st-case').add(new Option(label,key));
    fill(info.profile);
    if (info.saved) {
      $('#st-vna').value = info.saved.hosts.vna;
      $('#st-dmm').value = info.saved.hosts.dmm;
    }
    history(info.history);
    $$('#st-modes button').forEach(el => el.onclick = () => select(el.dataset.mode));
    $('#st-fields').oninput = ev => {
      if (ev.target.id === 'st-ack') { button.disabled = !ticket || !ev.target.checked; return; }
      invalidate();
      notice('');
      intro();
    };
    $('#st-reset').onclick = () => { invalidate(); fill(info.profile); intro(); notice('已恢复演练示例值，请重新核对。'); };
    $('#st-identify').onclick = () => run('identify');
    $('#st-save').onclick = () => run('save');
    $('#st-replay').onclick = () => run('replay');
    if (info.desktop && window.chrome?.webview) {
      $('#st-lab').hidden = false;
      $('#st-lab').onclick = () => window.chrome.webview.postMessage('open-lab');
    }
    button.onclick = () => run(mode);
    select('demo');
    lock(false);
    if (info.warning) notice(info.warning, true);
  }
  return {open() {
    if (!ready) ready = init().catch(e => { ready = null; throw e; });
    return ready;
  }};
})();
