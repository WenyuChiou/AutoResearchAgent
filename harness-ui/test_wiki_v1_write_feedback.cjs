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
 h.server.override = (url, init) => { if (url.endsWith('/stage1/screen') && init.method === 'POST') { h.server.papers[0].status = 'exclude'; h.server.ledger = sha('d'); return {status: 200, body: {status: 'saved'}}; } };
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
 assert.match(strip(card(h, QUERY)), /已保存：执行当前查询已登记/);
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
 assert.match(strip(card(h, QUERY, h.context.wsLock())), /这次点击没有发出：正在读取保存记录/);
 h.rt.loading = false;
 assert.match(strip(card(h, QUERY, '')), /刚才那次点击没有发出，当时页面正在读取或保存/);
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
 assert.match(strip(card(h, 'data-real-action="query-execute"', '')), /刚才那次点击没有发出，当时这个按钮不能点/);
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

// ---------------------------------------------------------------- review of 5e47c3bd
const opsSource = () => read('wiki-stage1-ops.js');
const wrapperClick = (h, attrs, why = '正在提交，请稍等') => {
 const disabled = h.control({'data-v1-write': '', ...attrs}, {disabled: true});
 const wrap = {tagName: 'SPAN', closest: selector => selector === '.ws-btn' ? wrap : null, querySelector: selector => selector === 'button[data-v1-write]' ? disabled : selector === '.ws-why' ? {textContent: why} : null};
 return h.click(wrap);
};
const withWrapper = h => { h.run('const wsOpsActive = () => true;'); h.run(slice(opsSource(), '// A disabled button swallows the click', "document.addEventListener('toggle'")); };

test('P1: a click on a greyed button while a write is waiting does not replace its record; the write ends as saved, sent once', async () => {
 const h = await loaded();
 withWrapper(h);
 current(h); fields(h, 'include');
 h.server.hold = true;
 const clicked = h.click(button(h, {'data-v7-workflow': 'screen'}));
 await h.settle();
 const act = h.rt.act;
 assert.equal(act.state, 'busy');
 await wrapperClick(h, {'data-v7-workflow': 'screen'});            // the same greyed button again
 await wrapperClick(h, {'data-real-action': 'query-execute'});     // and another greyed button
 assert.equal(h.rt.act, act, 'the waiting record is still the one on the page');
 assert.equal(h.rt.act.state, 'busy');
 assert.equal(h.rt.act.again, 2, 'the extra clicks are only counted');
 assert.match(strip(card(h, SCREEN, h.context.wsLock())), /正在提交，请稍等.*刚才又点了一下，没有再发/);
 // the page repaints every 10 s while something runs: the record stays
 h.context.livePaint(); h.fireTimers();
 assert.equal(h.rt.act, act);
 h.server.held.splice(0).forEach(release => release());
 await clicked; await h.settle();
 assert.equal(h.rt.act.state, 'done');
 assert.doesNotMatch(strip(card(h, SCREEN, '')), /没有发出/);
 assert.match(strip(card(h, SCREEN, '')), /已保存：纳入/);
 assert.equal(h.fetchLog.filter(call => call.method === 'POST').length, 1, 'one POST');
 assert.equal(h.server.papers[0].status, 'include');
});
test('P1: when nothing is waiting, a click on a greyed button is still answered, without telling anyone to click again', async () => {
 const h = await loaded();
 withWrapper(h);
 await wrapperClick(h, {'data-real-action': 'query-execute'}, '现在还不能做这一步：服务当时没有给出这个操作');
 assert.equal(h.rt.act.state, 'not-sent');
 for (const lock of ['', '正在读取保存记录']) assert.doesNotMatch(strip(card(h, 'data-real-action="query-execute"', lock)), /再点一次|现在可以再点/);
});

test('P2-1: a paper read that a refresh overtook clears the loading note and says why', async () => {
 const h = await loaded();
 h.server.override = url => { if (url.includes('screening-detail')) h.rt.epoch++; return undefined; }; // a refresh starts while the read is out
 await h.click(h.control({'data-real-paper': '0'}));
 await h.settle();
 assert.equal(h.rt.paperLoading, null, 'the loading note is gone');
 assert.equal(h.rt.paperDetail, null);
 assert.equal(h.rt.paperError.code, 'paper-read-superseded');
 assert.match(strip(h.context.wsReadError(h.rt.paperError)), /页面在读取这篇论文的途中自动刷新了，这次读到的结果没有采用.*没有写入任何东西。 下一步：再点一次这篇论文/);
 h.app.lang = 'en';
 assert.doesNotMatch(strip(h.context.wsReadError(h.rt.paperError)).replace(/paper-read-superseded/g, ''), /[一-鿿]/);
});

