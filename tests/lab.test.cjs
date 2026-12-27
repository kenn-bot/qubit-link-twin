// No browser, external packages, instruments or network needed.
// Keep the parser, screening and bilingual assessment in one test suite.
require('../site/samples.js');
require('./diagnostics.cjs');
require('./assessment.cjs');
const {test} = require('node:test');
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {resolve} = require('node:path');
const {parse, metrics, comparable} = require('../site/touchstone.js');
const sample = readFileSync(resolve(__dirname,'../site/example.s2p'), 'utf8');
const sweepHeader = 'freq_hz,s11_real,s11_imag,s21_real,s21_imag';
const rows = (n, fn) => Array.from({length:n},(_,i)=>fn(i)).join('\n');
const standard = (hdr, data, n=101) => '# ' + hdr + '\n' + rows(n,i=>[100+i, data(i)].join(' '));

test('the checked-in synthetic file has an interior minimum and a mismatched input',()=>{
  const data = parse(sample, 'sample.s2p');
  assert.equal(data.mhz.length,501);
  const m = metrics(data);
  assert.equal(m.fr,7012);
  assert.ok(Math.abs(m.vswr-2.13)<0.01);
  assert.ok(Math.abs(m.loss-3)<0.03);
});

test('RI, MA and DB pick forward S21 even when S12 differs',()=>{
  const ri = parse(standard("GHz S RI", ()=>'0 0.1 0.3 -0.4 0.01 0 0 0'));
  const ma = parse(standard("GHz S MA R 50", ()=>'0.1 90 0.5 -53 0.03 0 0 0 ! note'));
  const db = parse(standard("GHz S DB R 50", ()=>' -20 90 -6.02059991328 -53 -200 0 -30 0'));
  for(const v of [ri,ma,db]) {
    assert.equal(v.mhz[0],100000);
    assert.equal(v.s11[10],-20);
    assert.ok(Math.abs(v.s21[10]+6.02059991328)<1e-8);
    assert.equal(metrics(v).fr,null);
  }
  assert.ok(comparable(ri,db));
});

test('station sweeps retain their unknown impedance and compare only on equal grids',()=>{
  const csv = sweepHeader+'\r\n'+rows(101,i=>[1e6*(100+i),0.1,0,0.5,0].join(','));
  const a = parse(csv, 'sweep.csv');
  const b = parse(csv.replaceAll('0.5','0.1'),'other.CSV');
  assert.equal(a.ohm,null);
  assert.ok(comparable(a,b));
  assert.equal(a.mhz[3],103);
  assert.equal(metrics(b).loss,20);
  assert.ok(!comparable(a,parse(standard("MHz S MA",()=>'0.1 0 0.5 0 0 0 0 0'))));
  assert.throws(()=>parse('source,freq_MHz,S11_dB,S21_dB\n1,2,3,4','file.csv'),/csvHeader/);
  assert.throws(()=>parse(csv.replace('0.1','NaN'),'sweep.csv'),/csvRow/);
});

test('references with different impedances or frequencies are rejected',()=>{
  const known = parse(sample);
  for(const file of [sample.replace('R 50','R 75'), sample.replace('6950.000000','6949.000000')]) {
    assert.ok(!comparable(known,parse(file)));
  }
});

test('no sampled resonance from a single dropout, edge dip or two resolved dips',()=>{
  for(const idx of [[40],[0,1,2],[36,37,38,60,61,62]]) {
    const d = parse(standard('kHz S MA',i=>'0.1 0 '+(idx.includes(i)?0.01:0.7)+' 0 0 0 0 0'));
    assert.equal(metrics(d).fr,null);
  }
});

test('invalid reflection is flagged and invalid numeric or incomplete sweeps fail closed',()=>{
  const bad = standard('MHz S RI',()=>'1 0 0.1 0 0 0 0 0');
  assert.equal(metrics(parse(bad)).invalidReflection,true);
  assert.equal(metrics(parse(bad)).vswr,null);
  for (const raw of [bad.replace('0.1','NaN'), bad.replace('0.1','1E37'), bad.replace('101 ','100 '),
    bad.replace('MHz S','MHz Y'), bad.replace('RI','MA').replace('0.1','-2'), bad.slice(0,100),
    bad.replace('0.1',''),bad.replaceAll('0.1','0'),bad.replace('0.1','Infinity')]) {
    assert.throws(()=>parse(raw));
  }
});
