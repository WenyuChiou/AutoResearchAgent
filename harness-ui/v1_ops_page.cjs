// Test helper (not a test): the Stage 1 ops and grant modules (cut at their hook sections, plus the click handlers of the scope flow)
// run in a fake page. Shared by test_wiki_v1_batch2.cjs and test_wiki_v1_batch3.cjs.
'use strict';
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
  livePaint() {}, setTimeout: () => 0, liveRefresh: async () => {}, liveBound: () => ({}), window: {RESEARCH_PROJECTS: {credential: 'x'}}, v7AfterRender: () => {},
  livePost: async (tail, body) => { posts.push({tail, body}); }, ...extra});
 const ops = read('wiki-stage1-ops.js'), grant = read('wiki-stage1-grant.js');
 vm.runInContext(ops.slice(0, ops.indexOf('// ---------- hooks into')), ctx);
 vm.runInContext(grant.slice(0, grant.indexOf('// ---------- hooks into')), ctx);
 // the part of the ops hook section the confirm flow lives in
 vm.runInContext('const wsOpsActive = () => true;', ctx);
 vm.runInContext(slice(ops, 'const wsScreenNames = v1Lazy(', '// The evidence-review fold'), ctx);
 vm.runInContext(slice(ops, 'const wsRetiredNames', 'function wsRetireOldForms(root) {'), ctx);
 vm.runInContext(slice(ops, 'const WS_STEP_DELAY_MS', "document.addEventListener('change', event => {\n const app = apps[0];\n if (!wsOpsActive"), ctx);
 vm.runInContext("document.addEventListener('click', event => {\n const cancel = event.target.closest?.('[data-wsg-confirm-cancel]');" + slice(grant, "const cancel = event.target.closest?.('[data-wsg-confirm-cancel]');", "if (button && !button.disabled) wsgSubmit();").replace(/^[^\n]*\n/, '\n') + " if (false) {}\n});", ctx);
 const control = attrs => ({dataset: Object.fromEntries(Object.entries(attrs).filter(([n]) => n.startsWith('data-')).map(([n, v]) => [n.slice(5).replace(/-([a-z])/g, (all, c) => c.toUpperCase()), v])),
  disabled: false, hasAttribute: n => Object.hasOwn(attrs, n), closest(selector) { return selector.split(',').some(part => { const m = part.trim().match(/^\[([\w-]+)\]$/); return m && Object.hasOwn(attrs, m[1]); }) ? this : null; }});
 const click = async attrs => { const target = control(attrs); let stopped = false; for (const fn of handlers.click || []) { if (stopped) break; await fn({target, preventDefault() {}, stopImmediatePropagation() { stopped = true; }}); } };
 return {ctx, rt, app, posts, click, run: code => vm.runInContext(code, ctx)};
}


module.exports = {page, esc, sha, project, strip, CJK, LIMITS};
