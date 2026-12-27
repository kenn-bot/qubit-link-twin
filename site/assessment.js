'use strict';
// Translate numerical findings into evidence, possible causes and checks.
// The same account is used on screen and in the standalone report.
const Assessment = (() => {
  function describe({findings,mode,stats:s},limits,zh) {
    const t = (en,cn) => zh ? cn : en;
    const num = x => String(+x.toPrecision(9));
    const fmt = (v,p=2) => v.toFixed(p);
    const signed = v => (v>0?'+':'') + (Math.abs(v)<.01 ? num(v) : fmt(v));
    const modes = {
      quick:t('Single sweep','单文件初筛'), reference:t('Reference comparison','参考对比'),
      design:t('Design check','设计指标检查'), combined:t('Design + reference','设计与参考对比')
    };
    const qualities = {
      invalidReflection:[
        t('Check reflection data','反射数据需复核'),
        t('At least one point has |S11| ≥ 1. Passive VSWR screening is unreliable.','至少一个点的 |S11| ≥ 1，无法可靠使用无源驻波比判据。'),
        t('Check calibration, port direction, impedance and active gain.','核对校准、端口方向、参考阻抗和有源增益。')],
      active:[
        t('Check the passive model','核对无源假设'),
        t('Reflected and transmitted power sum to more than the incident power at some frequencies.','部分频点上反射与传输功率之和超过了入射功率。'),
        t('Verify the reference planes and calibration. If this line includes gain, use an active model.','核对参考面和校准。如果链路含放大器，应改用有源模型。')],
      weak:[
        t('No clear dip','未找到清晰凹陷'),
        t('The dip is too shallow for a frequency estimate. A through line may be flat by design.','凹陷深度不足，无法判断频偏。直通链路本身也可能没有凹陷。'),
        t('Check the S21 direction and whether the sweep covers the expected resonance.','核对 S21 方向，确认扫频覆盖预期谐振区间。')],
      edge:[
        t('Dip at sweep edge','凹陷接近扫频边界'),
        t('The dip overlaps the background region. It may be cut off.','凹陷与带边背景区重叠，曲线可能被截断。'),
        t('Review a wider sweep with a clear baseline on both sides of the dip.','查看更宽范围的扫频数据，确保凹陷两侧均有平坦背景。')],
      multiple:[
        t('Multiple dips','多个候选凹陷'),
        t('Several notches or ripple could move the apparent minimum.','多个谐振模式或纹波都可能改变最低点的位置。'),
        t('Isolate the intended mode before comparing its frequency.','先缩小分析范围，单独识别目标谐振模式再比较频率。')],
      noise:[
        t('Unstable baseline','带边起伏过大'),
        t('Large changes between adjacent samples can obscure a dip.','相邻采样的波动可能掩盖谐振凹陷。'),
        t('Compare repeated traces, then check cable stability and receiver settings.','对照重复测量，核对线缆稳定性和接收设置。')],
      floor:[
        t('Check zero readings','存在零值或极低读数'),
        t('S21 reaches the numerical floor. A dropout can look like a notch.','S21 触及数值下限，掉数可能被误认作陷波。'),
        t('Check the raw export, receiver range and missing samples.','查看原始导出值，核对接收量程和缺失点。')],
      grid:[
        t('Uneven spacing','频点间距不均'),
        t('Frequency steps vary too much for this equal-spacing screen.','频率步长变化过大，等间隔判据不适用。'),
        t('Use a linear sweep and inspect gaps in the exported data.','使用线性扫频，检查导出文件有无缺点。')],
      resolution:[
        t('Insufficient resolution','分辨率不足'),
        t('The sweep cannot resolve the dip or the requested tolerance.','现有采样无法充分分辨凹陷或指定的容差。'),
        t(`Inspect a finer sweep. Current step is ${num(s.stepMHz)} MHz.`,`请查看更密集的扫频数据，当前步长为 ${num(s.stepMHz)} MHz。`)],
      referenceQuality:[
        t('Check the reference','参考数据需复核'),
        t('Some reference metrics are unreliable and have been excluded from comparison.','参考曲线的部分指标不可靠，已跳过相应比较。'),
        t('Check the reference trace quality and ensure both sweeps cover the same mode.','核实参考曲线质量，确认两次扫频覆盖同一个谐振模式。')],
      outOfBand:[
        t('Target outside sweep','目标超出扫频范围'),
        t('No design frequency decision can be made for this target.','当前数据无法判定该目标的频率偏差。'),
        t('Verify the target units and sweep range.','核对目标频率单位与扫频范围。')]
    };

    function explain({code,level,values:v}) {
      let title,evidence,cause,check;
      const direct = v.source==='design', ref = v.source==='reference';
      const basis = direct?t('design limit','设计上限'):t('screening threshold','初筛提示值');
      if (code==='reflection') {
        title=t('Input match · adapters and cables','疑似输入失配 · 检查转接头和线缆');
        evidence=ref ? t(`VSWR increased by ${fmt(v.delta)} to ${fmt(v.value)}.`,`驻波比升至 ${fmt(v.value)}，比参考高 ${fmt(v.delta)}。`)
          :t(`VSWR ${fmt(v.value)} exceeds the ${basis} of ${num(v.limit)}.`,`带边驻波比 ${fmt(v.value)}，高于${basis} ${num(v.limit)}。`);
        cause=t('A reference-plane change, cable or adapter mismatch can raise background reflection.','参考面变化、线缆或转接头阻抗不连续都可能抬高背景反射。');
        check=t('Verify port 1 calibration and the reference plane. Compare with a known matched termination to isolate the input path.','先核对端口 1 校准和参考面。用已知匹配负载的测量结果区分输入链路与被测件。');
      } else if (code==='loss') {
        title=t('Loss · attenuation and receive path','传输衰减 · 核对衰减器和接收链路');
        evidence=ref ? t(`Edge loss ${fmt(v.value)} dB, ${signed(v.delta)} dB vs reference.`,`带边插损 ${fmt(v.value)} dB，相对参考 ${signed(v.delta)} dB。`)
          :t(`Edge loss ${fmt(v.value)} dB exceeds the ${basis} of ${num(v.limit)} dB.`,`插损 ${fmt(v.value)} dB，高于${basis} ${num(v.limit)} dB。`);
        cause=t('Intentional attenuation, cable loss or a changed receive path can reduce S21 across the band.','设计中的衰减器、线缆损耗或接收路径变化都可能导致整体传输减弱。');
        check=t('Check the intended attenuation budget. Compare a calibrated through trace, then isolate cables and attenuators by section.','先核对设计衰减预算，再对照校准后的直通曲线，分段排查线缆和衰减器。');
      } else if (code==='detuning') {
        title=direct?t('Dip outside tolerance','凹陷频率超出容差'):t('Dip shifted · verify operating point','谐振凹陷偏移 · 核对工作条件');
        evidence=direct ? t(`${signed(v.delta)} MHz from ${num(v.baseline)} MHz, tolerance ±${num(v.limit)} MHz.`,`相对目标 ${num(v.baseline)} MHz 偏移 ${signed(v.delta)} MHz，容差 ±${num(v.limit)} MHz。`)
          :t(`${num(v.baseline)} → ${num(v.value)} MHz (${signed(v.delta)} MHz).`,`${num(v.baseline)} → ${num(v.value)} MHz，偏移 ${signed(v.delta)} MHz。`);
        cause=t('Loading, temperature, bias or the frequency reference can shift the measured dip.','负载、温度、偏置或参考时钟变化都可能让凹陷移动。');
        check=t('Confirm the same mode and clock. Compare repeat sweeps under the same temperature and bias before attributing the shift to the resonator.','确认谐振模式和参考时钟一致。对照同温度、同偏置下的重复扫频，判断偏移是否持续。');
      } else {
        [title,evidence,check]=qualities[code];
      }
      return {code,level,title,evidence,cause,check};
    }
    const priority={alert:0,uncertain:1,suspect:2};
    const items=findings.map(explain).sort((a,b)=>priority[a.level]-priority[b.level]);
    const flags=items.filter(i=>i.level!=='uncertain');
    const alerts=items.filter(i=>i.level==='alert');
    const uncertain=items.some(i=>i.level==='uncertain');
    const tone=alerts.length?'alert':uncertain?'uncertain':flags.length?'issue':'clear';
    const state=alerts.length?t('Design limit exceeded','设计指标超限'):uncertain?t('Partial evidence','部分证据不足'):
      flags.length?t('Check suggested','建议排查'):t('No flags','未触发提示');
    let title;
    if(uncertain && !alerts.length) title=items[0].title;
    else if(uncertain) title=t('Design limit exceeded · partial data','已检出超限，部分数据待复核');
    else if(flags.length===3) title=t('Match, loss and frequency shift','匹配、损耗与频移均需核查');
    else if(flags.length===2) title=flags.map(i=>({
      reflection:t('Input match','输入匹配'),loss:t('Transmission loss','传输损耗'),detuning:t('Dip shift','谐振偏移')
    })[i.code]).join(t(' + ','与'))+t('','需核查');
    else if(flags.length===1) title=({reflection:t('Possible mismatch','输入反射偏高'),loss:t('Check transmission','传输损耗需核查'),detuning:t('Check resonance','谐振频率需核查')})[flags[0].code];
    else title=t('No anomaly flagged','所检项目未见明显异常');

    const caveats=[];
    if (Number.isFinite(s.fr) && !Number.isFinite(s.refFr) && !Number.isFinite(limits.targetMHz))
      caveats.push(t(`The dip is at ${num(s.fr)} MHz. Enter a design target and tolerance to check detuning.`,
        `凹陷在 ${num(s.fr)} MHz。要判断是否失谐，请填写目标频率与容差。`));
    caveats.push(t('This screen assumes a passive single-notch line. Bias and temperature are unmeasured. A trace cannot identify a failed part on its own.',
      '按无源单谐振链路初筛。文件不含偏置和温度读数，单次扫频无法确认具体损坏的器件。'));
    const power=[];
    if (Number.isFinite(s.deltaResidualDB)) {
      power.push(t(`Change in edge loss · ${signed(s.deltaLossDB)} dB. Input reflection accounts for ${signed(s.deltaMismatchDB)} dB. Transmission loss after accounting for that reflection changed by ${signed(s.deltaResidualDB)} dB.`,
        `带边插损变化 ${signed(s.deltaLossDB)} dB。其中输入失配损耗变化 ${signed(s.deltaMismatchDB)} dB，扣除输入反射后的传输损耗变化 ${signed(s.deltaResidualDB)} dB。`));
      if (s.deltaLossDB>1 && s.deltaResidualDB>1)
        power.push(t('The input reflection change alone cannot explain the extra loss. Check the rest of the path as well.',
          '仅靠输入反射变化解释不了新增损耗，还要排查后续传输路径。'));
    }
    if(Number.isFinite(s.reflectedPct)) {
      power.push(t(`With a matched output, about ${fmt(s.reflectedPct)}% of incident power is reflected and ${fmt(s.transmittedPct)}% reaches port 2 at the band edges.`,
        `按输出端匹配估算，带边入射功率约有 ${fmt(s.reflectedPct)}% 被反射，${fmt(s.transmittedPct)}% 到达端口 2。`));
    }
    if(Number.isFinite(s.mismatchDB) && !Number.isFinite(s.deltaMismatchDB) && flags.some(i=>i.code==='loss')){
      power.push(t(`Estimated input mismatch loss is ${fmt(s.mismatchDB)} dB. The remaining ${fmt(s.residualDB)} dB includes intentional attenuation. Check the design budget before treating it as excess loss.`,
        `其中输入失配损耗约 ${fmt(s.mismatchDB)} dB，扣除反射后仍有约 ${fmt(s.residualDB)} dB 的传输损耗。这部分包含设计衰减，请先核对预算再判断是否异常。`));
    }
    const next=items[0]?.check||t('Verify the design limits and repeatability before accepting the line.','请核对设计指标与重复测量结果，再做验收判断。');
    return {tone,state,mode:modes[mode],title,items,next,caveats,power};
  }
  return {describe};
})();
if (typeof module !== 'undefined') module.exports=Assessment;
