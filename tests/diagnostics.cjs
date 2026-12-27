const {test} = require('node:test');
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {resolve} = require('node:path');
const {parse, metrics} = require('../site/touchstone.js');
const {analyze,predict} = require('../site/diagnostics.js');

const db = x => 20*Math.log10(x);
const check = (d,b=null,limits={}) => analyze(d,metrics(d),b,b && metrics(b),limits);
const codes = result => result.findings.map(f=>f.code);
const near = (a,b,eps=0.01) => assert.ok(Number.isFinite(a) && Math.abs(a-b)<eps, a+' vs '+b);

const fixture = name => parse(readFileSync(resolve(__dirname,'../site',name),'utf8'),name);
const good = fixture('02-reference-synthetic.s2p'), fault = fixture('01-fault-synthetic.s2p');
function notch(fr) {
  const s21 = good.mhz.map(f=>{
    const u = 2*(f-fr)/2.8;
    return -3 + db(Math.hypot(0.15,u)/Math.hypot(1,u));
  });
  return {...good,s21};
}

test('one local file flags mismatch and loss without assuming a target',()=>{
  const r = check(fault);
  assert.equal(r.mode,'quick');
  assert.deepEqual(codes(r),['reflection','loss']);
  assert.ok(r.findings.every(f=>f.level==='suspect' && f.values.source==='quick'));
  assert.deepEqual(r.findings.map(f=>f.values.limit),[1.5,6]);
  assert.equal(r.stats.fr,7018);
  assert.equal(r.stats.deltaMHz,null);
  assert.equal(r.stats.deltaResidualDB,null);
  near(r.stats.reflectedPct,13.04,0.03);
  near(r.stats.transmittedPct,15.82,0.03);
  near(r.stats.mismatchDB,0.61);
  near(r.stats.residualDB,7.40);
  assert.deepEqual(check(good).findings,[]);
});

test('repository example works with or without an explicit target',()=>{
  const file = fixture('example.s2p');
  const a = check(file);
  assert.equal(a.stats.fr,7012);
  assert.deepEqual(codes(a),['reflection']);
  const b = check(file,null,{targetMHz:7000,toleranceMHz:2});
  assert.equal(b.mode,'design');
  assert.deepEqual(codes(b),['reflection','detuning']);
  assert.equal(b.findings[1].level,'alert');
  assert.equal(b.findings[1].values.delta,12);
});

test('reference mode identifies signed frequency shift and excess loss after reflection',()=>{
  const r = check(fault,good);
  assert.equal(r.mode,'reference');
  assert.deepEqual(codes(r),['reflection','loss','detuning']);
  assert.ok(r.findings.every(f=>f.level==='suspect' && f.values.source==='reference'));
  assert.equal(r.stats.deltaMHz,18);
  near(r.stats.deltaLossDB,5);
  near(r.stats.deltaVswr,1.04);
  near(r.stats.deltaMismatchDB,0.60);
  near(r.stats.deltaResidualDB,4.41);
  assert.equal(check(good,fault).stats.deltaMHz,-18);
  assert.deepEqual(codes(check(fault,fault)),['reflection','loss']);
  assert.deepEqual(codes(check(good,good)),[]);
});

test('a change in input reflection alone is not charged as downstream loss',()=>{
  // Fix the fraction of accepted power reaching port 2 at each frequency.
  const withReflection = fraction => ({
    ...good,
    s11:good.mhz.map(()=>db(Math.sqrt(fraction))),
    s21:good.s21.map(x=>x+db(Math.sqrt(1-fraction)))
  });
  const r = check(withReflection(0.50),withReflection(0.01));
  near(r.stats.deltaLossDB,10*Math.log10(0.99/0.50));
  near(r.stats.deltaMismatchDB,r.stats.deltaLossDB,1e-8);
  near(r.stats.deltaResidualDB,0,1e-8);
});

test('explicit limits drive alerts independently of the reference',()=>{
  const limits = {maxVswr:1.5,maxLossDB:4,targetMHz:7010,toleranceMHz:1};
  const r = check(fault,good,limits);
  assert.equal(r.mode,'combined');
  assert.ok(r.findings.every(f=>f.level==='alert' && f.values.source==='design'));
  assert.equal(r.stats.deltaMHz,18);
  assert.deepEqual(r.findings[2].values,{value:7018,baseline:7010,delta:8,limit:1,source:'design'});
  const inclusive = {maxVswr:metrics(fault).vswr,maxLossDB:metrics(fault).loss,targetMHz:7017.9,toleranceMHz:0.1};
  assert.deepEqual(codes(check(fault,null,inclusive)),[]);
  const shifted = check(fault,good,inclusive);
  assert.ok(shifted.findings.every(f=>f.level==='suspect' && f.values.source==='reference'));
});

test('a clipped dip cannot be mistaken for the frequency at its left edge',()=>{
  const clipped={...good,s21:good.mhz.map(f=>Math.max(-16,-3-21*Math.exp(-(((f-7000)/5)**2))))};
  const design={targetMHz:7000,toleranceMHz:2};
  assert.equal(metrics(clipped).fr,null);
  const r=check(clipped,good,design);
  assert.deepEqual(codes(r),['resolution']);
  assert.equal(r.stats.deltaMHz,null);
  assert.deepEqual(codes(check(good,clipped,design)),['referenceQuality']);
});

