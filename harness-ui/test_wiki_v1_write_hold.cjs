// A project write in flight pauses the page's polls (renderer/src/real-gate.js realWriteHoldStart, real-runtime.js liveRequest).
// Every project write waits for the backend's process-wide intake lock, and some (model authorize/run, claim, coverage, checkpoint,
// prepare-delivery, deliver) run 1-2 minutes under it. An /overview poll sent meanwhile only queues behind the write and then holds the
// lock itself for 10-45 s, so the page's own follow-up read comes later still. While the write is out a record {kind:'write'} sits in the
// shared hold list: every tab pauses its polls; the write itself, stop routes, other writes and reads the researcher asked for go out.
// The record is removed by its own key when the write returns, whatever the outcome, and nothing else in the list is touched (review #601).
// The slow line beside the button says what kind of wait it is, without a promised duration, and counts the seconds waited.
// Two builds of v1_feedback_harness.cjs sharing one storage stand for two tabs of one browser. No network.
'use strict';
const assert = require('node:assert/strict');
const test = require('node:test');
const {build, read, slice} = require('./v1_feedback_harness.cjs');

const OVERVIEW = '/api/projects/p/overview', STORE = 'v1-long-holds';
const count = (h, url, method = 'GET') => h.fetchLog.filter(r => r.url === url && r.method === method).length;
const strip = html => html.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ').trim();
const rows = storage => JSON.parse(storage.get(STORE) || '[]');
const writeRows = storage => rows(storage).filter(([, hold]) => hold.kind === 'write');
const writeHeld = h => h.run("typeof realWriteHoldActive === 'function' && realWriteHoldActive()");
const tick = async (h, ms = 10000) => { h.clock.now += ms; h.run('liveAutoRefreshTick')(); await h.settle(); };
const storageEvent = h => { for (const fn of h.windowHandlers.storage || []) fn({key: STORE}); };

// One tab that has read its project; its POSTs wait until the test answers them (h.answer(outcome)).
async function tab(storage, now) {
 const h = build({storage});
 if (now) h.clock.now = now;
 const posts = [];
 h.server.override = (url, init) => {
  if (init.method !== 'POST' || /\/models\/native\/interrupt$/.test(url)) return undefined;
  return new Promise((resolve, reject) => posts.push({resolve, reject}));
 };
 h.answer = async outcome => {
  const p = posts.shift();
  if (outcome === 'saved') p.resolve({status: 200, body: {status: 'saved'}});
  else if (outcome === 'refused') p.resolve({status: 409, body: {error: 'stage1-ledger-state-stale'}});
  else if (outcome === 'server-error') p.resolve({status: 500, body: {error: 'internal'}});
  else if (outcome === 'network') p.reject(new TypeError('Failed to fetch'));
  else if (outcome === 'abort') { const e = new Error('The operation was aborted.'); e.name = 'AbortError'; p.reject(e); }
  await h.settle();
 };
 await h.run('liveRefresh')('p');
 h.fetchLog.length = 0;
 return h;
}
const startWrite = async (h, tail = 'stage1/checkpoint', body = {confirmed: true}) => {
 const done = h.run(`livePost(${JSON.stringify(tail)}, ${JSON.stringify(body)})`);
 await h.settle();
 return {done};
};

