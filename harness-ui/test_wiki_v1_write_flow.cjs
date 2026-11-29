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
 assert.equal(h.notices.length, 1, 'the page was told');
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

test('P2-b: the note is render state: it survives repaints, is dropped on a language change, and the next click clears it', () => {
 const h = page('en');
 h.run(slice(V1, 'function v1PlaceKey(app)', 'function v1AlertMount(app)'));
 h.run(slice(V1, 'function v1AlertMount(app)', '\n// Things typed on this page'));
 // the real v1Notice, not the stub
 delete h.context.v1Notice;
 h.run(slice(V1, 'function v1Notice(', 'function v1AlertMount('));
 h.run('function esc(s){return String(s);}');
 const html = [];
 h.app.el = {querySelector: selector => selector === '.hs-content' ? {querySelector: () => null, insertAdjacentHTML: (where, markup) => html.push(markup)} : null};
 h.run('function v1PlaceKeyStub(){}');
 h.click(h.control({'data-fake-post': ''}));
 h.context.rt.ref = 'p';
 h.run("v1GuardNotice({text: 'Save', label: 'button'})");
 assert.ok(h.app.v1Alert?.guard, 'the note is kept in the alert state');
 h.run('v1AlertMount(apps[0])'); h.run('v1AlertMount(apps[0])'); // two repaints
 assert.equal(html.length, 2);
 assert.ok(html.every(markup => markup.includes('Save') && /Simplified Chinese/.test(markup)), 'drawn again after each repaint');
 h.app.lang = 'tw';
 h.run('v1AlertMount(apps[0])');
 assert.equal(html.length, 2, 'nothing is drawn after the language changed');
 assert.equal(h.app.v1Alert, null, 'and the note is gone');
 h.app.lang = 'en';
 h.run("v1GuardNotice({text: 'Save', label: 'button'})");
 h.click(h.control({'data-page': 'files'})); // any click elsewhere
 assert.equal(h.app.v1Alert, null, 'the next click clears it');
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
