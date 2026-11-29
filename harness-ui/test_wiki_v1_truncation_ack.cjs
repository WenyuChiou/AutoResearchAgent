// Query result limits in V1's coverage review: when a query was not read in full, the researcher can confirm it with a recorded
// reason, and the page then says "passed by acknowledgment, incomplete" and never "complete". The page's own code runs against a
// fake service (v1_feedback_harness.cjs); the shapes come from fixtures/truncation_ack_shapes.json, which test_truncation_ack_shapes.py
// ties to the backend. No network.
'use strict';
const assert = require('node:assert/strict');
const test = require('node:test');
const vm = require('node:vm');
const {build, read, slice, sha} = require('./v1_feedback_harness.cjs');

const SHAPES = JSON.parse(read('fixtures/truncation_ack_shapes.json'));
const CASES = SHAPES.receipt_offer.cases;
const BODY = SHAPES.request.body;
const MARK = '⁠';
const strip = html => html.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ');
const START = '// ---------- coverage result limits';
const END = '// ---------- end coverage result limits';
const REASON = BODY.review.truncation_acknowledgment.rationale;
const NOTE = BODY.review.note;
// The words that would claim the round is complete, once the honest "not complete" is taken out.
const claimsComplete = text => /完整|已完成|\bcomplete(d)?\b/i.test(text.replace(/不完整|incomplete/gi, ''));

async function page({lang = 'zh', offer = CASES.truncated, ledger = BODY.ledger_state_sha256, held = false} = {}) {
 const h = build({lang});
 const ops = read('wiki-stage1-ops.js');
 h.run('const rx = value => esc(value == null ? "Unknown" : typeof value === "object" ? JSON.stringify(value) : String(value));');
 try { h.run(slice(ops, START, END)); } catch (error) { if (!/^missing:/.test(error.message)) throw error; } // before the fix the block does not exist: the asserts below fail, not this line
 h.run(slice(ops, 'function wsCoverageForm() {', '// ---------- delivery (8.11)'));
 const overview = current => ({...h.server.overviewBody(), stage1: {...h.server.overviewBody().stage1, ledger: {state_sha256: ledger, counts: {works: 2}},
  coverage_actions: {ledger_state_sha256: ledger, blockers: [], held, offers: [current]}}});
 h.rt.overview = overview(offer);
 h.rt.coverageIndex = 0;
 h.overview = overview;
 h.form = (fields = {}) => {
  const values = {'[data-v7-truncated]': '', '[data-v7-coverage-note]': NOTE, '[data-v7-ack-reason]': REASON, ...fields};
  const form = {querySelector: selector => Object.hasOwn(values, selector) ? {value: values[selector]} : null};
  h.documentStub.querySelector = selector => selector === '[data-v7-coverage-form]' ? form : null;
 };
 h.html = () => h.run('wsCoverageForm()');
 return h;
}
const ack = h => h.control({'data-v1-write': '', 'data-v7-workflow': 'coverage-ack'});
const posts = h => h.fetchLog.filter(call => call.method === 'POST');

test('facts: total hits and rows fetched come from the backend, in all three languages', async () => {
 const want = {
  zh: ['实际读取 1 条，provider 总数 7 条命中', '只读了前面的结果，还没有确认'],
  en: ['rows fetched 1, provider total 7 hits', 'Only the first results were read, not yet confirmed'],
  tw: ['實際讀取 1 條，provider 總數 7 條命中', '只讀了前面的結果，尚未確認']
 };
 for (const lang of ['zh', 'en', 'tw']) {
  const h = await page({lang});
  const html = h.html(), text = strip(html);
  for (const part of want[lang]) assert.ok(text.includes(part), `${lang}: ${part}\n${text}`);
  assert.ok(!html.includes(MARK), `${lang}: no text of the block fell back to Simplified`);
 }
});

test('facts: a total the backend does not give is written as 未知 with the backend reason, never as 0', async () => {
 const want = {zh: 'provider 总数 未知（原因：provider-total-not-readable）', en: 'provider total Unknown (reason: provider-total-not-readable)', tw: 'provider 總數 未知（原因：provider-total-not-readable）'};
 for (const lang of ['zh', 'en', 'tw']) {
  const h = await page({lang, offer: CASES.unknown_total});
  const html = h.html();
  assert.ok(strip(html).includes(want[lang]), `${lang}: ${strip(html)}`);
  assert.ok(!/provider (总数|total|總數) 0/.test(strip(html)));
  assert.ok(!html.includes('coverage-ack'), `${lang}: a query with no total cannot be confirmed, so there is no control`);
  assert.ok(!html.includes(MARK));
 }
});

