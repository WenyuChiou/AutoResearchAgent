// Stage 1 batch reading (background continuation): the page recognises running and stopped, keeps reading the status while a run is
// live (a cache keyed by the project revision showed 「running」 forever: attempts do not change the revision), redraws only when
// status_version changes, and offers 「继续」 only when the backend says the run can resume. Every answer is a backend shape from
// fixtures/batch_reading_status_shapes.json (backend cc/stage1-run-grant-background-20261129 @ abfba9b9, PR #599), whose keys and status values
// test_batch_reading_status_shapes.py checks against the backend code. The page's own code runs in vm contexts; no network.
'use strict';
const assert = require('node:assert/strict');
const test = require('node:test');
const {page, strip} = require('./v1_ops_page.cjs');
const {build, read, slice} = require('./v1_feedback_harness.cjs');
const {shape} = require('./v1_batch_status_fixtures.cjs');

const LANGS = ['zh', 'en', 'tw'];
const HUMAN = {zh: [/人工筛选/, /人工已确认/, /(?<!未经人工)已审阅/], en: [/screened by a person/i, /confirmed by a person/i, /(?<!not )reviewed by a person/i],
 tw: [/人工篩選/, /人工已確認/, /(?<!未經人工)已審閱/]};

// ---------- what the row says (wsAuto / wsAutoRow) ----------
function row(lang, value, state = 'read') {
 const h = page({}, {lang});
 h.rt.wsProg = state === 'read' ? {state, value} : {state, code: value};
 h.rt.wsProg.key = h.run('wsProgKey()');
 h.rt.wsProg.revision = h.rt.overview.project.revision;
 return {h, auto: h.run('wsAuto()'), html: h.run('wsAutoRow()')};
}

test('running: 「后台在跑」 with the progress counts, the agent marker, no advance button (zh, en, tw)', () => {
 for (const lang of LANGS) {
  const {auto, html} = row(lang, shape('running'));
  assert.equal(auto.kind, 'run', lang);
  assert.doesNotMatch(html, /data-ws-advance/, 'nothing to press while it runs');
  assert.match(html, /data-ws-batch/);
  assert.match(html, /data-v1-review="agent-unreviewed"/, 'agent adoptions are marked as the delivery marks them');
  const text = strip(html);
  assert.match(text, lang === 'en' ? /Model readings finished: 1 · readings registered: 1 \/ 3/ : /1 \/ 3/);
  for (const bad of HUMAN[lang]) assert.doesNotMatch(text, bad, lang);
  assert.ok(!html.includes('⁠'), `no Simplified fallback in ${lang}`);
 }
});

test('stopped and resumable: the reason in words and a 「继续」 button that sends the same advance request', () => {
 for (const lang of LANGS) {
  const {auto, html} = row(lang, shape('stopped_resumable'));
  assert.equal(auto.kind, 'part', lang);
  assert.match(html, /data-ws-advance/);
  assert.match(strip(html), lang === 'en' ? /may have finished/ : lang === 'tw' ? /可能已經完成/ : /可能已经完成/);
 }
});

test('stopped and blocked: no button, the stop reason and why it cannot resume (outcome unknown, never resent)', () => {
 for (const lang of LANGS) {
  const {auto, html} = row(lang, shape('stopped_blocked'));
  assert.equal(auto.kind, 'block', lang);
  assert.doesNotMatch(html, /data-ws-advance/);
  assert.match(strip(html), lang === 'en' ? /unknown result.*not sent again/ : lang === 'tw' ? /結果未知.*不會重送/ : /结果未知.*不会重发/);
  assert.match(html, /stage1-run-resume-outcome-unknown/, 'the code stays in the technical details');
 }
});

test('a refused resume (POST 409) names the same reason, not 「出错」', () => {
 const {auto} = row('zh', shape('refused').error, 'error');
 assert.equal(auto.label, '不能续跑');
 assert.match(auto.text, /结果未知/);
});

test('the other answers keep their states (saved, in-progress)', () => {
 assert.equal(row('zh', shape('saved')).auto.kind, 'done');
 assert.equal(row('zh', shape('in_progress')).auto.kind, 'run');
});

