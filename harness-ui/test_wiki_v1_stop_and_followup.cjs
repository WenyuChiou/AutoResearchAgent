// Second round of review fixes for the refresh policy:
//   1. stop and cancel actions stay reachable while a hold is on, behind a confirm (they are safety controls);
//   2. the parse that follows a source fetch (job.followup) is held like the fetch;
//   3. the materials and upload routes take the intake lock, so they are gated too (upload/abort, a cancel, is not);
//   4. the recovery advice on the page names only what works today (restart the service / a new topic).
// The page's own code runs against a fake service and a clock the test moves by hand (v1_feedback_harness.cjs). No network.
// Fixture shapes follow the backend: a source job row is _public_job (project_stage1_source_service.py:1105-1126) with followup = the dict that
// project_source_saved_pipeline.py:148-158 saves (status processing-intent -> parser-observation-saved -> source-core-registered, or execution-unknown).
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const test = require('node:test');
const {build, sha} = require('./v1_feedback_harness.cjs');
const F = require('./v1_long_job_fixtures.cjs');

const OVERVIEW = '/api/projects/p/overview';
const overviews = h => h.fetchLog.filter(r => r.url === OVERVIEW).length;
const posts = h => h.fetchLog.filter(r => r.method === 'POST');
const strip = html => html.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ');
const tick = async (h, ms = 0) => { h.clock.now += ms; h.run('liveAutoRefreshTick')(); await h.settle(); };
const holdOn = (h, ms = 100000) => h.run(`realHolds.set('k', {ref: 'p', kind: 'source', until: Date.now() + ${ms}, estimated: false, origin: 'overview', afterRead: false})`);
async function start(change = () => {}) {
 const h = build();
 const state = {change};
 h.server.override = (url, init) => {
  if (url !== OVERVIEW || init.method !== 'GET') return undefined;
  const body = h.server.overviewBody();
  state.change(body, h);
  return {status: 200, body};
 };
 h.state = state;
 await h.run('liveRefresh')('p');
 h.fetchLog.length = 0;
 return h;
}
// the source job and its follow-up: backend shapes (fixtures/long_job_shapes.json kinds.source / kinds.sourceFollowup, v1_long_job_fixtures.cjs)
const followupPart = (h, phase, opts) => F.source(h.clock.now, phase, opts);

