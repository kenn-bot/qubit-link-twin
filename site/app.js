'use strict';
(() => {
  const $ = selector => document.querySelector(selector);
  const all = selector => [...document.querySelectorAll(selector)];
  const params = new URLSearchParams(location.search);
  let zh = params.has('lang') ? params.get('lang')==='zh' : /^zh/i.test(navigator.language);
  let scene = Object.hasOwn(GALLERY.cases,params.get('case')) ? params.get('case') : 'mixed';
  let axis = scene==='reflection'?'s11':'s21', local = null, reference = null, loadingReference = false, sequence = 0;
  const t = (en,cn) => zh ? cn : en;
  const copy = {
    heading:['What changed in the readout line?', '读出链路，哪里出了问题？'],
    sub:['Compare simulated faults or inspect your own S-parameters. Files stay in this browser.', '对比故障前后的曲线，或打开自己的测量文件。数据只在本机浏览器处理。'],
    desktop:['Windows app','桌面版'],
    open:['Open .s2p / CSV','打开 .s2p / CSV'],
    example:['Get a sample file','下载示例文件'],
    reset:['Back to simulations','返回仿真'],
    baseline:['Add reference file','添加参考文件'],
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

  function diagnosis(d,m,b) {
    let tone = d.status, title, state, action;
    const evidence = [];
    const add = (label,detail) => evidence.push([label,detail]);
    if (local) {
      tone = 'local';
      state = t('Local file · sampled data','本地文件 · 采样数据');
      title = reference ? t('Two traces compared','参考曲线对比') : t('File response','文件曲线');
      add(t('Frequency range','频率范围'),`${mhz(d.mhz[0])} – ${mhz(d.mhz.at(-1))} MHz · ${d.mhz.length} ${t('points','点')} · ${impedance(d)}`);
      if (reference) {
        const shift = finite(m.fr)&&finite(b.fr) ? sign(m.fr-b.fr,4)+' MHz' : '—';
        add(t('Change from reference','相对参考文件'),t(`Dip shift ${shift}. Insertion loss change ${sign(m.loss-b.loss)} dB.`,`凹陷偏移 ${shift}，带边插损变化 ${sign(m.loss-b.loss)} dB。`));
      }
      if (!finite(m.fr)) add(t('No unique dip','未找到唯一凹陷'),t('The dip is weak, unresolved, near the edge or ambiguous.','凹陷较弱、分辨率不足、靠近带边或存在多个候选。'));
      if (m.invalidReflection) add(t('Check calibration','核对校准'),t('At least one point has |S11| ≥ 1. Check reference planes and active gain.','存在 |S11| ≥ 1 的频点。请核对参考面和有源增益。'));
      action = t('Compare known-good data from the same setup. No bias readings or pass/fail limits are inferred from a file.','请使用同一台架的已知正常数据作参考。文件不包含偏置读数，网页不据此判定合格。');
    } else {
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
    }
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
    const diff=(a,v,u)=>finite(a)&&finite(v)?sign(a-v)+' '+u+' '+t('vs reference','相对参考'):t('No comparison','无对照值');
    const flags = d.codes || [];
    metric(local?t('Sampled dip','采样凹陷'):t('Fitted resonance','拟合谐振频率'),mhz(m.fr),'MHz',
      local?diff(m.fr,b?.fr,'MHz'):t('Target 7,000 ± 2 MHz','目标 7,000 ± 2 MHz'),flags.includes('detuning'));
    metric(t('Edge VSWR','带边驻波比'),fmt(m.vswr),'',local?diff(m.vswr,b?.vswr,''):t('Limit 1.50','上限 1.50'),flags.includes('reflection'));
    metric(t('Insertion loss','带边插损'),fmt(m.loss),'dB',local?diff(m.loss,b?.loss,'dB'):t('Reference 3 ± 2 dB','基线 3 ± 2 dB'),flags.includes('loss'));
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
    const min=Math.min(...values,...(base||[])), max=Math.max(...values,...(base||[]));
    const low=volt?0.94:Math.min(-10,Math.floor((min-.01)/5)*5);
    const high=volt?1.08:Math.max(0,Math.ceil(max/5)*5);
    const start=grid[0]-(volt?.5:0), span=grid.at(-1)-start+(volt?.5:0);
    const x=v=>l+(v-start)/span*(r-l), y=v=>t0+(high-v)/(high-low)*(bottom-t0);
    const coords=series=>series.map((v,i)=>x(grid[i]).toFixed(2)+','+y(v).toFixed(2)).join(' ');
    let layers='';
    if (!local && (volt || axis==='s21')) {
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
    layers+=`<polyline class="series" points="${coords(values)}"/>`;
    if (volt) layers+=values.map((v,i)=>`<circle cx="${x(grid[i])}" cy="${y(v)}" r="4" fill="#008978"/>`).join('');
    const desc = volt?t('DC bias · V / sample','直流偏置 · V / 采样序号'):axis==='s21'?t('Transmission · dB / MHz','传输 · dB / MHz'):t('Reflection · dB / MHz','反射 · dB / MHz');
    $('#chart-title').textContent=desc;
    $('#traces').hidden=volt;
    all('[data-trace]').forEach(el=>el.setAttribute('aria-pressed',String(el.dataset.trace===axis)));
    $('#sample-label').textContent=local?t('Local data','本机文件'):tr(scene);
    $('#ref-label').hidden=!b;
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
        `${field.toUpperCase()}  ${fmt(values[i])} dB` + (base ? `   /   Δ ${sign(values[i]-base[i])} dB` : '');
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
    if (!local && location.protocol !== 'file:') {
      history.replaceState(null,'',`?lang=${zh?'zh':'en'}&case=${scene}`);
    }
    const d=data(), b=ref(), m=Touchstone.metrics(d), bm=b?Touchstone.metrics(b):null;
    document.documentElement.lang=zh?'zh-CN':'en';
    document.title=t('QLTwin Lab · Qubit readout diagnostics and local S2P viewer','QLTwin · 读出链路诊断与 S 参数对比');
    $('#language').textContent=t('中文','EN');
    all('[data-i]').forEach(el=>el.textContent=tr(el.dataset.i));
    $('#docs').href='https://github.com/kenn-bot/qubit-link-twin/blob/main/'+(zh?'README.md':'README.en.md');
    $('#cases').hidden=!!local;
    $('#local').hidden=!local;
    $('#filename').textContent=local?.name||'';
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
  function reset(){ sequence++; clearError(); local=reference=null; render(); }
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
      } else { local=d; reference=null; }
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
    const src=local?'file':'synthetic-'+scene;
    const lines = d.s21?[`source,freq_MHz,S11_dB,S21_dB${b?',reference_S11_dB,reference_S21_dB':''}`,...d.mhz.map((v,i)=>
      [src,v,d.s11[i],d.s21[i],...(b?[b.s11[i],b.s21[i]]:[])].join(','))]:
      ['source,sample,bias_V',...d.bias.map((v,i)=>[src,i+1,v].join(','))];
    const a=document.createElement('a');
    a.href=URL.createObjectURL(new Blob([lines.join('\n')+'\n'],{type:'text/csv'}));
    a.download='QLTwin-'+src+'.csv'; a.click(); setTimeout(()=>URL.revokeObjectURL(a.href),5000);
  };
  window.addEventListener('resize',()=>draw());
  render();
})();
