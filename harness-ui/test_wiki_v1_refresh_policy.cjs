// The refresh policy per job type (REAL_LONG_POLICY in renderer/src/real-runtime.js), the "look now" button with its confirm, and what
// follows a write that starts a long job. Why: GET /overview holds the backend's project lock for 10-45 s and a source job's guard
// waits 2 s for it (see the comment above REAL_LONG_POLICY). Every row of the table is covered below (the last test checks that).
// The page's own code runs against a fake service and a clock the test moves by hand (v1_feedback_harness.cjs). No network.
// Every overview part and every dispatch answer below is a backend shape from fixtures/long_job_shapes.json (v1_long_job_fixtures.cjs),
// whose key sets and status values test_long_job_shapes.py checks against the backend code.
'use strict';
const assert = require('node:assert/strict');
const test = require('node:test');
const {build, read, slice} = require('./v1_feedback_harness.cjs');
const B = require('./v1_batch_status_fixtures.cjs');
const F = require('./v1_long_job_fixtures.cjs');

const OVERVIEW = '/api/projects/p/overview';
const overviews = h => h.fetchLog.filter(r => r.url === OVERVIEW).length;
const posts = h => h.fetchLog.filter(r => r.method === 'POST');
const strip = html => html.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ');
const tick = async (h, ms = 0) => { h.clock.now += ms; h.run('liveAutoRefreshTick')(); await h.settle(); };
const COVERED = new Set();

// the service's overview; `state.part(h)` returns the backend overview part the test needs (or null)
async function start(part = () => null) {
 const h = build();
 const state = {part};
 h.server.override = (url, init) => {
  if (url !== OVERVIEW || init.method !== 'GET') return undefined;
  const body = h.server.overviewBody();
  const p = state.part(h);
  if (p) F.apply(body, p);
  return {status: 200, body};
 };
 await h.run('liveRefresh')('p');
 h.fetchLog.length = 0;
 h.state = state;
 return h;
}
const RESERVATION = F.SHAPES.kinds.reading.inflight.overview.models.jobs[0].reservation_seconds; // 599.5 s

// ---------- every: bootstrap and query ----------
for (const [kind, make, end, every] of [['bootstrap', h => F.bootstrap(h.clock.now, 'dispatching'), h => F.bootstrap(h.clock.now, 'success'), 75],
 ['query', h => F.query(h.clock.now, 'dispatching'), h => F.query(h.clock.now, 'success'), 30]]) {
 test(`${kind}: ticks before ${every} s do not read, the tick at ${every} s does, and it stops when the overview shows the end`, async () => {
  const h = await start(make);
  assert.equal(h.run('realLongJobs().map(j => j.kind).join()'), kind);
  await tick(h, 10000); await tick(h, (every - 20) * 1000);
  assert.equal(overviews(h), 0, 'no read before the interval');
  await tick(h, 10000);
  assert.equal(overviews(h), 1, `one read at ${every} s`);
  h.state.part = end;
  await tick(h, every * 1000);                  // reads once more and sees the end
  assert.equal(overviews(h), 2);
  assert.equal(h.run('realLongJobs().length'), 0, 'the terminal shape is not in flight');
  h.fetchLog.length = 0;
  await tick(h, 10000); await tick(h, 30000); await tick(h, 30000);
  assert.equal(overviews(h), 0, 'nothing in flight: the timer reads nothing');
  COVERED.add(kind);
 });
}
test('the moment right after a dispatch is in flight too: a bootstrap job in dispatch-unobserved is a bootstrap, a query row in dispatch-unobserved is a query', async () => {
 const b = await start(h => F.bootstrap(h.clock.now, 'dispatch-unobserved'));
 assert.equal(b.run('realLongJobs().map(j => j.kind).join()'), 'bootstrap', 'not mistaken for a query (it used to be: read every 30 s instead of 75 s)');
 const q = await start(h => F.query(h.clock.now, 'dispatch-unobserved'));
 assert.equal(q.run('realLongJobs().map(j => j.kind).join()'), 'query');
});
test('a query that ended in execution-unknown (stage1_status query-action-execution-unknown) is not polled every 30 s forever', async () => {
 const h = await start(g => F.query(g.clock.now, 'failure'));
 assert.equal(h.run('realLongJobs().length'), 0);
 for (let i = 0; i < 12; i++) await tick(h, 30000);
 assert.equal(overviews(h), 0, 'six minutes, no read: the state will not change by itself');
 const b = await start(g => F.bootstrap(g.clock.now, 'failure'));
 assert.equal(b.run('realLongJobs().length'), 0, 'a bootstrap that ended in execution-unknown is not in flight');
});

