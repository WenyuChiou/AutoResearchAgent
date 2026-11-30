// Who made a screening decision (#589 markers): an agent-adopted record is never shown as reviewed by a person, in any language.
// Values come from the backend: stage1_deliverable/review_provenance.py:22-39 (reading_status, screening_review), the legacy label
// 'human-reviewed' (:13-15), DecisionEvent actor_type (stage1_ledger/store.py:406; agent adoption project_agent_analysis.py:307).
// The page's own code runs in vm contexts; no network.
'use strict';
const assert = require('node:assert/strict');
const test = require('node:test');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
require('./v1_text_shim.cjs');
const {page, strip} = require('./v1_ops_page.cjs');

const read = name => fs.readFileSync(path.join(__dirname, name), 'utf8');
const esc = value => String(value).replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;');
const LANGS = ['zh', 'en', 'tw'];
// Wording that says a person screened, confirmed or reviewed. The agent label itself says 「未经人工审阅」 / "not reviewed by a person",
// so the English check refuses "reviewed by a person" only when it is not preceded by "not".
// 「不算你本人已审」 ("do not count as reviewed by you") is the negation and is allowed.
const HUMAN = {
 zh: [/人工筛选/, /人工已确认/, /人工已推翻/, /(?<!不算你)本人已审/, /(?<!未经人工)已审阅/],
 en: [/screened by a person/i, /confirmed by a person/i, /overridden by a person/i, /human-reviewed/i, /(?<!not )reviewed by a person/i, /\bhuman review(?:ed)?\b/i],
 tw: [/人工篩選/, /人工已確認/, /人工已推翻/, /(?<!不算你)本人已審/, /(?<!未經人工)已審閱/]
};
const AGENT = {zh: '代理筛选 · 未经人工审阅', en: 'Agent-screened · not reviewed by a person', tw: '代理篩選 · 未經人工審閱'};
function noHuman(text, lang, where) {
 for (const bad of HUMAN[lang]) assert.doesNotMatch(text, bad, `${where} (${lang}) must not show ${bad}`);
}

// The text module alone, in a context whose language is `lang` (v1_text_shim.cjs loads wiki-v1-text.js on the first run that names v1t).
function textCtx(lang) {
 const ctx = vm.createContext({apps: [{lang}], console});
 vm.runInContext('typeof v1t', ctx);
 return ctx;
}

const AGENT_INCLUDE = {event_id: 'e1', actor_type: 'agent', new_decision: 'include'};
test('the screening-review replay matches the backend (review_provenance.py screening_review)', () => {
 const ctx = textCtx('zh');
 const review = history => ctx.v1ReviewOfHistory(history);
 assert.equal(review([]), null);
 assert.equal(review([AGENT_INCLUDE]), 'agent-unreviewed');
 assert.equal(review([{event_id: 'e1', new_decision: 'include'}]), 'unrecorded', 'a missing actor is never a person');
 assert.equal(review([{event_id: 'e1', actor_type: 'human', new_decision: 'exclude'}]), 'human');
 assert.equal(review([AGENT_INCLUDE, {event_id: 'e2', actor_type: 'human', new_decision: 'include'}]), 'agent-human-confirmed');
 assert.equal(review([AGENT_INCLUDE, {event_id: 'e2', actor_type: 'human', new_decision: 'exclude'}]), 'agent-human-overridden');
 assert.equal(review([{event_id: 'e1', new_decision: 'include'}, {event_id: 'e2', actor_type: 'human', new_decision: 'include'}]), 'human-after-unrecorded');
 assert.equal(review([{event_id: 'e1', actor_type: 'human', new_decision: 'include'}, AGENT_INCLUDE]), 'agent-unreviewed', 'only the current decision counts');
 assert.equal(ctx.v1ReviewOfPaper({reading_status: 'human-reviewed'}), 'legacy', 'the legacy label is never shown as human');
 assert.equal(ctx.v1ReviewOfPaper({reading_status: 'agent-screened-unreviewed'}), 'agent-unreviewed');
 assert.equal(ctx.v1ReviewOfPaper({reading_status: 'human-screened', review_provenance: {screening_review: 'agent-unreviewed'}}), 'agent-unreviewed', 'recorded provenance first');
 assert.equal(ctx.v1ReviewOfPaper({}), null);
 assert.equal(ctx.v1ReviewOfRow({current_decision: {actor_type: 'agent', new_decision: 'include'}}), 'agent-unreviewed');
 assert.equal(ctx.v1ReviewOfRow({current_decision: {new_decision: 'include'}}), 'unrecorded');
});

