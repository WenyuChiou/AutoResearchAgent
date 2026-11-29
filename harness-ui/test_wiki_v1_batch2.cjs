// Second batch of the real-data feedback (gaps 3, 14, 6, 16, 17, 18).
//   g. consent: a step before the scope is saved that names both consents and what not ticking costs; what was saved is read
//      back from project.settings.consent; a project that refused public sources says so before the source buttons are tried.
//   c. an action with no result yet (query-action-*, active-action, uncertain-action, execution-unknown, ...) is shown as
//      such, never as 「还没有查询 / 还没有候选」.
//   d. a plan job that failed validation is not shown as 「规划已保存」; the revision form says the backend keeps no note.
// The page's own code (wiki-stage1-ops.js, wiki-stage1-grant.js) is cut at its hook section and run in a fake page; no network.
'use strict';
const assert = require('node:assert/strict');
const test = require('node:test');
const vm = require('node:vm');
require('./v1_text_shim.cjs');
const {read, slice} = require('./v1_feedback_harness.cjs');

const esc = value => String(value).replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;');
const sha = char => char.repeat(64);
const LIMITS = {model_calls: 5, seconds: 600, search_calls: 5, source_reads: 5, rounds: 5};
const CJK = /[一-鿿]/;
const strip = html => html.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ');
const project = (consent, scoped = true) => ({project_ref: 'p', input_version: 1, revision: 1, brief_sha256: sha('b'), brief: {original_description: 'topic'},
 intake_report: {necessary_clarification_complete: scoped, scope: {geography: {status: 'unrestricted'}, priority_reading_target: {value: 5}}, formal_final_count: {target: 10}},
 settings: consent === undefined ? null : {budgets: {model_calls: 3, seconds: 100, search_calls: 3, source_reads: 3, rounds: 2}, consent}});

function page(overview = {}, {lang = 'zh', extra = {}} = {}) {
 const handlers = {}, posts = [];
 const rt = {ref: 'p', meta: {run_limits: LIMITS}, overview: {project: project({external_search: true, public_source_read: true}), models: {calls_reserved: 0, jobs: []},
  stage1: {progress: {phases: []}, queries: [], delivery: {canonical_package: null}, reading_registration: {status: 'unconnected', missing_works: []}}, ...overview},
  loading: false, busy: false, pending: null, controlHeld: false, error: '', library: null, modelHistory: null, history: null};
 const app = {lang, wikiS1: {}, el: {querySelector: () => null}};
 const ctx = vm.createContext({rt, esc, apps: [app], TextEncoder,
  document: {addEventListener: (type, fn) => { (handlers[type] ||= []).push(fn); }},
  canonicalReadonly: () => false, wikiHomeArchiveBound: () => false, projectPath: (ref, tail) => `/api/projects/${ref}/${tail}`,
  liveScopeValues: () => ({geography: 'unrestricted', geographyValue: '', target: '10', priority: '5', note: 'x'}),
  realModelOffers: () => [], realPlanningState: () => ({allowed: true, current: true, blocking: 0}), realPlanningFailure: () => '',
  realPlanImportReady: () => false, realPlanDraftCurrent: () => !!rt.planDraft, realQueryOwnerOffer: () => null, realCurrent: () => true,
  realReadingOffer: () => null, realReadingExecutable: () => false, realActionEnvelope: () => true,
  realCoverage: () => '', wikiS1Active: () => true, wikiS1Tabs: {}, wikiS1Results: () => '', wikiS1State: () => ({}), wikiS1Index: () => null,
  wikiS1Relations: {}, wikiS1Checks: {}, wikiS1Check: () => 'unchecked', wikiS1Evidence: () => '', wikiS1Selected: () => '', wikiS1VisibleSources: () => [],
  livePaint() {}, liveRefresh: async () => {}, liveBound: () => ({}), window: {RESEARCH_PROJECTS: {credential: 'x'}}, v7AfterRender: () => {},
  livePost: async (tail, body) => { posts.push({tail, body}); }, ...extra});
 const ops = read('wiki-stage1-ops.js'), grant = read('wiki-stage1-grant.js');
 vm.runInContext(ops.slice(0, ops.indexOf('// ---------- hooks into')), ctx);
 vm.runInContext(grant.slice(0, grant.indexOf('// ---------- hooks into')), ctx);
 // the part of the ops hook section the confirm flow lives in
 vm.runInContext('const wsOpsActive = () => true;', ctx);
 vm.runInContext(slice(ops, 'const wsScreenNames = v1Lazy(', '// The evidence-review fold'), ctx);
 vm.runInContext(slice(ops, 'async function wsConfirmScope(', "document.addEventListener('change', event => {\n const app = apps[0];\n if (!wsOpsActive"), ctx);
 vm.runInContext("document.addEventListener('click', event => {\n const cancel = event.target.closest?.('[data-wsg-confirm-cancel]');" + slice(grant, "const cancel = event.target.closest?.('[data-wsg-confirm-cancel]');", "if (button && !button.disabled) wsgSubmit();").replace(/^[^\n]*\n/, '\n') + " if (false) {}\n});", ctx);
 const control = attrs => ({dataset: Object.fromEntries(Object.entries(attrs).filter(([n]) => n.startsWith('data-')).map(([n, v]) => [n.slice(5).replace(/-([a-z])/g, (all, c) => c.toUpperCase()), v])),
  disabled: false, hasAttribute: n => Object.hasOwn(attrs, n), closest(selector) { return selector.split(',').some(part => { const m = part.trim().match(/^\[([\w-]+)\]$/); return m && Object.hasOwn(attrs, m[1]); }) ? this : null; }});
 const click = async attrs => { const target = control(attrs); let stopped = false; for (const fn of handlers.click || []) { if (stopped) break; await fn({target, preventDefault() {}, stopImmediatePropagation() { stopped = true; }}); } };
 return {ctx, rt, app, posts, click, run: code => vm.runInContext(code, ctx)};
}