test('a write in flight: no /overview poll in any tab and no polled read; after it returns the follow-up read goes out, then the other tab polls again', async () => {
 const storage = new Map();
 const a = await tab(storage), b = await tab(storage, a.clock.now);
 b.run('liveRefreshWanted = () => true'); // tab B shows a job in flight: its 10 s timer reads /overview
 await tick(b);
 assert.equal(count(b, OVERVIEW), 1, 'before the write the other tab polls');
 b.fetchLog.length = 0;

 const {done} = await startWrite(a);
 assert.equal(count(a, '/api/projects/p/stage1/checkpoint', 'POST'), 1, 'the write itself went out (its own record does not hold it)');
 assert.equal(writeRows(storage).length, 1, 'a write-in-flight record is in the shared list');
 storageEvent(b);
 for (let i = 0; i < 6; i++) { a.clock.now += 10000; await tick(b); }
 assert.equal(count(b, OVERVIEW), 0, 'the other tab sent no /overview during the write (it would only queue behind it)');
 await tick(a);
 assert.equal(count(a, OVERVIEW), 0, 'nor did the writing tab');
 // the polled reads outside a refresh are held at the gate, without a status line or a dialog
 for (const url of ['/api/projects/p/progression', '/api/v9/chat/state?project=p&stage=1']) {
  await assert.rejects(b.run(`fetch(${JSON.stringify(url)})`), error => error.message === 'read-held-by-write' && error.v1Held === true, url);
 }
 assert.notEqual(b.rt.autoReadHeld, true, 'no 「已暂停自动读取」 for a write');

 await a.answer('saved'); await done;
 assert.equal(writeRows(storage).length, 0, 'the record is gone');
 assert.equal(count(a, OVERVIEW), 1, 'the writing tab did its normal follow-up read right after the write');
 storageEvent(b);
 await tick(b);
 assert.equal(count(b, OVERVIEW), 1, 'and the other tab polls again');
});

for (const outcome of ['saved', 'refused', 'server-error', 'network', 'abort']) {
 test(`the write's own record is removed when the write ends: ${outcome}`, async () => {
  const storage = new Map();
  const a = await tab(storage);
  const {done} = await startWrite(a, 'stage1/claim');
  assert.equal(writeHeld(a), true, 'held while the write is out');
  assert.equal(writeRows(storage).length, 1);
  const [, record] = writeRows(storage)[0];
  assert.equal(record.ref, 'p');
  assert.equal(record.tail, 'stage1/claim');
  assert.equal(record.origin, 'write');
  assert.ok(record.until - a.clock.now > 60000 && record.until - a.clock.now <= 300000, 'a safety expiry of a few minutes');
  await a.answer(outcome); await done;
  assert.equal(writeHeld(a), false);
  assert.equal(writeRows(storage).length, 0);
  assert.equal(count(a, OVERVIEW), 1, 'the follow-up read after the write was not held by its own record');
 });
}

test('a batch hold, a long-job hold and another project\'s holds survive a write starting and finishing: kept, not shortened', async () => {
 const storage = new Map();
 const a = await tab(storage), b = await tab(storage, a.clock.now);
 // an expired record of another project, still kept in the list (REAL_HOLD_KEEP_MS): no write may drop it
 b.run(`realHoldsLoad(); realHolds.set('old-q', {ref: 'q', kind: 'source', until: Date.now() - 1000, estimated: false, origin: 'overview', afterRead: false}); realHoldsSave();`);
 storageEvent(a);
 const {done} = await startWrite(a);
 assert.equal(writeHeld(a), true, 'the write has its record');
 // while the write is out, another tab starts a batch reading, a source fetch, and a reading in another project
 const now = b.clock.now;
 b.run(`realHoldsLoad();
  realHolds.set('batch:p', {ref: 'p', kind: 'batch', until: ${now + 3600000}, estimated: false, origin: 'progression', afterRead: false});
  realHolds.set('src-p', {ref: 'p', kind: 'source', until: ${now + 100000}, estimated: false, origin: 'dispatch', afterRead: false});
  realHolds.set('read-q', {ref: 'q', kind: 'reading', until: ${now + 200000}, estimated: false, origin: 'dispatch', afterRead: false});
  realHoldsSave();`);
 const before = Object.fromEntries(rows(storage).filter(([key]) => !key.startsWith('write:')));
 storageEvent(a);
 await a.answer('saved'); await done;
 const after = Object.fromEntries(rows(storage));
 for (const key of ['old-q', 'batch:p', 'src-p', 'read-q']) assert.deepEqual(after[key], before[key], key + ' is kept as it was');
 assert.equal(writeRows(storage).length, 0, 'only the write record went');
 assert.equal(a.run('realHolds.has("batch:p") && realHolds.has("src-p") && realHolds.has("read-q")'), true, 'the writing tab still knows them');
 assert.equal(count(a, OVERVIEW), 0, 'the long-job hold keeps the follow-up read back, as before');
});

