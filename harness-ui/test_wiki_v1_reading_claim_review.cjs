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
// GET models/actions: project_model.py history -> _public_job rows, oldest first
const job = (operation, work_ref, output_ref, draftSha, status = 'content-review-pending') => ({kind: 'model-operation', project_ref: 'p', operation, status,
 work_ref, output_ref, output_sha256: sha('8'), output_preview: 'preview', ...(draftSha ? {reading_draft: {sha256: draftSha, bytes: 100, snapshot_sha256: sha('4'), work_id: work_ref, version_id: 'v-' + work_ref, evidence_count: 2}} : {})});

// One tab with the page's own code: the request part (harness), the per-paper part of the ops page and the fake service.
async function paperPage({delivered = false, history} = {}) {
 const h = build();
 const c = h.context;
 Object.assign(c, {wikiS1Relations: {}, wikiS1Checks: {}, wikiS1Check: () => 'unchecked', wikiS1VisibleSources: () => [], wikiS1Evidence: () => '',
  wikiS1Selected: () => '', wsOpsActive: () => true, wikiS1Index: () => (delivered ? {papers: []} : null)});
 const ops = read('wiki-stage1-ops.js');
 h.run(slice(ops, 'function wsPlain(', '// ---------- hooks into'));
 // the per-paper section; the harness already declared wsScreenNames
 h.run(slice(ops, '// ---------- 8.8 / 8.9', "// Loading a paper's record").replace(/^const wsScreenNames = .*$/m, ''));
 h.run(slice(ops, '// Loading a paper', '// Radio / checkbox gates'));
 const ledger = h.server.ledger;
 h.reads = []; h.posts = [];
 h.server.override = (url, init) => {
  let m;
  if ((m = url.match(/^\/api\/projects\/p\/stage1\/reading\/([0-9a-f]{64})$/)) && init.method === 'GET') {
   h.reads.push(url);
   const v = {[OUT_W1]: [DRAFT_W1, 'w1'], [OUT_W1_OLD]: [DRAFT_W1_OLD, 'w1'], [OUT_W2]: [DRAFT_W2, 'w2']}[m[1]];
   return v ? {status: 200, body: draftView(m[1], v[0], v[1], ledger)} : {status: 409, body: {error: 'stage1-claim-reading-draft-unavailable'}};
  }
  if ((m = url.match(/^\/api\/projects\/p\/stage1\/source-reading\/([\w-]+)$/)) && init.method === 'GET') { h.reads.push(url); return {status: 200, body: sourceView(m[1], ledger)}; }
  if (init.method === 'POST' && /\/stage1\/(claim|reading-review)$/.test(url)) { h.posts.push({url, body: init.body}); return {status: 200, body: {status: 'saved'}}; }
  return undefined;
 };
 await h.run('liveRefresh')('p');
 h.rt.library = {project_ref: 'p', input_version: 1, projection_sha256: sha('c'), offset: 0, next_offset: null, total: 2,
  rows: [{index: 0, work_id: 'w1', title: 'Paper one', screening_status: 'not-screened', source_status: 'available'}, {index: 1, work_id: 'w2', title: 'Paper two', screening_status: 'not-screened', source_status: 'available'}]};
 h.rt.modelHistory = history || {project_ref: 'p', revision: 1, actions: [job('plan-search', null, sha('0'), null), job('read-paper', 'w1', OUT_W1_OLD, DRAFT_W1_OLD), job('read-paper', 'w2', OUT_W2, DRAFT_W2), job('read-paper', 'w1', OUT_W1, DRAFT_W1), job('read-paper', 'w1', null, null, 'failed')],
  offset: 0, next_offset: null, order: 'oldest-first', job_count: 5};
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

test('no saved draft for this paper: the button is disabled and says why (and says so when the history list is cut)', async () => {
 const none = await paperPage({history: {project_ref: 'p', actions: [job('read-paper', 'w2', OUT_W2, DRAFT_W2), job('read-paper', 'w1', OUT_W1, null), job('read-paper', 'w1', null, null, 'failed')], next_offset: null}});
 await none.open(0);
 let btn = buttonOf(card(none), 'data-v7-workflow="reading-draft"');
 assert.match(btn, /disabled/);
 assert.doesNotMatch(btn, /data-v7-index/, 'no index is offered for a job that does not exist');
 assert.match(strip(btn), /这篇还没有保存的 Codex 阅读草稿：先运行一次已授权的 Codex 阅读/);
 const cut = await paperPage({history: {project_ref: 'p', actions: [job('read-paper', 'w2', OUT_W2, DRAFT_W2)], next_offset: 32}});
 await cut.open(0);
 assert.match(strip(buttonOf(card(cut), 'data-v7-workflow="reading-draft"')), /前 32 条 Codex 任务里没有这篇的阅读草稿/);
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

test('after a delivery the span forms are only beside the delivered evidence: never two fields with the same data-v7-claim-* on the page', async () => {
 const h = await paperPage({delivered: true});
 await h.open(0);
 await h.press({'data-v7-workflow': 'reading-draft', 'data-v7-index': '3'});
 // the delivered-source page shows the selected paper's evidence (wikiS1Evidence, with wsEvidenceReview) and its card (wikiS1Selected)
 const page = h.run(`wsEvidenceReview({quote: 'quote 0', source_id: 'src-a', text: 'T', evidence_level: 'abstract'}, 'w1') + wsEvidenceReview({quote: 'quote 1', source_id: 'src-b', text: 'U'}, 'w1') + wsPaperProcess('w1')`);
 const dom = mount(page);
 for (const i of [0, 1]) for (const name of ['text', 'relation', 'level', 'section']) assert.equal(dom.all(`[data-v7-claim-${name}="${i}"]`).length, 1, `data-v7-claim-${name}="${i}" once`);
 assert.equal(dom.all('[data-v7-workflow="claim-save"]').length, 2);
 assert.match(page, /data-ws-draft-evidence-delivered/);
 assert.match(strip(page), /已经有交付：证据片段的审阅表单在这篇的证据条目下，这里不再重复。/);
 assert.match(page, /data-v7-reading-review/, 'the notes form stays on the card');
 // before a delivery the card alone has exactly one copy too (checked on the whole candidate panel)
 const before = await paperPage();
 await before.open(0);
 await before.press({'data-v7-workflow': 'reading-draft', 'data-v7-index': '3'});
 for (const i of [0, 1]) for (const name of ['text', 'relation', 'level', 'section']) assert.equal(before.dom.all(`[data-v7-claim-${name}="${i}"]`).length, 1);
 assert.equal(before.dom.all('[data-v7-reading-review]').length, 1);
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
