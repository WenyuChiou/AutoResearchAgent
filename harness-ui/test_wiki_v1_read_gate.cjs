// Review fixes for the refresh policy (review-v1-refresh-policy-1129): while a source fetch or reading is in flight the page sends no
// project GET at all, whatever the entry (timer, project switch, home list, Stage tab, "read again", paper, paging, chat, progression),
// unless the researcher confirmed. The backend lock is process-wide, so the hold belongs to the Host, not to one project.
// The page's own code runs against a fake service and a clock the test moves by hand (v1_feedback_harness.cjs). No network.
// Fixtures follow the real backend shapes: models.jobs is a list of rows with operation/started_at/reservation_seconds, models.active_jobs rows
// carry only key/status/input_version/brief_sha256 (project_model.py:1128-1156); a source job row has key/grant_ref/status (and no start time or deadline,
// project_stage1_source_service.py:1105-1126); the execute answer carries dispatch:{submitted,status} (project_stage1_source_http.py:63-77).
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const test = require('node:test');
const {build, sha} = require('./v1_feedback_harness.cjs');
const F = require('./v1_long_job_fixtures.cjs');

const OVERVIEW = '/api/projects/p/overview';
const overviews = h => h.fetchLog.filter(r => r.url === OVERVIEW).length;
const gets = h => h.fetchLog.filter(r => r.method === 'GET' && /^\/api\/(projects|v9\/chat\/state)/.test(r.url));
const posts = h => h.fetchLog.filter(r => r.method === 'POST');
const strip = html => html.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ');
const sec = h => Math.floor(h.clock.now / 1000);
const tick = async (h, ms = 0) => { h.clock.now += ms; h.run('liveAutoRefreshTick')(); await h.settle(); };
// a running source job, the backend shape (fixtures/long_job_shapes.json kinds.source.inflight)
const sourceJob = (body, h) => F.apply(body, F.source(h.clock.now, 'running'));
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
const hold = (h, ref = 'p', ms = 100000) => h.run(`realHolds.set('k', {ref: '${ref}', kind: 'source', until: Date.now() + ${ms}, estimated: false, origin: 'overview', afterRead: false})`);

// ---------- P1-2: one gate, every request site ----------
// Every request site found in the code is classified here. A site that is not listed fails the test, so a new entry cannot slip past the gate.
const LOCKED = [/^\/api\/projects$/, /^\/api\/projects\/$/, /^\/api\/projects\/actions\/$/, /^\/api\/v9\/chat\/state$/,
 // materials_http.py:16-21 material_project -> projects.read under the intake lock (project_intake.py:736): held (GET read, POST register/import/upload)
 /^\/api\/v9\/materials$/, /^\/api\/v9\/files\/$/, /^\/api\/v9\/(register|import-packet|upload\/(start|chunk|finish))$/];
const LOCKED_TAILS = ['connections', 'harness-record/stage-', 'history', 'models/actions', 'models/actions/', 'models/native', 'models/outputs/', 'overview', 'progression', 'stage1-run-grant',
 'stage1/atlas/', 'stage1/screening-detail/', 'stage1/screening/', 'stage2', 'stage2/actions', 'stage2/continuation', 'stage2/selection', 'stage3/planning', 'stage3/planning/', 'stage3/planning/decide'];