test('during a write the stop route, another tab\'s write and a read the researcher asked for still go out; the long-job UI stays quiet', async () => {
 const storage = new Map();
 const a = await tab(storage), b = await tab(storage, a.clock.now);
 const {done} = await startWrite(a, 'models/actions', {offer_ref: 'o', offer_sha256: 'f'.repeat(64), confirmed: true});
 storageEvent(b);
 assert.equal(writeHeld(b), true, 'the other tab sees the write record');
 await b.run("fetch('/api/projects/p/models/native/interrupt', {method: 'POST', body: '{}'})");
 assert.equal(count(b, '/api/projects/p/models/native/interrupt', 'POST'), 1, 'stop passes');
 b.run("fetch('/api/projects/p/models/retire', {method: 'POST', body: '{}'})").catch(() => {});
 await b.settle();
 assert.equal(count(b, '/api/projects/p/models/retire', 'POST'), 1, 'cancel passes');
 b.run("fetch('/api/projects/p/stage1/screen', {method: 'POST', body: '{}'})").catch(() => {});
 await b.settle();
 assert.equal(count(b, '/api/projects/p/stage1/screen', 'POST'), 1, 'another write is not held (it queues as before)');
 await b.run("realAsUser(() => liveRequest('/api/projects/p/overview'))");
 assert.equal(count(b, OVERVIEW), 1, 'a read the researcher asked for goes out');
 b.run("fetch('/api/projects/p/stage2')").catch(() => {});
 await b.settle();
 assert.equal(count(b, '/api/projects/p/stage2'), 1, 'a one-off page read is not held (held it would fail with no retry)');
 // a write record is not a long job: no hold bar, writes not greyed, no stop confirm
 assert.equal(b.run('realHoldActive()'), false);
 assert.equal(b.run('realLongPauseNote()'), null);
 assert.equal(b.run('realStopGate(() => {})'), true);
 await a.answer('saved'); await done;
});

test('a tab that is gone: its record holds no longer than the safety expiry, and pagehide removes it at once', async () => {
 const storage = new Map();
 const a = await tab(storage), b = await tab(storage, a.clock.now);
 b.run('liveRefreshWanted = () => true');
 startWrite(a); await a.settle(); // never answered: the tab is closed with the write out
 storageEvent(b);
 await tick(b, 10000);
 assert.equal(count(b, OVERVIEW), 0, 'held while the record is valid');
 b.clock.now = a.clock.now + 181000;
 await tick(b, 0);
 assert.equal(count(b, OVERVIEW), 1, 'past the expiry the other tab polls again');
 // pagehide: the closing tab removes its own record and nothing else
 startWrite(b); await b.settle();
 // meanwhile another tab starts a source fetch (a write record does not keep its write back)
 const c = await tab(storage, b.clock.now);
 c.run(`realHoldsLoad(); realHolds.set('src-p', {ref: 'p', kind: 'source', until: Date.now() + 100000, estimated: false, origin: 'dispatch', afterRead: false}); realHoldsSave();`);
 assert.equal(writeRows(storage).filter(([, h]) => h.until > b.clock.now).length, 1);
 for (const fn of b.windowHandlers.pagehide || []) fn({});
 assert.equal(writeRows(storage).filter(([, h]) => h.until > b.clock.now).length, 0, 'pagehide removed the closing tab\'s record');
 assert.ok(rows(storage).some(([key]) => key === 'src-p'), 'and left the source hold');
});

