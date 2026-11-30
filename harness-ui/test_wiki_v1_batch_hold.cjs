// The batch-reading hold is driven by progression reads, not by the local clock alone (review-601 P1-1, P2-1, P3-5).
// A hold record lives in localStorage and every tab of the Host shares it. Before this fix only the tab that started the batch and had
// read the overview ever saw it stop: after F5, in a new tab or after switching project, nothing read the progression and the page stayed
// paused until the grant expired (up to 3 hours). A failed status read dropped the hold, so the next overview read met the running batch.
// Two builds of v1_feedback_harness.cjs sharing one storage stand for two tabs of one browser. Answers are backend shapes from
// fixtures/batch_reading_status_shapes.json (PR #599 @ 24f27d1e). No network.
'use strict';
const assert = require('node:assert/strict');
const test = require('node:test');
const {build, read, slice} = require('./v1_feedback_harness.cjs');
const {shape} = require('./v1_batch_status_fixtures.cjs');

const PROG = '/api/projects/p/progression', OVERVIEW = '/api/projects/p/overview';
const OPS = read('wiki-stage1-ops.js');
// one tab: the page modules plus the Stage 1 progression readback; `server.answer` is what GET progression returns
function tab(storage, server, now) {
 const h = build({storage});
 if (now) h.clock.now = now;
 h.run(slice(OPS, '// Every status the progression route returns', 'function wsTag('));
 h.run(slice(OPS, '// ---------- progression (auto-advance) readback', '// The only write on this page'));
 h.server.override = (url, init) => {
  if (init.method !== 'GET' || !/\/progression$/.test(url)) return undefined;
  return server.answer(url);
 };
 // timers that fire at their own time (the harness's fireTimers fires every timer at once)
 h.context.setTimeout = (fn, ms) => { const t = {fn, ms, at: h.clock.now + ms, done: false}; h.timers.push(t); return t; };
 h.due = async () => { for (const t of h.timers.splice(0)) { if (t.done) continue; if (t.at <= h.clock.now) t.fn(); else h.timers.push(t); } await h.settle(); };
 return h;
}
const count = (h, url, method = 'GET') => h.fetchLog.filter(r => r.url === url && r.method === method).length;
const tick = async (h, ms = 10000) => { h.clock.now += ms; h.run('liveAutoRefreshTick')(); await h.settle(); await h.due(); };
const step = async (h, ms) => { h.clock.now += ms; await h.due(); };
// tab 1 starts (reads the overview, then a running status): the hold is in the shared storage
async function started() {
 const storage = new Map(), server = {state: 'running'};
 server.answer = () => server.state === 'down' ? {status: 500, body: {error: 'internal'}} : {status: 200, body: shape(server.state, t1.clock.now)};
 const t1 = tab(storage, server);
 await t1.run('liveRefresh')('p');
 await t1.run('wsProgLoad()'); await t1.settle();
 assert.equal(t1.run('realHoldActive()'), true, 'tab 1 holds');
 return {storage, server, t1};
}

test('F5 after the batch stopped: the reloaded tab reads the progression and drops the hold within one poll', async () => {
 const {storage, server, t1} = await started();
 // F5: the same tab comes back with nothing but the shared hold record; its first overview read is held
 const t2 = tab(storage, server, t1.clock.now);
 await t2.run('liveRefresh')('p'); await t2.settle();
 assert.equal(count(t2, OVERVIEW), 0, 'the first overview read was held');
 server.state = 'stopped_blocked';
 await tick(t2);
 assert.ok(count(t2, PROG) >= 1, 'the status was read without an overview');
 assert.equal(t2.run('realHoldActive()'), false, 'the hold is gone within one poll');
 await tick(t2);
 assert.ok(count(t2, OVERVIEW) >= 1, 'and the overview is read again');
});

test('a new tab while the initiating tab is closed: it reads the status itself; still running keeps the hold, the stop drops it', async () => {
 const {storage, server, t1} = await started();
 const t2 = tab(storage, server, t1.clock.now + 60000);
 await t2.run('liveRefresh')('p'); await t2.settle();
 await tick(t2);
 assert.ok(count(t2, PROG) >= 1);
 assert.equal(t2.run('realHoldActive()'), true, 'still running: still held');
 assert.equal(count(t2, OVERVIEW), 0);
 server.state = 'stopped_resumable';
 await tick(t2);
 assert.equal(t2.run('realHoldActive()'), false);
});

