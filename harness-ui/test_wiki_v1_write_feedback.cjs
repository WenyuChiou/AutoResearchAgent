// "Clicked, nothing happened" (gaps 9, 13, 15, 18): every write action has three visible states next to its button.
//   sent   - the button is disabled and says 正在提交，请稍等; after 10 seconds it also says the service is busy;
//   done   - what was saved, with the value the service read back where there is one;
//   failed - the service's reason in plain words, what to do next, the raw code in the technical details.
// A click that sends nothing (the page is busy or reading, a disabled button, no offer from the service, a language the
// card cannot explain) says so too. The page's own code runs against a fake service (v1_feedback_harness.cjs); no network.
'use strict';
const assert = require('node:assert/strict');
const test = require('node:test');
const {build, slice, read, sha} = require('./v1_feedback_harness.cjs');

const SCREEN = 'data-v7-workflow="screen"';
const strip = html => html.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ');
const current = h => { h.rt.paperDetail = {row: {work_id: 'w1'}, binding: {ledger_state_sha256: h.rt.overview.stage1.ledger.state_sha256}, project_ref: 'p', input_version: 1, brief_sha256: sha('b')}; };
const fields = (h, decision = 'include', note = 'because') => { h.documentStub.querySelector = selector => selector === '[data-v7-screen]' ? {value: decision} : selector === '[data-v7-screen-note]' ? {value: note} : selector === '[data-real-plan]' ? {value: h.planText} : null; };
const button = (h, attrs) => h.control({'data-v1-write': '', ...attrs});
async function loaded(options) {
 const h = build(options);
 await h.run('liveRefresh')('p');
 h.fetchLog.length = 0;
 return h;
}
const card = (h, attrs, reason = '') => h.context.wsBtn('x', attrs, reason);

test('sent: the button is disabled and says so; after 10 seconds it says the service is busy; then what was saved, read back', async () => {
 const h = await loaded();
 current(h); fields(h, 'include');
 h.server.hold = true;
 const clicked = h.click(button(h, {'data-v7-workflow': 'screen'}));
 await h.settle();
 assert.equal(h.rt.busy, true);
 assert.equal(h.rt.act.state, 'busy');
 let html = card(h, SCREEN, h.context.wsLock());
 assert.match(html, /disabled/);
 assert.equal((strip(html).match(/正在提交，请稍等/g) || []).length, 1, 'said once, not twice');
 assert.doesNotMatch(strip(html), /服务较忙/, 'not yet');
 assert.equal(h.timers.length, 1);
 assert.equal(h.timers[0].ms, 10000, 'the busy-service note comes after 10 seconds');
 h.fireTimers();
 html = card(h, SCREEN, h.context.wsLock());
 assert.match(strip(html), /正在提交，请稍等 服务较忙，仍在等待。请不要重复点/);
 h.server.held.splice(0).forEach(release => release());
 await clicked; await h.settle();
 assert.equal(h.rt.busy, false);
 assert.equal(h.rt.act.state, 'done');
 html = card(h, SCREEN, '');
 assert.match(strip(html), /已保存：纳入（服务读回的也是这个）/);
 assert.doesNotMatch(html, /disabled/, 'the button is usable again');
 h.fireTimers();
 assert.equal(h.rt.act.state, 'done', 'a timer that fires late does not bring the waiting note back');
});

test('done shows the value the service read back, and says so when it differs from what was chosen', async () => {
 const h = await loaded();
 current(h); fields(h, 'include');
 h.server.override = (url, init) => { if (url.endsWith('/stage1/screen') && init.method === 'POST') { h.server.papers[0].status = 'exclude'; h.server.ledger = sha('d'); return {status: 200, body: {}}; } };
 await h.click(button(h, {'data-v7-workflow': 'screen'}));
 await h.settle();
 assert.match(strip(card(h, SCREEN)), /已保存，但服务读回的是「排除」，和你选的「纳入」不同，请核对/);
 h.app.lang = 'en';
 assert.match(strip(card(h, SCREEN)), /Saved, but the service read back .Excluded., not the .Included. you chose/);
});

