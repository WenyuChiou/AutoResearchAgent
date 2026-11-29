// Test helper (not a test): the page's own code for reads and writes, run against a fake service.
// It evaluates, in one vm context and in the bundle's order, the slices of renderer/src/runtime.js that send requests
// (liveRequest, liveRefresh, livePost), all of renderer/src/real-runtime.js (stale-state retry, the action feedback record,
// the click handlers) and the feedback part of wiki-stage1-ops.js (wsBtn and what it draws after a click). Nothing else of the
// page is loaded and no network is used. V1_TEST_ROOT points at another checkout's harness-ui folder (to run the same test
// against the code before a change).
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const ROOT = process.env.V1_TEST_ROOT || __dirname;
const read = name => fs.readFileSync(path.join(ROOT, name), 'utf8');
const slice = (src, from, to) => { const a = src.indexOf(from); if (a < 0) throw new Error('missing: ' + from); const b = src.indexOf(to, a); if (b <= a) throw new Error('missing: ' + to); return src.slice(a, b); };
const sha = char => char.repeat(64);

// storage: a Map shared by several builds stands for one browser's localStorage seen by several tabs (each build is a tab).
function build({lang = 'zh', storage = new Map()} = {}) {
 const handlers = {};
 const windowHandlers = {}; // window.addEventListener('storage', ...) and the like: a test fires them by hand
 const hooks = {}; // hooks.render: what the page's render does (the real one repaints the whole page)
 // a clock the test moves by hand (Date.now and new Date() follow it)
 const clock = {now: 1_700_000_000_000};
 class FakeDate extends Date { constructor(...args) { super(...(args.length ? args : [clock.now])); } static now() { return clock.now; } }
 const timers = [];
 const fetchLog = [];
 const server = {ledger: sha('a'), version: 1, papers: [{work_id: 'w1', title: 'Paper one', status: 'not-screened'}, {work_id: 'w2', title: 'Paper two', status: 'not-screened'}],
  // per-path overrides: (url, init) => {status, body} | undefined; a function may also return a Promise
  override: null, hold: false, held: []};
 const project = () => ({project_ref: 'p', input_version: 1, revision: 1, brief_sha256: sha('b'), brief: {original_description: 'topic'}});
 const overview = () => ({project: project(), models: {calls_reserved: 0, jobs: []}, stage1: {ledger: {state_sha256: server.ledger, counts: {works: server.papers.length}},
  progress: {next_action: {phase_id: 'screening'}}, query_execution: {jobs: []}, source_execution: {jobs: {}}, delivery: {canonical_package: null}}});
 server.overviewBody = overview;
 const respond = (status, body) => ({ok: status < 400, status, json: async () => body});
 const fetchImpl = async (url, init = {}) => {
  const method = init.method || 'GET', body = init.body ? JSON.parse(init.body) : null;
  fetchLog.push({url, method, body});
  if (server.override) { const out = await server.override(url, {method, body}); if (out) return respond(out.status, out.body); }
  if (url === '/v7-case.json') return respond(200, {kind: 'V7RuntimeConfiguration'});
  if (url === '/api/projects') return respond(200, {projects: [{project_ref: 'p'}]});
  let m;
  if (url === '/api/projects/p/overview') return respond(200, overview());
  if (url === '/api/projects/p/history') return respond(200, {actions: []});
  if ((m = url.match(/^\/api\/projects\/p\/stage1\/screening\/1\/([a-f0-9]+)\/0$/))) {
   if (m[1] !== server.ledger) return respond(409, {error: 'stage1-library-ledger-state-stale'});
   return respond(200, {project_ref: 'p', input_version: 1, projection_sha256: sha('c'), offset: 0, next_offset: null, total: server.papers.length,
    rows: server.papers.map((paper, index) => ({index, work_id: paper.work_id, title: paper.title, screening_status: paper.status}))});
  }
  if ((m = url.match(/^\/api\/projects\/p\/stage1\/screening-detail\/1\/([a-f0-9]+)\/([a-f0-9]+)\/(\d+)$/))) {
   if (m[1] !== server.ledger) return respond(409, {error: 'stage1-library-ledger-state-stale'});
   const paper = server.papers[Number(m[3])];
   return respond(200, {project_ref: 'p', input_version: 1, binding: {project_ref: 'p', input_version: 1, brief_sha256: sha('b'), ledger_state_sha256: server.ledger},
    row: {work_id: paper.work_id, source_status: 'none', screening_status: paper.status, metadata: {title: paper.title}}});
  }
  if (url === '/api/projects/p/stage1/screen' && method === 'POST') {
   if (body.ledger_state_sha256 !== server.ledger) return respond(409, {error: 'stage1-ledger-state-stale'}); // the code writes get (project_stage1.py)
   const paper = server.papers.find(item => item.work_id === body.work_ref);
   if (server.hold) return new Promise(resolve => server.held.push(() => { paper.status = body.decision; server.ledger = sha('d'); resolve(respond(200, {status: 'saved'})); }));
   paper.status = body.decision; server.ledger = sha('d');
   return respond(200, {status: 'saved'});
  }
  if (method === 'POST') return respond(200, {status: 'saved'});
  return respond(404, {error: 'not-found:' + url});
 };
 const app = {lang, page: 'stage1', stage: 1, el: {querySelector: () => null, querySelectorAll: () => []}};
 const store = new Map();
 const localStorageStub = {getItem: k => storage.has(k) ? storage.get(k) : null, setItem: (k, v) => storage.set(k, String(v)), removeItem: k => storage.delete(k)};
 const documentStub = {addEventListener: (type, fn) => { (handlers[type] ||= []).push(fn); }, querySelector: () => null, activeElement: null, hidden: false};
 const context = vm.createContext({
  apps: [app], document: documentStub, console: {warn() {}, error() {}, log() {}}, TextEncoder,
  crypto: {randomUUID: () => 'k-' + Math.random().toString(16).slice(2), subtle: require('node:crypto').webcrypto.subtle},
  sessionStorage: {getItem: k => store.has(k) ? store.get(k) : null, setItem: (k, v) => store.set(k, String(v)), removeItem: k => store.delete(k)},
  localStorage: localStorageStub,
  window: {addEventListener(type, fn) { (windowHandlers[type] ||= []).push(fn); }, RESEARCH_PROJECTS: {credential: 'c'}, scrollY: 0, scrollTo(x, y) { this.scrollY = y; }}, fetch: fetchImpl, Date: FakeDate,
  queueMicrotask, setInterval: () => 0, setTimeout: (fn, ms) => { const t = {fn, ms, done: false}; timers.push(t); return t; }, clearTimeout: t => { if (t) t.done = true; },
  esc: value => String(value).replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;'),
  rt: {busy: false, loading: false, pending: null, controlHeld: false, ref: 'p', error: '', epoch: 0, list: [], overview: null, atlas: null, history: null, native: null, modelHistory: null, meta: {kind: 'V7RuntimeConfiguration'}, selected: null, mode: 3},
  translated: (appArg, triple) => ({zh: triple[0], en: triple[1], tw: triple[2]})[appArg.lang] ?? triple[0],
  render(...args) { hooks.render?.(...args); }, liveControls: () => '', liveAssistant: () => '', liveHeader: () => '', liveResults: () => '', liveModelOutputs: () => '', otherPage: () => '', liveReason: () => '',
  liveFeedback: () => '', liveReceiptBound: async () => false, liveHomeProject: () => 'p', liveRememberProject() {}, liveProjectRoute() {}, liveSelectProject: async () => {}, liveEmptyLibrary: () => false,
  liveRestorePanels() {}, realRuntimeChrome() {}, realServiceLabels: () => ({model: ''}), liveRecover: async () => {}, liveDisabled: () => '',
  wikiHomeProjectOpened: undefined, v1WriteGuardNotes: [], rows: () => []});
 context.wikiHomeProjectOpened = undefined;
 context.paints = 0;
 context.livePaint = () => { context.paints++; };
 const run = code => vm.runInContext(code, context);
 // copy table and language gates, then the request functions as the page defines them
 // the shared test shim (v1_text_shim.cjs) may already load the copy table into a context that mentions v1t; probe first
 if (run('typeof v1t') === 'undefined') run(read('wiki-v1-text.js'));
 // the fetch gate is the first module of the bundle (build_v7.py): it is installed before runtime.js sends anything
 if (fs.existsSync(path.join(ROOT, 'renderer/src/real-gate.js'))) run(read('renderer/src/real-gate.js'));
 const runtime = read('renderer/src/runtime.js');
 run('function livePaint(){ paints++; }'); // the real one renders the whole page; a counter is enough here
 run('const projectPath = (ref,tail=\'\') => \'/api/projects/\'+encodeURIComponent(ref)+(tail?\'/\'+tail:\'\');');
 run('function liveBound(){const p=rt.overview?.project;return p?Object.fromEntries([\'revision\',\'input_version\',\'brief_sha256\'].map(k=>[k,p[k]])):{};}');
 run('function liveAtlasPath(){return null;} const liveWikiV1 = false; const liveWikiHomeActive = () => false; const liveWikiLang = () => true; const rl = (zh,en,tw=zh) => translated(apps[0],[zh,en,tw]);');
 run(slice(runtime, 'async function liveRequest(', 'async function liveRecover('));
 // the automatic refresh decision (the timer itself is not loaded): liveAutoRefreshTick() is what the 10-second timer calls
 const oldTick = !runtime.includes('function liveAutoRefreshTick(');
 run(oldTick ? 'const liveAutoRefreshTick = ' + slice(runtime, 'setInterval(', ',10000);').slice('setInterval('.length) + ';' : slice(runtime, 'function liveRefreshWanted(', 'setInterval('));
 run(read('renderer/src/real-runtime.js'));
 // the feedback half of the Stage 1 ops page: wsBtn and what it draws after a click
 const ops = read('wiki-stage1-ops.js');
 run('const wsTagKinds = v1Lazy({done:[\'✓\',\'完成\'], run:[\'↻\',\'进行中\'], part:[\'◐\',\'部分完成\'], wait:[\'●\',\'等你\'], block:[\'!\',\'被拦下\'], err:[\'✕\',\'出错\'], idle:[\'○\',\'未开始\']});');
 run(slice(ops, 'function wsTag(', 'function wsReadonly('));
 run(slice(ops, '// The four fixed reasons from DESIGN 8.0', 'const wsArchiveText'));
 run('const wsScreenNames = v1Lazy({include:\'纳入\', exclude:\'排除\', pending:\'待定\', \'not-screened\':\'未筛选\'}); function wsLibraryRowFor(workId) { return (rt.library?.rows || []).find(row => row.work_id === workId); }');
 run(slice(ops, 'const WS_ACTIVE', '// ---------- the plan job'));
 run('const wsReadonly = () => false;');
 // dispatch a click through the page's own document handlers, in registration order, honouring stopImmediatePropagation
 const attrsOf = control => control.attrs;
 const control = (attrs, extra = {}) => {
  const dataset = {};
  for (const name of Object.keys(attrs)) if (name.startsWith('data-')) dataset[name.slice(5).replace(/-([a-z0-9])/g, (all, c) => c.toUpperCase())] = attrs[name];
  const self = {attrs, dataset, disabled: false, tagName: 'BUTTON', getAttribute: n => Object.hasOwn(attrs, n) ? attrs[n] : null, hasAttribute: n => Object.hasOwn(attrs, n), ...extra};
  self.closest = selector => selector.split(',').some(part => { const m = part.trim().match(/^\[([\w-]+)\]$/); return m && Object.hasOwn(attrs, m[1]); }) ? self : null;
  return self;
 };
 const click = async target => {
  let stopped = false;
  const event = {type: 'click', target, preventDefault() {}, stopImmediatePropagation() { stopped = true; }, composedPath: () => [target]};
  for (const fn of handlers.click || []) { if (stopped) break; await fn(event); }
 };
 return {context, run, server, fetchLog, timers, clock, hooks, handlers, windowHandlers, storage, control, click, app, documentStub, rt: context.rt, sha,
  settle: async () => { for (let i = 0; i < 20; i++) await new Promise(resolve => setImmediate(resolve)); },
  fireTimers: () => { for (const t of timers.splice(0)) if (!t.done) t.fn(); }};
}

module.exports = {build, read, slice, sha, ROOT};