test('quality checks suppress untrustworthy estimates even with a target and reference',()=>{
  const flat = good.s21.map(()=>-3);
  const notch2 = notch(7018);
  const dual = good.s21.map((x,i)=>Math.min(x,notch2.s21[i]+6));
  const variants = [
    ['weak',{s21:flat}],
    ['edge',notch(6954)],
    ['resolution',{s21:flat.map((x,i)=>i===445 ? -30 : x)}],
    ['resolution',{s21:good.s21.map((x,i)=>i===500 ? -75 : x)}],
    ['multiple',{s21:dual}],
    ['noise',{s21:good.s21.map((x,i)=>x+(i%2 ? 0.8 : -0.8))}],
    ['invalidReflection',{s11:good.s11.map((x,i)=>i===41 ? 0 : x)}],
    ['active',{s21:good.s21.map((x,i)=>i===11 ? 0.2 : x)}],
    ['active',{s11:good.s11.map((x,i)=>i===80 ? -0.01 : x)}],
    ['floor',{s21:good.s21.map((x,i)=>i===200 ? -300 : x)}],
    ['grid',{mhz:good.mhz.map((x,i)=>i===20 ? x+0.03 : x)}]
  ];
  for (const [code,overrides] of variants) {
    const result = check({...good,...overrides},good,{targetMHz:7010,toleranceMHz:1});
    assert.equal(codes(result)[0],code);
    assert.equal(result.stats.fr,null);
    assert.equal(result.stats.deltaMHz,null);
    assert.ok(!codes(result).includes('detuning'));
    assert.ok(result.findings.every(f=>f.level!=='alert'));
    if (['active','invalidReflection','grid','floor','noise','edge'].includes(code)) {
      assert.equal(result.stats.deltaResidualDB,null);
    }
  }
});

test('unresolved tolerance, out-of-band target and unusable reference are explicit',()=>{
  assert.deepEqual(codes(check(good,null,{targetMHz:6999,toleranceMHz:0.01})),['resolution']);
  assert.deepEqual(codes(check(good,null,{targetMHz:6800,toleranceMHz:1})),['outOfBand']);
  const failedRef = {...fault,s21:fault.s21.map(()=>-300)};
  const result = check(fault,failedRef);
  assert.deepEqual(codes(result),['referenceQuality','reflection','loss']);
  assert.equal(result.stats.deltaLossDB,null);
  assert.equal(result.stats.deltaMHz,null);
  assert.equal(result.stats.deltaMismatchDB,null);
  for (const incompatible of [{...good,ohm:75},{...good,mhz:good.mhz.slice(1)}]) {
    const ignored = check(fault,incompatible);
    assert.deepEqual(codes(ignored),['referenceQuality','reflection','loss']);
    assert.equal(ignored.stats.deltaResidualDB,null);
  }
});

test('unchanged or sub-resolution shifts stay below reference screening thresholds',()=>{
  assert.deepEqual(codes(check(notch(7000.2),good)),[]);
  assert.deepEqual(codes(check(notch(7000.3),good)),['detuning']);
});

test('ideal design overlay uses only the frequency grid and the four design inputs',()=>{
  const spec = Object.freeze({targetMHz:7000,designLossDB:3,widthMHz:4,depthDB:20});
  const sweep = Object.freeze({mhz:Object.freeze([6998,7000,7002,7003])});
  const curve = predict(sweep,spec);
  assert.equal(curve.length,sweep.mhz.length);
  assert.equal(curve[1],-23);
  // At +/- half the linewidth, transmitted power is midway between the
  // minimum and the off-resonance level (in linear power, not in dB).
  near(curve[0],-3+10*Math.log10((1+0.01)/2),1e-10);
  assert.equal(curve[0],curve[2]);
  assert.ok(curve[3]>curve[2] && curve[3]<-3);
  assert.deepEqual(predict(good,spec),predict(fault,spec));
  assert.deepEqual(check(fault,null,spec),check(fault));
  const transparent = predict(sweep,{...spec,designLossDB:0,targetMHz:6998});
  assert.equal(transparent[0],-20);
});

test('no invented model when the design is incomplete, invalid or out of band',()=>{
  const spec = {targetMHz:7000,designLossDB:3,widthMHz:4,depthDB:20};
  for (const key of Object.keys(spec)) {
    for (const bad of [undefined,null,'3',-1,NaN,Infinity]) {
      assert.equal(predict(good,{...spec,[key]:bad}),null);
    }
  }
  for (const invalid of [{depthDB:0},{widthMHz:0},{targetMHz:6949},{targetMHz:7051}]) {
    assert.equal(predict(good,{...spec,...invalid}),null);
  }
  assert.equal(predict(good),null);
  for (const mhz of [null,[],[7000],[6999,7000,7000],[6999,NaN,7001],[6999,7002,7001]]) {
    assert.equal(predict({mhz},spec),null);
  }
});
