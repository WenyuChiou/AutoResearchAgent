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
 const handlers = [], fetchCalls = [], errors = [], warnings = [], notices = [], cards = [];
 const clock = {now: 1000000};
 const context = vm.createContext({apps: [{lang}], console: {warn: (...a) => { if (String(a[0]).startsWith('v1: write request')) warnings.push(a.join(' ')); }, error: (...a) => errors.push(a.join(' '))},
  document: {createElement: () => ({attrs: {}, setAttribute(n, v) { this.attrs[n] = v; }, textContent: ''})},
  v1Notice: (text, recover, guard) => { notices.push(text); notices.guardFlag = guard; },
  window: {addEventListener: (type, fn) => handlers.push({type, fn}), RESEARCH_PROJECTS: {credential: 'c'}},
  Date: {now: () => clock.now}, JSON, Error, Promise,
  fetch: async (url, init) => { fetchCalls.push({url, method: init.method}); return {ok: true, json: async () => ({})}; }});
 vm.runInContext(TEXT, context);
 vm.runInContext(LIVE_REQUEST, context);
 const control = (tag, attrs = {}, {card = false, type, kids} = {}) => {
  const cardEl = {dataset: {}, note: null, querySelector: () => cardEl.note, insertBefore(node) { cardEl.note = node; }, firstChild: null};
  if (card) cards.push(cardEl);
  const self = {tagName: tag.toUpperCase(), type, attrs, dataset: {},
   hasAttribute: name => Object.hasOwn(attrs, name), getAttributeNames: () => Object.keys(attrs),
   querySelector: selector => selector === '[data-v1-write]' && (kids || []).some(k => Object.hasOwn(k.attrs, 'data-v1-write')) ? kids[0] : null,
   closest(selector) {
    if (selector === 'button, input, form, select, textarea') return self;
    if (selector === '[data-v1-write]') return Object.hasOwn(attrs, 'data-v1-write') ? self : null;
    if (selector === '[data-v1-card]') return null;
    if (selector === 'section') return card ? cardEl : null;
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
 return {context, errors, warnings, notices, cards, fetchCalls, clock, control, fire, write};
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
 assert.ok(/async function liveRequest\(path,body,trigger\)\{\n if\(body&&typeof v1WriteGuard==='function'\)v1WriteGuard\(/.test(runtime), 'liveRequest');
 assert.ok(/async function wikiChatPost\(route, body, trigger\) \{\n if \(typeof v1WriteGuard === 'function'\) v1WriteGuard\(/.test(read('wiki-chat.js')), 'chat POST');
 assert.ok(/v1WriteGuard\('stage1-run-grant', trigger\);\n  const response = await fetch\(projectPath\(ref, 'stage1-run-grant'\), \{method: 'POST'/.test(read('wiki-stage1-grant.js')), 'run permit POST');
 assert.ok(/async function ncRequest\(path,body,trigger\)\{\n if\(body&&typeof v1WriteGuard==='function'\)v1WriteGuard\(/.test(read('renderer/src/native-case-ui.js')), 'native case POST');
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

// ---------- zh never refuses; en and tw refuse with a visible note; an explicit control beats the clock ----------
test('zh: an unmarked control never blocks a request, right after the click or long after it; one warning per trigger', async () => {
 const h = harness('zh');
 h.fire(h.control('button', {'data-fake-post': ''}, {card: true}));
 await h.write(); // right away
 h.clock.now += 9000;
 await h.write(); // long after
 h.fire(h.control('button', {'data-fake-post': ''}, {card: true}));
 await h.write(); // the same trigger point again
 assert.equal(h.fetchCalls.length, 3);
 assert.equal(h.errors.length, 0);
 assert.equal(h.warnings.length, 1, 'warned once for this trigger point');
 assert.equal(h.context.apps[0].v1GuardNote, undefined, 'zh shows nothing');
 assert.equal(h.cards.filter(c => c.note).length, 0, 'zh shows nothing on the page');
});

for (const lang of ['en', 'tw']) {
 test(`${lang}: an unmarked control is refused and the page says so in ${lang === 'en' ? 'English' : 'Traditional Chinese'}`, async () => {
  const h = harness(lang);
  const button = h.control('button', {'data-fake-post': ''}, {card: true});
  button.innerText = lang === 'en' ? 'Send now' : '立即送出';
  h.fire(button);
  await assert.rejects(h.write(), /v1-write-without-card-gate/);
  assert.equal(h.fetchCalls.length, 0);
  const note = h.context.apps[0].v1GuardNote?.text;
  assert.ok(note, 'the note is kept in the render state (apps[0].v1GuardNote), drawn after every render');
  assert.ok(note.includes(button.innerText), 'it names the step that was stopped');
  assert.ok(lang === 'en' ? /Simplified Chinese/.test(note) : /簡體中文/.test(note), 'it says what to do');
  assert.ok(!/⁠/.test(note) && !/[一-鿿]{3}/.test(lang === 'en' ? note : ''), 'a real translation, not the fallback');
  assert.equal(h.context.apps[0].v1GuardNote.lang, lang, 'it is tied to the language, so a change of language clears it');
  // no card at all: the page-level notice is used
  const bare = harness(lang);
  bare.fire(bare.control('button', {'data-fake-post': ''}, {card: false}));
  await assert.rejects(bare.write(), /v1-write-without-card-gate/);
  assert.ok(bare.context.apps[0].v1GuardNote && !/⁠/.test(bare.context.apps[0].v1GuardNote.text));
 });
}

test('an explicit control is judged by itself, with no time window', async () => {
 const h = harness('en');
 const call = (control) => vm.runInContext('liveRequest', h.context)('/api/projects/p/x', {a: 1}, control);
 const marked = h.control('button', {'data-v1-write': ''}, {card: true});
 const bare = h.control('button', {'data-fake-post': ''}, {card: true});
 h.fire(bare); // the last click is an unmarked one
 h.clock.now += 120000; // two minutes later the window is long over
 await call(marked); // an explicit marked control passes
 assert.equal(h.fetchCalls.length, 1);
 await assert.rejects(call(bare), /v1-write-without-card-gate/, 'an explicit unmarked control is refused, even two minutes later');
 assert.equal(h.fetchCalls.length, 1);
});

test('a trigger taken at the start of a handler still judges a request sent minutes later', async () => {
 const h = harness('en');
 const T = () => vm.runInContext('v1Trigger', h.context)();
 h.fire(h.control('button', {'data-v1-write': ''}, {card: true}));
 const trigger = T();
 assert.ok(trigger);
 h.fire(h.control('button', {'data-fake-post': ''}, {card: true})); // the user clicks something unmarked while the model runs
 h.clock.now += 270000; // 4.5 minutes
 await vm.runInContext('liveRequest', h.context)('/api/projects/p/x', {a: 1}, trigger);
 assert.equal(h.fetchCalls.length, 1, 'the marked control that started the write decides');
 h.clock.now += 5000;
 assert.equal(T(), null, 'no trigger long after a click');
});

test('the entry functions of the page take the trigger on their first line and pass it on', () => {
 const need = {
  'renderer/src/runtime.js': [/async function livePost\(tail,body,ref=rt\.ref\)\{\n const trigger=\(typeof v1Trigger==='function'\?v1Trigger\(\):null\);/, /liveRequest\(path,pending\.body,trigger\)/],
  'wiki-chat.js': [/async function wikiChatSend\(app\) \{\n const trigger = /, /async function wikiChatAnswer\(app, turnId\) \{\n const trigger = /, /async function wikiChatSimple\(app, route, turnId, done\) \{\n const trigger = /, /wikiChatPost\(route, \{turn_id:turnId\}, trigger\)/],
  'wiki-stage1-grant.js': [/async function wsgSubmit\(\) \{\n const trigger = /],
  'wiki-stage1-ops.js': [/async function wsAdvance\(\) \{\n const trigger = /, /confirmed:true\}, trigger\)/],
  'wiki-stage3-decision.js': [/async function wikiS3DecSave\(app\) \{\n const trigger = /, /body, trigger\)/],
  'wiki-stage3-plan-request.js': [/async function wikiS3PlanAction\(app, act\) \{\n const trigger = /, /body, trigger\)/],
  'stage2_display.js': [/async function wikiStage2Load\(state, submit\) \{\n const trigger = /, /undefined, trigger\)/],
  'v9-stage-connections.js': [/async function v9ReconnectStage\(view\) \{\n  const trigger=/, /async function v9RegisterStage\(view, action\) \{\n  const trigger=/, /connections'\),body,trigger\)/, /liveRequest\(pending\.path,body,trigger\)/],
  'v9-stage3-materials.js': [/async function v95MaterialUpload\(app\)\{\n const trigger=/, /restart_aborted:true\},trigger\)/, /expected_generation:item\.upload_attempt\|\|1\},control\)/],
  'renderer/src/control-intent.js': [/async function liveRetirementStart\(jobRef,userInput,confirmed\)\{\n const trigger=/, /record\.intent\.body,trigger\)/],
  'v9-stage3-feedback.js': [/async function v94fSend\(app,retry=false\)\{\n const trigger=/, /operation\.body\)\),trigger\)/],
  'renderer/src/native-case-ui.js': [/const trigger=\(typeof v1Trigger==='function'\?v1Trigger\(\):null\);\n const c=ncCase\(\)/, /confirmed:true\},trigger\)/]
 };
 for (const [file, patterns] of Object.entries(need)) for (const re of patterns) assert.match(read(file), re, file + ' ' + re);
});

test('no timer or poll sends a write (so no write is started without a click)', () => {
 // The timers in the page: chat poll (wikiChatLoad), native case refresh, the refresh interval. All of them only read.
 const chat = read('wiki-chat.js'), nc = read('renderer/src/native-case-ui.js');
 assert.match(chat, /ctl\.pollTimer = setTimeout\(\(\) => \{ if \(key === ctl\.key && wikiChatShouldPoll\(app, ctl, ctl\.state\)\) wikiChatLoad\(app\); \}/);
 assert.match(nc, /nc\.timer=setTimeout\(\(\)=>ncRefresh/);
 assert.doesNotMatch(runtime.slice(runtime.indexOf('setInterval(()=>{if(document.hidden')), /^[^\n]*liveRequest\([^)]*,\s*\{/m);
 assert.equal((chat.match(/wikiChatPost\(/g) || []).length, 5, 'only the five click entries (def + send, answer x2, simple)');
});
