// What the page does after a write and while something is still running (p19 field findings, 2026-11-29):
//   1. an action that sits in "dispatch-unobserved" used to stop the automatic refresh: nothing re-read it for minutes;
//   2. a write that was only dispatched / queued got one re-read, and when the service had not landed yet that read showed
//      the old state, so nothing re-read again (it worked for some queries and not for others);
//   3. after a write the right-hand paper and the expanded candidate pages were thrown away.
// The page's own code runs against a fake service and a clock the test moves by hand (v1_feedback_harness.cjs). No network.
// Writes are never repeated by any of this: the tests count the POSTs.
'use strict';
const assert = require('node:assert/strict');
const test = require('node:test');
const {build, sha} = require('./v1_feedback_harness.cjs');

const strip = html => html.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ');
const OVERVIEW = '/api/projects/p/overview';
const overviews = h => h.fetchLog.filter(r => r.url === OVERVIEW).length;
const posts = h => h.fetchLog.filter(r => r.method === 'POST');
async function loaded() {
 const h = build();
 await h.run('liveRefresh')('p');
 h.fetchLog.length = 0;
 return h;
}
// the overview the fake service returns, with the query part set by the test
function serve(h, state) {
 h.server.override = (url, init) => {
  if (url !== OVERVIEW || init.method !== 'GET') return undefined;
  const body = h.server.overviewBody();
  const q = state.query;
  if (q) { body.stage1.query_execution = {status: q.status, jobs: q.jobs || {}}; body.stage1.stage1_status = q.stageStatus; if (q.reason) body.stage1.progress = {next_action: {phase_id: 'query', reason: q.reason}}; }
  if (state.revision) body.project.revision = state.revision;
  return {status: 200, body};
 };
}
const sendScreen = (h, body) => {
 h.documentStub.querySelector = selector => selector === '[data-v7-screen]' ? {value: 'include'} : selector === '[data-v7-screen-note]' ? {value: 'because'} : null;
 h.rt.paperDetail = {row: {work_id: 'w1'}, binding: {ledger_state_sha256: h.rt.overview.stage1.ledger.state_sha256}, project_ref: 'p', input_version: 1, brief_sha256: sha('b')};
 h.server.postBody = body;
 return h.click(h.control({'data-v1-write': '', 'data-v7-workflow': 'screen'}));
};

// ---------- 1. the timer ----------
test('1. dispatch-unobserved keeps the automatic refresh going (it used to stop)', async () => {
 const h = await loaded();
 const state = {query: {status: 'dispatch-unobserved', stageStatus: 'query-action-dispatch-unobserved', reason: 'uncertain-action'}};
 serve(h, state);
 await h.run('liveRefresh')('p');
 h.fetchLog.length = 0;
 // a dispatched bootstrap is a long job: the timer sends nothing for its limit (test_wiki_v1_long_job_refresh.cjs; no limit given: 300 s) ...
 h.run('liveAutoRefreshTick')(); await h.settle();
 assert.equal(overviews(h), 0);
 // ... and then reads (it never did, however long the page stayed open)
 h.clock.now += 301000;
 h.run('liveAutoRefreshTick')(); await h.settle();
 assert.equal(overviews(h), 1, 'the timer re-read the overview');
});

test('1. a state that will not change by itself (execution-unknown) is not polled forever', async () => {
 const h = await loaded();
 serve(h, {query: {status: 'execution-unknown', stageStatus: 'query-action-execution-unknown', reason: 'uncertain-action'}});
 await h.run('liveRefresh')('p');
 h.fetchLog.length = 0;
 h.run('liveAutoRefreshTick')();
 await h.settle();
 assert.equal(overviews(h), 0);
});

test('1. dispatch-unobserved is polled for a bounded time, then the timer stops', async () => {
 const h = await loaded();
 serve(h, {query: {status: 'dispatch-unobserved', stageStatus: 'query-action-dispatch-unobserved', reason: 'uncertain-action'}});
 await h.run('liveRefresh')('p');
 h.run('liveAutoRefreshTick')(); await h.settle();   // the pause starts
 h.clock.now += 301000;
 h.run('liveAutoRefreshTick')(); await h.settle();
 h.clock.now += 6 * 60 * 1000;
 h.fetchLog.length = 0;
 h.run('liveAutoRefreshTick')(); await h.settle();
 assert.equal(overviews(h), 0, 'past the limit the timer stops');
});

