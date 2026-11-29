// While a source fetch, a paper reading or a bootstrap runs, the page must not send GET /overview on its timer (p19 field finding).
// The backend's overview holds the project store lock for the whole read (10-45 s on the real data), a running source job's guard
// waits only 2 s for that lock, and the 10-second refresh used to win: the Host's fetching broke. No project GET avoids that lock
// (see the comment above realRefreshPaused in renderer/src/real-runtime.js), so the timer waits for the job's own limit instead.
// The page's own code runs against a fake service and a clock the test moves by hand (v1_feedback_harness.cjs). No network.
'use strict';
const assert = require('node:assert/strict');
const test = require('node:test');
const {build} = require('./v1_feedback_harness.cjs');

const OVERVIEW = '/api/projects/p/overview';
const overviews = h => h.fetchLog.filter(r => r.url === OVERVIEW).length;
const strip = html => html.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ');
const sec = h => Math.floor(h.clock.now / 1000);

// the service's overview, with the part the test sets
function serve(h, change) {
 h.server.override = (url, init) => {
  if (url !== OVERVIEW || init.method !== 'GET') return undefined;
  const body = h.server.overviewBody();
  change(body);
  return {status: 200, body};
 };
}
async function loaded(change) {
 const h = build();
 let current = change;
 serve(h, body => current(body));
 await h.run('liveRefresh')('p');
 h.fetchLog.length = 0;
 h.setState = next => { current = next; };
 return h;
}
const sourceJob = (h, expiresIn) => body => {
 body.stage1.source_execution = {jobs: {j1: {key: 'j1', grant_ref: 'g1', status: 'dispatching'}}, grants: {g1: {status: 'authorized', expires_at: sec(h) + expiresIn}}};
};
const tick = async h => { h.run('liveAutoRefreshTick')(); await h.settle(); };

test('a running source job: ticks send no /overview until its own timeout (60 s + 10 s grace, shorter than the 120 s grant), then one read', async () => {
 const h = build();
 let state = body => sourceJob(h, 120)(body);
 serve(h, body => state(body));
 await h.run('liveRefresh')('p');
 h.fetchLog.length = 0;
 for (let i = 0; i < 6; i++) { await tick(h); h.clock.now += 10000; }   // 0..50 s
 assert.equal(overviews(h), 0, 'nothing sent while the job runs');
 h.clock.now += 20000;                                                  // 80 s: past the 70 s limit
 state = body => { body.stage1.source_execution = {jobs: {j1: {key: 'j1', grant_ref: 'g1', status: 'completed'}}, grants: {}}; };
 await tick(h);
 assert.equal(overviews(h), 1, 'one read after the limit');
 assert.equal(h.rt.overview.stage1.source_execution.jobs.j1.status, 'completed');
});

test('after the job has ended the page goes back to reading every tick when something else runs', async () => {
 const h = build();
 let state = body => sourceJob(h, 30)(body);
 serve(h, body => state(body));
 await h.run('liveRefresh')('p');
 h.clock.now += 31000;
 state = body => { body.models.jobs = [{key: 'm1', operation: 'plan-search', status: 'running'}]; body.models.active_jobs = [{key: 'm1', status: 'running', input_version: 1, brief_sha256: 'b'}]; };
 h.fetchLog.length = 0;
 await tick(h);                       // limit passed: one read, which shows the job is over and a planning job runs
 assert.equal(overviews(h), 1);
 await tick(h); await tick(h);
 assert.equal(overviews(h), 3, 'back to a read on every tick');
});

test('a model reading (analyze-full-paper) waits for started_at + reservation_seconds', async () => {
 const h = build();
 serve(h, body => { body.models.jobs = [{key: 'm1', operation: 'analyze-full-paper', status: 'running', started_at: sec(h), reservation_seconds: 600}]; });
 await h.run('liveRefresh')('p');
 h.fetchLog.length = 0;
 h.clock.now += 590000; await tick(h);
 assert.equal(overviews(h), 0);
 h.clock.now += 20000; await tick(h);
 assert.equal(overviews(h), 1);
});

// a bootstrap is no longer held until its permit limit: it is read every 30 s (test_wiki_v1_refresh_policy.cjs)

test('the service shows no timeout for the source job: the 60 s profile default (+ grace) is used, and the page says it is an estimate', async () => {
 const h = build();
 serve(h, body => { body.stage1.source_execution = {jobs: {j1: {key: 'j1', grant_ref: 'gone', status: 'dispatching'}}, grants: {}}; });
 await h.run('liveRefresh')('p');
 h.fetchLog.length = 0;
 await tick(h);
 const note = strip(h.context.wsInflightNote());
 assert.match(note, /作业进行中，为避免干扰暂停自动刷新，预计 70 秒后查看结果（页面估计，服务没有给出作业上限）/);
 assert.match(h.context.wsInflightNote(), /data-live-action="refresh"/, 'the manual button stays');
 h.clock.now += 69000; await tick(h);
 assert.equal(overviews(h), 0);
 h.clock.now += 2000; await tick(h);
 assert.equal(overviews(h), 1);
 h.app.lang = 'en';
 await tick(h);
});

test('with a limit from the service the note gives the seconds left and no estimate remark; English too', async () => {
 const h = build();
 serve(h, sourceJob(h, 90));
 await h.run('liveRefresh')('p');
 h.rt.sourceOffer = {document: {limits: {timeout_seconds: 50}}}; // the page's source offer gives the job's timeout
 h.run('realHolds.clear()'); h.run('realHoldSync()');
 await tick(h);
 assert.match(strip(h.context.wsInflightNote()), /预计 60 秒后查看结果。想现在看/);
 h.app.lang = 'en';
 assert.match(strip(h.context.wsInflightNote()), /Automatic refresh is paused.*in about 60 seconds\. Click Refresh progress to look now/);
});

test('the manual refresh button reads /overview during a job once the researcher confirmed', async () => {
 const h = build();
 serve(h, sourceJob(h, 120));
 await h.run('liveRefresh')('p');
 await tick(h);
 h.fetchLog.length = 0;
 await h.run('realRefreshByHand')();
 await h.click(h.control({'data-ws-refresh-confirm': 'yes'})); await h.settle();
 assert.equal(overviews(h), 1);
});
