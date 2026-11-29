// Review 1128 final: the write guard in the real wrapper chain, a refused write leaves nothing behind, the note is render
// state, and the chat "decline" button really sends. Modules are read from the shipped files and cut by function; no network.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const read = name => fs.readFileSync(path.join(__dirname, name), 'utf8');
const slice = (src, from, to) => { const a = src.indexOf(from); assert.ok(a >= 0, 'missing: ' + from); const b = src.indexOf(to, a); assert.ok(b > a, 'missing: ' + to); return src.slice(a, b); };
const TEXT = read('wiki-v1-text.js'), RUNTIME = read('renderer/src/runtime.js'), CANON = read('renderer/src/canonical-runs.js'), OPS = read('wiki-stage1-ops.js');
const V1 = read('wiki-v1.js'), CHAT = read('wiki-chat.js');

function page(lang = 'en') {
 const handlers = [], fetchCalls = [], errors = [], notices = [], store = new Map();
 const app = {lang, page: 'home', stage: 1, v1Alert: null, el: {querySelector: () => null}};
 const context = vm.createContext({apps: [app], rt: {busy: false, loading: false, pending: null, controlHeld: false, ref: 'p', error: ''},
  console: {warn() {}, error: (...a) => errors.push(a.join(' '))}, Date, JSON, Error, Promise, crypto: {randomUUID: () => 'k1'},
  window: {addEventListener: (type, fn) => handlers.push({type, fn}), RESEARCH_PROJECTS: {credential: 'c'}},
  sessionStorage: {getItem: k => store.has(k) ? store.get(k) : null, setItem: (k, v) => store.set(k, String(v)), removeItem: k => store.delete(k)},
  fetch: async (url, init) => { fetchCalls.push({url, method: init.method}); return {ok: true, json: async () => ({})}; },
  projectPath: (ref, tail) => `/api/projects/${ref}/${tail}`, liveWikiHomeActive: () => false, livePaint() {}, liveRefresh: async () => {},
  liveReceiptBound: async () => false, wikiHomeProjectOpened() {}, v1Notice: (text, recover, guard) => { notices.push(text); app.v1Alert = {guard: !!guard, lang: v1LocaleOf(), title: text}; },
  rl: (zh, en, tw) => ({zh, en, tw})[app.lang] ?? zh});
 const v1LocaleOf = () => app.lang;
 vm.runInContext(TEXT, context);
 const control = (attrs = {}) => {
  const self = {tagName: 'BUTTON', type: 'button', attrs, innerText: 'Save', hasAttribute: n => Object.hasOwn(attrs, n), getAttributeNames: () => Object.keys(attrs), getAttribute: n => attrs[n],
   closest(selector) {
    if (selector === 'button, input, form, select, textarea') return self;
    if (selector === '[data-v1-write]') return Object.hasOwn(attrs, 'data-v1-write') ? self : null;
    if (selector === 'section') return {dataset: {}};
    return null;
   }};
  return self;
 };
 const click = target => { for (const h of handlers.filter(h => h.type === 'click')) h.fn({type: 'click', target, composedPath: () => [target]}); };
 return {context, app, fetchCalls, errors, notices, store, control, click, run: code => vm.runInContext(code, context)};
}

test('P1: the real wrapper chain (runtime, canonical-runs, wiki-stage1-ops) hands the control to the guard', async () => {
 const h = page('en');
 h.run(slice(RUNTIME, 'async function liveRequest(', 'async function liveRefresh('));
 h.run('const canonicalOldRequest=liveRequest; function canonicalReadonly(){return false;}');
 h.run(slice(CANON, 'liveRequest=async function(path,body', '\nlivePaint=function'));
 h.run(slice(OPS, 'const wsPrevRequest = liveRequest;', '\nfunction wsErrorText'));
 h.run('var wsLastFailure = null;');
 const seen = [];
 const original = h.context.v1WriteGuard;
 h.context.v1WriteGuard = (where, control) => { seen.push(control); return original(where, control); };
 const marked = h.control({'data-v1-write': ''}), bare = h.control({'data-fake-post': ''});
 h.click(bare); // an unmarked click is the last one
 await h.run('liveRequest')('/api/projects/p/x', {a: 1}, marked);
 assert.equal(seen[0], marked, 'the guard received the control that was passed in');
 assert.equal(h.fetchCalls.length, 1);
 await assert.rejects(h.run('liveRequest')('/api/projects/p/x', {a: 1}, bare), /v1-write-without-card-gate/);
 assert.equal(seen[1], bare);
 assert.equal(h.fetchCalls.length, 1, 'the refused one never reached fetch');
});