// ---------- hold: source, reading, follow-up, unknown ----------
test('source: no /overview before its own timeout (60 s default + 10 s grace, not the 600 s grant expiry), then one', async () => {
 const g = await start(h => F.source(h.clock.now, 'running'));
 for (let i = 0; i < 6; i++) await tick(g, 10000);
 assert.equal(overviews(g), 0);
 await tick(g, 20000);
 assert.equal(overviews(g), 1);
 COVERED.add('source');
});
test('reading: no /overview before started_at + reservation_seconds (+ grace) of its models.jobs row, then one', async () => {
 const g = await start(h => F.reading(h.clock.now, 'running'));
 assert.equal(g.run('realLongJobs().map(j => j.kind).join()'), 'reading');
 await tick(g, (RESERVATION + 5) * 1000);
 assert.equal(overviews(g), 0, 'inside the reservation + grace');
 await tick(g, 10000);
 assert.equal(overviews(g), 1);
 COVERED.add('reading');
});
test('sourceFollowup: the parse after a fetch is held until the original fetch deadline, then one read', async () => {
 const g = await start(h => F.source(h.clock.now, 'followup', {followupDeadlineIn: 50}));
 assert.equal(g.run('realLongJobs().map(j => j.kind).join()'), 'sourceFollowup');
 for (let i = 0; i < 5; i++) await tick(g, 10000);
 assert.equal(overviews(g), 0, '50 s in, deadline 50 s + 10 s grace');
 await tick(g, 20000);
 assert.equal(overviews(g), 1);
 COVERED.add('sourceFollowup');
});
test('unknown: an active model job whose models.jobs row is missing (older than the 32 rows) is held like a reading, with a fallback limit, and the bar says so in three languages', async () => {
 const g = await start(h => F.reading(h.clock.now, 'running', {withoutRow: true}));
 assert.equal(g.run('realLongJobs().map(j => j.kind).join()'), 'unknown');
 assert.equal(g.run('realHoldActive()'), true, 'held (it used to be let through)');
 assert.match(strip(g.context.realHoldBar()), /有一个未识别类型的作业在进行/);
 g.app.lang = 'en'; assert.match(strip(g.context.realHoldBar()), /A job of a kind the page does not recognize is running/);
 g.app.lang = 'tw'; assert.match(strip(g.context.realHoldBar()), /有一個未識別類型的作業在進行/);
 g.app.lang = 'zh';
 for (let i = 0; i < 29; i++) await tick(g, 10000);
 assert.equal(overviews(g), 0, 'no read for the 300 s fallback');
 await tick(g, 20000);
 assert.equal(overviews(g), 1);
 COVERED.add('unknown');
});
// The Stage 1 batch reading (background continuation, fixtures/batch_reading_status_shapes.json): the page learns of it from the
// progression status (wiki-stage1-ops.js), not from the overview.
test('batch: a running background batch is held like a reading until its grant expires, only the status read goes out, and the stop releases it with one read', async () => {
 const g = await start();
 const ops = read('wiki-stage1-ops.js');
 g.run(slice(ops, '// Every status the progression route returns', 'function wsTag('));
 g.run(slice(ops, '// ---------- progression (auto-advance) readback', '// The only write on this page'));
 const PROG = '/api/projects/p/progression', progs = () => g.fetchLog.filter(r => r.url === PROG).length;
 let answer = B.shape('running', g.clock.now);
 const overview = g.server.override;
 g.server.override = (url, init) => url === PROG && init.method === 'GET' ? {status: 200, body: answer} : overview(url, init);
 await g.run('wsProgLoad()'); await g.settle();
 assert.equal(g.run('realLongJobs().map(j => j.kind).join()'), 'batch');
 assert.equal(g.run('realHoldActive()'), true, 'held');
 assert.equal(g.run('[...realHolds.values()].find(h => h.kind === "batch").until'), (answer.run.budget.grant.expires_at + 10) * 1000, 'until the grant expires (+ grace)');
 for (let i = 0; i < 30; i++) { await tick(g, 10000); g.fireTimers(); await g.settle(); }
 assert.equal(overviews(g), 0, 'five minutes of a running batch: no overview read');
 assert.ok(progs(g) >= 30, 'the status read went out every poll (a batch-only hold lets it through)');
 // a source fetch the batch started shows up: now the status read is held too
 g.run('realHolds.set("source:x", {ref: "p", kind: "source", until: Date.now() + 60000, estimated: false, origin: "overview", afterRead: false})');
 const before = progs(g);
 g.clock.now += 8000; g.fireTimers(); await g.settle();
 assert.equal(progs(g), before, 'with a source hold in flight the status read waits');
 g.run('realHolds.delete("source:x")');
 answer = B.shape('stopped_blocked', g.clock.now);
 g.clock.now += 8000; g.fireTimers(); await g.settle();
 assert.equal(g.run('realHoldActive()'), false, 'the stop releases the hold');
 await tick(g, 10000);
 assert.equal(overviews(g), 1, 'and the overview is read once');
 await tick(g, 10000); await tick(g, 10000);
 assert.equal(overviews(g), 1, 'nothing in flight: no more reads');
 COVERED.add('batch');
});
test('a known reading does not carry the unrecognized-job line', async () => {
 const g = await start(h => F.reading(h.clock.now, 'running'));
 assert.doesNotMatch(strip(g.context.realHoldBar()), /有一个未识别类型的作业在进行/);
});

