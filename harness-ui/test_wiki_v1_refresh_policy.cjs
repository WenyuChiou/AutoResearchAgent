// The refresh policy per job type (REAL_LONG_POLICY in renderer/src/real-runtime.js), the "look now" button with its confirm, and what
// follows a write that starts a long job. Why: GET /overview holds the backend's project lock for 10-45 s and a source job's guard
// waits 2 s for it (see the comment above REAL_LONG_POLICY). Every row of the table is covered below (the last test checks that).
// The page's own code runs against a fake service and a clock the test moves by hand (v1_feedback_harness.cjs). No network.
'use strict';
const assert = require('node:assert/strict');
const test = require('node:test');
const {build} = require('./v1_feedback_harness.cjs');

const OVERVIEW = '/api/projects/p/overview';
const overviews = h => h.fetchLog.filter(r => r.url === OVERVIEW).length;
const posts = h => h.fetchLog.filter(r => r.method === 'POST');
const strip = html => html.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ');
const sec = h => Math.floor(h.clock.now / 1000);
const tick = async (h, ms = 0) => { h.clock.now += ms; h.run('liveAutoRefreshTick')(); await h.settle(); };
const COVERED = new Set();

// the service's overview; `state.change(body)` sets the part the test needs
async function start(change = () => {}) {
 const h = build();
 const state = {change};
 h.server.override = (url, init) => {
  if (url !== OVERVIEW || init.method !== 'GET') return undefined;
  const body = h.server.overviewBody();
  state.change(body);
  return {status: 200, body};
 };
 await h.run('liveRefresh')('p');
 h.fetchLog.length = 0;
 h.state = state;
 return h;
}
const bootstrapJob = body => { body.stage1.query_execution = {status: 'running', jobs: [{key: 'q1', status: 'running'}]}; };
const queryRun = body => { body.stage1.query_execution = {status: 'running', jobs: [], query_history: {history: [{status: 'dispatching'}]}}; body.stage1.stage1_status = 'query-action-running'; };
const sourceRun = h => body => { body.stage1.source_execution = {jobs: {j1: {key: 'j1', grant_ref: 'g1', status: 'dispatching'}}, grants: {g1: {status: 'authorized', expires_at: sec(h) + 120}}}; };
const readingRun = h => body => { body.models.jobs = [{key: 'm1', operation: 'analyze-full-paper', status: 'running', started_at: sec(h), reservation_seconds: 120}]; };

// ---------- every: bootstrap and query ----------
for (const [kind, change, every] of [['bootstrap', bootstrapJob, 75], ['query', queryRun, 30]]) {
 test(`${kind}: ticks before ${every} s do not read, the tick at ${every} s does, and it stops when the overview shows the end`, async () => {
  const h = await start(change);
  await tick(h, 10000); await tick(h, (every - 20) * 1000);
  assert.equal(overviews(h), 0, 'no read before the interval');
  await tick(h, 10000);
  assert.equal(overviews(h), 1, `one read at ${every} s`);
  h.state.change = body => { body.stage1.query_execution = {status: 'completed', jobs: [{key: 'q1', status: 'completed'}]}; };
  await tick(h, every * 1000);                  // reads once more and sees the end
  assert.equal(overviews(h), 2);
  h.fetchLog.length = 0;
  await tick(h, 10000); await tick(h, 30000); await tick(h, 30000);
  assert.equal(overviews(h), 0, 'nothing in flight: the timer reads nothing');
  COVERED.add(kind);
 });
}

// ---------- hold: source and reading ----------
// source: held for its own timeout (60 s default + 10 s grace, not the 120 s grant expiry); reading: reservation_seconds (120) + grace
for (const [kind, make, before, after] of [['source', sourceRun, 6, 20000], ['reading', readingRun, 11, 30000]]) {
 test(`${kind}: no /overview before the job's limit, then one`, async () => {
  const g = build();
  g.server.override = (url, init) => { if (url !== OVERVIEW || init.method !== 'GET') return undefined; const body = g.server.overviewBody(); make(g)(body); return {status: 200, body}; };
  await g.run('liveRefresh')('p');
  g.fetchLog.length = 0;
  for (let i = 0; i < before; i++) await tick(g, 10000);
  assert.equal(overviews(g), 0);
  await tick(g, after);
  assert.equal(overviews(g), 1);
  COVERED.add(kind);
 });
}