test('failed (gap 15): a refused source read says why, in words, with the next step and the raw code', async () => {
 const h = await loaded();
 current(h);
 h.rt.paperDetail.row.work_id = 'w1';
 h.server.override = url => url.includes('/stage1/sources/works/') ? {status: 409, body: {error: 'project-source-consent-required'}} : undefined;
 await h.click(button(h, {'data-v7-workflow': 'source-preview'}));
 await h.settle();
 assert.equal(h.rt.act.state, 'fail');
 const html = card(h, 'data-v7-workflow="source-preview"');
 assert.match(strip(html), /这个课题保存范围时没有同意读取公开来源，所以不能取源；范围版本目前不能修改（需要后台）/);
 assert.match(strip(html), /下一步：要继续取源，需要后台修改范围，或新建一个课题并把两项同意都勾上/);
 assert.match(html, /<code>project-source-consent-required<\/code>/);
 h.app.lang = 'en';
 assert.match(strip(card(h, 'data-v7-workflow="source-preview"')), /reading public sources was not consented to, so sources cannot be fetched.*backend/);
 h.app.lang = 'tw';
 assert.match(strip(card(h, 'data-v7-workflow="source-preview"')), /沒有同意讀取公開來源，所以不能取得來源/);
});

test('failed (gap 18): a compile refusal shows the service text, says validation reports one item at a time, and keeps the code', async () => {
 const h = await loaded();
 const code = "coverage-schema:Proposal: 'tool_selection' does not match '^[a-z][a-z0-9-]*$'";
 h.planText = '{"a":1}';
 fields(h);
 h.rt.planDraft = {ref: 'p', input_version: 1, revision: 1, brief_sha256: sha('b'), mode: 'saved-model-output', text: ''};
 h.server.override = (url, init) => url.endsWith('/compile') && init.method === 'POST' ? {status: 409, body: {error: code}} : undefined;
 await h.click(button(h, {'data-real-action': 'compile-plan'}));
 await h.settle();
 assert.equal(h.rt.act.state, 'fail');
 const html = card(h, 'data-real-action="compile-plan"');
 assert.ok(strip(html).includes("修订没有通过校验。服务给的原文：" + code), 'the service text is shown as given');
 assert.match(strip(html), /校验每次只报第一个不合格项，改好这一处后可能还会露出下一处/);
 assert.match(strip(html), /下一步：按原文改好，再点一次「校验并保存修订」/);
 assert.ok(html.includes('<code>' + code.replace(/&/g, '&amp;') + '</code>'), 'the raw code is in the technical details');
 h.app.lang = 'en';
 assert.match(strip(card(h, 'data-real-action="compile-plan"')), /Validation reports only the first problem each time/);
 // text that is not even JSON is refused on the page, and says so
 h.planText = '{not json';
 h.rt.act = null;
 await h.click(button(h, {'data-real-action': 'compile-plan'}));
 assert.equal(h.rt.act.state, 'not-sent');
 assert.equal(h.rt.act.why, 'invalid');
});

test('a query execution is answered whatever happens: sent and saved, or not sent with the reason', async () => {
 const h = await loaded();
 const QUERY = 'data-real-action="query-execute"';
 h.rt.overview.stage1.query_execution = {query_offer: {offer_ref: 'o', offer_sha256: sha('9')}};
 await h.click(button(h, {'data-real-action': 'query-execute'}));
 await h.settle();
 assert.equal(h.fetchLog.filter(call => call.method === 'POST').length, 1);
 assert.equal(h.rt.act.state, 'done');
 assert.match(strip(card(h, QUERY)), /已提交：执行当前查询。服务已接受/);
 // the service gave no offer: the click used to return without a word
 h.rt.overview.stage1.query_execution = {query_offer: null};
 h.fetchLog.length = 0;
 await h.click(button(h, {'data-real-action': 'query-execute'}));
 assert.equal(h.fetchLog.length, 0);
 assert.equal(h.rt.act.state, 'not-sent');
 assert.match(strip(card(h, QUERY)), /这次点击没有发出：服务当时没有给出这个操作 下一步：先点「刷新进度」/);
});

