// Follow-ups to the refresh-policy review (review-v1-refresh-policy-1129, 「复核 98f83de2」):
//   R2-P2-1  F5 while a hold record is valid: the page's first read (the project list) is held. The page must still be live and show the
//            hold bar with 「现在查看」, from a blank page (rt.meta not set beforehand).
//   R2-P2-2  answering Codex during a hold (chat/answer, models/native/answer) is refused at the gate: the page says it was not sent and
//            why, and keeps what the researcher typed.
//   P3       the gate learns that a read was asked for by the researcher from the call itself (liveRefresh(ref, {user: true}),
//            liveRequest(..., {user: true})), not from a time window after a click.
// The page's own code runs against a fake service and a clock the test moves by hand (v1_feedback_harness.cjs). No network.
'use strict';
const assert = require('node:assert/strict');
const test = require('node:test');
const {build, read, slice} = require('./v1_feedback_harness.cjs');

const strip = html => html.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ');
const holdRecord = (h, ms = 60000) => h.run(`realHolds.set('k', {ref: 'p', kind: 'source', until: Date.now() + ${ms}, estimated: false, origin: 'dispatch', afterRead: false}); realHoldsSave()`);
const tick = async (h, ms = 0) => { h.clock.now += ms; h.run('liveAutoRefreshTick')(); await h.settle(); };

// a blank page: no meta, no project, no list; then the page's own first read (runtime.js liveBoot)
function blank() {
 const h = build();
 holdRecord(h);
 const runtime = read('renderer/src/runtime.js');
 Object.assign(h.context, {location: {hash: ''}, liveSavedProject: () => null, liveRecover: async () => {}});
 h.run(slice(runtime, 'function liveBoot(', '\nliveBoot();'));
 h.run('rt.meta = null; rt.overview = null; rt.list = []; rt.ref = null;');
 h.fetchLog.length = 0;
 return h;
}