test('slow line: a heavy write says it runs a full validation and counts the seconds; a light write promises no duration', async () => {
 const storage = new Map();
 const h = await tab(storage);
 const {done} = await startWrite(h, 'stage1/checkpoint');
 const t0 = h.rt.act.t0;
 h.clock.now += 10000;
 h.fireTimers(); // realActSlowMs
 assert.equal(h.rt.act.slow, true);
 h.clock.now += 32000;
 const html = h.run('wsActText(rt.act)');
 assert.match(strip(html), /正在提交，请稍等 这类写入要做完整校验，可能需要一两分钟。请不要重复点。 已等待 42 秒/);
 assert.match(html, new RegExp(`<span data-ws-act-since="${t0}">42</span>`), 'the seconds sit in a span the page counts up');
 h.clock.now += 5000;
 assert.equal(h.run(`realActWaited(${t0})`), '47', 'and the 1 s timer writes the new count');
 await h.answer('saved'); await done;

 const busy = (tail, extra = {}) => h.run(`wsActText(${JSON.stringify({state: 'busy', slow: true, t0: h.clock.now - 15000, tail, ...extra})})`);
 for (const [tail, extra] of [['models/actions'], ['models/authorize', {operation: 'read-paper'}], ['stage1/claim'], ['stage1/source-claim'], ['stage1/coverage'], ['stage1/checkpoint'], ['stage1/prepare-delivery'], ['stage1/recover-delivery'], ['stage1/deliver']]) {
  assert.match(strip(busy(tail, extra)), /这类写入要做完整校验.*已等待 15 秒/, tail);
 }
 for (const [tail, extra] of [['stage1/screen'], ['models/authorize', {operation: 'plan-search'}], ['confirm'], ['stage1/sources/execute']]) {
  const text = strip(busy(tail, extra));
  assert.match(text, /服务较忙，仍在等待。请不要重复点。 已等待 15 秒/, tail);
  assert.doesNotMatch(text, /一两分钟|几十秒|通常/, tail + ': no promised duration');
 }
 // the operation of a models/authorize request is kept on the action record (that is how a reading authorization is told apart)
 const {done: d2} = await startWrite(h, 'models/authorize', {operation: 'read-paper', confirmed: true});
 assert.equal(h.rt.act.operation, 'read-paper');
 await h.answer('saved'); await d2;
 h.app.lang = 'en';
 assert.match(strip(busy('stage1/deliver')), /This kind of write runs a full validation and can take a minute or two\. Please do not click again\. Waited 15 s/);
 assert.match(strip(busy('stage1/screen')), /The service is busy and the page is still waiting\. Please do not click again\. Waited 15 s/);
 h.app.lang = 'tw';
 assert.match(strip(busy('stage1/deliver')), /這類寫入要做完整校驗，可能需要一兩分鐘。請不要重複按。 已等待 15 秒/);
 h.app.lang = 'zh';
});

test('the old promise 「通常几十秒内会有结果」 is gone from the page and the copy table', () => {
 for (const file of ['wiki-stage1-ops.js', 'wiki-v1-text.js', 'renderer/src/real-runtime.js']) {
  assert.doesNotMatch(read(file), /通常几十秒内会有结果|a result usually comes within a few tens of seconds|通常幾十秒內會有結果/, file);
 }
});

// ---------- review of the first version ----------
// P2-1: a one-off /overview read (Stage 2/3 connection checks, v9-stage-connections.js v9ConnectionRead, stage2_display.js) is not a
// poll: held, it would leave 「原记录暂时无法核验」 on the panel with no retry. It goes out (and queues) while another tab writes.
test('P2-1: a one-off /overview read in another tab still goes out while a write is out', async () => {
 const storage = new Map();
 const a = await tab(storage), b = await tab(storage, a.clock.now);
 const {done} = await startWrite(a);
 storageEvent(b);
 assert.equal(writeHeld(b), true);
 const value = await b.run("liveRequest(projectPath('p', 'overview'))");
 assert.equal(value.project.project_ref, 'p');
 assert.equal(count(b, OVERVIEW), 1, 'sent');
 await a.answer('saved'); await done;
});

// P2-2: the timer's check reloads the shared list when this tab knows of an expired hold; a write record another tab made since (no storage
// event yet) must then pause the refresh, and must not be dropped from storage, whatever its project.
const racePrep = async ref => {
 const storage = new Map();
 const a = await tab(storage), b = await tab(storage, a.clock.now);
 b.run(`realHoldsLoad(); realHolds.set('old-${ref}', {ref: '${ref}', kind: 'source', until: Date.now() - 1000, estimated: false, origin: 'overview', afterRead: false}); realHoldsSave();`);
 return {storage, a, b};
};
test('P2-2a: another project\'s write record this tab has not heard of survives the timer check, and pauses it', async () => {
 const {storage, a, b} = await racePrep('z');
 a.run("realWriteHoldStart('q', 'stage1/checkpoint')");
 assert.equal(b.run('realRefreshPaused()'), true, 'paused: a write is out on the Host');
 assert.equal(writeRows(storage).length, 1, 'the other tab\'s write record is still in storage');
});
test('P2-2b: a same-project write record this tab has not heard of pauses the timer (no "one read at the limit")', async () => {
 const {storage, a, b} = await racePrep('p');
 b.run('liveRefreshWanted = () => true');
 a.run("realWriteHoldStart('p', 'stage1/checkpoint')");
 await tick(b);
 assert.equal(count(b, OVERVIEW), 0, 'no /overview while the write is out');
 assert.equal(writeRows(storage).length, 1);
});