test('switching to another project: the status of the project that runs the batch is still read, and its stop drops the hold', async () => {
 const {server, t1} = await started();
 t1.run('rt.ref = "q"; rt.overview = null; rt.wsProg = null;');
 server.state = 'stopped_blocked';
 await tick(t1);
 assert.ok(count(t1, PROG) >= 2, 'GET /api/projects/p/progression, not the new project');
 assert.equal(t1.run('realHoldActive()'), false);
});

test('a failed status read keeps the hold and the last answer, retries at 8, 16, 32 s and at most 60 s, and recovers', async () => {
 const {server, t1} = await started();
 const poll = t1.run('WS_PROG_POLL_MS');
 t1.fetchLog.length = 0; // from here on: no overview read may meet the running batch
 server.state = 'down';
 const reads = () => count(t1, PROG);
 const at = [];
 for (let s = 0, before = reads(); s < 200; s++) {
  await step(t1, 1000);
  if (reads() !== before) { at.push(s + 1); before = reads(); }
 }
 const gaps = at.map((v, i) => v - (i ? at[i - 1] : 0));
 assert.equal(gaps[0], poll / 1000, 'the normal poll meets the first failure');
 assert.deepEqual(gaps.slice(1, 6), [poll / 1000, 2 * poll / 1000, 4 * poll / 1000, 60, 60], 'after failures: 8, 16, 32, then at most 60 s');
 assert.equal(t1.run('realHoldActive()'), true, 'never released by a failed read');
 assert.equal(t1.run('rt.wsProg.value.status'), 'running', 'the last answer is kept');
 assert.equal(t1.run('rt.wsProg.unreadable'), true, 'and marked as not readable now');
 assert.equal(count(t1, OVERVIEW), 0, 'no overview read meets the batch');
 server.state = 'running';
 for (let s = 0; s < 61; s++) { await step(t1, 1000); }
 assert.equal(t1.run('rt.wsProg.unreadable === true'), false, 'the Host is back: normal again');
 server.state = 'stopped_blocked';
 await step(t1, poll);
 assert.equal(t1.run('realHoldActive()'), false);
});

test('failed status reads until the grant expires: only then is the hold released', async () => {
 const {server, t1} = await started();
 const expires = t1.run('rt.wsProg.value.run.budget.grant.expires_at') * 1000;
 server.state = 'down';
 while (t1.clock.now < expires - 70000) { await step(t1, 30000); }
 assert.equal(t1.run('realHoldActive()'), true, 'held up to the grant expiry');
 while (t1.clock.now < expires + 20000) { await step(t1, 30000); }
 assert.equal(t1.run('realHoldActive()'), false, 'released once the grant has expired');
});

test('a status read held back by another hold does not drop the batch hold (P3-5)', async () => {
 const storage = new Map(), server = {answer: () => ({status: 200, body: shape('running')})};
 const h = tab(storage, server);
 await h.run('liveRefresh')('p');
 h.run('realHolds.set("batch:p", {ref: "p", kind: "batch", until: Date.now() + 3600000, estimated: false, origin: "progression", afterRead: false})');
 h.run('realHolds.set("source:x", {ref: "p", kind: "source", until: Date.now() + 60000, estimated: false, origin: "overview", afterRead: false})');
 h.run('realHoldsSave()');
 await h.run('wsProgLoad()'); await h.settle();
 assert.equal(h.run('rt.wsProg.state'), 'held');
 assert.equal(h.run('realHolds.has("batch:p")'), true, 'the batch hold stays');
});

// Follow-up review of b37d9818 (new P3): another batch of the same project still runs under another key (e.g. the old input version).
// The answer for this key is then stopped or not-started with run.resume_blocked.code stage-progression-attempt-running
// (wiki_project_progression.py:340 other = not live and self._runs.alive(ref), :371-372). That answer does not release the hold.
test('an answer that says another batch of the project is still running does not release the hold (probe and own readback)', async () => {
 const other = () => { const a = shape('stopped_resumable'); a.run.resumable = false; a.run.resume_blocked = {code: 'stage-progression-attempt-running'}; return a; };
 const {storage, server, t1} = await started();
 server.answer = () => ({status: 200, body: other()});
 // the tab that started it (own readback)
 await step(t1, t1.run('WS_PROG_POLL_MS'));
 assert.equal(t1.run('rt.wsProg.value.status'), 'stopped');
 assert.equal(t1.run('realHoldActive()'), true, 'own readback keeps the hold');
 // a reloaded tab (probe)
 const t2 = tab(storage, server, t1.clock.now);
 await t2.run('liveRefresh')('p'); await t2.settle();
 await tick(t2);
 assert.ok(count(t2, PROG) >= 1);
 assert.equal(t2.run('realHoldActive()'), true, 'probe keeps the hold');
 assert.equal(count(t2, OVERVIEW), 0);
});