test('R2-P2-1: F5 with a valid hold record and no meta yet: the page becomes live and draws the hold bar with 「现在查看」, in three languages', async () => {
 const h = blank();
 assert.equal(h.run('liveReal()'), false, 'blank page');
 await h.run('liveBoot()'); await h.settle();
 assert.equal(h.fetchLog.filter(r => r.url === '/api/projects').length, 0, 'the list read was held');
 assert.equal(h.rt.bootHeld, true);
 assert.equal(h.rt.meta?.kind, 'V7RuntimeConfiguration', 'the static meta read was applied even though the list was held');
 assert.equal(h.run('liveReal()'), true, 'so the page is live (it used to look like a Host with no projects)');
 const bar = h.context.realHoldBar();
 assert.match(bar, /data-ws-boot-held/);
 assert.match(strip(bar), /有取源\/阅读在进行，已暂停读取，预计 \d+ 秒后恢复/);
 assert.match(bar, /<button type="button" class="hs-button " data-v1-write data-live-action="refresh" >现在查看<\/button>/);
 // greying the writes during the hold leaves the look-now / refresh buttons usable (they only ask)
 const look = {disabled: false, dataset: {}, matches: s => s === '[data-live-action="refresh"]'}, other = {disabled: false, dataset: {}, matches: () => false};
 h.app.el = {querySelector: () => null, querySelectorAll: s => s === '[data-v1-write]' ? [look, other] : []};
 h.context.realGrayWrites(h.app);
 assert.equal(look.disabled, false, 'look now stays clickable');
 assert.equal(other.disabled, true);
 assert.match(bar, /data-ws-hold-until="\d+"/, 'the seconds count down');
 h.app.lang = 'en';
 assert.match(strip(h.context.realHoldBar()), /A source fetch or reading is running; reading is paused and resumes in about \d+ seconds Look now/);
 h.app.lang = 'tw';
 assert.match(strip(h.context.realHoldBar()), /有取得來源／閱讀在進行，已暫停讀取，預計 \d+ 秒後恢復 現在查看/);
 h.app.lang = 'zh';
 // the page's render mounts the bar without a project
 let mounted = '';
 h.app.el = {querySelector: () => null, querySelectorAll: () => [], insertAdjacentHTML: (where, html) => { mounted += html; }};
 h.context.render(h.app);
 assert.match(mounted, /data-ws-boot-held/, 'render puts the bar on the page');
 // 「现在查看」 asks first; on yes the held first read runs
 await h.run('realRefreshByHand')(); await h.settle();
 assert.equal(h.rt.refreshConfirm, true);
 assert.match(h.context.realHoldBar(), /data-ws-refresh-confirm-box/);
 assert.equal(h.fetchLog.filter(r => r.url === '/api/projects').length, 0, 'the click only asks');
 await h.click(h.control({'data-ws-refresh-confirm': 'yes'})); await h.settle();
 assert.equal(h.fetchLog.filter(r => r.url === '/api/projects').length, 1, 'confirmed: the first read runs');
 assert.equal(h.rt.bootHeld, false);
});
test('R2-P2-1: the sidebar and the home table say the list is waiting, not that there are no projects', () => {
 const v1 = read('wiki-v1.js'), home = read('wiki-home.js'), text = read('wiki-v1-text.js');
 assert.match(v1, /if \(rt\.bootHeld && !rt\.list\.length\) return `<div class="v1-menu"><p>\$\{v1t\('取源\/阅读进行中，项目列表暂缓读取'\)\}/);
 assert.match(home, /\$\{rt\.bootHeld \? v1t\('取源\/阅读进行中，项目列表暂缓读取'\) : ready \?/);
 assert.match(text, /"取源\/阅读进行中，项目列表暂缓读取": \{en:"A source fetch or reading is running; the project list is read when it has finished", tw:"取得來源／閱讀進行中，專案列表暫緩讀取"\}/);
});

// ---------- R2-P2-2: answers ----------
function chat(h) {
 const src = read('wiki-chat.js');
 const ctl = {key: 'k', answers: {'t1|q1': 'my careful answer'}, state: {turns: [{id: 't1', pending: {id: 'r1', sha256: 's', kind: 'request-user-input', questions: [{id: 'q1'}]}}]}, notice: null, sending: false};
 Object.assign(h.context, {wikiChatCtl: () => ctl, wikiChatPaint() {}, wikiChatLoad() {}, wikiChatHeaders: () => ({}), wikiChatAnswerBytes: 4096});
 h.run(slice(src, 'function wikiChatBytes(', '\n'));
 h.run(slice(src, 'function wikiChatTurns(', '\n'));
 h.run(slice(src, 'async function wikiChatPost(', 'async function wikiChatSend('));
 h.run(slice(src, 'async function wikiChatAnswer(', 'async function wikiChatSimple('));
 return ctl;
}
test('R2-P2-2: a Codex answer (chat/answer) held at the gate says it was not sent and why, in three languages; the typed answer stays', async () => {
 for (const [lang, say] of [['zh', '没有发出：取源/阅读正在进行，结束后再答复'], ['en', 'Not sent: a source fetch or reading is running; answer when it has finished'], ['tw', '沒有發出：取得來源／閱讀正在進行，結束後再答覆']]) {
  const h = build({lang});
  holdRecord(h);
  const ctl = chat(h);
  await h.run('wikiChatAnswer')(h.app, 't1'); await h.settle();
  assert.equal(h.fetchLog.filter(r => r.url === '/api/v9/chat/answer').length, 0, 'not sent');
  assert.equal(ctl.notice.text, say, lang);
  assert.doesNotMatch(ctl.notice.text, /还没确认|not confirmed/, 'not worded as an unknown result');
  assert.equal(ctl.answers['t1|q1'], 'my careful answer', 'the answer is kept');
  assert.equal(ctl.state.turns[0].pending.answer, undefined, 'the request still waits for an answer');
  // declining is an answer too
  ctl.notice = null;
  await h.run('wikiChatDecline')(h.app, 't1'); await h.settle();
  assert.equal(ctl.notice.text, say);
 }
});
test('R2-P2-2: a native answer (models/native/answer) during a hold is not sent, says why in three languages, and keeps the typed text across a repaint', async () => {
 const h = build();
 h.run('const rx = v => esc(v == null ? "Unknown" : String(v));');
 h.run(slice(read('renderer/src/runtime.js'), 'function liveNativeDraft(', '\nstage1=app=>'));
 await h.run('liveRefresh')('p'); h.fetchLog.length = 0;
 holdRecord(h);
 const view = {requests: [{status: 'pending', method: 'item/tool/requestUserInput', payload: {questions: [{id: 'q', question: 'Which file?'}]}}]};
 const form = {querySelectorAll: () => [{value: 'the second one <b>'}]};
 h.context.liveNativeDraft(form, 0);
 await h.run('livePost')('models/native/answer', {request_ref: 'r', result: {answers: {}}}); await h.settle();
 assert.equal(h.fetchLog.filter(r => r.method === 'POST').length, 0, 'not sent');
 assert.equal(h.rt.nativeHeld, true);
 let html = h.context.liveNative(view);
 assert.match(strip(html), /没有发出：取源\/阅读正在进行，结束后再答复/);
 assert.match(html, /<textarea data-live-answer="0" rows="2">the second one &lt;b&gt;<\/textarea>/, 'the typed answer is drawn again (escaped)');
 h.app.lang = 'en'; assert.match(strip(h.context.liveNative(view)), /Not sent: a source fetch or reading is running; answer when it has finished/);
 h.app.lang = 'tw'; assert.match(strip(h.context.liveNative(view)), /沒有發出：取得來源／閱讀正在進行，結束後再答覆/);
 h.app.lang = 'zh';
 // after the hold the answer goes out, and then the kept text is dropped
 h.run('realHolds.clear(); realHoldsSave()');
 await h.run('livePost')('models/native/answer', {request_ref: 'r', result: {answers: {}}}); await h.settle();
 assert.equal(h.fetchLog.filter(r => r.method === 'POST' && r.url.endsWith('/models/native/answer')).length, 1);
 assert.equal(h.rt.nativeHeld, false);
 assert.equal(h.rt.nativeDraft, null);
 html = h.context.liveNative(view);
 assert.doesNotMatch(html, /data-live-native-held/);
});

// ---------- P3: who asked for a read ----------
test('P3: liveRefresh(ref, {user: true}) asks, a plain liveRefresh only notes; the time window after a click is gone', async () => {
 const h = build();
 await h.run('liveRefresh')('p');
 holdRecord(h);
 await h.click(h.control({'data-some-button': ''}));
 await h.run('liveRefresh')('p'); await h.settle();
 assert.ok(!h.rt.refreshConfirm, 'a refresh the page started right after an unrelated click opens no dialog');
 assert.equal(h.rt.autoReadHeld, true);
 await h.run('liveRefresh')('p', {user: true}); await h.settle();
 assert.equal(h.rt.refreshConfirm, true, 'a refresh the researcher asked for asks');
 const g = build();
 holdRecord(g);
 await assert.rejects(g.run('realAsUser(() => fetch("/api/projects/p/history"))'), /read-held-by-long-job/); await g.settle();
 assert.equal(g.rt.refreshConfirm, true, 'a read made inside realAsUser asks');
 assert.doesNotMatch(read('renderer/src/real-gate.js'), /REAL_USER_INTENT_MS|realUserIntentUntil/);
 for (const [file, needle] of [['wiki-home.js', "await liveRefresh(ref, {user:true});"], ['wiki-home.js', "liveRefresh(null, {list:true, user:true})"],
  ['renderer/src/runtime.js', "liveSelectProject(e.target.value,null,{user:true})"], ['renderer/src/real-runtime.js', "return restore?get():realAsUser(get);"], ['renderer/src/real-runtime.js', "page=await realAsUser(()=>liveRequest("]]) assert.ok(read(file).includes(needle), file + ': ' + needle);
});
