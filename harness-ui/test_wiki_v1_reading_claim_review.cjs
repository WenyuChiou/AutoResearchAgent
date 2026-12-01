// Gap 33: before a delivery exists, the candidate paper card is where a paper's model reading draft is reviewed.
//   - 「Codex 阅读」 has a button 「审阅这篇的阅读草稿」. It finds this paper's latest read-paper job in the model history
//     (GET models/actions, project_model.py _public_job: operation, work_ref, output_ref, reading_draft.sha256; oldest first) and
//     reads stage1/reading/{output_ref} through the existing reading-draft handler (real-runtime.js). No such job: disabled, with why.
//   - The reading view is shown only under its own paper: a draft names it by work_id (project_stage1_claims.py _view), a saved-source
//     review by work_ref (project_reading_review.py _source_view). Clicking the same paper again keeps that paper's view.
//   - One evidence-span form per offer of the draft view (the old realReadingReview form), with the data-v7-claim-* names the
//     claim-save handler reads by index; after a delivery those forms live beside the delivered evidence only (one copy per page).
//   - stage1/reading-review is a heavy write (register_reading replays the ledger under the intake lock), like stage1/claim.
// The page's own code (v1_feedback_harness.cjs plus the per-paper part of wiki-stage1-ops.js) runs against a fake service; the
// rendered HTML is mounted in a tiny fake DOM so the old handlers' document.querySelector finds the fields on the card. No network.
// V1_TEST_ROOT=<folder with older copies of the harness-ui files> runs the same checks against older code.
'use strict';
const assert = require('node:assert/strict');
const test = require('node:test');
const {build, read, slice, sha} = require('./v1_feedback_harness.cjs');

const strip = html => html.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ').trim();
const unesc = s => s.replaceAll('&lt;', '<').replaceAll('&gt;', '>').replaceAll('&quot;', '"').replaceAll('&amp;', '&');
const OUT_W1 = sha('1'), OUT_W1_OLD = sha('3'), OUT_W2 = sha('2'), DRAFT_W1 = sha('e'), DRAFT_W1_OLD = sha('9'), DRAFT_W2 = sha('f');
const CLASSIFICATION = ['topic_cluster', 'method', 'geography', 'population', 'data_type', 'domain'];
const FINDINGS = ['question', 'data', 'method', 'main_findings', 'limitations', 'relevance', 'transferability'];

