// Localize only rendered UI text. The simulation, instrument state, raw files
// and input values stay in their original representation across a switch.
'use strict';
const QLLanguage = (() => {
  const strings = new Map(), templates = [];
  const saved = new WeakMap();
  const normalize = s => s.trim().replace(/\s+/g, ' ');
  const token = /\{(\d+)\}/g;
  const attributes = ['title', 'aria-label', 'placeholder', 'alt'];
  const storageKey = 'qltwin.console.language';
  let english = false;

  function add(pairs) {
    for (const [key, value] of Object.entries(pairs)) {
      const source = normalize(key);
      const parts = source.split(token);
      if (parts.length === 1) strings.set(source, value);
      else templates.push({parts, value, weight: source.replace(token, '').length});
    }
  }

  // Match whole messages using literal separators, never interpret data as
  // markup or as a regular expression. Prefer the most specific pattern.
  function match(s, parts) {
    if (!s.startsWith(parts[0]) || !s.endsWith(parts.at(-1))) return null;
    let at = parts[0].length;
    const args = [];
    for (let i=1; i<parts.length; i+=2) {
      const sep = parts[i+1];
      const end = i+2 === parts.length ? s.length-sep.length : s.indexOf(sep,at);
      if (end < at) return null;
      args[parts[i]] = s.slice(at,end);
      at = end + sep.length;
    }
    return args;
  }
  function translate(s, depth=0) {
    if (strings.has(s)) return strings.get(s);
    if (depth >= 5 || !/[\u3400-\u9fff（）]/.test(s) || s.length > 4096) return s;
    for (const {parts,value} of templates) {
      const args = match(s,parts);
      if (args) return value.replace(token, (_,i) => translate(args[i] ?? '',depth+1));
    }
    for (const sep of [' · ', ' → ', '、', '；', '; ', ',']) {
      if (s.includes(sep)) {
        const terms = s.split(sep).map(part => translate(part,depth+1));
        return terms.join(sep === '、' ? ', ' : sep === '；' ? '. ' : sep);
      }
    }
    return s;
  }

  function update(node, attr='') {
    const current = attr ? node.getAttribute(attr) : node.data;
    if (!current || !current.trim()) return;
    const record = saved.get(node);
    const prior = record?.[attr];
    const source = prior && prior.display === current ? prior.source : current;
    let display = source;
    if (english) {
      const key = normalize(source);
      const translated = translate(key);
      if (key !== translated) display = source.replace(source.trim(), () => translated);
    }
    if (current === display) return;
    if (!record) saved.set(node, Object.create(null));
    saved.get(node)[attr] = {source,display};
    if (attr) node.setAttribute(attr,display);
    else node.data = display;
  }
  function visit(node) {
    if (!node.isConnected) return;
    const element = node.nodeType === Node.TEXT_NODE ? node.parentElement : node;
    if (!element?.closest || element.closest('script,style,[translate="no"],#st-ids')) return;
    if (element.closest('#rp-body') && !element.closest('#rp-body .empty')) {
      if (element.id === 'rp-body') element.querySelectorAll(':scope > .empty').forEach(visit);
      return;
    }
    if (node.nodeType === Node.TEXT_NODE) { update(node); return; }
    for (const attr of attributes) if (node.hasAttribute(attr)) update(node,attr);
    node.childNodes.forEach(visit);
  }

  function setLanguage(lang, remember) {
    english = lang === 'en';
    document.documentElement.lang = lang;
    for (const btn of document.querySelectorAll('#languages button'))
      btn.setAttribute('aria-pressed',String(btn.dataset.lang === lang));
    visit(document.querySelector('title'));
    visit(document.body);
    if (!remember) return;
    if (window.chrome?.webview) window.chrome.webview.postMessage('lang-' + lang);
    else {
      try { localStorage.setItem(storageKey,lang); } catch { /* storage may be disabled */ }
    }
  }
  function start() {
    templates.sort((a,b) => b.weight-a.weight);
    let initial = window.QLTwinLocale;
    if (!initial) {
      try { initial = localStorage.getItem(storageKey); } catch { /* keep default */ }
    }
    for (const btn of document.querySelectorAll('#languages button'))
      btn.addEventListener('click', () => setLanguage(btn.dataset.lang,true));
    setLanguage(initial === 'en' ? 'en' : 'zh-CN', false);
    const observer = new MutationObserver(changes => {
      for (const change of changes) {
        if (change.type === 'childList') change.addedNodes.forEach(visit);
        else visit(change.target);
      }
    });
    observer.observe(document.body,{subtree:true,childList:true,characterData:true,attributeFilter:attributes});
  }
  if (typeof document !== 'undefined') document.addEventListener('DOMContentLoaded',start);
  return {add,translate};
})();
