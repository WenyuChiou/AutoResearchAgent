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

const OVERVIEW = '/api/projects/p/overview';
const overviews = h => h.fetchLog.filter(r => r.url === OVERVIEW).length;
const gets = h => h.fetchLog.filter(r => r.method === 'GET' && /^\/api\/(projects|v9\/chat\/state)/.test(r.url));
const posts = h => h.fetchLog.filter(r => r.method === 'POST');
const strip = html => html.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ');
const sec = h => Math.floor(h.clock.now / 1000);
const tick = async (h, ms = 0) => { h.clock.now += ms; h.run('liveAutoRefreshTick')(); await h.settle(); };
const sourceJob = body => { body.stage1.source_execution = {jobs: {j1: {key: 'j1', grant_ref: 'g1', status: 'dispatching'}}, grants: {g1: {status: 'authorized', expires_at: 4102444800}}}; };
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
const LOCKED_TAILS = ['connections', 'harness-record/stage-', 'history', 'models/actions', 'models/native', 'models/outputs/', 'overview', 'progression', 'stage1-run-grant',
 'stage1/atlas/', 'stage1/screening-detail/', 'stage1/screening/', 'stage2', 'stage2/actions', 'stage2/continuation', 'stage2/selection', 'stage3/planning', 'stage3/planning/', 'stage3/planning/decide'];
// tails that the code only POSTs to (never a GET): nothing to gate
const WRITE_ONLY_TAILS = ['models/retire'];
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

test('with a hold on, no project GET leaves for any locked site; after the confirm they do', async () => {
 const h = await start();
 hold(h);
 const urls = ['/api/projects', '/api/projects/actions/k1', '/api/v9/chat/state?project=p', ...LOCKED_TAILS.map(tail => '/api/projects/p/' + tail + (tail.endsWith('/') || tail.endsWith('-') ? 'x' : ''))];
 for (const url of urls) {
  await assert.rejects(h.run(`fetch(${JSON.stringify(url)})`), error => error.message === 'read-held-by-long-job', url);
 }
 assert.equal(gets(h).length, 0, 'not one project GET was sent');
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
 assert.equal(h.run('realHoldActive()'), true, 'read back from sessionStorage after F5');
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

// ---------- P1-3: real backend shapes ----------
test('plan-search is not mistaken for a reading: active_jobs has no operation, the models.jobs row of the same key has it', async () => {
 const h = await start(body => {
  body.models.jobs = [{key: 'm1', operation: 'plan-search', status: 'running', started_at: 1_700_000_000, reservation_seconds: 120}];
  body.models.active_jobs = [{key: 'm1', status: 'running', input_version: 1, brief_sha256: sha('b')}];
 });
 assert.equal(h.run('realLongJobs().length'), 0, 'no long job');
 await tick(h); await tick(h, 10000);
 assert.ok(overviews(h) >= 1, 'the page keeps reading while a plan is made');
});
test('an analyze-full-paper reading is held until started_at + reservation_seconds (+ grace), read from its models.jobs row', async () => {
 const h = build();
 h.server.override = (url, init) => {
  if (url !== OVERVIEW || init.method !== 'GET') return undefined;
  const body = h.server.overviewBody();
  body.models.jobs = [{key: 'm1', operation: 'analyze-full-paper', status: 'running', started_at: sec(h), reservation_seconds: 100}];
  body.models.active_jobs = [{key: 'm1', status: 'running', input_version: 1, brief_sha256: sha('b')}];
  return {status: 200, body};
 };
 await h.run('liveRefresh')('p'); h.fetchLog.length = 0;
 const jobs = h.run('realLongJobs()');
 assert.equal(jobs.length, 1); assert.equal(jobs[0].kind, 'reading');
 await tick(h); await tick(h, 105000);
 assert.equal(overviews(h), 0, 'inside 100 s + grace');
 await tick(h, 10000);
 assert.equal(overviews(h), 1);
});
test('the in-flight card names the planning step for a plan-search whose active_jobs row has no operation', async () => {
 const h = await start(body => {
  body.models.jobs = [{key: 'm1', operation: 'plan-search', status: 'running'}];
  body.models.active_jobs = [{key: 'm1', status: 'running', input_version: 1, brief_sha256: sha('b')}];
 });
 assert.match(strip(h.context.wsInflightNote()), /检索规划/);
});

// ---------- P2 ----------
test('a source job is held for its own timeout, not for the grant expiry: 60 s default, the offer value when the page has one', async () => {
 const h = await start(sourceJob);
 h.run('realHoldSync()');
 let note = h.run('realLongPauseNote()');
 assert.ok(note.seconds > 60 && note.seconds <= 70, 'about 60 s + grace, not the grant expiry: ' + note.seconds);
 assert.equal(note.estimated, true, 'the default is an estimate');
 h.run('realHolds.clear()');
 h.rt.sourceOffer = {document: {limits: {timeout_seconds: 90}}};
 h.run('realHoldSync()');
 note = h.run('realLongPauseNote()');
 assert.ok(note.seconds > 90 && note.seconds <= 100, String(note.seconds));
 assert.equal(note.estimated, false);
});
test('a dispatch answer that did not start a job is not in flight: nested dispatch failure, replay, refusal, unknown', async () => {
 const cases = [
  ['stage1/sources/execute', {status: 'saved', job_status: 'queued', replayed: false, dispatch: {submitted: false, status: 'execution-unknown'}}],
  ['stage1/sources/execute', {status: 'saved', job_status: 'queued', replayed: true, dispatch: {submitted: true, status: 'scheduled'}}],
  ['stage1/sources/execute', {status: 'saved', job_status: 'queued'}],
  ['stage1/sources/execute', {status: 'failed'}],
  ['stage1/query-bootstrap', {status: 'refused-known-unsent'}],
  ['stage1/query-execute', {status: 'saved', replayed: true, query_status: 'dispatch-unobserved'}],
  ['models/actions', {status: 'failed-or-unknown'}]
 ];
 for (const [tail, answer] of cases) {
  const h = await start();
  const started = h.run(`realLongDispatch(${JSON.stringify(tail)}, {grant_ref: 'g1', offer_ref: 'o1'}, ${JSON.stringify(answer)})`);
  assert.equal(started, false, tail + ' ' + JSON.stringify(answer));
  assert.equal(h.run('realHolds.size'), 0);
 }
 const h = await start();
 assert.equal(h.run('realLongDispatch("stage1/sources/execute", {grant_ref: "g1"}, {status: "saved", job_status: "queued", replayed: false, dispatch: {submitted: true, status: "scheduled", execution_observed: false}})'), true);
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
 h.server.override = (url, init) => { if (url !== OVERVIEW || init.method !== 'GET') return undefined; const body = h.server.overviewBody(); sourceJob(body); return {status: 200, body}; };
 await h.run('liveRefresh')('p');
 assert.equal(h.run('realHoldActive()'), true);
 assert.equal(h.rt.library?.rows.length, 2, 'the candidate list was read in the same refresh');
 assert.ok(!h.rt.refreshConfirm, 'nothing of that refresh was refused');
});