// ---- a tiny DOM over rendered HTML: enough for querySelector('[name]') / ('[name="value"]'), .value and .checked
function mount(html) {
 const nodes = [];
 const re = /<(textarea|input|select|div|details|section|button)\b([^>]*)>/g;
 let m;
 while ((m = re.exec(html))) {
  const attrs = {};
  for (const a of m[2].matchAll(/([\w-]+)(?:="([^"]*)")?/g)) attrs[a[1]] = a[2] === undefined ? '' : unesc(a[2]);
  const node = {tag: m[1], attrs, at: m.index, checked: Object.hasOwn(attrs, 'checked'), value: attrs.value ?? ''};
  if (m[1] === 'textarea') node.value = unesc(html.slice(re.lastIndex, html.indexOf('</textarea>', re.lastIndex)));
  if (m[1] === 'select') {
   const body = html.slice(re.lastIndex, html.indexOf('</select>', re.lastIndex));
   const options = [...body.matchAll(/<option value="([^"]*)"([^>]*)>/g)];
   node.options = options.map(o => o[1]);
   node.preselected = options.filter(o => /\bselected\b/.test(o[2])).map(o => o[1]);
   node.value = (options.find(o => /\bselected\b/.test(o[2])) || options[0])?.[1] ?? '';
  }
  nodes.push(node);
 }
 const matcher = selector => {
  const s = selector.match(/^\[([\w-]+)(?:="([^"]*)")?\]$/);
  if (!s) throw new Error('fake DOM: unsupported selector ' + selector);
  return node => Object.hasOwn(node.attrs, s[1]) && (s[2] === undefined || node.attrs[s[1]] === s[2]);
 };
 const all = selector => nodes.filter(matcher(selector));
 for (const node of nodes) node.querySelector = selector => nodes.find(n => n.at > node.at && matcher(selector)(n)) || null;
 return {nodes, all, querySelector: selector => all(selector)[0] || null};
}

// ---- backend shapes (synthetic values)
const project = {project_ref: 'p', input_version: 1, revision: 1, brief_sha256: sha('b')};
const span = (n, source_id) => ({source_id, text_sha256: sha('7'), start_byte: n * 10, end_byte: n * 10 + 8, quote: 'quote ' + n, claim_id: null});
// GET stage1/reading/{output_ref}: project_reading_review.py view = project_stage1_claims.py _view + reading_review_offer
function draftView(output_ref, draft_sha256, work_id, ledger) {
 const evidence = [span(0, 'src-a'), span(1, 'src-b')];
 return {...project, ledger_state_sha256: ledger, output_ref, draft_sha256, work_id, version_id: 'v-' + work_id,
  draft: {summary: 'S', classification: Object.fromEntries(CLASSIFICATION.map(k => [k, 'c-' + k])), findings: Object.fromEntries(FINDINGS.map(k => [k, 'f-' + k])),
   limitations: [], open_questions: [], evidence},
  offers: evidence.map((s, i) => ({evidence_index: i, offer_ref: 'claim-' + String(i).repeat(32), offer_sha256: String(i + 4).repeat(64), source_id: s.source_id, quote: s.quote, existing_claim_id: null})),
  stage1_complete: false, scientific_acceptance: false, model_calls: 0, grants_external_permission: false,
  reading_review_offer: {offer_ref: 'reading-' + 'd'.repeat(32), offer_sha256: sha('d'), grants_execution: false, stage1_complete: false}};
}
// GET stage1/source-reading/{work}: project_reading_review.py _source_view (no evidence offers; its claims use another route)
function sourceView(work_ref, ledger) {
 return {...project, ledger_state_sha256: ledger, work_ref, version_id: 'v-' + work_ref, source_mode: 'saved-source-review', source_snapshot_sha256: sha('5'),
  sources: [], source_failures: [], claims: [], claim_ids: [], classification: Object.fromEntries(CLASSIFICATION.map(k => [k, 'Unknown'])),
  findings: Object.fromEntries(FINDINGS.map(k => [k, 'Unknown'])), roles: [], stage1_complete: false, scientific_acceptance: false, model_calls: 0,
  reading_review_offer: {offer_ref: 'source-reading-' + '6'.repeat(32), offer_sha256: sha('6'), grants_execution: false, stage1_complete: false}};
}
// POST stage1/claim 200. Shape taken from a real run's reply, kind=stage1-claim (synthetic values): the receipt of
// project_stage1_claims.py claim (the producer's dict at :312-319) through stage1._mutate and project_intake.py _receipt (:136-143).
const claimSaved = (body, ledger) => ({project_ref: 'p', key: body.key, kind: 'stage1-claim', request_sha256: sha('a'), status: 'saved', recorded_at: '2000-01-01T00:00:00+00:00',
 claim_event_id: 'e000009', ledger_state_sha256: ledger, reading_locator: {claim_id: 'e000009', end: 18, quote: 'quote ' + body.evidence_index, source_id: 'src-a', start: 10, text_sha256: sha('7')},
 reading_registration_complete: false, scientific_acceptance: false, stage1_complete: false, replayed: false, execution_authorized: false});
// POST stage1/reading-review 200. Shape taken from a real run's reply, kind=stage1-reading-registry (synthetic values): the
// registry entry returned by project_stage1_records.py _register save (:222-227) through intake._perform and _receipt.
const readingSaved = body => ({key: body.key, kind: 'stage1-reading-registry', project_ref: 'p', recorded_at: '2000-01-01T00:00:00+00:00',
 registry_entry: {basis: {binding: {brief_sha256: sha('b'), input_version: 1, plan_manifest_sha256: sha('c'), project_id: 'p', settings_sha256: sha('d')}, core_run_id: 'run-synthetic', manifest_sha256: sha('e'), materials_root: 'materials-synthetic', run_ref: 'run-ref-synthetic'},
  payload: {candidate_event_id: 'e000001', claims: [], classification: body.review.classification, decision_event_id: 'e000002', findings: body.review.findings, registered_by: 'human', review_event_id: null,
   roles: body.review.roles, schema_version: '1.0.0', source_ids: ['src-a'], version_id: 'v-w1', work_id: 'w1'}, ref: 'stage1-reading-registry-' + 'f'.repeat(64), sha256: sha('f')},
 request_sha256: sha('a'), status: 'saved', replayed: false, execution_authorized: false});
// 409 for a save that already exists. Shape taken from a real run's reply to a second reading-review (synthetic values): the error and
// the known-unsent receipt (project_stage1_records.py _register reserve :217-221 saved-reading-entry-already-registered; the claim
// counterpart is project_stage1_claims.py _prepare :218 stage1-claim-evidence-already-reviewed).
const refusal = (kind, error, key) => ({error, receipt: {project_ref: 'p', key, kind, request_sha256: sha('a'), status: 'known-unsent', error, recorded_at: '2000-01-01T00:00:00+00:00', replayed: false, execution_authorized: false}});
// GET models/actions and models/actions/{offset}: project_model.py history -> _public_job rows (key, project_ref, input_version,
// brief_sha256, operation, status, work_ref, output_ref, reading_draft), 32 a page, oldest first, next_offset and job_count
let jobSeq = 0;
const job = (operation, work_ref, output_ref, draftSha, status = 'content-review-pending', binding = {}) => ({kind: 'model-operation', project_ref: 'p', operation, status,
 key: 'job-' + (++jobSeq), input_version: 1, brief_sha256: sha('b'), ...binding, work_ref, output_ref, output_sha256: sha('8'), output_preview: 'preview', ...(draftSha ? {reading_draft: {sha256: draftSha, bytes: 100, snapshot_sha256: sha('4'), work_id: work_ref, version_id: 'v-' + work_ref, evidence_count: 2}} : {})});

// One tab with the page's own code: the request part (harness), the per-paper part of the ops page and the fake service.
const JOBS = () => [job('plan-search', null, sha('0'), null), job('read-paper', 'w1', OUT_W1_OLD, DRAFT_W1_OLD), job('read-paper', 'w2', OUT_W2, DRAFT_W2), job('read-paper', 'w1', OUT_W1, DRAFT_W1), job('read-paper', 'w1', null, null, 'failed')];
async function paperPage({delivered = false, jobs = JOBS(), existing = false} = {}) {
 const h = build();
 const c = h.context;
 c.window.RESEARCH_PROJECTS.models = true; // the page reads models/native and models/actions on every refresh
 h.jobs = jobs;
 Object.assign(c, {wikiS1Relations: {}, wikiS1Checks: {}, wikiS1Check: () => 'unchecked', wikiS1VisibleSources: () => [], wikiS1Evidence: () => c.wsTestPrevEvidence || '',
  wikiS1Selected: () => '', wsOpsActive: () => true, wikiS1Index: () => (delivered ? {papers: []} : null)});
 const ops = read('wiki-stage1-ops.js');
 h.run(slice(ops, 'const wsCodeWords = ', '// ---------- hooks into'));
 // the per-paper section; the harness already declared wsScreenNames
 h.run(slice(ops, '// ---------- 8.8 / 8.9', "// Loading a paper's record").replace(/^const wsScreenNames = .*$/m, ''));
 h.run(slice(ops, '// Loading a paper', '// Radio / checkbox gates'));
 h.reads = []; h.posts = [];
 h.server.override = (url, init) => {
  let m;
  if (url === '/api/projects/p/models/native') return {status: 200, body: {project_ref: 'p', revision: 1, native_actions: [], jobs: []}};
  if ((m = url.match(/^\/api\/projects\/p\/models\/actions(?:\/(\d+))?$/)) && init.method === 'GET') {
   if (m[1] !== undefined) h.reads.push(url);
   const offset = Number(m[1] || 0), total = h.jobs.length;
   return {status: 200, body: {project_ref: 'p', revision: 1, actions: h.jobs.slice(offset, offset + 32), authorizations: {}, offset, next_offset: offset + 32 < Math.max(total, h.authorizations || 0) ? offset + 32 : null, order: 'oldest-first', job_count: total, authorization_count: h.authorizations || 0, automatic_resend: false}};
  }
  if ((m = url.match(/^\/api\/projects\/p\/stage1\/reading\/([0-9a-f]{64})$/)) && init.method === 'GET') {
   h.reads.push(url);
   if (h.readingRefused) return {status: 409, body: {error: h.readingRefused}};
   const v = {[OUT_W1]: [DRAFT_W1, 'w1'], [OUT_W1_OLD]: [DRAFT_W1_OLD, 'w1'], [OUT_W2]: [DRAFT_W2, 'w2']}[m[1]];
   const view = v && draftView(m[1], v[0], v[1], h.server.ledger);
   if (view && existing) view.offers[1].existing_claim_id = 'claim-event-1';
   if (view && h.draftShaServed) view.draft_sha256 = h.draftShaServed;
   return v ? {status: 200, body: view} : {status: 409, body: {error: 'stage1-claim-reading-draft-unavailable'}};
  }
  if ((m = url.match(/^\/api\/projects\/p\/stage1\/source-reading\/([\w-]+)$/)) && init.method === 'GET') { h.reads.push(url); return {status: 200, body: sourceView(m[1], h.server.ledger)}; }
  if (init.method === 'POST' && (m = url.match(/\/stage1\/(claim|reading-review)$/))) {
   h.posts.push({url, body: init.body});
   const claim = m[1] === 'claim', notesKey = init.body.output_ref || init.body.work_ref;
   // the service refuses a second save of the same span or the same notes; nothing is written (409, no ledger change)
   if (claim && h.reviewedSpans?.has(init.body.evidence_index)) return {status: 409, body: refusal('stage1-claim', 'stage1-claim-evidence-already-reviewed', init.body.key)};
   if (!claim && h.registeredNotes?.has(notesKey)) return {status: 409, body: refusal('stage1-reading-registry', 'saved-reading-entry-already-registered', init.body.key)};
   if (h.ledgerMoves) h.server.ledger = sha(String(h.posts.length + 1)); // a saved claim appends to the ledger: its state hash changes
   (claim ? (h.reviewedSpans ||= new Set()).add(init.body.evidence_index) : (h.registeredNotes ||= new Set()).add(notesKey));
   return {status: 200, body: claim ? claimSaved(init.body, h.server.ledger) : readingSaved(init.body)};
  }
  return undefined;
 };
 await h.run('liveRefresh')('p');
 h.rt.library = {project_ref: 'p', input_version: 1, projection_sha256: sha('c'), offset: 0, next_offset: null, total: 2,
  rows: [{index: 0, work_id: 'w1', title: 'Paper one', screening_status: 'not-screened', source_status: 'available'}, {index: 1, work_id: 'w2', title: 'Paper two', screening_status: 'not-screened', source_status: 'available'}]};
 h.fetchLog.length = 0;
 // the page repaints by rendering the candidate panel again and mounting it
 h.paint = () => { h.html = h.run('wsCandidatePanel()'); h.dom = mount(h.html); h.documentStub.querySelector = selector => h.dom.querySelector(selector); return h.html; };
 c.livePaint = () => { c.paints++; h.paint(); };
 h.open = async index => { await h.click(h.control({'data-real-paper': String(index)})); await h.settle(); h.paint(); };
 h.press = async attrs => { await h.click(h.control({'data-v1-write': '', ...attrs})); await h.settle(); h.paint(); };
 return h;
}
const card = h => h.html.slice(h.html.indexOf('data-ws-process'));
const buttonOf = (html, attr) => { const at = html.indexOf(attr); assert.ok(at > 0, 'button ' + attr); return html.slice(html.lastIndexOf('<span class="ws-btn">', at), html.indexOf('</span>', at) + 7); };

test('the draft button reads this paper\'s latest saved read-paper draft through the existing reading-draft handler', async () => {
 const h = await paperPage();
 await h.open(0);
 const btn = buttonOf(card(h), 'data-v7-workflow="reading-draft"');
 assert.match(strip(btn), /审阅这篇的阅读草稿/);
 assert.match(btn, /data-v7-index="3"/, 'the latest read-paper job of w1 with an output and a saved draft (index 3), not the older one, not w2, not the failed one');
 assert.doesNotMatch(btn, /disabled/);
 await h.press({'data-v7-workflow': 'reading-draft', 'data-v7-index': '3'});
 assert.deepEqual(h.reads, ['/api/projects/p/stage1/reading/' + OUT_W1]);
 assert.equal(h.rt.readingView.output_ref, OUT_W1);
 assert.match(card(h), /data-v7-reading-review/, 'the notes form of the draft is on the card');
 assert.match(card(h), /已有阅读/);
 // the other paper finds its own job
 await h.open(1);
 assert.match(buttonOf(card(h), 'data-v7-workflow="reading-draft"'), /data-v7-index="2"/);
});

test('no saved draft for this paper: the button is disabled and says why', async () => {
 const none = await paperPage({jobs: [job('read-paper', 'w2', OUT_W2, DRAFT_W2), job('read-paper', 'w1', OUT_W1, null), job('read-paper', 'w1', null, null, 'failed')]});
 await none.open(0);
 let btn = buttonOf(card(none), 'data-v7-workflow="reading-draft"');
 assert.match(btn, /disabled/);
 assert.doesNotMatch(btn, /data-v7-index/, 'no index is offered for a job that does not exist');
 assert.match(strip(btn), /这篇还没有保存的 Codex 阅读草稿：先运行一次已授权的 Codex 阅读/);
 const unread = await paperPage();
 unread.rt.modelHistory = null;
 await unread.open(0);
 btn = buttonOf(card(unread), 'data-v7-workflow="reading-draft"');
 assert.match(btn, /disabled/);
 assert.match(strip(btn), /页面没有读到 Codex 任务记录/);
 for (const lang of ['en', 'tw']) {
  none.app.lang = lang;
  const text = strip(buttonOf(none.paint() && card(none), 'data-v7-workflow="reading-draft"'));
  assert.ok(!text.includes('⁠'), lang + ': translated');
  if (lang === 'en') assert.match(text, /Review this paper’s reading draft.*no saved Codex reading draft yet/);
 }
});

test('evidence forms render on the candidate card before a delivery; claim-save posts the reviewed span to stage1/claim', async () => {
 const h = await paperPage();
 await h.open(0);
 await h.press({'data-v7-workflow': 'reading-draft', 'data-v7-index': '3'});
 const html = card(h);
 assert.match(html, /data-ws-draft-evidence/);
 for (const i of [0, 1]) {
  for (const name of ['text', 'relation', 'level', 'section']) assert.equal(h.dom.all(`[data-v7-claim-${name}="${i}"]`).length, 1, `one data-v7-claim-${name}="${i}"`);
  assert.match(buttonOf(html, `data-v7-workflow="claim-save" data-v7-index="${i}"`), /请先选关系/);
 }
 assert.match(strip(html), /审阅证据片段 1 quote 0 来源编号：src-a/);
 assert.match(strip(html), /审阅证据片段 2 quote 1 来源编号：src-b/);
 const relation = h.dom.querySelector('[data-v7-claim-relation="1"]'), level = h.dom.querySelector('[data-v7-claim-level="1"]');
 assert.deepEqual(relation.options, ['pending', 'supports', 'partial', 'contradicts', 'unclear', 'unverifiable', 'context'], 'V1 relation list');
 assert.equal(relation.value, 'pending');
 assert.deepEqual(level.options, ['abstract', 'full-text']);
 assert.deepEqual(level.preselected, [], 'no evidence level is marked selected (as the old form)');
 assert.ok(h.dom.querySelector('[data-v7-claim-section="1"]') && h.dom.all('[data-ws-claim-confirm]').length === 2, 'a confirm box per span');
 // the researcher fills span 2 and saves it
 h.dom.querySelector('[data-v7-claim-text="1"]').value = 'Claim B';
 relation.value = 'partial'; level.value = 'full-text';
 h.dom.querySelector('[data-v7-claim-section="1"]').value = 'Results';
 await h.press({'data-v7-workflow': 'claim-save', 'data-v7-index': '1'});
 assert.equal(h.posts.length, 1);
 const {url, body} = h.posts[0];
 assert.equal(url, '/api/projects/p/stage1/claim');
 const view = h.rt.readingView ?? draftView(OUT_W1, DRAFT_W1, 'w1', h.server.ledger);
 assert.equal(body.output_ref, OUT_W1);
 assert.equal(body.draft_sha256, DRAFT_W1);
 assert.equal(body.evidence_index, 1);
 assert.equal(body.offer_ref, view.offers[1].offer_ref);
 assert.equal(body.offer_sha256, view.offers[1].offer_sha256);
 assert.equal(body.ledger_state_sha256, sha('a'));
 assert.deepEqual(body.review, {claim_text: 'Claim B', section: 'Results', relation: 'partial', evidence_level: 'full-text'});
 // the new copy is in all three languages (a missing entry falls back to Simplified with an invisible marker, V1_MARK)
 for (const lang of ['en', 'tw']) {
  h.app.lang = lang;
  const evidence = h.paint().slice(h.html.indexOf('data-ws-draft-evidence'));
  assert.ok(evidence.length > 100 && !evidence.includes('⁠'), lang + ': evidence forms translated');
  if (lang === 'en') assert.match(strip(evidence), /Evidence passage review .*Review evidence passage 1 quote 0 Source ID: src-a/);
 }
 h.app.lang = 'zh';
});

test('reading-save from the card still posts the reviewed notes of the draft to stage1/reading-review', async () => {
 const h = await paperPage();
 await h.open(0);
 await h.press({'data-v7-workflow': 'reading-draft', 'data-v7-index': '3'});
 h.dom.querySelector('[data-v7-reading-confirm]').checked = true;
 h.dom.querySelector('[data-v7-note="findings.main_findings"]').value = 'Main finding, checked';
 await h.press({'data-v7-workflow': 'reading-save'});
 assert.equal(h.posts.length, 1);
 const {url, body} = h.posts[0];
 assert.equal(url, '/api/projects/p/stage1/reading-review');
 assert.equal(body.output_ref, OUT_W1);
 assert.equal(body.draft_sha256, DRAFT_W1);
 assert.equal(body.offer_ref, 'reading-' + 'd'.repeat(32));
 assert.deepEqual(Object.keys(body.review.classification), CLASSIFICATION);
 assert.deepEqual(Object.keys(body.review.findings).sort(), [...FINDINGS].sort());
 assert.equal(body.review.findings.main_findings, 'Main finding, checked');
 assert.equal(body.review.classification.domain, 'c-domain');
 assert.deepEqual(body.review.roles, []);
 // a saved-source review of the same paper: notes only, no evidence forms (its spans are not offered by this view)
 await h.press({'data-v7-workflow': 'source-review'});
 assert.equal(h.rt.readingView.source_mode, 'saved-source-review');
 assert.match(card(h), /data-v7-reading-review/);
 assert.doesNotMatch(card(h), /data-v7-claim-text|data-ws-draft-evidence/);
});

test('a reading view of another paper is not shown; the same paper clicked again keeps its view', async () => {
 const h = await paperPage();
 await h.open(1);
 await h.press({'data-v7-workflow': 'reading-draft', 'data-v7-index': '2'});
 assert.equal(h.rt.readingView.work_id, 'w2');
 assert.match(card(h), /data-v7-claim-text="0"/);
 // the view stays w2's while the record of w1 is shown (e.g. rt.paperDetail switched underneath)
 const keep = h.rt.readingView;
 await h.open(0);
 h.rt.readingView = keep;
 h.paint();
 assert.doesNotMatch(card(h), /data-v7-reading-review|data-v7-claim-text|data-v7-note=/, 'w2\'s draft is not offered under w1');
 assert.match(strip(card(h)), /还没有阅读。/);
 assert.match(card(h), /ws-tag ws-idle">还没有阅读</);
 // a saved-source view of w2 under w1: not shown either
 h.rt.readingView = sourceView('w2', h.server.ledger);
 h.paint();
 assert.doesNotMatch(card(h), /data-v7-reading-review/);
 // clicking w1 again keeps w1's own view; clicking w2 drops it
 h.rt.readingView = draftView(OUT_W1, DRAFT_W1, 'w1', h.server.ledger);
 await h.open(0);
 assert.equal(h.rt.readingView?.work_id, 'w1', 'same paper: the draft view is kept');
 assert.match(card(h), /data-v7-claim-text="0"/);
 await h.open(1);
 assert.equal(h.rt.readingView, null, 'another paper: the view is dropped');
});

test('after a delivery a span matching a delivered evidence item is reviewed beside it, the others stay on the card; no field name twice', async () => {
 const h = await paperPage({delivered: true});
 // this paper's delivered evidence: one item quotes span 1 (quote 0); span 2 (quote 1) matches nothing delivered
 h.app.wikiS1 = {check: 'all', sources: [{paper: {work_id: 'w1'}, claims: [{quote: 'quote 0', source_id: 'src-a', text: 'T'}]}]};
 h.context.wikiS1VisibleSources = state => state.sources;
 await h.open(0);
 await h.press({'data-v7-workflow': 'reading-draft', 'data-v7-index': '3'});
 const cardHtml = h.run(`wsPaperProcess('w1')`);
 assert.match(cardHtml, /data-ws-draft-evidence-delivered/);
 assert.match(strip(cardHtml), /已经有交付：引文和某条交付证据相同的片段，在「证据」页那条证据旁边审阅；其余片段在这里审阅。/);
 assert.doesNotMatch(cardHtml, /data-v7-claim-text="0"/, 'span 1 is reviewed beside its delivered item');
 assert.match(cardHtml, /data-v7-claim-text="1"/, 'span 2 matches no delivered item, so its form stays on the card');
 assert.match(cardHtml, /data-v7-reading-review/, 'the notes form stays on the card');
 // the evidence page with that item, and the card, put together: each field name once
 const page = h.run(`wsEvidenceReview({quote: 'quote 0', source_id: 'src-a', text: 'T', evidence_level: 'abstract'}, 'w1')`) + cardHtml;
 const dom = mount(page);
 for (const i of [0, 1]) for (const name of ['text', 'relation', 'level', 'section']) assert.equal(dom.all(`[data-v7-claim-${name}="${i}"]`).length, 1, `data-v7-claim-${name}="${i}" once`);
 assert.equal(dom.all('[data-v7-workflow="claim-save"]').length, 2, 'every span has one entry');
 // every span matched: the card has the note only
 h.app.wikiS1.sources[0].claims.push({quote: 'quote 1', source_id: 'src-b'});
 const all = h.run(`wsPaperProcess('w1')`);
 assert.match(all, /data-ws-draft-evidence-delivered/);
 assert.doesNotMatch(all, /data-v7-claim-text/);
 // before a delivery the card alone has exactly one copy too (checked on the whole candidate panel)
 const before = await paperPage();
 await before.open(0);
 await before.press({'data-v7-workflow': 'reading-draft', 'data-v7-index': '3'});
 for (const i of [0, 1]) for (const name of ['text', 'relation', 'level', 'section']) assert.equal(before.dom.all(`[data-v7-claim-${name}="${i}"]`).length, 1);
 assert.equal(before.dom.all('[data-v7-reading-review]').length, 1);
 assert.doesNotMatch(before.html, /data-ws-draft-evidence-delivered/);
});

test('two delivered evidence items with the same quote: one form, the second says where it is (P3-1)', async () => {
 const h = await paperPage({delivered: true});
 await h.open(0);
 await h.press({'data-v7-workflow': 'reading-draft', 'data-v7-index': '3'});
 const claims = [{quote: 'quote 0', source_id: 'src-a', text: 'T'}, {quote: 'quote 0', source_id: 'src-a', text: 'T again'}];
 h.context.wikiS1VisibleSources = () => [{paper: {work_id: 'w1'}, claims}];
 h.context.wsTestPrevEvidence = claims.map((c, i) => `<article>item ${i}`).join('</article>') + '</article>';
 const html = h.run(`wikiS1Evidence(null, {selected: 'w1', check: 'all'})`);
 const dom = mount(html);
 for (const name of ['text', 'relation', 'level', 'section']) assert.equal(dom.all(`[data-v7-claim-${name}="0"]`).length, 1, `data-v7-claim-${name}="0" once`);
 assert.match(html, /data-ws-evrev-dup/);
 assert.match(strip(html), /这段引文和上面一条证据相同，审阅表单在上面那一条下。/);
 // a draft of another paper gives no forms beside this paper's evidence
 h.rt.readingView = draftView(OUT_W2, DRAFT_W2, 'w2', h.server.ledger);
 assert.doesNotMatch(h.run(`wikiS1Evidence(null, {selected: 'w1', check: 'all'})`), /data-v7-claim-text/);
});

test('delivered evidence without a loaded draft points to the draft button, not to the saved-source notes (which have no spans)', async () => {
 const h = await paperPage({delivered: true});
 await h.open(0);
 const hint = strip(h.run(`wsEvidenceReview({quote: 'quote 0', source_id: 'src-a', text: 'T', evidence_level: 'abstract'}, 'w1')`));
 assert.match(hint, /点「审阅这篇的阅读草稿」/);
 assert.doesNotMatch(hint, /审阅已保存来源笔记/);
});

test('stage1/reading-review and stage1/claim are heavy writes; both go out through the write-in-flight hold', async () => {
 const h = await paperPage();
 const busy = tail => strip(h.run(`wsActText(${JSON.stringify({state: 'busy', slow: true, t0: h.clock.now - 15000, tail})})`));
 for (const tail of ['stage1/reading-review', 'stage1/claim']) assert.match(busy(tail), /这类写入要做完整校验.*已等待 15 秒/, tail);
 assert.match(busy('stage1/screen'), /服务较忙/);
 // both POSTs pass liveRequest with a body, which takes a write-in-flight record while they are out
 await h.open(0);
 await h.press({'data-v7-workflow': 'reading-draft', 'data-v7-index': '3'});
 let held = null;
 h.server.override = ((prev) => (url, init) => { if (init.method === 'POST') held = h.run("typeof realWriteHoldActive === 'function' && realWriteHoldActive()"); return prev(url, init); })(h.server.override);
 h.dom.querySelector('[data-v7-reading-confirm]').checked = true;
 await h.press({'data-v7-workflow': 'reading-save'});
 assert.equal(h.posts.at(-1).url, '/api/projects/p/stage1/reading-review');
 assert.equal(held, true, 'a write record is held while stage1/reading-review is out');
 held = null;
 Object.assign(h.dom.querySelector('[data-v7-claim-text="0"]'), {value: 'Claim A'});
 h.dom.querySelector('[data-v7-claim-relation="0"]').value = 'supports';
 h.dom.querySelector('[data-v7-claim-section="0"]').value = 'Intro';
 await h.press({'data-v7-workflow': 'claim-save', 'data-v7-index': '0'});
 assert.equal(h.posts.at(-1).url, '/api/projects/p/stage1/claim');
 assert.equal(held, true, 'and while stage1/claim is out');
 assert.equal(h.run("typeof realWriteHoldActive === 'function' && realWriteHoldActive()"), false, 'released afterwards');
});

// ---------------------------------------------------------------- review follow-ups
test('P2-1: a draft of an older input version or brief is not offered: the button is disabled and says why', async () => {
 const old = await paperPage({jobs: [job('read-paper', 'w1', OUT_W1_OLD, DRAFT_W1_OLD, undefined, {input_version: 0}), job('read-paper', 'w1', OUT_W1, DRAFT_W1, undefined, {brief_sha256: sha('9')})]});
 await old.open(0);
 const btn = buttonOf(card(old), 'data-v7-workflow="reading-draft"');
 assert.match(btn, /disabled/);
 assert.doesNotMatch(btn, /data-v7-index/);
 assert.match(strip(btn), /这篇的阅读草稿是按旧的输入版本或研究简述做的，不能在现在的版本上审阅/);
 // a job of another project is not this project's draft either
 const other = await paperPage({jobs: [job('read-paper', 'w1', OUT_W1, DRAFT_W1, undefined, {project_ref: 'q'})]});
 await other.open(0);
 assert.match(buttonOf(card(other), 'data-v7-workflow="reading-draft"'), /disabled/);
 // the current one is still found when an older version comes later in the list
 const mixed = await paperPage({jobs: [job('read-paper', 'w1', OUT_W1, DRAFT_W1), job('read-paper', 'w1', OUT_W1_OLD, DRAFT_W1_OLD, undefined, {input_version: 0})]});
 await mixed.open(0);
 assert.match(buttonOf(card(mixed), 'data-v7-workflow="reading-draft"'), /data-v7-index="0"/);
});

test('P2-1: the reading-draft handler checks the job (version, paper from the card) and the view that comes back', async () => {
 const h = await paperPage({jobs: [job('read-paper', 'w1', OUT_W1_OLD, DRAFT_W1_OLD, undefined, {input_version: 0}), job('read-paper', 'w2', OUT_W2, DRAFT_W2), job('read-paper', 'w1', OUT_W1, DRAFT_W1)]});
 await h.open(0);
 // an old-version job: nothing is read, the page says why
 await h.press({'data-v7-workflow': 'reading-draft', 'data-v7-index': '0'});
 assert.deepEqual(h.reads, []);
 assert.equal(h.rt.readingView, null);
 assert.equal(h.rt.error, 'reading-draft-binding-differs');
 // from the card of w1, the job of w2 is refused; the old task-list path (no paper given) still reads it
 h.rt.error = '';
 await h.press({'data-v7-workflow': 'reading-draft', 'data-v7-index': '1', 'data-v7-work': 'w1'});
 assert.deepEqual(h.reads, []);
 assert.equal(h.rt.error, 'reading-draft-binding-differs');
 await h.press({'data-v7-workflow': 'reading-draft', 'data-v7-index': '1'});
 assert.deepEqual(h.reads, ['/api/projects/p/stage1/reading/' + OUT_W2]);
 assert.equal(h.rt.readingView.work_id, 'w2');
 // the service answers with another draft than the job's: the view is dropped and the error shown
 h.draftShaServed = sha('0');
 h.rt.error = '';
 await h.press({'data-v7-workflow': 'reading-draft', 'data-v7-index': '2', 'data-v7-work': 'w1'});
 assert.equal(h.reads.at(-1), '/api/projects/p/stage1/reading/' + OUT_W1);
 assert.equal(h.rt.readingView, null);
 assert.equal(h.rt.error, 'reading-draft-binding-differs');
 assert.doesNotMatch(card(h), /data-v7-reading-review/);
 // and the card button carries its paper
 assert.match(buttonOf(card(h), 'data-v7-workflow="reading-draft"'), /data-v7-work="w1"/);
});

// one span saved: the ledger moves, the refresh drops the view and reads the paper again, then the draft is read again by itself
async function savedSpan(options = {}) {
 const h = await paperPage(options);
 h.ledgerMoves = true;
 await h.open(0);
 await h.press({'data-v7-workflow': 'reading-draft', 'data-v7-index': '3', 'data-v7-work': 'w1'});
 h.reads.length = 0;
 h.dom.querySelector('[data-v7-claim-text="0"]').value = 'Claim A';
 h.dom.querySelector('[data-v7-claim-relation="0"]').value = 'supports';
 h.dom.querySelector('[data-v7-claim-section="0"]').value = 'Intro';
 const ledger = h.server.ledger;
 if (options.refuse) h.readingRefused = options.refuse;
 await h.press({'data-v7-workflow': 'claim-save', 'data-v7-index': '0'});
 await h.settle(); h.paint();
 assert.notEqual(h.server.ledger, ledger, 'the fake service moved the ledger');
 assert.equal(h.rt.overview.stage1.ledger.state_sha256, h.server.ledger, 'and the page read the new state');
 return h;
}

test('P2-2: after a span is saved the draft comes back by itself; the saved span shows 「已保存」 with its button disabled', async () => {
 const h = await savedSpan();
 assert.deepEqual(h.reads, ['/api/projects/p/stage1/reading/' + OUT_W1], 'the same draft read once more, automatically');
 assert.equal(h.rt.readingView?.ledger_state_sha256, h.server.ledger);
 const html = card(h);
 assert.doesNotMatch(html, /data-v7-claim-text="0"/, 'the saved span has no fields');
 assert.match(html, /data-ws-span-saved/);
 const saved = buttonOf(html, 'data-v7-workflow="claim-save" data-v7-index="0"');
 assert.match(saved, /disabled/);
 assert.match(strip(saved), /这条已经保存过；同一条不能再保存/);
 assert.match(strip(html.slice(html.indexOf('data-ws-span-saved') - 30, html.indexOf('data-ws-span-saved') + 400)), /已保存/);
 assert.match(html, /data-v7-claim-text="1"/, 'the other span is still open');
 assert.match(strip(html), /其他片段里没保存的文字会清空，请一条一条保存/);
 assert.doesNotMatch(html, /data-ws-draft-after-save/, 'the draft is back, so no fallback line');
 // the next refresh does not read it again (once)
 h.reads.length = 0;
 await h.run('liveRefresh')('p'); await h.settle();
 assert.deepEqual(h.reads, []);
 // a saved reading note also brings the draft back
 const n = await paperPage();
 n.ledgerMoves = true;
 await n.open(0);
 await n.press({'data-v7-workflow': 'reading-draft', 'data-v7-index': '3', 'data-v7-work': 'w1'});
 n.reads.length = 0;
 n.dom.querySelector('[data-v7-reading-confirm]').checked = true;
 await n.press({'data-v7-workflow': 'reading-save'});
 await n.settle(); n.paint();
 assert.deepEqual(n.reads, ['/api/projects/p/stage1/reading/' + OUT_W1]);
 assert.ok(n.rt.readingView);
});

test('a span the draft links to an existing claim (existing_claim_id) says so and keeps its form: the backend accepts a human review of it', async () => {
 const h = await paperPage({existing: true});
 await h.open(0);
 await h.press({'data-v7-workflow': 'reading-draft', 'data-v7-index': '3'});
 const html = card(h);
 assert.match(html, /data-ws-span-existing/);
 assert.match(strip(html), /草稿把这段原文关联到记录里已有的一条主张（可能是代理写的，不一定有人审过）/);
 for (const name of ['text', 'relation', 'level', 'section']) assert.match(html, new RegExp(`data-v7-claim-${name}="1"`), `span 1 keeps ${name}`);
 const btn = buttonOf(html, 'data-v7-workflow="claim-save" data-v7-index="1"');
 assert.match(btn, /data-ws-needs-claim/, 'the save button is gated like any other span, not blocked');
 assert.doesNotMatch(html, /已有证据主张/);
 assert.match(html, /data-v7-claim-text="0"/);
});

test('P2-2: when the draft cannot be read again the card says the save went through and how to continue', async () => {
 const h = await savedSpan({refuse: 'stage1-claim-reading-draft-unavailable'});
 assert.equal(h.reads.length, 1, 'tried once');
 assert.equal(h.rt.readingView, null);
 const html = card(h);
 assert.match(html, /data-ws-draft-after-save/);
 assert.match(strip(html), /刚才的保存已经完成。.*请点「审阅这篇的阅读草稿」继续/);
 assert.match(html, /stage1-claim-reading-draft-unavailable/, 'the raw code in the technical details');
 for (const lang of ['en', 'tw']) {
  h.app.lang = lang;
  const line = h.paint().slice(h.html.indexOf('data-ws-draft-after-save'), h.html.indexOf('</p>', h.html.indexOf('data-ws-draft-after-save')));
  assert.ok(!line.includes('⁠'), lang + ': translated');
 }
 h.app.lang = 'zh';
 // pressing the button reads it (the service can read it again now) and the saved span is marked
 h.readingRefused = null; h.paint();
 await h.press({'data-v7-workflow': 'reading-draft', 'data-v7-index': '3', 'data-v7-work': 'w1'});
 assert.match(card(h), /data-ws-span-saved/);
 assert.doesNotMatch(card(h), /data-ws-draft-after-save/);
});

test('P2-2: the automatic re-read waits while a write record is out (#618), and goes out once it is gone', async () => {
 const h = await savedSpan({refuse: 'x'});
 // set up the state the refresh leaves: save done, view dropped, not tried yet
 h.readingRefused = null; h.reads.length = 0;
 h.run('realDraftKeep.tried = false; realDraftKeep.failed = null; rt.readingView = null;');
 const key = h.run("realWriteHoldStart('p', 'stage1/coverage')");
 await h.run('realDraftReread')('p', 'w1'); await h.settle(); h.paint();
 assert.deepEqual(h.reads, [], 'no read while a write is out');
 assert.match(card(h), /data-ws-draft-after-save/, 'the card says the save went through meanwhile');
 h.run('realWriteHoldEnd')(key);
 await h.run('realDraftReread')('p', 'w1'); await h.settle(); h.paint();
 assert.deepEqual(h.reads, ['/api/projects/p/stage1/reading/' + OUT_W1]);
 assert.match(card(h), /data-ws-span-saved/);
});

test('P2-3: more than 32 jobs: 「读取更多 Codex 任务」 reads the next page, the draft is found there, and the pages survive a refresh', async () => {
 const filler = Array.from({length: 33}, () => job('plan-search', null, sha('0'), null));
 const h = await paperPage({jobs: [...filler.slice(0, 32), job('read-paper', 'w2', OUT_W2, DRAFT_W2), ...filler.slice(32), job('read-paper', 'w1', OUT_W1, DRAFT_W1)]});
 assert.equal(h.rt.modelHistory.actions.length, 32, 'a refresh reads the first page');
 await h.open(0);
 let html = card(h);
 assert.match(strip(buttonOf(html, 'data-v7-workflow="reading-draft"')), /前 32 条 Codex 任务里没有这篇的阅读草稿；后面的任务可以点「读取更多 Codex 任务」接着读/);
 assert.match(buttonOf(html, 'data-v7-workflow="history-more"'), /data-v7-index="32"/);
 assert.match(strip(buttonOf(html, 'data-v7-workflow="history-more"')), /读取更多 Codex 任务/);
 await h.press({'data-v7-workflow': 'history-more', 'data-v7-index': '32'});
 assert.deepEqual(h.reads, ['/api/projects/p/models/actions/32']);
 assert.equal(h.rt.modelHistory.actions.length, 35);
 html = card(h);
 let btn = buttonOf(html, 'data-v7-workflow="reading-draft"');
 assert.match(btn, /data-v7-index="34"/);
 assert.doesNotMatch(btn, /disabled/);
 assert.doesNotMatch(html, /data-ws-draft-maybe-newer/, 'everything is read');
 assert.doesNotMatch(html, /读取更多 Codex 任务/);
 assert.match(strip(buttonOf(html, 'data-v7-workflow="history-more"')), /重新读取后面的 Codex 任务/);
 // a refresh reads the first page again; the later page is kept after it, without duplicates
 await h.run('liveRefresh')('p'); await h.settle(); h.paint();
 assert.equal(h.rt.modelHistory.actions.length, 35);
 assert.equal(new Set(h.rt.modelHistory.actions.map(a => a.key)).size, 35);
 assert.match(buttonOf(card(h), 'data-v7-workflow="reading-draft"'), /data-v7-index="34"/);
 // a new job lands after the pages read: the next page is offered from where they end, and the found draft may not be the latest
 h.jobs.push(job('read-paper', 'w1', OUT_W1_OLD, DRAFT_W1_OLD));
 await h.run('liveRefresh')('p'); await h.settle(); h.paint();
 html = card(h);
 assert.match(buttonOf(html, 'data-v7-workflow="history-more"'), /data-v7-index="35"/);
 assert.match(strip(html), /可能还有更新的阅读草稿，在后面的任务记录里/);
 await h.press({'data-v7-workflow': 'history-more', 'data-v7-index': '35'});
 assert.equal(h.rt.modelHistory.actions.length, 36);
 assert.match(buttonOf(card(h), 'data-v7-workflow="reading-draft"'), /data-v7-index="35"/, 'the newest draft of w1 is now used');
 // reading the later pages again replaces them (a job read while it ran is read again with its new status)
 h.reads.length = 0;
 await h.press({'data-v7-workflow': 'history-more', 'data-v7-index': '32'});
 assert.deepEqual(h.reads, ['/api/projects/p/models/actions/32']);
 assert.equal(h.rt.modelHistory.actions.length, 36);
 for (const lang of ['en', 'tw']) {
  h.app.lang = lang;
  assert.ok(!strip(buttonOf(h.paint() && card(h), 'data-v7-workflow="history-more"')).includes('⁠'), lang);
 }
});

// ---------------------------------------------------------------- second review follow-ups
test('R2-1: a re-read skipped while a write record is out is made by the next refresh, once', async () => {
 const h = await paperPage();
 h.ledgerMoves = true;
 await h.open(0);
 await h.press({'data-v7-workflow': 'reading-draft', 'data-v7-index': '3', 'data-v7-work': 'w1'});
 h.reads.length = 0;
 h.dom.querySelector('[data-v7-claim-text="0"]').value = 'Claim A';
 h.dom.querySelector('[data-v7-claim-relation="0"]').value = 'supports';
 h.dom.querySelector('[data-v7-claim-section="0"]').value = 'Intro';
 // another tab starts a write while this one's claim is answered: its record is still out during the refresh after the save
 let key = null;
 h.server.override = (prev => (url, init) => { const r = prev(url, init); if (init.method === 'POST') key = h.run("realWriteHoldStart('p', 'stage1/coverage')"); return r; })(h.server.override);
 await h.press({'data-v7-workflow': 'claim-save', 'data-v7-index': '0'});
 await h.settle(); h.paint();
 assert.deepEqual(h.reads, [], 'no draft read while the write record is out');
 assert.match(card(h), /data-ws-draft-after-save/, 'meanwhile the card says the save went through');
 h.run('realWriteHoldEnd')(key);
 await h.run('liveRefresh')('p'); await h.settle(); h.paint();
 assert.deepEqual(h.reads, ['/api/projects/p/stage1/reading/' + OUT_W1], 'the next refresh reads the draft');
 assert.match(card(h), /data-ws-span-saved/);
 await h.run('liveRefresh')('p'); await h.settle();
 assert.equal(h.reads.length, 1, 'and only once');
});

test('R2-2: one job and many authorizations: no 「读取更多」 (next_offset counts authorizations too)', async () => {
 const h = await paperPage({jobs: [job('read-paper', 'w2', OUT_W2, DRAFT_W2)]});
 h.authorizations = 40;
 await h.run('liveRefresh')('p'); await h.settle();
 assert.equal(h.rt.modelHistory.next_offset, 32, 'the fake service answers like the backend: next_offset from max(jobs, authorizations)');
 await h.open(0);
 const html = card(h);
 assert.doesNotMatch(html, /history-more/);
 assert.match(strip(buttonOf(html, 'data-v7-workflow="reading-draft"')), /这篇还没有保存的 Codex 阅读草稿/);
 assert.doesNotMatch(html, /前 1 条/);
 // a reply without job_count falls back to next_offset
 delete h.rt.modelHistory.job_count; h.paint();
 assert.match(card(h), /data-v7-workflow="history-more" data-v7-index="32"/);
});

test('R2-3: a span saved in this page session shows as saved beside the delivered evidence too', async () => {
 const h = await savedSpan();
 h.context.wikiS1Index = () => ({papers: []});
 const html = h.run(`wsEvidenceReview({quote: 'quote 0', source_id: 'src-a', text: 'T'}, 'w1')`);
 assert.match(html, /data-ws-span-saved/);
 assert.doesNotMatch(html, /data-v7-claim-text/);
 const btn = buttonOf(html, 'data-v7-workflow="claim-save" data-v7-index="0"');
 assert.match(btn, /disabled/);
 assert.match(strip(btn), /这条已经保存过；同一条不能再保存/);
 assert.match(h.run(`wsEvidenceReview({quote: 'quote 1', source_id: 'src-b', text: 'U'}, 'w1')`), /data-v7-claim-text="1"/, 'an unsaved span keeps its form');
});

test('R2-4: a span whose delivered item the evidence filter hides keeps its form on the card; never a field twice', async () => {
 const h = await paperPage({delivered: true});
 const claim0 = {quote: 'quote 0', source_id: 'src-a', text: 'T', check: 'unchecked'};
 const state = {check: 'all', selected: 'w1', sources: [{paper: {work_id: 'w1'}, claims: [claim0]}]};
 h.app.wikiS1 = state;
 h.context.wikiS1VisibleSources = s => s.sources;
 h.context.wikiS1Check = claim => claim.check;
 h.context.wsTestPrevEvidence = '<article>item 0</article>';
 await h.open(0);
 await h.press({'data-v7-workflow': 'reading-draft', 'data-v7-index': '3'});
 const page = () => {
  const evidence = h.run(`wikiS1Evidence(null, apps[0].wikiS1)`), cardHtml = h.run(`wsPaperProcess('w1')`);
  return {evidence, cardHtml, dom: mount(evidence + cardHtml)};
 };
 let p = page();
 assert.match(p.evidence, /data-v7-claim-text="0"/, 'filter all: span 1 beside its item');
 assert.doesNotMatch(p.cardHtml, /data-v7-claim-text="0"/);
 // the filter now hides the item (it is unchecked, the filter shows only supported ones)
 state.check = 'supports';
 h.context.wsTestPrevEvidence = '';
 p = page();
 assert.doesNotMatch(p.evidence, /data-v7-claim-text="0"/);
 assert.match(p.cardHtml, /data-v7-claim-text="0"/, 'the span keeps its form on the card');
 for (const i of [0, 1]) for (const name of ['text', 'relation', 'level', 'section']) assert.equal(p.dom.all(`[data-v7-claim-${name}="${i}"]`).length, 1, `data-v7-claim-${name}="${i}" once`);
});

test('R2-5: 「刚才的保存已经完成」 goes away once the draft is back, and when another paper is chosen', async () => {
 const ok = await savedSpan();
 ok.rt.readingView = null; ok.paint(); // the view goes away later for some other reason
 assert.doesNotMatch(card(ok), /data-ws-draft-after-save/, 'the draft came back after the save: no stale line');
 assert.match(ok.run(`realDraftSaved({output_ref: '${OUT_W1}'})`).has(0) ? 'saved' : '', /saved/, 'the saved mark stays');
 const h = await savedSpan({refuse: 'stage1-claim-reading-draft-unavailable'});
 assert.match(card(h), /data-ws-draft-after-save/);
 await h.open(1);
 await h.open(0);
 assert.doesNotMatch(card(h), /data-ws-draft-after-save/, 'another paper was chosen: the line is not brought back later');
});

// ---------------------------------------------------------------- replies seen in a real run (shapes only)
const saveNotes = async h => { h.dom.querySelector('[data-v7-reading-confirm]').checked = true; await h.press({'data-v7-workflow': 'reading-save'}); await h.settle(); h.paint(); };
test('R3: the 200 reply shapes count as saved (top-level status), for a span and for notes', async () => {
 const h = await paperPage();
 await h.open(0);
 await h.press({'data-v7-workflow': 'reading-draft', 'data-v7-index': '3'});
 h.dom.querySelector('[data-v7-claim-text="1"]').value = 'Claim B';
 h.dom.querySelector('[data-v7-claim-relation="1"]').value = 'supports';
 h.dom.querySelector('[data-v7-claim-section="1"]').value = 'Results';
 await h.press({'data-v7-workflow': 'claim-save', 'data-v7-index': '1'});
 assert.equal(h.run('realLastPost').value.kind, 'stage1-claim');
 assert.match(card(h), /data-ws-span-saved/);
 await saveNotes(h);
 assert.equal(h.run('realLastPost').value.kind, 'stage1-reading-registry');
 assert.equal(h.run('realNotesSavedFor(rt.readingView)'), 'saved');
});

test('R3: after a 200 reading-review the notes form says 「阅读笔记已保存」 and its save stays disabled for that draft', async () => {
 const h = await paperPage();
 await h.open(0);
 await h.press({'data-v7-workflow': 'reading-draft', 'data-v7-index': '3'});
 await saveNotes(h);
 let html = card(h);
 assert.match(html, /data-ws-notes-saved="saved"/);
 assert.match(strip(html), /已保存 阅读笔记已保存/);
 let btn = buttonOf(html, 'data-v7-workflow="reading-save"');
 assert.match(btn, /disabled/);
 assert.match(btn, /data-ws-blocked/, 'ticking the confirm box does not enable it again');
 assert.match(strip(btn), /阅读笔记已保存/);
 // reading the same draft again keeps it marked; another paper's draft is not marked
 await h.press({'data-v7-workflow': 'reading-draft', 'data-v7-index': '3'});
 assert.match(card(h), /data-ws-notes-saved="saved"/);
 await h.open(1);
 await h.press({'data-v7-workflow': 'reading-draft', 'data-v7-index': '2'});
 assert.doesNotMatch(card(h), /data-ws-notes-saved/);
 assert.doesNotMatch(buttonOf(card(h), 'data-v7-workflow="reading-save"'), /data-ws-blocked/);
});

test('R3: 409 saved-reading-entry-already-registered is an outcome, not an error: plain words, the form marked, no error line', async () => {
 const h = await paperPage();
 h.registeredNotes = new Set([OUT_W1]); // registered before this page session (e.g. the Host page)
 await h.open(0);
 await h.press({'data-v7-workflow': 'reading-draft', 'data-v7-index': '3'});
 await saveNotes(h);
 assert.equal(h.posts.at(-1).url, '/api/projects/p/stage1/reading-review');
 assert.equal(h.rt.error, '', 'no page error line');
 const html = card(h), act = html.match(/<small class="ws-act[^>]*>[\s\S]*?<\/small>/)?.[0] || '';
 assert.match(act, /data-ws-act="done"/);
 assert.match(act, /role="status"/);
 assert.doesNotMatch(act, /ws-err|ws-tag ws-err|结果未知|服务拒绝/);
 assert.match(strip(act), /已保存过 这篇的阅读笔记已经登记过了，不用再保存。/);
 assert.match(act, /saved-reading-entry-already-registered/, 'the code stays in the technical details');
 assert.match(html, /data-ws-notes-saved="already"/);
 assert.match(buttonOf(html, 'data-v7-workflow="reading-save"'), /disabled/);
 // a saved-source review of the paper is keyed by its work_ref
 const s = await paperPage();
 s.registeredNotes = new Set(['w1']);
 await s.open(0);
 await s.press({'data-v7-workflow': 'source-review'});
 await saveNotes(s);
 assert.equal(s.posts.at(-1).body.work_ref, 'w1');
 assert.match(card(s), /data-ws-notes-saved="already"/);
 // the saved-source review of another paper is not marked by it
 await s.open(1);
 await s.press({'data-v7-workflow': 'source-review'});
 assert.equal(s.rt.readingView.work_ref, 'w2');
 assert.doesNotMatch(card(s), /data-ws-notes-saved/);
 for (const lang of ['en', 'tw']) {
  h.app.lang = lang;
  const text = strip(h.paint() && card(h).match(/<small class="ws-act[^>]*>[\s\S]*?<\/small>/)[0]);
  assert.ok(!text.includes('\u2060'), lang);
  if (lang === 'en') assert.match(text, /Already saved This paper’s reading notes are already registered/);
 }
});

test('R3: 409 stage1-claim-evidence-already-reviewed: 「这条证据已经审阅过了」, not an error, and the span is marked saved', async () => {
 const h = await paperPage();
 h.reviewedSpans = new Set([0]);
 await h.open(0);
 await h.press({'data-v7-workflow': 'reading-draft', 'data-v7-index': '3'});
 h.dom.querySelector('[data-v7-claim-text="0"]').value = 'Claim A';
 h.dom.querySelector('[data-v7-claim-relation="0"]').value = 'supports';
 h.dom.querySelector('[data-v7-claim-section="0"]').value = 'Intro';
 await h.press({'data-v7-workflow': 'claim-save', 'data-v7-index': '0'});
 assert.equal(h.rt.error, '');
 const html = card(h);
 assert.match(html, /data-ws-span-saved/);
 assert.doesNotMatch(html, /data-v7-claim-text="0"/);
 const act = html.match(/<small class="ws-act[^>]*>[\s\S]*?<\/small>/)?.[0] || '';
 assert.match(act, /data-ws-act="done"/);
 assert.match(strip(act), /这条证据已经审阅过了/);
 assert.equal(h.rt.readingView?.output_ref, OUT_W1, 'nothing changed, so the draft stays as it is');
 // another refusal is still an error
 h.rt.act = {...h.rt.act, code: 'stage1-claim-offer-differs'};
 assert.match(h.run('wsActText(rt.act)'), /ws-err/);
});