// ---------------------------------------------------------------- g. consent
test('g: saving is two steps; the first only shows both consents, the unticked one marked, and sends nothing', async () => {
 const h = page({project: project(undefined, false)});
 const form = h.run('wsgFormFor("p")');
 form.search = true; form.source = false; // only one of the two ticked
 await h.click({'data-ws-confirm': 'save'});
 assert.equal(h.posts.length, 0, 'nothing is sent by the first press');
 assert.equal(form.confirming, 'save');
 const html = h.run('wsgConsentCard()');
 assert.match(html, /data-wsg-confirm-step/);
 const off = html.match(/<li class="ws-consent-off"[^>]*data-wsg-consent-line="([a-z_]+)"[\s\S]*?<\/li>/);
 assert.ok(off && off[1] === 'public_source_read', 'the unticked consent is the marked one');
 assert.match(strip(off[0]), /没勾.*同意读取公开来源.*没勾：这个课题之后不能取源、不能读全文，也就没有证据。范围保存后目前不能修改/);
 assert.equal((html.match(/ws-consent-off/g) || []).length, 1, 'only the unticked one is marked');
 assert.match(html, /<li class="ws-consent-on"[^>]*data-wsg-consent-line="external_search"[^>]*>[\s\S]*勾了：这个课题可以联网检索公开文献/);
 assert.match(strip(html), /有 1 项没勾 请确认你是故意不勾的/);
 assert.match(html, /data-ws-confirm="save" data-ws-final/, 'the second button is the one that saves');
 // neither ticked: both marked
 form.search = false;
 assert.equal((h.run('wsgConsentCard()').match(/ws-consent-off/g) || []).length, 2);
 // both ticked: nothing marked, still a step
 form.search = true; form.source = true;
 const clean = h.run('wsgConsentCard()');
 assert.equal((clean.match(/ws-consent-off/g) || []).length, 0);
 assert.match(strip(clean), /两项都勾了/);
});

test('g: the save goes out on the press inside the step, once, and the step closes', async () => {
 const h = page({project: project(undefined, false)});
 const form = h.run('wsgFormFor("p")');
 form.search = true; form.source = false;
 await h.click({'data-ws-confirm': 'advance'});
 assert.equal(form.confirming, 'advance');
 await h.click({'data-ws-confirm': 'advance', 'data-ws-final': ''});
 assert.equal(form.confirming, null);
 assert.equal(h.posts[0]?.tail, 'confirm');
 assert.equal(h.posts.filter(p => p.tail === 'confirm').length, 1);
 // back out: the step closes and nothing is sent
 const k = page({project: project(undefined, false)});
 const kForm = k.run('wsgFormFor("p")');
 await k.click({'data-ws-confirm': 'save'});
 assert.equal(kForm.confirming, 'save');
 await k.click({'data-wsg-confirm-cancel': ''});
 assert.equal(kForm.confirming, null);
 assert.equal(k.posts.length, 0);
});