// P2-2: what a 2xx answer says. Classification by response fields (real-runtime.js realOutcome); the table is in the report.
const answers = [
 ['saved receipt', {status: 'saved'}, 'confirmed'],
 ['completed job', {status: 'completed'}, 'confirmed'],
 ['running job', {status: 'running'}, 'accepted'],
 ['queued bootstrap', {status: 'saved', query_status: 'bootstrap-queued'}, 'accepted'],
 ['pending flag', {status: 'saved', pending: true}, 'accepted'],
 ['no status field at all', {}, 'accepted'],
 ['execution-unknown job', {status: 'execution-unknown'}, 'unknown'],
 ['dispatch-unobserved without commit', {status: 'execution-unknown', query_status: 'dispatch-unobserved'}, 'unknown'],
 ['result_unknown flag', {status: 'saved', result_unknown: true}, 'unknown']
];
for (const [name, answer, outcome] of answers) {
 test(`P2-2: a 2xx answer of "${name}" is shown as ${outcome}`, async () => {
  const h = await loaded();
  h.rt.overview.stage1.query_execution = {query_offer: {offer_ref: 'o', offer_sha256: sha('9')}};
  h.server.override = (url, init) => url.endsWith('/stage1/query-execute') && init.method === 'POST' ? {status: 200, body: answer} : undefined;
  await h.click(button(h, {'data-real-action': 'query-execute'}));
  await h.settle();
  assert.equal(h.rt.act.state, 'done');
  assert.equal(h.rt.act.outcome, outcome);
  const text = strip(card(h, 'data-real-action="query-execute"'));
  if (outcome === 'confirmed') assert.match(text, /已保存：执行当前查询已登记/);
  else if (outcome === 'accepted') assert.match(text, /已受理，结果待确认/);
  else assert.match(text, /结果未知：服务回应了，但没有确认结果/);
  if (outcome !== 'confirmed') assert.doesNotMatch(text, /已保存|服务已接受/, 'not worded as success');
  for (const lang of ['en', 'tw']) { h.app.lang = lang; assert.ok(!card(h, 'data-real-action="query-execute"').includes('⁠'), lang); }
 });
}
test('P2-2: an answer livePost could not tie to the request (rt.pending kept) is a result unknown, whatever the status code was', async () => {
 const h = await loaded();
 // citation expansion: livePost keeps rt.pending while the receipt cannot be tied to the request (liveReceiptBound is false in the harness)
 h.run("realActHintSet('real-action=query-execute')");
 await h.context.livePost('stage1/expansion-execute', {x: 1});
 assert.equal(h.rt.act.outcome, 'unknown');
});

test('P3: a read that was sent and then failed its binding check is a failed read, never "the click was not sent" or "invalid input"', async () => {
 const h = await loaded();
 current(h);
 h.server.override = url => url.includes('/stage1/sources/works/') ? {status: 200, body: {project_ref: 'p', document: {kind: 'wrong'}}} : undefined;
 await h.click(button(h, {'data-v7-workflow': 'source-preview'}));
 await h.settle();
 assert.equal(h.rt.act.state, 'fail');
 assert.equal(h.rt.act.kind, 'read');
 assert.doesNotMatch(strip(card(h, 'data-v7-workflow="source-preview"')), /没有发出|没通过检查/);
 // a read whose answer is dropped because the page moved on is a discarded read
 const g = await loaded();
 current(g);
 g.run('realRead = async () => false;');
 await g.click(button(g, {'data-v7-workflow': 'source-preview'}));
 assert.equal(g.rt.act.code, 'read-discarded');
 assert.match(strip(card(g, 'data-v7-workflow="source-preview"')), /这次读到的结果因为页面状态在途中变了而没有采用.*没有写入任何东西/);
 assert.doesNotMatch(strip(card(g, 'data-v7-workflow="source-preview"')), /没有发出/);
});
test('P3: reason-code texts: decision-invalid no longer carries the length rule; the permit and unreconciled texts say what the backend checks', async () => {
 const h = await loaded();
 const text = code => strip(h.context.wsActText({state: 'fail', kind: 'refused', code}));
 assert.doesNotMatch(text('stage1-screening-decision-invalid'), /4096/);
 assert.match(text('stage1-screening-decision-invalid'), /只能是纳入、排除或待定/);
 assert.match(text('intake-text-too-large'), /4096/);
 assert.match(text('query-permit-budget-or-expiry'), /快过期.*返回条数超出了授权的上限/);
 assert.match(text('query-unreconciled-action'), /意图还没有完成落账.*仍不行就到操作历史核对/);
 assert.match(strip(h.context.wsActText({state: 'fail', kind: 'submit', code: 'Failed to fetch'})), /结果未知：这次提交没有得到服务确定的回应/);
});