test('P2-a: a refused write in en is a definite "not sent": nothing pending, nothing stored, and zh sends the same action', async () => {
 const h = page('en');
 h.run(slice(RUNTIME, 'async function liveRequest(', 'async function liveRefresh('));
 h.run(slice(RUNTIME, 'async function livePost(', 'async function liveRecover('));
 h.click(h.control({'data-fake-post': ''}));
 await h.run('livePost')('confirm', {x: 1});
 assert.equal(h.context.rt.pending, null, 'no pending request');
 assert.equal(h.store.size, 0, 'nothing in storage');
 assert.equal(h.context.rt.busy, false);
 assert.equal(h.fetchCalls.length, 0);
 assert.ok(h.app.v1GuardNote && /Simplified Chinese/.test(h.app.v1GuardNote.text), 'the page was told, in English');
 // the same action in the base language
 h.app.lang = 'zh';
 await h.run('livePost')('confirm', {x: 1});
 assert.equal(h.fetchCalls.length, 1, 'zh sends it');
 assert.equal(h.fetchCalls[0].method, 'POST');
 // and a refusal that arrives only inside liveRequest (no precheck) is a 4xx the entries already treat as "wrote nothing"
 const h2 = page('en');
 h2.click(h2.control({'data-fake-post': ''}));
 h2.run(slice(RUNTIME, 'async function liveRequest(', 'async function liveRefresh('));
 const error = await h2.run('liveRequest')('/api/projects/p/x', {a: 1}).catch(e => e);
 assert.equal(error.status, 400);
 assert.equal(error.v1Refused, true);
 assert.equal(error.definite, true);
 assert.ok(error.v1Text && !/⁠/.test(error.v1Text));
});

test('P2-b: the note is render state: in the card of the stopped control when it can be found, else under the title; it survives repaints, goes on a language change and on the next click', () => {
 const h = page('en');
 const drawn = []; // what each render drew, and where
 const card = {insertAdjacentHTML: (where, markup) => drawn.push({where: 'card', markup}), dataset: {}};
 let controlFound = true;
 const content = {querySelector: () => null, insertAdjacentHTML: (where, markup) => drawn.push({where: 'content', markup})};
 h.app.el = {querySelector: selector => selector === '.hs-content' ? content : selector === '[data-n9-upload]' ? (controlFound ? {closest: s => s === 'section' ? card : null} : null) : null, querySelectorAll: () => []};
 h.context.esc = s => String(s);
 const control = h.control({'data-n9-upload': '', 'data-v1-write': ''});
 h.click(h.control({'data-fake-post': ''}));
 h.run('v1GuardNotice').call(null, {text: 'Save', label: 'button', control});
 assert.ok(h.app.v1GuardNote, 'the note is kept in the render state');
 assert.equal(h.app.v1GuardNote.selector, '[data-n9-upload]', 'the control is looked up by its attributes after a repaint');
 h.run('v1GuardMount(apps[0])'); h.run('v1GuardMount(apps[0])'); // two repaints
 assert.deepEqual(drawn.map(d => d.where), ['card', 'card'], 'drawn in the card, again after each repaint');
 assert.ok(drawn.every(d => d.markup.includes('Save') && /Simplified Chinese/.test(d.markup) && d.markup.includes('role="alert"')));
 drawn.length = 0; controlFound = false;
 h.run('v1GuardMount(apps[0])');
 assert.deepEqual(drawn.map(d => d.where), ['content'], 'no card found: under the page title');
 drawn.length = 0;
 h.app.lang = 'tw';
 h.run('v1GuardMount(apps[0])');
 assert.equal(drawn.length, 0, 'nothing is drawn after the language changed');
 assert.equal(h.app.v1GuardNote, null, 'and the note is gone');
 h.app.lang = 'en';
 h.run("v1GuardNotice({text: 'Save', label: 'button', control: null})");
 assert.ok(h.app.v1GuardNote);
 h.click(h.control({'data-page': 'files'})); // any click elsewhere
 assert.equal(h.app.v1GuardNote, null, 'the next click clears it');
});

test('P0: the chat decline button sends its request (the function really runs, trigger included)', async () => {
 const posts = [], failures = [];
 const context = vm.createContext({wikiChatCtl: () => ({sending: false, key: 'k', state: {}}), wikiChatTurns: () => [{id: 't1', pending: {id: 'r1', sha256: 'h1'}}],
  wikiChatPaint() {}, wikiChatLoad() {}, v1t: s => s, wikiChatPost: async (route, body, trigger) => { posts.push({route, body, trigger}); return {}; }, wikiChatFail: (app, e) => failures.push(e)});
 vm.runInContext(slice(CHAT, 'async function wikiChatDecline(', '\n}\n') + '\n}', context);
 await context.wikiChatDecline({}, 't1');
 assert.deepEqual(failures.map(e => e.message), [], 'no ReferenceError');
 assert.equal(posts.length, 1, 'the request was sent');
 assert.equal(posts[0].route, 'answer');
 assert.equal(posts[0].body.value, false);
 assert.equal(posts[0].body.request_id, 'r1');
});