test('g: what the service stored is read back and shown on the page, with the consequence of a refused one', () => {
 const h = page({project: project({external_search: true, public_source_read: false, browser_fallback: false})});
 const html = h.run('wsgConsentReadback()');
 assert.match(strip(html), /已保存的同意项 ：外部检索 同意；读取公开来源 不同意/);
 assert.match(strip(html), /不能取源 这个课题没有同意读取公开来源：不能取源、不能读全文，也就没有证据。范围保存后目前不能修改（需要后台）/);
 // and it is in the run tab, which is what the page shows after the scope is saved
 const tab = read('wiki-stage1-grant.js');
 assert.match(tab, /wsgConsentReadback\(\) \+ wsgCardHtml\(\)/);
 const both = page({project: project({external_search: true, public_source_read: true})}).run('wsgConsentReadback()');
 assert.match(strip(both), /外部检索 同意；读取公开来源 同意/);
 assert.doesNotMatch(both, /不能取源/);
 assert.equal(page({project: project(undefined)}).run('wsgConsentReadback()'), '', 'no saved consent object: nothing is invented');
 assert.equal(page({project: project({external_search: true, public_source_read: false}, false)}).run('wsgConsentReadback()'), '', 'before the scope is saved there is nothing saved to read back');
 for (const lang of ['en', 'tw']) {
  const text = page({project: project({external_search: false, public_source_read: false})}, {lang}).run('wsgConsentReadback()');
  assert.ok(!text.includes('⁠'), lang + ' has no untranslated text');
  if (lang === 'en') assert.doesNotMatch(text.replace(/<code>[^<]*<\/code>/g, ''), CJK);
 }
});

test('g: a project that refused public sources says so on the paper card before any source button is tried', () => {
 const paper = consent => {
  const h = page({project: project(consent), stage1: {progress: {phases: []}, source_execution: {project_ref: 'p', revision: 1, jobs: {}, grants: {}}, queries: []}});
  h.rt.paperDetail = {row: {work_id: 'w1', source_status: 'none'}, reading_offer: {available: false}, binding: {}};
  h.rt.library = {rows: [{index: 0, work_id: 'w1'}]};
  return h.run('wsPaperProcess("w1")');
 };
 const off = paper({external_search: true, public_source_read: false});
 assert.match(off, /data-ws-consent-hint/);
 assert.match(strip(off), /这个课题没有同意读取公开来源：不能取源、不能读全文，也就没有证据。不用点下面的按钮/);
 const btn = attr => off.slice(off.indexOf('<span class="ws-btn"><button type="button" class="hs-button " data-v1-write ' + attr) || 0, off.indexOf('</span>', off.indexOf(attr)) + 7);
 assert.match(btn('data-v7-workflow="source-preview"'), /disabled/);
 assert.match(btn('data-v7-workflow="source-preview"'), /这个课题保存范围时没有同意读取公开来源，不能取源/);
 assert.match(btn('data-v7-workflow="reading-authorize"'), /disabled/);
 assert.match(btn('data-v7-workflow="reading-authorize"'), /不能读全文/);
 const on = paper({external_search: true, public_source_read: true});
 assert.doesNotMatch(on, /data-ws-consent-hint/);
 assert.doesNotMatch(on.slice(on.indexOf('data-v7-workflow="source-preview"') - 80, on.indexOf('data-v7-workflow="source-preview"') + 60), /disabled/);
 assert.doesNotMatch(paper(undefined), /data-ws-consent-hint/, 'a project without saved settings is not one that refused');
});