test('control: only a query with a known truncation that is not yet confirmed gets the reason box and the confirm button', async () => {
 const hasControl = html => html.includes('data-v7-workflow="coverage-ack"') && html.includes('data-v7-ack-reason');
 const open = await page();
 const html = open.html();
 assert.ok(hasControl(html));
 assert.match(html, /data-v1-write[^>]*data-v7-workflow="coverage-ack"/, 'the confirm button is a write button');
 assert.match(html, /^\s*<details[^>]*data-v1-card/, 'inside the card root');
 const box = html.match(/<textarea[^>]*data-v7-ack-reason[^>]*>/)[0];
 assert.ok(box.includes('required') && box.includes('maxlength="1024"'), 'a required reason box, as long as the backend allows');
 for (const name of ['not_truncated', 'unknown_total', 'acknowledged']) {
  const h = await page({offer: CASES[name]});
  assert.ok(!hasControl(h.html()), `${name}: no confirm control`);
 }
 const held = await page({held: true});
 assert.match(held.html().match(/<button[^>]*coverage-ack[^>]*>/)[0], /disabled/, 'a held ledger greys the button');
});

test('control: a confirm button of a card whose text has no en or tw version greys and sends nothing (the card gate)', async () => {
 const h = await page({lang: 'en'});
 h.run('v1Text["确认接受只读前面的结果"].en = ""');
 const html = h.html();
 assert.ok(html.includes(MARK), 'the missing text carries the fallback marker, so the card gate holds the write button');
 assert.equal(h.run('v1CardGate')(html).ok, false);
});

test('after confirming, the page says passed by acknowledgment, incomplete, and never complete (zh, en, tw)', async () => {
 const want = {zh: '靠确认通过、不完整', en: 'Passed by acknowledgment, incomplete', tw: '靠確認通過、不完整'};
 const numbers = {zh: 'openalex 共 7 条，只读了前 1 条', en: 'openalex: 7 hits in total, only the first 1 read', tw: 'openalex 共 7 條，只讀了前 1 條'};
 const who = {zh: ['理由：', '确认者：'], en: ['Reason: ', 'Confirmed by: '], tw: ['理由：', '確認者：']};
 for (const lang of ['zh', 'en', 'tw']) {
  const h = await page({lang, offer: CASES.acknowledged});
  const html = h.html(), text = strip(html);
  assert.ok(text.includes(want[lang]), `${lang}: ${text}`);
  assert.ok(text.includes(numbers[lang]), `${lang}: totals and rows read\n${text}`);
  for (const part of who[lang]) assert.ok(text.includes(part), `${lang}: ${part}`);
  assert.ok(text.includes(CASES.acknowledged.document.current_receipt.truncation_acknowledgment.rationale), 'the reason, verbatim');
  assert.ok(text.includes('synthetic-reviewer'), 'the person, verbatim');
  assert.ok(!claimsComplete(text), `${lang}: a positive 完整 / 已完成 / complete in\n${text}`);
  assert.ok(!html.includes(MARK));
 }
 // a query read in full says so without the acknowledgment wording
 const full = strip((await page({offer: CASES.not_truncated})).html());
 assert.ok(!full.includes('靠确认通过'));
});

test('the page moves to that state after the service saves the confirmation', async () => {
 for (const lang of ['zh', 'en', 'tw']) {
  const h = await page({lang});
  h.form();
  h.server.override = url => url === '/api/projects/p/overview' ? {status: 200, body: h.overview(CASES.acknowledged)} : undefined;
  await h.click(ack(h));
  await h.settle();
  assert.equal(posts(h).length, 1, lang);
  assert.equal(h.rt.act.state, 'done', lang);
  const word = {zh: '靠确认通过、不完整', en: 'Passed by acknowledgment, incomplete', tw: '靠確認通過、不完整'}[lang];
  // the write closed the open offer: the list says the state, and the result of the click stays on the page
  assert.equal(h.rt.coverageIndex, null, 'the page forgets which offer was open');
  let text = strip(h.html());
  assert.ok(text.includes(word), `${lang}: the offer list names the state
${text}`);
  assert.ok(text.includes({zh: '已保存：这条查询靠确认通过、不完整', en: 'Saved: this query passed by acknowledgment, incomplete', tw: '已儲存：這條查詢靠確認通過、不完整'}[lang]), `${lang}: the click result
${text}`);
  assert.ok(!claimsComplete(text), `${lang}: ${text}`);
  h.rt.coverageIndex = 0;
  text = strip(h.html());
  assert.ok(text.includes(word) && text.includes('synthetic-reviewer'), `${lang}: the open offer says it with who and why
${text}`);
  assert.ok(!claimsComplete(text), `${lang}: ${text}`);
  assert.ok(!h.html().includes(MARK), lang);
 }
});