test('several kinds in flight: one hold row and nothing is read', async () => {
 const g = await start(h => { const part = F.source(h.clock.now, 'running'); Object.assign(part.stage1, F.bootstrap(h.clock.now, 'dispatching').stage1); return part; });
 await tick(g, 30000); await tick(g, 30000);
 assert.equal(overviews(g), 0, 'the bootstrap alone would have been read at 75 s; the source holds');
});

// ---------- the "look now" button ----------
test('the button asks first while a source fetch or reading is in flight: cancel reads nothing, confirm reads', async () => {
 const g = await start(h => F.source(h.clock.now, 'running'));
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
 for (const make of [() => null, h => F.bootstrap(h.clock.now, 'dispatching'), h => F.query(h.clock.now, 'dispatching')]) {
  const h = await start(make);
  await h.run('realRefreshByHand')(); await h.settle();
  assert.equal(h.rt.refreshConfirm, undefined);
  assert.equal(overviews(h), 1);
 }
});

// ---------- after a write ----------
// the answers: the backend's 2xx bodies (fixture), and two ordinary intake receipts (project_intake.py:276, status saved)
const answerFor = (h, tail, operation) => tail === 'stage1/sources/execute' ? F.answer('source', h.clock.now)
 : tail === 'stage1/query-bootstrap' ? F.answer('bootstrap', h.clock.now)
 : tail === 'stage1/query-execute' ? F.answer('query', h.clock.now)
 : tail === 'models/actions' ? (a => { a.job.operation = operation; return a; })(F.answer('reading', h.clock.now))
 : {status: 'saved', replayed: false};
async function write(tail, body, {operation = 'analyze-full-paper', answer} = {}) {
 const h = await start(g => { const part = F.source(g.clock.now, 'running'); part.stage1.source_execution.jobs = {}; return part; }); // a grant, no job yet
 h.server.override = (inner => (url, init) => {
  if (init.method === 'POST' && url.endsWith('/' + tail)) return {status: 200, body: answer ? answer(h) : answerFor(h, tail, operation)};
  return inner(url, init);
 })(h.server.override);
 await h.run('livePost')(tail, body);
 await h.settle();
 return h;
}
test('a source fetch dispatched: no read after the write, none before its own limit, one at it', async () => {
 const h = await write('stage1/sources/execute', {grant_ref: 'grant-1'});
 assert.equal(overviews(h), 0, 'no read right after the write');
 assert.equal(posts(h).length, 1);
 await tick(h, 60000);
 assert.equal(overviews(h), 0);
 assert.match(strip(h.context.wsActText(h.rt.act, '')), /作业进行中，为避免干扰暂停自动刷新，预计 \d+ 秒后查看结果/);
 await tick(h, 21000);
 assert.equal(overviews(h), 1);
});
test('a reading dispatched with the real models/actions answer (status saved, model_status queued, job row): no read after the write, held until the job\'s own limit', async () => {
 const h = await write('models/actions', {offer_ref: F.SHAPES.kinds.reading.dispatch.answer.offer_ref});
 assert.equal(overviews(h), 0, 'no read right after the write (it used to read once: the answer was checked for status running)');
 assert.equal(h.run('realHoldActive()'), true);
 assert.equal(h.rt.act.outcome, 'queued', 'shown as handed to the worker, not as saved');
 await tick(h, (RESERVATION - 10) * 1000);
 assert.equal(overviews(h), 0);
 await tick(h, 30000);
 assert.equal(overviews(h), 1, 'one read at started_at + reservation_seconds + grace');
});
test('plan-search is not a long job: its models/actions answer is followed by a read at once', async () => {
 const p = await write('models/actions', {}, {operation: 'plan-search'});
 assert.equal(overviews(p), 1);
 assert.equal(p.run('realHoldActive()'), false);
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
 assert.deepEqual([...table].sort(), ['batch', 'bootstrap', 'query', 'reading', 'source', 'sourceFollowup', 'unknown']);
 for (const kind of table) assert.ok(COVERED.has(kind), 'no test for ' + kind);
});