// tails that the code only POSTs to (never a GET): nothing to gate
// stage1/reading-review: real-runtime.js builds its path only to recognise the reply of its own POST (realNotesStart)
const WRITE_ONLY_TAILS = ['models/retire', 'stage1/reading-review'];
// not project-store routes (materials, uploads, chat actions, the V7 native case): no gate; none of them is a project GET
// upload/abort is a cancel (it takes the lock only for a quick project read, materials_http.py:82-84) and stays reachable; packets/, workflows/,
// workflow/prepare and draft call store methods only (materials_http.py:52-54, 64-69, no material_project); /api/v7/stage1/ is the V7 native case,
// not read in the backend by this review
const EXEMPT = [/^\/api\/v9\/chat\/$/, /^\/api\/v7\/stage1\//, /^\/api\/v9\/(draft|packets\/|upload\/abort|workflow\/prepare|workflows\/)/];
function sites() {
 const files = fs.readdirSync(__dirname).filter(n => n.endsWith('.js')).concat(fs.readdirSync(path.join(__dirname, 'renderer/src')).filter(n => n.endsWith('.js')).map(n => 'renderer/src/' + n));
 const literals = new Set(), tails = new Set();
 for (const file of files) {
  const text = fs.readFileSync(path.join(__dirname, file), 'utf8');
  for (const m of text.matchAll(/['"`](\/api\/[A-Za-z0-9_\/${}.\-]*)/g)) literals.add(m[1]);
  for (const m of text.matchAll(/projectPath\(\s*[^,)]+?\s*,\s*['"`]([^'"`]*)/g)) tails.add(m[1].replace(/\$\{[^}]*\}.*$/, '').replace(/\/$/, m[1].includes('${') ? '/' : ''));
 }
 return {literals: [...literals], tails: [...tails]};
}
test('every request site in the code is classified: locked read (gated) or exempt', () => {
 const {literals, tails} = sites();
 const unknown = [];
 for (const literal of literals) if (!LOCKED.some(re => re.test(literal)) && !EXEMPT.some(re => re.test(literal))) unknown.push(literal);
 for (const tail of tails) if (!WRITE_ONLY_TAILS.includes(tail) && !LOCKED_TAILS.includes(tail) && !LOCKED_TAILS.includes(tail + '/')) unknown.push('projectPath tail ' + tail);
 assert.deepEqual(unknown, [], 'request sites that are not classified (add them to LOCKED or EXEMPT, with the reason):\n' + unknown.join('\n'));
});

test('with a hold on, no project GET leaves for any locked site; reads the page started show only a status line, a read after a click asks; after the confirm they go out', async () => {
 const h = await start();
 hold(h);
 const urls = ['/api/projects', '/api/projects/actions/k1', '/api/v9/chat/state?project=p', ...LOCKED_TAILS.map(tail => '/api/projects/p/' + tail + (tail.endsWith('/') || tail.endsWith('-') ? 'x' : ''))];
 for (const url of urls) {
  await assert.rejects(h.run(`fetch(${JSON.stringify(url)})`), error => error.message === 'read-held-by-long-job', url);
 }
 await h.settle();
 assert.equal(gets(h).length, 0, 'not one project GET was sent');
 assert.ok(!h.rt.refreshConfirm, 'reads the page started by itself open no dialog');
 assert.equal(h.rt.autoReadHeld, true);
 assert.match(strip(h.context.realHoldBar()), /已暂停自动读取/);
 assert.doesNotMatch(h.context.realHoldBar(), /data-ws-refresh-confirm-box/);
 h.app.lang = 'en'; assert.match(strip(h.context.realHoldBar()), /Automatic reading is paused/);
 h.app.lang = 'tw'; assert.match(strip(h.context.realHoldBar()), /已暫停自動讀取/);
 h.app.lang = 'zh';
 // a click elsewhere does not turn the next automatic read into an asked one (no time window: the read itself says who asked)
 await h.click(h.control({'data-v1-something': ''}));
 await assert.rejects(h.run('fetch("/api/projects/p/history")'), /read-held-by-long-job/);
 await h.settle();
 assert.ok(!h.rt.refreshConfirm, 'a background read right after an unrelated click opens no dialog');
 // a read the researcher asked for (a click on a paper: liveRequest(..., {user: true})) asks in the confirm box
 await h.click(h.control({'data-real-paper': '0'}));
 await h.settle();
 assert.equal(h.rt.refreshConfirm, true, 'the page asks');
 await h.click(h.control({'data-ws-refresh-confirm': 'yes'})); await h.settle();
 assert.ok(overviews(h) >= 1, 'after the confirm the reads go out');
 // exempt routes are never held
 await h.run('fetch("/v7-case.json")');
 assert.ok(h.fetchLog.some(r => r.url === '/v7-case.json'));
});

test('the entries that read through liveRequest are held: refresh, project switch, "read again", stale retry', async () => {
 const h = await start();
 hold(h);
 await h.run('liveRefresh')('p', {list: true}); await h.settle();
 assert.equal(gets(h).length, 0, 'liveRefresh (timer, reload button, switch of project)');
 await h.run('liveRefresh')('q'); await h.settle();
 assert.equal(gets(h).length, 0, 'a switch to another project sends nothing, and does not clear the hold');
 assert.equal(h.run('realHoldActive()'), true);
 await assert.rejects(h.run('realRestate("q")'), /read-held-by-long-job/);
 assert.equal(gets(h).length, 0, 'the stale-state re-read goes through the same gate');
 await h.run('realRefreshByHand')();
 assert.equal(gets(h).length, 0, 'the manual button only asks');
});

test('the hold belongs to the Host: it survives a project switch and a reload of the page', async () => {
 const h = await start();
 hold(h);
 h.rt.ref = 'q'; h.rt.overview = null;
 assert.equal(h.run('realHoldActive()'), true, 'a hold made for p still holds on q');
 h.run('realHoldsSave()');
 h.run('realHolds.clear()');
 assert.equal(h.run('realHoldActive()'), false);
 h.run('realHoldsLoad()');
 assert.equal(h.run('realHoldActive()'), true, 'read back from localStorage after F5');
});

// ---------- R-P2-1: one hold list for every tab ----------
test('a second tab of the same browser sees the hold: on load, and live through the storage event; an expired record holds nothing', async () => {
 const storage = new Map();
 const a = build({storage}), b = build({storage});
 a.run(`realHoldsLoad(); realHolds.set('k', {ref: 'p', kind: 'source', until: Date.now() + 100000, estimated: false, origin: 'dispatch', afterRead: false}); realHoldsSave()`);
 const c = build({storage}); // a tab opened now
 assert.equal(c.run('realHoldActive()'), true, 'a newly opened tab is held from its first request');
 await assert.rejects(c.run('fetch("/api/projects")'), /read-held-by-long-job/);
 assert.equal(c.fetchLog.filter(r => r.url === '/api/projects').length, 0);
 assert.equal(b.run('realHoldActive()'), false, 'tab b loaded before the hold and has not heard yet');
 for (const fn of b.windowHandlers.storage || []) fn({key: 'v1-long-holds'});
 assert.equal(b.run('realHoldActive()'), true, 'the storage event brings it over');
 // tab a settles it (the job ended): the others follow
 a.run(`realHolds.clear(); realHoldsSave()`);
 for (const fn of b.windowHandlers.storage || []) fn({key: 'v1-long-holds'});
 assert.equal(b.run('realHoldActive()'), false);
 // an expired record is ignored, and one long past its expiry is dropped from the list
 const d = build({storage});
 d.run(`realHolds.set('old', {ref: 'p', kind: 'source', until: Date.now() - 1000, estimated: false, origin: 'dispatch', afterRead: false}); realHolds.set('stale', {ref: 'p', kind: 'source', until: Date.now() - 3600000, estimated: false, origin: 'dispatch', afterRead: false}); realHoldsSave()`);
 const e = build({storage});
 assert.equal(e.run('realHoldActive()'), false, 'past its expiry: no hold');
 await e.run('fetch("/api/projects")');
 assert.equal(e.fetchLog.filter(r => r.url === '/api/projects').length, 1, 'the read goes out');
 assert.deepEqual(JSON.parse(e.run('JSON.stringify([...realHolds.keys()])')), ['old'], 'the record an hour past its expiry is gone');
});
test('a newly opened tab learns of a job from its first overview and writes it to the shared list', async () => {
 const storage = new Map();
 const h = build({storage});
 h.server.override = (url, init) => { if (url !== OVERVIEW || init.method !== 'GET') return undefined; const body = h.server.overviewBody(); F.apply(body, F.reading(h.clock.now, 'running')); return {status: 200, body}; };
 await h.run('liveRefresh')('p');
 const other = build({storage});
 assert.equal(other.run('realHoldActive()'), true, 'another tab opened after that read is held');
 assert.equal(other.run('[...realHolds.values()][0].kind'), 'reading');
});

// ---------- P3: the page's first read ----------
test('the gate is installed before runtime.js sends its first read; a held first read waits without an error or a dialog and runs when the hold ends', async () => {
 const build7 = fs.readFileSync(path.join(__dirname, 'build_v7.py'), 'utf8');
 const order = build7.match(/modules = \(([^)]*)\)/)[1].split(',').map(s => s.trim().replace(/'/g, ''));
 assert.equal(order[0], 'real-gate.js', 'the gate is the first module of /app.js');
 assert.ok(order.indexOf('real-gate.js') < order.indexOf('runtime.js'));
 assert.match(build7, /SOURCE_NAMES = \([^)]*"real-gate\.js"/);
 const storage = new Map();
 const h = build({storage});
 h.run(`realHolds.set('k', {ref: 'p', kind: 'source', until: Date.now() + 60000, estimated: false, origin: 'dispatch', afterRead: false}); realHoldsSave()`);
 const runtime = fs.readFileSync(path.join(__dirname, 'renderer/src/runtime.js'), 'utf8');
 const boot = runtime.slice(runtime.indexOf('function liveBoot('), runtime.indexOf('\nliveBoot();'));
 Object.assign(h.context, {location: {hash: ''}, liveSavedProject: () => null, liveRecover: async () => {}});
 h.run(boot);
 h.fetchLog.length = 0;
 await h.run('liveBoot()'); await h.settle();
 assert.equal(h.fetchLog.filter(r => r.url === '/api/projects').length, 0, 'the project list was not sent');
 assert.equal(h.rt.bootHeld, true);
 assert.equal(h.rt.error, '', 'no read failure is shown');
 assert.ok(!h.rt.refreshConfirm, 'no dialog');
 assert.equal(h.rt.autoReadHeld, true, 'the status line says automatic reading is paused');
 await tick(h, 30000);
 assert.equal(h.fetchLog.filter(r => r.url === '/api/projects').length, 0, 'still held');
 await tick(h, 31000);
 assert.equal(h.fetchLog.filter(r => r.url === '/api/projects').length, 1, 'the first read runs once the hold has ended');
 assert.equal(h.rt.bootHeld, false);
});

// ---------- P1-1: write entries ----------
test('writes are not sent and the controls are greyed out with the reason while a source fetch or reading is in flight', async () => {
 const h = await start();
 hold(h);
 assert.match(strip(h.context.wsLock()), /取源\/阅读进行中，完成后再操作/);
 h.app.lang = 'en'; assert.match(h.context.wsLock(), /A source fetch or reading is running; do this when it has finished/);
 h.app.lang = 'tw'; assert.match(h.context.wsLock(), /取得來源／閱讀進行中，完成後再操作/);
 h.app.lang = 'zh';
 const write = {disabled: false, dataset: {}, getAttribute: () => null}, refresh = {disabled: false, dataset: {}, getAttribute: name => name === 'data-live-action' ? 'refresh' : null, matches: () => true};
 h.app.el.querySelectorAll = selector => selector === '[data-v1-write]' ? [write] : [];
 h.context.realGrayWrites(h.app);
 assert.equal(write.disabled, true);
 h.documentStub.querySelector = selector => selector === '[data-v7-screen]' ? {value: 'include'} : selector === '[data-v7-screen-note]' ? {value: 'because'} : null;
 h.rt.paperDetail = {row: {work_id: 'w1'}, binding: {ledger_state_sha256: h.rt.overview.stage1.ledger.state_sha256}, project_ref: 'p', input_version: 1, brief_sha256: sha('b')};
 await h.click(h.control({'data-v1-write': '', 'data-v7-workflow': 'screen'})); await h.settle();
 assert.equal(posts(h).length, 0, 'no write was sent');
 assert.equal(h.rt.act.state, 'not-sent');
 assert.match(strip(h.context.wsActText(h.rt.act, '')), /取源\/阅读进行中，完成后再操作/);
});

/// ---------- P1-3 / R-P1: real backend shapes (fixtures/long_job_shapes.json) ----------
test('plan-search is not mistaken for a reading: active_jobs has no operation, the models.jobs row of the same key has it', async () => {
 const h = await start((body, g) => F.apply(body, F.reading(g.clock.now, 'running', {operation: 'plan-search'})));
 assert.equal(h.run('realLongJobs().length'), 0, 'no long job');
 await tick(h); await tick(h, 10000);
 assert.ok(overviews(h) >= 1, 'the page keeps reading while a plan is made');
});
test('an analyze-full-paper reading is held until started_at + reservation_seconds (+ grace), read from its models.jobs row', async () => {
 const reservation = F.SHAPES.kinds.reading.inflight.overview.models.jobs[0].reservation_seconds;
 const h = build();
 h.server.override = (url, init) => {
  if (url !== OVERVIEW || init.method !== 'GET') return undefined;
  return {status: 200, body: F.apply(h.server.overviewBody(), F.reading(h.clock.now, 'running'))};
 };
 await h.run('liveRefresh')('p'); h.fetchLog.length = 0;
 const jobs = h.run('realLongJobs()');
 assert.equal(jobs.length, 1); assert.equal(jobs[0].kind, 'reading');
 await tick(h); await tick(h, (reservation + 5) * 1000);
 assert.equal(overviews(h), 0, 'inside reservation + grace');
 await tick(h, 10000);
 assert.equal(overviews(h), 1);
});
test('the terminal model job shapes (content-review-pending, failed-or-unknown) are not in flight', async () => {
 for (const phase of ['success', 'failure']) {
  const h = await start((body, g) => F.apply(body, F.reading(g.clock.now, phase)));
  assert.equal(h.run('realLongJobs().length'), 0, phase);
 }
});
test('the in-flight card names the planning step for a plan-search whose active_jobs row has no operation', async () => {
 const h = await start((body, g) => F.apply(body, F.reading(g.clock.now, 'running', {operation: 'plan-search'})));
 assert.match(strip(h.context.wsInflightNote()), /检索规划/);
});

// ---------- P2 ----------
test('a source job is held for its own timeout, not for the grant expiry: 60 s default, the offer value when the page has one', async () => {
 const h = await start(sourceJob);
 h.run('realHoldSync()');
 let note = h.run('realLongPauseNote()');
 assert.ok(note.seconds > 60 && note.seconds <= 70, 'about 60 s + grace, not the grant expiry: ' + note.seconds);
 assert.equal(note.estimated, true, 'the default is an estimate');
 h.run('realHolds.clear(); realHoldsSave()');
 h.rt.sourceOffer = {document: {limits: {timeout_seconds: 90}}};
 h.run('realHoldSync()');
 note = h.run('realLongPauseNote()');
 assert.ok(note.seconds > 90 && note.seconds <= 100, String(note.seconds));
 assert.equal(note.estimated, false);
});
test('the dispatch answers the backend gives when nothing was started are not in flight: worker not started, replay, refusal, a run that already ended', async () => {
 const now = Date.now();
 const src = F.SHAPES.kinds.source.dispatch.not_dispatched_answers;
 const cases = [
  ['stage1/sources/execute', F.answer('source', now, src.start_unobserved)],          // project_source_dispatcher.py:89/:96
  ['stage1/sources/execute', F.answer('source', now, src.replayed)],                  // project_intake.py:172 + dispatcher :53
  ['stage1/sources/execute', (a => { delete a.dispatch; return a; })(F.answer('source', now))], // no dispatcher connected: no dispatch key
  ['stage1/query-bootstrap', F.answer('bootstrap', now, {replayed: true})],
  ['stage1/query-execute', F.answer('query', now, {replayed: true})],
  ['models/actions', F.answer('reading', now, {replayed: true})],
  ['models/actions', (a => { a.job.status = 'failed-or-unknown'; return a; })(F.answer('reading', now))] // the run ended before the answer was built
 ];
 for (const [tail, answer] of cases) {
  const h = await start();
  const started = h.run(`realLongDispatch(${JSON.stringify(tail)}, {grant_ref: 'grant-1'}, ${JSON.stringify(answer)})`);
  assert.equal(started, false, tail + ' ' + JSON.stringify(answer).slice(0, 160));
  assert.equal(h.run('realHolds.size'), 0);
 }
});
test('R-P1: every dispatch answer of the backend is recognised as a start (all four kinds)', async () => {
 const now = Date.now();
 for (const [tail, name, hold] of [['stage1/sources/execute', 'source', true], ['models/actions', 'reading', true], ['stage1/query-bootstrap', 'bootstrap', false], ['stage1/query-execute', 'query', false]]) {
  const h = await start();
  assert.equal(h.run(`realDispatchStarted(${JSON.stringify(tail)}, ${JSON.stringify(F.answer(name, now))})`), true, tail);
  assert.equal(h.run(`realLongDispatch(${JSON.stringify(tail)}, {grant_ref: 'grant-1'}, ${JSON.stringify(F.answer(name, now))})`), true, tail);
  assert.equal(h.run('realHoldActive()'), hold, tail + (hold ? ' holds' : ' is read on its interval'));
 }
 // a reading whose job is already running when the answer is built (the worker started first, project_model.py:1875-1885)
 const h = await start();
 const running = F.answer('reading', now); running.job.status = 'running';
 assert.equal(h.run(`realDispatchStarted('models/actions', ${JSON.stringify(running)})`), true);
});
test('an unsent answer (refused-known-unsent) starts no wait', async () => {
 const h = await start();
 h.server.override = (url, init) => init.method === 'POST' && url.endsWith('/stage1/query-execute') ? {status: 200, body: {status: 'refused-known-unsent', error: {code: 'ledger-capacity'}}} : undefined;
 await h.run('livePost')('stage1/query-execute', {}); await h.settle();
 assert.equal(h.rt.act.outcome, 'unsent');
 assert.ok(!h.rt.act.waiting, 'not waiting');
 assert.equal(h.run('realHolds.size'), 0);
});
test('bootstrap is read every 75 s (30 s met two long reads in a row); query stays at 30 s', async () => {
 const policy = build().run('JSON.stringify(REAL_LONG_POLICY)');
 const table = JSON.parse(policy);
 assert.equal(table.bootstrap.seconds, 75);
 assert.equal(table.query.seconds, 30);
});
test('a hold found by the first read after F5 says what that read may have done; one made by this page does not', async () => {
 const h = await start(sourceJob);
 h.run('realHoldSync()');
 const bar = h.context.realHoldBar();
 assert.match(strip(bar), /刚才这次读取可能已经打断了这个取源\/阅读/);
 assert.match(strip(bar), /结果未知/);
 assert.match(strip(bar), /目前需要重启服务/);
 assert.doesNotMatch(strip(bar), /恢复所有权/);
 const g = await start();
 g.run('realLongDispatch("stage1/sources/execute", {grant_ref: "g1"}, {status: "saved", job_status: "queued", replayed: false, dispatch: {submitted: true}})');
 assert.doesNotMatch(strip(g.context.realHoldBar()), /刚才这次读取可能已经打断/);
 h.app.lang = 'en';
 assert.match(strip(h.context.realHoldBar()), /may have interrupted this source fetch or reading/);
 h.app.lang = 'tw';
 assert.match(strip(h.context.realHoldBar()), /可能已經打斷了這個取得來源／閱讀/);
});

// ---------- P3 ----------
test('the seconds count down (worked out when drawn) and the bar carries a live counter', async () => {
 const h = await start();
 h.run('realLongDispatch("stage1/sources/execute", {grant_ref: "g1"}, {status: "saved", job_status: "queued", replayed: false, dispatch: {submitted: true}})');
 const first = h.run('realLongPauseNote()').seconds;
 h.clock.now += 20000;
 const later = h.run('realLongPauseNote()').seconds;
 assert.equal(first - later, 20);
 assert.match(h.context.realHoldBar(), /data-ws-hold-until="\d+"/);
 assert.match(strip(h.context.wsLongPauseText()), new RegExp('预计 ' + later + ' 秒'));
});
test('the time a hold keeps the page from reading is not counted as waiting for a result', async () => {
 const h = await start();
 h.server.override = (inner => (url, init) => init.method === 'POST' && url.endsWith('/stage1/screen') ? {status: 200, body: {status: 'saved', query_status: 'dispatch-unobserved'}} : inner(url, init))(h.server.override);
 h.documentStub.querySelector = selector => selector === '[data-v7-screen]' ? {value: 'include'} : selector === '[data-v7-screen-note]' ? {value: 'because'} : null;
 h.rt.paperDetail = {row: {work_id: 'w1'}, binding: {ledger_state_sha256: h.rt.overview.stage1.ledger.state_sha256}, project_ref: 'p', input_version: 1, brief_sha256: sha('b')};
 await h.click(h.control({'data-v1-write': '', 'data-v7-workflow': 'screen'})); await h.settle();
 assert.equal(h.rt.act.waiting, true);
 hold(h, 'p', 20 * 60 * 1000);
 for (let i = 0; i < 6; i++) await tick(h, 60000); // 6 minutes under the hold
 h.run('realHolds.clear()');
 await tick(h, 60000);
 assert.equal(h.rt.act.waiting, true, 'not timed out: only a minute of real waiting');
 for (let i = 0; i < 60 && !h.rt.act.waitTimedOut; i++) await tick(h, 10000);
 assert.equal(h.rt.act.waitTimedOut, true);
 assert.equal(h.rt.act.waitMinutes, 5, 'the minutes in the text are the minutes counted (a one-minute wait plus four more, to the 5-minute limit)');
 assert.doesNotMatch(strip(h.context.wsActText(h.rt.act, '')), /页面不再自动读取。/);
 assert.match(strip(h.context.wsActText(h.rt.act, '')), /等了 5 分钟（作业暂停读取的时间不算）/);
});
test('scroll positions are restored by what the box is, not by its position', async () => {
 const h = await start();
 const box = (cls, head, top) => ({scrollTop: top, className: cls, dataset: {}, closest: () => ({querySelector: () => ({textContent: head})})});
 let boxes = [box('ws-scroll', 'Candidates', 300), box('ws-scroll', 'Plan', 80)];
 h.app.el.querySelectorAll = () => boxes;
 h.hooks.render = () => { boxes = [box('ws-scroll', 'New table', 0), box('ws-scroll', 'Plan', 0), box('ws-scroll', 'Candidates', 0)]; };
 h.context.window.scrollY = 0;
 h.context.render(h.app);
 const byHead = Object.fromEntries(boxes.map(b => [b.closest().querySelector().textContent, b.scrollTop]));
 assert.deepEqual(byHead, {'New table': 0, Plan: 80, Candidates: 300});
});
test('while a hold is on, the selected paper carries the note that the record is from before the pause', () => {
 const ops = fs.readFileSync(path.join(__dirname, 'wiki-stage1-ops.js'), 'utf8');
 assert.match(ops, /realHoldActive\(\) \? `<p class="wiki-s1-muted" role="status" data-ws-hold-stale>/);
});

test('the first read after F5 loads its whole set even though its own overview sets up a hold (candidates are not cut off)', async () => {
 const h = build();
 h.server.override = (url, init) => { if (url !== OVERVIEW || init.method !== 'GET') return undefined; const body = h.server.overviewBody(); sourceJob(body, h); return {status: 200, body}; };
 await h.run('liveRefresh')('p');
 assert.equal(h.run('realHoldActive()'), true);
 assert.equal(h.rt.library?.rows.length, 2, 'the candidate list was read in the same refresh');
 assert.ok(!h.rt.refreshConfirm, 'nothing of that refresh was refused');
});

// ---------- R-P2-2: writes are refused at the gate, not only by greyed-out buttons ----------
test('during a hold every lock-taking POST is refused at the gate (chat send included); stop and cancel go out; no dialog for a write', async () => {
 const h = await start();
 hold(h);
 const held = ['/api/v9/chat/send', '/api/v9/chat/answer', '/api/v9/chat/reconcile', '/api/projects', '/api/projects/p/stage1/screen', '/api/projects/p/confirm',
  '/api/projects/p/stage1/sources/execute', '/api/projects/p/models/actions', '/api/projects/p/stage1-run-grant', '/api/projects/p/progression', '/api/projects/p/stage2/continuation',
  '/api/v9/register', '/api/v9/import-packet', '/api/v9/upload/start'];
 for (const url of held) await assert.rejects(h.run(`fetch(${JSON.stringify(url)}, {method: 'POST', body: '{}'})`), /write-held-by-long-job/, url);
 await h.settle();
 assert.equal(posts(h).length, 0, 'not one write left');
 assert.ok(!h.rt.refreshConfirm, 'a refused write opens no read dialog');
 const reachable = ['/api/v9/chat/stop', '/api/projects/p/models/native/interrupt', '/api/projects/p/models/retire', '/api/v9/upload/abort', '/api/v9/draft', '/api/v9/workflow/prepare'];
 for (const url of reachable) await h.run(`fetch(${JSON.stringify(url)}, {method: 'POST', body: '{}'})`);
 assert.deepEqual(posts(h).map(r => r.url), reachable, 'stop and cancel (and the store-only material routes) stay reachable');
});
test('the chat drawer cannot re-enable Send during a hold: wikiChatSync keeps it disabled with the reason', () => {
 const chat = require('./v1_feedback_harness.cjs').read('wiki-chat.js'); // V1_TEST_ROOT: the checkout under test
 const sync = chat.slice(chat.indexOf('function wikiChatSync('), chat.indexOf('\n}\n', chat.indexOf('function wikiChatSync(')));
 assert.match(sync, /const held = typeof realHoldActive === 'function' && realHoldActive\(\);/);
 assert.match(sync, /const bad = held \|\|/);
});