test('gap 9: a click while the page is reading or saving sends nothing, and the page says so (it used to return silently)', async () => {
 const h = await loaded();
 const QUERY = 'data-real-action="query-execute"';
 h.rt.overview.stage1.query_execution = {query_offer: {offer_ref: 'o', offer_sha256: sha('9')}};
 h.rt.loading = true; // the 10-second refresh while a query runs keeps the page in this state for seconds, and up to 30 s on a busy host
 await h.click(button(h, {'data-real-action': 'query-execute'}));
 assert.equal(h.fetchLog.length, 0, 'nothing was sent');
 assert.equal(h.rt.act.state, 'not-sent');
 assert.equal(h.rt.act.why, 'locked');
 assert.match(strip(card(h, QUERY, h.context.wsLock())), /这次点击没有发出：正在读取保存记录 下一步：读完（几秒到几十秒）后再点一次/);
 h.rt.loading = false;
 assert.match(strip(card(h, QUERY, '')), /刚才那次点击没有发出。页面已经读完，现在可以再点一次/);
 // the same for a workflow button (screening) while a save is running
 const g = await loaded();
 current(g); fields(g);
 g.rt.busy = true;
 await g.click(button(g, {'data-v7-workflow': 'screen'}));
 assert.equal(g.rt.act.state, 'not-sent');
 assert.equal(g.fetchLog.length, 0);
 // and a paper record that is no longer current
 const k = await loaded();
 fields(k);
 await k.click(button(k, {'data-v7-workflow': 'screen'}));
 assert.equal(k.rt.act.why, 'record-not-current');
});

test('gap 9: a click on a disabled button is caught by its wrapper and answered with the reason', async () => {
 const h = await loaded();
 h.run('const wsOpsActive = () => true;');
 h.run(slice(read('wiki-stage1-ops.js'), '// A disabled button swallows the click', "document.addEventListener('toggle'"));
 const disabled = h.control({'data-v1-write': '', 'data-real-action': 'query-execute'}, {disabled: true});
 const wrap = {tagName: 'SPAN', closest: selector => selector === '.ws-btn' ? wrap : null, querySelector: selector => selector === 'button[data-v1-write]' ? disabled : selector === '.ws-why' ? {textContent: '现在还不能做这一步：服务当时没有给出这个操作'} : null};
 await h.click(wrap);
 assert.equal(h.rt.act.state, 'not-sent');
 assert.equal(h.rt.act.id, 'real-action=query-execute');
 assert.match(strip(card(h, 'data-real-action="query-execute"', '现在还不能做这一步：服务当时没有给出这个操作')), /这次点击没有发出：现在还不能做这一步：服务当时没有给出这个操作/);
 // once the reason is gone (the service gave the offer), the old answer no longer says the button is blocked
 assert.match(strip(card(h, 'data-real-action="query-execute"', '')), /刚才那次点击没有发出。页面已经读完，现在可以再点一次/);
 assert.doesNotMatch(strip(card(h, 'data-real-action="query-execute"', '')), /现在还不能做这一步/);
 // a click on the button's own reason text, or on a button that is not disabled, is not answered this way
 h.rt.act = null;
 await h.click(h.control({}, {closest: selector => selector === '.ws-btn' ? wrap : null}));
 assert.equal(h.rt.act, null);
 disabled.disabled = false;
 await h.click(wrap);
 assert.equal(h.rt.act, null);
});

test('a request the language gate stopped is shown as not sent', async () => {
 const h = await loaded();
 h.app.lang = 'en';
 h.rt.overview.stage1.query_execution = {query_offer: {offer_ref: 'o', offer_sha256: sha('9')}};
 const bare = {marked: false, hasCard: false, control: h.control({'data-fake-post': ''}), text: 'Run', label: 'button data-fake-post', at: Date.now()};
 h.run('v1Last = null;');
 h.context.__bare = bare;
 h.run('v1Last = __bare;');
 await h.click(h.control({'data-fake-post': ''}));
 h.run('v1Last = __bare;');
 await h.context.livePost('stage1/query-execute', {x: 1});
 assert.equal(h.fetchLog.filter(call => call.method === 'POST').length, 0, 'nothing was sent');
 assert.equal(h.rt.act.state, 'not-sent');
 assert.equal(h.rt.act.why, 'guard');
});

