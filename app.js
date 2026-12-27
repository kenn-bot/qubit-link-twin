'use strict';
(() => {
  const $ = selector => document.querySelector(selector);
  const all = selector => [...document.querySelectorAll(selector)];
  const params = new URLSearchParams(location.search);
  let zh = params.has('lang') ? params.get('lang')==='zh' : /^zh/i.test(navigator.language);
  let scene = Object.hasOwn(GALLERY.cases,params.get('case')) ? params.get('case') : 'mixed';
  let axis = scene==='reflection'?'s11':'s21', local = null, reference = null, loadingReference = false, sequence = 0;
  let sample = false, limits = {}, result = null, prediction = null;
  const keys = ['targetMHz','toleranceMHz','maxVswr','maxLossDB','designLossDB','widthMHz','depthDB'];
  const t = (en,cn) => zh ? cn : en;
  const copy = {
    heading:['Readout line diagnostics', '读出链路故障诊断'],
    sub:['One sweep is enough to start. Find possible causes and next checks, all in your browser.', '打开一份扫频文件，查看可能原因和排查顺序。数据只在本机分析。'],
    desktop:['Windows app','桌面版'],
    open:['Open .s2p / CSV','打开 .s2p / CSV'],
    example:['Mixed fault · 501 pts','组合故障 · 501 点'],
    try:['Try a single sweep','试用单文件诊断'],
    samples:['Synthetic files','合成样例下载'],
    faultLink:['Fault · 1001 pts','故障 · 1001 点'],
    refLink:['Reference · 1001 pts','正常参考 · 1001 点'],
    reset:['8 simulations','8 个仿真案例'],
    baseline:['Add reference (optional)','添加参考文件（可选）'],
    sampleRef:['Use sample reference','加入正常样例'],
    removeRef:['Remove reference','移除参考'],
    design:['Design limits','设置设计指标'],
    designHelp:['Optional limits replace the corresponding screening values. Enter frequency and tolerance together. Apply to this file only.', '选填的指标会替代对应初筛值。频率与容差需同时填写，应用后仅对当前文件生效。'],
    target:['Target (MHz)','目标频率（MHz）'],
    tolerance:['Tolerance (± MHz)','允许偏移（± MHz）'],
    maxV:['Max edge VSWR','带边驻波比上限'],
    maxL:['Max edge loss (dB)','带边插损上限（dB）'],
    model:['Plot an ideal S21 curve from design values (optional)','按设计值生成理想 S21 曲线（可选）'],
    modelLabel:['Ideal S21 · design','理想 S21 · 设计值'],
    designLoss:['Nominal loss (dB)','设计插损（dB）'],
    width:['Linewidth (MHz)','设计线宽（MHz）'],
    depth:['Notch depth (dB)','相对凹陷深度（dB）'],
    apply:['Apply limits','应用指标'],
    preset:['Fill 7 GHz example','填入 7 GHz 示例'],
    clearDesign:['Clear limits','清除指标'],
    seeSteps:['View checks and evidence ↓','查看排查依据与步骤 ↓'],
    plan:['What to check and why','排查顺序与依据'],
    report:['Save report ↓','下载诊断报告 ↓'],
    next:['Next check','下一步排查'],
    limits:['How to read these results','如何解读这些结果'],
    support:['Open Touchstone 1.x .s2p (RI, MA or DB, one 9-column row per point) or QLTwin station sweep.csv. Use 21–16,001 increasing frequencies and up to 4 MiB. Compare files of the same type, frequency grid and reference impedance. For CSV, verify the impedance yourself.','可打开双端口 Touchstone 1.x 的 .s2p（RI、MA 或 DB，每点一行九列）或桌面版联合测控的 sweep.csv。频率递增，21 至 16,001 点，最大 4 MiB。两份文件须类型、频率轴和阻抗一致。CSV 的阻抗请自行核实。'],
    scope:['Browser only · No instrument control','浏览器本地分析 · 不连接仪器'],
    guide:['Documentation','使用指南'],
    feedback:['Feedback','反馈'],
    csv:['Export CSV ↓','导出 CSV ↓'],
    normal:['Healthy','正常链路'], reflection:['Mismatch','输入失配'], detuned:['Detuning','谐振偏移'],
    loss:['Extra loss','传输损耗'], mixed:['Mixed fault','组合故障'], weak:['Weak signal','弱信号'],
    bias:['Bias fault','偏置超限'], drift:['Bias drift','偏置漂移'],
    size:['Choose a file up to 4 MiB and 16,001 points.','请使用不超过 4 MiB、16,001 点的文件。'],
    csvHeader:['Use sweep.csv from a QLTwin station run. Summary exports are not raw sweeps.','请选择桌面版联合测控的原始 sweep.csv。网页导出的对比表不含原始复数。'],
    csvRow:['Expected five finite numbers per sweep row.','扫频文件每行须有五个有限数值。'],
    row:['Expected nine finite numbers per row.','每个频点须有九个有限数值。'],
    header:['Expected a two-port S-parameter header such as # MHz S RI R 50.','需要标准双端口 S 参数头，例如 # MHz S RI R 50。'],
    axis:['Frequencies must be positive and strictly increasing.','频率须为正且严格递增。'],
    short:['At least 21 points are needed.','至少需要 21 个频点。'],
    range:['Invalid magnitude or instrument overload.','幅度无效或仪器过载。'],
    empty:['No usable S21 transmission data.','没有可用的 S21 传输数据。'],
    compare:['Check that file types, frequencies and reference impedances match.','请确认文件类型、频率点和参考阻抗一致。'],
    file:['Choose a .s2p file or a QLTwin sweep.csv.','请选择 .s2p 文件或 QLTwin 的 sweep.csv。'],
  };
  const tr = key => t(...copy[key]);
  const finite = Number.isFinite;
  const impedance = d => finite(d.ohm) ? `${d.ohm} Ω` : t('Impedance unknown','阻抗未知');
  const fmt = (x,n=2) => finite(x) ? Number(x).toFixed(n) : '—';
  const sign = (x,n=2) => finite(x) ? (x>0?'+':'') + fmt(x,n) : '—';
  const mhz = x => finite(x) ? String(+x.toPrecision(10)) : '—';
  const getData = key => ({...GALLERY.cases[key],mhz:GALLERY.mhz});
  const data = () => local || getData(scene);
  const ref = () => local ? reference : (scene==='normal' || !data().s21 ? null : getData('normal'));
  const biasSpan = d => d.bias?.length>1 ? (Math.max(...d.bias)-Math.min(...d.bias))*1000 : null;
  const graph = $('#graph');
  const readout = $('#readout');
  let focusIndex = 0, showAt = () => {};
  const esc = value => String(value).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;');

  function localDiagnosis(d,m,b) {
    result=Diagnostics.analyze(d,m,reference,b,limits);
    const s=result.stats;
    m.fr=s.fr;
    if(b) b.fr=s.refFr;
    const a=Assessment.describe(result,limits,zh);
    const hints=a.items.map(i=>[i.title,i.evidence]);
    if (!hints.length) hints.push([t('No threshold crossed','未触发所用阈值'),
      t('This screening result is limited to the available measurements.','仅表示现有测量未触发检查条件，不能据此判定整机合格。')]);
    if(finite(s.fr) && !finite(limits.targetMHz) && !finite(s.refFr) && hints.length<3)
      hints.push([t('Frequency target unknown','尚无目标频率'),a.caveats[0]]);
    const state = a.mode+' · '+a.state;
    summary(a.tone,state,a.title,hints.slice(0,3),a.next);
    if(prediction && finite(s.transmittedPct)) {
      const delta=sign(m.loss-Touchstone.edgeLoss(prediction));
      a.power.push(t(`Edge loss differs from the ideal curve by ${delta} dB. The model uses design inputs only.`,
        `当前文件的带边插损相对理想曲线变化 ${delta} dB。该对照仅用设计参数计算，不依赖参考文件。`));
    }
    $('#power').innerHTML=a.power.map(p=>`<p>${esc(p)}</p>`).join('');
    $('#checks').innerHTML=a.items.length ? a.items.map(i=>{
      const label=i.level==='alert'?t('Over limit','超限'):i.level==='suspect'?t('Check','排查'):t('Uncertain','待核实');
      return `<li data-code="${i.code}"><h3>${esc(i.title)} <small>${label}</small></h3>
        <p>${esc(i.evidence)} ${esc(i.cause||'')}</p><p><strong>${t('Next','建议')}</strong>${esc(i.check)}</p></li>`;
    }).join('') : `<li><h3>${t('Check repeatability','确认可重复性')}</h3><p>${esc(a.next)}</p></li>`;
    const notes=[...a.caveats];
    if(prediction)notes.push(t('The amber S21 curve models one symmetric notch with constant background loss. It does not model ripple or reflections.',
      '橙色 S21 曲线按单个对称凹陷和恒定背景插损计算，未模拟纹波和反射。'));
    if(reference)notes.push(t('Confirm both runs share the same calibration, reference planes and operating conditions.',
      '对照前请确认两次测量的校准、参考面和工作条件一致。'));
    if(!finite(d.ohm)) notes.push(t('Station CSV has no reference impedance. Verify it independently.','台架 CSV 未记录阻抗，需另行确认。'));
    $('#boundaries').innerHTML=notes.map(p=>`<p>${esc(p)}</p>`).join('');
    const applied=[];
    if(finite(limits.targetMHz))applied.push(`${limits.targetMHz} ± ${limits.toleranceMHz} MHz`);
    if(finite(limits.maxVswr))applied.push(`VSWR ≤ ${limits.maxVswr}`);
    if(finite(limits.maxLossDB))applied.push(t('Edge loss','带边插损')+` ≤ ${limits.maxLossDB} dB`);
    if(prediction)applied.push(t(
      `Ideal S21 · ${limits.designLossDB} dB loss, ${limits.widthMHz} MHz width, ${limits.depthDB} dB depth`,
      `理想 S21 · 插损 ${limits.designLossDB} dB，线宽 ${limits.widthMHz} MHz，凹陷 ${limits.depthDB} dB`));
    $('#applied').hidden=!applied.length;
    $('#applied').textContent=applied.length?t('Applied limits · ','当前设计指标 · ')+applied.join('   /   '):'';
    $('#rules').textContent=t(
      'This single-notch screen flags edge VSWR above 1.5 or edge loss above 6 dB unless you supply a limit for that metric. These are example thresholds. With a reference, increases above 0.25 VSWR or 1 dB and shifts over two frequency steps are also flagged. A change alone does not establish a fault. Power estimates use the median edge VSWR and loss as an equivalent background with a matched output. The displayed terms are rounded separately.',
      '按单一谐振凹陷初筛。未指定对应上限时，驻波比超过 1.5 或带边插损超过 6 dB 会提示排查，这些是示例阈值。相对参考的驻波比增量超过 0.25、插损增量超过 1 dB 或凹陷偏移超过两个频率步长也会提示变化。变化不等于故障。假设输出端匹配，以带边驻波比和插损的中位值估算等效背景功率，各项分别四舍五入。');
  }

  function diagnosis(d,m,b) {
    if(local) return localDiagnosis(d,m,b);
    result=null;
    let tone=d.status, title, state, action;
    const evidence=[];
    const add=(label,detail)=>evidence.push([label,detail]);
    const codes = d.codes;
    state = t('Simulation','仿真') + ' · ' + (tone==='clear'?t('Within limits','所检正常'):tone==='blocked'?t('Stopped','采集停止'):tone==='uncertain'?t('Inconclusive','证据不足'):t('Out of range','指标超限'));
    title = tr(scene);
    if (codes.includes('reflection')) {
      title = t('Input mismatch','输入端匹配异常');
      add(t('High background reflection','背景反射偏高'),t(`Edge VSWR is ${fmt(m.vswr)}, above the limit of 1.50.`,`带边驻波比为 ${fmt(m.vswr)}，超过 1.50 的上限。`));
      action = t('Check port 1 calibration, then isolate adapters and cables one at a time.','核对端口 1 的校准，再分段检查转接头与线缆。');
    }
    if (codes.includes('detuning')) {
      title = t('Resonance shifted','谐振中心偏移');
      add(t('Resonance off target','谐振频率偏离目标'),t(`The fitted dip moved ${sign(m.fr-7000)} MHz from 7 GHz. The allowed deviation is ±2 MHz.`,`拟合中心相对 7 GHz 偏移 ${sign(m.fr-7000)} MHz，允许偏差为 ±2 MHz。`));
      action = t('Verify the reference clock, bias and temperature before attributing the shift to the resonator.','先核对参考时钟、偏置与温度，再评估谐振器本身。');
    }
    if (codes.length===2) {
      title = t('Mismatch and detuning','失配与失谐并存');
      action = t('Check the input connection and calibration first. Repeat the sweep to see if the frequency shift persists.','先核对输入连接和校准，再复测频率，判断偏移是否仍然存在。');
    }
    if (codes.includes('loss')) {
      title = t('Transmission loss increased','传输损耗增加');
      add(t('Weaker transmission','传输信号减弱'),t(`Edge loss rose to ${fmt(m.loss)} dB. The expected range is 1–5 dB.`,`带边插损增至 ${fmt(m.loss)} dB，预期范围为 1–5 dB。`));
      action = t('Check the receive path, then compare a known through connection with each cable and attenuator.','核对接收路径，用直通件作参考，逐段复测线缆和衰减器。');
    }
    if (scene==='normal') {
      title = t('No flagged conditions','所检项目未发现异常');
      add(t('Reference response','参考曲线'),t('The dip is near 7 GHz. Edge loss, input match and the six bias samples are within the example limits.','凹陷接近 7 GHz。带边插损、输入匹配与六个偏置读数均在示例范围内。'));
      action = t('Choose Mixed fault and switch between S21 and S11 to see how two faults can coexist.','选择「组合故障」，切换 S21 和 S11，观察两种异常如何同时出现。');
    }
    if (scene==='weak') {
      title = t('Not enough evidence','证据不足');
      add(t('Dip too shallow','谐振凹陷过浅'),t('A weak dip cannot support a reliable resonance estimate. A flat line does not establish a healthy link.','有效凹陷不足以可靠估算谐振频率。曲线平坦也可能是分辨率不足。'));
      action = t('Check the signal path and sweep range. Repeat with more frequency points near the target.','核对传输方向和扫频范围，在目标频率附近加密采样。');
    }
    if (scene==='bias' || scene==='drift') {
      const pre = scene==='bias';
      title = pre ? t('Stopped before the sweep','扫频前停止') : t('Bias changed after the sweep','扫频后偏置变化');
      add(t('DC bias','直流偏置'),pre ?
        t('The first sample is 1.060 V, outside 1.000 ± 0.050 V. No sweep was triggered.','首个读数为 1.060 V，超出 1.000 ± 0.050 V。未触发扫频。') :
        t(`Bias span reached ${fmt(biasSpan(d))} mV, above 10 mV. The trace was withheld.`,`偏置波动达到 ${fmt(biasSpan(d))} mV，超过 10 mV，未使用这次扫频数据。`));
      action = t('Check probe polarity, ground and the bias source. Compare readings at the source and load.','核对表笔极性、参考地和偏置源，分别测量源端和负载端。');
    }
    summary(tone,state,title,evidence,action);
  }
  function summary(tone,state,title,evidence,action) {
    $('#verdict').dataset.tone = tone;
    $('#verdict').textContent = state;
    $('#result-title').textContent = title;
    $('#evidence').innerHTML = evidence.map(([l,s])=>`<p><b>${esc(l)}</b>${esc(s)}</p>`).join('');
    $('#suggestion').textContent = action;
  }

  function metrics(d,m,b) {
    const items=[];
    function metric(label, value, unit, note, flag) {
      items.push(`<article><span>${label}</span><strong class="${flag?'warn':''}">${value} <i>${value==='—'?'':unit}</i></strong><small>${note}</small></article>`);
    }
    const flags = d.codes || result.findings.map(f=>f.code);
    const note=(delta,unit,limit,label)=>{
      if (finite(delta)) return sign(delta)+' '+unit+' '+t('vs reference','相对参考');
      if (finite(limit)) return t('Design limit ','设计上限 ')+mhz(limit)+' '+unit;
      return label;
    };
    const stats=result?.stats;
    metric(local?t('Sampled dip','采样凹陷'):t('Fitted resonance','拟合谐振频率'),mhz(m.fr),'MHz',
      local?note(stats.deltaMHz,'MHz',null,finite(limits.targetMHz)?`${limits.targetMHz} ± ${limits.toleranceMHz} MHz`:
        finite(m.fr)?t('Target unknown','未设置目标'):t('Unresolved','无法可靠定位')):t('Target 7,000 ± 2 MHz','目标 7,000 ± 2 MHz'),flags.includes('detuning'));
    metric(t('Edge VSWR','带边驻波比'),fmt(m.vswr),'',local?note(stats.deltaVswr,'',limits.maxVswr,
      finite(stats.reflectedPct)?t('Screen at 1.50','初筛提示值 1.50'):t('Check data','需复核数据')):t('Limit 1.50','上限 1.50'),flags.includes('reflection'));
    metric(t('Edge loss','带边插损'),fmt(m.loss),'dB',local?note(stats.deltaLossDB,'dB',limits.maxLossDB,
      finite(stats.transmittedPct)?t('Screen at 6 dB','初筛提示值 6 dB'):t('Check data','需复核数据')):t('Reference 3 ± 2 dB','基线 3 ± 2 dB'),flags.includes('loss'));
    if (local) metric(t('Frequency points','采样点数'),d.mhz.length,'',impedance(d),false);
    else if (scene==='bias') metric(t('First DC reading','首个偏置读数'),fmt(d.bias[0],3),'V','1.000 ± 0.050 V',true);
    else metric(t('Bias span','偏置峰峰值'),fmt(biasSpan(d)),'mV',t('Limit 10 mV','上限 10 mV'),scene==='drift');
    $('#metrics').innerHTML=items.join('');
  }

  function draw(initial=false) {
    const d=data(), b=ref(), volt=!d.s21, field=volt?'bias':axis;
    const values=d[field], base=b?.[field], grid=volt?values.map((_,i)=>i+1):d.mhz;
    const w=Math.max(250,graph.clientWidth), h=w>560?281:239;
    const l=volt?51:43, r=w-13, t0=25, bottom=h-34;
    const model=field==='s21'?prediction:null;
    const min=Math.min(...values,...(base||[]),...(model||[])), max=Math.max(...values,...(base||[]),...(model||[]));
    const low=volt?0.94:Math.min(-10,Math.floor((min-.01)/5)*5);
    const high=volt?1.08:Math.max(0,Math.ceil(max/5)*5);
    const start=grid[0]-(volt?.5:0), span=grid.at(-1)-start+(volt?.5:0);
    const x=v=>l+(v-start)/span*(r-l), y=v=>t0+(high-v)/(high-low)*(bottom-t0);
    const coords=series=>series.map((v,i)=>x(grid[i]).toFixed(2)+','+y(v).toFixed(2)).join(' ');
    let layers='';
    if(local && axis==='s21' && finite(limits.targetMHz)){
      const a=Math.max(l,x(limits.targetMHz-limits.toleranceMHz));
      const c=Math.min(r,x(limits.targetMHz+limits.toleranceMHz));
      if(c>a) layers+=`<rect x="${a}" y="${t0}" width="${c-a}" height="${bottom-t0}" fill="#e2f4ef"/>`;
    } else if (!local && (volt || axis==='s21')) {
      const [a,c,ww,hh]=volt?[l,y(1.05),r-l,y(.95)-y(1.05)]:[x(6998),t0,x(7002)-x(6998),bottom-t0];
      layers+=`<rect x="${a}" y="${c}" width="${ww}" height="${hh}" fill="#e2f4ef"/>`;
    }
    const divisions=volt?7:5;
    for(let i=0;i<=divisions;i++){
      const v=high-(high-low)*i/divisions;
      layers+=`<path d="M${l} ${y(v)}H${r}" stroke="#e3e9ee"/><text x="${l-8}" y="${y(v)+4}" text-anchor="end">${fmt(v,volt?2:0)}</text>`;
    }
    const count=volt?grid.length:(w>480?5:2)+1;
    for(let i=0;i<count;i++){
      const v=volt?grid[i]:start+i*span/(count-1);
      const anchor=volt?'middle':i===0?'start':i===count-1?'end':'middle';
      layers+=`<path d="M${x(v)} ${t0}V${bottom}" stroke="#e3e9ee"/><text x="${x(v)}" y="${bottom+21}" text-anchor="${anchor}">${+v.toPrecision(7)}</text>`;
    }
    if (base) layers+=`<polyline class="series reference" points="${coords(base)}"/>`;
    if (model) layers+=`<polyline class="series prediction" points="${coords(model)}"/>`;
    layers+=`<polyline class="series" points="${coords(values)}"/>`;
    if (volt) layers+=values.map((v,i)=>`<circle cx="${x(grid[i])}" cy="${y(v)}" r="4" fill="#008978"/>`).join('');
    const desc = volt?t('DC bias · V / sample','直流偏置 · V / 采样序号'):axis==='s21'?t('Transmission · dB / MHz','传输 · dB / MHz'):t('Reflection · dB / MHz','反射 · dB / MHz');
    $('#chart-title').textContent=desc;
    $('#traces').hidden=volt;
    all('[data-trace]').forEach(el=>el.setAttribute('aria-pressed',String(el.dataset.trace===axis)));
    $('#sample-label').textContent=local?(sample?t('Synthetic fault','合成故障'):t('Current sweep','当前测量')):tr(scene);
    $('#ref-label').hidden=!b;
    $('#model-label').hidden=!model;
    $('#ref-label').textContent=local ? reference?.name||'' : t('Healthy reference','正常参考');
    graph.setAttribute('aria-label',desc+' · '+t('Use arrow keys to inspect samples','用左右方向键查看采样值'));
    graph.innerHTML=`<svg viewBox="0 0 ${w} ${h}" aria-hidden="true">${layers}
      <g id="cursor"><line y1="${t0}" y2="${bottom}" stroke="#2d6a68" stroke-dasharray="3 3"/>
      <circle r="5" stroke="white" stroke-width="2" fill="#008978"/></g>
      <text id="hover-label" class="label" y="14"></text></svg>`;
    showAt=i=>{
      i=Math.max(0,Math.min(i,grid.length-1));
      focusIndex=i;
      const xx=x(grid[i]);
      $('#cursor').setAttribute('transform',`translate(${xx},0)`);
      $('#cursor circle').setAttribute('cy',y(values[i]));
      $('#hover-label').setAttribute('x',Math.max(l+31,Math.min(r-45,xx)));
      $('#hover-label').setAttribute('text-anchor','middle');
      $('#hover-label').textContent=volt ? fmt(values[i],4)+' V' : mhz(grid[i])+' MHz';
      readout.textContent=volt?`#${i+1}  ·  ${fmt(values[i],5)} V`:
        `${field.toUpperCase()}  ${fmt(values[i])} dB` + (base ? `   /   Δ ${sign(values[i]-base[i])} dB` : '') +
        (model ? t(' / vs design ',' / 相对设计 ')+sign(values[i]-model[i])+' dB':'');
    };
    showAt(initial?(volt?grid.length-1:values.indexOf(axis==='s21'?minOf(values):Math.max(...values))):focusIndex);
    graph.onpointermove=e=>{
      const rect=graph.getBoundingClientRect();
      const f=start+span*((e.clientX-rect.left)*w/rect.width-l)/(r-l);
      let a=0,c=grid.length-1;
      while(a<c){const q=(a+c)>>>1;if(grid[q]<f)a=q+1;else c=q;}
      showAt(a>0 && f-grid[a-1]<grid[a]-f ? a-1 : a);
    };
  }

  const minOf = a => Math.min(...a);
  function render() {
    // Only a public scenario identifier and language can appear in a shared URL.
    if (location.protocol === 'https:' || location.protocol === 'http:') {
      history.replaceState(null,'',`?lang=${zh?'zh':'en'}&case=${local?'diagnose':scene}`);
    }
    const d=data(), b=ref(), m=Touchstone.metrics(d), bm=b?Touchstone.metrics(b):null;
    prediction=local?Diagnostics.predict(local,limits):null;
    document.documentElement.lang=zh?'zh-CN':'en';
    document.title=t('QLTwin Lab · Qubit readout diagnostics and local S2P viewer','QLTwin · 读出链路诊断与 S 参数对比');
    $('#language').textContent=t('中文','EN');
    all('[data-i]').forEach(el=>el.textContent=tr(el.dataset.i));
    $('#docs').href='https://github.com/kenn-bot/qubit-link-twin/blob/main/'+(zh?'README.md':'README.en.md');
    $('#cases').hidden=!!local;
    $('#local').hidden=!local;
    $('#filename').textContent=local?.name||'';
    $('#kind').textContent=sample?t('Synthetic sample','合成样例'):t('Local file','本地文件');
    $('#try').textContent=sample?t('Download fault file','下载故障文件'):tr('try');
    $('#sample-ref').hidden=!sample||!!reference;
    $('#remove-ref').hidden=!reference;
    $('#baseline').hidden=!!reference;
    $('#see-steps').hidden=$('#analysis').hidden=$('#rules').hidden=!local;
    $('.lab').classList.toggle('file-mode',!!local);
    $('#cases').replaceChildren(...Object.keys(GALLERY.cases).map(key=>{
      const btn=document.createElement('button');
      btn.textContent=tr(key);
      btn.dataset.case=key;
      btn.setAttribute('aria-pressed',String(scene===key));
      btn.onclick=()=>{ scene=key; axis=key==='reflection'?'s11':'s21'; reset(); $('#cases button[aria-pressed=true]').focus({preventScroll:true}); };
      return btn;
    }));
    $('#explanation').textContent=local?
      t('File results use the sampled S21 minimum only if a single interior dip is resolved. This is a screening estimate, not a fit. VSWR and insertion loss use medians over the outer 10% on both ends. Check reference planes and calibration before drawing conclusions.',
        '仅在发现单一、足够清晰的内部凹陷时显示 S21 的最低采样点。它用于初筛，未做拟合。驻波比和插损取频带两端各 10% 的中位数。请先核对校准与参考面。'):
      t('The gallery uses synthetic QLTwin runs. The solid line is the selected case. The dashed line shows the healthy response. Shading shows the example frequency or voltage tolerance. The fitted resonance comes from complex S21. The bias readings are discrete samples, not continuous monitoring.',
        '演练使用 QLTwin 生成的合成数据。实线代表当前场景，虚线是正常曲线，阴影表示示例频率或电压容差。谐振中心由复数 S21 拟合，偏置采用分时采样，无法排除采样间的瞬态。');
    diagnosis(d,m,bm);
    metrics(d,m,bm);
    draw(true);
  }

  function clearError(){ $('#error').hidden=true; $('#error').textContent=''; }
  function designPanel(open) {
    $('#design').hidden=!open;
    $('#design-toggle').setAttribute('aria-expanded',String(open));
    $('#design-error').hidden=true;
    $('#model-on').checked=finite(limits.designLossDB);
    $('#model-fields').hidden=!$('#model-on').checked;
    keys.forEach(k=>$('#'+k).value=limits[k]??'');
  }
  function applyDesign(next) {
    limits=next;
    designPanel(false);
    clearError();
    render();
  }
  $('#design-toggle').onclick=()=>designPanel($('#design').hidden);
  $('#model-on').onchange=()=>$('#model-fields').hidden=!$('#model-on').checked;
  $('#clear-design').onclick=()=>applyDesign({});
  $('#preset').onclick=()=>{
    keys.forEach((k,i)=>$('#'+k).value=[7000,2,1.5,5,3,2.8,16.48][i]);
    $('#model-on').checked=true;
    $('#model-fields').hidden=false;
    $('#design-error').hidden=true;
  };
  $('#apply-design').onclick=()=>{
    const next={};
    const fail=msg=>{
      $('#design-error').textContent=msg;
      $('#design-error').hidden=false;
    };
    for (const key of ($('#model-on').checked ? keys : keys.slice(0,4))) {
      const input=$('#'+key);
      if (!input.validity.valid)
        return fail(t('Check your values. VSWR must be at least 1. Model loss and depth must be within 0–300 dB.','请核对数值，驻波比须至少为 1，模型插损与凹陷深度须在 0–300 dB 内。'));
      if (input.value!=='') next[key]=input.valueAsNumber;
    }
    if(!Object.keys(next).length)return fail(t('Enter a limit or choose Clear limits.','请填写指标，或点击「清除指标」。'));
    if('targetMHz' in next || 'toleranceMHz' in next){
      if(!(next.targetMHz>0 && next.toleranceMHz>0 && next.toleranceMHz<next.targetMHz))
        return fail(t('Enter both target and tolerance. Use positive MHz values with tolerance smaller than target.',
          '请同时填写目标频率和允许偏移。两者须为正数，允许偏移应小于目标频率。'));
    }
    if ($('#model-on').checked && !Diagnostics.predict(local,next))
      return fail(t('For a model, enter an in-band target, tolerance, nominal loss, positive width and depth.',
        '生成设计曲线需要带内目标频率、容差、设计插损，以及大于零的线宽和深度。'));
    if (next.widthMHz && next.widthMHz<2*result.stats.stepMHz)
      return fail(t('The design linewidth spans fewer than two frequency steps. Use a finer sweep.','设计线宽不足两个频率步长，请改用更密集的扫频数据。'));
    if (next.widthMHz) axis='s21';
    applyDesign(next);
  };
  function showSweep(d,isSample=false) {
    sequence++;
    sample=isSample;
    local=d;
    reference=null;
    limits={};
    designPanel(false);
    $('#applied').hidden=true;
    axis=d?'s21':scene==='reflection'?'s11':'s21';
    clearError();
    render();
  }
  function reset(){ showSweep(null); }
  function demo(){ showSweep(Touchstone.parse(SAMPLES.fault,'01-fault-synthetic.s2p'),true); }
  $('#try').onclick=()=>sample?$('#fault-link').click():demo();
  $('#sample-ref').onclick=()=>{
    if(!sample) return;
    sequence++;
    reference=Touchstone.parse(SAMPLES.reference,'02-reference-synthetic.s2p');
    clearError(); render();
  };
  $('#remove-ref').onclick=()=>{sequence++;reference=null;clearError();render();};
  $('#see-steps').onclick=()=>$('#analysis').scrollIntoView({block:'start'});
  function pick(asRef){ loadingReference=asRef; $('#file').value=''; $('#file').click(); }
  async function load(f,asRef) {
    const id=++sequence;
    try {
      if (!f || !/\.(?:s2p|csv)$/i.test(f.name)) throw new Error('file');
      if (f.size>4194304) throw new Error('size');
      const d=Touchstone.parse(await f.text(),f.name);
      if (id!==sequence) return;
      if (asRef) {
        if (!local || !Touchstone.comparable(local,d)) throw new Error('compare');
        reference=d;
      } else return showSweep(d);
      axis='s21'; clearError(); render();
    }catch(e){
      if (id!==sequence) return;
      $('#error').textContent=(e.line?t('Line ','第 ')+e.line+t(' · ',' 行 · '):'')+tr(Object.hasOwn(copy,e.message)?e.message:'file')+t(' Previous view retained.',' 保留上一次视图。');
      $('#error').hidden=false;
    }
  }
  $('#choose').onclick=()=>pick(false);
  $('#baseline').onclick=()=>pick(true);
  $('#reset').onclick=reset;
  $('#file').onchange=e=>{ if(e.target.files.length)load(e.target.files[0],loadingReference); };
  document.addEventListener('dragover',e=>{ e.preventDefault(); document.body.classList.add('dragging'); });
  document.addEventListener('dragleave',e=>{ if(!e.relatedTarget)document.body.classList.remove('dragging'); });
  document.addEventListener('drop',e=>{e.preventDefault(); document.body.classList.remove('dragging'); load(e.dataTransfer.files[0],false);});
  $('#language').onclick=()=>{zh=!zh;clearError();render();};
  all('[data-trace]').forEach(el=>el.onclick=()=>{axis=el.dataset.trace;draw(true);});
  graph.onkeydown=e=>{
    if(e.key==='ArrowLeft'||e.key==='ArrowRight'){
      e.preventDefault(); showAt(focusIndex+(e.key==='ArrowLeft'?-1:1));
    }
  };
  $('#csv').onclick=()=>{
    const d=data(), b=ref();
    const src=local?(sample?'synthetic-example':'file'):'synthetic-'+scene;
    const lines = d.s21?[`source,freq_MHz,S11_dB,S21_dB${b?',reference_S11_dB,reference_S21_dB':''}${prediction?',design_S21_dB':''}`,...d.mhz.map((v,i)=>
      [src,v,d.s11[i],d.s21[i],...(b?[b.s11[i],b.s21[i]]:[]),...(prediction?[prediction[i]]:[])].join(','))]:
      ['source,sample,bias_V',...d.bias.map((v,i)=>[src,i+1,v].join(','))];
    download('QLTwin-'+src+'.csv','text/csv',lines.join('\n')+'\n');
  };
  function download(name,type,content){
    const a=document.createElement('a');
    a.href=URL.createObjectURL(new Blob([content],{type}));
    a.download=name;
    a.click();
    setTimeout(()=>URL.revokeObjectURL(a.href),5000);
  }
  $('#report').onclick=()=>{
    if(!local || !result) return;
    const time=new Date();
    const text=selector=>esc($(selector).textContent);
    const source=[local.name,reference?.name].filter(Boolean).map(esc).join(' · '+t('Reference','参考')+' ');
    const range=`${mhz(local.mhz[0])} – ${mhz(local.mhz.at(-1))} MHz · ${local.mhz.length} ${t('points','点')} · ${impedance(local)}`;
    // Only generated numeric curves and axis labels go into the file. The
    // report is a static snapshot with no scripts, storage or remote resources.
    const prior=axis, index=focusIndex;
    const plots=['s21','s11'].map(key=>{
      axis=key;
      draw();
      const svg=graph.querySelector('svg').cloneNode(true);
      svg.querySelector('#cursor').remove();
      svg.querySelector('#hover-label').remove();
      return `<figure><figcaption>${text('#chart-title')}</figcaption>${svg.outerHTML}</figure>`;
    });
    axis=prior; draw(); showAt(index);
    const report=`<!doctype html><html lang="${zh?'zh-CN':'en'}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none';style-src 'unsafe-inline';base-uri 'none';form-action 'none'">
<title>QLTwin · ${text('h1')}</title><style>
body{margin:auto;max-width:900px;padding:4%;font:15px/1.6 system-ui,sans-serif;color:#142b42;overflow-wrap:anywhere}
header{border-bottom:2px solid #0a8274;padding-bottom:1em}h1,h2,h3,p,figure{margin:.5em 0}
small,strong,figcaption{color:#026457}h1{font-size:26px}h2{font-size:20px}h3{font-size:16px}
section{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:1em;padding:1em 0;border-bottom:1px solid #d7e2ed}
article>*{display:block}strong{margin-right:.5em}article strong{font-size:1.35em}i{font-style:normal}
article small,footer{font-size:13px;color:#475d73}.warn{color:#98300b}
ol{padding-left:22px}figure,li{break-inside:avoid}li{margin:1em 0}
svg{display:block;width:100%;max-height:330px}svg text{font:12px monospace;fill:#354c62}
polyline{fill:none;stroke:#008978;stroke-width:2.5}.reference{stroke:#8192ac;stroke-dasharray:5 4}.prediction{stroke:#b36a1a;stroke-dasharray:8 4}
</style></head><body><header>QLTwin Lab · R4 · ${time.toISOString()}<h1>${text('h1')}</h1>
${text('#kind')} · ${source}<br>${range}<br>${text('#applied')}</header>
<h2>${text('#result-title')}</h2><b>${text('#verdict')}</b>
<section>${$('#metrics').innerHTML}</section>
<h2>${text('.section-title h2')}</h2>${$('#power').innerHTML}
<ol>${$('#checks').innerHTML}</ol>${$('#boundaries').innerHTML}
<p>${reference?t('Solid line · current sweep. Grey dashes · reference. ','实线为当前曲线，灰色虚线为参考曲线。'):''}${prediction?t('Amber dashes · ideal design.','橙色虚线为理想设计曲线。'):''}</p>
${plots.join('')}<footer><p>${text('#explanation')}</p><p>${text('#rules')}</p></footer></body></html>`;
    download('QLTwin-report-'+time.toISOString().slice(0,10)+'.html','text/html;charset=utf-8',report);
  };
  window.addEventListener('resize',()=>draw());
  for(const key of ['fault','reference']){
    $('#'+key+'-link').href=URL.createObjectURL(new Blob([SAMPLES[key]],{type:'text/plain'}));
  }
  if (Object.hasOwn(GALLERY.cases,params.get('case'))) render();
  else demo();
})();
