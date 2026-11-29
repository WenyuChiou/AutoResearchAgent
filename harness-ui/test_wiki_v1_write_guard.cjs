// Default deny at run time (review 1128 follow-up). A write request (liveRequest with a body) that was started by a
// control which is not a data-v1-write control inside a card root is refused with a console.error and never reaches fetch.
// "Started by" = the last click/Enter/submit/file choice on a button, file input or form (see the comment above
// v1WriteGuard in wiki-v1-text.js); navigation controls and fields are ignored; no recent interaction passes. No network.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const read = name => fs.readFileSync(path.join(__dirname, name), 'utf8');
const TEXT = read('wiki-v1-text.js');
const runtime = read('renderer/src/runtime.js');
const LIVE_REQUEST = runtime.slice(runtime.indexOf('async function liveRequest('), runtime.indexOf('async function liveRefresh('));

function harness(lang = 'en') {
 const handlers = [], fetchCalls = [], errors = [];
 const clock = {now: 1000000};
 const context = vm.createContext({apps: [{lang}], console: {warn() {}, error: (...a) => errors.push(a.join(' '))},
  window: {addEventListener: (type, fn) => handlers.push({type, fn}), RESEARCH_PROJECTS: {credential: 'c'}},
  Date: {now: () => clock.now}, JSON, Error, Promise,
  fetch: async (url, init) => { fetchCalls.push({url, method: init.method}); return {ok: true, json: async () => ({})}; }});
 vm.runInContext(TEXT, context);
 vm.runInContext(LIVE_REQUEST, context);
 const control = (tag, attrs = {}, {card = false, type, kids} = {}) => {
  const self = {tagName: tag.toUpperCase(), type, attrs, dataset: {},
   hasAttribute: name => Object.hasOwn(attrs, name), getAttributeNames: () => Object.keys(attrs),
   querySelector: selector => selector === '[data-v1-write]' && (kids || []).some(k => Object.hasOwn(k.attrs, 'data-v1-write')) ? kids[0] : null,
   closest(selector) {
    if (selector === 'button, input, form, select, textarea') return self;
    if (selector === '[data-v1-write]') return Object.hasOwn(attrs, 'data-v1-write') ? self : null;
    if (selector === '[data-v1-card]') return null;
    if (selector === 'section') return card ? {dataset: {}} : null;
    if (selector === '[data-v1-gated]') return null;
    if (selector.startsWith('[data-v1-write]')) return Object.hasOwn(attrs, 'data-v1-write') ? self : null;
    return null;
   }};
  return self;
 };
 const fire = (target, type = 'click', extra = {}) => {
  let stopped = false;
  const event = {type, target, composedPath: () => [target], preventDefault() {}, stopImmediatePropagation() { stopped = true; }, ...extra};
  for (const h of handlers.filter(h => h.type === type)) { h.fn(event); if (stopped) break; }
  return !stopped;
 };
 const write = () => vm.runInContext('liveRequest', context)('/api/projects/p/x', {a: 1});
 return {context, errors, fetchCalls, clock, control, fire, write};
}

test('a write started by a new button that is not marked is refused, with a console.error', async () => {
 const h = harness();
 h.fire(h.control('button', {'data-fake-post': ''}, {card: true}));
 await assert.rejects(h.write(), /v1-write-without-card-gate/);
 assert.equal(h.fetchCalls.length, 0, 'nothing reaches fetch');
 assert.equal(h.errors.length, 1);
 assert.match(h.errors[0], /not marked data-v1-write/);
});

test('a write started by a marked control inside a card passes', async () => {
 const h = harness();
 h.fire(h.control('button', {'data-v1-write': '', 'data-real-action': 'plan'}, {card: true}));
 await h.write();
 assert.equal(h.fetchCalls.length, 1);
 assert.equal(h.fetchCalls[0].method, 'POST');
 assert.equal(h.errors.length, 0);
});

test('a marked control without a card root is refused', async () => {
 const h = harness();
 h.fire(h.control('button', {'data-v1-write': ''}, {card: false}));
 await assert.rejects(h.write(), /v1-write-without-card-gate/);
 assert.match(h.errors[0], /no card root/);
 assert.equal(h.fetchCalls.length, 0);
});

test('GET reads and writes without a recent interaction are not affected', async () => {
 const h = harness();
 h.fire(h.control('button', {'data-fake-post': ''}));
 await vm.runInContext('liveRequest', h.context)('/api/projects/p/overview'); // no body: a read
 assert.equal(h.fetchCalls.at(-1).method, 'GET');
 h.clock.now += 6000; // the window is over: a continuation or background request
 await h.write();
 assert.equal(h.fetchCalls.at(-1).method, 'POST');
 const fresh = harness();
 await fresh.write(); // nothing was clicked at all
 assert.equal(fresh.fetchCalls.length, 1);
});