test('every review label has en and tw text; the agent label never uses the human wording', () => {
 for (const lang of LANGS) {
  const ctx = textCtx(lang);
  for (const key of ['human', 'agent-unreviewed', 'agent-human-confirmed', 'agent-human-overridden', 'human-after-unrecorded', 'unrecorded', 'legacy']) {
   const tag = ctx.v1ReviewTag(key);
   assert.match(tag, new RegExp(`data-v1-review="${key}"`));
   assert.ok(!tag.includes('⁠'), `no Simplified fallback for ${key} in ${lang}`);
   if (lang === 'en') assert.doesNotMatch(strip(tag), /[一-鿿]/, `${key} has English text`);
  }
  assert.equal(strip(ctx.v1ReviewTag('agent-unreviewed')).trim(), AGENT[lang]);
  noHuman(strip(ctx.v1ReviewTag('agent-unreviewed')), lang, 'agent label');
  noHuman(strip(ctx.v1ReviewTag('legacy')), lang, 'legacy label');
 }
});

// ---- Stage 1 delivered sources (wiki-stage1.js) ----
function stage1(lang, papers) {
 const source = read('wiki-stage1.js');
 const index = {papers, claims: [], coverage: [{need_id: 'n1', title: 'need', work_ids: papers.map(p => p.work_id)}],
  screening: papers.map((p, i) => ({decision_id: 'd' + i, work_id: p.work_id, version_id: p.version_id, status: 'include', observed_at: '2000-01-01T00:00:00Z'}))};
 const ctx = vm.createContext({apps: [{lang}], esc, console, rt: {ref: 'p', atlas: {payload: {index_sha256: 'x'}}}, canonicalReadonly: () => false});
 vm.runInContext(source.slice(0, source.indexOf('const wikiS1CanonicalResults')), ctx);
 const app = {lang};
 ctx.app = app; ctx.index = index;
 const state = vm.runInContext('wikiS1State(app, index)', ctx);
 return {list: ctx.wikiS1SourceList(state), selected: ctx.wikiS1Selected(state)};
}
const PAPER = (id, extra) => ({work_id: id, version_id: 'v1', title: 'T ' + id, year: 2020, venue: 'V', ...extra});

test('Stage 1 sources: an agent-adopted paper shows the agent marker and no human wording (zh, en, tw)', () => {
 for (const lang of LANGS) {
  const {list, selected} = stage1(lang, [PAPER('w1', {reading_status: 'agent-screened-unreviewed', review_provenance: {screening_review: 'agent-unreviewed'}})]);
  assert.match(list, /data-v1-review="agent-unreviewed"/, lang);
  assert.ok(strip(list).includes(AGENT[lang]), lang);
  noHuman(strip(list), lang, 'Stage 1 source list');
  assert.match(selected, /data-v1-review="agent-unreviewed"/, 'the selected source says it too');
  noHuman(strip(selected), lang, 'Stage 1 selected source');
 }
});

test('Stage 1 sources: a legacy human-reviewed label reads as reviewer not recorded', () => {
 for (const lang of LANGS) {
  const {list} = stage1(lang, [PAPER('w1', {reading_status: 'human-reviewed'})]);
  assert.match(list, /data-v1-review="legacy"/);
  noHuman(strip(list), lang, 'legacy Stage 1 source list');
 }
 const {list} = stage1('zh', [PAPER('w1', {reading_status: 'agent-screened-human-confirmed', review_provenance: {screening_review: 'agent-human-confirmed'}})]);
 assert.ok(strip(list).includes('代理筛选 · 人工已确认'), 'a person confirmed it: said so, and still marked as agent-screened first');
});

// ---- Stage 2 input table (wiki-stage2.js) ----
test('Stage 2 input table: an agent-adopted paper shows the agent marker and no human wording (zh, en, tw)', () => {
 const source = read('wiki-stage2.js');
 const start = source.indexOf('function wikiS2InputTable() {'), end = source.indexOf('\n}\n', start) + 3;
 for (const lang of LANGS) {
  const papers = [PAPER('w1', {reading_status: 'agent-screened-unreviewed', review_provenance: {screening_review: 'agent-unreviewed'}})];
  const index = {papers, claims: [], screening: [{work_id: 'w1', version_id: 'v1', status: 'include', observed_at: 'a'}]};
  const ctx = vm.createContext({apps: [{lang}], esc, console, wikiS1Index: () => index, rt: {overview: {stage1: {delivery: {canonical_package: {}}}}}});
  vm.runInContext('typeof v1t', ctx);
  vm.runInContext(source.slice(start, end), ctx);
  const html = ctx.wikiS2InputTable();
  assert.match(html, /data-v1-review="agent-unreviewed"/, lang);
  noHuman(strip(html), lang, 'Stage 2 input table');
 }
});

