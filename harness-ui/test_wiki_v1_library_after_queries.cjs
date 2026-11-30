// Gap 19 (a real project): the V1 candidate table kept saying "no candidates" while the service had 113 of them
// (overview stage1.screening_library.available = true, direct GET of the library = 200). These tests feed the page an overview
// of that shape (backend: project_stage1.py read(), project_stage1_library_http.py descriptor()) and check that the page
// asks for the library, loads it, and never answers "no candidates" silently when the read fails.
'use strict';
const assert = require('node:assert/strict');
const test = require('node:test');
const {build, sha} = require('./v1_feedback_harness.cjs');

const REQUEST = /\/stage1\/screening\/1\//;
// What that project's overview looked like after four completed queries, one saved include, one source job of unknown result and one
// refused source job.
function realRunOverview(h) {
 const o = h.server.overviewBody(), s = o.stage1;
 s.stage1_status = 'query-ledger-active';
 s.screening_library = {available: true, project_ref: 'p', input_version: 1, ledger_state_sha256: s.ledger.state_sha256, status: 'query-ledger-active', page_size: 20};
 s.progress = {next_action: {phase_id: 'screening', reason: 'screening-required'}, phases: [{phase_id: 'screening', status: 'available', reason: 'screening-required'}]};
 const done = key => ({key, status: 'completed', outcome: 'observed'});
 s.query_execution = {status: 'ready', jobs: {a: done('a')}, query_history: {history: [done('q1'), done('q2'), done('q3'), done('q4')]}};
 s.source_execution = {jobs: {x: {status: 'execution-unknown', error: {code: 'TimeoutError'}}, y: {status: 'refused-known-unsent', error: {code: 'source-worker-configuration-unverified'}}}};
 return o;
}
const withRealRunShape = h => { h.server.papers = Array.from({length: 113}, (_, i) => ({work_id: 'w' + i, title: 'Paper ' + i, status: i === 0 ? 'include' : 'not-screened'})); const body = realRunOverview(h); h.server.override = url => url.endsWith('/overview') ? {status: 200, body} : undefined; return h; };

test('an overview of that shape makes the page request the screening library and load the candidates', async () => {
 const h = withRealRunShape(build());
 await h.run('liveRefresh')('p'); await h.settle();
 assert.equal(h.fetchLog.filter(call => REQUEST.test(call.url)).length, 1, 'the library is requested');
 assert.equal(h.rt.library?.rows.length, 113);
 assert.equal(h.rt.libraryError, null);
 assert.equal(h.rt.library.rows.filter(row => row.screening_status === 'include').length, 1);
 assert.equal(h.rt.library.total, 113);
});

test('every refresh asks again: a second, third and fourth refresh each load the library (the page must not stop asking)', async () => {
 const h = withRealRunShape(build());
 for (let i = 0; i < 4; i++) { await h.run('liveRefresh')('p'); await h.settle(); }
 assert.equal(h.fetchLog.filter(call => REQUEST.test(call.url)).length, 4);
 assert.equal(h.rt.library?.rows.length, 113);
});

test('a refresh overtaken by another one still ends with the library loaded', async () => {
 const h = withRealRunShape(build());
 const body = realRunOverview(h), release = [];
 let calls = 0;
 h.server.override = url => {
  if (!url.endsWith('/overview')) return undefined;
  calls++;
  return calls === 1 ? new Promise(resolve => release.push(() => resolve({status: 200, body}))) : {status: 200, body};
 };
 const first = h.run('liveRefresh')('p');
 await h.settle();
 const second = h.run('liveRefresh')('p');
 await second; await h.settle();
 release.splice(0).forEach(fn => fn());
 await first; await h.settle();
 assert.equal(h.rt.library?.rows.length, 113, 'the loaded library is not wiped by the overtaken refresh');
});

test('a library read that fails for any other reason is shown as a failed read, never as "no candidates"', async () => {
 const h = withRealRunShape(build());
 const base = h.server.override;
 h.server.override = (url, init) => REQUEST.test(url) ? {status: 500, body: {error: 'HTTP 500'}} : base(url, init);
 await h.run('liveRefresh')('p'); await h.settle();
 assert.equal(h.rt.library, null);
 assert.equal(h.rt.libraryError?.code, 'HTTP 500');
 assert.match(h.context.wsReadError(h.rt.libraryError), /data-ws-read-error/);
});

test('after a failed library read the next refresh asks again and loads the candidates (never stuck on an empty table)', async () => {
 const h = withRealRunShape(build());
 const base = h.server.override;
 let fail = true;
 h.server.override = (url, init) => REQUEST.test(url) && fail ? {status: 500, body: {error: 'HTTP 500'}} : base(url, init);
 await h.run('liveRefresh')('p'); await h.settle();
 assert.equal(h.rt.library, null);
 assert.ok(h.rt.libraryError);
 fail = false;
 h.fetchLog.length = 0;
 await h.run('liveRefresh')('p'); await h.settle();
 assert.equal(h.fetchLog.filter(call => REQUEST.test(call.url)).length, 1);
 assert.equal(h.rt.library?.rows.length, 113);
 assert.equal(h.rt.libraryError, null);
});