// P2-3: mutations the first tests let live
test('pagehide removes only the closing tab\'s write records: another tab\'s stays', async () => {
 const storage = new Map();
 const a = await tab(storage), b = await tab(storage, a.clock.now);
 const {done} = await startWrite(a);
 startWrite(b); await b.settle();
 assert.equal(writeRows(storage).length, 2);
 for (const fn of b.windowHandlers.pagehide || []) fn({});
 const left = writeRows(storage);
 assert.equal(left.length, 1, 'only B\'s went');
 assert.equal(left[0][1].tab, a.run('realWriteTab'), 'A\'s record stays');
 await a.answer('saved'); await done;
});
test('a write that ends removes only its own record: two writes on one page and one in another tab', async () => {
 const storage = new Map();
 const a = await tab(storage), b = await tab(storage, a.clock.now);
 const {done} = await startWrite(a, 'stage1/checkpoint');
 const second = a.run("liveRequest('/api/projects/p/progression', {input_version: 1, brief_sha256: 'b', confirmed: true})"); // wsAdvance's own POST
 second.catch(() => {});
 startWrite(b); await b.settle();
 assert.equal(writeRows(storage).length, 3);
 await a.answer('saved'); await done; // tab A's first POST (the checkpoint) ends
 const mine = a.run('realWriteTab');
 const left = writeRows(storage).map(([, hold]) => [hold.tab === mine ? 'A' : 'B', hold.tail]).sort();
 assert.deepEqual(left, [['A', 'progression'], ['B', 'stage1/checkpoint']], 'the other two records stay');
 await a.answer('saved'); await second;
 assert.deepEqual(writeRows(storage).map(([, hold]) => hold.tab), [b.run('realWriteTab')]);
});
test('chat: a state read held by a write keeps what the drawer shows, shows no error, and reads again later', async () => {
 const storage = new Map();
 const a = await tab(storage), b = await tab(storage, a.clock.now);
 const chat = read('wiki-chat.js');
 const shown = {kind: 'V9HarnessConversation', turns: []};
 b.context.chatCtl = {key: 'p|1', state: shown, phase: 'ready', error: '', loading: false, root: {isConnected: true}, pollTimer: null};
 b.run(`var chatPaints = 0; const wikiChatAskPollMs = 10000; function wikiChatCtl() { return chatCtl; } function wikiChatCurrent() { return {ref: 'p', stage: 1}; }
  function wikiChatHeaders() { return {}; } function wikiChatPaint() { chatPaints++; } function wikiChatShouldPoll() { return false; }
  function wikiChatPendingCard() { return false; } function wikiChatWorkingTurn() { return false; }`);
 b.run(slice(chat, 'async function wikiChatLoad(', 'async function wikiChatPost('));
 const {done} = await startWrite(a);
 storageEvent(b);
 b.timers.length = 0;
 await b.run('wikiChatLoad(apps[0])'); await b.settle();
 const ctl = b.context.chatCtl;
 assert.equal(ctl.state, shown, 'the state shown is kept');
 assert.equal(ctl.phase, 'ready');
 assert.equal(ctl.error, '', 'no error');
 assert.equal(b.fetchLog.filter(r => r.url.startsWith('/api/v9/chat/state')).length, 0, 'nothing was sent');
 const again = b.timers.find(t => !t.done && t.ms === 10000);
 assert.ok(again, 'a read again is scheduled');
 await a.answer('saved'); await done;
 storageEvent(b);
 again.fn(); await b.settle();
 assert.equal(b.fetchLog.filter(r => r.url.startsWith('/api/v9/chat/state')).length, 1, 'after the write the state is read');
});
test('a batch hold plus a write record: the progression status read is judged by the batch rule, then by the write rule', async () => {
 const storage = new Map();
 const a = await tab(storage), b = await tab(storage, a.clock.now);
 b.run(`realHoldsLoad(); realHolds.set('batch:p', {ref: 'p', kind: 'batch', until: Date.now() + 3600000, estimated: false, origin: 'progression', afterRead: false}); realHoldsSave();`);
 a.run("realWriteHoldStart('p', 'stage1/claim')");
 storageEvent(b);
 // a poll: let through by the batch rule, held by the write rule (not by the long-job gate)
 await assert.rejects(b.run("fetch('/api/projects/p/progression')"), error => error.message === 'read-held-by-write');
 // a read the researcher asked for: the batch rule lets it through and the write rule does not apply
 await b.run("realAsUser(() => fetch('/api/projects/p/progression'))");
 assert.equal(count(b, '/api/projects/p/progression'), 1);
});