test('request: the body is exactly the Host page body for the acknowledgment', async () => {
 const h = await page();
 h.form();
 await h.click(ack(h));
 await h.settle();
 const [call] = posts(h);
 assert.equal(call.url, '/api/projects/p/stage1/coverage');
 const {key, ...body} = call.body;
 assert.ok(key, 'every write carries an action key');
 assert.deepEqual(body, BODY, 'every field, no more and no less');
 assert.deepEqual(Object.keys(body.review), ['truncated', 'note', 'truncation_acknowledgment']);
 assert.deepEqual(Object.keys(body.review.truncation_acknowledgment), ['truncated_backends', 'rationale']);
 assert.deepEqual(body.review.truncation_acknowledgment.truncated_backends, CASES.truncated.document.truncation.known_truncated_backends, 'the backend list, as it gave it');
 assert.equal(body.review.truncation_acknowledgment.rationale, REASON, 'the reason as typed, not trimmed or changed');
 // the same fields the Host page builds (web/projects-coverage.js)
 const host = read('../plugins/auto-research-agent/cli/research_workspace_native/web/projects-coverage.js');
 assert.ok(host.includes('{truncated: truncated.value === "" ? null : truncated.value === "true", note: note.value}'));
 assert.ok(host.includes('value.truncation_acknowledgment = {truncated_backends: known, rationale: reason.value}'));
 assert.ok(host.includes('operation: offer.operation, offer_ref: offer.offer_ref, offer_sha256: offer.offer_sha256, review: value'));
 assert.ok(host.includes('known = facts ? list(facts.known_truncated_backends) : []'));
});

test('request: the reason is checked before sending, with the reason for the refusal in words (zh, en, tw)', async () => {
 const cases = {
  empty: ['', {zh: /请先写理由/, en: /Write why the first results are enough/, tw: /請先寫理由/}],
  short: ['too short here', {zh: /至少 20 个字符/, en: /at least 20 characters/, tw: /至少 20 個字元/}],
  padding: ['aaaaaaaaaaaaaaaaaaaaaaaa', {zh: /不要重复同一个字符/, en: /not repeated characters/, tw: /不要重複同一個字元/}],
  words: ['ok ok ok ok ok ok ok ok ok', {zh: /不要重复同一个字符/, en: /not repeated characters/, tw: /不要重複同一個字元/}],
  cjk: ['理由理由理由理由理由理由理由理由理由理由', {zh: /不要重复同一个字符/, en: /not repeated characters/, tw: /不要重複同一個字元/}],
  bytes: ['按相关性排序的前四十条已覆盖核心文献，'.repeat(20), {zh: /最多 1024 字节.*现在是 1140 字节/, en: /at most 1024 bytes.*now 1140 bytes/, tw: /最多 1024 位元組.*現在是 1140 位元組/}]
 };
 for (const lang of ['zh', 'en', 'tw']) {
  for (const [name, [reason, patterns]] of Object.entries(cases)) {
   const h = await page({lang});
   h.form({'[data-v7-ack-reason]': reason});
   await h.click(ack(h));
   await h.settle();
   assert.equal(posts(h).length, 0, `${lang}/${name}: nothing is sent`);
   assert.equal(h.rt.act.state, 'not-sent', `${lang}/${name}`);
   assert.equal(h.rt.act.why, 'invalid');
   assert.match(h.rt.act.detail, patterns[lang], `${lang}/${name}: ${h.rt.act.detail}`);
   assert.match(strip(h.run('wsBtn')('x', 'data-v7-workflow="coverage-ack"', '')), patterns[lang], `${lang}/${name}: shown next to the button`);
  }
 }
});