test('every state reads in English and Traditional Chinese without falling back to Simplified Chinese', async () => {
 const states = [
  {state: 'busy', slow: false}, {state: 'busy', slow: true},
  {state: 'done', tail: 'stage1/screen', decision: 'include'}, {state: 'done', tail: 'stage1/query-execute'}, {state: 'done', tail: 'compile'}, {state: 'done', tail: 'confirm'},
  {state: 'done', tail: 'stage1/sources/works'}, {state: 'done', tail: 'x', note: 'overview-timeout'},
  ...['refused', 'submit', 'read', 'not-sent'].map(kind => ({state: 'fail', kind, code: 'HTTP 500'})),
  ...['project-source-consent-required', 'stage1-library-ledger-state-stale', 'stage1-ledger-state-stale', 'model-permit-expired', 'model-permit-call-budget-exhausted',
   'query-permit-budget-or-expiry', 'query-unreconciled-action', 'origin-or-host-rejected', 'credential-rejected', 'stage1-screening-decision-invalid',
   'stage1-screening-work-unavailable', 'project-query-snapshot-semantics-differ', 'stage1-run-grant-expired', "coverage-schema:Proposal: 'x' does not match", 'saved-view-readonly']
   .map(code => ({state: 'fail', kind: 'refused', code})),
  ...['locked', 'offer-missing', 'record-not-current', 'reason-required', 'invalid', 'guard', 'blocked'].map(why => ({state: 'not-sent', why, detail: why === 'blocked' ? '现在不能做这一步' : 'x'}))
 ];
 for (const lang of ['en', 'tw']) {
  const h = await loaded({lang});
  h.rt.library = {rows: []};
  for (const state of states) {
   h.rt.act = {id: 'v7-workflow=screen', ref: 'p', tail: 'stage1/screen', ...state};
   if (state.why === 'locked') h.rt.loading = true;
   const html = card(h, SCREEN);
   h.rt.loading = false;
   const text = strip(html.replace(/<code>[^<]*<\/code>/g, ''));
   assert.ok(!html.includes('⁠'), `${lang} ${JSON.stringify(state)} has untranslated text: ${text}`);
   if (lang === 'en') assert.doesNotMatch(text.replace('现在不能做这一步', ''), /[一-鿿]/, `${JSON.stringify(state)}: ${text}`);
   assert.ok(/ws-act/.test(html), `${lang} ${JSON.stringify(state)} draws something`);
  }
 }
});

test('the feedback sits inside the button wrapper in the card, so the card gate and the write inventory still see one marked control', async () => {
 const h = await loaded();
 h.rt.act = {id: 'v7-workflow=screen', ref: 'p', tail: 'stage1/screen', state: 'done', decision: 'include'};
 const html = card(h, SCREEN);
 assert.match(html, /^<span class="ws-btn"><button type="button" class="hs-button " data-v1-write data-v7-workflow="screen"/);
 assert.equal((html.match(/<button/g) || []).length, 1);
 assert.equal((html.match(/data-v1-write/g) || []).length, 1);
 // another project's or another button's record is never drawn here
 h.rt.act.ref = 'other';
 assert.doesNotMatch(card(h, SCREEN), /ws-act/);
 h.rt.act.ref = 'p'; h.rt.act.id = 'real-action=query-execute';
 assert.doesNotMatch(card(h, SCREEN), /ws-act/);
});

test('gap 13: a screening decision with an empty reason is refused on the page with the reason in words (the service requires one, the label says so)', async () => {
 const h = await loaded();
 current(h); fields(h, 'include', '   ');
 await h.click(button(h, {'data-v7-workflow': 'screen'}));
 assert.equal(h.fetchLog.filter(call => call.method === 'POST').length, 0, 'nothing was sent');
 assert.equal(h.rt.act.state, 'not-sent');
 assert.equal(h.rt.act.why, 'invalid');
 assert.match(strip(card(h, SCREEN)), /这次点击没有发出|填的内容没通过检查：请填写完整文字/);
 // the same refusal from the service is explained too
 assert.match(strip(h.context.wsActText({state: 'fail', kind: 'refused', code: 'intake-text-required'})), /服务要求每个筛选决定都写一句理由.*写一句理由/);
 assert.match(read('wiki-stage1-ops.js'), /决定理由（必填/, 'the label no longer says the reason is optional');
});

test('a fold that holds the button stays open while the record of its click is shown (the source fold used to close on repaint and hide the reason)', async () => {
 const h = await loaded();
 h.run(require('node:fs').readFileSync(require('node:path').join(require('./v1_feedback_harness.cjs').ROOT, 'wiki-stage1-ops.js'), 'utf8').match(/function wsActShown[^\n]*\n/)[0]);
 h.rt.act = {id: 'v7-workflow=source-preview', ref: 'p', tail: 'stage1/sources/works', state: 'fail', code: 'project-source-consent-required', kind: 'refused'};
 assert.equal(h.context.wsActShown(['v7-workflow=source-preview']), true);
 h.rt.act.ref = 'other';
 assert.equal(h.context.wsActShown(['v7-workflow=source-preview']), false);
 assert.match(read('wiki-stage1-ops.js'), /class="ws-step" \$\{sourceKind === 'run' \|\| sourceKind === 'err' \|\| wsActShown\(/, 'the source fold asks');
});
