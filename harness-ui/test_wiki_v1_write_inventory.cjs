// Structural guard for the card gate (review 1128): every control that can write must be inside a gate scope.
//
// What counts as a "control that can write" (the rule is deliberately broad and default-deny):
//   every <button>, <input type=file|submit>, and <form> that is VISIBLE on a V1 page, in a shadow root too.
//   A control is fine when
//     (a) it carries data-v1-write AND has a card root (nearest [data-v1-card] or <section>), the scope v1GateCards uses; or
//     (b) it is listed in NOT_A_WRITE below by a data-* attribute: navigation, filters, tabs, local-only or read-only
//         (GET) actions. A control with an attribute that is in neither list FAILS: a new entry cannot slip through
//         without being classified here, and a write entry cannot be classified without getting the gate.
//   A <form> is fine when it contains a marked control.
// Part 1 is static and always runs: templates in the V1-reachable modules that draw a file input, a submit button or a
// form must carry data-v1-write. Part 2 renders the real pages in Chrome (Playwright) in zh, en and tw and applies the rule;
// it needs a running preview, so it runs only when V1_PLAYWRIGHT (path of the playwright module) and V1_ORIGIN
// (e.g. http://127.0.0.1:62488/, the zero-quota preview with sample projects: project rows 0..4 = scope page, scope
// confirmed, scope confirmed, archive, synthetic Stage 2) are set; V1_INVENTORY_OUT writes the control list as JSON.
// Part 2 also fails when an en/tw page shows a fallback marker (text that fell back to Simplified Chinese).
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const read = name => fs.readFileSync(path.join(__dirname, name), 'utf8');
const MARK = '⁠';

// Controls that never write: V1_NOT_A_WRITE in wiki-v1-text.js is the single list (the run-time guard uses it too).
// An entry 'name=value' only matches that value, for attributes that also carry write actions.
const NOT_A_WRITE_LIST = vm.runInContext(read('wiki-v1-text.js') + '\nV1_NOT_A_WRITE', vm.createContext({apps: [{lang: 'zh'}]}));
const NOT_A_WRITE = new Set(NOT_A_WRITE_LIST);
const VALUE_ATTRS = [...new Set(NOT_A_WRITE_LIST.filter(e => e.includes('=')).map(e => e.split('=')[0]))];
const tagIsNotWrite = tag => NOT_A_WRITE_LIST.some(e => { const at = e.indexOf('='); return at < 0 ? new RegExp('[\\s<]' + e + '(?![\\w-])').test(tag) : tag.includes(e.slice(0, at) + '="' + e.slice(at + 1) + '"'); });

// ---------- Part 1: static ----------
// Controls of the pre-V1 live panel in renderer/src (real-runtime.js, runtime.js, canonical-*.js, native-case-ui.js, ...).
// V1 pages never mount that panel: the live part of this test (below) fails on any visible control of these families that is
// neither marked nor classified, and the run-time guard covers them anyway. A button or form in those files whose attribute
// family is NOT listed here is new and must be marked data-v1-write (or classified) before this test passes.
const LEGACY_PANEL = ['data-live-action', 'data-live-question', 'data-real-action', 'data-real-output', 'data-v7-workflow', 'data-v7-interrupt-binding',
 'data-native-case-start', 'data-native-case-refresh', 'data-stage2-more', 'data-stage2-wb-tab', 'data-live-fit', 'data-live-focus', 'data-live-native'];
const legacy = (file, text) => file.startsWith('renderer/src/') && LEGACY_PANEL.some(name => text.includes(name));
const MODULES = fs.readdirSync(__dirname).filter(n => /^(wiki-.*|v9-.*|stage2_display)\.js$/.test(n) && n !== 'wiki-v1-text.js').concat(fs.readdirSync(path.join(__dirname, 'renderer/src')).filter(n => n.endsWith('.js') && n !== 'base.js').map(n => 'renderer/src/' + n)); // every renderer module, real-runtime.js included; base.js is the offline demo shell (local-only forms, no requests)
function unmarkedInputsAndForms(src, file) {
 const problems = [];
 for (const m of src.matchAll(/<(input)\b[^>]*type="(?:file|button|submit)"[^>]*>|<button\b[^>]*type="submit"[^>]*>/g)) {
  if (!/data-v1-write/.test(m[0]) && !legacy(file, m[0])) problems.push(`${file}: ${m[0].slice(0, 90)}`);
 }
 for (const m of src.matchAll(/<form\b[^>]*>/g)) {
  const after = src.slice(m.index, src.indexOf('</form>', m.index) + 7);
  if (!/data-v1-write/.test(after) && !legacy(file, m[0])) problems.push(`${file}: <form> without a marked control: ${m[0].slice(0, 70)}`);
 }
 return problems;
}
test('static: templates that draw a file input, a submit button or a form carry data-v1-write', () => {
 const problems = MODULES.flatMap(file => unmarkedInputsAndForms(read(file), file));
 assert.deepEqual(problems, [], 'unmarked write-capable templates:\n' + problems.join('\n'));
});