// ---- live candidates and the paper's own process (wiki-stage1-ops.js) ----
function live(lang) {
 const h = page({}, {lang});
 h.rt.library = {total: 1, next_offset: null, rows: [{index: 0, work_id: 'w1', title: 'T', year: 2020, screening_status: 'include', source_status: 'not-acquired',
  current_decision: {event_id: 'e1', actor_type: 'agent', new_decision: 'include'}}]};
 return h;
}
test('live candidates: an agent decision shows the agent marker and no human wording (zh, en, tw)', () => {
 for (const lang of LANGS) {
  const h = live(lang);
  const html = h.run('wsCandidatePanel()');
  assert.match(html, /data-v1-review="agent-unreviewed"/, lang);
  noHuman(strip(html), lang, 'candidate table');
 }
});
// A list row carries only current_decision (project_stage1_library_http.py:91): an agent decision a person then confirmed shows as
// 「人工筛选」 there. The column header says the row is the latest decision only and the full record is on the paper (zh, en, tw).
// (A row-level "earlier agent decision" hint needs a backend flag on the list row; not done here.)
test('live candidates: the screening column says it shows only the latest decision, the full record is on the paper (zh, en, tw)', () => {
 const want = {zh: '此列只显示最近一次决定，完整记录见单篇', en: 'This column shows only the latest decision; the full record is on each paper', tw: '此欄只顯示最近一次決定，完整紀錄見單篇'};
 for (const lang of LANGS) {
  const h = live(lang);
  h.rt.library.rows[0].current_decision = {event_id: 'e2', actor_type: 'human', new_decision: 'include'};
  const html = h.run('wsCandidatePanel()');
  const head = html.match(/<thead>[\s\S]*?<\/thead>/)[0];
  assert.match(head, /data-ws-latest-only/, lang);
  assert.ok(strip(head).includes(want[lang]), `${lang}: ${strip(head)}`);
  assert.ok(!head.includes('⁠'), `no Simplified fallback in ${lang}`);
 }
});
test('the paper process: 「现在」 names who decided (agent, then a person who confirmed)', () => {
 for (const lang of LANGS) {
  const h = live(lang);
  h.rt.overview.stage1.ledger = {state_sha256: 'L'};
  h.rt.overview.stage1.source_execution = null;
  h.rt.paperDetail = {binding: {ledger_state_sha256: 'L'}, row: {work_id: 'w1', screening_status: 'include', decision_history: [AGENT_INCLUDE]}, reading_offer: {}};
  let html = h.run('wsPaperProcess("w1")');
  assert.match(html, /data-v1-review="agent-unreviewed"/, lang);
  noHuman(strip(html), lang, 'paper process');
  h.rt.paperDetail.row.decision_history = [AGENT_INCLUDE, {event_id: 'e2', actor_type: 'human', new_decision: 'include'}];
  html = h.run('wsPaperProcess("w1")');
  assert.match(html, /data-v1-review="agent-human-confirmed"/, lang);
 }
});
test('the delivery step says agent decisions are delivered as agent-screened, not as reviewed', () => {
 for (const lang of LANGS) {
  const h = live(lang);
  const html = h.run('wsReadingDetail()');
  assert.match(html, /data-ws-agent-delivery-note/, lang);
  noHuman(strip(html), lang, 'delivery step');
  assert.ok(strip(html).includes(AGENT[lang]), lang);
 }
});

// ---- the run-grant form (wiki-stage1-grant.js) ----
test('the run-grant coverage panel names the marker the delivery will carry, and no human wording (zh, en, tw)', () => {
 const grant = read('wiki-stage1-grant.js');
 for (const lang of LANGS) {
  const h = page({}, {lang});
  const html = h.run('wsgCoverageHtml()');
  assert.ok(strip(html).includes(AGENT[lang]), lang);
  noHuman(strip(html), lang, 'run-grant coverage');
 }
 assert.match(grant, /review_provenance\.py/, 'the panel cites the backend marker source');
});