test('1. a 14-second overview is not dropped by the timer and ticks during it do not stack up requests', async () => {
 const h = await loaded();
 serve(h, {query: {status: 'dispatch-unobserved', stageStatus: 'query-action-dispatch-unobserved', reason: 'uncertain-action'}});
 await h.run('liveRefresh')('p');
 const release = [];
 const fast = h.server.override;
 h.server.override = (url, init) => url === OVERVIEW ? new Promise(resolve => release.push(() => resolve(fast(url, init)))) : undefined;
 h.fetchLog.length = 0;
 h.run('liveAutoRefreshTick')(); await h.settle();     // the long-job pause starts
 h.fetchLog.length = 0;
 h.clock.now += 301000;                                 // past it
 h.run('liveAutoRefreshTick')(); await h.settle();     // t = 0: starts the slow read
 h.clock.now += 10000; h.run('liveAutoRefreshTick')(); await h.settle(); // t = 10 s: still reading
 assert.equal(overviews(h), 1, 'no second request while the first is out');
 h.clock.now += 4000; release.splice(0).forEach(fn => fn()); await h.settle(); // t = 14 s: answer arrives
 assert.equal(h.rt.loading, false);
 assert.equal(h.rt.overview.stage1.query_execution.status, 'dispatch-unobserved', 'the slow answer was applied');
 h.clock.now += 70000; h.run('liveAutoRefreshTick')(); await h.settle();
 assert.equal(overviews(h), 2, 'the next read comes after the one-minute gap');
});

// ---------- 2. after a write ----------
test('2. a dispatched write is re-read until the service lands it, shows the wait, never re-sends', async () => {
 const h = await loaded();
 const state = {};
 serve(h, state);
 h.server.override = (inner => (url, init) => url.endsWith('/stage1/screen') && init.method === 'POST' ? {status: 200, body: {status: 'saved', query_status: 'dispatch-unobserved'}} : inner(url, init))(h.server.override);
 await sendScreen(h); await h.settle();
 assert.equal(h.rt.act.outcome, 'dispatched');
 assert.equal(posts(h).length, 1);
 // the read that follows the write still shows the old state: the service has not landed it
 assert.equal(h.rt.act.waiting, true, 'the page knows it is waiting');
 const slot = () => strip(h.context.wsBtn('x', 'data-v7-workflow="screen"', ''));
 assert.match(slot(), /正在等结果/);
 // read 2: still nothing
 h.clock.now += 10000; h.fetchLog.length = 0; h.run('liveAutoRefreshTick')(); await h.settle();
 assert.equal(overviews(h), 1);
 assert.equal(h.rt.act.waiting, true);
 // read 3: running
 state.query = {status: 'running', stageStatus: 'query-action-running', reason: 'active-action'};
 h.clock.now += 10000; h.run('liveAutoRefreshTick')(); await h.settle();
 assert.equal(h.rt.act.waiting, true, 'running is not the end');
 // read 4: final (nothing in flight, state moved on)
 state.query = null; state.revision = 2;
 h.fetchLog.length = 0; h.clock.now += 10000; h.run('liveAutoRefreshTick')(); await h.settle();
 assert.equal(overviews(h), 0, 'a running query is a long job: no /overview for its limit');
 assert.equal(h.rt.act.waiting, true);
 h.clock.now += 301000; h.run('liveAutoRefreshTick')(); await h.settle();
 assert.equal(h.rt.act.waiting, false);
 assert.doesNotMatch(slot(), /正在等结果/);
 // after the end the timer does not read again
 h.fetchLog.length = 0; h.clock.now += 10000; h.run('liveAutoRefreshTick')(); await h.settle();
 assert.equal(overviews(h), 0);
 assert.equal(posts(h).length, 0, 'no write was repeated');
});

test('2. if the first re-read already shows the final state, the wait ends at once', async () => {
 const h = await loaded();
 const state = {revision: 2};
 serve(h, state);
 h.server.override = (inner => (url, init) => url.endsWith('/stage1/screen') && init.method === 'POST' ? {status: 200, body: {status: 'queued'}} : inner(url, init))(h.server.override);
 await sendScreen(h); await h.settle();
 assert.equal(h.rt.act.outcome, 'queued');
 assert.ok(!h.rt.act.waiting, 'nothing left to wait for');
});

test('2. after the time limit the page says the result is still unknown and offers 刷新进度; the timer stops', async () => {
 const h = await loaded();
 const state = {};
 serve(h, state);
 h.server.override = (inner => (url, init) => url.endsWith('/stage1/screen') && init.method === 'POST' ? {status: 200, body: {status: 'saved', query_status: 'dispatch-unobserved'}} : inner(url, init))(h.server.override);
 await sendScreen(h); await h.settle();
 assert.equal(h.rt.act.waiting, true);
 h.clock.now += 6 * 60 * 1000; h.fetchLog.length = 0;
 h.run('liveAutoRefreshTick')(); await h.settle();
 assert.equal(h.rt.act.waiting, false);
 assert.equal(h.rt.act.waitTimedOut, true);
 const html = h.context.wsBtn('x', 'data-v7-workflow="screen"', '');
 assert.match(strip(html), /等了.*结果仍然没有出现.*刷新进度/);
 assert.match(html, /data-live-action="refresh"/);
 h.fetchLog.length = 0; h.run('liveAutoRefreshTick')(); await h.settle();
 assert.equal(overviews(h), 0, 'it stopped');
 h.app.lang = 'en';
 assert.match(strip(h.context.wsBtn('x', 'data-v7-workflow="screen"', '')), /still has not appeared/i);
});