test('navigation controls and fields do not hide the control that started the write', async () => {
 const h = harness();
 h.fire(h.control('button', {'data-fake-post': ''}));
 h.fire(h.control('button', {'data-page': 'settings'})); // navigation: ignored
 h.fire(h.control('input', {}, {type: 'checkbox'})); // a tick: ignored
 h.fire(h.control('textarea', {}), 'keydown', {key: 'Enter'}); // typing: ignored
 await assert.rejects(h.write(), /v1-write-without-card-gate/, 'the unmarked button is still the trigger');
 const ok = harness();
 ok.fire(ok.control('button', {'data-v1-write': ''}, {card: true}));
 ok.fire(ok.control('button', {'data-s1-tab': 'ops'})); // a tab click during a marked write does not break it
 await ok.write();
 assert.equal(ok.fetchCalls.length, 1);
});

test('the guard is called by every unified write entry', () => {
 assert.ok(/async function liveRequest\(path,body\)\{\n if\(body&&typeof v1WriteGuard==='function'\)v1WriteGuard\(/.test(runtime), 'liveRequest');
 assert.ok(/async function wikiChatPost\(route, body\) \{\n if \(typeof v1WriteGuard === 'function'\) v1WriteGuard\(/.test(read('wiki-chat.js')), 'chat POST');
 assert.ok(/v1WriteGuard\('stage1-run-grant'\);\n  const response = await fetch\(projectPath\(ref, 'stage1-run-grant'\), \{method: 'POST'/.test(read('wiki-stage1-grant.js')), 'run permit POST');
 assert.ok(/async function ncRequest\(path,body\)\{\n if\(body&&typeof v1WriteGuard==='function'\)v1WriteGuard\(/.test(read('renderer/src/native-case-ui.js')), 'native case POST');
});

test('greyed buttons are not lit again when their card is gated (chat stop and reconcile, run permit, decision confirm)', () => {
 const chat = read('wiki-chat.js'), grant = read('wiki-stage1-grant.js'), decision = read('wiki-stage3-decision.js');
 assert.match(chat, /stop\.disabled = [^;\n]*stop\.dataset\.v1Gated === '1'/);
 assert.match(chat, /rec\.disabled = [^;\n]*rec\.dataset\.v1Gated === '1'/);
 assert.match(chat, /send\.disabled = bad \|\| send\.dataset\.v1Gated === '1'/);
 assert.match(grant, /button\.disabled = !!reason \|\| button\.dataset\.v1Gated === '1';\n const why/);
 assert.match(decision, /button\.disabled = !!gate \|\| button\.dataset\.v1Gated === '1';/);
});

test('continuations and read-only POSTs are not judged by the last click (upload chunks, finish, Stage 3 inspect)', async () => {
 const h = harness();
 const call = (path, body) => vm.runInContext('liveRequest', h.context)(path, body);
 h.fire(h.control('button', {'data-fake-post': ''}, {card: true})); // an unmarked click right before: a tab, an expand ...
 await call('/api/v9/upload/chunk', {id: 'u', offset: 0});
 await call('/api/v9/upload/finish', {id: 'u'});
 await call('/api/projects/p/stage3/planning/inspect', {request_sha256: 'x'});
 assert.equal(h.fetchCalls.length, 3);
 assert.equal(h.errors.length, 0);
 await assert.rejects(call('/api/v9/upload/start', {name: 'f'}), /v1-write-without-card-gate/, 'a new write is still judged');
 await assert.rejects(call('/api/projects/p/stage3/planning/decide', {a: 1}), /v1-write-without-card-gate/);
});

test('a form is judged by its marked submit button (the click is followed by a submit event on the form)', async () => {
 const h = harness();
 const form = h.control('form', {}, {card: true, kids: [{attrs: {'data-v1-write': ''}}]});
 h.fire(h.control('button', {'data-v1-write': ''}, {card: true, type: 'submit'}));
 h.fire(form, 'submit');
 await h.write();
 assert.equal(h.fetchCalls.length, 1);
 assert.equal(h.errors.length, 0);
 const bare = harness();
 bare.fire(bare.control('form', {}, {card: true, kids: [{attrs: {}}]}), 'submit');
 await assert.rejects(bare.write(), /v1-write-without-card-gate/, 'a form without a marked control is still refused');
});