// ---------------------------------------------------------------- c. no result yet
const NOT_YET = /还没有查询|还没有可筛选|这里还没有检索候选|还没有检索候选|这里还没有查询/;
const cases = [
 ['stage1_status query-action-dispatching (ledger absent)', {stage1_status: 'query-action-dispatching'}, 'active', /状态：dispatching/],
 ['stage1_status query-action-dispatch-unobserved', {stage1_status: 'query-action-dispatch-unobserved'}, 'uncertain', /状态：dispatch-unobserved/],
 ['stage1_status query-action-execution-unknown', {stage1_status: 'query-action-execution-unknown'}, 'uncertain', /状态：execution-unknown/],
 ['stage1_status query-action-running', {stage1_status: 'query-action-running'}, 'active', /状态：running/],
 ['screening_library.status query-action-dispatching', {screening_library: {status: 'query-action-dispatching'}}, 'active', /状态：dispatching/],
 ['progress.next_action active-action', {progress: {phases: [], next_action: {phase_id: 'query', reason: 'active-action'}}}, 'active', /状态：active-action/],
 ['progress.next_action uncertain-action', {progress: {phases: [], next_action: {phase_id: 'query', reason: 'uncertain-action'}}}, 'uncertain', /状态：uncertain-action/],
 ['query_execution.status dispatching', {query_execution: {status: 'dispatching', jobs: {}}}, 'active', /状态：dispatching/],
 ['query_execution.status dispatch-unobserved', {query_execution: {status: 'dispatch-unobserved', jobs: {}}}, 'uncertain', /状态：dispatch-unobserved/],
 ['query job execution-unknown', {query_execution: {status: 'completed', jobs: {a: {status: 'execution-unknown', recorded_at: '2026-11-28T13:31:15Z'}}}}, 'uncertain', /从 .*2026.* 开始/],
 ['query history row dispatching with a start time', {query_execution: {status: 'completed', jobs: {}, query_history: {history: [{status: 'dispatching', started_at: '2026-11-28T13:31:15Z'}]}}}, 'active', /从 .*2026.* 开始/],
 ['source job dispatching', {source_execution: {jobs: {s: {status: 'dispatching'}}}}, 'active', /来源获取或阅读/],
 ['bootstrap expired', {query_execution: {status: 'completed', jobs: {b: {status: 'execution-unknown', error: {code: 'project-query-bootstrap-expired'}}}}}, 'bootstrap-expired', /后台目前没有恢复办法，需要重开课题或等后台修复/],
 ['owner-reopen-required', {stage1_status: 'owner-reopen-required'}, 'owner', /恢复所有权/]
];
for (const [name, stage1, kind, say] of cases) {
 test('c: ' + name + ' is shown as an action without a result, not as nothing yet', () => {
  const h = page({stage1: {progress: {phases: []}, queries: [], ledger: undefined, ...stage1}});
  const found = h.run('wsInflight()');
  assert.ok(found, 'recognised');
  assert.equal(found.kind, kind);
  const note = h.run('wsInflightNote()');
  assert.match(strip(note), say);
  assert.match(note, new RegExp('data-ws-inflight="' + kind + '"'));
  assert.match(note, /data-live-action="refresh"/, 'a refresh button');
  if (kind !== 'owner') assert.match(strip(note), /有一条动作还没有结果/);
  assert.match(strip(note), /候选和查询记录要等这条动作有结果才会出现/);
  assert.match(note, /<details class="ws-tech">[\s\S]*<code>[^<]+<\/code>/, 'the raw status is in the technical details');
  // every place that used to say 「还没有…」 says the action has no result
  const shown = [h.run('wsSummary({id:"query"})'), h.run('wsSummary({id:"screening"})'), h.run('wsQueryTable()'), h.run('wsScreeningDetail()'), h.run('wsCandidatePanel()')];
  for (const text of shown) assert.doesNotMatch(strip(text), NOT_YET, text.slice(0, 80));
  assert.match(strip(shown[0]), /有一条动作还没有结果|有一条动作/);
  assert.match(shown[4], /data-ws-inflight/);
  // English and Traditional Chinese
  for (const lang of ['en', 'tw']) {
   h.app.lang = lang;
   const text = h.run('wsInflightNote()');
   assert.ok(!text.includes('⁠'), `${lang}: no untranslated text`);
   if (lang === 'en') assert.doesNotMatch(strip(text.replace(/<code>[^<]*<\/code>/g, '')), CJK);
  }
 });
}
test('c: without an action in flight the old wording stays (no false alarm)', () => {
 const h = page({stage1: {progress: {phases: [{phase_id: 'query', status: 'recorded', reason: 'x'}]}, queries: [], query_execution: {status: 'ready', jobs: {}}}});
 assert.equal(h.run('wsInflight()'), null);
 assert.match(h.run('wsQueryTable()'), /这里还没有查询/);
 assert.match(h.run('wsCandidatePanel()'), /这里还没有检索候选/);
 assert.equal(h.run('wsInflightNote()'), '');
});
test('c: the start time is shown when the saved history has one, and said to be missing when no row has one', () => {
 const withTime = page({stage1: {progress: {phases: []}, stage1_status: 'query-action-dispatching'}});
 withTime.rt.history = {actions: [{kind: 'stage1-query-execute', status: 'intent-recorded', recorded_at: '2026-11-28T13:31:15Z'}]};
 assert.match(strip(withTime.run('wsInflightNote()')), /从 .*2026.* 开始/);
 const without = page({stage1: {progress: {phases: []}, stage1_status: 'query-action-dispatching'}});
 assert.match(strip(without.run('wsInflightNote()')), /服务没有给出开始时间/);
});