// Default deny for buttons in templates: every <button …> (and document.createElement('button')) in a V1 module must carry
// data-v1-write or an attribute from V1_NOT_A_WRITE. A tag whose attributes are interpolated (${attrs}, ${write}) passes
// when the same function marks writes explicitly (data-v1-write within 1500 characters before it), or it is one of the
// reviewed EXEMPT entries below (their callers only pass navigation or read attributes; each reason is written next to it).
// A plain <button> with neither a data-* attribute nor an interpolation has no hook the page could react to and is allowed.
const EXEMPT = [
 ['wiki-home.js', 'class="wiki-home-link" ${attrs}', 'home links: data-page, data-wiki-home-focus only'],
 ['wiki-v1.js', "class=\"v1-btn sm ${i === 0 && a.primary ? 'primary' : ''}\" ${attrs}", 'alert buttons: data-v1-recover, data-v1-leave, data-v1-alert-close (all in V1_NOT_A_WRITE)'],
 ['wiki-v1.js', 'class="v1-btn ${v.button.primary === false', 'status-bar buttons: data-stage, data-v1-reload, data-v1-goto, data-v93-read'],
 ['v9-stage3-bridge.js', "rl('检查未确认提交'", 'recovery control: reads the saved state back (GET)'],
 ['v9-stage3-bridge.js', "rl('确认并解除此项等待'", 'acknowledge a settled pending item: clears the local marker, no request'],
 ['wiki-stage1-ops.js', 'probe.dataset.realPaper', 'hidden probe that loads a paper record (GET)'],
 ['wiki-v1-global.js', 'data-v1g-download', 'saved-file download: GET of the delivery file (the attribute sits inside an interpolation)']
];
function unmarkedWriteTemplates(src, file) {
 const problems = [];
 const exempt = (at, tag) => EXEMPT.some(([f, needle]) => f === file && (tag.includes(needle) || src.slice(at, at + 700).includes(needle)));
 for (const m of src.matchAll(/<button\b/g)) {
  let i = m.index + 7, depth = 0;
  for (; i < src.length; i++) { // the end of the tag: the first '>' outside ${ … }
   const c = src[i];
   if (c === '$' && src[i + 1] === '{') { depth++; i++; continue; }
   if (c === '{' && depth) depth++; else if (c === '}' && depth) depth--; else if (c === '>' && depth === 0) break;
  }
  const tag = src.slice(m.index, i + 1);
  if (/data-v1-write/.test(tag) || tagIsNotWrite(tag) || exempt(m.index, tag) || legacy(file, tag)) continue;
  if (/\$\{/.test(tag) && /data-v1-write/.test(src.slice(Math.max(0, m.index - 1500), m.index + 300))) continue;
  if (!/data-/.test(tag) && !/\$\{/.test(tag)) continue;
  problems.push(`${file}:${src.slice(0, m.index).split('\n').length} ${tag.slice(0, 100)}`);
 }
 for (const m of src.matchAll(/createElement\('button'\)/g)) {
  const near = src.slice(m.index, m.index + 600);
  if (/data-v1-write|v1Write/.test(near) || tagIsNotWrite(near) || exempt(m.index, near)) continue;
  problems.push(`${file}:${src.slice(0, m.index).split('\n').length} createElement('button') without a mark`);
 }
 return problems;
}
test('static: every button template in the V1 modules is marked data-v1-write or classified as not writing', () => {
 const problems = MODULES.flatMap(file => unmarkedWriteTemplates(read(file), file));
 assert.deepEqual(problems, [], 'buttons that are neither marked nor classified:\n' + problems.join('\n'));
});
test('static: a new button with a write call but no mark is found (the check is not blind to type="button")', () => {
 const added = "const addedButton = `<button type=\"button\" class=\"hs-button\" data-fake-post>${v1t('保存')}</button>`;\ndocument.addEventListener('click', event => { if (event.target.closest('[data-fake-post]')) liveRequest('/api/x', {a: 1}); });\n";
 const real = read('wiki-stage1-ops.js');
 assert.deepEqual(unmarkedWriteTemplates(real, 'wiki-stage1-ops.js'), [], 'the real module is clean');
 const found = unmarkedWriteTemplates(real + '\n' + added, 'wiki-stage1-ops.js');
 assert.equal(found.length, 1, 'the unmarked button is reported');
 assert.match(found[0], /data-fake-post/);
 assert.deepEqual(unmarkedWriteTemplates(real + '\n' + added.replace('data-fake-post>', 'data-fake-post data-v1-write>'), 'wiki-stage1-ops.js'), [], 'marking it clears the finding');
 const created = "const b = document.createElement('button');\nb.onclick = () => livePost('x', {a: 1});\n";
 assert.equal(unmarkedWriteTemplates(real + '\n' + created, 'wiki-stage1-ops.js').length, 1, 'a created button is found too');
});

// ---------- Part 2: rendered pages ----------
const PLAYWRIGHT = process.env.V1_PLAYWRIGHT, ORIGIN = process.env.V1_ORIGIN;
const live = PLAYWRIGHT && ORIGIN ? test : test.skip;
live('rendered V1 pages (zh, en, tw): every control that can write is inside a gate scope; no fallback text on en/tw pages', async () => {
 const {chromium} = require(PLAYWRIGHT);
 const browser = await chromium.launch({channel: 'chrome', headless: true});
 const inventory = {}, problems = [];
 const collect = valueAttrs => {
  const visible = el => !!el.getClientRects().length && getComputedStyle(el).visibility !== 'hidden';
  const rows = [], seen = new Set();
  const visit = (el, inShadow) => {
   if (seen.has(el)) return; seen.add(el);
   if (!visible(el)) return;
   const attrs = el.getAttributeNames().filter(n => n.startsWith('data-') && !/^data-(v1-gated|v1-write|v1-card|connection-basis|v7-index|v7-expansion-index|v7-expansion-basis|v7-control-ref|v7-control-key|v7-control-basis|v7-archive-basis|v7-job|ws-gate|ws-needs.*|ws-blocked|wsg-prepared|wsg-base|n9-.*-basis|node-kind|node-shape|spatial-navigation-mode|s1-paper-index)$/.test(n)).map(n => valueAttrs.includes(n) ? n + '=' + el.getAttribute(n) : n);
   const card = el.closest('[data-v1-card]') || el.closest('section');
   let ownText = -1; // the card's own text: everything except the cards nested inside it
   if (card && !inShadow) { const copy = card.cloneNode(true); for (const inner of copy.querySelectorAll('[data-v1-card]')) inner.remove(); ownText = (copy.textContent || '').replace(/\s+/g, ' ').trim().length; }
   rows.push({tag: el.tagName.toLowerCase() + (el.type ? '[' + el.type + ']' : ''), attrs, marked: el.hasAttribute('data-v1-write'), hasCard: !!card || inShadow, inShadow, ownText,
    text: (el.innerText || el.getAttribute('aria-label') || '').trim().slice(0, 40), hasMarkedChild: el.tagName === 'FORM' ? !!el.querySelector('[data-v1-write]') : false});
  };
  const scan = (root, inShadow) => {
   for (const el of root.querySelectorAll('button, input[type=file], input[type=submit], form')) visit(el, inShadow);
   for (const host of root.querySelectorAll('*')) if (host.shadowRoot) scan(host.shadowRoot, true);
  };
  scan(document.querySelector('.hs-product') || document.body, false);
  const wc = document.querySelector('.wc-root'); if (wc) scan(wc, false);
  return {rows, marker: (document.body.innerText || '').includes('⁠')};
 };
 try {
  for (const lang of ['zh', 'en', 'tw']) {
   const page = await (await browser.newContext({viewport: {width: 1440, height: 900}})).newPage();
   page.on('console', message => { if (message.text().includes('v1: write request refused')) problems.push(`${lang}: the write guard refused a request: ${message.text()}`); });
   const record = async label => {
    const {rows, marker} = await page.evaluate(collect, VALUE_ATTRS);
    inventory[`${lang} | ${label}`] = rows;
    if (lang !== 'zh' && marker) problems.push(`${lang} | ${label}: text fell back to Simplified Chinese (fallback marker on the page)`);
    for (const r of rows) {
     const key = r.attrs.join(' ') || r.tag;
     if (r.tag === 'form') { if (!r.hasMarkedChild && !r.attrs.some(a => NOT_A_WRITE.has(a))) problems.push(`${lang} | ${label}: form ${key} has no marked control`); continue; }
     if (r.marked) {
      if (!r.hasCard) problems.push(`${lang} | ${label}: marked control ${key} "${r.text}" has no card root`);
      else if (r.ownText >= 0 && r.ownText < 8) problems.push(`${lang} | ${label}: the card of ${key} "${r.text}" has no text of its own; the consequence text of a write button must sit in the same card as the button (v1CardMarkup ignores nested cards)`);
      continue;
     }
     if (r.attrs.some(a => NOT_A_WRITE.has(a))) continue;
     if (!r.attrs.length && ['button', 'button[button]'].includes(r.tag)) continue; // plain buttons without any action attribute do nothing on their own
     problems.push(`${lang} | ${label}: unclassified control ${r.tag} ${key} "${r.text}": mark it data-v1-write (and give it a card) or classify it in NOT_A_WRITE`);
    }
   };
   const go = async (row, steps = []) => {
    await page.goto(ORIGIN, {waitUntil: 'load'}); await page.waitForSelector('select[data-language]'); await page.waitForTimeout(900);
    await page.selectOption('select[data-language]', lang); await page.waitForTimeout(900);
    if (row === null) return;
    await page.click(`tr[data-wiki-home-origin] button[data-wiki-home-open] >> nth=${row}`); await page.waitForTimeout(2800);
    for (const selector of steps) { const el = await page.$(selector); if (el) { await el.click(); await page.waitForTimeout(1300); } }
   };
   await go(null); await record('home');
   await go(0); await record('project 0: scope page');
   await go(1); await record('project 1: stage 1');
   for (const tab of ['sources', 'evidence', 'synthesis', 'ops', 'materials']) { const el = await page.$(`[data-s1-tab="${tab}"]`); if (el) { await el.click(); await page.waitForTimeout(1200); await record('project 1: stage 1 ' + tab); } }
   { const el = await page.$('[data-wc-open]'); if (el) { await el.click(); await page.waitForTimeout(900); await record('project 1: chat drawer open'); } }
   for (const stage of [2, 3]) { await go(1, [`.v1-flow-item[data-stage="${stage}"]`]); await record(`project 1: stage ${stage} (connection card)`); }
   await go(3); for (const tab of ['sources', 'evidence', 'materials']) { const el = await page.$(`[data-s1-tab="${tab}"]`); if (el) { await el.click(); await page.waitForTimeout(1200); await record('archive: ' + tab); } }
   await go(4); await record('synthetic: stage 2');
   for (const tab of ['literature', 'materials']) { const el = await page.$(`[data-s2-tab="${tab}"]`); if (el) { await el.click(); await page.waitForTimeout(1200); await record('synthetic: stage 2 ' + tab); } }
   { const el = await page.$('.v1-flow-item[data-stage="3"]'); if (el) { await el.click(); await page.waitForTimeout(1500); await record('synthetic: stage 3'); } }
   { const el = await page.$('[data-s3-tab="materials"]'); if (el) { await el.click(); await page.waitForTimeout(1200); await record('synthetic: stage 3 materials'); } }
   for (const nav of ['files', 'history', 'settings']) { const el = await page.$(`.v1-nav-item[data-page="${nav}"]`); if (el) { await el.click(); await page.waitForTimeout(1300); await record('global: ' + nav); } }
   await page.context().close();
  }
 } finally { await browser.close(); }
 if (process.env.V1_INVENTORY_OUT) fs.writeFileSync(process.env.V1_INVENTORY_OUT, JSON.stringify(inventory, null, 1), 'utf8');
 assert.deepEqual([...new Set(problems)], [], 'unguarded controls:\n' + [...new Set(problems)].join('\n'));
});

test('static: new controls in renderer/src/real-runtime.js and an <input type="button"> are found (review P3)', () => {
 const real = read('renderer/src/real-runtime.js');
 assert.deepEqual(unmarkedWriteTemplates(real, 'renderer/src/real-runtime.js'), [], 'the real module is clean');
 const button = "const extra = `<button type=\"button\" class=\"hs-button\" data-fake-post>x</button>`;\n";
 const found = unmarkedWriteTemplates(real + '\n' + button, 'renderer/src/real-runtime.js');
 assert.equal(found.length, 1);
 assert.match(found[0], /data-fake-post/);
 assert.deepEqual(unmarkedWriteTemplates(real + '\n' + button.replace('data-fake-post>', 'data-fake-post data-v1-write>'), 'renderer/src/real-runtime.js'), []);
 const input = "const box = `<input type=\"button\" data-fake-post value=\"x\">`;\n";
 assert.equal(unmarkedInputsAndForms(real + '\n' + input, 'renderer/src/real-runtime.js').length, 1);
 assert.deepEqual(unmarkedInputsAndForms(real + '\n' + input.replace('data-fake-post', 'data-fake-post data-v1-write'), 'renderer/src/real-runtime.js'), []);
});