test('review da9e9ef6: the materials "check and resume workflow" click sends a GET with no body (the control is not an argument)', async () => {
 const calls = [];
 let handler;
 const context = vm.createContext({document: {addEventListener: (type, fn) => { if (type === 'click' && !handler) handler = fn; }},
  canonicalOldRequest: async (...args) => { calls.push(args); return {workflow_id: 'w'}; },
  m9: {busy: false, error: '', open: false, catalog: {materials: []}, notes: {}, target: {}}, rt: {ref: 'p'}, apps: [{el: {}}], rl: (a, b, c) => a,
  livePaint() {}, m9Load: async () => {}, m9Draft: () => null, console});
 const src = read('v9-materials.js');
 vm.runInContext(src.slice(src.indexOf("document.addEventListener('click',async e=>{const b=e.target.closest('[data-n9-action]"), src.indexOf('\n', src.indexOf("document.addEventListener('click',async e=>{const b=e.target.closest('[data-n9-action]"))), context);
 assert.equal(typeof handler, 'function');
 const button = {dataset: {n9Inspect: 'wf1'}};
 await handler({target: {closest: () => button}, preventDefault() {}});
 const inspect = calls.find(args => String(args[0]).startsWith('/api/v9/workflows/'));
 assert.ok(inspect, 'the inspect request was made');
 assert.equal(inspect[0], '/api/v9/workflows/wf1');
 assert.equal(inspect.length, 1, 'one argument: a GET has no body and no control');
 assert.equal(inspect[1], undefined);
});

test('a refusal by the guard is reported as "the page did not send it", never as "the service refused", in all three languages', () => {
 const KEY = '页面没有发出这次请求（当前语言缺少说明），请切到简体中文再操作。';
 const words = {zh: /页面没有发出/, en: /did not send/, tw: /沒有送出/};
 for (const lang of ['zh', 'en', 'tw']) {
  const h = page(lang);
  const text = h.run(`v1t(${JSON.stringify(KEY)})`);
  assert.match(text, words[lang], lang);
  assert.ok(!/⁠/.test(text), lang + ': a real translation');
  assert.ok(!/拒绝了|拒絕了|refused|rejected/i.test(text), lang + ': it does not blame the service');
  // the page that shows the failure of a write (wiki-stage1-ops)
  h.run(slice(OPS, 'function wsErrorText(', '\n}\n') + '\n}');
  h.run("var wsLastFailure = {message: 'v1-write-without-card-gate', kind: 'not-sent'};");
  assert.equal(h.run("wsErrorText('v1-write-without-card-gate')"), text, lang + ': the Stage 1 error line');
 }
 const decision = read('wiki-stage3-decision.js'), plan = read('wiki-stage3-plan-request.js'), connections = read('v9-stage-connections.js');
 assert.ok(decision.includes("'v1-write-without-card-gate':'" + KEY + "'"), 'Stage 3 decision code table');
 assert.ok(plan.includes("if (error?.v1Refused) return {tone:'warn', tag:v1t('被拦下'), detail, text:v1t('" + KEY + "')"), 'Stage 3 plan request line');
 assert.ok(connections.includes("if (code === 'v1-write-without-card-gate')\n    return rl('" + KEY + "'"), 'connection reason');
 assert.match(read('wiki-stage1-ops.js'), /kind:!body \? 'read' : error\.v1Refused \? 'not-sent'/, 'the failure kind is recorded');
});

test('entry functions check the guard before they change any state (nothing to undo, no wrong "refused" or "unknown" text)', () => {
 const need = {
  'wiki-stage1-ops.js': /v1Precheck\(projectPath\(ref,'progression'\), trigger\)\) return;\n rt\.busy = true;/,
  'wiki-stage3-plan-request.js': /v1Precheck\(projectPath\(ref, 'stage3\/planning\/' \+ act\), trigger\)\) return;\n wikiS3Req\.busy\.set/,
  'wiki-stage3-decision.js': /v1Precheck\(projectPath\(ref, 'stage3\/planning\/decide'\), trigger\)\) return;\n wikiS3Dec\.busy\.set/,
  'wiki-stage1-grant.js': /v1Precheck\('stage1-run-grant', trigger\)\) return;\n form\.busy = true/,
  'v9-stage-connections.js': /v1Precheck\(projectPath\(ref,'connections'\),trigger\)\)return;\n  rt\.busy=true/,
  'v9-stage3-feedback.js': /v1Precheck\(projectPath\(context\.binding\.project_ref,'stage3\/planning\/'\+state\.pending\.action\),trigger\)\)return;\n const operation/,
  'wiki-chat.js': /v1Precheck\('chat\/send', trigger\)\) return;/
 };
 for (const [file, re] of Object.entries(need)) assert.match(read(file), re, file);
});
