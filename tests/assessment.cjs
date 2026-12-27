const {test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const {resolve}=require('node:path');
const Sweep=require('../site/touchstone.js');
const {analyze,predict}=require('../site/diagnostics.js');
const {describe}=require('../site/assessment.js');

function load(name) {
  const text=readFileSync(resolve(__dirname,'../site',name),'utf8').replace(/^!.*$/gm,'');
  return Sweep.parse(text,'unlabelled.s2p');
}
const d=load('01-fault-synthetic.s2p'), ref=load('02-reference-synthetic.s2p');
function assess(file,base=null,specs={},zh=true) {
  const data=analyze(file,Sweep.metrics(file),base,base && Sweep.metrics(base),specs);
  return describe(data,specs,zh);
}

test('a single imported sweep suggests checks without asserting detuning or a failed component',()=>{
  const a=assess(d);
  assert.equal(a.tone,'issue');
  assert.match(a.next,/端口 1/);
  assert.match(a.caveats.join(' '),/7018 MHz/);
  assert.match(a.power.join(' '),/0.61 dB.*7.40 dB/);
  assert.ok(a.items.every(i=>i.cause && i.check && i.evidence && i.level==='suspect'));
  assert.doesNotMatch(JSON.stringify(a),/7000|7 GHz|超限/);
  assert.equal(assess(ref).tone,'clear');
});
test('reference attribution and design alarms retain their own baselines in both languages',()=>{
  for (const zh of [true,false]) {
    const a=assess(d,ref,{},zh);
    assert.match(a.power.join(' '),/\+5\.00 dB.*\+0\.60 dB.*\+4\.41 dB/);
    assert.match(a.items[2].evidence,/\+18\.00 MHz/);
    const b=assess(d,ref,{targetMHz:7010,toleranceMHz:2},zh);
    assert.equal(b.tone,'alert');
    assert.equal(b.items[0].code,'detuning');
    assert.match(b.items[0].evidence,/\+8\.00 MHz/);
    assert.ok(b.items[0].evidence.includes('7010'));
    assert.doesNotMatch(JSON.stringify(b),/undefined|NaN|Infinity/);
  }
});
test('a passive estimate is withheld for incompatible power and an unresolved dip never becomes an all-clear',()=>{
  const gain=assess({...d,s21:d.s21.map(()=>1)});
  assert.equal(gain.tone,'uncertain');
  assert.deepEqual(gain.power,[]);
  assert.equal(assess({...ref,s21:ref.s21.map(()=>-3)}).tone,'uncertain');
});
test('the declared design is a prediction independent of reference data',()=>{
  const model=predict(d,{targetMHz:7000,widthMHz:2.8,depthDB:16.48,designLossDB:3});
  assert.ok(Math.abs(Sweep.metrics(d).loss-Sweep.edgeLoss(model)-5)<0.02);
});
test('a poor reference does not bury a known design violation',()=>{
  const a=assess(d,{...ref,s21:ref.s21.map(()=>-5)},{maxLossDB:3});
  assert.equal(a.items[0].code,'loss');
  assert.equal(a.tone,'alert');
  assert.match(a.title,/超限/);
  assert.match(a.next,/衰减/);
});
test('equivalent background budget balances even when edge ripple changes',()=>{
  const other={...ref,s11:ref.s11.map((y,i)=>y-(i%3)*4),s21:ref.s21.map((y,i)=>y-i%5)};
  const s=analyze(d,Sweep.metrics(d),other,Sweep.metrics(other)).stats;
  assert.ok(Math.abs(s.deltaResidualDB+s.deltaMismatchDB-s.deltaLossDB)<1e-9);
});