// ---------- 3. what the page keeps ----------
function twoPages(h) {
 h.server.papers = [0, 1, 2, 3].map(n => ({work_id: 'w' + (n + 1), title: 'Paper ' + (n + 1), status: 'not-screened'}));
 const inner = h.server.override;
 h.server.override = (url, init) => {
  let m;
  if ((m = url.match(/^\/api\/projects\/p\/stage1\/screening\/1\/([a-f0-9]+)\/(\d+)\/([a-f0-9]+)$/))) {
   if (m[1] !== h.server.ledger) return {status: 409, body: {error: 'stage1-library-ledger-state-stale'}};
   return {status: 200, body: {project_ref: 'p', input_version: 1, projection_sha256: sha('c'), offset: 2, next_offset: null, total: 4,
    rows: [2, 3].map(n => ({index: n, work_id: h.server.papers[n].work_id, title: h.server.papers[n].title, screening_status: h.server.papers[n].status}))}};
  }
  if ((m = url.match(/^\/api\/projects\/p\/stage1\/screening\/1\/([a-f0-9]+)\/0$/))) {
   if (m[1] !== h.server.ledger) return {status: 409, body: {error: 'stage1-library-ledger-state-stale'}};
   return {status: 200, body: {project_ref: 'p', input_version: 1, projection_sha256: sha('c'), offset: 0, next_offset: 2, total: 4,
    rows: [0, 1].map(n => ({index: n, work_id: h.server.papers[n].work_id, title: h.server.papers[n].title, screening_status: h.server.papers[n].status}))}};
  }
  return inner ? inner(url, init) : undefined;
 };
}
async function withPapers() {
 const h = build();
 twoPages(h);
 await h.run('liveRefresh')('p');
 await h.click(h.control({'data-v7-workflow': 'library-next'})); await h.settle();
 await h.click(h.control({'data-real-paper': '3'})); await h.settle();
 assert.equal(h.rt.library.rows.length, 4);
 assert.equal(h.rt.paperDetail.row.work_id, 'w4');
 h.fetchLog.length = 0;
 return h;
}
test('3. after a write the selected paper and the expanded candidate pages are still there', async () => {
 const h = await withPapers();
 h.documentStub.querySelector = selector => selector === '[data-v7-screen]' ? {value: 'include'} : selector === '[data-v7-screen-note]' ? {value: 'because'} : null;
 await h.click(h.control({'data-v1-write': '', 'data-v7-workflow': 'screen'})); await h.settle();
 assert.equal(h.rt.act.state, 'done');
 assert.notEqual(h.server.ledger, sha('a'), 'the write changed the ledger hash');
 assert.equal(h.rt.library.rows.length, 4, 'both candidate pages are back');
 assert.equal(h.rt.paperDetail?.row?.work_id, 'w4', 'the same paper is selected, read again under the new record');
 assert.equal(h.rt.paperDetail.binding.ledger_state_sha256, h.server.ledger);
 assert.equal(posts(h).length, 1, 'only the one write');
});

test('3. a selected paper that is gone after the write is dropped, and the page says so', async () => {
 const h = await withPapers();
 h.documentStub.querySelector = selector => selector === '[data-v7-screen]' ? {value: 'include'} : selector === '[data-v7-screen-note]' ? {value: 'because'} : null;
 const inner = h.server.override;
 h.server.override = (url, init) => {
  if (url.endsWith('/stage1/screen') && init.method === 'POST') { h.server.papers.splice(3, 1); h.server.ledger = sha('d'); return {status: 200, body: {status: 'saved'}}; }
  return inner(url, init);
 };
 await h.click(h.control({'data-v1-write': '', 'data-v7-workflow': 'screen'})); await h.settle();
 assert.equal(h.rt.paperDetail, null);
 assert.equal(h.rt.paperError?.code, 'paper-selection-gone');
 assert.match(strip(h.context.wsReadError ? h.context.wsReadError(h.rt.paperError) : ''), /不在候选里|已经不在/);
});

test('3. scroll positions survive the repaint', async () => {
 const h = await loaded();
 const scroller = {scrollTop: 340};
 h.app.el.querySelectorAll = selector => /ws-scroll/.test(selector) ? [scroller] : [];
 h.context.window.scrollY = 900;
 h.hooks.render = () => { scroller.scrollTop = 0; h.context.window.scrollY = 0; }; // a repaint resets both
 h.context.render(h.app);
 assert.equal(scroller.scrollTop, 340);
 assert.equal(h.context.window.scrollY, 900);
});