// ---------------------------------------------------------------- the response shapes of the backend, one by one (review of 17f82b9c)
// Each row is a real 2xx body and the class realOutcome must give it. "saved" appears only where the service has committed.
//  1 confirm / compile / screen / claim / ...   intake _intent: receipt.update(status="saved", **result) after commit   project_intake.py:276
//  2 query-authorize                            saved + query_status "permission-saved-not-executed"                  project_stage1_queries.py:301
//  3 query-bootstrap                            saved + query_status "bootstrap-queued" (worker started, not done)    project_stage1_queries.py:430
//  4 sources/authorize                          saved (the grant is stored)                                           project_stage1_source_service.py:448 (authorize)
//  5 models/actions                             saved + model_status "queued" + job row (handed to the worker)       project_model.py:1854-1886
//                                               (fixtures/long_job_shapes.json kinds.reading.dispatch; it was {status: "running"} here, a shape the backend never sends)
//  6 query-execute                              saved + query_status observed["status"], "dispatch-unobserved" right after the worker starts
//                                               project_stage1_queries.py:910, planned_queries.py:689  -> handed over, result still to come
//  7 sources/execute                            saved + job_status "queued" (only queued, nothing started)            project_stage1_source_service.py:779
const SHAPES = [
 ['intake receipt', {status: 'saved', revision: 3}, 'confirmed', /已保存：执行当前查询已登记/],
 ['query-authorize', {status: 'saved', query_status: 'permission-saved-not-executed', model_execution: false}, 'confirmed', /已保存：执行当前查询已登记/],
 ['query-bootstrap', {status: 'saved', query_status: 'bootstrap-queued', stage1_complete: false}, 'accepted', /已受理，结果待确认/],
 ['sources/authorize', {status: 'saved'}, 'confirmed', /已保存：执行当前查询已登记/],
 ['models/actions dispatched', require('./v1_long_job_fixtures.cjs').answer('reading', Date.now()), 'queued', /已排队：服务把这次提交排进了队列，还没有开始执行/],
 ['query-execute dispatched', {status: 'saved', query_status: 'dispatch-unobserved', query_action_key: 'project-x', stage1_complete: false}, 'dispatched', /已派发，正在等结果/],
 ['sources/execute queued', {status: 'saved', job_status: 'queued', source_acquisition: false, automatic_dispatch: false}, 'queued', /已排队：服务把这次提交排进了队列，还没有开始执行/],
 // a receipt whose own status says it cannot tell is still unknown, and dispatch-unobserved without a committed receipt is too
 ['execution-unknown receipt', {status: 'execution-unknown', query_status: 'dispatch-unobserved'}, 'unknown', /结果未知：服务回应了，但没有确认结果/]
];
for (const [name, answer, outcome, say] of SHAPES) {
 test(`backend shape: ${name} is ${outcome}`, async () => {
  const h = await loaded();
  h.rt.overview.stage1.query_execution = {query_offer: {offer_ref: 'o', offer_sha256: sha('9')}};
  h.server.override = (url, init) => url.endsWith('/stage1/query-execute') && init.method === 'POST' ? {status: 200, body: answer} : undefined;
  await h.click(button(h, {'data-real-action': 'query-execute'}));
  await h.settle();
  assert.equal(h.rt.act.outcome, outcome);
  // while the job is in flight the wait is shown; once it has finished the note goes (see batch3)
  if (outcome === 'dispatched' || outcome === 'queued') {
   // the service had not landed it when the page read right after the write: the page is waiting and says so (test_wiki_v1_refresh_after_write.cjs);
   // the text of the answer itself is what shows once the wait is over and the action is still in flight
   assert.equal(h.rt.act.waiting, true);
   assert.match(strip(card(h, 'data-real-action="query-execute"')), /正在等结果/);
   h.rt.act.waiting = false;
   h.rt.overview.stage1.stage1_status = 'query-action-dispatching';
  }
  const text = strip(card(h, 'data-real-action="query-execute"'));
  assert.match(text, say);
  if (outcome !== 'confirmed') assert.doesNotMatch(text, /已保存/, 'only a committed result is called saved');
  if (outcome === 'dispatched' || outcome === 'queued') assert.doesNotMatch(text, /结果未知/, 'the normal moment is not an alarm');
  for (const lang of ['en', 'tw']) { h.app.lang = lang; assert.ok(!card(h, 'data-real-action="query-execute"').includes('⁠'), `${name} ${lang}`); }
 });
}
