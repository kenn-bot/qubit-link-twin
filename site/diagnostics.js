'use strict';
// Browser-only screening for a passive, single-notch readout path. Inputs are
// parsed sweeps on the same grid, S11/S21 in dB and frequencies in MHz.
const Diagnostics = (() => {
  const finite = Number.isFinite;
  const above = (a,b) => a-b > 1e-10 * Math.max(1,Math.abs(a),Math.abs(b));
  const median = values => {
    const a = values.slice().sort((x,y)=>x-y);
    return (a[(a.length-1)>>1] + a[a.length>>1])/2;
  };
  const delta = (a,b) => finite(a) && finite(b) ? a-b : null;
  const power = db => 10 ** (db/10);
  const lossDB = fraction => -10*Math.log10(fraction);

  // Treat the displayed median edge VSWR and loss as a single equivalent
  // background. Subtracting these terms before rounding keeps the budget
  // additive even if the shape of the ripple differs between sweeps.
  function partition(m) {
    const r = ((m.vswr-1)/(m.vswr+1))**2;
    const mismatch = lossDB(1-r);
    return {r:100*r,t:100*power(-m.loss),mismatch,residual:m.loss-mismatch};
  }

  function dipQuality(d,m,k) {
    const y = d.s21, n = y.length;
    const diffs = [];
    for (let j=1;j<k;j++) diffs.push(y[j]-y[j-1], y[n-j]-y[n-j-1]);
    const noise = median(diffs.map(Math.abs));
    if (noise>0.5) return 'noise';
    const threshold = Math.max(3,6*noise);
    const z = y.map((v,i)=>i>0 && i<n-1 ? median(y.slice(i-1,i+2)) : v);
    const idx = y.indexOf(Math.min(...y));
    if (-m.loss-y[idx]<threshold) return 'weak';
    if (idx<k || idx>=n-k) return 'edge';

    // Detect a second resolved notch even if it is shallower than half the
    // main notch's depth. Require an intervening recovery to avoid counting
    // neighbouring samples of the same dip as separate resonances.
    for (const direction of [-1,1]) {
      let crest = z[idx];
      for (let i=idx+direction;i>=0 && i<n;i+=direction) {
        crest = Math.max(crest,z[i]);
        if (Math.min(crest,-m.loss)-z[i]>=threshold) return 'multiple';
      }
    }
    // Require support on both sides at half depth, including for a spurious
    // single-point dropout located inside a broader, shallower dip.
    const cutoff = (-m.loss+y[idx])/2;
    if (!finite(m.fr) || y[idx-1]>cutoff || y[idx+1]>cutoff) return 'resolution';
    return null;
  }

  function inspect(d,m) {
    const k = Math.max(2,Math.floor(d.mhz.length/10));
    const gaps = d.mhz.slice(1).map((f,i)=>f-d.mhz[i]);
    const step = median(gaps);
    let issue = null;
    if (!finite(m.vswr) || m.invalidReflection || d.s11.some(x=>x>=0)) issue = 'invalidReflection';
    else if (d.s21.some((x,i)=>above(power(x)+power(d.s11[i]),1))) issue = 'active';
    else if (d.s21.some(x=>x<=-300)) issue = 'floor';
    else if (gaps.some(x=>Math.abs(x-step)>step*0.02)) issue = 'grid';
    else issue = dipQuality(d,m,k);
    // A missing or unresolved dip does not invalidate the band edges.
    const usable = !issue || ['weak','resolution','multiple'].includes(issue);
    return {issue,step,fr:issue ? null : m.fr,edges:usable ? partition(m) : null};
  }

  function analyze(d,m,b=null,bm=null,limits={}) {
    const findings = [];
    const add = (code,level='uncertain',values={}) => findings.push({code,level,values});
    const {maxVswr,maxLossDB,targetMHz,toleranceMHz} = limits;
    const target = finite(targetMHz) && finite(toleranceMHz);
    const design = finite(maxVswr) || finite(maxLossDB) || target;
    const mode = b ? (design ? 'combined' : 'reference') : (design ? 'design' : 'quick');
    // Recheck before comparing sweeps, including callers outside
    // the file picker. Never subtract different grids or impedances.
    const comparable = b && bm && b.ohm===d.ohm && b.mhz.length===d.mhz.length &&
      d.mhz.every((f,i)=>Math.abs(f-b.mhz[i])<=1e-9*f);
    const current = inspect(d,m), ref = comparable ? inspect(b,bm) : null;
    if (current.issue) add(current.issue);
    if (b && (!ref || ref.issue)) add('referenceQuality');
    const p = current.edges, q = ref?.edges;
    const diff = key => p && q ? p[key]-q[key] : null;
    const stats = {
      stepMHz:current.step, fr:current.fr, refFr:ref?.fr ?? null,
      deltaMHz:delta(current.fr,ref?.fr),
      deltaLossDB:p && q ? delta(m.loss,bm.loss) : null,
      deltaVswr:p && q ? delta(m.vswr,bm.vswr) : null,
      reflectedPct:p?.r ?? null, transmittedPct:p?.t ?? null,
      mismatchDB:p?.mismatch ?? null, residualDB:p?.residual ?? null,
      deltaMismatchDB:diff('mismatch'), deltaResidualDB:diff('residual')
    };
    const outside = target && (targetMHz<d.mhz[0] || targetMHz>d.mhz.at(-1));
    const tooFine = target && above(current.step,toleranceMHz);
    if (outside) add('outOfBand');
    else if (tooFine && !current.issue) add('resolution');
    if (!p) return {findings,mode,stats};

    // Only user-supplied limits can produce alerts. All other thresholds
    // indicate a reason to investigate, never a device specification.
    function screen(code,value,limit,change,example,margin) {
      if (finite(limit) && above(value,limit)) {
        add(code,'alert',{value,limit,delta:change,source:'design'});
      } else if (finite(change) && above(change,margin)) {
        add(code,'suspect',{value,limit:value-change+margin,delta:change,source:'reference'});
      } else if (!finite(limit) && above(value,example)) {
        add(code,'suspect',{value,limit:example,delta:change,source:'quick'});
      }
    }
    screen('reflection',m.vswr,maxVswr,stats.deltaVswr,1.5,0.25);
    screen('loss',m.loss,maxLossDB,stats.deltaLossDB,6,1);
    const value = current.fr;
    if (finite(value) && target && !outside && !tooFine && above(Math.abs(value-targetMHz),toleranceMHz)) {
      add('detuning','alert',{value,baseline:targetMHz,delta:value-targetMHz,limit:toleranceMHz,source:'design'});
    } else if (finite(stats.deltaMHz) && above(Math.abs(stats.deltaMHz),2*current.step)) {
      add('detuning','suspect',{value,baseline:stats.refFr,delta:stats.deltaMHz,limit:2*current.step,source:'reference'});
    }
    return {findings,mode,stats};
  }
  // Constant-gain magnitude of resonator_model in resonator_fit.py. Only the
  // frequency grid comes from the file. The ideal hanger is never a baseline
  // for decisions or an estimate of the device's measured response.
  function predict(d,limits) {
    const grid = d?.mhz;
    if (!Array.isArray(grid) || grid.length<2 || !limits) return null;
    const {targetMHz,designLossDB,widthMHz,depthDB} = limits;
    if (![targetMHz,designLossDB,widthMHz,depthDB].every(finite) ||
        designLossDB<0 || widthMHz<=0 || depthDB<=0 || !finite(designLossDB+depthDB) ||
        targetMHz<grid[0] || targetMHz>grid.at(-1)) return null;
    const center = 10**(-depthDB/20);
    const predicted = [];
    for (const f of grid) {
      if (!finite(f) || f<=0 || (predicted.length && f<=grid[predicted.length-1])) return null;
      const u = 2*(f-targetMHz)/widthMHz;
      // |(center + ju)/(1 + ju)|. Apply gain in dB to avoid underflow.
      const db = u===0 ? -depthDB : !finite(u) ? 0 :
        20*Math.log10(Math.hypot(center,u)/Math.hypot(1,u));
      predicted.push(db-designLossDB);
    }
    return predicted;
  }
  return {analyze,predict};
})();

if (typeof module !== 'undefined') module.exports = Diagnostics;