// ---------------------------------------------------------------- d. plan failed validation
const failure = "coverage-schema:Proposal: 'multi_step' does not match '^[a-z][a-z0-9-]*$'";
test('d: a plan that failed validation is not shown as saved; the reason, the raw text and the next step are', () => {
 const h = page({stage1: {progress: {phases: [{phase_id: 'planning', status: 'recorded', reason: 'plan-recorded'}]}, queries: []}});
 h.rt.modelHistory = {actions: [{result: {operation: 'plan-search', status: 'validation-failed', output_ref: 'out-1', output_sha256: sha('e'), failure}}]};
 const summary = h.run('wsSummary({id:"planning"})');
 assert.equal(summary, '规划没过校验');
 assert.doesNotMatch(summary, /规划已保存/);
 const rows = h.run('wsPhaseRows()');
 const planning = rows.find(row => row.id === 'planning');
 assert.equal(planning.kind, 'err');
 assert.equal(planning.label, '没过校验');
 const detail = h.run('wsPlanDetail(false)');
 assert.match(detail, /data-ws-plan-failed="validation-failed"/);
 assert.match(strip(detail), /模型写出的规划没有通过校验，所以它不是可用的规划/);
 assert.match(strip(detail), /下一步：点「审阅已保存规划」，改好后「校验并保存修订」；改不好就重开课题/);
 assert.ok(detail.includes('<code>' + failure.replace(/'/g, "'") + '</code>') || detail.includes(esc(failure)), 'the service text is in the technical details');
 assert.doesNotMatch(strip(detail), /Codex 本次生成/, 'the saved text is not presented as the plan');
 assert.match(strip(detail), /没通过校验的模型原文，不是可用的规划/);
 for (const lang of ['en', 'tw']) {
  h.app.lang = lang;
  const text = h.run('wsPlanFailureBox()');
  assert.ok(!text.includes('⁠'), lang + ' text is translated');
  if (lang === 'en') assert.doesNotMatch(strip(text.replace(/<code>[^<]*<\/code>/g, '')), CJK);
  assert.ok(!/Plan saved|規劃已儲存/.test(h.run('wsSummary({id:"planning"})')));
 }
});
test('d: a validated plan is still saved, and an unconfirmed one says so', () => {
 const ok = page();
 ok.rt.modelHistory = {actions: [{result: {operation: 'plan-search', status: 'plan-validated-not-executed', output_ref: 'out-1'}}]};
 assert.equal(ok.run('wsSummary({id:"planning"})'), '规划已保存');
 assert.equal(ok.run('wsPlanFailureBox()'), '');
 const unknown = page();
 unknown.rt.modelHistory = {actions: [{result: {operation: 'plan-search', status: 'execution-unknown', output_ref: 'out-1'}}]};
 assert.equal(unknown.run('wsSummary({id:"planning"})'), '规划结果没法确认');
 assert.match(strip(unknown.run('wsPlanFailureBox()')), /不会自动重发/);
 // the last plan job counts: a failed first try followed by a good one is saved
 const later = page();
 later.rt.modelHistory = {actions: [{result: {operation: 'plan-search', status: 'validation-failed', output_ref: 'a', failure}}, {result: {operation: 'plan-search', status: 'completed', output_ref: 'b'}}]};
 assert.equal(later.run('wsSummary({id:"planning"})'), '规划已保存');
});
test('d: the revision form does not offer a note box the backend would not store, and says so', () => {
 const h = page();
 h.rt.planDraft = {text: '{}'};
 const form = h.run('wsPlanDraft()');
 assert.match(form, /data-ws-note-unsupported/);
 assert.match(strip(form), /后台暂不保存修订说明（需要后台）/);
 assert.doesNotMatch(form, /<textarea[^>]*(note|reason)/i, 'no extra box that would be dropped');
 // the compile request has no field for a note (project_intake.py compile: key, revision, input_version, brief_sha256, request, as_of)
 assert.doesNotMatch(read('renderer/src/real-runtime.js').match(/livePost\('compile'[^)]*\)/)[0], /note|reason/);
});
