'use strict';
// Touchstone v1 subset. All processing runs locally, including reference matching.
const Touchstone = (() => {
  const number = /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$/;
  const median = xs => {
    const a = [...xs].sort((a,b) => a-b), n = a.length;
    return (a[(n-1)>>1] + a[n>>1])/2;
  };
  const edges = a => {
    const n = Math.max(2, Math.floor(a.length/10));
    return [...a.slice(0,n), ...a.slice(-n)];
  };
  const toDB = v => 20*Math.log10(Math.max(v, 1e-15));
  const fromDB = v => 10**(v/20);
  const edgeLoss = s21 => -median(edges(s21));
  function metrics(d) {
    if (!d.s21) return {};
    const rho = median(edges(d.s11).map(fromDB));
    const vswr = rho < 1 ? (1+rho)/(1-rho) : null;
    const loss = edgeLoss(d.s21);
    // Local files use a sampled dip, never a complex fit. Ambiguous dips are not reported.
    let fr = d.fr;
    if (fr === undefined) {
      fr = null;
      const y = d.s21, smoothed = y.map((v,i) =>
        i && i+1<y.length ? median(y.slice(i-1,i+2)) : v);
      const noise = median(edges(y.slice(1).map((v,i) => Math.abs(v-y[i]))));
      const threshold = Math.max(3, 6*noise);
      const min = Math.min(...smoothed);
      if (-loss-min >= threshold && Math.min(...y)>-300) {
        const mask = smoothed.map(v => v < (-loss+min)/2);
        const runs = mask.filter((v,i) => v && !mask[i-1]).length;
        const idx = y.indexOf(Math.min(...y));
        // A clipped or quantized bottom has no unique minimum. Reporting its
        // first point can turn a centred dip into a false detuning alarm.
        const unique = !y.some((v,i)=>i!==idx && v-y[idx]<=1e-10);
        if (unique && runs === 1 && mask[idx] && mask.filter(Boolean).length>=2 &&
            idx >= y.length*.1 && idx < y.length*.9 && !mask[0] && !mask.at(-1)) {
          fr = d.mhz[idx];
        }
      }
    }
    return {vswr, loss, fr, invalidReflection: d.s11.some(v=>v>=0)};
  }
  function parse(text, name) {
    const d = {name, mhz:[], s11:[], s21:[]};
    const sweep = /\.csv$/i.test(name);
    let unit, format, lineNo = 0;
    const fail = code => { throw Object.assign(new Error(code), {line:lineNo}); };
    if (text.length>4194304) fail('size');
    for (const line of text.split(/\r\n?|\n/)) {
      lineNo++;
      if (sweep && !unit) {
        if (line.trim() !== 'freq_hz,s11_real,s11_imag,s21_real,s21_imag') fail('csvHeader');
        unit = 1e-6;
        format = 'RI';
        d.ohm = null; // A two-trace station recording has no impedance metadata.
        continue;
      }
      const raw = (sweep ? line : line.split('!',1)[0]).trim();
      if (!raw) continue;
      if (raw.startsWith('#')) {
        if (unit) fail('header');
        const m = raw.match(/^#\s*(HZ|KHZ|MHZ|GHZ)\s+S\s+(RI|MA|DB)(?:\s+R\s+(\S+))?\s*$/i);
        if (!m) fail('header');
        unit = {HZ:1e-6, KHZ:1e-3, MHZ:1, GHZ:1e3}[m[1].toUpperCase()];
        format = m[2].toUpperCase();
        d.ohm = Number(m[3] || 50);
        if ((m[3] && !number.test(m[3])) || !(d.ohm>0 && Number.isFinite(d.ohm))) fail('header');
        continue;
      }
      if (!unit || raw.startsWith('[')) fail('header');
      if (raw.length>2048) fail('row');
      const fields = sweep ? raw.split(',').map(v=>v.trim()) : raw.split(/\s+/);
      if (fields.length!==(sweep ? 5 : 9) || fields.some(v=>!number.test(v) || !Number.isFinite(Number(v)))) {
        fail(sweep ? 'csvRow' : 'row');
      }
      const a = fields.map(Number), f = a[0]*unit;
      if (!(f>0 && f<1e12 && f>(d.mhz.at(-1) || 0))) fail('axis');
      const pairs=[];
      for (let i=1;i<a.length;i+=2) {
        if (Math.abs(a[i])>=1e30 || Math.abs(a[i+1])>=1e30) fail('range');
        const mag = format==='RI' ? Math.hypot(a[i],a[i+1]) : format==='DB' ? fromDB(a[i]) : a[i];
        if (!(mag>=0 && mag<1e6) || (format==='DB' && a[i]<-300)) fail('range');
        pairs.push(toDB(mag));
      }
      d.mhz.push(f);
      d.s11.push(pairs[0]);
      d.s21.push(pairs[1]); // order S11 S21 S12 S22, never assume reciprocity
      if (d.mhz.length>16001) fail('size');
    }
    if (d.mhz.length<21) fail('short');
    if (Math.max(...d.s21)<=-300) fail('empty');
    return d;
  }
  function comparable(a,b) {
    return a.ohm===b.ohm && a.mhz.length===b.mhz.length &&
      a.mhz.every((v,i)=>Math.abs(v-b.mhz[i])<=1e-9*v);
  }
  return {parse, metrics, comparable, edgeLoss};
})();

if (typeof module !== 'undefined') module.exports = Touchstone;