// ---------- reading the status: poll while live, redraw on status_version ----------
const PROG = '/api/projects/p/progression';
async function live(answers) {
 const h = build();
 const ops = read('wiki-stage1-ops.js');
 h.run(slice(ops, '// Every status the progression route returns', 'function wsTag('));
 h.run(slice(ops, '// ---------- progression (auto-advance) readback', '// The only write on this page'));
 const queue = [...answers];
 h.server.override = (url, init) => {
  if (url !== PROG || init.method !== 'GET') return undefined;
  const next = queue.length > 1 ? queue.shift() : queue[0];
  return {status: next.http_status || 200, body: next.body};
 };
 await h.run('liveRefresh')('p');
 h.fetchLog.length = 0;
 return h;
}
const reads = h => h.fetchLog.filter(r => r.url === PROG).length;
const status = h => h.run('rt.wsProg && rt.wsProg.state === "read" ? rt.wsProg.value.status : rt.wsProg && rt.wsProg.state');
const fire = async (h, ms) => { h.clock.now += ms; for (const t of h.timers.splice(0)) if (!t.done && t.ms === ms) t.fn(); else if (!t.done) h.timers.push(t); await h.settle(); };

test('a running answer is read again after the poll interval, and the stop is seen without a revision change', async () => {
 const now = Date.now();
 const h = await live([{body: shape('running', now)}, {body: shape('running', now)}, {body: shape('stopped_blocked', now)}]);
 await h.run('wsProgLoad()'); await h.settle();
 assert.equal(status(h), 'running');
 assert.equal(reads(h), 1);
 const poll = h.run('WS_PROG_POLL_MS');
 assert.ok(poll >= 5000 && poll <= 10000, 'the backend asks for 5-10 s');
 // a render in between does not read again before the interval
 await h.run('wsProgLoad()'); await h.settle();
 assert.equal(reads(h), 1, 'no second read before the interval');
 const paints = h.context.paints;
 await fire(h, poll);
 assert.equal(reads(h), 2, 'the timer read it again');
 assert.equal(h.context.paints, paints, 'same status_version: nothing is redrawn');
 await fire(h, poll);
 assert.equal(reads(h), 3);
 assert.equal(status(h), 'stopped', 'the revision never changed, and the page still sees the stop');
 assert.ok(h.context.paints > paints, 'a new status_version is redrawn');
 await fire(h, poll);
 assert.equal(reads(h), 3, 'a stopped answer is not polled');
});

test('a held read keeps the last answer instead of showing an error', async () => {
 const now = Date.now();
 const h = await live([{body: shape('running', now)}]);
 await h.run('wsProgLoad()'); await h.settle();
 h.run('realHolds.set("source:x", {ref: "p", kind: "source", until: Date.now() + 60000, estimated: false, origin: "overview", afterRead: false})');
 h.clock.now += h.run('WS_PROG_POLL_MS');
 await h.run('wsProgLoad()'); await h.settle();
 assert.equal(status(h), 'running', 'still the last answer');
 assert.equal(reads(h), 1, 'the source hold kept the status read back');
});

// ---------- the advance button (POST progression) ----------
// The background branch answers the POST at once (wiki_project_progression.py:479-491, status running, started true). A running
// answer puts the batch hold in place before anything else, so the overview read that followed every advance is skipped: it would
// meet the first source fetch the run starts. Any other answer keeps the old flow (one refresh, then the answer is shown).
const OVERVIEW = '/api/projects/p/overview';
async function advance(body) {
 const h = await live([{body: shape('running', Date.now())}]);
 h.run(slice(read('wiki-stage1-ops.js'), '// The only write on this page', '// ---------- batch reading'));
 const prev = h.server.override;
 h.server.override = (url, init) => url === PROG && init.method === 'POST' ? {status: 200, body} : prev(url, init);
 h.fetchLog.length = 0;
 await h.run('wsAdvance()'); await h.settle();
 return h;
}
test('advance answered running: the batch hold starts at once, no overview read follows, only the status read goes out', async () => {
 const h = await advance(shape('started', Date.now()));
 assert.equal(h.fetchLog.filter(r => r.url === PROG && r.method === 'POST').length, 1);
 assert.equal(h.fetchLog.filter(r => r.url === OVERVIEW).length, 0, 'no overview read after a running answer');
 assert.equal(h.run('realHoldActive()'), true, 'held from the answer on');
 assert.equal(status(h), 'running');
 h.clock.now += h.run('WS_PROG_POLL_MS'); h.fireTimers(); await h.settle();
 assert.equal(h.fetchLog.filter(r => r.url === PROG && r.method === 'GET').length, 1, 'the status poll is let through');
 assert.equal(h.fetchLog.filter(r => r.url === OVERVIEW).length, 0, 'still no overview read');
});
test('advance answered anything else: one overview refresh and the answer shown, as before', async () => {
 for (const name of ['saved', 'in_progress']) {
  const h = await advance(shape(name, Date.now()));
  assert.equal(h.fetchLog.filter(r => r.url === OVERVIEW).length, 1, name + ': the refresh after the write');
  assert.equal(h.run('realHoldActive()'), false, name);
  assert.equal(status(h), shape(name).status, name);
 }
});