test('request: a good reason in each script is sent; the observation note is needed too', async () => {
 for (const reason of ['Relevance-ranked results; the narrower planned queries cover the tail.', '按相关性排序的前四十条已覆盖核心文献，较窄的计划检索补上了其余部分。', REASON]) {
  const h = await page();
  h.form({'[data-v7-ack-reason]': reason});
  await h.click(ack(h));
  await h.settle();
  assert.equal(posts(h).length, 1, reason);
  assert.equal(posts(h)[0].body.review.truncation_acknowledgment.rationale, reason);
 }
 for (const lang of ['zh', 'en', 'tw']) {
  const h = await page({lang});
  h.form({'[data-v7-coverage-note]': '  '});
  await h.click(ack(h));
  await h.settle();
  assert.equal(posts(h).length, 0);
  assert.match(h.rt.act.detail, {zh: /观察说明/, en: /observation note/i, tw: /觀察說明/}[lang]);
 }
});

test('request: a button forged onto a query that cannot be confirmed sends nothing', async () => {
 for (const name of ['not_truncated', 'unknown_total', 'acknowledged']) {
  const h = await page({offer: CASES[name]});
  h.form();
  await h.click(ack(h));
  await h.settle();
  assert.equal(posts(h).length, 0, name);
  assert.equal(h.rt.act.state, 'not-sent', name);
 }
});

test('the reason check is the Host page check, character for character', async () => {
 const host = read('../plugins/auto-research-agent/cli/research_workspace_native/web/projects-coverage.js');
 const mirror = slice(host, '  function meaningfulReason(text) {', '  function bounded(');
 const hostCheck = vm.runInNewContext(mirror + '; meaningfulReason');
 const h = await page();
 const mine = h.run('wsAckMeaningful');
 const samples = ['', 'aaaa', 'aaaaaaaaaaaaaaaaaaaaaaaa', 'ok ok ok ok ok ok', 'a b c d', 'one two three', 'one two two', '理由理由理由理由理由理由', '这是一个真正的理由，说明了原因', '甲乙丙丁戊己庚', '..., ;; !! ??', 'x y z', 'alpha, beta; gamma.', 'Relevance-ranked results; the narrower planned queries cover the tail.', '按相关性排序的前四十条已覆盖核心文献', '"quoted" (words) [here]', 'ab ab ab ab ab', 'abcd', 'abcd efgh', 'a a a b', '\n\t one \n two \t three '];
 for (const sample of samples) assert.equal(mine(sample), hostCheck(sample), JSON.stringify(sample));
 // and the Python one, through its documented rule: >= 4 different characters and (>= 3 different words or >= 6 CJK characters)
 assert.equal(mine('理由理由理由理由理由理由理由理由理由理由'), false);
 assert.equal(mine('甲乙丙丁戊己庚'), true);
});

test('the lengths and the byte limit are the backend ones', async () => {
 const h = await page();
 const problem = h.run('wsAckProblem');
 assert.equal(problem(REASON, 20), '');
 assert.equal(problem('x'.repeat(19) + ' ', 20) !== '', true, 'trimmed length counts');
 assert.equal(problem('alpha beta gamma delta '.repeat(44), 20), '', '1011 bytes after trimming is allowed');
 assert.notEqual(problem('alpha beta gamma delta '.repeat(45), 20), '', '1034 bytes is not');
 assert.notEqual(problem('\ud800 some words here ok ok ok ok', 20), '', 'a lone surrogate cannot be saved');
 assert.equal(h.run('wsAckMinimum')({rationale_min_chars: 30}), 30);
 assert.equal(h.run('wsAckMinimum')({}), 20, 'the Host page default');
});

test('the Host reason codes are worded, so a refused confirmation says what to change', async () => {
 const h = await page();
 for (const code of ['stage1-coverage-acknowledgment-invalid', 'stage1-coverage-acknowledgment-reason-invalid']) {
  for (const lang of ['zh', 'en', 'tw']) {
   h.app.lang = lang;
   const reason = h.run('wsActReasonFor')(code);
   assert.ok(reason && reason[0] && reason[1], `${lang}: ${code} is worded`);
   assert.ok(!String(reason).includes(MARK), `${lang}: ${code} has an en/tw text`);
  }
 }
});