test('sourceFollowup: the parse after a fetch is held until the original fetch deadline, then one read', async () => {
 const g = build();
 const deadline = g.clock.now + 50000;
 g.server.override = (url, init) => { if (url !== OVERVIEW || init.method !== 'GET') return undefined; const body = g.server.overviewBody(); body.stage1.source_execution = {jobs: {j1: {key: 'j1', grant_ref: 'g1', status: 'source-observation-saved', followup: {status: 'processing-intent', original_deadline_utc: new Date(deadline).toISOString().replace('Z', '+00:00'), automatic_retry: false}}}, grants: {}}; return {status: 200, body}; };
 await g.run('liveRefresh')('p'); g.fetchLog.length = 0;
 for (let i = 0; i < 5; i++) await tick(g, 10000);
 assert.equal(overviews(g), 0, '50 s in, deadline 50 s + 10 s grace');
 await tick(g, 20000);
 assert.equal(overviews(g), 1);
 COVERED.add('sourceFollowup');
});

test('several kinds in flight: one hold row and nothing is read', async () => {
 const g = build();
 g.server.override = (url, init) => { if (url !== OVERVIEW || init.method !== 'GET') return undefined; const body = g.server.overviewBody(); bootstrapJob(body); sourceRun(g)(body); return {status: 200, body}; };
 await g.run('liveRefresh')('p');
 g.fetchLog.length = 0;
 await tick(g, 30000); await tick(g, 30000);
 assert.equal(overviews(g), 0, 'the query alone would have been read at 30 s');
});

// ---------- the "look now" button ----------
test('the button asks first while a source fetch or reading is in flight: cancel reads nothing, confirm reads', async () => {
 const g = build();
 g.server.override = (url, init) => { if (url !== OVERVIEW || init.method !== 'GET') return undefined; const body = g.server.overviewBody(); sourceRun(g)(body); return {status: 200, body}; };
 await g.run('liveRefresh')('p');
 g.fetchLog.length = 0;
 await g.run('realRefreshByHand')();
 await g.settle();
 assert.equal(g.rt.refreshConfirm, true);
 assert.equal(overviews(g), 0, 'the click only asks');
 const html = g.context.wsRefreshBtn();
 assert.match(strip(html), /现在读取可能打断正在进行的取源\/阅读并使其失败，确定吗？/);
 assert.match(html, /data-ws-refresh-confirm="yes"/);
 g.app.lang = 'en';
 assert.match(strip(g.context.wsRefreshBtn()), /Reading now may interrupt the source fetch or reading that is running and make it fail\. Are you sure\?/);
 g.app.lang = 'tw';
 assert.match(strip(g.context.wsRefreshBtn()), /現在讀取可能打斷正在進行的取得來源／閱讀並使其失敗，確定嗎？/);
 g.app.lang = 'zh';
 await g.click(g.control({'data-ws-refresh-confirm': 'no'})); await g.settle();
 assert.equal(g.rt.refreshConfirm, false);
 assert.equal(overviews(g), 0, 'cancel reads nothing');
 assert.doesNotMatch(g.context.wsRefreshBtn(), /data-ws-refresh-confirm/);
 await g.run('realRefreshByHand')();
 await g.click(g.control({'data-ws-refresh-confirm': 'yes'})); await g.settle();
 assert.equal(overviews(g), 1, 'confirm reads');
 assert.equal(g.rt.refreshConfirm, false);
});