// ---------- 2. the follow-up of a source fetch ----------
test('a source job whose parse is running is held until the original fetch deadline (+ grace): no /overview before it', async () => {
 const h = build();
 h.server.override = (url, init) => { if (url !== OVERVIEW || init.method !== 'GET') return undefined; return {status: 200, body: F.apply(h.server.overviewBody(), followupPart(h, 'followup', {followupDeadlineIn: 40}))}; };
 await h.run('liveRefresh')('p'); h.fetchLog.length = 0;
 const jobs = h.run('realLongJobs()');
 assert.equal(jobs.length, 1); assert.equal(jobs[0].kind, 'sourceFollowup');
 await tick(h); await tick(h, 10000); await tick(h, 10000); await tick(h, 10000);
 assert.equal(overviews(h), 0, '30 s in, deadline at 40 s (+10 s grace)');
 await tick(h, 21000);
 assert.equal(overviews(h), 1);
 assert.match(strip(h.context.wsInflightNote()), /来源获取或阅读/, 'the in-flight card shows it');
});
test('the parse states that are over (source-core-registered, execution-unknown) are not in flight; a saved observation with no follow-up yet is, but only when the service has a pipeline', async () => {
 for (const [phase, opts, count] of [['followup-success', {}, 0], ['followup-failure', {}, 0], ['success', {}, 1], ['success', {noPipeline: true}, 0], ['parsed', {}, 1], ['followup', {}, 1], ['failure', {}, 0]]) {
  const h = await start((body, g) => F.apply(body, followupPart(g, phase, opts)));
  assert.equal(h.run('realLongJobs().length'), count, phase + ' ' + JSON.stringify(opts));
 }
});
test('the timer no longer looks for follow-up states that the backend does not have', () => {
 const runtime = fs.readFileSync(path.join(__dirname, 'renderer/src/runtime.js'), 'utf8');
 assert.doesNotMatch(runtime, /\['running','queued','parsing'\]\.includes\(j\.followup/);
 assert.match(runtime, /'processing-intent','parser-observation-saved'/);
});

// ---------- 1. stop and cancel stay reachable ----------
const interruptBody = {revision: 1, index_sha256: sha('3'), input_version: 1, action_ref: 'a1', action_sha256: sha('4')};
test('stop (models/native/interrupt) during a hold: asks first; cancel sends nothing; confirm sends the request and no read follows', async () => {
 const h = await start();
 holdOn(h);
 await h.run('livePost')('models/native/interrupt', interruptBody); await h.settle();
 assert.equal(posts(h).length, 0, 'nothing sent before the answer');
 assert.equal(h.rt.stopConfirm, 'stop');
 const bar = h.context.realHoldBar();
 assert.match(strip(bar), /停止正在运行的模型任务；这次请求本身可能打断同时进行的取源/);
 assert.match(bar, /data-ws-stop-confirm="yes"/);
 h.app.lang = 'en'; assert.match(strip(h.context.realHoldBar()), /Stop the running model task\. The request itself may interrupt a source fetch that is running at the same time\./);
 h.app.lang = 'tw'; assert.match(strip(h.context.realHoldBar()), /停止正在執行的模型任務；這次請求本身可能打斷同時進行的取得來源/);
 h.app.lang = 'zh';
 await h.click(h.control({'data-ws-stop-confirm': 'no'})); await h.settle();
 assert.equal(posts(h).length, 0, 'cancel sends nothing');
 assert.equal(h.rt.stopConfirm, false);
 await h.run('livePost')('models/native/interrupt', interruptBody); await h.settle();
 await h.click(h.control({'data-ws-stop-confirm': 'yes'})); await h.settle();
 assert.equal(posts(h).length, 1, 'the confirmed stop request went out');
 assert.ok(posts(h)[0].url.endsWith('/models/native/interrupt'));
 assert.equal(h.fetchLog.filter(r => r.method === 'GET' && /^\/api\/projects/.test(r.url)).length, 0, 'no project read follows it');
 assert.equal(h.run('realStopAllowed'), false, 'the allowance is gone again');
});
test('with no hold a stop goes out at once; the other writes stay blocked during a hold', async () => {
 const h = await start();
 await h.run('livePost')('models/native/interrupt', interruptBody); await h.settle();
 assert.equal(posts(h).length, 1);
 h.fetchLog.length = 0;
 holdOn(h);
 await h.run('livePost')('stage1/screen', {work_ref: 'w1', decision: 'include'}); await h.settle();
 assert.equal(posts(h).length, 0);
});
test('stop and cancel controls are not greyed out while the other writes are', async () => {
 const h = await start();
 holdOn(h);
 const el = (matchesStop) => ({disabled: false, dataset: {}, matches: selector => matchesStop && /model-interrupt|retire|material-abort/.test(selector)});
 const stop = el(true), retire = el(true), write = el(false);
 h.app.el.querySelectorAll = selector => selector === '[data-v1-write]' ? [stop, retire, write] : [];
 h.context.realGrayWrites(h.app);
 assert.equal(stop.disabled, false); assert.equal(retire.disabled, false); assert.equal(write.disabled, true);
});
test('closing an undispatched record (models/retire) during a hold goes through the same gate: ask, then run on confirm', async () => {
 const h = await start();
 holdOn(h);
 let ran = 0;
 assert.equal(h.run('realStopGate')(() => { ran++; }, 'close'), false);
 assert.equal(ran, 0);
 assert.equal(h.rt.stopConfirm, 'close');
 assert.match(strip(h.context.realHoldBar()), /结束这条未派发记录；这次请求本身可能打断同时进行的取源/);
 await h.click(h.control({'data-ws-stop-confirm': 'no'})); await h.settle();
 assert.equal(ran, 0);
 h.run('realStopGate')(() => { ran++; }, 'close');
 await h.click(h.control({'data-ws-stop-confirm': 'yes'})); await h.settle();
 assert.equal(ran, 1);
 const ui = fs.readFileSync(path.join(__dirname, 'renderer/src/retirement-ui.js'), 'utf8');
 assert.ok(ui.indexOf('realStopGate(') > 0 && ui.indexOf('realStopGate(') < ui.indexOf('const observed=await liveRetirementStart(target.job_ref,note,true)'), 'the retire click asks before it starts');
 assert.equal(h.run('realStopGate')(() => {}), false, 'still held for the next one');
});

// ---------- 3. materials and upload ----------
test('materials and upload routes that read the project under the intake lock are held; upload/abort and the store-only routes are not', async () => {
 const h = await start();
 holdOn(h);
 for (const [method, url] of [['GET', '/api/v9/materials'], ['GET', '/api/v9/files/file-0123'], ['POST', '/api/v9/register'], ['POST', '/api/v9/import-packet'], ['POST', '/api/v9/upload/start'], ['POST', '/api/v9/upload/chunk'], ['POST', '/api/v9/upload/finish']]) {
  await assert.rejects(h.run(`fetch(${JSON.stringify(url)}, {method: '${method}'})`), method === 'GET' ? /read-held-by-long-job/ : /write-held-by-long-job/, method + ' ' + url);
 }
 for (const [method, url] of [['POST', '/api/v9/upload/abort'], ['GET', '/api/v9/packets/packet-1'], ['GET', '/api/v9/workflows/workflow-1'], ['POST', '/api/v9/workflow/prepare'], ['POST', '/api/v9/draft']]) {
  await h.run(`fetch(${JSON.stringify(url)}, {method: '${method}'})`);
  assert.ok(h.fetchLog.some(r => r.url === url && r.method === method), 'goes out: ' + method + ' ' + url);
 }
});

// ---------- 4. recovery advice ----------
test('the page no longer points at a recovery that does not work; it says what is true today', async () => {
 const text = fs.readFileSync(path.join(__dirname, 'wiki-v1-text.js'), 'utf8');
 assert.doesNotMatch(text, /用「恢复所有权」（页面给出提议时才有）/);
 assert.doesNotMatch(text, /Restore ownership in this paper's source step/);
 assert.doesNotMatch(text, /交给后台，再重新取源或阅读/);
 const h = await start((body, g) => F.apply(body, F.source(g.clock.now, 'followup', {followupDeadlineIn: 60})));
 h.run('realHoldSync()');
 const zh = strip(h.context.realHoldBar());
 assert.match(zh, /取源失败后，这个服务之后的取源都会被拒，目前需要重启服务/);
 assert.match(zh, /服务重启后取源的所有权也恢复不了，目前只能新建课题再取/);
 h.app.lang = 'en';
 assert.match(strip(h.context.realHoldBar()), /after a failed fetch this service refuses every later fetch, which currently needs a restart of the service; after a restart the fetch ownership cannot be restored, so for now the only way is a new topic/);
 h.app.lang = 'tw';
 assert.match(strip(h.context.realHoldBar()), /目前需要重新啟動服務；服務重新啟動後取得來源的所有權也恢復不了，目前只能新建課題再取得/);
});