// P3
test('a stop or cancel request through liveRequest makes no write record', async () => {
 const storage = new Map();
 const a = await tab(storage);
 const seen = [];
 const old = a.server.override;
 a.server.override = (url, init) => { if (/\/models\/(native\/interrupt|retire)$/.test(url)) { seen.push(writeRows(storage).length); return {status: 200, body: {status: 'saved'}}; } return old(url, init); };
 await a.run("liveRequest('/api/projects/p/models/native/interrupt', {revision: 1})");
 await a.run("liveRequest('/api/projects/p/models/retire', {revision: 1})");
 assert.deepEqual(seen, [0, 0], 'no record while the stop or the cancel was out');
});
const OPS = read('wiki-stage1-ops.js');
const progTab = async (storage, now) => {
 const h = await tab(storage, now);
 h.run(slice(OPS, '// Every status the progression route returns', 'function wsTag('));
 h.run(slice(OPS, '// ---------- progression (auto-advance) readback', '// The only write on this page'));
 h.run(slice(OPS, '// ---------- batch reading (Stage 1 background continuation)', 'function wsAutoRow('));
 return h;
};
test('progression read held by a write: it says a submission is being saved, in three languages', async () => {
 const storage = new Map();
 const a = await tab(storage), b = await progTab(storage, a.clock.now);
 a.run("realWriteHoldStart('p', 'stage1/claim')");
 storageEvent(b);
 b.run('rt.wsProg = null');
 await b.run('wsProgLoad(true)'); await b.settle();
 assert.equal(b.run('rt.wsProg.state'), 'held');
 assert.equal(b.run('wsAuto().text'), '有一次提交正在保存，推进状态稍后再读');
 b.app.lang = 'en';
 assert.equal(b.run('wsAuto().text'), 'A submission is being saved; the progression status will be read later');
 b.app.lang = 'tw';
 assert.equal(b.run('wsAuto().text'), '有一次提交正在儲存，推進狀態稍後再讀');
 b.app.lang = 'zh';
});
test('progression read held by a write after a failed advance: the error answer (and its check button) is kept, not replaced', async () => {
 const storage = new Map();
 const a = await tab(storage), b = await progTab(storage, a.clock.now);
 a.run("realWriteHoldStart('p', 'stage1/claim')");
 storageEvent(b);
 b.run("rt.wsProg = {key: wsProgKey(), state: 'error', code: 'internal', revision: rt.overview.project.revision, at: Date.now()}");
 await b.run('wsProgLoad(true)'); await b.settle();
 assert.equal(b.run('rt.wsProg.state'), 'error');
 assert.equal(b.run('rt.wsProg.code'), 'internal');
});
test('the tab id that names write records comes from crypto.randomUUID where the browser has one (no same-millisecond collisions)', () => {
 const h = build(); // the harness's crypto.randomUUID answers 'k-' + random hex
 assert.match(h.run('realWriteTab'), /^tab-k-[0-9a-f]+$/);
 assert.notEqual(build().run('realWriteTab'), h.run('realWriteTab'));
});