test('the button reads at once when no source fetch or reading is in flight (also for a bootstrap or query)', async () => {
 for (const change of [() => {}, bootstrapJob, queryRun]) {
  const h = await start(change);
  await h.run('realRefreshByHand')(); await h.settle();
  assert.equal(h.rt.refreshConfirm, undefined);
  assert.equal(overviews(h), 1);
 }
});

// ---------- after a write ----------
const answers = {
 'stage1/sources/execute': {status: 'saved', job_status: 'queued', replayed: false, dispatch: {submitted: true, status: 'scheduled', execution_observed: false}},
 'stage1/query-bootstrap': {status: 'saved', query_status: 'bootstrap-queued'},
 'stage1/query-execute': {status: 'saved', query_status: 'dispatch-unobserved'},
 'models/actions': {key: 'k', status: 'running'},
 'stage1/screen': {status: 'saved'},
 'confirm': {status: 'saved'}
};
async function write(tail, body, change) {
 const h = build();
 h.server.override = (url, init) => {
  if (url === OVERVIEW && init.method === 'GET') { const o = h.server.overviewBody(); o.stage1.source_execution = {jobs: {}, grants: {g1: {status: 'authorized', expires_at: sec(h) + 120}}}; o.model_offers = {project_ref: 'p', revision: 1, offers: [{offer_ref: 'o1', operation: 'analyze-full-paper', max_seconds: 120}, {offer_ref: 'o2', operation: 'plan-search', max_seconds: 120}]}; if (change) change(o); return {status: 200, body: o}; }
  if (init.method === 'POST' && url.endsWith('/' + tail)) return {status: 200, body: answers[tail]};
  return undefined;
 };
 await h.run('liveRefresh')('p');
 h.fetchLog.length = 0;
 await h.run('livePost')(tail, body);
 await h.settle();
 return h;
}
test('a source fetch dispatched: no read after the write, none before the grant limit, one at it', async () => {
 const h = await write('stage1/sources/execute', {grant_ref: 'g1'});
 assert.equal(overviews(h), 0, 'no read right after the write');
 assert.equal(posts(h).length, 1);
 await tick(h, 60000);
 assert.equal(overviews(h), 0);
 assert.match(strip(h.context.wsActText(h.rt.act, '')), /作业进行中，为避免干扰暂停自动刷新，预计 \d+ 秒后查看结果/);
 await tick(h, 21000);
 assert.equal(overviews(h), 1);
});
test('a reading dispatched (not plan-search): no read after the write; plan-search reads at once', async () => {
 const h = await write('models/actions', {offer_ref: 'o1'});
 assert.equal(overviews(h), 0);
 await tick(h, 100000);
 assert.equal(overviews(h), 0);
 const p = await write('models/actions', {offer_ref: 'o2'});
 assert.equal(overviews(p), 1, 'plan-search is not a long job here: read at once');
});
for (const [tail, every] of [['stage1/query-bootstrap', 75], ['stage1/query-execute', 30]]) {
 test(`${tail} dispatched: no read right after, none at 10 s, one at ${every} s`, async () => {
  const h = await write(tail, {});
  assert.equal(overviews(h), 0);
  await tick(h, 10000);
  assert.equal(overviews(h), 0);
  await tick(h, (every - 9) * 1000);
  assert.equal(overviews(h), 1);
 });
}
test('ordinary writes (a screening decision, saving the scope) read /overview at once, as before', async () => {
 for (const [tail, body] of [['stage1/screen', {work_ref: 'w1', decision: 'include'}], ['confirm', {}]]) {
  const h = await write(tail, body);
  assert.equal(overviews(h), 1, tail);
 }
});

test('every row of the policy table is covered by a test above', () => {
 const table = Object.keys(build().run('REAL_LONG_POLICY'));
 assert.deepEqual([...table].sort(), ['bootstrap', 'query', 'reading', 'source', 'sourceFollowup']);
 for (const kind of table) assert.ok(COVERED.has(kind), 'no test for ' + kind);
});
